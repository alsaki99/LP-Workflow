"""cadence profile: describe a real export's shape without revealing its contents."""

import json
import re

from typer.testing import CliRunner

from cadence.cli import app
from cadence.core.clock import FixedClock
from cadence.reports.profile import profile
from tests.conftest import NOW, SMALL

CLOCK = FixedClock(NOW)


def test_profile_lists_the_things_you_need_to_tune_the_rules():
    text = profile(SMALL, CLOCK)
    for section in ("Columns: 46 of 46", "Blank rate", "Status values", "Date formats seen", "Text fields",
                    "Markets:", "What the import would do", "exceptions it would raise", "Date range seen"):  # fmt: skip
        assert section in text, section
    assert "NOT in the known list" in text  # the planted unknown status
    assert re.search(r"BAD_DATE\s+1", text) and re.search(r"MISSING_REQUIRED_FIELD\s+1", text)
    assert "'Engineering Received'" in text


def test_shareable_profile_contains_no_ids_names_or_market_codes():
    text = profile(SMALL, CLOCK, shareable=True)
    rows = json.loads(SMALL.read_text())
    for leak in {r["market"].strip() for r in rows if r["market"] and r["market"].strip()} | {
        rows[0]["permitname"],
        rows[0]["cx_pm_name"],
        rows[0]["municipality"],
    }:
        assert leak not in text, f"leaked {leak!r}"
    assert "engineering_editor" not in text and "market 1" in text


def test_profile_spots_nasty_shapes():
    import tempfile
    from pathlib import Path

    rows = json.loads(SMALL.read_text())
    rows[0]["engineering_notes"] = "x" * 3000 + "\x00"
    rows[1]["engineering_received"] = "2026-11-02"
    rows[2]["engineering_received"] = "yesterday"
    rows[3]["objectid"] = rows[4]["objectid"]
    p = Path(tempfile.mkdtemp()) / "engineering_editor-11-24-2026_09_00_00.json"
    p.write_text(json.dumps(rows))
    text = profile(p, CLOCK)
    assert "1 over 2000" in text and "rows with null bytes: 1" in text
    assert "YYYY-MM-DD" in text and "other" in text and "DUPLICATE_OBJECTID" in text


def test_profile_command_runs_and_does_not_touch_a_database(tmp_path, monkeypatch):
    monkeypatch.setenv("CADENCE_DATABASE_URL", f"sqlite:///{tmp_path / 'never.db'}")
    from cadence.settings import get_settings

    get_settings.cache_clear()
    r = CliRunner().invoke(app, ["profile", str(SMALL), "--shareable"])
    assert r.exit_code == 0 and "Export profile: 60 rows" in r.output
    assert not (tmp_path / "never.db").exists()
    get_settings.cache_clear()
