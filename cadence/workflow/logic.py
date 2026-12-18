"""How the workflow records change what people see. Pure functions: no I/O, no globals.

The Light Plan export stays the base. On top of it:

* a decision that Light Plan does not show yet is applied as if it had happened (the "overlay"),
  so the job moves to the next person at once;
* a vendor's forecast decides when a vendor-held job is late;
* coverage adds engineers to markets;
* notes and re-engineering escalations are shown with the job.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta

from cadence.core.clock import BUSINESS_TZ
from cadence.core.models import DQIssue, ItemState, Record, WorkItem
from cadence.core.vocab import DECISION_NOT_IN_EXPORT
from cadence.rules.aging import (
    DEFAULT_BUSINESS_DAY_ENDS,
    add_business_days,
    end_of_business,
)
from cadence.rules.config import ConstructionRules, IntakeRules, Market, MarketMap
from cadence.workflow.construction import eligible_for_construction, work_item_update
from cadence.workflow.model import (
    APPROVE,
    CONFIRMED,
    CONTRADICTED,
    ESC_DONE,
    FLAG_BEFORE_PERIOD,
    FLAG_NO_REVIEWER,
    FLAG_OLD,
    PENDING,
    PRIORITY_SET,
    RECEIVE_AS_BUILTS,
    RECORDED,
    REOPEN,
    RESOLVED_CANCELLED,
    RESOLVED_COMPLETE,
    SEND_BACK,
    SUBMIT_DRAWINGS,
    TARGET_PERMIT_STATUS,
    TARGET_STATUS,
    Assignment,
    ConstructionRecord,
    Cover,
    Decision,
    Escalation,
    Forecast,
    MarketChange,
    Note,
    PriorityEvent,
    PriorityState,
    WorkflowRecords,
)

GENESIS = "0" * 64
NO_DECISION_FROM = ("Cancelled", "Engineering On Hold")


# add_business_days lives in rules/aging.py (rules/ stays pure); re-exported for existing imports.
__all__ = ["add_business_days"]

# ---- which decisions are allowed -------------------------------------------------------------


def allowed_actions(item: Record) -> list[str]:
    """What an engineer or manager may decide for a job in this state. Decisions follow the
    engineering status; only a cancelled job (either status) offers none. A permit on hold or
    closed does not stop engineering: a submission still needs a review, and a finished job can
    still be reopened when the field finds a problem."""
    if item.status in NO_DECISION_FROM or item.permit_status == "Canceled":
        return []
    if item.status == "Engineering Received":
        return [APPROVE, SEND_BACK]
    if item.status == "Engineering Approved":
        if item.permit_status == "Permit Rejected":
            return [SEND_BACK, REOPEN]
        return [REOPEN]
    return []


def apply_decision(item: ItemState, d: Decision, *, workflow_owned: bool = False) -> ItemState:
    """The job as Light Plan will show it once the decision is applied (docs/LP_BOT.md)."""
    # The day the thing really happened (a receipt entered on Monday for Friday counts from Friday).
    return decision_result(item, d.action, d.effective_day, workflow_owned=workflow_owned)


def decision_result(
    item: ItemState, action: str, day: date, *, workflow_owned: bool = False
) -> ItemState:
    """The state produced by a decision, before it is shown or recorded."""
    if action == RECEIVE_AS_BUILTS and item.permit_status != "Permit Issued":
        # A GDB receipt before the permit is issued (GDBs are due 7 days after approval) is only a
        # record: it must not restart the awaiting-issue clock or pre-complete the job.
        return item
    update: dict = {
        "status": TARGET_STATUS.get(action, item.status),
        "permit_status": TARGET_PERMIT_STATUS.get(action, item.permit_status),
        "first_seen_in_state": day,
        "first_seen_is_baseline": False,
    }
    if action == APPROVE:
        update["engineering_approved"] = day
        if workflow_owned and item.permit_status == "Permit Rejected":
            update["permit_status"] = "Not Started"  # the revised permit is ready to file again
    elif action == SEND_BACK:
        update["internal_redline"] = day
    elif action == REOPEN:
        update["engineering_approved"] = None
        update["engineering_in_progress"] = day
    elif action == SUBMIT_DRAWINGS:
        update["engineering_received"] = day
    elif action == RECEIVE_AS_BUILTS:
        update["as_builts_received"] = day
    return item.model_copy(update=update)


# ---- the hash chain --------------------------------------------------------------------------


def decision_payload(d: dict) -> str:
    """The exact text that is hashed for a decision. Keep in step with verify_chain."""
    decided_at = d["decided_at"]
    if isinstance(decided_at, datetime):
        decided_at = decided_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    due = d.get("redline_due_on")
    body = {
        "job_key": d["job_key"],
        "objectid": int(d["objectid"]),
        "job_id": d["job_id"],
        "market": d["market"],
        "action": d["action"],
        "reason_code": d.get("reason_code"),
        "reason_text": d.get("reason_text"),
        "redline_due_on": due.isoformat() if isinstance(due, date) else due,
        "based_on_status": d["based_on_status"],
        "based_on_permit_status": d["based_on_permit_status"],
        "based_on_import_id": int(d["based_on_import_id"]),
        "decided_by": d["decided_by"],
        "decided_at": decided_at,
        "prev_hash": d["prev_hash"],
    }
    # Fields added in 0007 join the hash only when present, so older decisions keep their hash.
    effective_at = d.get("effective_at")
    if effective_at is not None:
        if isinstance(effective_at, datetime):
            effective_at = effective_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        body["effective_at"] = effective_at
    for extra in ("reference", "via"):
        if d.get(extra) is not None:
            body[extra] = d[extra]
    return json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def decision_hash(d: dict) -> str:
    return hashlib.sha256(decision_payload(d).encode("utf-8")).hexdigest()


def verify_chain(decisions: list[Decision]) -> list[str]:
    """Problems with the decision log, oldest first. Empty means the chain is intact."""
    problems = []
    prev = GENESIS
    for d in sorted(decisions, key=lambda x: x.id):
        if d.prev_hash != prev:
            problems.append(f"decision {d.id}: does not follow the decision before it")
        if decision_hash(d.__dict__) != d.row_hash:
            problems.append(f"decision {d.id}: its contents do not match its hash")
        prev = d.row_hash
    return problems


# ---- the overlay -----------------------------------------------------------------------------


@dataclass
class Overlay:
    items: list[ItemState]  # effective items: export plus decisions Light Plan has not shown yet
    latest: dict[str, tuple[Decision, str]] = field(default_factory=dict)  # job_key -> (d, sync)
    history: dict[str, list[Decision]] = field(default_factory=dict)
    issues: list[DQIssue] = field(default_factory=list)


def sync_state(d: Decision, current: ItemState | None, latest_import_id: int, changes: set) -> str:
    """Has Light Plan caught up with this decision?"""
    target = TARGET_STATUS.get(d.action)
    if any(
        oid == d.objectid and status == target and imp > d.based_on_import_id
        for oid, status, imp in changes
    ):
        return CONFIRMED
    if current is None:
        return CONTRADICTED if latest_import_id > d.based_on_import_id else PENDING
    if current.status == target and latest_import_id > d.based_on_import_id:
        return CONFIRMED
    if latest_import_id > d.based_on_import_id and (
        current.status,
        current.permit_status,
    ) != (d.based_on_status, d.based_on_permit_status):
        return CONTRADICTED
    return PENDING


def owned_overlay(
    items: list[ItemState],
    decisions: list[Decision],
    latest_import_id: int,
    changes: set,
    voided: frozenset[int] | set[int] = frozenset(),
) -> Overlay:
    """Replay local updates in order, starting from the last snapshot at cutover."""
    history: dict[str, list[Decision]] = defaultdict(list)
    for d in sorted(decisions, key=lambda d: d.id):
        history[d.job_key].append(d)
    out = Overlay(items=[], history=dict(history))
    for baseline in items:
        item = baseline
        for d in history[baseline.job_key]:
            if d.objectid != item.objectid or d.id in voided:
                continue
            if d.based_on_import_id != latest_import_id and (
                sync_state(d, baseline, latest_import_id, changes) != PENDING
            ):
                continue
            if (item.status, item.permit_status) != (d.based_on_status, d.based_on_permit_status):
                continue
            item = apply_decision(item, d, workflow_owned=True)
            out.latest[item.job_key] = (d, RECORDED)
        out.items.append(item)
    return out


def overlay(
    items: list[ItemState], decisions: list[Decision], latest_import_id: int, changes: set
) -> Overlay:
    by_key = {i.job_key: i for i in items}
    history: dict[str, list[Decision]] = defaultdict(list)
    for d in sorted(decisions, key=lambda x: x.id):
        history[d.job_key].append(d)
    out = Overlay(items=[], history=dict(history))
    pending: dict[str, Decision] = {}
    for key, ds in history.items():
        last = ds[-1]
        state = sync_state(last, by_key.get(key), latest_import_id, changes)
        out.latest[key] = (last, state)
        if state == PENDING:
            pending[key] = last
        elif state == CONTRADICTED:
            out.issues.append(
                DQIssue(
                    code=DECISION_NOT_IN_EXPORT,
                    objectid=last.objectid,
                    job_id=last.job_id,
                    field="status",
                    message=(
                        f"Decision {last.id} ({last.action}) expected '{TARGET_STATUS.get(last.action) or TARGET_PERMIT_STATUS.get(last.action)}' "
                        "but the latest export shows something else"
                    ),
                )
            )
    for it in items:
        d = pending.get(it.job_key)
        out.items.append(apply_decision(it, d) if d else it)
    return out


# ---- coverage --------------------------------------------------------------------------------


def effective_markets(
    base: MarketMap, covers: list[Cover], today: date
) -> tuple[MarketMap, dict[str, set[str]]]:
    """markets.yaml plus engineers managers have added. Returns the map and, per market, the
    engineers who are there only through coverage."""
    extra: dict[str, list[str]] = defaultdict(list)
    for c in sorted(covers, key=lambda x: x.id):
        if c.active_on(today) and c.market in base.markets:
            m = base.markets[c.market]
            if c.engineer not in m.engineers and c.engineer not in extra[c.market]:
                extra[c.market].append(c.engineer)
    if not extra:
        return base, {}
    merged = MarketMap()
    for code, m in base.markets.items():
        merged.markets[code] = Market(
            m.code, m.name, m.region, m.engineers + tuple(extra[code]), m.permitting
        )
    return merged, {k: set(v) for k, v in extra.items()}


def market_state(base: MarketMap, changes: list[MarketChange]) -> MarketMap:
    """The markets and their people. Until a manager changes anything, markets.yaml (`base`); after
    that, only the recorded changes, which start with a copy of the file (team answer, M3)."""
    if not changes:
        return base
    state: dict[str, dict] = {}
    for ch in sorted(changes, key=lambda c: c.id):
        if ch.kind == "market":
            m = state.setdefault(
                ch.market, {"name": ch.market, "region": None, "engineer": [], "permitting": []}
            )
            m["name"] = ch.name or m["name"]
            m["region"] = ch.region if ch.region else m["region"]
            continue
        m = state.get(ch.market)
        if m is None or ch.person is None or ch.role not in ("engineer", "permitting"):
            continue
        people = m[ch.role]
        if ch.kind == "link" and ch.person not in people:
            people.append(ch.person)
        elif ch.kind == "unlink" and ch.person in people:
            people.remove(ch.person)
        elif ch.kind == "primary" and ch.person in people:
            people.remove(ch.person)
            people.insert(0, ch.person)
    out = MarketMap()
    for code, m in state.items():
        out.markets[code] = Market(
            code, m["name"], m["region"], tuple(m["engineer"]), tuple(m["permitting"])
        )
    return out


# ---- per-job reassignment (M11) --------------------------------------------------------------


def latest_assignments(assignments: list[Assignment]) -> dict[tuple[str, str], Assignment]:
    """The newest reassignment per (job, role)."""
    out: dict[tuple[str, str], Assignment] = {}
    for a in sorted(assignments, key=lambda x: x.id):
        out[(a.job_key, a.role)] = a
    return out


@dataclass
class VendorOverlay:
    items: list[ItemState]
    states: dict[str, str] = field(
        default_factory=dict
    )  # job_key -> pending | confirmed | contradicted
    issues: list[DQIssue] = field(default_factory=list)


def vendor_overlay(
    items: list[ItemState],
    assignments: list[Assignment],
    latest_import_id: int,
    *,
    workflow_owned: bool = False,
) -> VendorOverlay:
    """A vendor change made here shows at once and waits for Light Plan, like a decision."""
    latest = {k: a for (k, role), a in latest_assignments(assignments).items() if role == "vendor"}
    out = VendorOverlay(items=[])
    for it in items:
        a = latest.get(it.job_key)
        if a is None or a.person is None:
            out.items.append(it)
            continue
        newer = latest_import_id > a.based_on_import_id
        if workflow_owned and it.objectid == a.objectid:
            out.states[it.job_key] = RECORDED
            out.items.append(it.model_copy(update={"vendor": a.person}))
        elif it.vendor == a.person and newer:
            out.states[it.job_key] = CONFIRMED
            out.items.append(it)
        elif it.vendor == a.based_on_vendor or not newer:
            out.states[it.job_key] = PENDING
            out.items.append(it.model_copy(update={"vendor": a.person}))
        else:
            out.states[it.job_key] = CONTRADICTED
            out.issues.append(
                DQIssue(
                    code=DECISION_NOT_IN_EXPORT,
                    objectid=it.objectid,
                    job_id=it.job_id,
                    field="engineering_vendor",
                    message=(
                        f"Vendor change {a.id} expected '{a.person}' but the latest export shows "
                        "another vendor"
                    ),
                )
            )
            out.items.append(it)
    return out


# ---- recording a delivery by hand ------------------------------------------------------------


def normal_reference(text: str | None) -> str:
    """A revision or reference compared without caring about case, spacing or stray punctuation."""
    return re.sub(r"[\s._\-]+", "", (text or "").casefold())


class ReceiptError(ValueError):
    """A receipt date that cannot be recorded. The message is shown next to the field."""


def parse_received(value: str, now: datetime) -> datetime:
    """The `datetime-local` text of a form (to the minute, Eastern) as an aware time. A future time
    is refused; an earlier one is allowed (see `receipt_flags` for the ones a manager should see)."""
    text = (value or "").strip()
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ReceiptError("Enter the date and time the delivery arrived.") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=now.tzinfo)
    parsed = parsed.astimezone(now.tzinfo)
    if parsed > now + timedelta(minutes=1):
        raise ReceiptError(
            "The delivery cannot have arrived in the future. Check the date and time."
        )
    if parsed.year < 2000:
        raise ReceiptError("That date is too early to be right. Check the year.")
    return min(parsed, now).replace(second=0, microsecond=0)


def receipt_flags(
    received: datetime,
    now: datetime,
    intake: IntakeRules,
    *,
    period_started: date | None,
    reviewer: str | None,
) -> tuple[str, ...]:
    """Why a manager should look at a receipt that is still recorded. Never a reason to refuse."""
    flags = []
    if (now.date() - received.date()).days > intake.flag_receipt_older_than_days:
        flags.append(FLAG_OLD)
    if period_started is not None and received.date() < period_started:
        flags.append(FLAG_BEFORE_PERIOD)
    if not reviewer:
        flags.append(FLAG_NO_REVIEWER)
    return tuple(flags)


# ---- Priority One ----------------------------------------------------------------------------


def priority_states(events: list[PriorityEvent]) -> dict[str, PriorityState]:
    """The Priority One flag per job, derived once from its events (oldest first). A set on a job
    that is already flagged changes nothing; clear and resolved both end the flag."""
    out: dict[str, PriorityState] = {}
    for e in sorted(events, key=lambda x: x.id):
        now = out.get(e.job_key)
        if e.kind == PRIORITY_SET:
            if now is None or not now.active:
                out[e.job_key] = PriorityState(True, e.id, e.actor, e.recorded_at, e.reason)
        elif now is not None and now.active:
            out[e.job_key] = PriorityState(False)
    return out


def finished_reason(w: WorkItem) -> str | None:
    """Why a job is past needing a priority: it is cancelled or complete. None while it is open."""
    if w.status == "Cancelled" or w.permit_status == "Canceled":
        return RESOLVED_CANCELLED
    if w.court == "done":
        return RESOLVED_COMPLETE
    return None


def priority_to_resolve(
    states: dict[str, PriorityState], work_items: list[WorkItem]
) -> dict[str, tuple[WorkItem, str]]:
    """Flagged jobs that have finished: each needs a `resolved` event on record."""
    out = {}
    for w in work_items:
        st = states.get(w.job_key)
        why = finished_reason(w) if st is not None and st.active else None
        if why:
            out[w.job_key] = (w, why)
    return out


# ---- finishing work items --------------------------------------------------------------------


def latest_forecast(
    forecasts: list[Forecast], item: ItemState, decision_id: int | None, assignment_id: int | None
) -> Forecast | None:
    """The newest promise for this passage through the state and this vendor assignment."""
    mine = [
        f
        for f in forecasts
        if (f.for_status, f.for_permit_status) == (item.status, item.permit_status)
        and (f.decision_id, f.vendor_assignment_id) == (decision_id, assignment_id)
        and f.entered_at.date() >= item.first_seen_in_state
    ]
    return max(mine, key=lambda f: f.id) if mine else None


def escalation_stage(e: Escalation, item: Record | None) -> str:
    if any(s.step == "closed" for s in e.steps):
        return "closed"
    if item is not None:
        approved = item.engineering_approved
        if (
            item.status == "Engineering Approved"
            and approved is not None
            and approved >= e.raised_at.date()
        ):
            return "reapproved"
        if item.status in ("Engineering in Progress", "Engineering Redline"):
            return "with_vendor"
        if item.status == "Engineering Received":
            return "engineering_review"
    return "triaged" if any(s.step == "triaged" for s in e.steps) else "raised"


def finish(
    work_items: list[WorkItem],
    effective: dict[str, ItemState],
    records: WorkflowRecords,
    latest: dict[str, tuple[Decision, str]],
    coverers: dict[str, set[str]],
    today: date,
    markets: MarketMap | None = None,
    vendor_states: dict[str, str] | None = None,
    *,
    eligible: dict[str, set[str]] | None = None,
    priority: dict[str, PriorityState] | None = None,
    construction: dict[str, ConstructionRecord] | None = None,
    construction_rules: ConstructionRules | None = None,
    holidays: frozenset[date] = frozenset(),
    now: datetime | None = None,
    business_day_ends: time = DEFAULT_BUSINESS_DAY_ENDS,
) -> list[WorkItem]:
    """Add reassignments, forecasts, notes, decisions, coverage and re-engineering to each item."""
    chosen = latest_assignments(records.assignments)
    vendor_states = vendor_states or {}
    forecasts: dict[str, list[Forecast]] = defaultdict(list)
    for f in records.forecasts:
        forecasts[f.job_key].append(f)
    notes: dict[str, Note] = {}
    for n in sorted(records.notes, key=lambda x: x.id):
        notes[n.job_key] = n
    escalations: dict[str, Escalation] = {}
    for e in sorted(records.escalations, key=lambda x: x.id):
        escalations[e.job_key] = e
    if now is None:
        now = datetime.combine(today, time(0, 0), tzinfo=BUSINESS_TZ)
    out = []
    for w in work_items:
        it = effective.get(w.job_key)
        rec = (construction or {}).get(w.job_key)
        if rec is not None and construction_rules is not None and it is not None:
            w = _with_construction(
                w,
                it,
                rec,
                construction_rules,
                markets,
                eligible,
                today,
                holidays,
                now,
                business_day_ends,
            )
        update: dict = {}
        eng = chosen.get((w.job_key, "engineer"))
        if (
            eng is not None
            and eng.person
            and (eligible is None or eng.person in eligible["engineer"])
        ):
            update["engineer_reassigned"] = True
            update["assignment_source"] = "manager"
            if w.court == "engineer":
                update.update(assignees=[eng.person], primary_assignee=eng.person)
            elif w.court in ("vendor", "permitting", "authority"):
                update["watchers"] = [eng.person]
        perm = chosen.get((w.job_key, "permitting"))
        if (
            perm is not None
            and perm.person
            and (eligible is None or perm.person in eligible["permitting"])
        ):
            update.update(permitting_assignees=[perm.person], permitting_reassigned=True)
        elif markets is not None:
            update["permitting_assignees"] = markets.permitting_for(w.market)
        if w.job_key in vendor_states:
            update["vendor_change"] = vendor_states[w.job_key]
        dec = latest.get(w.job_key)
        vendor_assignment = chosen.get((w.job_key, "vendor"))
        if it is not None and w.court == "vendor":
            f = latest_forecast(
                forecasts.get(w.job_key, []),
                it,
                dec[0].id if dec else None,
                vendor_assignment.id if vendor_assignment else None,
            )
            if f is not None:
                update["vendor_forecast"] = f.forecast_on
                update["due_on"] = f.forecast_on
                update["due_at"] = None
                update["is_stale"] = today > f.forecast_on
        n = notes.get(w.job_key)
        if n is not None:
            update["note"] = n.text
            update["note_by"] = n.written_by
            update["latest_note_reason"] = n.reason_code
        if dec is not None:
            d, state = dec
            update.update(
                decision_id=d.id,
                decision_action=d.action,
                decision_sync=state,
                decision_by=d.decided_by,
                decision_on=d.decided_at.date(),
            )
            if d.action == SEND_BACK and it is not None and it.status == TARGET_STATUS[SEND_BACK]:
                update["redline_due"] = d.redline_due_on
                if d.redline_due_on is not None:
                    limit = end_of_business(d.redline_due_on, business_day_ends)
                    update.update(due_on=d.redline_due_on, due_at=limit, is_stale=now >= limit)
        cover = coverers.get(w.market, set())
        if cover:
            people = update.get("assignees") or update.get("watchers") or w.assignees or w.watchers
            update["covered_by"] = [p for p in people if p in cover]
        flag = (priority or {}).get(w.job_key)
        if flag is not None and flag.active and finished_reason(w) is None:
            update.update(
                priority_one=True,
                priority_by=flag.by,
                priority_at=flag.at,
                priority_reason=flag.reason,
            )
        e = escalations.get(w.job_key)
        if e is not None:
            stage = escalation_stage(e, it)
            update["escalation_id"] = e.id
            update["escalation_stage"] = stage
            update["escalation_open"] = stage not in ESC_DONE
        out.append(w.model_copy(update=update) if update else w)
    return out


def _with_construction(
    w: WorkItem,
    it: ItemState,
    rec: ConstructionRecord,
    rules: ConstructionRules,
    markets: MarketMap | None,
    eligible: dict[str, set[str]] | None,
    today: date,
    holidays: frozenset[date],
    now: datetime,
    business_day_ends: time,
) -> WorkItem:
    """Lay LP Flow's construction record over the Light Plan reading of an issued job. While Light Plan
    shows the job as issued, an open construction state decides whose move it is. When Light Plan shows
    something else (held, cancelled, reopened) the record is kept and shown as paused."""
    if not rules.enabled:
        return w
    if not eligible_for_construction(it):
        if rec.open:
            return w.model_copy(
                update={
                    "construction_state": rec.state,
                    "construction_cycle": rec.cycle,
                    "construction_paused": True,
                }
            )
        return w
    if not rec.open:  # closed out: Light Plan's own reading applies again
        return w.model_copy(
            update={"construction_state": rec.state, "construction_cycle": rec.cycle}
        )
    people = list(markets.engineers_for(w.market)) if markets is not None else []
    if w.osp_engineer_id and (eligible is None or w.osp_engineer_id in eligible["engineer"]):
        people = [w.osp_engineer_id]  # the engineer Light Plan names, before the market's
    if rec.owner and (eligible is None or rec.owner in eligible["engineer"]):
        people = [rec.owner] + [p for p in people if p != rec.owner]
    return w.model_copy(
        update=work_item_update(
            w,
            rec,
            rules,
            engineers=people,
            today=today,
            holidays=holidays,
            now=now,
            business_day_ends=business_day_ends,
        )
    )


# ---- re-engineering detected in an export ----------------------------------------------------


def detect_reengineering(prev: dict[int, Record] | None, curr: list[Record]) -> list[Record]:
    """Jobs whose engineering approved date was cleared since the last export (answer 8 of the
    December 2026 review: that is how Light Plan shows re-engineering)."""
    if prev is None:
        return []
    out = []
    for r in curr:
        old = prev.get(r.objectid)
        if (
            old is not None
            and old.engineering_approved is not None
            and r.engineering_approved is None
        ):
            out.append(r)
    return out


def custom_reason_counts(records: WorkflowRecords, since: datetime) -> list[dict]:
    """How often people typed their own reason, so common ones can join config/reasons.yaml."""
    counts: dict[tuple[str, str], int] = defaultdict(int)
    for d in records.decisions:
        if d.reason_code is None and d.reason_text and d.decided_at >= since:
            counts[(d.action, d.reason_text.strip())] += 1
    for n in records.notes:
        if n.reason_code is None and n.reason_text and n.written_at >= since:
            counts[("on_list", n.reason_text.strip())] += 1
    rows = [{"purpose": p, "text": t, "count": c} for (p, t), c in counts.items()]
    rows.sort(key=lambda r: (-r["count"], r["purpose"], r["text"]))
    return rows


def group_files(files, removed, notes=()) -> list[dict]:
    """Group a job's attached files by review round, newest round first. Each group holds the
    incoming prints and the outgoing markups of that round, oldest first. A file marked as a
    mistake stays, flagged. `files` are job_files rows, `removed` maps file id to its removal.
    `notes` are (round, decision) pairs: send-backs whose markup notes are written in words."""
    rounds: dict[int, dict] = {}
    for f in files:
        group = rounds.setdefault(
            f.review_round,
            {"round": f.review_round, "revision": None, "incoming": [], "markups": []},
        )
        if f.revision and (f.direction == "incoming" or not group["revision"]):
            group["revision"] = f.revision
        entry = {"file": f, "removal": removed.get(f.id)}
        group["incoming" if f.direction == "incoming" else "markups"].append(entry)
    for round_no, decision in notes:
        group = rounds.setdefault(
            round_no,
            {"round": round_no, "revision": None, "incoming": [], "markups": []},
        )
        group.setdefault("notes", []).append(decision)
    return [rounds[n] for n in sorted(rounds, reverse=True)]
