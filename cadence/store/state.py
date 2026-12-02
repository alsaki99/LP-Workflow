"""Current items with time in state (handover Chunk 12)."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from cadence.core.models import Event, ItemState, Record
from cadence.normalize.dedupe import dedupe
from cadence.store.convert import row_to_record
from cadence.store.tables import EventRow, ImportRow, SnapshotRecord


def latest_import(session: Session) -> ImportRow | None:
    return session.scalars(
        select(ImportRow).where(ImportRow.status == "ok").order_by(ImportRow.taken_at.desc())
    ).first()


def baseline_import(session: Session) -> ImportRow | None:
    return session.scalars(
        select(ImportRow).where(ImportRow.status == "ok").order_by(ImportRow.taken_at.asc())
    ).first()


def records_for(session: Session, import_id: int) -> list[Record]:
    rows = session.scalars(select(SnapshotRecord).where(SnapshotRecord.import_id == import_id))
    return [row_to_record(r) for r in rows]


def load_current_items(session: Session) -> list[ItemState]:
    latest = latest_import(session)
    if latest is None:
        return []
    base = baseline_import(session)
    assert base is not None
    base_date = base.taken_at.date()

    entered: dict[int, date] = {}
    q = select(EventRow.objectid, EventRow.kind, EventRow.occurred_on).where(
        EventRow.kind.in_(("STATUS_CHANGED", "ADDED"))
    )
    for oid, _kind, on in session.execute(q):
        if oid not in entered or on > entered[oid]:
            entered[oid] = on

    result = dedupe(records_for(session, latest.id))
    items: list[ItemState] = []
    for k in result.kept:
        on = entered.get(k.record.objectid)
        items.append(
            ItemState(
                **k.record.model_dump(),
                job_key=k.job_key,
                first_seen_in_state=on or base_date,
                first_seen_is_baseline=on is None,
                superseded_ids=list(k.superseded_ids),
            )
        )
    return items


def history(session: Session, job_id: str) -> list[Event]:
    rows = session.scalars(
        select(EventRow)
        .where(EventRow.job_id == job_id)
        .order_by(EventRow.occurred_on.desc(), EventRow.id.desc())
    )
    return [
        Event(
            import_id=r.import_id,
            objectid=r.objectid,
            job_id=r.job_id,
            kind=r.kind,
            field=r.field,
            old_value=r.old_value,
            new_value=r.new_value,
            occurred_on=r.occurred_on,
            source=r.source,
        )
        for r in rows
    ]
