"""What changed between two snapshots (handover Chunk 11). Pure."""

from __future__ import annotations

from datetime import date

from cadence.core.models import Event, Record
from cadence.core.vocab import TRACKED_FIELDS


def _s(v: object) -> str | None:
    if v is None:
        return None
    if isinstance(v, date):
        return v.isoformat()
    return str(v)


def diff(
    prev: list[Record],
    curr: list[Record],
    snapshot_id: int,
    *,
    occurred_on: date | None = None,
    emit_removed: bool = True,
) -> list[Event]:
    """Match by objectid. occurred_on is the new snapshot's taken_at date."""
    when = occurred_on or date.min
    before = {r.objectid: r for r in prev}
    after = {r.objectid: r for r in curr}
    events: list[Event] = []

    def ev(r: Record, kind: str, field=None, old=None, new=None) -> None:
        events.append(
            Event(
                import_id=snapshot_id,
                objectid=r.objectid,
                job_id=r.job_id,
                kind=kind,
                field=field,
                old_value=_s(old),
                new_value=_s(new),
                occurred_on=when,
            )
        )

    for oid in sorted(after):
        new = after[oid]
        old = before.get(oid)
        if old is None:
            ev(new, "ADDED", new=f"{new.status} | {new.permit_status}")
            continue
        for f in ("status", "permit_status"):
            if getattr(old, f) != getattr(new, f):
                ev(new, "STATUS_CHANGED", f, getattr(old, f), getattr(new, f))
        for f in TRACKED_FIELDS:
            if getattr(old, f) != getattr(new, f):
                ev(new, "FIELD_CHANGED", f, getattr(old, f), getattr(new, f))
    if emit_removed:
        for oid in sorted(set(before) - set(after)):
            old = before[oid]
            ev(old, "REMOVED", old=f"{old.status} | {old.permit_status}")
    return events
