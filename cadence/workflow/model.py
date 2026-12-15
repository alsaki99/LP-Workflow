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
}
UPDATES_WITH_REASON = (SEND_BACK, REOPEN, REJECT_PERMIT)
PERMIT_EVENTS = (SUBMIT_PERMIT, APPROVE_PERMIT, REJECT_PERMIT, ISSUE_PERMIT)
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


ROLES_ASSIGNABLE = ("engineer", "permitting", "vendor")
ROLE_LABELS = {"engineer": "Engineer", "permitting": "Permitting member", "vendor": "Vendor"}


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
    # (objectid, new engineering status, import id) for status changes seen after decisions
    status_changes: set[tuple[int, str, int]] = field(default_factory=set)
