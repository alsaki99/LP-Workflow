"""Database tables (handover Chunk 9). Portable types only: SQLite and Postgres."""

from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from cadence.core.clock import BUSINESS_TZ


class UTCDateTime(TypeDecorator):
    """Stores aware datetimes as UTC and always returns them aware (SQLite drops zones)."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime stored; use an aware datetime")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(BUSINESS_TZ)


class Base(DeclarativeBase):
    pass


class ImportRow(Base):
    __tablename__ = "imports"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_name: Mapped[str] = mapped_column(String(255))
    file_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    taken_at: Mapped[datetime] = mapped_column(UTCDateTime())
    imported_at: Mapped[datetime] = mapped_column(UTCDateTime())
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    record_count: Mapped[int] = mapped_column(Integer, default=0)
    issue_count: Mapped[int] = mapped_column(Integer, default=0)
    event_count: Mapped[int] = mapped_column(Integer, default=0)
    is_baseline: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(16))  # ok | failed
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    imported_by: Mapped[str | None] = mapped_column(String(255), nullable=True)


class SnapshotRecord(Base):
    __tablename__ = "snapshot_records"
    import_id: Mapped[int] = mapped_column(
        ForeignKey("imports.id", ondelete="CASCADE"), primary_key=True
    )
    objectid: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    job_id: Mapped[str] = mapped_column(Text, index=True)
    status: Mapped[str] = mapped_column(Text)
    permit_status: Mapped[str] = mapped_column(Text)
    market: Mapped[str] = mapped_column(Text)
    vendor: Mapped[str | None] = mapped_column(Text, nullable=True)
    osp_engineer: Mapped[str | None] = mapped_column(Text, nullable=True)
    customer_ntp: Mapped[str | None] = mapped_column(Text, nullable=True)
    cx_pm_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    cx_cm_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    engineering_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    redline_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    received_conduit_package: Mapped[str | None] = mapped_column(Text, nullable=True)
    received_conduit_package_details: Mapped[str | None] = mapped_column(Text, nullable=True)
    engineering_in_progress: Mapped[date | None] = mapped_column(Date, nullable=True)
    for_engineering_received: Mapped[date | None] = mapped_column(Date, nullable=True)
    engineering_received: Mapped[date | None] = mapped_column(Date, nullable=True)
    internal_redline: Mapped[date | None] = mapped_column(Date, nullable=True)
    engineering_approved: Mapped[date | None] = mapped_column(Date, nullable=True)
    as_builts_received: Mapped[date | None] = mapped_column(Date, nullable=True)
    engineering_on_hold: Mapped[date | None] = mapped_column(Date, nullable=True)
    engineering_cancelled: Mapped[date | None] = mapped_column(Date, nullable=True)
    estimated_issued: Mapped[date | None] = mapped_column(Date, nullable=True)
    design_change_proposed: Mapped[str | None] = mapped_column(Text, nullable=True)
    total_distance_ft: Mapped[float | None] = mapped_column(Float, nullable=True)
    engineering_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    build_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    ug_route_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    conduit_count: Mapped[str | None] = mapped_column(Text, nullable=True)
    depth_in: Mapped[str | None] = mapped_column(Text, nullable=True)
    width: Mapped[str | None] = mapped_column(Text, nullable=True)
    project: Mapped[str | None] = mapped_column(Text, nullable=True)
    municipality: Mapped[str | None] = mapped_column(Text, nullable=True)
    segment: Mapped[str | None] = mapped_column(Text, nullable=True)
    section: Mapped[str | None] = mapped_column(Text, nullable=True)
    permit_number: Mapped[str | None] = mapped_column(Text, nullable=True)
    permit_letter: Mapped[str | None] = mapped_column(Text, nullable=True)
    related_section: Mapped[str | None] = mapped_column(Text, nullable=True)
    route_colors: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON list
    creator: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    editor: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_edited_date: Mapped[date | None] = mapped_column(Date, nullable=True)


class EventRow(Base):
    __tablename__ = "events"
    __table_args__ = (Index("ix_events_objectid", "objectid"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    import_id: Mapped[int] = mapped_column(ForeignKey("imports.id", ondelete="CASCADE"), index=True)
    objectid: Mapped[int] = mapped_column(BigInteger)
    job_id: Mapped[str] = mapped_column(Text, index=True)
    kind: Mapped[str] = mapped_column(Text)
    field: Mapped[str | None] = mapped_column(Text, nullable=True)
    old_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    new_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    occurred_on: Mapped[date] = mapped_column(Date)
    source: Mapped[str] = mapped_column(Text, default="export")


class DQIssueRow(Base):
    __tablename__ = "dq_issues"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    import_id: Mapped[int] = mapped_column(ForeignKey("imports.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(Text, index=True)
    objectid: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    job_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    field: Mapped[str | None] = mapped_column(Text, nullable=True)
    message: Mapped[str] = mapped_column(Text)


class DigestRun(Base):
    __tablename__ = "digest_runs"
    __table_args__ = (
        UniqueConstraint("recipient", "digest_date", name="uq_digest_recipient_date"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    recipient: Mapped[str] = mapped_column(String(255))
    digest_date: Mapped[date] = mapped_column(Date)
    sent_at: Mapped[datetime] = mapped_column(UTCDateTime())
    backend: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32))
    item_count: Mapped[int] = mapped_column(Integer, default=0)


class LessonCandidate(Base):
    __tablename__ = "lessons_candidates"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[str] = mapped_column(Text, index=True)
    objectid: Mapped[int] = mapped_column(BigInteger)
    import_id: Mapped[int] = mapped_column(ForeignKey("imports.id", ondelete="CASCADE"))
    market: Mapped[str | None] = mapped_column(Text, nullable=True)
    vendor: Mapped[str | None] = mapped_column(Text, nullable=True)
    permit_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    redline_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    captured_on: Mapped[date] = mapped_column(Date)
    reason_tag: Mapped[str | None] = mapped_column(Text, nullable=True)
    tagged_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    tagged_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


# ---- Workflow records kept by LP-Workflow itself (docs/PLAN.md, Phases 2 to 4) ----------------
# Every table below is append-only: rows are never changed or removed. A correction is a new row.
# Database triggers enforce it (see APPEND_ONLY_TABLES and append_only_ddl), and decisions also
# carry a hash chain so tampering outside the database's rules can be detected.


class DecisionRow(Base):
    """An engineering decision made in LP-Workflow. The official record (team decision D19)."""

    __tablename__ = "decisions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_key: Mapped[str] = mapped_column(Text, index=True)
    objectid: Mapped[int] = mapped_column(BigInteger)
    job_id: Mapped[str] = mapped_column(Text)
    market: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(String(32))  # approve | send_back | reopen
    reason_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    redline_due_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    based_on_status: Mapped[str] = mapped_column(Text)
    based_on_permit_status: Mapped[str] = mapped_column(Text)
    based_on_import_id: Mapped[int] = mapped_column(Integer)
    decided_by: Mapped[str] = mapped_column(String(255))
    decided_at: Mapped[datetime] = mapped_column(UTCDateTime())
    prev_hash: Mapped[str] = mapped_column(String(64))
    row_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # Outside events (0007): when it really happened, its revision or permit reference, whether an
    # engineer recorded it for someone else, and the form's retry key. Old rows leave these empty.
    effective_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    reference: Mapped[str | None] = mapped_column(Text, nullable=True)
    via: Mapped[str | None] = mapped_column(String(16), nullable=True)
    request_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True, unique=True, index=True
    )


class VendorForecastRow(Base):
    """The date a vendor says it will finish the step it holds, entered by engineering."""

    __tablename__ = "vendor_forecasts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_key: Mapped[str] = mapped_column(Text, index=True)
    objectid: Mapped[int] = mapped_column(BigInteger)
    job_id: Mapped[str] = mapped_column(Text)
    for_status: Mapped[str] = mapped_column(Text)
    for_permit_status: Mapped[str] = mapped_column(Text)
    forecast_on: Mapped[date] = mapped_column(Date)
    entered_by: Mapped[str] = mapped_column(String(255))
    entered_at: Mapped[datetime] = mapped_column(UTCDateTime())
    decision_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    vendor_assignment_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class ItemNoteRow(Base):
    """Why an item is on someone's list, in their words or from the reason list."""

    __tablename__ = "item_notes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_key: Mapped[str] = mapped_column(Text, index=True)
    objectid: Mapped[int] = mapped_column(BigInteger)
    job_id: Mapped[str] = mapped_column(Text)
    reason_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    written_by: Mapped[str] = mapped_column(String(255))
    written_at: Mapped[datetime] = mapped_column(UTCDateTime())


class CoverageChangeRow(Base):
    """A manager adding an engineer to a market (optionally for dates), or ending that cover."""

    __tablename__ = "coverage_changes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    action: Mapped[str] = mapped_column(String(16))  # add | end
    market: Mapped[str] = mapped_column(Text)
    engineer: Mapped[str] = mapped_column(String(255))
    starts_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    ends_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    ends_change_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # for action=end
    changed_by: Mapped[str] = mapped_column(String(255))
    changed_at: Mapped[datetime] = mapped_column(UTCDateTime())


class EscalationRow(Base):
    """A job sent back for re-engineering after approval (E14, D17). Tracked only here."""

    __tablename__ = "escalations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_key: Mapped[str] = mapped_column(Text, index=True)
    objectid: Mapped[int] = mapped_column(BigInteger)
    job_id: Mapped[str] = mapped_column(Text, index=True)
    market: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(16))  # decision | detected
    decision_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    import_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # for detected
    reason_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    raised_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    raised_at: Mapped[datetime] = mapped_column(UTCDateTime())


class EscalationStepRow(Base):
    """A manager triaging (naming an owner) or closing a re-engineering escalation."""

    __tablename__ = "escalation_steps"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    escalation_id: Mapped[int] = mapped_column(Integer, index=True)
    step: Mapped[str] = mapped_column(String(16))  # triaged | closed
    owner: Mapped[str | None] = mapped_column(String(255), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    taken_by: Mapped[str] = mapped_column(String(255))
    taken_at: Mapped[datetime] = mapped_column(UTCDateTime())


class MarketChangeRow(Base):
    """Markets and the people linked to them, managed on the Markets & people page (M3).
    The first change copies markets.yaml in as `seed` rows; after that this table is the only source."""

    __tablename__ = "market_changes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))  # market | link | unlink | primary
    market: Mapped[str] = mapped_column(Text)
    name: Mapped[str | None] = mapped_column(Text, nullable=True)
    region: Mapped[str | None] = mapped_column(Text, nullable=True)
    person: Mapped[str | None] = mapped_column(String(255), nullable=True)
    role: Mapped[str | None] = mapped_column(String(16), nullable=True)  # engineer | permitting
    source: Mapped[str] = mapped_column(String(16))  # seed | manager
    changed_by: Mapped[str] = mapped_column(String(255))
    changed_at: Mapped[datetime] = mapped_column(UTCDateTime())


class JobAssignmentRow(Base):
    """A manager giving one job to a different engineer, permitting member or vendor (M11).
    `person` empty means back to the market's people. A vendor change also goes to Light Plan."""

    __tablename__ = "job_assignments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_key: Mapped[str] = mapped_column(Text, index=True)
    objectid: Mapped[int] = mapped_column(BigInteger)
    job_id: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(String(16))  # engineer | permitting | vendor
    person: Mapped[str | None] = mapped_column(Text, nullable=True)
    based_on_vendor: Mapped[str | None] = mapped_column(Text, nullable=True)
    based_on_import_id: Mapped[int] = mapped_column(Integer)
    reason_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    assigned_by: Mapped[str] = mapped_column(String(255))
    assigned_at: Mapped[datetime] = mapped_column(UTCDateTime())


class PriorityEventRow(Base):
    """Priority One history for a job: set, clear or resolved (the job finished or was reopened).
    The flag never changes a deadline, so it lives beside the job rather than in its dates."""

    __tablename__ = "priority_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_key: Mapped[str] = mapped_column(Text, index=True)
    objectid: Mapped[int] = mapped_column(BigInteger)
    job_id: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(16))  # set | clear | resolved
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor: Mapped[str] = mapped_column(String(255))
    source: Mapped[str] = mapped_column(String(16))  # manager | system
    recorded_at: Mapped[datetime] = mapped_column(UTCDateTime())


class DeliveryRow(Base):
    """A vendor delivery entered by hand. Both times are kept: when it arrived and when it was
    entered. A same-revision forward is kept too (outcome=duplicate) but starts no review."""

    __tablename__ = "deliveries"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_key: Mapped[str] = mapped_column(Text, index=True)
    objectid: Mapped[int] = mapped_column(BigInteger)
    job_id: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(16))  # drawings | as_builts
    vendor: Mapped[str | None] = mapped_column(Text, nullable=True)
    reference: Mapped[str] = mapped_column(Text)
    received_at: Mapped[datetime] = mapped_column(UTCDateTime())
    recorded_at: Mapped[datetime] = mapped_column(UTCDateTime())
    recorded_by: Mapped[str] = mapped_column(String(255))
    source: Mapped[str] = mapped_column(String(16))
    outcome: Mapped[str] = mapped_column(String(16))  # review_started | duplicate | as_builts
    decision_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    flags: Mapped[str] = mapped_column(Text, default="")  # comma-separated reasons for a manager
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    request_id: Mapped[str] = mapped_column(String(64), unique=True)


class JobFileRow(Base):
    """One file attached to a job: an incoming print (with a delivery) or an outgoing markup (with a
    send-back). The bytes live in the file store under `storage_id`; this row is the durable record.
    A later file with the same name is a new row, never a replacement."""

    __tablename__ = "job_files"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_key: Mapped[str] = mapped_column(Text, index=True)
    objectid: Mapped[int] = mapped_column(BigInteger)
    job_id: Mapped[str] = mapped_column(Text)
    decision_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    delivery_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    revision: Mapped[str | None] = mapped_column(Text, nullable=True)  # the print's reference
    review_round: Mapped[int] = mapped_column(Integer)  # 1 for the first review of the job
    direction: Mapped[str] = mapped_column(String(16))  # incoming | markup
    original_name: Mapped[str] = mapped_column(Text)  # display only; sanitised
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    content_type: Mapped[str] = mapped_column(String(64))
    sha256: Mapped[str] = mapped_column(String(64))
    storage_id: Mapped[str] = mapped_column(String(64), unique=True)
    uploaded_by: Mapped[str] = mapped_column(String(255))
    uploaded_at: Mapped[datetime] = mapped_column(UTCDateTime())
    # What the record says about the email exchange: "recorded" (kept in LP Flow only) or
    # "emailed" (the engineer also sent it to the vendor by email).
    sent_label: Mapped[str] = mapped_column(String(16), default="recorded")


class JobFileRemovalRow(Base):
    """A file marked as a mistake. The file and its bytes stay; this is only the event."""

    __tablename__ = "job_file_removals"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    file_id: Mapped[int] = mapped_column(Integer, index=True)
    job_key: Mapped[str] = mapped_column(Text, index=True)
    removed_by: Mapped[str] = mapped_column(String(255))
    removed_at: Mapped[datetime] = mapped_column(UTCDateTime())
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class IntakeCaseRow(Base):
    """A delivery whose job ID matched nothing (or several jobs). Durable, for a manager."""

    __tablename__ = "intake_cases"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_text: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(String(16))  # not_found | ambiguous
    vendor: Mapped[str | None] = mapped_column(Text, nullable=True)
    reference: Mapped[str] = mapped_column(Text)
    received_at: Mapped[datetime] = mapped_column(UTCDateTime())
    recorded_at: Mapped[datetime] = mapped_column(UTCDateTime())
    recorded_by: Mapped[str] = mapped_column(String(255))
    source: Mapped[str] = mapped_column(String(16))
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    request_id: Mapped[str] = mapped_column(String(64), unique=True)


class ConstructionEventRow(Base):
    """One step of a job's construction record (docs/implementation/07-construction.md). Append-only.
    `reference` is a free reference string (a revision, permit or file reference); task 06's file
    attachments can link to an event by its id later."""

    __tablename__ = "construction_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_key: Mapped[str] = mapped_column(Text, index=True)
    objectid: Mapped[int] = mapped_column(BigInteger)
    job_id: Mapped[str] = mapped_column(Text)
    market: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(24))
    cycle: Mapped[int] = mapped_column(Integer)
    reason_category: Mapped[str | None] = mapped_column(String(32), nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    revision: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str | None] = mapped_column(Text, nullable=True)
    owner: Mapped[str | None] = mapped_column(String(255), nullable=True)
    reference: Mapped[str | None] = mapped_column(Text, nullable=True)
    routing: Mapped[str | None] = mapped_column(String(16), nullable=True)
    effective_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(UTCDateTime())
    actor: Mapped[str] = mapped_column(String(255))
    source_kind: Mapped[str] = mapped_column(String(16))
    request_id: Mapped[str] = mapped_column(String(64), unique=True)
    based_on_import_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    via: Mapped[str | None] = mapped_column(String(16), nullable=True)


class ManagementEventRow(Base):
    """Append-only decisions about intake, transfers, follow-ups and reconciliation."""

    __tablename__ = "management_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    category: Mapped[str] = mapped_column(String(24))
    subject: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(String(24))
    context: Mapped[str] = mapped_column(Text)
    actor: Mapped[str] = mapped_column(String(255))
    recorded_at: Mapped[datetime] = mapped_column(UTCDateTime())
    request_id: Mapped[str] = mapped_column(String(64), unique=True)
    __table_args__ = (Index("ix_management_events_subject", "category", "subject", "id"),)


class SavedViewRow(Base):
    """A person's saved list filters (M2). A preference, not a record: people may delete their own."""

    __tablename__ = "saved_views"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(String(255), index=True)
    name: Mapped[str] = mapped_column(String(60))
    query: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())


class PersonRow(Base):
    """A person in the user directory, kept as versions: an edit or a deactivation adds a row, and
    the newest row per email is the person. Market membership stays in `market_changes`.
    When this table has any rows it is THE directory; otherwise the config files are used."""

    __tablename__ = "people"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(255), index=True)
    name: Mapped[str] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    roles: Mapped[str] = mapped_column(Text)  # comma separated
    vendor: Mapped[str | None] = mapped_column(Text, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean)
    source: Mapped[str] = mapped_column(String(16))  # csv | manual
    changed_by: Mapped[str] = mapped_column(String(255))
    changed_at: Mapped[datetime] = mapped_column(UTCDateTime())


class DataBackupRow(Base):
    """One "Back up and clear" (or the automatic copy taken before a restore). Not append-only and
    never cleared: it is the list of what can be restored. The copy itself is a Postgres schema
    named `name`, or the SQLite file data/backups/<name>.db."""

    __tablename__ = "data_backups"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(40), unique=True)
    kind: Mapped[str] = mapped_column(String(16))  # clear | pre-restore
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    actor: Mapped[str] = mapped_column(String(255))
    counts: Mapped[str] = mapped_column(Text)  # JSON {table: rows}
    schema_revision: Mapped[str | None] = mapped_column(String(64), nullable=True)


APPEND_ONLY_TABLES = (
    "decisions",
    "vendor_forecasts",
    "item_notes",
    "coverage_changes",
    "escalations",
    "escalation_steps",
    "market_changes",
    "job_assignments",
    "priority_events",
    "deliveries",
    "intake_cases",
    "job_files",
    "job_file_removals",
    "construction_events",
    "management_events",
    "people",
)


def append_only_ddl(dialect: str) -> list[str]:
    """SQL that makes the workflow tables refuse UPDATE and DELETE (used by create_all and the
    migration, so tests and real databases get the same protection)."""
    if dialect == "sqlite":
        out = []
        for t in APPEND_ONLY_TABLES:
            for op in ("UPDATE", "DELETE"):
                out.append(
                    f"CREATE TRIGGER IF NOT EXISTS {t}_no_{op.lower()} BEFORE {op} ON {t} "
                    f"BEGIN SELECT RAISE(ABORT, '{t} is append-only'); END"
                )
        return out
    if dialect == "postgresql":
        out = [
            "CREATE OR REPLACE FUNCTION lpw_append_only() RETURNS trigger AS $$ BEGIN "
            "RAISE EXCEPTION USING MESSAGE = TG_TABLE_NAME || ' is append-only'; END; $$ LANGUAGE plpgsql"
        ]
        for t in APPEND_ONLY_TABLES:
            out.append(
                f"CREATE TRIGGER {t}_append_only BEFORE UPDATE OR DELETE ON {t} "
                "FOR EACH ROW EXECUTE FUNCTION lpw_append_only()"
            )
            out.append(
                f"CREATE TRIGGER {t}_no_truncate BEFORE TRUNCATE ON {t} "
                "FOR EACH STATEMENT EXECUTE FUNCTION lpw_append_only()"
            )
        return out
    return []
