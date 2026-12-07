"""Short-lived, synthetic data for the public director demo."""

from __future__ import annotations

import secrets
import tempfile
from datetime import timedelta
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

    today = clock.today()
    yesterday = today - timedelta(days=1)
    seed = secrets.randbelow(10_000_000)
    config = load_config(settings.config_dir)

    with tempfile.TemporaryDirectory(prefix="lp-workflow-demo-") as folder:
        first_path = Path(folder) / f"engineering_editor-{yesterday:%m-%d-%Y}_06_00_00.json"
        second_path = Path(folder) / f"engineering_editor-{today:%m-%d-%Y}_06_00_00.json"
        first = fixtures_gen.make(200, seed, yesterday)
        second = fixtures_gen.evolve(first, 1, seed + 1, today)
        second.extend(scenario_rows(today))
        if settings.import_mode == "initial":
            second_path = Path(folder) / clock.now().strftime(
                "engineering_editor-%m-%d-%Y_%H_%M_%S.json"
            )
            paths = (second_path,)
        else:
            fixtures_gen.write(first, first_path)
            paths = (first_path, second_path)
        fixtures_gen.write(second, second_path)

        for path in paths:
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
