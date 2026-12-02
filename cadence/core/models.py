"""Shared data models (handover Chunk 4 and section 9)."""

from __future__ import annotations

from datetime import date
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
    route_colors: list[str] = Field(default_factory=list)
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
    assignees: list[str] = Field(default_factory=list)
    primary_assignee: str | None = None
    watchers: list[str] = Field(default_factory=list)
    stage: str | None = None
    stage_flag: str | None = None
    age_unit: str = "calendar_days"
    waiting_on: str | None = None  # who holds it, for vendor, permitting and authority items
    segment: str | None = None  # job ID parts (MARKET.PROJECT.SEGMENT.SECTION.LETTER)
    section: str | None = None
    permit_letter: str | None = None


class User(BaseModel):
    """A person who can sign in."""

    id: str
    name: str
    roles: list[str]

    def has_role(self, *roles: str) -> bool:
        return any(r in self.roles for r in roles)

    @property
    def sees_everything(self) -> bool:
        return self.has_role("manager", "admin")
