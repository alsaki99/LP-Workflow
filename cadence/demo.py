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


def prepare_hosted_seed(sessions, settings: Settings, clock: Clock) -> int:
    """Bring a hosted Postgres database up to date and load the invented backlog (seed/) once.

    Safe to run on every start and from several instances at once: migrations take a lock, the
    importer serializes imports and skips files it already has, and a load cut short by a time limit
    carries on from the next missing day at the next start. A database that already holds other
    imports is left alone. Returns the number of daily files imported by this call."""
    from datetime import date

    from cadence import seed as seeder
    from cadence.services import ConfigProvider, Reader
    from cadence.store.tables import ImportRow

    _migrate(settings.database_url)
    with sessions() as session:
        tags = list(session.scalars(select(ImportRow.imported_by).where(ImportRow.status == "ok")))
    seeded = sorted(t for t in tags if t and t.startswith(SEED_TAG))
    if len(seeded) != len(tags) or len(seeded) >= SEED_DAYS:
        return 0  # someone else's data, or the backlog is already complete
    as_of = date.fromisoformat(seeded[0].removeprefix(SEED_TAG)) if seeded else clock.today()
    config = load_config(settings.config_dir)
    sim, by_day = seeder.make_days(
        as_of, SEED_PROJECTS, SEED_DAYS, SEED_NUMBER, settings.config_dir
    )
    loaded, last_loaded = 0, False
    with tempfile.TemporaryDirectory(prefix="lp-workflow-seed-") as folder:
        seeder.write_exports(by_day, Path(folder))
        last = max(by_day)
        for day in sorted(by_day):
            outcome = import_file(
                Path(folder) / seeder.export_name(day),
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
                last_loaded = day == last
    if last_loaded:  # only the instance that finished the load adds the sample forecasts and notes
        provider = ConfigProvider(settings.config_dir)
        reader = Reader(sessions, provider, clock, settings.stale_data_hours, workflow_owned=False)
        seeder.add_workflow_records(sessions, reader.view(), provider.get(), clock, SEED_NUMBER)
    return loaded
