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
