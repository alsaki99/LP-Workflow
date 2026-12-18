"""Read and write the people directory kept in the database. Every write adds a version row."""

from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from cadence.rules.config import MarketMap, UserDirectory
from cadence.store import workflow as store
from cadence.store.tables import MarketChangeRow, PersonRow
from cadence.workflow import logic as wf
from cadence.workflow import people as pp
from cadence.workflow.model import MarketChange

log = logging.getLogger("cadence.people")


class DbPeople:
    """What `ConfigProvider` asks for. `directory()` is None until the table has any row, and then
    it replaces users.yaml (and markets.yaml) completely."""

    def __init__(self, sessions: sessionmaker[Session]):
        self.sessions = sessions

    def signature(self) -> tuple:
        try:
            with self.sessions() as s:
                return tuple(
                    s.execute(select(func.count(PersonRow.id), func.max(PersonRow.id))).one()
                )
        except Exception:  # noqa: BLE001 - an old or missing table must not take the app down
            return ()

    def directory(self) -> UserDirectory | None:
        try:
            with self.sessions() as s:
                rows = list(s.scalars(select(PersonRow)))
        except Exception:  # noqa: BLE001
            return None
        if not rows:
            return None
        return pp.to_directory(pp.latest_people(rows))


def load_people(s: Session) -> dict[str, pp.Person]:
    return pp.latest_people(list(s.scalars(select(PersonRow))))


def _add(s: Session, person: pp.Person, source: str, by: str, at: datetime) -> None:
    s.add(
        PersonRow(
            email=person.email,
            name=person.name,
            title=person.title,
            roles=",".join(person.roles),
            vendor=person.vendor,
            active=person.active,
            source=source,
            changed_by=by,
            changed_at=at,
        )
    )


def current_markets(s: Session) -> MarketMap:
    """The markets as the Markets page keeps them, once people live in the database (no file seed)."""
    changes = [
        MarketChange(
            id=r.id,
            kind=r.kind,
            market=r.market,
            name=r.name,
            region=r.region,
            person=r.person,
            role=r.role,
            source=r.source,
            changed_by=r.changed_by,
            changed_at=r.changed_at,
        )
        for r in s.scalars(select(MarketChangeRow).order_by(MarketChangeRow.id))
    ]
    return wf.market_state(MarketMap(), changes)


class WouldLockOut(Exception):
    """The change would leave nobody who can sign in as an admin."""


def save_people(
    sessions: sessionmaker[Session],
    people: list[pp.Person],
    market_rows: list[pp.CsvRow],
    source: str,
    by: str,
    at: datetime,
) -> tuple[int, int]:
    """Add a version for each changed person and the market links in `market_rows`, in one
    transaction. Returns (people written, market changes written). Raises WouldLockOut when no
    active admin would remain."""
    with sessions.begin() as s:
        store._lock(s)
        existing = load_people(s)
        written = 0
        after = dict(existing)
        for person in people:
            current = existing.get(person.email)
            if current is not None and current.same_as(person):
                continue
            _add(s, person, source, by, at)
            after[person.email] = person
            written += 1
        if not pp.has_active_admin(after):
            raise WouldLockOut()
        changes = pp.market_changes_for(current_markets(s), market_rows) if market_rows else []
        if changes:
            store.append_market_changes(s, MarketMap(), changes, by, at)
    log.info("people saved people=%d market_changes=%d", written, len(changes))
    return written, len(changes)
