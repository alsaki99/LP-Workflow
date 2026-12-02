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
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from cadence.core.models import DQIssue, ItemState, Record, WorkItem
from cadence.core.vocab import DECISION_NOT_IN_EXPORT
from cadence.rules.config import Market, MarketMap
from cadence.workflow.model import (
    APPROVE,
    CONFIRMED,
    CONTRADICTED,
    ESC_DONE,
    PENDING,
    REOPEN,
    SEND_BACK,
    TARGET_STATUS,
    Cover,
    Decision,
    Escalation,
    Forecast,
    Note,
    WorkflowRecords,
)

GENESIS = "0" * 64
NO_DECISION_FROM = ("Cancelled", "Engineering On Hold")
CLOSED_PERMITS = ("Closed", "Canceled")


# ---- business days ---------------------------------------------------------------------------


def add_business_days(start: date, n: int, holidays: frozenset[date] = frozenset()) -> date:
    """The date n working days after start (Saturday, Sunday and listed holidays skipped)."""
    d = start
    left = n
    while left > 0:
        d += timedelta(days=1)
        if d.weekday() < 5 and d not in holidays:
            left -= 1
    return d


# ---- which decisions are allowed -------------------------------------------------------------


def allowed_actions(item: Record) -> list[str]:
    """What an engineer or manager may decide for a job in this state."""
    if item.status in NO_DECISION_FROM or item.permit_status in CLOSED_PERMITS:
        return []
    if item.status == "Engineering Received":
        return [APPROVE, SEND_BACK]
    if item.status == "Engineering Approved":
        if item.permit_status == "Permit Rejected":
            return [SEND_BACK, REOPEN]
        return [REOPEN]
    return []


def apply_decision(item: ItemState, d: Decision) -> ItemState:
    """The job as Light Plan will show it once the decision is applied (docs/LP_BOT.md)."""
    day = d.decided_at.date()
    update: dict = {
        "status": TARGET_STATUS[d.action],
        "first_seen_in_state": day,
        "first_seen_is_baseline": False,
    }
    if d.action == APPROVE:
        update["engineering_approved"] = day
    elif d.action == SEND_BACK:
        update["internal_redline"] = day
    elif d.action == REOPEN:
        update["engineering_approved"] = None
        update["engineering_in_progress"] = day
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
    target = TARGET_STATUS[d.action]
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
                        f"Decision {last.id} ({last.action}) expected '{TARGET_STATUS[last.action]}' "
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
        merged.markets[code] = Market(m.code, m.name, m.region, m.engineers + tuple(extra[code]))
    return merged, {k: set(v) for k, v in extra.items()}


# ---- finishing work items --------------------------------------------------------------------


def latest_forecast(forecasts: list[Forecast], item: Record) -> Forecast | None:
    """The newest forecast entered while the job was in the state it is in now."""
    mine = [
        f
        for f in forecasts
        if (f.for_status, f.for_permit_status) == (item.status, item.permit_status)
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
) -> list[WorkItem]:
    """Add forecasts, notes, decisions, coverage and re-engineering to each work item."""
    forecasts: dict[str, list[Forecast]] = defaultdict(list)
    for f in records.forecasts:
        forecasts[f.job_key].append(f)
    notes: dict[str, Note] = {}
    for n in sorted(records.notes, key=lambda x: x.id):
        notes[n.job_key] = n
    escalations: dict[str, Escalation] = {}
    for e in sorted(records.escalations, key=lambda x: x.id):
        escalations[e.job_key] = e
    out = []
    for w in work_items:
        it = effective.get(w.job_key)
        update: dict = {}
        if it is not None and w.court == "vendor":
            f = latest_forecast(forecasts.get(w.job_key, []), it)
            if f is not None:
                update["vendor_forecast"] = f.forecast_on
                update["is_stale"] = today > f.forecast_on
        n = notes.get(w.job_key)
        if n is not None:
            update["note"] = n.text
            update["note_by"] = n.written_by
        dec = latest.get(w.job_key)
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
        cover = coverers.get(w.market, set())
        if cover:
            update["covered_by"] = [p for p in (w.assignees or w.watchers) if p in cover]
        e = escalations.get(w.job_key)
        if e is not None:
            stage = escalation_stage(e, it)
            update["escalation_id"] = e.id
            update["escalation_stage"] = stage
            update["escalation_open"] = stage not in ESC_DONE
        out.append(w.model_copy(update=update) if update else w)
    return out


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
