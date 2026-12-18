"""What changed on each job, from the opening export row to the current effective row.

Pure reading of the shared projection (`DataView`): nothing here writes. `view.items` holds Light
Plan's own values (the opening snapshot in initial mode); `view.effective` adds the decisions
recorded in LP Flow. Each recorded event is replayed on the opening row so a field shows its
opening value, the value before its latest change and the value now.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from urllib.parse import quote

from cadence.core.clock import BUSINESS_TZ
from cadence.core.models import ItemState, WorkItem
from cadence.core.vocab import COURT_LABELS
from cadence.rules.config import AppConfig
from cadence.services import DataView
from cadence.web.queries import assignment_text, construction_event_text
from cadence.workflow.logic import apply_decision
from cadence.workflow.management import event_history, voided_decisions
from cadence.workflow.model import (
    ACTION_PAST,
    APPROVE,
    CONSTRUCTION_PAST,
    SEND_BACK,
    Decision,
)

# The Light Plan fields LP Flow can change, in the order a person would copy them. (As-builts and GDB
# receipts are LP Flow's own records: Light Plan has no column for them.)
TRACKED_FIELDS = (
    ("status", "Engineering status"),
    ("permit_status", "Permit status"),
    ("vendor", "Vendor"),
    ("engineering_in_progress", "Engineering in progress date"),
    ("engineering_received", "Engineering received date"),
    ("internal_redline", "Internal redline date"),
    ("engineering_approved", "Engineering approved date"),
)
SAVED_LABEL = "Saved in LP Flow"
MANUAL_LABEL = "Enter in Light Plan by hand"
NOT_NEEDED_LABEL = "Nothing to enter"


def lp_text(value) -> str | None:
    """A value the way Light Plan spells it: dates as month/day/year, blank as None."""
    if value is None or value == "":
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value.strftime("%m/%d/%Y")
    return str(value)


@dataclass
class FieldChange:
    key: str
    label: str
    opening: str | None
    previous: str | None
    current: str | None
    manual_entry: bool
    saved_in: str = SAVED_LABEL
    event: str | None = None  # the latest recorded event that changed it
    actor: str | None = None
    at: datetime | None = None  # its effective time


@dataclass
class Transition:
    kind: str  # decision | vendor | construction | note | reassignment
    event: str
    actor: str
    at: datetime  # effective time (when it happened)
    entered_at: datetime  # when LP Flow recorded it
    detail: str = ""
    next_owner: str = ""
    changes: list[tuple[str, str | None, str | None]] = field(default_factory=list)
    action: str | None = None  # the decision action, for review totals


@dataclass
class JobChanges:
    job_key: str
    objectid: int
    job_id: str
    project: str | None
    market: str
    fields: list[FieldChange]
    transitions: list[Transition]
    reviews: int  # approvals and send-backs

    @property
    def changed(self) -> bool:
        return bool(self.fields)

    @property
    def last(self) -> Transition | None:
        return self.transitions[-1] if self.transitions else None


def job_link(base_url: str, job_key: str) -> str:
    """The signed-in page for a job: always a web address, never a file path."""
    return f"{base_url.rstrip('/')}/items/{quote(job_key, safe='')}"


def _owner_text(item: ItemState, cfg: AppConfig) -> str:
    court = cfg.rules.classify(item).court
    label = COURT_LABELS.get(court, court or "")
    if court == "vendor" and item.vendor:
        return f"{label} ({item.vendor})"
    return label


def _current_owner(w: WorkItem, who) -> str:
    if w.court == "engineer":
        people = [who(u) for u in (w.assignees or w.watchers)]
        return ", ".join(people) if people else "Engineer (unassigned)"
    return w.waiting_on or COURT_LABELS.get(w.court, w.court or "")


def _step(state: ItemState, **update) -> ItemState:
    return state.model_copy(update=update)


def build_job_changes(view: DataView, cfg: AppConfig, job_key: str) -> JobChanges | None:
    w = view.by_key.get(job_key)
    opening = view.items.get(job_key)
    if w is None or opening is None:
        return None
    current = view.effective.get(job_key, opening)
    voided = voided_decisions(view.records)

    def who(uid: str | None) -> str:
        if uid is None:
            return ""
        u = cfg.users.get(uid)
        return u.name if u else uid

    events: list[tuple[datetime, int, str, object]] = []
    for d in view.decisions.get(job_key, []):
        events.append((d.decided_at, d.id, "decision", d))
    for a in view.records.assignments:
        if a.job_key == job_key:
            events.append((a.assigned_at, a.id, "assignment", a))
    for e in view.records.construction_events:
        if e.job_key == job_key:
            events.append((e.recorded_at, e.id, "construction", e))
    for n in view.records.notes:
        if n.job_key == job_key:
            events.append((n.written_at, n.id, "note", n))
    for correction in event_history(view.records, "correction", job_key):
        events.append((correction.recorded_at, correction.id, "correction", correction))
    events.sort(key=lambda x: (x[0], {"decision": 0, "assignment": 1}.get(x[2], 2), x[1]))

    state = opening
    transitions: list[Transition] = []
    latest: dict[str, tuple[ItemState, Transition]] = {}  # field -> (state before, transition)
    for entered, _, kind, obj in events:
        before = state
        if kind == "decision":
            d: Decision = obj  # type: ignore[assignment]
            if (
                d.id not in voided
                and d.objectid == state.objectid
                and (state.status, state.permit_status)
                == (
                    d.based_on_status,
                    d.based_on_permit_status,
                )
            ):
                state = apply_decision(state, d, workflow_owned=view.workflow_owned)
            t = Transition(
                "decision",
                ACTION_PAST.get(d.action, d.action) + (" (corrected)" if d.id in voided else ""),
                who(d.decided_by),
                d.effective_at or d.decided_at,
                entered,
                ". ".join(x for x in (d.reason_code, d.reason_text) if x)
                + (
                    (
                        f" Markup notes: {d.reference}"
                        if d.action == SEND_BACK
                        else f" Reference {d.reference}."
                    )
                    if d.reference
                    else ""
                ),
                action=d.action if d.id not in voided else None,
            )
        elif kind == "assignment":
            a = obj
            if a.role == "vendor":
                state = _step(state, vendor=a.person if a.person else opening.vendor)
            t = Transition(
                "vendor" if a.role == "vendor" else "reassignment",
                "Vendor changed" if a.role == "vendor" else f"{a.role.capitalize()} reassigned",
                who(a.assigned_by),
                entered,
                entered,
                assignment_text(a, cfg),
            )
        elif kind == "construction":
            e = obj
            t = Transition(
                "construction",
                CONSTRUCTION_PAST.get(e.kind, e.kind)
                + (f" (field change {e.cycle})" if e.cycle and e.kind != "field_change" else ""),
                who(e.actor),
                e.effective_at or e.recorded_at,
                entered,
                construction_event_text(e, cfg),
                next_owner=who(e.owner) if e.owner else "",
            )
        elif kind == "correction":
            e = obj
            t = Transition(
                "correction",
                {
                    "void": "Decision corrected",
                    "review": "Correction requested",
                    "resolve": "Correction review resolved",
                }[e.action],
                who(e.actor),
                entered,
                entered,
                e.context.get("reason", ""),
            )
        else:
            n = obj
            t = Transition("note", "Note", who(n.written_by), entered, entered, n.text)
        if kind in ("decision", "assignment"):
            t.next_owner = _owner_text(state, cfg)
        t.changes = [
            (label, lp_text(getattr(before, key, None)), lp_text(getattr(state, key, None)))
            for key, label in TRACKED_FIELDS
            if getattr(before, key, None) != getattr(state, key, None)
        ]
        for key, _ in TRACKED_FIELDS:
            if getattr(before, key, None) != getattr(state, key, None):
                latest[key] = (before, t)
        transitions.append(t)
    if transitions:
        transitions[-1].next_owner = _current_owner(w, who)

    fields = []
    for key, label in TRACKED_FIELDS:
        was, now = getattr(opening, key, None), getattr(current, key, None)
        if was == now and key not in latest:
            continue
        before, t = latest.get(key, (opening, None))
        fields.append(
            FieldChange(
                key,
                label,
                lp_text(was),
                lp_text(getattr(before, key, None)),
                lp_text(now),
                manual_entry=was != now,
                event=t.event if t else None,
                actor=t.actor if t else None,
                at=t.at if t else None,
            )
        )
    return JobChanges(
        job_key,
        w.objectid,
        w.job_id,
        w.project_title,
        w.market,
        fields,
        transitions,
        sum(1 for t in transitions if t.action in (APPROVE, SEND_BACK)),
    )


def business_day(when: datetime) -> date:
    return when.astimezone(BUSINESS_TZ).date()


# ---- a manager's filtered selection -------------------------------------------------------------


@dataclass
class Selection:
    jobs: list[JobChanges]
    decisions: list[Decision]  # every recorded decision inside the filters
    scope: str  # one sentence, shown before anything is downloaded


def review_decisions(decisions: list[Decision]) -> list[Decision]:
    return [d for d in decisions if d.action in (APPROVE, SEND_BACK)]


def select_changes(
    view: DataView, cfg: AppConfig, viewable, *, engineer=None, start=None, end=None, market=None,
    query=None, names: dict[str, str] | None = None,
) -> Selection:  # fmt: skip
    """Jobs with a recorded decision inside the filters. `viewable(w)` is the access check."""
    names = names or {}
    jobs_by_object = {w.objectid: w for w in view.work_items if viewable(w)}
    chosen: list[Decision] = []
    voided = voided_decisions(view.records)
    for d in view.records.decisions:
        w = jobs_by_object.get(d.objectid)
        if w is None or (engineer and d.decided_by != engineer):
            continue
        day = business_day(d.decided_at)
        if (start and day < start) or (end and day > end) or (market and w.market != market):
            continue
        if query and not any(
            query.casefold() in str(v).casefold()
            for v in (w.job_key, w.project_title, w.vendor, w.municipality)
            if v is not None
        ):
            continue
        chosen.append(d)
    latest: dict[str, datetime] = {}
    for d in chosen:
        key = jobs_by_object[d.objectid].job_key
        latest[key] = max(latest.get(key, d.decided_at), d.decided_at)
    jobs = []
    for key in sorted(latest, key=lambda k: (latest[k], k), reverse=True):
        built = build_job_changes(view, cfg, key)
        if built is not None:
            jobs.append(built)
    parts = [f"{len(jobs)} {'job' if len(jobs) == 1 else 'jobs'}"]
    counted = [d for d in chosen if d.id not in voided]
    reviews = review_decisions(counted)
    parts.append(f"with {len(chosen)} recorded {'decision' if len(chosen) == 1 else 'decisions'}")
    who = names.get(engineer, engineer) if engineer else "all engineers"
    scope = f"{parts[0]} {parts[1]}, recorded by {who}"
    if start or end:
        scope += (
            f", decided {'from ' + start.isoformat() if start else ''}"
            f"{' ' if start and end else ''}{'through ' + end.isoformat() if end else ''}"
        )
    if market:
        scope += f", in market {market}"
    if query:
        scope += f', matching "{query}"'
    scope += f". {len(reviews)} of the decisions are approvals or send-backs."
    return Selection(jobs, counted, scope)


# ---- the review workbook ------------------------------------------------------------------------

CHANGED_COLUMNS = (
    "Job ID",
    "Job link (sign in required)",
    "Project name",
    "Market",
    "Field",
    "Opening value (Light Plan export)",
    "Previous value",
    "Current value",
    "Where it is saved",
    "Light Plan entry",
    "Latest event",
    "By",
    "Event time (Eastern)",
)
ACTIVITY_COLUMNS = (
    "Job ID",
    "Job link (sign in required)",
    "Event",
    "By",
    "Event time (Eastern)",
    "Entered in LP Flow (Eastern)",
    "Next owner",
    "Fields changed",
    "Details",
)
TOTAL_COLUMNS = ("Engineer", "Reviews recorded", "Approved", "Sent back", "Jobs reviewed")


def _eastern(when: datetime | None) -> str | None:
    return when.astimezone(BUSINESS_TZ).isoformat(timespec="minutes") if when else None


def workbook_sections(
    jobs: list[JobChanges],
    decisions: list[Decision],
    scope: str,
    base_url: str,
    who,
    generated_at: datetime,
) -> list[tuple]:
    from cadence.web.views.completed import _totals

    changed, activity = [], []
    for j in jobs:
        link = job_link(base_url, j.job_key)
        for f in j.fields:
            changed.append(
                (
                    j.job_key,
                    link,
                    j.project,
                    j.market,
                    f.label,
                    f.opening,
                    f.previous,
                    f.current,
                    f.saved_in,
                    MANUAL_LABEL if f.manual_entry else NOT_NEEDED_LABEL,
                    f.event,
                    f.actor,
                    _eastern(f.at),
                )
            )
        for t in j.transitions:
            activity.append(
                (
                    j.job_key,
                    link,
                    t.event,
                    t.actor,
                    _eastern(t.at),
                    _eastern(t.entered_at),
                    t.next_owner,
                    "; ".join(
                        f"{lbl}: {a or 'blank'} to {b or 'blank'}" for lbl, a, b in t.changes
                    ),
                    t.detail,
                )
            )
    reviews = review_decisions(decisions)
    totals = []
    for uid in sorted({d.decided_by for d in reviews}, key=lambda u: (who(u).casefold(), u)):
        mine = [d for d in reviews if d.decided_by == uid]
        t = _totals(mine)
        totals.append(
            (who(uid), t["total_reviews"], t["approved"], t["sent_back"], t["total_jobs"])
        )
    t = _totals(reviews)
    totals.append(
        ("All engineers", t["total_reviews"], t["approved"], t["sent_back"], t["total_jobs"])
    )
    info = (
        ("Scope", scope),
        ("Opening value", "The row in the Light Plan export LP Flow started from."),
        ("Where changes are saved", f"{SAVED_LABEL}. Light Plan is not updated by LP Flow."),
        ("Light Plan entry", f"{MANUAL_LABEL}: copy the current value into Light Plan yourself."),
        ("Generated (Eastern)", _eastern(generated_at)),
    )
    return [
        ("Scope", ("Item", "Description"), info),
        ("Changed fields", CHANGED_COLUMNS, changed),
        ("Activity", ACTIVITY_COLUMNS, activity),
        ("Review totals", TOTAL_COLUMNS, totals),
    ]
