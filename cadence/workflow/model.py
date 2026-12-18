"""Plain records for the workflow features. Pure data; no database types."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

from cadence.core.clock import BUSINESS_TZ

APPROVE, SEND_BACK, REOPEN = "approve", "send_back", "reopen"
ACTIONS = (APPROVE, SEND_BACK, REOPEN)
SUBMIT_DRAWINGS, RECEIVE_AS_BUILTS = "submit_drawings", "receive_as_builts"
SUBMIT_PERMIT, APPROVE_PERMIT = "submit_permit", "approve_permit"
REJECT_PERMIT, ISSUE_PERMIT = "reject_permit", "issue_permit"
REFILE_PERMIT = "refile_permit"  # the engineer fixed what the authority rejected, in house
ACTION_LABELS = {
    APPROVE: "Approve",
    SEND_BACK: "Send back with a redline",
    REOPEN: "Reopen for re-engineering",
    SUBMIT_DRAWINGS: "Submit drawings for engineering review",
    SUBMIT_PERMIT: "Record permit submission",
    APPROVE_PERMIT: "Record authority approval",
    REJECT_PERMIT: "Record authority rejection",
    ISSUE_PERMIT: "Record permit issuance",
    RECEIVE_AS_BUILTS: "Record as-built receipt",
    REFILE_PERMIT: "Refile the permit (fixed in house)",
}
ACTION_PAST = {
    APPROVE: "Approved",
    SEND_BACK: "Sent back",
    REOPEN: "Reopened",
    SUBMIT_DRAWINGS: "Drawings submitted for review",
    SUBMIT_PERMIT: "Permit submitted",
    APPROVE_PERMIT: "Authority approved",
    REJECT_PERMIT: "Authority rejected",
    ISSUE_PERMIT: "Permit issued",
    RECEIVE_AS_BUILTS: "As-builts received",
    REFILE_PERMIT: "Permit refiled (fixed in house)",
}
# What Light Plan should show once a decision is applied (docs/LP_BOT.md).
TARGET_STATUS = {
    APPROVE: "Engineering Approved",
    SEND_BACK: "Engineering Redline",
    REOPEN: "Engineering in Progress",
    SUBMIT_DRAWINGS: "Engineering Received",
}
TARGET_PERMIT_STATUS = {
    SUBMIT_PERMIT: "Permit Submitted",
    APPROVE_PERMIT: "Permit Approved",
    REJECT_PERMIT: "Permit Rejected",
    ISSUE_PERMIT: "Permit Issued",
    REFILE_PERMIT: "Not Started",  # ready to submit again, as after a re-approval
}
UPDATES_WITH_REASON = (SEND_BACK, REOPEN, REJECT_PERMIT, REFILE_PERMIT)
PERMIT_EVENTS = (SUBMIT_PERMIT, APPROVE_PERMIT, REJECT_PERMIT, ISSUE_PERMIT)
CONTENTS_PREFIX = "Contents: "


def as_builts_note(contents: str, note: str | None) -> str:
    """The delivery note of an as-builts receipt: what arrived first, then the person's own words.
    Kept in the note so no new column is needed."""
    return f"{CONTENTS_PREFIX}{contents}." + (f" {note}" if note else "")


def split_as_builts_note(note: str | None) -> tuple[str | None, str | None]:
    """(what arrived, the person's note) from an as-builts delivery note; (None, note) for older rows."""
    if note and note.startswith(CONTENTS_PREFIX):
        head, _, rest = note[len(CONTENTS_PREFIX) :].partition(". ")
        return head.removesuffix("."), (rest or None)
    return None, note


DELIVERY_ACTIONS = (SUBMIT_DRAWINGS, RECEIVE_AS_BUILTS)
RECORD_ACTIONS = DELIVERY_ACTIONS + PERMIT_EVENTS  # things that happen outside LP Flow
VIA_OUTSIDE = "outside_event"  # an engineer recording what someone else did
OTHER = "other"  # the reason choice that takes the person's own words

# Sync with Light Plan, worked out from the exports (never stored on the decision itself).
PENDING, CONFIRMED, CONTRADICTED = "pending", "confirmed", "contradicted"
RECORDED = "recorded"
SYNC_LABELS = {
    PENDING: "Waiting for Light Plan",
    CONFIRMED: "Confirmed by a Light Plan export",
    CONTRADICTED: "Light Plan shows something else",
    RECORDED: "Recorded in LP Flow",
}

# Re-engineering stages (docs/PLAN.md). Closed and re-approved end an escalation.
ESC_STAGES = (
    ("raised", "Raised"),
    ("triaged", "Triaged"),
    ("with_vendor", "With the vendor"),
    ("engineering_review", "Engineering review"),
    ("reapproved", "Re-approved"),
    ("closed", "Closed"),
)
ESC_STAGE_LABELS = dict(ESC_STAGES)
ESC_DONE = ("reapproved", "closed")


@dataclass(frozen=True)
class Decision:
    id: int
    job_key: str
    objectid: int
    job_id: str
    market: str
    action: str
    reason_code: str | None
    reason_text: str | None
    redline_due_on: date | None
    based_on_status: str
    based_on_permit_status: str
    based_on_import_id: int
    decided_by: str
    decided_at: datetime
    prev_hash: str
    row_hash: str
    # When the thing happened outside LP Flow (a receipt, a permit event), if the person said.
    # `decided_at` is when it was entered. Everything that dates the job uses `effective_day`.
    effective_at: datetime | None = None
    reference: str | None = None  # revision or permit/authority reference
    via: str | None = None  # VIA_OUTSIDE: an engineer recording an event that is not theirs
    request_id: str | None = None

    @property
    def effective_day(self) -> date:
        return (self.effective_at or self.decided_at).astimezone(BUSINESS_TZ).date()


@dataclass(frozen=True)
class Forecast:
    id: int
    job_key: str
    for_status: str
    for_permit_status: str
    forecast_on: date
    entered_by: str
    entered_at: datetime
    decision_id: int | None = None
    vendor_assignment_id: int | None = None


@dataclass(frozen=True)
class Note:
    id: int
    job_key: str
    reason_code: str | None
    reason_text: str | None
    written_by: str
    written_at: datetime

    @property
    def text(self) -> str:
        """What to show: the reason from the list, the person's own words, or both."""
        parts = [p for p in (self.reason_code, self.reason_text) if p]
        return ": ".join(parts)


@dataclass(frozen=True)
class Cover:
    """An engineer added to a market by a manager. Ended covers are kept for history."""

    id: int
    market: str
    engineer: str
    starts_on: date | None
    ends_on: date | None
    added_by: str
    added_at: datetime
    ended_by: str | None = None
    ended_at: datetime | None = None

    def active_on(self, day: date) -> bool:
        if self.ended_at is not None:
            return False
        if self.starts_on is not None and day < self.starts_on:
            return False
        return self.ends_on is None or day <= self.ends_on


@dataclass(frozen=True)
class Step:
    step: str  # triaged | closed
    owner: str | None
    note: str | None
    taken_by: str
    taken_at: datetime


@dataclass(frozen=True)
class Escalation:
    id: int
    job_key: str
    objectid: int
    job_id: str
    market: str
    source: str  # decision | detected
    decision_id: int | None
    reason_code: str | None
    reason_text: str | None
    raised_by: str | None
    raised_at: datetime
    steps: tuple[Step, ...] = field(default_factory=tuple)

    @property
    def owner(self) -> str | None:
        owners = [s.owner for s in self.steps if s.step == "triaged" and s.owner]
        return owners[-1] if owners else None


@dataclass(frozen=True)
class MarketChange:
    id: int
    kind: str  # market | link | unlink | primary
    market: str
    name: str | None
    region: str | None
    person: str | None
    role: str | None  # engineer | permitting
    source: str  # seed | manager
    changed_by: str
    changed_at: datetime


@dataclass(frozen=True)
class Assignment:
    id: int
    job_key: str
    objectid: int
    job_id: str
    role: str  # engineer | permitting | vendor
    person: str | None  # None: back to the market's people (or Light Plan's vendor)
    based_on_vendor: str | None
    based_on_import_id: int
    reason_code: str | None
    reason_text: str | None
    assigned_by: str
    assigned_at: datetime

    @property
    def reason(self) -> str:
        return ": ".join(p for p in (self.reason_code, self.reason_text) if p)


PRIORITY_SET, PRIORITY_CLEAR, PRIORITY_RESOLVED = "set", "clear", "resolved"
PRIORITY_KINDS = (PRIORITY_SET, PRIORITY_CLEAR, PRIORITY_RESOLVED)
PRIORITY_LABEL = "Priority One"
# Why the system resolved a flag (recorded as the event's reason)
RESOLVED_COMPLETE, RESOLVED_CANCELLED, RESOLVED_REOPENED = "completed", "cancelled", "reopened"


@dataclass(frozen=True)
class PriorityEvent:
    id: int
    job_key: str
    objectid: int
    job_id: str
    kind: str  # set | clear | resolved
    reason: str | None
    actor: str
    source: str  # manager | system
    recorded_at: datetime


@dataclass(frozen=True)
class PriorityState:
    """The Priority One flag on one job, derived once from its events."""

    active: bool
    event_id: int | None = None  # the event that set it
    by: str | None = None
    at: datetime | None = None
    reason: str | None = None


# What happened to a recorded delivery. A same-revision forward changes nothing but is kept.
DRAWINGS, AS_BUILTS = "drawings", "as_builts"  # the kind of a delivery
REVIEW_STARTED, DUPLICATE, AS_BUILTS_LOGGED = "review_started", "duplicate", "as_builts"
OUTCOME_LABELS = {
    REVIEW_STARTED: "Review period started",
    DUPLICATE: "Same revision, review period unchanged",
    AS_BUILTS_LOGGED: "As-builts received",
}
# Why a receipt needs a manager's eye (recorded, never a reason to refuse it)
FLAG_OLD, FLAG_BEFORE_PERIOD, FLAG_NO_REVIEWER = "old_date", "before_current_period", "no_reviewer"
FLAG_LABELS = {
    FLAG_OLD: "The receipt date is well before it was entered",
    FLAG_BEFORE_PERIOD: "The receipt date is before the current review period began",
    FLAG_NO_REVIEWER: "No engineer holds this job, so nobody is reviewing it yet",
}


@dataclass(frozen=True)
class Delivery:
    """A vendor delivery entered by hand: what arrived, when it arrived and when it was entered."""

    id: int
    job_key: str
    objectid: int
    job_id: str
    kind: str  # drawings | as_builts
    vendor: str | None
    reference: str
    received_at: datetime  # when it actually arrived
    recorded_at: datetime  # when it was entered
    recorded_by: str
    source: str  # manual (a mailbox source adds its own later)
    outcome: str
    decision_id: int | None
    flags: tuple[str, ...]
    note: str | None
    request_id: str

    @property
    def needs_manager(self) -> bool:
        return bool(self.flags)


@dataclass(frozen=True)
class IntakeCase:
    """A delivery for a job ID LP Flow could not match. Kept for a manager to sort out (task 10)."""

    id: int
    job_text: str
    reason: str  # not_found | ambiguous
    vendor: str | None
    reference: str
    received_at: datetime
    recorded_at: datetime
    recorded_by: str
    source: str
    note: str | None
    request_id: str


# Construction and post-issuance rework (docs/implementation/07-construction.md). LP Flow keeps its
# own construction record beside Light Plan's statuses: Light Plan still says Permit Issued.
C_START, C_FIELD_CHANGE, C_REVIEW = "start", "field_change", "review"
C_SUPP_SUBMITTED, C_SUPP_ISSUED, C_SUPP_REJECTED = (
    "supplement_submitted",
    "supplement_issued",
    "supplement_rejected",
)
C_CLOSEOUT = "closeout"
CONSTRUCTION_KINDS = (
    C_START,
    C_FIELD_CHANGE,
    C_REVIEW,
    C_SUPP_SUBMITTED,
    C_SUPP_ISSUED,
    C_SUPP_REJECTED,
    C_CLOSEOUT,
)
CONSTRUCTION_LABELS = {
    C_START: "Start construction",
    C_FIELD_CHANGE: "Record field change",
    C_REVIEW: "Complete engineering review",
    C_SUPP_SUBMITTED: "Record supplement submission",
    C_SUPP_ISSUED: "Record supplement issued",
    C_SUPP_REJECTED: "Record supplement rejected",
    C_CLOSEOUT: "Close out construction",
}
CONSTRUCTION_PAST = {
    C_START: "Construction started",
    C_FIELD_CHANGE: "Field change recorded",
    C_REVIEW: "Field change reviewed",
    C_SUPP_SUBMITTED: "Supplement submitted",
    C_SUPP_ISSUED: "Supplement issued",
    C_SUPP_REJECTED: "Supplement rejected",
    C_CLOSEOUT: "Construction closed out",
}
ROUTE_RESUME, ROUTE_REFILE = "resume", "refile"
ROUTE_LABELS = {
    ROUTE_RESUME: "Resume construction",
    ROUTE_REFILE: "Route for refiling (the supplement needs a permit)",
}
# Construction states (derived from the events, never stored)
CS_IN_CONSTRUCTION, CS_CLOSEOUT_READY = "in_construction", "closeout_ready"
CS_FIELD_REVIEW, CS_REFILE_READY, CS_REFILE_SUBMITTED = (
    "field_review",
    "refile_ready",
    "refile_submitted",
)
CS_CLOSED = "closed"
CONSTRUCTION_STATE_LABELS = {
    CS_IN_CONSTRUCTION: "In construction",
    CS_CLOSEOUT_READY: "As-builts received, ready to close out",
    CS_FIELD_REVIEW: "Field change in engineering review",
    CS_REFILE_READY: "Supplement ready to file",
    CS_REFILE_SUBMITTED: "Supplement with the permit authority",
    CS_CLOSED: "Construction closed out",
}
CONSTRUCTION_OPEN = (
    CS_IN_CONSTRUCTION,
    CS_CLOSEOUT_READY,
    CS_FIELD_REVIEW,
    CS_REFILE_READY,
    CS_REFILE_SUBMITTED,
)


@dataclass(frozen=True)
class ConstructionEvent:
    """One step of a job's construction record. Appended, never changed."""

    id: int
    job_key: str
    objectid: int
    job_id: str
    market: str
    kind: str
    cycle: int  # 0 is the original construction; each field change opens the next number
    reason_category: str | None  # field_change: a category from rules.yaml
    detail: str | None
    revision: str | None  # the drawing revision the change refers to
    source: str | None  # where the change came from (the field crew, an inspector ...)
    owner: str | None  # the engineer who answers for the cycle
    reference: str | None  # a permit or file reference. Task 06's attachments link here later.
    routing: str | None  # review: resume | refile
    effective_at: datetime | None  # when it happened; recorded_at is when it was entered
    recorded_at: datetime
    actor: str
    source_kind: str  # manual (a mailbox source adds its own later)
    request_id: str
    based_on_import_id: int | None = None
    via: str | None = None  # VIA_OUTSIDE: an engineer recording what someone else did

    @property
    def effective_day(self) -> date:
        return (self.effective_at or self.recorded_at).astimezone(BUSINESS_TZ).date()


@dataclass(frozen=True)
class ConstructionCycle:
    """A field change and everything that followed it (cycle 0 is the original construction)."""

    number: int
    events: tuple[ConstructionEvent, ...]
    reason_category: str | None = None
    detail: str | None = None
    revision: str | None = None
    source: str | None = None
    owner: str | None = None
    routing: str | None = None
    started_on: date | None = None
    ended_on: date | None = None  # a closeout or the next field change
    closed: bool = False


@dataclass(frozen=True)
class ConstructionRecord:
    """One job's construction record, derived once from its events."""

    job_key: str
    state: str  # a CS_* value
    cycle: int  # how many field changes so far
    owner: str | None  # the named owner of the current cycle
    since: date  # the day the current state began
    cycle_event_id: int  # the event that began the current cycle
    cycle_started_at: datetime  # when it was entered
    cycle_started_on: date  # the day it happened
    reason_category: str | None
    last_event_id: int
    receipt_on: date | None  # an as-built receipt that counts for this cycle
    cycles: tuple[ConstructionCycle, ...]

    @property
    def open(self) -> bool:
        return self.state in CONSTRUCTION_OPEN


ROLES_ASSIGNABLE = ("engineer", "permitting", "vendor")
ROLE_LABELS = {"engineer": "Engineer", "permitting": "Permitting member", "vendor": "Vendor"}


@dataclass(frozen=True)
class ManagementEvent:
    id: int
    category: str
    subject: str
    action: str
    context: dict
    actor: str
    recorded_at: datetime


@dataclass
class WorkflowRecords:
    """Everything LP Flow has recorded, as loaded from the database."""

    decisions: list[Decision] = field(default_factory=list)
    forecasts: list[Forecast] = field(default_factory=list)
    notes: list[Note] = field(default_factory=list)
    covers: list[Cover] = field(default_factory=list)
    escalations: list[Escalation] = field(default_factory=list)
    market_changes: list[MarketChange] = field(default_factory=list)
    assignments: list[Assignment] = field(default_factory=list)
    priority_events: list[PriorityEvent] = field(default_factory=list)
    deliveries: list[Delivery] = field(default_factory=list)
    intake_cases: list[IntakeCase] = field(default_factory=list)
    construction_events: list[ConstructionEvent] = field(default_factory=list)
    management_events: list[ManagementEvent] = field(default_factory=list)
    # (objectid, new engineering status, import id) for status changes seen after decisions
    status_changes: set[tuple[int, str, int]] = field(default_factory=set)
    # objectid -> the earliest day an export showed the permit change to "Permit Approved" (the GDB clock)
    lp_permit_approved: dict[int, date] = field(default_factory=dict)
