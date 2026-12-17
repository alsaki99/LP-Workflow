import json
import sqlite3
from datetime import date

import pytest
from sqlalchemy import func, select

from cadence import fixtures_gen
from cadence.store import importer as importer_mod
from cadence.store.importer import import_file
from cadence.store.state import baseline_import, history, latest_import, load_current_items
from cadence.store.tables import (
    DQIssueRow,
    EventRow,
    ImportRow,
    LessonCandidate,
    SnapshotRecord,
)
from tests.conftest import DAY1, DAY2, DAY3, MANAGER, NOW


def count(s, model):
    return s.scalar(select(func.count()).select_from(model))


def test_first_import_is_baseline_with_no_events(sessions, clock, days):
    out = import_file(days["d1"], sessions, clock)
    assert out.status == "ok" and out.counts["events"] == 0 and out.counts["rows"] == 120
    with sessions() as s:
        imp = latest_import(s)
        assert imp.is_baseline and imp.record_count == out.counts["records"]
        assert count(s, EventRow) == 0 and count(s, SnapshotRecord) == imp.record_count
        assert count(s, DQIssueRow) == imp.issue_count > 0


def test_same_file_twice_is_skipped_not_an_error(sessions, clock, days):
    import_file(days["d1"], sessions, clock)
    again = import_file(days["d1"], sessions, clock)
    assert again.status == "skipped" and "already imported" in again.message
    with sessions() as s:
        assert count(s, ImportRow) == 1


def test_same_content_different_name_is_still_skipped(sessions, clock, days, tmp_path):
    import_file(days["d1"], sessions, clock)
    twin = tmp_path / "engineering_editor-11-24-2026_12_00_00.json"
    twin.write_bytes(days["d1"].read_bytes())
    assert import_file(twin, sessions, clock).status == "skipped"


def test_evolved_file_produces_events_and_lessons(sessions, clock, days):
    import_file(days["d1"], sessions, clock)
    out = import_file(days["d2"], sessions, clock)
    assert out.status == "ok" and out.counts["events"] > 0
    with sessions() as s:
        kinds = set(s.scalars(select(EventRow.kind)))
        assert {"STATUS_CHANGED", "ADDED"} <= kinds
        assert count(s, ImportRow) == 2 and not latest_import(s).is_baseline
        assert count(s, LessonCandidate) > 0


def test_out_of_order_file_is_refused_unless_forced(sessions, clock, days):
    import_file(days["d2"], sessions, clock)
    refused = import_file(days["d1"], sessions, clock)
    assert refused.status == "refused" and "--force-backfill" in refused.message
    with sessions() as s:
        assert count(s, ImportRow) == 1
    assert import_file(days["d1"], sessions, clock, force_backfill=True).status == "ok"


def test_failure_rolls_back_and_is_recorded(sessions, clock, days, monkeypatch):
    import_file(days["d1"], sessions, clock)
    with sessions() as s:
        before = (count(s, SnapshotRecord), count(s, EventRow))

    def boom(*a, **k):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(importer_mod.differ, "diff", boom)
    out = import_file(days["d2"], sessions, clock)
    assert out.status == "failed" and "disk on fire" in out.message
    with sessions() as s:
        assert (count(s, SnapshotRecord), count(s, EventRow)) == before  # nothing half-written
        failed = s.scalars(select(ImportRow).where(ImportRow.status == "failed")).one()
        assert "disk on fire" in failed.error
        assert latest_import(s).is_baseline  # latest *successful* import unchanged
    monkeypatch.undo()
    assert import_file(days["d2"], sessions, clock).status == "ok"  # a retry works


def test_bad_files_record_a_failed_import(sessions, clock, tmp_path):
    p = tmp_path / "engineering_editor-11-23-2026_09_00_00.json"
    p.write_text(json.dumps([{"objectid": 1}]))
    out = import_file(p, sessions, clock)
    assert out.status == "failed" and "missing required columns" in out.message
    with sessions() as s:
        assert s.scalars(select(ImportRow)).one().status == "failed"


def test_unreadable_path(sessions, clock, tmp_path):
    assert import_file(tmp_path / "nope.json", sessions, clock).status == "failed"


def test_removed_events_can_be_disabled(sessions, clock, days):
    import_file(days["d1"], sessions, clock)
    import_file(days["d2"], sessions, clock, emit_removed=False)
    with sessions() as s:
        assert "REMOVED" not in set(s.scalars(select(EventRow.kind)))


def test_state_first_seen_and_baseline_flag(loaded, clock):
    with loaded() as s:
        items = load_current_items(s)
        base_date = baseline_import(s).taken_at.date()
        changed = {
            oid
            for oid in s.scalars(select(EventRow.objectid).where(EventRow.kind == "STATUS_CHANGED"))
        }
        assert date(2026, 11, 24) == latest_import(s).taken_at.date()
    moved = [i for i in items if i.objectid in changed]
    still = [i for i in items if i.objectid not in changed and i.first_seen_is_baseline]
    assert moved and still
    assert all(
        i.first_seen_in_state == date(2026, 11, 24) and not i.first_seen_is_baseline for i in moved
    )
    assert all(i.first_seen_in_state == base_date for i in still)


def test_state_dedupes_and_keeps_superseded_ids(loaded):
    with loaded() as s:
        items = load_current_items(s)
    keys = [i.job_key for i in items]
    assert len(keys) == len(set(keys))
    twin = next(i for i in items if i.superseded_ids and "#" not in i.job_key)
    assert twin.status != "Cancelled"  # the live row of a cancelled twin pair wins
    dup = [i for i in items if "#" in i.job_key]
    assert len(dup) == 2  # the planted active duplicate


def test_history_is_newest_first(loaded):
    with loaded() as s:
        oid, job = s.execute(select(EventRow.objectid, EventRow.job_id).limit(1)).one()
        ev = history(s, job)
    assert ev and [e.occurred_on for e in ev] == sorted((e.occurred_on for e in ev), reverse=True)


def test_empty_database_has_no_items(sessions):
    with sessions() as s:
        assert load_current_items(s) == [] and latest_import(s) is None


def test_load_current_items_is_fast_for_3000_rows(sessions, clock, tmp_path):
    import time

    p = tmp_path / DAY1
    fixtures_gen.write(fixtures_gen.make(3000, 5, date(2026, 11, 23)), p)
    import_file(p, sessions, clock)
    t = time.perf_counter()
    with sessions() as s:
        items = load_current_items(s)
    assert len(items) > 2900 and time.perf_counter() - t < 1.5


def test_alembic_upgrade_creates_all_tables_and_constraints(tmp_path):
    from cadence.store.db import upgrade

    db = tmp_path / "m.db"
    upgrade(f"sqlite:///{db}")
    c = sqlite3.connect(db)
    tables = {r[0] for r in c.execute("select name from sqlite_master where type='table'")}
    assert {
        "imports",
        "snapshot_records",
        "events",
        "dq_issues",
        "digest_runs",
        "lessons_candidates",
    } <= tables
    idx = {r[0] for r in c.execute("select name from sqlite_master where type='index'")}
    assert (
        "ix_snapshot_records_job_id" in idx
        and "ix_events_job_id" in idx
        and "ix_events_import_id" in idx
    )
    c.execute(
        "insert into imports(source_name,file_sha256,taken_at,imported_at,row_count,record_count,"
        "issue_count,event_count,is_baseline,status) values('a','h','2026-01-01','2026-01-01',0,0,0,0,0,'ok')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        c.execute(
            "insert into imports(source_name,file_sha256,taken_at,imported_at,row_count,record_count,"
            "issue_count,event_count,is_baseline,status) values('b','h','2026-01-01','2026-01-01',0,0,0,0,0,'ok')"
        )


def test_models_match_the_migration(tmp_path):
    """The migration must create exactly what the tables module declares."""
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from sqlalchemy import create_engine

    from cadence.store.db import upgrade
    from cadence.store.tables import Base

    db = tmp_path / "d.db"
    upgrade(f"sqlite:///{db}")
    with create_engine(f"sqlite:///{db}").connect() as conn:
        diffs = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diffs == []


def test_datetimes_round_trip_aware(sessions, clock, days):
    import_file(days["d1"], sessions, clock)
    with sessions() as s:
        imp = latest_import(s)
        assert imp.taken_at.tzinfo is not None and imp.taken_at.hour == 9
        assert imp.imported_at == NOW


def test_file_names_constants():
    assert DAY1 < DAY2 < DAY3


def test_the_suite_runs_on_the_database_it_claims(settings, sessions):
    """With CADENCE_TEST_POSTGRES_URL set this must really be Postgres, not SQLite."""
    import os

    with sessions() as s:
        dialect = s.get_bind().dialect.name
    assert dialect == ("postgresql" if os.environ.get("CADENCE_TEST_POSTGRES_URL") else "sqlite")


def test_postgres_migration_matches_the_models_and_downgrades(database_url):
    """The migration is what a real deployment runs. Only meaningful on Postgres."""
    import os

    import pytest
    from alembic import command
    from alembic.autogenerate import compare_metadata
    from alembic.config import Config
    from alembic.migration import MigrationContext
    from sqlalchemy import create_engine, inspect

    from cadence.store.db import _project_root, upgrade
    from cadence.store.tables import Base

    if not os.environ.get("CADENCE_TEST_POSTGRES_URL"):
        pytest.skip("Postgres only")
    upgrade(database_url)
    eng = create_engine(database_url)
    with eng.connect() as conn:
        assert compare_metadata(MigrationContext.configure(conn), Base.metadata) == []
    assert {
        "imports",
        "snapshot_records",
        "events",
        "dq_issues",
        "digest_runs",
        "lessons_candidates",
    } <= set(inspect(eng).get_table_names())
    cfg = Config(str(_project_root() / "alembic.ini"))
    cfg.set_main_option("script_location", str(_project_root() / "migrations"))
    cfg.set_main_option("sqlalchemy.url", database_url)
    command.downgrade(cfg, "base")
    assert set(inspect(create_engine(database_url)).get_table_names()) <= {"alembic_version"}
    eng.dispose()


def test_a_database_behind_the_migrations_gets_an_upgrade_message(settings, tmp_path, clock):
    """A database upgraded only to an older revision must not show 'Something went wrong'."""
    import logging

    from fastapi.testclient import TestClient

    from cadence.store.db import make_engine, schema_is_behind, upgrade
    from cadence.web.app import create_app

    url = f"sqlite:///{tmp_path / 'old.db'}"
    upgrade(url, "0005")
    assert schema_is_behind(make_engine(url))
    settings = settings.model_copy(update={"database_url": url})
    app = create_app(settings, clock)
    records: list[str] = []

    class Grab(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage())

    logging.getLogger("cadence.web").addHandler(Grab())
    with TestClient(app, raise_server_exceptions=False) as c:
        r = c.get("/queue", headers={"x-cadence-test-user": MANAGER})
    assert r.status_code == 503
    assert "cadence db upgrade" in r.text
    assert "Traceback" not in r.text and "SQL" not in r.text and "no such table" not in r.text
    assert any("cadence db upgrade" in m for m in records)
    upgrade(url)
    assert not schema_is_behind(make_engine(url))
