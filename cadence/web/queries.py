"""Query logic shared by the JSON API and the HTML pages, so their numbers always match."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from cadence.core.models import DQIssue, User, WorkItem
from cadence.core.vocab import COURTS, ENG_STATUSES, NO_ENGINEER_FOR_MARKET, PERMIT_STATUSES
from cadence.format import fmt_datetime, fmt_due_at
from cadence.rules.aging import end_of_business
from cadence.rules.config import AppConfig, IntakeRules
from cadence.rules.stages import COMPLETE, FLAG_TEXT, STAGE_IDS, STAGES, StageInfo, route_for
from cadence.rules.workitems import (
    can_view_item,
    oldest,
    priority_first,
    queue_for,
    sort_queue,
    visible_markets,
)
from cadence.services import DataView
from cadence.store.state import history
from cadence.store.tables import DQIssueRow, ImportRow, SnapshotRecord
from cadence.workflow import construction as wc
from cadence.workflow.logic import add_business_days, allowed_actions, latest_assignments
from cadence.workflow.management import (
    event_history,
    intake_market,
    latest_events,
    voided_decisions,
)
from cadence.workflow.model import (
    ACTION_LABELS,
    ACTION_PAST,
    APPROVE,
    APPROVE_PERMIT,
    AS_BUILTS,
    C_FIELD_CHANGE,
    CONSTRUCTION_LABELS,
    CONSTRUCTION_PAST,
    CONSTRUCTION_STATE_LABELS,
    CS_CLOSED,
    DELIVERY_ACTIONS,
    ESC_STAGE_LABELS,
    ESC_STAGES,
    FLAG_LABELS,
    ISSUE_PERMIT,
    OUTCOME_LABELS,
    PENDING,
    RECEIVE_AS_BUILTS,
    RECORD_ACTIONS,
    RECORDED,
    REFILE_PERMIT,
    REJECT_PERMIT,
    REOPEN,
    ROLE_LABELS,
    ROUTE_LABELS,
    SEND_BACK,
    SUBMIT_DRAWINGS,
    SUBMIT_PERMIT,
    SYNC_LABELS,
    TARGET_STATUS,
    UPDATES_WITH_REASON,
    split_as_builts_note,
)

PAGE_SIZE = 50
NO_VENDOR_FILTER = "(No vendor)"


def markets_of(view: DataView, cfg: AppConfig):
    """markets.yaml plus coverage added by managers (falls back to the file before any import)."""
    return view.markets if view.markets is not None else cfg.markets


@dataclass
class QueueFilters:
    tab: str = "actions"
    market: str | None = None
    vendor: str | None = None
    action: str | None = None
    stale: str = "all"  # only | hide | all
    priority: str | None = None  # only | hide (Priority One)
    q: str | None = None
    court: str | None = None
    stage: str | None = None
    engineer: str | None = None
    project: str | None = None  # job ID parts (MARKET.PROJECT.SEGMENT.SECTION.LETTER)
    segment: str | None = None
    section: str | None = None
    letter: str | None = None
    # "More filters" (M2)
    permitting: str | None = None  # a permitting member
    status: str | None = None  # engineering status as LP Flow sees it
    permit: str | None = None  # permit status
    town: str | None = None
    decision: str | None = None  # pending | contradicted | any
    reeng: str | None = None  # open | any
    older: int | None = None  # waiting longer than this many days
    received_from: date | None = None
    received_to: date | None = None
    assigned: str | None = None  # none | reassigned

    @classmethod
    def clean(
        cls,
        tab=None,
        market=None,
        vendor=None,
        action=None,
        stale=None,
        priority=None,
        q=None,
        court=None,
        stage=None,
        engineer=None,
        project=None,
        segment=None,
        section=None,
        letter=None,
        permitting=None,
        status=None,
        permit=None,
        town=None,
        decision=None,
        reeng=None,
        older=None,
        received_from=None,
        received_to=None,
        assigned=None,
    ):
        def blank(v):
            return v.strip() if isinstance(v, str) and v.strip() else None

        def part(v, width=0):
            """A job ID part as typed: case and padding do not matter ("4" finds segment 004)."""
            v = blank(v)
            if v is None:
                return None
            v = v.upper()
            return v.zfill(width) if width and v.isdigit() else v

        return cls(
            tab=tab if tab in ("actions", "waiting") else "actions",
            market=blank(market),
            vendor=blank(vendor),
            action=blank(action),
            stale=stale if stale in ("only", "hide", "all") else "all",
            priority=priority if priority in ("only", "hide") else None,
            q=blank(q),
            court=court if court in COURTS or court == "any" else None,
            stage=stage if stage in (*STAGE_IDS, COMPLETE) else None,
            engineer=blank(engineer),
            project=part(project),
            segment=part(segment, 3),
            section=part(section, 4),
            letter=part(letter),
            permitting=blank(permitting),
            status=status if status in ENG_STATUSES else None,
            permit=permit if permit in PERMIT_STATUSES else None,
            town=blank(town),
            decision=decision if decision in ("pending", "contradicted", "any") else None,
            reeng=reeng if reeng in ("open", "any") else None,
            older=_whole(older),
            received_from=_day(received_from),
            received_to=_day(received_to),
            assigned=assigned if assigned in ("none", "reassigned") else None,
        )

    @classmethod
    def from_query(cls, query) -> QueueFilters:
        """From a page's query string (any mapping); unknown keys are ignored."""
        return cls.clean(**{k: query.get(k) for k in PARAM_NAMES if query.get(k) is not None})

    def as_query(self) -> dict[str, str]:
        d = {"tab": self.tab, "stale": self.stale}
        for k in PARAM_NAMES[2:]:
            v = getattr(self, k)
            if v is not None and v != "":
                d[k] = v.isoformat() if isinstance(v, date) else str(v)
        return d

    @property
    def more(self) -> bool:
        """Is any filter from the "More filters" fold in use?"""
        return any(getattr(self, k) is not None for k in MORE_FILTERS)


# Every list query parameter. tab and stale are always present; the rest only when set.
PARAM_NAMES = (
    "tab", "stale", "priority", "market", "vendor", "action", "q", "court", "stage", "engineer",
    "project", "segment", "section", "letter",
    "permitting", "status", "permit", "town", "decision", "reeng", "older",
    "received_from", "received_to", "assigned",
)  # fmt: skip
MORE_FILTERS = PARAM_NAMES[14:]


def _whole(v) -> int | None:
    try:
        n = int(str(v).strip())
    except (TypeError, ValueError):
        return None
    return n if 0 <= n <= 10000 else None


def _day(v) -> date | None:
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v).strip())
    except (TypeError, ValueError):
        return None


@dataclass
class QueueResult:
    items: list[WorkItem]
    tab_items: list[WorkItem]
    counts_by_action: dict[str, int]
    tab_counts: dict[str, int]
    markets: list[str]
    vendors: list[str]
    actions: list[str]
    projects: list[str] = field(default_factory=list)
    letters: list[str] = field(default_factory=list)
    statuses: list[str] = field(default_factory=list)
    permits: list[str] = field(default_factory=list)
    towns: list[str] = field(default_factory=list)
    permitting_people: list[str] = field(default_factory=list)
    engineers: list[str] = field(default_factory=list)


def user_queue(
    user: User, view: DataView, cfg: AppConfig, f: QueueFilters, *, all_jobs: bool = False
) -> QueueResult:
    mine = markets_of(view, cfg)
    allowed = visible_markets(user, mine)
    tabs = {t: queue_for(user, view.work_items, t) for t in ("actions", "waiting")}
    if allowed is not None:
        tabs = {
            t: [w for w in items if w.market in allowed or can_view_item(user, w, mine)]
            for t, items in tabs.items()
        }
    base = tabs[f.tab]
    if all_jobs:
        base = sort_queue([w for w in view.work_items if can_view_item(user, w, mine)])
        if f.court and f.court != "any":
            base = [w for w in base if w.court == f.court]
        if f.stage:
            base = [w for w in base if w.stage == f.stage]
    elif (f.court or f.stage) and user.sees_everything:
        # managers can open any court or stage, including hold and done
        pool = [w for w in view.work_items if w.court not in ("excluded",) or f.court == "excluded"]
        if f.court == "any":  # all active work: everything except finished and excluded jobs
            pool = [w for w in pool if w.court != "done"]
        elif f.court:
            pool = [w for w in pool if w.court == f.court]
        if f.stage:
            pool = [w for w in pool if w.stage == f.stage]
        base = sort_queue(pool)
    else:
        if f.court and f.court != "any":
            base = [w for w in base if w.court == f.court]
        if f.stage:
            base = [w for w in base if w.stage == f.stage]
    if f.engineer and user.sees_everything:  # a manager looking at one engineer
        base = [w for w in base if f.engineer in w.assignees or f.engineer in w.watchers]
    out = base
    if f.market:
        out = [w for w in out if w.market == f.market]
    if f.vendor:
        out = [w for w in out if (w.vendor or NO_VENDOR_FILTER) == f.vendor]
    if f.action:
        out = [w for w in out if w.action == f.action]
    if f.permitting:
        out = [w for w in out if f.permitting in w.permitting_assignees]
    if f.status:
        out = [w for w in out if w.status == f.status]
    if f.permit:
        out = [w for w in out if w.permit_status == f.permit]
    if f.town:
        out = [w for w in out if (w.municipality or "") == f.town]
    if f.decision == "any":
        out = [w for w in out if w.decision_id is not None]
    elif f.decision:
        out = [w for w in out if f.decision in (w.decision_sync, w.vendor_change)]
    if f.reeng == "open":
        out = [w for w in out if w.escalation_open]
    elif f.reeng == "any":
        out = [w for w in out if w.escalation_id is not None]
    if f.older is not None:
        out = [w for w in out if w.age_days is not None and w.age_days > f.older]
    if f.received_from:
        out = [w for w in out if w.received_on and w.received_on >= f.received_from]
    if f.received_to:
        out = [w for w in out if w.received_on and w.received_on <= f.received_to]
    if f.assigned == "none":
        out = [w for w in out if is_unassigned(w)]
    elif f.assigned == "reassigned":
        out = [
            w for w in out if w.engineer_reassigned or w.permitting_reassigned or w.vendor_change
        ]
    for attr, want in (
        ("project", f.project),
        ("segment", f.segment),
        ("section", f.section),
        ("permit_letter", f.letter),
    ):
        if want:
            out = [w for w in out if (getattr(w, attr) or "").upper() == want]
    if f.priority == "only":
        out = [w for w in out if w.priority_one]
    elif f.priority == "hide":
        out = [w for w in out if not w.priority_one]
    if f.stale == "only":
        out = [w for w in out if w.is_stale]
    elif f.stale == "hide":
        out = [w for w in out if not w.is_stale]
    if f.q:
        text = clean_job_query(f.q) if all_jobs else f.q
        exact = (
            [w for w in out if text.lower() in (w.job_id.lower(), w.job_key.lower())]
            if all_jobs
            else []
        )
        out = exact or [w for w in out if matches_text(w, text)]
    return QueueResult(
        items=out,
        tab_items=base,
        counts_by_action=dict(Counter(w.action for w in out).most_common()),
        tab_counts={t: len(v) for t, v in tabs.items()},
        markets=sorted({w.market for w in base}),
        vendors=sorted({w.vendor or NO_VENDOR_FILTER for w in base}),
        actions=sorted({w.action for w in base}),
        projects=sorted({w.project for w in base if w.project}),
        letters=sorted({w.permit_letter for w in base if w.permit_letter}),
        statuses=sorted({w.status for w in base}),
        permits=sorted({w.permit_status for w in base}),
        towns=sorted({w.municipality for w in base if w.municipality}),
        permitting_people=sorted({p for w in base for p in w.permitting_assignees}),
        engineers=sorted({p for w in base for p in (w.assignees or w.watchers)}),
    )


def matches_text(w: WorkItem, needle: str) -> bool:
    """Job ID, town, vendor, permit number or who it waits on contains the text, ignoring case."""
    n = needle.strip().lower()
    return bool(n) and any(
        n in (v or "").lower()
        for v in (
            w.job_key,
            w.job_id,
            w.project_title,
            w.municipality,
            w.vendor,
            w.permit_number,
            w.waiting_on,
        )
    )


def work_item_json(w: WorkItem, cfg: AppConfig) -> dict:
    d = w.model_dump(mode="json")
    d["primary_assignee_name"] = _name(cfg, w.primary_assignee)
    return d


def _name(cfg: AppConfig, uid: str | None) -> str | None:
    if uid is None:
        return None
    u = cfg.users.get(uid)
    return u.name if u else uid


@dataclass
class EngineerRow:
    user_id: str
    name: str
    actions: int = 0
    stale: int = 0
    oldest_days: int | None = None
    oldest_at_least: bool = False
    waiting: int = 0
    oldest_business: bool = False
    # `stale` is the board's "Late": every open job of theirs past due. It splits into jobs the
    # engineer is reviewing now and jobs waiting on someone else (vendor, permitting, authority).
    late_reviewing: int = 0
    late_waiting: int = 0


@dataclass
class ManagerSummary:
    engineers: list[EngineerRow]
    court_by_market: dict[str, dict[str, int]]
    markets: list[str]
    unassigned: int
    exceptions_by_code: dict[str, int]
    totals: dict[str, int] = field(default_factory=dict)
    pipeline: list[dict] = field(default_factory=list)
    vendors: list[dict] = field(default_factory=list)
    attention: dict[str, int] = field(default_factory=dict)


def manager_summary(
    view: DataView, cfg: AppConfig, today: date, *, market: str | None = None
) -> ManagerSummary:
    rows = []
    late = {r["id"]: r for r in workload(view, cfg, BoardFilters())["rows"]}
    for u in sorted(cfg.users.with_role("engineer"), key=lambda u: u.name):
        acts = queue_for(u, view.work_items, "actions")
        first = oldest(acts)
        mine_late = late.get(u.id, {})
        rows.append(
            EngineerRow(
                user_id=u.id,
                name=u.name,
                actions=len(acts),
                stale=mine_late.get("late", 0),
                late_reviewing=mine_late.get("late_reviewing", 0),
                late_waiting=mine_late.get("late_waiting", 0),
                oldest_days=first.age_days if first else None,
                oldest_at_least=first.age_is_at_least if first else False,
                oldest_business=bool(first and first.age_unit == "business_days"),
                waiting=len(queue_for(u, view.work_items, "waiting")),
            )
        )
    grid: dict[str, dict[str, int]] = defaultdict(lambda: {c: 0 for c in COURTS})
    for w in view.work_items:
        grid[w.market][w.court] += 1
    unassigned = sum(1 for i in view.computed_issues if i.code == NO_ENGINEER_FOR_MARKET)
    courts = Counter(w.court for w in view.work_items)
    pipeline = []
    for st in STAGES:
        here = [w for w in view.work_items if w.stage == st.id]
        flags = Counter(w.stage_flag for w in here if w.stage_flag)
        flag_key = {"review": "redline", "issued": "awaiting_issue"}.get(st.id)
        pipeline.append(
            {
                "id": st.id,
                "label": st.label,
                "owner": st.owner,
                "count": len(here),
                "stale": sum(1 for w in here if w.is_stale),
                "flag_count": (
                    flags.get(flag_key, 0)
                    + (flags.get("permit_rejected", 0) if st.id == "review" else 0)
                    if flag_key
                    else 0
                ),
                "flag_text": (
                    "With a redline or a permit rejection"
                    if st.id == "review"
                    else FLAG_TEXT.get(flag_key, "")
                    if flag_key
                    else ""
                ),
                # Who actually holds the jobs at this stop. At Engineering review some are with
                # engineering and some are redlines with the vendor; a manager needs both numbers.
                "by_court": [
                    {
                        "court": c,
                        "count": n,
                        "late": sum(1 for w in here if w.court == c and w.is_stale),
                    }
                    for c, n in Counter(w.court for w in here).most_common()
                ],
            }
        )
    return ManagerSummary(
        engineers=rows,
        court_by_market={m: dict(grid[m]) for m in sorted(grid)},
        markets=sorted(grid),
        unassigned=unassigned,
        exceptions_by_code=dict(sorted(Counter(i.code for i in view.all_issues).items())),
        totals={c: courts.get(c, 0) for c in COURTS} | {"items": len(view.work_items)},
        pipeline=pipeline,
        vendors=vendor_rows(view.work_items),
        attention=attention(view, cfg, today, market=market),
    )


def attention(
    view: DataView, cfg: AppConfig, today: date, *, market: str | None = None
) -> dict[str, int]:
    """The few numbers a manager acts on first, for the top of the Team page."""
    open_items = [w for w in view.work_items if w.court not in ("done", "excluded")]
    return {
        "todo": todo_count(view, cfg, today, market=market),
        "late_engineer": sum(1 for w in open_items if w.court == "engineer" and w.is_stale),
        "late_vendor": sum(1 for w in open_items if w.court == "vendor" and w.is_stale),
        "waiting_light_plan": sum(
            1 for w in open_items if PENDING in (w.decision_sync, w.vendor_change)
        ),
        "light_plan_disagrees": sum(
            1 for i in view.computed_issues if i.code == "DECISION_NOT_IN_EXPORT"
        ),
        "reengineering_open": sum(1 for w in open_items if w.escalation_open),
    }


class NotFound(Exception):
    pass


class Forbidden(Exception):
    pass


def item_detail(s: Session, user: User, view: DataView, cfg: AppConfig, job_key: str) -> dict:
    w = view.by_key.get(job_key)
    it = view.items.get(job_key)
    if w is None or it is None:
        raise NotFound(job_key)
    if not can_view_item(user, w, markets_of(view, cfg)):
        raise Forbidden(job_key)
    eff = view.effective.get(job_key, it)
    cls = cfg.rules.classify(eff)
    superseded = []
    if it.superseded_ids and view.import_id is not None:
        for r in s.scalars(
            select(SnapshotRecord).where(
                SnapshotRecord.import_id == view.import_id,
                SnapshotRecord.objectid.in_(it.superseded_ids),
            )
        ):
            superseded.append(
                {
                    "objectid": r.objectid,
                    "status": r.status,
                    "permit_status": r.permit_status,
                    "last_edited_date": r.last_edited_date,
                }
            )
    events = [e for e in history(s, it.job_id) if e.objectid == it.objectid or "#" not in job_key]
    basis_text = {
        "none": "No age for this state",
        "first_seen_in_state": "Time in current state",
        "construction": "Time in the current construction state",
    }.get(w.age_basis, f"Since {w.age_basis.removeprefix('field:').replace('_', ' ')}")
    issues = [i for i in view.all_issues if i.objectid == it.objectid]
    return {
        "work_item": w,
        "item": it,
        "why": wc.explain(view.construction[job_key])
        if w.rule_id and w.rule_id.startswith("C-") and job_key in view.construction
        else cfg.rules.explain(eff, cls),
        "why_plain": wc.explain(view.construction[job_key])
        if w.rule_id and w.rule_id.startswith("C-") and job_key in view.construction
        else cfg.rules.explain(eff, cls, plain=True),
        "age_basis_text": basis_text,
        "assignees": [(uid, _name(cfg, uid)) for uid in w.assignees],
        "watchers": [(uid, _name(cfg, uid)) for uid in w.watchers],
        "superseded": superseded,
        "events": events,
        "issues": issues,
        "route": route_for(
            StageInfo(w.stage, w.stage_flag),
            view.construction[job_key].state if job_key in view.construction else None,
        ),
        "effective": eff,
    } | workflow_detail(user, view, cfg, w, eff)


# ---- workflow: decisions, forecasts, notes, coverage, re-engineering ---------------------------


def assignment_text(a, cfg: AppConfig) -> str:
    """One line for a reassignment in the job's record."""
    if a.person is None:
        text = "Vendor change withdrawn" if a.role == "vendor" else "Back to the market's people"
    elif a.role == "vendor":
        text = f"To {a.person}"
    else:
        u = cfg.users.get(a.person)
        text = f"To {u.name if u else a.person}"
    return text + (f". {a.reason}" if a.reason else "")


def can_act(user: User, w: WorkItem, markets) -> bool:
    """The people who may record a note on this job."""
    return can_decide(user, w, markets) or can_vendor_update(user, w) or can_permit_update(user, w)


def can_decide(user: User, w: WorkItem, markets) -> bool:
    return user.has_role("manager", "admin") or (
        user.has_role("engineer")
        and (
            user.id in w.assignees
            or user.id in w.watchers
            or w.market in markets.markets_for(user.id)
        )
    )


def can_vendor_update(user: User, w: WorkItem) -> bool:
    return w.court == "vendor" and (
        user.has_role("manager", "admin") or (user.has_role("vendor") and user.vendor == w.vendor)
    )


def can_permit_update(user: User, w: WorkItem) -> bool:
    return w.court in ("permitting", "authority") and (
        user.has_role("manager", "admin")
        or (user.has_role("permitting") and user.id in w.permitting_assignees)
    )


def permit_recorder_line(user: User, w: WorkItem, cfg: AppConfig) -> str:
    """For a permitting person who cannot update this job: who records its permit events for now
    (config `intake.permit_events_recorded_by`), so an empty actions area never looks broken."""
    if (
        not user.has_role("permitting")
        or user.has_role("engineer", "manager", "admin")
        or w.court not in ("permitting", "authority")
        or can_permit_update(user, w)
    ):
        return ""
    by = cfg.rules.intake.permit_events_recorded_by
    names = {u.id: u.name for u in cfg.users.users.values()}
    if "engineer" in by:
        who = responsible_engineer(w)
        return "The engineer records permit events for now" + (
            f": {names.get(who, who)}" if who else ""
        )
    if "vendor" in by:
        return "The vendor records permit events for now" + (f": {w.vendor}" if w.vendor else "")
    return ""


def find_job_matches(user: User, view: DataView, cfg: AppConfig, text: str) -> list[WorkItem]:
    """Jobs the person may see whose ID is exactly this (any case, any stray punctuation).
    Duplicate-active rows share one ID, so more than one can match."""
    q = clean_job_query(text).strip().casefold()
    if not q:
        return []
    markets = markets_of(view, cfg)
    return [
        w
        for w in view.work_items
        if q in (w.job_id.casefold(), w.job_key.casefold()) and can_view_item(user, w, markets)
    ]


DELIVERY_FROM = ("Engineering in Progress", "Engineering Redline", "Engineering Received")
PERMIT_TRANSITIONS = {
    "Not Started": (SUBMIT_PERMIT,),
    "Permit Submitted": (APPROVE_PERMIT, REJECT_PERMIT),
    "Permit Approved": (ISSUE_PERMIT,),
}


def responsible_engineer(w: WorkItem) -> str | None:
    """The one engineer answerable for a job: the person a manager gave it to, otherwise the
    market's primary engineer. Other engineers in the market (and cover) can still decide, but a
    delivery or an outside permit event is recorded by one named person."""
    people = w.assignees or w.watchers
    return people[0] if people else None


def can_record_outside(
    user: User, w: WorkItem, intake: IntakeRules, markets, *, permit: bool
) -> bool:
    """May this person record something that happened outside LP Flow (a delivery, a permit event)
    without being the party it happened to? Managers always. Deliveries: only the job's
    responsible engineer, while config allows it. Permit events (pilot): any engineer who can see
    the job, and the job's own vendor, as far as `intake.permit_events_recorded_by` lists them."""
    if user.has_role("manager", "admin"):
        return True
    if permit:
        by = intake.permit_events_recorded_by
        if "engineer" in by and user.has_role("engineer") and can_view_item(user, w, markets):
            return True
        return bool(
            "vendor" in by and user.has_role("vendor") and user.vendor and user.vendor == w.vendor
        )
    return (
        intake.engineer_records_deliveries
        and user.has_role("engineer")
        and responsible_engineer(w) == user.id
    )


def natural_recorder(user: User, w: WorkItem, action: str) -> bool:
    """Is this person the party the event belongs to (the vendor for a delivery, permitting for a
    permit event)? They record it as themselves, not on someone's behalf."""
    if action in DELIVERY_ACTIONS:
        if action == RECEIVE_AS_BUILTS and w.gdb_due_at is not None and w.stage == "issued":
            return can_vendor_update(user, w) or bool(
                user.has_role("vendor") and user.vendor and user.vendor == w.vendor
            )
        return can_vendor_update(user, w)
    return can_permit_update(user, w)


def record_block_reason(w: WorkItem, eff) -> str | None:
    """Why nothing can be recorded on this job at all, in words for the person."""
    if w.court == "excluded" or eff.status == "Cancelled" or eff.permit_status == "Canceled":
        return "This job is cancelled, so nothing more can be recorded on it."
    if w.court == "on_hold":
        return (
            "This job is on hold. Ask a manager to take it off hold in Light Plan before "
            "recording anything on it."
        )
    return None


def job_actions(
    user: User,
    w: WorkItem,
    markets,
    eff,
    workflow_owned: bool,
    intake: IntakeRules | None = None,
) -> list[str]:
    intake = intake or IntakeRules()
    actions = allowed_actions(eff) if can_decide(user, w, markets) else []
    if not workflow_owned:
        return actions
    if w.court == "on_hold":
        return []
    # GDBs are due after permit approval, before the permit is issued: the receipt form is open then too
    gdb_open = w.gdb_due_at is not None and w.gdb_received_on is None and w.stage == "issued"
    if can_vendor_update(user, w):
        if w.stage == "gdbs":
            actions.append(RECEIVE_AS_BUILTS)
        elif eff.status in ("Engineering in Progress", "Engineering Redline"):
            actions.append(SUBMIT_DRAWINGS)
    elif gdb_open and user.has_role("vendor") and user.vendor and user.vendor == w.vendor:
        actions.append(RECEIVE_AS_BUILTS)
    if can_permit_update(user, w):
        actions.extend(PERMIT_TRANSITIONS.get(eff.permit_status, ()))
    if w.court == "excluded":
        return actions
    # The engineer (or a manager) recording a delivery or a permit event for the party it belongs to.
    if can_record_outside(user, w, intake, markets, permit=False):
        extra = []
        if (
            w.stage in ("gdbs", "construction") or gdb_open
        ):  # an open construction record awaits too
            extra.append(RECEIVE_AS_BUILTS)
        elif eff.status in DELIVERY_FROM:
            extra.append(SUBMIT_DRAWINGS)
        actions.extend(a for a in extra if a not in actions)
    if (
        intake.allow_inhouse_refile
        and eff.status == "Engineering Approved"
        and eff.permit_status == "Permit Rejected"
        and can_decide(user, w, markets)
        and REFILE_PERMIT not in actions
    ):
        actions.append(REFILE_PERMIT)
    if can_record_outside(user, w, intake, markets, permit=True) and w.court in (
        "permitting",
        "authority",
    ):
        actions.extend(a for a in PERMIT_TRANSITIONS.get(eff.permit_status, ()) if a not in actions)
    return actions


def stamp(when) -> str:
    """A time for a sentence, in the same style as the rest of the pages (Eastern)."""
    return fmt_datetime(when)


def outside_party(action: str, w: WorkItem) -> str:
    """Who an outside event belongs to, so it stays visible when an engineer records it."""
    if action in DELIVERY_ACTIONS:
        return w.vendor or "the vendor"
    if action == SUBMIT_PERMIT:
        return "Permitting"
    return f"Permit authority for {w.municipality}" if w.municipality else "Permit authority"


def recorder_word(cfg: AppConfig, user_id: str) -> str:
    """How the history names someone who recorded an outside event for another party."""
    u = cfg.users.get(user_id)
    if u is not None and u.has_role("vendor") and not u.has_role("engineer", "manager", "admin"):
        return "the vendor"
    return "the engineer"


def delivery_text(d) -> str:
    """One line for a delivery: what, from whom, when it arrived and when it was entered."""
    contents, note = split_as_builts_note(d.note) if d.kind == AS_BUILTS else (None, d.note)
    what = ", ".join(x for x in (d.vendor, d.reference if d.reference != contents else None) if x)
    if contents:
        what = f"{contents} from {what}" if what else contents
    out = f"{what}. Arrived {stamp(d.received_at)}; entered {stamp(d.recorded_at)}."
    if note:
        out += f" {note}"
    return out


def received_label(d, delivery) -> str:
    """The history title of a decision: "As-builts received", "GDB received" and so on."""
    if d.action == RECEIVE_AS_BUILTS and delivery is not None:
        contents, _ = split_as_builts_note(delivery.note)
        if contents:
            return f"{contents} received"
    return ACTION_PAST[d.action]


def decision_detail(d, delivery, w: WorkItem) -> str:
    """The words next to a decision: its reason, plus the reference and real date of an outside event."""
    parts = [". ".join(x for x in (d.reason_code, d.reason_text) if x)]
    if delivery is not None:
        parts = [delivery_text(delivery)]
        if delivery.flags:
            parts.append(
                "Flagged for a manager: " + "; ".join(FLAG_LABELS[f] for f in delivery.flags) + "."
            )
    elif d.action == SEND_BACK and d.reference:
        parts.append(f"Markup notes: {d.reference}")
    elif d.reference or d.effective_at:
        bits = []
        if d.reference:
            bits.append(f"Reference {d.reference}")
        if d.effective_at:
            bits.append(f"effective {stamp(d.effective_at)}")
        parts.append(", ".join(bits) + ".")
    return " ".join(p for p in parts if p)


def redline_due(cfg: AppConfig, eff, today: date) -> date:
    """When a redline sent back today is due: the redline rule's threshold (2 business days)."""
    probe = eff.model_copy(update={"status": TARGET_STATUS[SEND_BACK], "internal_redline": today})
    c = cfg.rules.classify(probe)
    n = c.stale_days if c.stale_days is not None else cfg.rules.default_stale_days
    if (c.age_unit or cfg.rules.age_unit) == "business_days":
        return add_business_days(today, n, cfg.rules.holidays)
    return today + timedelta(days=n)


PRIORITY_EVENT_LABELS = {
    "set": "Priority One set",
    "clear": "Priority One cleared",
    "resolved": "Priority One ended",
}


def gdb_panel(view: DataView, w: WorkItem) -> dict | None:
    """The job's GDB clock in words, or None when the job has none (docs/DECISIONS.md, 2026-12-18)."""
    g = view.gdb.get(w.job_key)
    if g is None:
        return None
    vendor = g.vendor or "the vendor"
    return {
        "vendor": vendor,
        "due": fmt_due_at(g.due_at),
        "approved_on": g.approved_on,
        "received_on": g.received_on,
        "late": g.late,
        "days_late": g.days_late,
        "on_time": g.on_time,
    }


def workflow_detail(user: User, view: DataView, cfg: AppConfig, w: WorkItem, eff) -> dict:
    markets = markets_of(view, cfg)
    acting = can_act(user, w, markets)
    actions = job_actions(user, w, markets, eff, view.workflow_owned, cfg.rules.intake)
    history = list(reversed(view.decisions.get(w.job_key, [])))
    voided = voided_decisions(view.records)
    latest_markup_notes = (
        history[0].reference
        if history and history[0].action == SEND_BACK and history[0].id not in voided
        else None
    )
    escalation = next(
        (e for e in reversed(view.records.escalations) if e.job_key == w.job_key), None
    )
    market = markets.markets.get(w.market)
    forecasts = [f for f in view.records.forecasts if f.job_key == w.job_key]
    notes = [n for n in view.records.notes if n.job_key == w.job_key]
    by_decision = {d.decision_id: d for d in view.records.deliveries if d.decision_id}
    timeline = [
        {
            "at": d.decided_at,
            "what": received_label(d, by_decision.get(d.id))
            + (" (corrected)" if d.id in voided else ""),
            "by": d.decided_by,
            "detail": decision_detail(d, by_decision.get(d.id), w),
            "sub": " ".join(
                x
                for x in (
                    SYNC_LABELS.get(w.decision_sync or "")
                    if d.id == w.decision_id
                    else (
                        "Due back "
                        + fmt_due_at(end_of_business(d.redline_due_on, cfg.rules.business_day_ends))
                        if d.redline_due_on
                        else ""
                    ),
                    f"Recorded by {recorder_word(cfg, d.decided_by)} for an outside event. Responsible: {outside_party(d.action, w)}."
                    if d.via
                    else "",
                )
                if x
            ),
            "due": end_of_business(d.redline_due_on, cfg.rules.business_day_ends)
            if d.redline_due_on
            else None,
            "decision": True,
        }
        for d in history
    ]
    timeline += [
        {
            "at": e.recorded_at,
            "what": {
                "void": "Decision corrected",
                "review": "Correction requested",
                "resolve": "Correction review resolved",
            }[e.action],
            "by": e.actor,
            "detail": e.context.get("reason"),
        }
        for e in event_history(view.records, "correction", w.job_key)
    ]
    # A repeat of the revision already under review changes nothing, but it is part of the record.
    timeline += [
        {
            "at": d.recorded_at,
            "what": "Delivery repeated",
            "by": d.recorded_by,
            "detail": delivery_text(d),
            "sub": OUTCOME_LABELS[d.outcome],
        }
        for d in view.records.deliveries
        if d.job_key == w.job_key and not d.decision_id
    ]
    timeline += [
        {
            "at": f.entered_at,
            "what": "Vendor forecast",
            "by": f.entered_by,
            "forecast": f.forecast_on,
            "sub": f"While {f.for_status.lower()}",
        }
        for f in forecasts
    ]
    timeline += [
        {"at": n.written_at, "what": "Note", "by": n.written_by, "detail": n.text} for n in notes
    ]
    assignments = [a for a in view.records.assignments if a.job_key == w.job_key]
    timeline += [
        {
            "at": a.assigned_at,
            "what": f"{ROLE_LABELS[a.role]} reassigned",
            "by": a.assigned_by,
            "detail": assignment_text(a, cfg),
        }
        for a in assignments
    ]
    timeline += [
        {
            "at": e.recorded_at,
            "what": PRIORITY_EVENT_LABELS[e.kind],
            "by": e.actor,
            "detail": e.reason or "",
        }
        for e in view.records.priority_events
        if e.job_key == w.job_key
    ]
    timeline += [
        {
            "at": e.recorded_at,
            "what": CONSTRUCTION_PAST[e.kind]
            + (f" (field change {e.cycle})" if e.cycle and e.kind != C_FIELD_CHANGE else ""),
            "by": e.actor,
            "detail": construction_event_text(e, cfg),
            "sub": "Recorded by the engineer for someone else." if e.via else "",
        }
        for e in view.records.construction_events
        if e.job_key == w.job_key
    ]
    timeline.sort(key=lambda r: r["at"], reverse=True)
    manager = user.has_role("manager", "admin")
    return {
        "timeline": timeline,
        "can_prioritize": manager and w.court not in ("done", "excluded"),
        "can_assign": manager,
        "assign_engineers": sorted(cfg.users.with_role("engineer"), key=lambda u: u.name)
        if manager
        else [],
        "assign_permitting": sorted(cfg.users.with_role("permitting"), key=lambda u: u.name)
        if manager
        else [],
        "assign_vendors": known_vendors(view) if manager else [],
        "lp_vendor": view.items[w.job_key].vendor if w.job_key in view.items else None,
        "role_labels": ROLE_LABELS,
        "can_act": acting,
        "actions": [(a, ACTION_LABELS[a], a in UPDATES_WITH_REASON) for a in actions],
        "action_past": ACTION_PAST,
        "as_builts_contents": cfg.rules.intake.as_builts_contents,
        "reasons": cfg.reasons,
        "seen_decision": history[0].id if history else "",
        "decision_history": history,
        "latest_markup_notes": latest_markup_notes,
        "can_flag": user.has_role("engineer") and w.court not in ("excluded",),
        "job_flags": [
            e
            for e in reversed(list(latest_events(view.records, "followup").values()))
            if e.context.get("kind") == "flag"
            and e.context["job"] == w.job_key
            and e.context["objectid"] == w.objectid
        ],
        "sync_labels": SYNC_LABELS,
        "can_forecast": acting and w.court == "vendor",
        "permit_recorder_line": permit_recorder_line(user, w, cfg),
        "latest_revision_delivery": next(
            (
                x
                for x in reversed(view.records.deliveries)
                if x.job_key == w.job_key and x.kind == "drawings"
            ),
            None,
        ),
        "latest_delivery": next(
            (
                x
                for x in reversed(view.records.deliveries)
                if x.job_key == w.job_key and x.kind == "drawings" and x.decision_id
            ),
            None,
        ),
        "outside_party": {a: outside_party(a, w) for a in RECORD_ACTIONS},
        "outside_actions": RECORD_ACTIONS,
        "delivery_flags": FLAG_LABELS,
        "block_reason": record_block_reason(w, eff),
        "escalation": escalation,
        "construction": construction_panel(user, view, cfg, w, eff),
        "gdb": gdb_panel(view, w),
        "esc_stages": ESC_STAGES,
        "esc_labels": ESC_STAGE_LABELS,
        "can_manage": user.has_role("manager", "admin"),
        "market_engineers": list(market.engineers) if market else [],
        "names": {u.id: u.name for u in cfg.users.users.values()},
    }


# ---- construction and post-issuance rework -------------------------------------------------------


def construction_engineer(view: DataView, cfg: AppConfig, w: WorkItem) -> str | None:
    """The engineer answerable for a job's construction record: whoever holds the job now, else the
    engineer a manager gave it to, else the market's first engineer."""
    people = w.assignees or w.watchers
    if people:
        return people[0]
    chosen = latest_assignments(view.records.assignments).get((w.job_key, "engineer"))
    if chosen is not None and chosen.person:
        return chosen.person
    market = markets_of(view, cfg).engineers_for(w.market)
    return market[0] if market else None


def can_record_construction(user: User, view: DataView, cfg: AppConfig, w: WorkItem) -> bool:
    """Managers, and the assigned engineer while config allows it. Viewing a job grants nothing."""
    rules = cfg.rules.construction
    if not rules.enabled:
        return False
    if user.has_role("manager", "admin"):
        return True
    return (
        rules.engineer_records
        and user.has_role("engineer")
        and construction_engineer(view, cfg, w) == user.id
    )


def construction_event_text(e, cfg: AppConfig) -> str:
    """One line for a construction event in the job's record."""
    rules = cfg.rules.construction
    reason = rules.reason(e.reason_category)
    bits = []
    if reason or e.reason_category:
        bits.append(reason.label if reason else e.reason_category)
    if e.routing:
        bits.append(ROUTE_LABELS.get(e.routing, e.routing))
    if e.revision:
        bits.append(f"revision {e.revision}")
    if e.source:
        bits.append(f"from {e.source}")
    if e.owner:
        user = cfg.users.get(e.owner)
        bits.append(f"owner {user.name if user else e.owner}")
    if e.reference:
        bits.append(f"reference {e.reference}")
    text = ", ".join(bits)
    if e.detail:
        text = (text + ". " if text else "") + e.detail
    if e.effective_at:
        text += f" Happened {stamp(e.effective_at)}."
    return text.strip()


def construction_panel(user: User, view: DataView, cfg: AppConfig, w: WorkItem, eff) -> dict:
    """What the job page shows and offers for the construction record. `shown` is false for the
    ordinary job that is not issued and has no record."""
    rules = cfg.rules.construction
    rec = view.construction.get(w.job_key)
    eligible = wc.eligible_for_construction(eff)
    can = can_record_construction(user, view, cfg, w)
    block = record_block_reason(w, eff)
    if block is None and w.construction_paused:
        block = (
            "The construction record is kept but paused: Light Plan no longer shows this job as "
            "issued. Recording resumes when it does."
        )
    kinds = (
        wc.allowed_kinds(rec, rules, eligible=eligible)
        if rules.enabled and can and block is None
        else []
    )
    names = {u.id: u.name for u in cfg.users.users.values()}
    events = [e for e in view.records.construction_events if e.job_key == w.job_key]
    seen = max((e.id for e in events), default="")
    cycle_reason = rec.reason_category if rec else None
    state = rec.state if rec else None
    return {
        "shown": rules.enabled and (rec is not None or eligible),
        "record": rec,
        "state": state,
        "state_label": CONSTRUCTION_STATE_LABELS.get(state or ""),
        "kinds": [(k, CONSTRUCTION_LABELS[k]) for k in kinds],
        "block": block,
        "can": can,
        "reasons": [(r.id, r.label) for r in rules.reasons],
        "reason_labels": {r.id: r.label for r in rules.reasons},
        "routes": [(r, ROUTE_LABELS[r]) for r in wc.routing_choices(cycle_reason, rules)],
        "route_fixed": rules.route_for(cycle_reason) != "ask",
        "engineers": [
            (uid, names.get(uid, uid)) for uid in markets_of(view, cfg).engineers_for(w.market)
        ],
        "default_owner": construction_engineer(view, cfg, w),
        "seen": seen,
        "cycles": list(reversed(rec.cycles)) if rec else [],
        "past": CONSTRUCTION_PAST,
        "closeout_hint": (
            "To close out, record the as-built receipt first. A receipt dated or entered before "
            "this cycle began does not count."
            if rec is not None
            and state in ("in_construction", "closeout_ready")
            and not wc.closeout_allowed(rec, rules)
            and can
            else ""
        ),
        "event_text": {e.id: construction_event_text(e, cfg) for e in events},
        "names": names,
    }


def construction_rows(user: User, view: DataView, cfg: AppConfig, show: str = "open") -> list:
    """Field-change cycles on issued jobs the person may see, newest first. The current cycle of a
    job with open construction work is `open`; earlier or closed-out cycles show under `all`."""
    markets = markets_of(view, cfg)
    names = {u.id: u.name for u in cfg.users.users.values()}
    out = []
    for key, rec in view.construction.items():
        w = view.by_key.get(key)
        if w is None or not can_view_item(user, w, markets):
            continue
        for cycle in rec.cycles:
            if cycle.number == 0:
                continue
            latest = cycle.number == rec.cycle
            if latest and rec.state != CS_CLOSED:
                stage, label = rec.state, CONSTRUCTION_STATE_LABELS[rec.state]
            else:
                stage, label = CS_CLOSED, "Cycle finished" if not cycle.closed else "Closed out"
            if show == "open" and not (latest and rec.open):
                continue
            owner = cycle.owner or w.construction_owner
            out.append(
                {
                    "w": w,
                    "rec": rec,
                    "cycle": cycle,
                    "stage": stage,
                    "label": label,
                    "owner": names.get(owner, owner) if owner else "Unassigned",
                    "reason": next(
                        (
                            r.label
                            for r in cfg.rules.construction.reasons
                            if r.id == cycle.reason_category
                        ),
                        cycle.reason_category,
                    ),
                    "route": ROUTE_LABELS.get(cycle.routing or "", ""),
                    "paused": w.construction_paused,
                }
            )
    out.sort(key=lambda r: (r["cycle"].started_on or date.min, r["w"].job_key), reverse=True)
    return out


def reengineering_rows(user: User, view: DataView, cfg: AppConfig, show: str = "open") -> list:
    """Re-engineering escalations the person may see, newest first, with their stage."""
    markets = markets_of(view, cfg)
    by_key = view.by_key
    out = []
    for e in reversed(view.records.escalations):
        w = by_key.get(e.job_key)
        if w is None or not can_view_item(user, w, markets):
            continue
        if w.escalation_id != e.id:  # an older escalation on the same job: superseded
            continue
        stage = w.escalation_stage or "raised"
        if show == "open" and not w.escalation_open:
            continue
        out.append({"e": e, "w": w, "stage": stage, "label": ESC_STAGE_LABELS[stage]})
    return out


def base_markets_of(view: DataView, cfg: AppConfig):
    """Markets and their linked people, without cover: the Markets & people page (or markets.yaml)."""
    return view.base_markets if view.base_markets is not None else cfg.markets


def market_rows(view: DataView, cfg: AppConfig, today: date) -> list[dict]:
    """Every market with its linked engineers and permitting members, managers' cover, and how many
    open jobs it has and how many of those nobody holds."""
    base = base_markets_of(view, cfg)
    covers = [c for c in view.records.covers if c.ended_at is None]
    open_jobs: dict[str, int] = defaultdict(int)
    unassigned: dict[str, int] = defaultdict(int)
    for w in view.work_items:
        if w.court in ("done", "excluded"):
            continue
        open_jobs[w.market] += 1
        if is_unassigned(w):
            unassigned[w.market] += 1
    out = []
    for code, m in sorted(base.markets.items()):
        mine = [c for c in covers if c.market == code and (c.ends_on is None or c.ends_on >= today)]
        out.append(
            {
                "code": code,
                "name": m.name,
                "region": m.region,
                "engineers": list(m.engineers),
                "permitting": list(m.permitting),
                "covers": [{"c": c, "active": c.active_on(today)} for c in mine],
                "open": open_jobs.get(code, 0),
                "unassigned": unassigned.get(code, 0),
            }
        )
    return out


def coverage_timeline(view: DataView, today: date, markets: set[str]) -> list[dict]:
    by_market = defaultdict(list)
    for cover in view.records.covers:
        if cover.market in markets:
            by_market[cover.market].append(cover)
    rows = []
    for market in sorted(by_market):
        covers = by_market[market]
        active_or_planned = [
            c for c in covers if not c.ended_at and (not c.ends_on or c.ends_on >= today)
        ]
        for cover in reversed(covers):
            if cover.ended_at:
                status = "Ended early"
            elif cover not in active_or_planned:
                status = "Expired"
            elif cover.starts_on and cover.starts_on > today:
                status = "Scheduled"
            elif cover.ends_on and cover.ends_on <= today + timedelta(days=3):
                status = "Ends soon"
            else:
                status = "Active"
            overlap = cover in active_or_planned and any(
                other.id != cover.id
                and (cover.starts_on or date.min) <= (other.ends_on or date.max)
                and (other.starts_on or date.min) <= (cover.ends_on or date.max)
                for other in active_or_planned
            )
            rows.append(dict(cover=cover, status=status, overlap=overlap))
    return rows


def unlinked_markets(view: DataView, cfg: AppConfig) -> list[dict]:
    """Market codes in the export that are not on the Markets & people page, with their job counts."""
    base = base_markets_of(view, cfg)
    counts: dict[str, int] = defaultdict(int)
    for w in view.work_items:
        if w.market not in base.markets and w.court not in ("done", "excluded"):
            counts[w.market] += 1
    return [{"code": k, "jobs": v} for k, v in sorted(counts.items())]


def is_unassigned(w: WorkItem) -> bool:
    """Nobody holds a job that needs a person: an engineer item with no engineer, or a permitting
    item with no permitting member (D16: these go on the manager's to-do)."""
    if w.court == "engineer":
        return not w.assignees
    if w.court == "permitting":
        return not w.permitting_assignees
    return False


def known_vendors(view: DataView) -> list[str]:
    return sorted(
        {i.vendor for i in view.items.values() if i.vendor}
        | {w.vendor for w in view.work_items if w.vendor}
    )


def lp_update_rows(view: DataView) -> list[dict]:
    """Decisions and vendor changes Light Plan does not show yet, with the exact field changes
    (docs/LP_BOT.md)."""
    if view.workflow_owned:
        return current_lp_updates(view)
    rows = []
    chosen = latest_assignments(view.records.assignments)
    for w in view.work_items:
        a = chosen.get((w.job_key, "vendor"))
        if w.vendor_change != PENDING or a is None:
            continue
        rows.append(
            {
                "decision_id": "",
                "assignment_id": a.id,
                "job_id": a.job_id,
                "objectid": a.objectid,
                "action": "set_vendor",
                "set_status": "",
                "set_engineering_approved": "",
                "clear_engineering_approved": "",
                "set_internal_redline": "",
                "set_engineering_in_progress": "",
                "set_vendor": a.person,
                "expect_status": view.items[w.job_key].status if w.job_key in view.items else "",
                "expect_permit_status": (
                    view.items[w.job_key].permit_status if w.job_key in view.items else ""
                ),
                "expect_vendor": a.based_on_vendor or "",
                "reason": a.reason,
                "decided_by": a.assigned_by,
                "decided_at": a.assigned_at.isoformat(),
                "row_hash": "",
            }
        )
    for w in view.work_items:
        if w.decision_sync != PENDING or w.decision_id is None:
            continue
        d = view.decisions[w.job_key][-1]
        day = d.effective_day.isoformat()
        rows.append(
            {
                "decision_id": d.id,
                "assignment_id": "",
                "set_vendor": "",
                "expect_vendor": "",
                "job_id": d.job_id,
                "objectid": d.objectid,
                "action": d.action,
                "set_status": TARGET_STATUS[d.action],
                "set_engineering_approved": day if d.action == APPROVE else "",
                "clear_engineering_approved": "yes" if d.action == REOPEN else "",
                "set_internal_redline": day if d.action == SEND_BACK else "",
                "set_engineering_in_progress": day if d.action == REOPEN else "",
                "expect_status": d.based_on_status,
                "expect_permit_status": d.based_on_permit_status,
                "reason": ": ".join(x for x in (d.reason_code, d.reason_text) if x),
                "decided_by": d.decided_by,
                "decided_at": d.decided_at.isoformat(),
                "row_hash": d.row_hash,
            }
        )
    rows.sort(key=lambda r: (r["decided_at"], str(r["decision_id"]), str(r["assignment_id"])))
    return rows


def current_lp_updates(view: DataView) -> list[dict]:
    """One current-state row per changed job for people updating Light Plan by hand."""
    rows = []
    assignments = latest_assignments(view.records.assignments)
    fields = (
        "status",
        "permit_status",
        "vendor",
        "engineering_in_progress",
        "engineering_received",
        "engineering_approved",
        "internal_redline",
        "as_builts_received",
    )
    for job in view.work_items:
        item = view.effective[job.job_key]
        assignment = assignments.get((job.job_key, "vendor"))
        if job.decision_sync != RECORDED and (
            assignment is None or assignment.objectid != job.objectid
        ):
            continue
        # A job can return to its opening status after someone copied an intermediate change.
        row = {f"set_{field}": getattr(item, field) for field in fields}
        row.update(
            job_id=item.job_id,
            objectid=item.objectid,
            action="copy_workflow_state",
            clear_engineering_approved="yes" if item.engineering_approved is None else "",
            clear_vendor="yes" if item.vendor is None else "",
        )
        rows.append(row)
    return sorted(rows, key=lambda row: (row["job_id"], row["objectid"]))


def list_exceptions(
    s: Session,
    view: DataView,
    *,
    code: str | None = None,
    market: str | None = None,
    import_id: int | None = None,
) -> list[dict]:
    if import_id is None or import_id == view.import_id:
        issues = view.all_issues
        market_of = {i.objectid: i.market for i in view.items.values()}
        src_import = view.import_id
    else:
        issues = [
            DQIssue(
                code=r.code, objectid=r.objectid, job_id=r.job_id, field=r.field, message=r.message
            )
            for r in s.scalars(select(DQIssueRow).where(DQIssueRow.import_id == import_id))
        ]
        market_of = {}
        src_import = import_id
    if src_import is not None:
        missing = {i.objectid for i in issues if i.objectid is not None} - set(market_of)
        if missing:
            q = select(SnapshotRecord.objectid, SnapshotRecord.market).where(
                SnapshotRecord.import_id == src_import, SnapshotRecord.objectid.in_(missing)
            )
            market_of.update(dict(s.execute(q).all()))
    keys = {i.objectid: k for k, i in view.items.items()}
    out = []
    for i in issues:
        m = market_of.get(i.objectid)
        if code and i.code != code:
            continue
        if market and m != market:
            continue
        out.append(i.model_dump() | {"market": m, "job_key": keys.get(i.objectid)})
    out.sort(key=lambda d: (d["code"], d["job_id"] or "", d["objectid"] or 0))
    return out


def page_number(value) -> int:
    """A page number from a URL: anything unusable means page 1."""
    try:
        return max(1, int(str(value).strip()))
    except (TypeError, ValueError):
        return 1


def paginate(items: list, page: int, size: int = PAGE_SIZE) -> tuple[list, int, int]:
    pages = max(1, (len(items) + size - 1) // size)
    page = min(max(1, page), pages)
    return items[(page - 1) * size : page * size], page, pages


def queue_summary(items: list[WorkItem]) -> dict:
    """Numbers behind the one-sentence summary at the top of a list."""
    first = oldest(items)
    return {
        "n": len(items),
        "stale": sum(1 for w in items if w.is_stale),
        "oldest_days": first.age_days if first else None,
        "oldest_at_least": first.age_is_at_least if first else False,
        "oldest_key": first.job_key if first else None,
        "oldest_business": bool(first and first.age_unit == "business_days"),
    }


def vendor_rows(items: list[WorkItem], limit: int = 12) -> list[dict]:
    """Vendors holding work: how many jobs are with them, how many are stale, the longest wait."""
    by: dict[str | None, list[WorkItem]] = defaultdict(list)
    for w in items:
        if w.court == "vendor":
            by[w.vendor].append(w)
    rows = []
    for name, ws in by.items():
        first = oldest(ws)
        rows.append(
            {
                "vendor": name or "No vendor",
                "vendor_filter": name or NO_VENDOR_FILTER,
                "count": len(ws),
                "stale": sum(1 for w in ws if w.is_stale),
                "oldest_days": first.age_days if first else None,
                "oldest_at_least": first.age_is_at_least if first else False,
                "oldest_business": bool(first and first.age_unit == "business_days"),
            }
        )
    rows.sort(key=lambda r: (-r["stale"], -r["count"], r["vendor"]))
    return rows[:limit]


_ID_WITH_SEPARATORS = re.compile(r"[A-Za-z0-9]+(?:[\s_/\-]+[A-Za-z0-9]+){4}")


def clean_job_query(q: str) -> str:
    """What a person pastes from an email: stray punctuation, spaces or dashes instead of dots."""
    s = (q or "").strip().strip(" \t\r\n.,;:()[]<>\"'")
    if _ID_WITH_SEPARATORS.fullmatch(s):
        s = re.sub(r"[\s_/\-]+", ".", s)
    return s


def neighbours(
    user: User, view: DataView, cfg: AppConfig, job_key: str, list_query: dict
) -> dict | None:
    """Previous and next job in the list the person came from (same filters, same order)."""
    f = QueueFilters.from_query(list_query)
    items = user_queue(user, view, cfg, f).items
    keys = [w.job_key for w in items]
    if job_key not in keys:
        return None
    i = keys.index(job_key)
    return {
        "pos": i + 1,
        "n": len(items),
        "prev": items[i - 1].job_key if i > 0 else None,
        "next": items[i + 1].job_key if i + 1 < len(items) else None,
    }


# ---- manager to-do (D16) ---------------------------------------------------------------------

TODO_LIMIT = 100
TODO_ACTIONABLE = (
    "needs_decision",
    "unassigned_engineer",
    "unassigned_permitting",
    "unlinked",
    "contradicted",
    "no_owner",
    "intake_unmatched",
    "intake_check",
    "flagged_issues",
    "gdb_late",
)


def gdb_rows(view: DataView, *, vendor: str | None = None, late_only: bool = False) -> list[dict]:
    """Open GDB clocks as {"w": work item, "g": clock}: late ones first (longest late first), then by due
    time. `vendor` keeps one vendor's jobs. The one place the vendor list and the manager To-do read."""
    by_key = view.by_key
    rows = [
        {"w": by_key[g.job_key], "g": g}
        for g in view.gdb.values()
        if g.open
        and g.job_key in by_key
        and (not late_only or g.late)
        and (vendor is None or g.vendor == vendor)
    ]
    rows.sort(key=lambda r: (not r["g"].late, r["g"].due_at, r["w"].job_key))
    return rows


def manager_todo(view: DataView, cfg: AppConfig, today: date, *, market: str | None = None) -> dict:
    """Everything that needs a manager, in one place. Each list is complete; pages show the first
    TODO_LIMIT rows and say how many more there are."""
    open_items = [w for w in view.work_items if w.court not in ("done", "excluded")]
    unassigned_eng = sort_queue(
        [w for w in open_items if w.court == "engineer" and not w.assignees]
    )
    unassigned_perm = sort_queue(
        [w for w in open_items if w.court == "permitting" and not w.permitting_assignees]
    )
    keys = {i.objectid: k for k, i in view.items.items()}
    contradicted = [
        i.model_dump() | {"job_key": keys.get(i.objectid)}
        for i in view.computed_issues
        if i.code == "DECISION_NOT_IN_EXPORT"
    ]
    no_owner = [
        {"e": e, "w": view.by_key[e.job_key]}
        for e in reversed(view.records.escalations)
        if e.job_key in view.by_key
        and view.by_key[e.job_key].escalation_id == e.id
        and view.by_key[e.job_key].escalation_open
        and not e.owner
    ]
    late_no_note = sort_queue(
        [w for w in open_items if w.court == "engineer" and w.is_stale and not w.note]
    )
    soon = today + timedelta(days=3)
    cover_ending = [
        c
        for c in view.records.covers
        if c.ended_at is None and c.ends_on is not None and today <= c.ends_on <= soon
    ]
    vendor_waiting = [w for w in open_items if w.vendor_change == PENDING]
    resolved = {
        key
        for key, event in latest_events(view.records, "intake").items()
        if event.action in ("duplicate", "match", "create")
    }
    intake_unmatched = [
        case
        for case in reversed(view.records.intake_cases)
        if str(case.id) not in resolved and (not market or intake_market(case.job_text) == market)
    ]
    by_key = view.by_key
    intake_check = [
        {"d": d, "w": by_key[d.job_key]}
        for d in reversed(view.records.deliveries)
        if d.flags
        and d.decision_id is not None
        and d.job_key in by_key
        and by_key[d.job_key].decision_id == d.decision_id  # self-clears once the job moves on
        and by_key[d.job_key].court not in ("done", "excluded")
    ]
    flagged_issues = [
        {"e": e, "w": by_key[e.context["job"]]}
        for e in reversed(list(latest_events(view.records, "followup").values()))
        if e.context.get("kind") == "flag"
        and e.context["state"] != "closed"
        and e.context["job"] in by_key
        and by_key[e.context["job"]].objectid == e.context["objectid"]
        and (not market or by_key[e.context["job"]].market == market)
    ]
    asks = set(cfg.reasons.get("needs_manager", []))
    latest_note = {n.job_key: n for n in sorted(view.records.notes, key=lambda n: n.id)}
    needs_decision = [
        {"w": w, "note": latest_note[w.job_key]}
        for w in sort_queue(open_items)
        if w.latest_note_reason in asks
        and w.job_key in latest_note
        and (not market or w.market == market)
    ]
    data = {
        "gdb_late": [
            r for r in gdb_rows(view, late_only=True) if not market or r["w"].market == market
        ],
        "needs_decision": needs_decision,
        "flagged_issues": flagged_issues,
        "intake_unmatched": intake_unmatched,
        "intake_check": intake_check,
        "unassigned_engineer": unassigned_eng,
        "unassigned_permitting": unassigned_perm,
        "unlinked": unlinked_markets(view, cfg),
        "contradicted": contradicted,
        "no_owner": no_owner,
        "late_no_note": late_no_note,
        "cover_ending": cover_ending,
        "vendor_waiting": vendor_waiting,
        "limit": TODO_LIMIT,
    }
    return data | {"actionable": sum(len(data[key]) for key in TODO_ACTIONABLE)}


def todo_count(view: DataView, cfg: AppConfig, today: date, *, market: str | None = None) -> int:
    """Things only a manager can sort out: unassigned jobs, unlinked markets, contradicted decisions
    and re-engineering with no owner. Shown next to To-do in the menu."""
    return manager_todo(view, cfg, today, market=market)["actionable"]


# ---- team performance (M9) and weekly trends (M12) -------------------------------------------


EMPTY_ENGINEER_KPI = {
    "reviews": 0, "approved": 0, "sent_back": 0, "within": 0, "timed": 0, "permit_decided": 0,
    "permit_rejected": 0, "reengineered": 0, "median_days": None, "within_rate": None,
    "send_back_rate": None, "permit_rejection_rate": None, "reengineering_rate": None,
}  # fmt: skip
EMPTY_VENDOR_KPI = {
    "reviews": 0, "sent_back": 0, "forecast_hit": 0, "forecast_missed": 0, "returned": 0,
    "median_return_days": None, "on_time_rate": None, "send_back_rate": None, "forecast_rate": None,
    "gdb_due": 0, "gdb_on_time": 0, "gdb_rate": None,
}  # fmt: skip


def performance(s: Session, view: DataView, cfg: AppConfig, today: date, days: int | None) -> dict:
    """Everything on the Team performance page, also served by /api/performance."""
    from datetime import datetime, time
    from types import SimpleNamespace

    from cadence.core.clock import BUSINESS_TZ
    from cadence.store.workflow import snapshot_counts_since, status_changes_since
    from cadence.workflow import performance as perf

    k = cfg.kpis or {"review_days": 2, "return_days": 2, "weeks": 12, "periods": [7, 30, 90, 365]}
    targets = perf.Targets(k["review_days"], k["return_days"], k["weeks"], tuple(k["periods"]))
    if days not in targets.periods:
        days = 30 if 30 in targets.periods else targets.periods[0]
    start, end = today - timedelta(days=days - 1), today
    weeks = perf.trend_weeks(today, targets.weeks)
    since = min(start, weeks[0]) - timedelta(days=365)  # received dates can be months earlier
    changes = status_changes_since(s, since)
    jobs = {
        w.objectid: perf.JobFacts(
            engineer=(w.assignees or w.watchers or [None])[0],
            vendor=w.vendor,
            received_on=view.items[w.job_key].engineering_received
            if w.job_key in view.items
            else None,
        )
        for w in view.work_items
    }
    by_key = view.by_key
    decisions = [
        perf.AppDecision(
            d.objectid,
            d.action,
            d.decided_by,
            d.decided_at.date(),
            pending=(
                d.job_key in by_key
                and by_key[d.job_key].decision_id == d.id
                and by_key[d.job_key].decision_sync == PENDING
            ),
        )
        for d in view.records.decisions
    ]
    revs = perf.reviews(changes, decisions, jobs)
    recorded = None
    if view.workflow_owned:
        from cadence.workflow.weekly import pilot_activity

        recorded = pilot_activity(view, cfg)
        revs = recorded.reviews
        changes = recorded.changes
    reeng: dict[int, list[date]] = defaultdict(list)
    for e in view.records.escalations:
        reeng[e.objectid].append(e.raised_at.date())
    holidays = cfg.rules.holidays
    kpi = perf.engineer_kpis(revs, changes, reeng, start, end, holidays, targets)
    engineers = []
    late_rows = {r["id"]: r for r in workload(view, cfg, BoardFilters())["rows"]}
    for u in sorted(cfg.users.with_role("engineer"), key=lambda u: u.name):
        acts = queue_for(u, view.work_items, "actions")
        first = oldest(acts)
        engineers.append(
            {
                "id": u.id,
                "name": u.name,
                "open": len(acts),
                "late": late_rows.get(u.id, {}).get("late", 0),
                "oldest_days": first.age_days if first else None,
                "oldest_business": bool(first and first.age_unit == "business_days"),
            }
            | (kpi.get(u.id) or EMPTY_ENGINEER_KPI)
        )
    forecasts = [
        SimpleNamespace(
            objectid=by_key[f.job_key].objectid,
            forecast_on=f.forecast_on,
            entered_on=f.entered_at.date(),
        )
        for f in view.records.forecasts
        if f.job_key in by_key
    ]
    vend = perf.vendor_kpis(revs, changes, jobs, forecasts, start, end, holidays, targets)
    holding = Counter(w.vendor for w in view.work_items if w.court == "vendor" and w.vendor)
    # GDBs on time: of the clocks that fell due in the period (received, or late now), how many
    # were received by the deadline. Only jobs still open carry a clock, so older ones drop out.
    gdb_due: Counter = Counter()
    gdb_ok: Counter = Counter()
    for g in view.gdb.values():
        if g.vendor and start <= g.due_at.date() <= end and (g.received_on is not None or g.late):
            gdb_due[g.vendor] += 1
            gdb_ok[g.vendor] += bool(g.on_time)

    def vendor_row(v: str) -> dict:
        row = {"vendor": v, "holding": holding.get(v, 0)} | (vend.get(v) or EMPTY_VENDOR_KPI)
        return row | {
            "gdb_due": gdb_due[v],
            "gdb_on_time": gdb_ok[v],
            "gdb_rate": round(gdb_ok[v] / gdb_due[v], 3) if gdb_due[v] else None,
        }

    vendors = sorted(
        (vendor_row(v) for v in set(vend) | set(holding) | set(gdb_due)),
        key=lambda r: (-r.get("reviews", 0), r["vendor"]),
    )
    if recorded:
        from cadence.workflow.weekly import weekly_open_work

        open_work = weekly_open_work(recorded.movements, weeks, today)
    else:
        counts = snapshot_counts_since(s, datetime.combine(weeks[0], time.min, tzinfo=BUSINESS_TZ))
        open_work = perf.weekly_open_work(counts, lambda p: cfg.rules.classify(p).court, weeks)
    first = s.scalar(select(func.min(ImportRow.taken_at)).where(ImportRow.status == "ok"))
    flow = perf.weekly_flow(revs, changes, weeks, first.date() if first else None)
    return {
        "days": days,
        "periods": list(targets.periods),
        "start": start,
        "end": end,
        "targets": {"review_days": targets.review_days, "return_days": targets.return_days},
        "engineers": engineers,
        "vendors": vendors,
        "open_work": open_work,
        "flow": flow,
    }


# ---- Engineer board --------------------------------------------------------------------------

BOARD_COURTS = ("engineer", "vendor", "permitting", "authority")
BOARD_CARD_LIMIT = (
    12  # "Reviewing now" cards shown per lane; the rest are one click away in the list
)
BOARD_WAITING_LIMIT = 15  # "Waiting on others" cards shown per lane
BOARD_WAITING_COURTS = ("vendor", "permitting", "authority")
BOARD_UNASSIGNED = "unassigned"
BOARD_ALL = "all"  # engineer=all: the whole team, for the open total


def board_card(w: WorkItem) -> dict:
    return {
        "job_key": w.job_key,
        "job_id": w.job_id,
        "project_title": w.project_title,
        "market": w.market,
        "municipality": w.municipality,
        "action": w.action,
        "court": w.court,
        "waiting_on": w.waiting_on,
        "vendor": w.vendor,
        "due_on": w.due_on,
        "due_at": w.due_at,
        "is_stale": w.is_stale,
        "age_days": w.age_days,
        "age_unit": w.age_unit,
        "decision_sync": w.decision_sync,
        "vendor_change": w.vendor_change,
        "escalation_open": w.escalation_open,
        "priority_one": w.priority_one,
        "priority_by": w.priority_by,
        "priority_at": w.priority_at,
        "priority_reason": w.priority_reason,
    }


def _board_order(w: WorkItem):
    """Within a priority group: due earliest first (no date last), then the longest wait, then job key."""
    started = w.age_from.toordinal() if w.age_from is not None else 0
    return (
        w.due_on is None,
        w.due_on.toordinal() if w.due_on else 0,
        w.age_days is None,
        started,
        w.job_key,
    )


# The workload comparison. ONE set of helpers decides which jobs are "open", who the primary owner
# is and what each category means; the counts, the drill-down list, the downloads and the API all
# call them, so a number and the list behind it cannot drift apart.

WORKLOAD_METRICS = ("open", "review", "priority", "late", "waiting", "gdb")
METRIC_LABELS = {
    "open": "Open",
    "review": "Needs review",
    "priority": "Priority One",
    "late": "Late",
    "waiting": "Waiting",
    "gdb": "GDBs late",
}
METRIC_HELP = {
    "open": "Every open job, counted once",
    "review": "With the engineer now",
    "priority": "Flagged Priority One",
    "late": "Past their due date",
    "waiting": "With a vendor, permitting or the authority",
    "gdb": "The vendor's GDBs are past due",
}
_METRIC_TESTS = {
    "open": lambda w: True,
    "review": lambda w: w.court == "engineer",
    "priority": lambda w: bool(w.priority_one),
    "late": lambda w: bool(w.is_stale),
    "waiting": lambda w: w.court in ("vendor", "permitting", "authority"),
    "gdb": lambda w: w.gdb_late,
}


@dataclass(frozen=True)
class BoardFilters:
    """Everything the board carries from page to page: the pool filters, the selected row and
    category, and the page. `engineer` is a user id, "unassigned" or None (nobody selected)."""

    court: str | None = None
    market: str | None = None
    late: bool = False
    priority: bool = False
    q: str | None = None
    engineer: str | None = None
    metric: str = "open"
    view: str = "board"  # board (lanes) | comparison (the table); engineer set means the table too
    page: int = 1

    @classmethod
    def from_query(cls, query) -> BoardFilters:
        def flag(name):
            return query.get(name, "").strip().lower() in ("1", "on", "true", "yes", "only")

        court = query.get("court", "").strip()
        metric = query.get("metric", "").strip()
        return cls(
            court=court if court in BOARD_COURTS else None,
            market=query.get("market", "").strip()[:200] or None,
            late=flag("late"),
            priority=flag("priority"),
            q=query.get("q", "").strip()[:200] or None,
            engineer=query.get("engineer", "").strip()[:200] or None,
            metric=metric if metric in WORKLOAD_METRICS else "open",
            view="comparison" if query.get("view") == "comparison" else "board",
            page=page_number(query.get("page")),
        )

    def as_query(self, **over) -> dict[str, str]:
        """Only what is set, so addresses stay short. `over` replaces or (with None) drops a key."""
        d = {
            "view": "comparison" if self.view == "comparison" else None,
            "court": self.court,
            "market": self.market,
            "late": "1" if self.late else None,
            "priority": "1" if self.priority else None,
            "q": self.q,
            "engineer": self.engineer,
            "metric": self.metric if self.engineer and self.metric != "open" else None,
            "page": str(self.page) if self.page > 1 else None,
        }
        d.update(over)
        return {k: str(v) for k, v in d.items() if v not in (None, "", False)}


def board_pool(view: DataView, f: BoardFilters) -> list[WorkItem]:
    """The open jobs the board is about (with the engineer, a vendor, permitting or the authority),
    narrowed by the holder, market, late, priority and search filters."""
    pool = [w for w in view.work_items if w.court in BOARD_COURTS]
    if f.court:
        pool = [w for w in pool if w.court == f.court]
    if f.market:
        pool = [w for w in pool if w.market == f.market]
    if f.late:
        pool = [w for w in pool if w.is_stale]
    if f.priority:
        pool = [w for w in pool if w.priority_one]
    if f.q:
        pool = [w for w in pool if matches_text(w, f.q)]
    return pool


def board_owner(w: WorkItem, known: set[str]) -> str:
    """The column or row a job belongs to: its first assignee or, for work held by someone else,
    its first watcher. Anyone who is not a configured engineer means Unassigned."""
    people = w.assignees or w.watchers
    return people[0] if people and people[0] in known else BOARD_UNASSIGNED


def _engineers(cfg: AppConfig):
    return sorted(cfg.users.with_role("engineer"), key=lambda u: (u.name, u.id))


def board_jobs(view: DataView, cfg: AppConfig, f: BoardFilters) -> list[WorkItem]:
    """The exact jobs behind one count: the pool, then the selected owner (or everyone), then the
    selected category, in board order (Priority One first). Counts, lists and exports use this."""
    known = {u.id for u in _engineers(cfg)}
    test = _METRIC_TESTS[f.metric]
    items = [
        w
        for w in board_pool(view, f)
        if (f.engineer in (None, BOARD_ALL) or board_owner(w, known) == f.engineer) and test(w)
    ]
    return priority_first(items, _board_order)


def clean_engineer(cfg: AppConfig, f: BoardFilters) -> BoardFilters:
    """Forget a selected engineer who does not exist (a stale or edited address)."""
    ids = {u.id for u in _engineers(cfg)} | {BOARD_UNASSIGNED, BOARD_ALL}
    return f if f.engineer in ids or f.engineer is None else replace(f, engineer=None)


def workload(view: DataView, cfg: AppConfig, f: BoardFilters) -> dict:
    """One row per engineer, including those with no work, then Unassigned. The categories
    overlap (a late Priority One job is in both), so they are never added together; `open` is the
    only total and counts each job once."""
    mine = markets_of(view, cfg)
    engineers = _engineers(cfg)
    known = {u.id for u in engineers}
    by_owner: dict[str, list[WorkItem]] = defaultdict(list)
    for w in board_pool(view, f):
        by_owner[board_owner(w, known)].append(w)

    def row(rid: str, name: str, markets: list[str]) -> dict:
        items = by_owner.get(rid, [])
        counts = {m: sum(1 for w in items if _METRIC_TESTS[m](w)) for m in WORKLOAD_METRICS}
        waiting_with = {
            c: sum(1 for w in items if w.court == c) for c in BOARD_COURTS if c != "engineer"
        }
        first = oldest([w for w in items if _METRIC_TESTS["review"](w)])
        return {
            "id": rid,
            "name": name,
            "markets": markets,
            **counts,
            # "Late" splits into what the engineer is reviewing now and what waits on others.
            "late_reviewing": sum(1 for w in items if w.is_stale and w.court == "engineer"),
            "late_waiting": sum(1 for w in items if w.is_stale and w.court != "engineer"),
            "waiting_with": waiting_with,
            "oldest_review": (
                {
                    "job_key": first.job_key,
                    "job_id": first.job_id,
                    "project_title": first.project_title,
                    "age_days": first.age_days,
                    "age_unit": first.age_unit,
                    "age_is_at_least": first.age_is_at_least,
                    "age_from": first.age_from,
                }
                if first
                else None
            ),
        }

    rows = [row(u.id, u.name, sorted(mine.markets_for(u.id))) for u in engineers]
    rows.append(row(BOARD_UNASSIGNED, "Unassigned", []))
    open_all = [w for w in view.work_items if w.court in BOARD_COURTS]
    return {
        "rows": rows,
        "open_total": sum(r["open"] for r in rows),
        "markets": sorted({w.market for w in open_all}),
        "metrics": list(WORKLOAD_METRICS),
        "filters": f.as_query(engineer=None, metric=None, page=None),
    }


def board_lanes(view: DataView, cfg: AppConfig, f: BoardFilters) -> dict:
    """One lane per engineer (and Unassigned) for the board. Counts come straight from
    `workload()`, so a lane header and the comparison table cannot disagree. `reviewing` holds the
    jobs with the engineer now and `waiting_by_court` the jobs with someone else, in board order."""
    wl = workload(view, cfg, f)
    known = {u.id for u in _engineers(cfg)}
    by_owner: dict[str, list[WorkItem]] = defaultdict(list)
    for w in board_pool(view, f):
        by_owner[board_owner(w, known)].append(w)
    latest: dict[str, object] = {}
    for d in view.records.deliveries:  # oldest first, so the last one wins
        if d.kind == "drawings":
            latest[d.job_key] = d
    lanes = []
    for r in wl["rows"]:
        items = priority_first(by_owner.get(r["id"], []), _board_order)
        lanes.append(
            {
                **r,
                "reviewing": [w for w in items if w.court == "engineer"],
                "waiting_by_court": {
                    c: [w for w in items if w.court == c] for c in BOARD_WAITING_COURTS
                },
            }
        )
    return {**wl, "lanes": lanes, "deliveries": latest}


def board_neighbours(view: DataView, cfg: AppConfig, job_key: str, query: dict) -> dict | None:
    """Previous and next job in a board list, in the order the board shows them."""
    items = board_jobs(view, cfg, clean_engineer(cfg, BoardFilters.from_query(query)))
    keys = [w.job_key for w in items]
    if job_key not in keys:
        return None
    i = keys.index(job_key)
    return {
        "pos": i + 1,
        "n": len(items),
        "prev": keys[i - 1] if i > 0 else None,
        "next": keys[i + 1] if i + 1 < len(keys) else None,
    }


def engineer_board(
    view: DataView,
    cfg: AppConfig,
    court: str | None = None,
    market: str | None = None,
    late_only: bool = False,
    priority_only: bool = False,
    q: str | None = None,
) -> dict:
    """One column per engineer with cards for their open jobs, earliest due first. A job sits in
    the column of its primary engineer (the first of assignees or, for jobs held by someone else,
    watchers), so a job in a shared market appears once. Jobs with nobody go in a last column.
    Filters narrow the cards and the tallies together."""
    f = BoardFilters(court=court, market=market, late=late_only, priority=priority_only, q=q)
    mine = markets_of(view, cfg)
    engineers = _engineers(cfg)
    known = {u.id for u in engineers}
    by_person: dict[str, list[WorkItem]] = defaultdict(list)
    for w in board_pool(view, f):
        by_person[board_owner(w, known)].append(w)

    def column(cid: str, name: str, markets: list[str], items: list[WorkItem]) -> dict:
        items = priority_first(items, _board_order)
        tally = {c: sum(1 for w in items if w.court == c) for c in BOARD_COURTS}
        return {
            "id": cid,
            "name": name,
            "markets": markets,
            "tally": tally,
            "late": sum(1 for w in items if w.is_stale),
            "priority": sum(1 for w in items if w.priority_one),
            "total": len(items),
            "cards": [board_card(w) for w in items],
        }

    columns = [
        column(u.id, u.name, sorted(mine.markets_for(u.id)), by_person.get(u.id, []))
        for u in engineers
    ]
    if by_person.get(BOARD_UNASSIGNED):
        columns.append(column(BOARD_UNASSIGNED, "Unassigned", [], by_person[BOARD_UNASSIGNED]))
    open_all = [w for w in view.work_items if w.court in BOARD_COURTS]
    return {
        "columns": columns,
        "total": sum(c["total"] for c in columns),
        "late": sum(c["late"] for c in columns),
        "priority": sum(c["priority"] for c in columns),
        "markets": sorted({w.market for w in open_all}),
        "filters": {
            "court": court,
            "market": market,
            "late_only": late_only,
            "priority_only": priority_only,
            "q": q,
        },
    }
