"""Back up the whole database inside itself, clear it, and restore a backup.

Postgres: a backup is a schema `backup_<YYYYMMDD_HHMM>` holding a copy of every application table
(and alembic_version). SQLite: a file `<backup dir>/<name>.db`. `data_backups` lists them and is
never cleared. Clearing keeps `alembic_version`. Nothing here prints or logs data: only counts.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session, sessionmaker

from cadence.store.importer import IMPORT_LOCK_KEY
from cadence.store.tables import APPEND_ONLY_TABLES, Base, DataBackupRow
from cadence.store.workflow import DECISION_LOCK_KEY
from cadence.workflow.people import mask

log = logging.getLogger("cadence.backup")

NAME = re.compile(r"backup_\d{8}_\d{4}(_\d{1,3})?")
KEEP = {"data_backups", "alembic_version"}  # never cleared, never restored over


class BackupError(Exception):
    """Something the person should hear about in plain words; nothing was changed."""


@dataclass(frozen=True)
class Backup:
    name: str
    kind: str
    created_at: datetime
    actor: str
    counts: dict[str, int]
    schema_revision: str | None

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def _tables() -> list[str]:
    """Application tables in dependency order (parents first), without the bookkeeping ones."""
    return [t.name for t in Base.metadata.sorted_tables if t.name not in KEEP]


def list_backups(sessions: sessionmaker[Session]) -> list[Backup]:
    try:
        with sessions() as s:
            rows = list(s.scalars(select(DataBackupRow).order_by(DataBackupRow.id.desc())))
    except Exception:  # noqa: BLE001 - before the migration the list is simply empty
        return []
    return [
        Backup(r.name, r.kind, r.created_at, r.actor, json.loads(r.counts), r.schema_revision)
        for r in rows
    ]


def new_name(now: datetime, taken: set[str]) -> str:
    base = "backup_" + now.strftime("%Y%m%d_%H%M")
    name, n = base, 1
    while name in taken:
        n += 1
        name = f"{base}_{n}"
    return name


def _check_name(name: str) -> str:
    if not NAME.fullmatch(name):  # names go into SQL as identifiers: only ever our own format
        raise BackupError("That is not a backup name.")
    return name


def _record(c: Connection, name: str, kind: str, now: datetime, actor: str, counts, revision):
    c.execute(
        DataBackupRow.__table__.insert().values(
            name=name,
            kind=kind,
            created_at=now,
            actor=actor,
            counts=json.dumps(counts),
            schema_revision=revision,
        )
    )


# ---- Postgres --------------------------------------------------------------------------------


def _pg_existing(c: Connection, schema: str, names: list[str]) -> list[str]:
    return [
        n
        for n in names
        if c.execute(text("SELECT to_regclass(:n)"), {"n": f'"{schema}"."{n}"'}).scalar()
    ]


def _pg_schema(c: Connection) -> str:
    return c.execute(text("SELECT current_schema()")).scalar_one()


def _pg_revision(c: Connection, schema: str) -> str | None:
    if not _pg_existing(c, schema, ["alembic_version"]):
        return None
    return c.execute(text(f'SELECT version_num FROM "{schema}".alembic_version')).scalar()


def _pg_lock(c: Connection) -> None:
    for key in (IMPORT_LOCK_KEY, DECISION_LOCK_KEY):
        c.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": key})


def _pg_copy_out(c: Connection, name: str, now, actor, kind) -> dict[str, int]:
    schema = _pg_schema(c)
    present = _pg_existing(c, schema, _tables())
    c.exec_driver_sql(f'CREATE SCHEMA "{name}"')
    copy = present + _pg_existing(c, schema, ["alembic_version"])
    for t in copy:
        c.exec_driver_sql(f'CREATE TABLE "{name}"."{t}" AS TABLE "{schema}"."{t}"')
    counts = {
        t: c.execute(text(f'SELECT count(*) FROM "{name}"."{t}"')).scalar_one() for t in present
    }
    _record(c, name, kind, now, actor, counts, _pg_revision(c, schema))
    return counts


def _pg_clear(c: Connection) -> None:
    schema = _pg_schema(c)
    present = _pg_existing(c, schema, _tables())
    guarded = [t for t in present if t in APPEND_ONLY_TABLES]
    for t in guarded:  # the append-only triggers also refuse TRUNCATE; lift them for this statement
        c.exec_driver_sql(f'ALTER TABLE "{schema}"."{t}" DISABLE TRIGGER USER')
    if present:
        names = ", ".join(f'"{schema}"."{t}"' for t in present)
        c.exec_driver_sql(f"TRUNCATE TABLE {names} RESTART IDENTITY CASCADE")
    for t in guarded:
        c.exec_driver_sql(f'ALTER TABLE "{schema}"."{t}" ENABLE TRIGGER USER')


def _pg_copy_back(c: Connection, name: str) -> dict[str, int]:
    schema = _pg_schema(c)
    mine = _pg_existing(c, schema, _tables())
    theirs = set(_pg_existing(c, name, _tables()))
    counts: dict[str, int] = {}
    for t in mine:
        if t not in theirs:
            continue
        cols = [
            r[0]
            for r in c.execute(
                text(
                    "SELECT a.column_name FROM information_schema.columns a "
                    "JOIN information_schema.columns b ON b.column_name = a.column_name "
                    "AND b.table_name = a.table_name AND b.table_schema = :bk "
                    "WHERE a.table_schema = :cur AND a.table_name = :t ORDER BY a.ordinal_position"
                ),
                {"bk": name, "cur": schema, "t": t},
            )
        ]
        listed = ", ".join(f'"{col}"' for col in cols)
        c.exec_driver_sql(
            f'INSERT INTO "{schema}"."{t}" ({listed}) SELECT {listed} FROM "{name}"."{t}"'
        )
        counts[t] = c.execute(text(f'SELECT count(*) FROM "{schema}"."{t}"')).scalar_one()
        if "id" in cols:
            c.execute(
                text(
                    "SELECT setval(pg_get_serial_sequence(:q, 'id'), "
                    f'COALESCE((SELECT max(id) FROM "{schema}"."{t}"), 1), '
                    f'(SELECT max(id) FROM "{schema}"."{t}") IS NOT NULL)'
                ),
                {"q": f'"{schema}"."{t}"'},
            )
    return counts


# ---- SQLite ----------------------------------------------------------------------------------


def _lite(engine: Engine):
    raw = engine.raw_connection()
    return raw, raw.driver_connection


def _lite_triggers(db: sqlite3.Connection) -> list[tuple[str, str]]:
    marks = ",".join("?" for _ in APPEND_ONLY_TABLES)
    return list(
        db.execute(
            f"SELECT name, sql FROM sqlite_master WHERE type='trigger' AND tbl_name IN ({marks})",
            APPEND_ONLY_TABLES,
        )
    )


def _lite_present(db: sqlite3.Connection, schema: str = "main") -> list[str]:
    have = {r[0] for r in db.execute(f"SELECT name FROM {schema}.sqlite_master WHERE type='table'")}
    return [t for t in _tables() if t in have]


def _lite_clear_inside(db: sqlite3.Connection) -> None:
    triggers = _lite_triggers(db)
    for name, _ in triggers:
        db.execute(f'DROP TRIGGER "{name}"')
    present = _lite_present(db)
    for t in reversed(present):
        db.execute(f'DELETE FROM "{t}"')
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'").fetchone():
        for t in present:
            db.execute("DELETE FROM sqlite_sequence WHERE name=?", (t,))
    for _, sql in triggers:
        db.execute(sql)


def _lite_run(engine: Engine, work):
    raw, db = _lite(engine)
    old = db.isolation_level
    db.isolation_level = None  # we say BEGIN and COMMIT ourselves, DDL included
    try:
        db.execute("BEGIN IMMEDIATE")
        try:
            result = work(db)
            db.execute("COMMIT")
            return result
        except BaseException:
            db.execute("ROLLBACK")
            raise
    finally:
        db.isolation_level = old
        raw.close()


def _lite_counts(db: sqlite3.Connection, schema: str = "main") -> dict[str, int]:
    return {
        t: db.execute(f'SELECT count(*) FROM {schema}."{t}"').fetchone()[0]
        for t in _lite_present(db, schema)
    }


def _lite_revision(db: sqlite3.Connection, schema: str = "main") -> str | None:
    try:
        row = db.execute(f"SELECT version_num FROM {schema}.alembic_version").fetchone()
    except sqlite3.OperationalError:
        return None
    return row[0] if row else None


def _lite_snapshot(engine: Engine, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    raw, db = _lite(engine)
    try:
        dest = sqlite3.connect(target)
        try:
            db.backup(dest)  # a consistent copy even while the database is in use
        finally:
            dest.close()
    finally:
        raw.close()


# ---- the two operations the page and the CLI call ---------------------------------------------


def _taken(sessions: sessionmaker[Session]) -> set[str]:
    return {b.name for b in list_backups(sessions)}


def _is_empty(counts: dict[str, int]) -> bool:
    return not any(counts.values())


def backup_and_clear(
    engine: Engine,
    sessions: sessionmaker[Session],
    *,
    actor: str,
    now: datetime,
    backup_dir: Path,
    kind: str = "clear",
) -> Backup:
    """Copy every application table into a new backup, then empty them. One transaction on
    Postgres; on SQLite the file copy is taken first and the clearing is one transaction."""
    name = new_name(now, _taken(sessions))
    if engine.dialect.name == "postgresql":
        with engine.begin() as c:
            _pg_lock(c)
            counts = _pg_copy_out(c, name, now, actor, kind)
            _pg_clear(c)
    elif engine.dialect.name == "sqlite":
        target = backup_dir / f"{name}.db"
        _lite_snapshot(engine, target)

        def work(db):
            counts = _lite_counts(db)
            _lite_record(db, name, kind, now, actor, counts)
            _lite_clear_inside(db)
            return counts

        counts = _lite_run(engine, work)
    else:
        raise BackupError("Backups need Postgres or SQLite.")
    log.info(
        "backup taken name=%s kind=%s tables=%d rows=%d by=%s",
        name,
        kind,
        len(counts),
        sum(counts.values()),
        mask(actor),
    )
    return Backup(name, kind, now, actor, counts, None)


def restore(
    engine: Engine,
    sessions: sessionmaker[Session],
    name: str,
    *,
    actor: str,
    now: datetime,
    backup_dir: Path,
) -> dict[str, int]:
    """Replace what is in the database with a backup. Whatever is there now is first saved as its
    own backup (kind pre-restore), so a restore can be undone."""
    _check_name(name)
    known = {b.name: b for b in list_backups(sessions)}
    chosen = known.get(name)
    if chosen is None:
        raise BackupError("That backup is not in the list.")
    taken = set(known)
    safety = new_name(now, taken)
    if engine.dialect.name == "postgresql":
        with engine.begin() as c:
            _pg_lock(c)
            schema = _pg_schema(c)
            if not c.execute(
                text("SELECT 1 FROM information_schema.schemata WHERE schema_name = :n"),
                {"n": name},
            ).scalar():
                raise BackupError("The copy of that backup is no longer in the database.")
            if chosen.schema_revision != _pg_revision(c, schema):
                raise BackupError(
                    "The database has been upgraded since that backup, so it cannot be restored "
                    "here. Nothing was changed."
                )
            if not _is_empty(
                {
                    t: c.execute(text(f'SELECT count(*) FROM "{schema}"."{t}"')).scalar_one()
                    for t in _pg_existing(c, schema, _tables())
                }
            ):
                _pg_copy_out(c, safety, now, actor, "pre-restore")
            _pg_clear(c)
            counts = _pg_copy_back(c, name)
    elif engine.dialect.name == "sqlite":
        source = backup_dir / f"{name}.db"
        if not source.exists():
            raise BackupError("The file for that backup is missing.")
        _lite_snapshot(engine, backup_dir / f"{safety}.db")
        counts, before = _lite_restore(engine, source, chosen, safety, now, actor)
        if _is_empty(before):  # nothing was there to lose
            (backup_dir / f"{safety}.db").unlink(missing_ok=True)
    else:
        raise BackupError("Backups need Postgres or SQLite.")
    log.info("backup restored name=%s tables=%d rows=%d", name, len(counts), sum(counts.values()))
    return counts


def _lite_record(db: sqlite3.Connection, name, kind, now, actor, counts) -> None:
    stamp = now.astimezone(UTC).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S.%f")
    db.execute(
        "INSERT INTO data_backups (name, kind, created_at, actor, counts, schema_revision) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (name, kind, stamp, actor, json.dumps(counts), _lite_revision(db)),
    )


def _lite_restore(engine: Engine, source: Path, chosen: Backup, safety, now, actor):
    raw, db = _lite(engine)
    old = db.isolation_level
    db.isolation_level = None
    counts: dict[str, int] = {}
    try:
        db.execute("ATTACH DATABASE ? AS bk", (str(source),))  # not allowed inside a transaction
        try:
            db.execute("BEGIN IMMEDIATE")
            try:
                before = _lite_counts(db)
                if chosen.schema_revision != _lite_revision(db):
                    raise BackupError(
                        "The database has been upgraded since that backup, so it cannot be "
                        "restored here. Nothing was changed."
                    )
                triggers = _lite_triggers(db)
                _lite_clear_inside(db)
                for tname, _ in triggers:
                    db.execute(f'DROP TRIGGER "{tname}"')
                theirs = set(_lite_present(db, "bk"))
                for t in _lite_present(db):
                    if t not in theirs:
                        continue
                    cols = [r[1] for r in db.execute(f'PRAGMA main.table_info("{t}")')]
                    have = {r[1] for r in db.execute(f'PRAGMA bk.table_info("{t}")')}
                    listed = ", ".join(f'"{col}"' for col in cols if col in have)
                    db.execute(f'INSERT INTO main."{t}" ({listed}) SELECT {listed} FROM bk."{t}"')
                    counts[t] = db.execute(f'SELECT count(*) FROM main."{t}"').fetchone()[0]
                for _, sql in triggers:
                    db.execute(sql)
                if not _is_empty(before):
                    _lite_record(db, safety, "pre-restore", now, actor, before)
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        finally:
            db.execute("DETACH DATABASE bk")
    finally:
        db.isolation_level = old
        raw.close()
    return counts, before
