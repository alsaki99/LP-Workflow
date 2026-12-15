"""Records of files attached to jobs. Append-only: a file is added, or marked as a mistake by a new
event; nothing is changed or deleted. The bytes themselves live in `cadence.files`."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from cadence.store.tables import DeliveryRow, JobFileRemovalRow, JobFileRow
from cadence.workflow.model import DRAWINGS, REVIEW_STARTED

INCOMING = "incoming"
MARKUP = "markup"
RECORDED = "recorded"
EMAILED = "emailed"
SENT_LABELS = {
    RECORDED: "Recorded in LP Flow",
    EMAILED: "Recorded in LP Flow and also emailed to the vendor",
}


@dataclass(frozen=True)
class NewFile:
    """A file whose bytes are already stored; its row is written with the decision it belongs to."""

    name: str
    size_bytes: int
    content_type: str
    sha256: str
    storage_id: str
    sent_label: str = RECORDED


def review_round(s: Session, job_key: str) -> tuple[int, str | None]:
    """The review round now open on a job (1 before any delivery was recorded) and the reference
    of the print under review."""
    rows = s.execute(
        select(DeliveryRow.reference)
        .where(
            DeliveryRow.job_key == job_key,
            DeliveryRow.kind == DRAWINGS,
            DeliveryRow.outcome == REVIEW_STARTED,
        )
        .order_by(DeliveryRow.id)
    ).all()
    return max(len(rows), 1), (rows[-1][0] if rows else None)


def attach_files(
    s: Session,
    files: Sequence[NewFile],
    *,
    job_key: str,
    objectid: int,
    job_id: str,
    direction: str,
    by: str,
    at: datetime,
    decision_id: int | None = None,
    delivery_id: int | None = None,
    revision: str | None = None,
) -> list[int]:
    """Write one row per file, inside the caller's transaction."""
    if not files:
        return []
    round_no, current = review_round(s, job_key)
    ids = []
    for f in files:
        row = JobFileRow(
            job_key=job_key,
            objectid=objectid,
            job_id=job_id,
            decision_id=decision_id,
            delivery_id=delivery_id,
            revision=revision if revision is not None else current,
            review_round=round_no,
            direction=direction,
            original_name=f.name,
            size_bytes=f.size_bytes,
            content_type=f.content_type,
            sha256=f.sha256,
            storage_id=f.storage_id,
            uploaded_by=by,
            uploaded_at=at.replace(microsecond=0),
            sent_label=f.sent_label if f.sent_label in SENT_LABELS else RECORDED,
        )
        s.add(row)
        s.flush()
        ids.append(row.id)
    return ids


def linked_storage_ids(sessions: sessionmaker[Session], ids: Iterable[str]) -> set[str]:
    """Which of these storage ids a file record points at."""
    ids = list(ids)
    if not ids:
        return set()
    with sessions() as s:
        return set(s.scalars(select(JobFileRow.storage_id).where(JobFileRow.storage_id.in_(ids))))


def get_file(sessions: sessionmaker[Session], file_id: int) -> JobFileRow | None:
    with sessions() as s:
        row = s.get(JobFileRow, file_id)
        if row is not None:
            s.expunge(row)
        return row


def list_files(s: Session, job_key: str) -> tuple[list[JobFileRow], dict[int, JobFileRemovalRow]]:
    files = list(
        s.scalars(select(JobFileRow).where(JobFileRow.job_key == job_key).order_by(JobFileRow.id))
    )
    removed = {
        r.file_id: r
        for r in s.scalars(
            select(JobFileRemovalRow)
            .where(JobFileRemovalRow.job_key == job_key)
            .order_by(JobFileRemovalRow.id)
        )
    }
    return files, removed


def mark_mistaken(
    sessions: sessionmaker[Session], row: JobFileRow, by: str, at: datetime, reason: str | None
) -> bool:
    """Append the event that this file was a mistake. A second request changes nothing."""
    with sessions.begin() as s:
        if s.scalar(
            select(func.count())
            .select_from(JobFileRemovalRow)
            .where(JobFileRemovalRow.file_id == row.id)
        ):
            return False
        s.add(
            JobFileRemovalRow(
                file_id=row.id,
                job_key=row.job_key,
                removed_by=by,
                removed_at=at.replace(microsecond=0),
                reason=reason,
            )
        )
    return True
