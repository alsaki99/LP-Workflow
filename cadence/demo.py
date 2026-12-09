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
