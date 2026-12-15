"""Version checks and writes for append-only manager actions."""

from __future__ import annotations

import json
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from cadence.store.tables import ManagementEventRow
from cadence.store.workflow import Conflict


def previous(session: Session, category: str, subject: str) -> ManagementEventRow | None:
    return session.scalar(
        select(ManagementEventRow)
        .where(ManagementEventRow.category == category, ManagementEventRow.subject == subject)
        .order_by(ManagementEventRow.id.desc())
        .limit(1)
    )


def repeated(session: Session, request_id: str, category: str, subject: str) -> bool:
    found = session.scalar(
        select(ManagementEventRow).where(ManagementEventRow.request_id == request_id)
    )
    if found and (found.category, found.subject) != (category, subject):
        raise Conflict(subject)
    return found is not None


def expect(session: Session, category: str, subject: str, version: int) -> None:
    event = previous(session, category, subject)
    if (event.id if event else 0) != version:
        raise Conflict(subject)


def append(
    session: Session,
    category: str,
    subject: str,
    action: str,
    context: dict,
    actor: str,
    recorded_at: datetime,
    request_id: str,
) -> ManagementEventRow:
    event = ManagementEventRow(
        category=category,
        subject=subject,
        action=action,
        context=json.dumps(context, ensure_ascii=False, allow_nan=False),
        actor=actor,
        recorded_at=recorded_at,
        request_id=request_id,
    )
    session.add(event)
    return event
