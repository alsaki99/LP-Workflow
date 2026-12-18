"""Short-lived, synthetic data for the public director demo."""

from __future__ import annotations

import tempfile
from pathlib import Path

from sqlalchemy import select

from cadence import fixtures_gen
from cadence.core.clock import Clock
from cadence.demo_scenarios import scenario_rows
from cadence.rules.config import load_config
from cadence.settings import Settings
from cadence.store.importer import import_file


def seed_demo_state(sessions, settings: Settings, clock: Clock) -> None:
    """Seed the process-local database with synthetic jobs at startup."""
    refuse_real(settings)
    from cadence.store.tables import ImportRow

    with sessions() as session:
        if session.scalar(select(ImportRow.id).limit(1)) is not None:
            return

    config = load_config(settings.config_dir)

    with tempfile.TemporaryDirectory(prefix="lp-workflow-demo-") as folder:
        path = Path(folder) / clock.now().strftime("engineering_editor-%m-%d-%Y_%H_%M_%S.json")
        fixtures_gen.write(scenario_rows(clock.today()), path)
        outcome = import_file(
            path,
            sessions,
            clock,
            emit_removed=config.rules.emit_removed_events,
            capture_lessons=settings.feature_lessons,
            imported_by="synthetic-demo",
        )
        if outcome.status != "ok":
            raise RuntimeError("Could not prepare the synthetic director demo.")


# ---- the hosted demo on Postgres (for example Neon connected to Vercel) ----------------------

SEED_TAG = "synthetic-seed:"  # imported_by on every seeded import, followed by its as-of date
SEED_PROJECTS = 600
SEED_DAYS = 30
SEED_NUMBER = 7
MIGRATE_LOCK_KEY = 0x4C50574D  # one migration at a time across serverless instances


def _migrate(url: str) -> None:
    from sqlalchemy import text

    from cadence.store import db

    engine = db.make_engine(url)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": MIGRATE_LOCK_KEY})
            try:
                db.upgrade(url)
            finally:
                conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": MIGRATE_LOCK_KEY})
    finally:
        engine.dispose()


def migrate_only(url: str) -> None:
    """Bring a real-data database up to date. Never loads anything."""
    if url.startswith("postgresql"):
        _migrate(url)
    else:
        from cadence.store import db

        db.upgrade(url)


def refuse_real(settings: Settings) -> None:
    if settings.real_data:
        raise RuntimeError("Synthetic data is never loaded when CADENCE_DATA_MODE=real.")


def prepare_hosted_seed(sessions, settings: Settings, clock: Clock) -> int:
    """Bring a hosted Postgres database up to date and load the invented backlog (seed/) once.

    Safe to run on every start and from several instances at once: migrations take a lock, the
    importer serializes imports and skips files it already has, and a load cut short by a time limit
    carries on from the next missing day at the next start. A database that already holds other
    imports is left alone. Returns the number of daily files imported by this call."""
    from datetime import date

    refuse_real(settings)
    from cadence import seed as seeder
    from cadence.services import ConfigProvider, Reader
    from cadence.store.tables import ImportRow

    _migrate(settings.database_url)
    with sessions() as session:
        imports = list(
            session.execute(
                select(ImportRow.imported_by, ImportRow.source_name).where(ImportRow.status == "ok")
            )
        )
    seeded = sorted(tag for tag, _ in imports if tag and tag.startswith(SEED_TAG))
    if len(seeded) != len(imports) or len(seeded) >= SEED_DAYS:
        return 0  # someone else's data, or the backlog is already complete
    as_of = date.fromisoformat(seeded[0].removeprefix(SEED_TAG)) if seeded else clock.today()
    config = load_config(settings.config_dir)
    sim, by_day = seeder.make_days(
        as_of, SEED_PROJECTS, SEED_DAYS, SEED_NUMBER, settings.config_dir
    )
    loaded, last_loaded = 0, False
    with tempfile.TemporaryDirectory(prefix="lp-workflow-seed-") as folder:
        last = max(by_day)
        # An interrupted load can resume after the generator changes the bytes of older files.
        loaded_names = {name for _, name in imports}
        pending = {
            day: rows for day, rows in by_day.items() if seeder.export_name(day) not in loaded_names
        }
        for path in seeder.write_exports(pending, Path(folder)):
            outcome = import_file(
                path,
                sessions,
                clock,
                emit_removed=config.rules.emit_removed_events,
                capture_lessons=settings.feature_lessons,
                imported_by=SEED_TAG + as_of.isoformat(),
            )
            if outcome.status not in ("ok", "skipped"):
                raise RuntimeError(f"Could not load the invented backlog: {outcome.message}")
            if outcome.status == "ok":
                loaded += 1
                last_loaded = path.name == seeder.export_name(last)
    if last_loaded:  # only the instance that finished the load adds the sample forecasts and notes
        provider = ConfigProvider(settings.config_dir)
        reader = Reader(sessions, provider, clock, settings.stale_data_hours, workflow_owned=False)
        seeder.add_workflow_records(sessions, reader.view(), provider.get(), clock, SEED_NUMBER)
    return loaded
