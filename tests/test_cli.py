import json
import shutil

import pytest
from typer.testing import CliRunner

from cadence.cli import app
from cadence.settings import get_settings
from tests.conftest import DAY1, DAY2, ENGINEER, ROOT

runner = CliRunner()


@pytest.fixture
def env(tmp_path, monkeypatch, days):
    cfg = tmp_path / "config"
    shutil.copytree(ROOT / "config", cfg)
    for k, v in {
        "CADENCE_ENV": "test",
        "CADENCE_AUTH_MODE": "none",
        "CADENCE_IMPORT_MODE": "recurring",
        "CADENCE_DATABASE_URL": f"sqlite:///{tmp_path / 'cli.db'}",
        "CADENCE_CONFIG_DIR": str(cfg),
        "CADENCE_DATA_DIR": str(tmp_path / "data"),
        "CADENCE_OUTBOX_DIR": str(tmp_path / "outbox"),
    }.items():
        monkeypatch.setenv(k, v)
    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


def run(*args):
    return runner.invoke(app, list(args))


def test_help_lists_every_documented_command():
    out = run("--help").output
    for cmd in (
        "import",
        "import-latest",
        "queue",
        "reconcile",
        "fixtures",
        "config",
        "db",
        "digest",
    ):
        assert cmd in out


def test_config_check_ok_and_every_problem(env):
    assert run("config", "check").output.strip() == "OK"
    rules = env / "config" / "rules.yaml"
    rules.write_text(
        rules.read_text().replace(
            "court: engineer\n    action: Review", "court: nobody\n    action: Review", 1
        )
    )
    (env / "config" / "markets.yaml").write_text(
        "markets: [{code: X, engineers: [ghost@example.com]}]"
    )
    r = run("config", "check")
    assert r.exit_code == 1 and "R04" in r.output and "ghost@example.com" in r.output


def test_full_flow_through_the_cli(env, days):
    assert "up to date" in run("db", "upgrade").output
    r = run("import", str(days["d1"]))
    assert r.exit_code == 0 and "baseline" in r.output
    assert run("import", str(days["d1"])).output.startswith("SKIPPED")
    r = run("import", str(days["d2"]))
    assert r.exit_code == 0 and "changes" in r.output
    older = run("import", str(days["d1"].with_name("engineering_editor-11-01-2026_09_00_00.json")))
    assert older.exit_code != 0  # missing file

    q = run("queue", "--user", ENGINEER)
    assert q.exit_code == 0 and "Engineer One" in q.output and "Review submission" in q.output
    rows = json.loads(run("queue", "--user", ENGINEER, "--json").output)
    assert rows and all(ENGINEER in w["assignees"] for w in rows)
    ages = [w["age_days"] for w in rows if w["age_days"] is not None]
    assert ages == sorted(ages, reverse=True)
    assert run("queue", "--user", ENGINEER, "--tab", "waiting").exit_code == 0
    assert run("queue", "--user", "ghost@example.com").exit_code == 1

    csv_path = env / "rec.csv"
    r = run("reconcile", "--out", str(csv_path))
    assert r.exit_code == 0 and "Totals reconcile" in r.output and csv_path.exists()

    r = run("digest", "run", "--preview", "--date", "2026-11-24")
    assert r.exit_code == 0 and "Sent 3" in r.output
    assert (env / "outbox" / "2026-11-24" / f"{ENGINEER}.eml").exists()


def test_reconcile_and_queue_before_any_import(env):
    run("db", "upgrade")
    assert run("reconcile").exit_code == 1 and "No imports yet" in run("reconcile").output


def test_import_latest_picks_up_the_folder_oldest_first(env, days):
    run("db", "upgrade")
    inc = env / "data" / "incoming"
    inc.mkdir(parents=True)
    shutil.copy(days["d2"], inc / DAY2)  # copied out of order on purpose
    shutil.copy(days["d1"], inc / DAY1)
    r = run("import-latest")
    assert r.exit_code == 0
    assert r.output.index(DAY1) < r.output.index(DAY2)
    assert run("import-latest").exit_code == 0  # idempotent: both skipped
    shutil.rmtree(inc)
    inc.mkdir()
    assert "No files" in run("import-latest").output


def test_digest_is_idempotent_from_the_cli(env, days):
    run("db", "upgrade")
    run("import", str(days["d1"]))
    first = run("digest", "run", "--date", "2026-11-24")
    second = run("digest", "run", "--date", "2026-11-24")
    assert "Sent 3" in first.output and "skipped 3" in second.output
    assert "Sent 3" in run("digest", "run", "--date", "2026-11-24", "--force").output
    assert "Sent 1" in run("digest", "run", "--date", "2026-11-25", "--user", ENGINEER).output
