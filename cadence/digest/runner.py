"""Run the digest for every engineer, once per recipient per day."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from cadence.core.clock import Clock
from cadence.core.models import Event
from cadence.digest.backends import EmailBackend, FileBackend
from cadence.digest.builder import build_digest
from cadence.rules.config import AppConfig
from cadence.services import DataView
from cadence.store.tables import DigestRun, EventRow


@dataclass
class DigestOutcome:
    sent: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)


def _events_for(s: Session, import_id: int | None) -> list[Event]:
    if import_id is None:
        return []
    rows = s.scalars(select(EventRow).where(EventRow.import_id == import_id))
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
        )
        for r in rows
    ]


def run_digests(
    sessions: sessionmaker[Session],
    view: DataView,
    cfg: AppConfig,
    backend: EmailBackend,
    clock: Clock,
    *,
    digest_date: date,
    base_url: str,
    max_items: int,
    sender: str,
    only_user: str | None = None,
    preview: bool = False,
    force: bool = False,
    outbox_dir=None,
) -> DigestOutcome:
    out = DigestOutcome()
    if preview:
        backend = FileBackend(outbox_dir) if outbox_dir else backend
    engineers = [u for u in cfg.users.with_role("engineer") if not only_user or u.id == only_user]
    with sessions() as s:
        events = _events_for(s, view.import_id)
        for user in sorted(engineers, key=lambda u: u.id):
            claim = None
            if not preview:
                existing = s.scalars(
                    select(DigestRun).where(
                        DigestRun.recipient == user.id, DigestRun.digest_date == digest_date
                    )
                ).first()
                stale = (
                    existing is not None
                    and existing.status == "sending"
                    and clock.now() - existing.sent_at > timedelta(minutes=15)
                )  # a process died between claiming and sending
                if existing is not None and not force and not stale:
                    out.skipped.append(user.id)
                    continue
                if existing is not None:
                    s.delete(existing)
                    s.flush()
                try:  # the unique (recipient, day) row is the claim: only one process gets it
                    claim = DigestRun(
                        recipient=user.id,
                        digest_date=digest_date,
                        sent_at=clock.now(),
                        backend=getattr(backend, "name", "unknown"),
                        status="sending",
                        item_count=0,
                    )
                    s.add(claim)
                    s.commit()
                except IntegrityError:
                    s.rollback()
                    out.skipped.append(user.id)
                    continue
            msg = build_digest(
                user,
                view,
                events,
                digest_date=digest_date,
                base_url=base_url,
                max_items=max_items,
                sender=sender,
            )
            result = backend.send(msg)
            if result.detail and result.backend == "file":
                out.files.append(result.detail)
            if not result.ok:
                if claim is not None:  # release the claim so a rerun can retry
                    s.delete(claim)
                    s.commit()
                out.failed.append(user.id)
                continue
            out.sent.append(user.id)
            if claim is not None:
                claim.status, claim.item_count, claim.backend = (
                    "sent",
                    msg.item_count,
                    result.backend,
                )
                claim.sent_at = clock.now()
                s.commit()
    return out
