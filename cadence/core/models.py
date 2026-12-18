"""Shared data models (handover Chunk 4 and section 9)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

DATE_FIELDS: tuple[str, ...] = (
    "engineering_in_progress",
    "for_engineering_received",
    "engineering_received",
    "internal_redline",
    "engineering_approved",
    "as_builts_received",
    "engineering_on_hold",
    "engineering_cancelled",
    "estimated_issued",
    "created_date",
    "last_edited_date",
)


class Record(BaseModel):
    """One normalized row of the Light Plan engineering export."""

    model_config = ConfigDict(extra="forbid")

    objectid: int
    job_id: str
    status: str
    permit_status: str
    market: str
    vendor: str | None = None
    osp_engineer: str | None = None  # the engineer named in Light Plan's OSP Engineer column
    customer_ntp: str | None = None
    cx_pm_name: str | None = None
    cx_cm_name: str | None = None
    engineering_notes: str | None = None
    redline_summary: str | None = None
    received_conduit_package: str | None = None
    received_conduit_package_details: str | None = None
    engineering_in_progress: date | None = None
    for_engineering_received: date | None = None
    engineering_received: date | None = None
    internal_redline: date | None = None
    engineering_approved: date | None = None
    as_builts_received: date | None = None
    engineering_on_hold: date | None = None
    engineering_cancelled: date | None = None
    estimated_issued: date | None = None
    design_change_proposed: str | None = None
    total_distance_ft: float | None = None
    engineering_version: str | None = None
    build_type: str | None = None
    ug_route_type: str | None = None
    conduit_count: str | None = None
    depth_in: str | None = None
    width: str | None = None
    project: str | None = None
    municipality: str | None = None
    segment: str | None = None
    section: str | None = None
    permit_number: str | None = None
    permit_letter: str | None = None
    related_section: str | None = None
    route_colors: list[str | None] = Field(default_factory=list)
    creator: str | None = None
    created_date: date | None = None
    editor: str | None = None
    last_edited_date: date | None = None


RECORD_FIELDS: tuple[str, ...] = tuple(Record.model_fields)


class DQIssue(BaseModel):
    """A data quality exception. Never silently dropped."""

    code: str
    objectid: int | None = None
    job_id: str | None = None
    field: str | None = None
    message: str


class Event(BaseModel):
    """A change between two consecutive snapshots."""

    import_id: int
    objectid: int
    job_id: str
    kind: Literal["ADDED", "REMOVED", "STATUS_CHANGED", "FIELD_CHANGED"]
    field: str | None = None
    old_value: str | None = None
    new_value: str | None = None
    occurred_on: date
    source: str = "export"


class ItemState(Record):
    """The current state of one job: a record plus time-in-state and dedupe context."""

    job_key: str
    first_seen_in_state: date
    first_seen_is_baseline: bool = False
    superseded_ids: list[int] = Field(default_factory=list)


class Classification(BaseModel):
    """What a rule decided about an item."""

    rule_id: str | None
    court: str
    action: str
    age_basis: str
    stale_days: int | None
    age_unit: str | None = None  # None: the rules file's default unit


class WorkItem(BaseModel):
    """An item plus court, action, age, stale flag and people."""

    job_key: str
    job_id: str
    objectid: int
    market: str
    vendor: str | None
    project: str | None
    municipality: str | None
    status: str
    permit_status: str
    permit_number: str | None
    court: str
    action: str
    rule_id: str | None
    age_days: int | None
    age_is_at_least: bool
    age_basis: str
    age_from: date | None
    is_stale: bool
    stale_days: int | None
    # Business days since the current wait started (a weekend start counts from Monday).
    waited_business_days: int | None = None
    due_on: date | None = None  # the day it is due (calendar clocks: late once today is after it)
    due_at: datetime | None = (
        None  # business-day clocks: the end of that day; late once now reaches it
    )
    assignees: list[str] = Field(default_factory=list)
    primary_assignee: str | None = None
    watchers: list[str] = Field(default_factory=list)
    stage: str | None = None
    stage_flag: str | None = None
    project_title: str | None = None
    age_unit: str = "calendar_days"
    waiting_on: str | None = None  # who holds it, for vendor, permitting and authority items
    segment: str | None = None  # job ID parts (MARKET.PROJECT.SEGMENT.SECTION.LETTER)
    section: str | None = None
    permit_letter: str | None = None
    # Recorded in LP-Workflow itself (docs/PLAN.md). None when nothing is recorded.
    covered_by: list[str] = Field(default_factory=list)  # engineers here through coverage
    vendor_forecast: date | None = None  # the vendor's own date; late after it
    redline_due: date | None = None  # a send-back's return date (2 business days)
    note: str | None = None  # the latest note on why it is on a list
    note_by: str | None = None
    latest_note_reason: str | None = None  # the reason picked from the list on the latest note
    decision_id: int | None = None  # the latest decision made in LP-Workflow
    decision_action: str | None = None
    decision_sync: str | None = None  # pending | confirmed | contradicted
    decision_by: str | None = None
    decision_on: date | None = None
    escalation_id: int | None = None  # the latest re-engineering escalation
    escalation_stage: str | None = None
    escalation_open: bool = False
    received_on: date | None = None  # engineering received, as LP-Workflow sees it now
    approved_on: date | None = None  # engineering approved
    permitting_assignees: list[str] = Field(default_factory=list)  # permitting members for the job
    engineer_reassigned: bool = False  # a manager gave this job to a named engineer
    # Where the engineer came from: a manager's choice > Light Plan's OSP Engineer column > the market.
    assignment_source: str = "market"  # manager | lightplan | market
    osp_engineer_id: str | None = None  # the person the OSP Engineer column names, when it matched
    permitting_reassigned: bool = False
    # Priority One (docs/implementation/02-priority.md): a manager's override of the order of work.
    # It never changes a deadline, wait start, owner or late status.
    priority_one: bool = False
    priority_by: str | None = None
    priority_at: datetime | None = None
    priority_reason: str | None = None
    vendor_change: str | None = (
        None  # a vendor change made here: pending | confirmed | contradicted
    )
    # LP Flow's construction record for an issued job (docs/implementation/07-construction.md).
    construction_state: str | None = None  # a CS_* value, or None when nothing is recorded
    construction_cycle: int = 0  # field changes so far
    construction_owner: str | None = None
    construction_paused: bool = False  # recorded, but the job is on hold or cancelled
    # The GDB clock (docs/DECISIONS.md, 2026-12-18): a vendor obligation beside the main route. These
    # never change the court, owner or late status above; they only describe the extra duty.
    gdb_due_at: datetime | None = None
    gdb_late: bool = False  # GDBs are past due and no GDB receipt is recorded
    gdb_received_on: date | None = None


_ROLE_LABELS = (  # highest first; an untitled manager and admin is shown as Admin
    ("admin", "Admin"),
    ("manager", "Manager"),
    ("engineer", "Engineer"),
    ("permitting", "Permitting"),
    ("vendor", "Vendor"),
)


class User(BaseModel):
    """A person who can sign in."""

    id: str
    name: str
    roles: list[str]
    vendor: str | None = None
    title: str | None = None  # optional display title, e.g. "Director"

    @property
    def top_role(self) -> str | None:
        """The highest role, which decides the group on the sign-in page."""
        if self.title and self.has_role("manager"):
            return "manager"
        return next((r for r, _ in _ROLE_LABELS if r in self.roles), None)

    @property
    def role_label(self) -> str:
        """What to call this person on screen: their title, else their highest role."""
        if self.title:
            return self.title
        for role, label in _ROLE_LABELS:
            if role in self.roles:
                return label
        return self.roles[0].capitalize() if self.roles else "Guest"

    def has_role(self, *roles: str) -> bool:
        return any(r in self.roles for r in roles)

    @property
    def sees_everything(self) -> bool:
        return self.has_role("manager", "admin")
