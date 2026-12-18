"""Import pipeline (handover Chunk 10).

read -> normalize -> quality -> dedupe -> store records and issues -> diff -> events
-> lessons candidates. One transaction. Failures roll back and leave a failed import row.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import delete, func, insert, select, text
from sqlalchemy.orm import Session, sessionmaker

from cadence.core.clock import Clock
from cadence.core.vocab import MISSING_REQUIRED_FIELD
from cadence.format import pluralise
from cadence.ingest import IngestError, read_any
from cadence.ingest.base import sha256_of, taken_at_for
from cadence.lessons.capture import capture_candidates
from cadence.normalize.dedupe import dedupe
from cadence.normalize.normalizer import normalize
from cadence.normalize.quality import check
from cadence.rules.lightplan import LightPlanLayout
from cadence.store import differ
from cadence.store.convert import record_to_row
from cadence.store.state import latest_import, records_for
from cadence.store.tables import (
    DQIssueRow,
    EscalationRow,
    EventRow,
    ImportRow,
    LessonCandidate,
    SnapshotRecord,
)
from cadence.workflow.logic import detect_reengineering

log = logging.getLogger("cadence.import")


@dataclass
class ImportOutcome:
    status: str  # ok | skipped | refused | failed
    message: str
    import_id: int | None = None
    source_name: str = ""
    counts: dict[str, int] = field(default_factory=dict)


IMPORT_LOCK_KEY = 7312001


def _lock_imports(s: Session) -> None:
    """Only one import at a time, across processes and web workers. The lock is released with the
    transaction. SQLite takes its write lock up front; Postgres uses an advisory lock."""
    dialect = s.get_bind().dialect.name
    if dialect == "postgresql":
        s.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": IMPORT_LOCK_KEY})
    elif dialect == "sqlite":
        s.execute(text("BEGIN IMMEDIATE"))


def _precheck(
    s: Session, path: Path, sha: str, force_backfill: bool, initial_only: bool
) -> ImportOutcome | None:
    name = path.name
    existing = s.scalars(select(ImportRow).where(ImportRow.file_sha256 == sha)).first()
    if existing is not None and existing.status == "ok":
        return ImportOutcome(
            "skipped",
            f"{name} was already imported on {existing.imported_at:%d %b %Y} "
            f"as {existing.source_name}; nothing to do.",
            import_id=existing.id,
            source_name=name,
        )
    if existing is not None:  # an earlier failed attempt; retry cleanly
        s.delete(existing)
        s.flush()
    prev = latest_import(s)
    if initial_only and prev is not None:
        return ImportOutcome(
            "refused",
            "The initial export is already loaded. Record further changes in LP Flow.",
            source_name=name,
        )
    taken = taken_at_for(path)
    if prev is not None and taken <= prev.taken_at and not force_backfill:
        return ImportOutcome(
            "refused",
            f"{name} is from {taken:%d %b %Y %H:%M}, not newer than the latest import "
            f"({prev.taken_at:%d %b %Y %H:%M}). Use --force-backfill to import it anyway.",
            source_name=name,
        )
    return None


def import_file(
    path: Path,
    sessions: sessionmaker[Session],
    clock: Clock,
    *,
    force_backfill: bool = False,
    emit_removed: bool = True,
    capture_lessons: bool = True,
    imported_by: str | None = None,
    initial_only: bool = False,
    layout: LightPlanLayout | None = None,
) -> ImportOutcome:
    path = Path(path)
    name = path.name
    try:
        sha = sha256_of(path)
    except OSError as e:
        return ImportOutcome("failed", f"Cannot read {name}: {e.strerror}", source_name=name)

    try:
        with sessions.begin() as s:
            _lock_imports(s)  # checks and the import below see one consistent database
            early = _precheck(s, path, sha, force_backfill, initial_only)
            if early is not None:
                return early
            outcome = _run(
                s,
                path,
                sha,
                clock,
                emit_removed,
                capture_lessons,
                imported_by,
                initial_only,
                layout,
            )
        log.info(
            "import ok id=%s records=%s issues=%s events=%s",
            outcome.import_id,
            outcome.counts.get("records"),
            outcome.counts.get("issues"),
            outcome.counts.get("events"),
        )
        return outcome
    except Exception as e:  # record any failure, then report it
        msg = str(e) if isinstance(e, IngestError) else f"{type(e).__name__}: {e}"
        log.warning("import failed file=%s error=%s", name, type(e).__name__)
        try:
            with sessions.begin() as s:
                s.add(
                    ImportRow(
                        source_name=name,
                        file_sha256=sha,
                        taken_at=taken_at_for(path),
                        imported_at=clock.now(),
                        status="failed",
                        error=msg[:2000],
                        imported_by=imported_by,
                    )
                )
        except Exception:  # the same file was recorded by another process meanwhile
            log.info("failed import of %s already recorded", name)
        return ImportOutcome("failed", msg, source_name=name)


def _run(
    s: Session,
    path: Path,
    sha: str,
    clock: Clock,
    emit_removed: bool,
    capture_lessons: bool,
    imported_by: str | None,
    initial_only: bool,
    layout: LightPlanLayout | None = None,
) -> ImportOutcome:
    batch = read_any(path, layout)
    norm = normalize(batch, clock, layout)
    if initial_only:
        if batch.taken_at > clock.now():
            raise IngestError(
                "The export date is in the future. Check the original export timestamp."
            )
        missing = sum(i.code == MISSING_REQUIRED_FIELD for i in norm.issues)
        if not norm.records or missing:
            raise IngestError(
                "The opening export must contain valid jobs. "
                f"{missing} {'row lacks' if missing == 1 else 'rows lack'} required fields. "
                "Correct the source export and try again."
            )
    issues = norm.issues + check(norm.records, clock)
    dd = dedupe(norm.records)
    issues += dd.issues

    prev_import = latest_import(s)
    imp = ImportRow(
        source_name=batch.source_name,
        file_sha256=sha,
        taken_at=batch.taken_at,
        imported_at=clock.now(),
        row_count=len(batch.rows),
        record_count=len(norm.records),
        issue_count=len(issues),
        is_baseline=prev_import is None,
        status="ok",
        imported_by=imported_by,
    )
    s.add(imp)
    s.flush()

    if norm.records:
        s.execute(insert(SnapshotRecord), [record_to_row(r, imp.id) for r in norm.records])
    if issues:
        s.execute(
            insert(DQIssueRow),
            [{"import_id": imp.id, **i.model_dump()} for i in issues],
        )

    events = []
    prev_map = None
    if prev_import is not None:
        prev_records = records_for(s, prev_import.id)
        prev_map = {r.objectid: r for r in prev_records}
        events = differ.diff(
            prev_records,
            norm.records,
            imp.id,
            occurred_on=batch.taken_at.date(),
            emit_removed=emit_removed,
        )
        if events:
            s.execute(insert(EventRow), [e.model_dump() for e in events])
    imp.event_count = len(events)

    lessons = 0
    if capture_lessons:
        kept = [k.record for k in dd.kept]
        for c in capture_candidates(prev_map, kept):
            r = c.record
            s.add(
                LessonCandidate(
                    job_id=r.job_id,
                    objectid=r.objectid,
                    import_id=imp.id,
                    market=r.market,
                    vendor=r.vendor,
                    permit_status=r.permit_status,
                    notes_text=r.engineering_notes,
                    redline_text=r.redline_summary,
                    captured_on=batch.taken_at.date(),
                )
            )
            lessons += 1

    reengineering = 0
    if prev_import is not None:
        reengineering = _record_reengineering(s, prev_import, imp, prev_map, dd, batch.taken_at)

    counts = {
        "reengineering": reengineering,
        "rows": len(batch.rows),
        "records": len(norm.records),
        "kept": len(dd.kept),
        "superseded": len(dd.superseded),
        "issues": len(issues),
        "events": len(events),
        "lessons": lessons,
    }
    label = "baseline" if imp.is_baseline else pluralise(len(events), "change")
    ignored = ""
    if batch.unknown_columns:
        shown = ", ".join(batch.unknown_columns[:8]) + (
            ", ..." if len(batch.unknown_columns) > 8 else ""
        )
        ignored = (
            f" Ignored {pluralise(len(batch.unknown_columns), 'column')} that "
            f"{'is' if len(batch.unknown_columns) == 1 else 'are'} not in the Light Plan layout: {shown}."
        )
        log.info("import ignored %d unknown columns", len(batch.unknown_columns))
    return ImportOutcome(
        "ok",
        f"Imported {batch.source_name}: {pluralise(len(norm.records), 'record')}, {pluralise(len(issues), 'issue')}, {label}.{ignored}",
        import_id=imp.id,
        source_name=batch.source_name,
        counts=counts,
    )


def _record_reengineering(s, prev_import, imp, prev_map, dd, taken_at) -> int:
    """An export that clears a job's engineering approved date means re-engineering (team answer,
    December 2026). Raise an escalation, unless a reopen decision made since the previous export
    already raised one (the export is then just Light Plan catching up)."""
    keys = {k.record.objectid: k.job_key for k in dd.kept}
    found = detect_reengineering(prev_map, [k.record for k in dd.kept])
    n = 0
    for r in found:
        recent = s.scalar(
            select(func.count())
            .select_from(EscalationRow)
            .where(
                EscalationRow.job_id == r.job_id,
                EscalationRow.source == "decision",
                EscalationRow.raised_at >= prev_import.taken_at,
            )
        )
        if recent:
            continue
        s.add(
            EscalationRow(
                job_key=keys[r.objectid],
                objectid=r.objectid,
                job_id=r.job_id,
                market=r.market,
                source="detected",
                import_id=imp.id,
                raised_at=taken_at,
            )
        )
        n += 1
    return n


def delete_import(s: Session, import_id: int) -> None:
    """Admin helper for tests and repairs."""
    s.execute(delete(ImportRow).where(ImportRow.id == import_id))
