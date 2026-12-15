"""The persistent local pilot (cadence/pilot.py, pilot/config): invented data, one opening import."""

from __future__ import annotations

import filecmp
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from cadence import pilot
from cadence.cli import app as cli_app
from cadence.core.clock import BUSINESS_TZ, FixedClock
from cadence.ingest.base import SOURCE_COLUMNS
from cadence.rules.config import check_config
from cadence.services import ConfigProvider, Reader
from cadence.settings import Settings
from cadence.store.db import make_engine, make_session_factory
from cadence.web.app import create_app
from tests.conftest import ROOT, as_user
from tests.test_web import csrf_of

CONFIG = ROOT / "pilot" / "config"
ADMIN = "marta.lindqvist@example.com"
AVA = "ava.brightwell@example.com"
CHLOE = "chloe.dunmore@example.com"
VENDOR = "vera.stanhope@example.com"


@pytest.fixture
def pilot_clock() -> FixedClock:
    from datetime import datetime

    return FixedClock(datetime(2026, 12, 15, 10, 0, tzinfo=BUSINESS_TZ))  # a Tuesday


def pilot_settings(tmp_path, db) -> Settings:
    return Settings(
        _env_file=None,
        env="test",
        auth_mode="none",
        import_mode="initial",
        secret_key="test-secret-key-0123456789",
        database_url=f"sqlite:///{db}",
        config_dir=CONFIG,
        data_dir=tmp_path / "data",
        outbox_dir=tmp_path / "outbox",
        base_url="http://testserver",
    )


@pytest.fixture
def built(tmp_path, pilot_clock):
    target = tmp_path / "pilot.db"
    result = pilot.build_pilot(target, CONFIG, pilot_clock)
    return target, result


def view_of(target, clock):
    sessions = make_session_factory(make_engine(f"sqlite:///{target}"))
    provider = ConfigProvider(CONFIG)
    return Reader(sessions, provider, clock, 30 * 24, workflow_owned=True).view(), provider.get()


def test_pilot_config_is_valid_and_shares_the_rules_with_config():
    assert check_config(CONFIG) == []
    for name in ("rules.yaml", "reasons.yaml", "kpis.yaml", "lesson_tags.yaml"):
        assert filecmp.cmp(CONFIG / name, ROOT / "seed" / "config" / name, shallow=False), name
    text = (CONFIG / "users.yaml").read_text() + (CONFIG / "markets.yaml").read_text()
    assert "@" not in text.replace("@example.com", "")  # invented addresses only


def test_pilot_rows_are_stable_and_follow_the_export_contract():
    a, b = pilot.pilot_rows(date(2026, 12, 15)), pilot.pilot_rows(date(2026, 12, 15))
    assert a == b
    assert all(set(r) == set(SOURCE_COLUMNS) for r in a)
    assert len({r["permitname"] for r in a}) == len(a) == len({r["objectid"] for r in a})


def test_opening_fixture_has_the_walkthrough_cast(built, pilot_clock):
    target, result = built
    assert result.jobs == len(pilot.JOBS)
    view, cfg = view_of(target, pilot_clock)
    assert len(cfg.users.with_role("engineer")) == 8
    shared = [c for c, m in cfg.markets.markets.items() if len(m.engineers) == 2]
    assert shared == ["MKPE1"]
    by_id = {w.job_id: w for w in view.work_items}
    stages = {(w.status, w.permit_status) for w in view.work_items}
    for stage in [
        ("Engineering Received", "Not Started"),
        ("Engineering Redline", "Not Started"),
        ("Engineering in Progress", "Not Started"),
        ("Engineering Approved", "Not Started"),
        ("Engineering Approved", "Permit Submitted"),
        ("Engineering Approved", "Permit Rejected"),
        ("Engineering Approved", "Permit Approved"),
        ("Engineering Approved", "Permit Issued"),
    ]:
        assert stage in stages, stage
    # an unassigned job, a specialist job, an overdue review and a vendor-held walkthrough job
    assert by_id[pilot.UNASSIGNED_JOB].market not in cfg.markets.markets
    assert by_id[pilot.SPECIALIST_JOB].market == "MKPX1"
    assert by_id[pilot.OVERDUE_REVIEW_JOB].is_stale
    assert by_id[pilot.VENDOR_WALKTHROUGH_JOB].court == "vendor"
    assert by_id[pilot.LATE_VENDOR_JOB].court == "vendor"
    # the engineer of MKPC1 has no work at all
    assert cfg.markets.markets["MKPC1"].engineers == ("farid.haldane@example.com",)
    assert not [w for w in view.work_items if w.market == "MKPC1"]
    # the vendor commitment on the redline job was recorded
    assert by_id[pilot.LATE_VENDOR_JOB].vendor_forecast is not None


def test_late_vendor_forecast_is_in_the_past(built, pilot_clock):
    target, _ = built
    view, _cfg = view_of(target, pilot_clock)
    (forecast,) = view.records.forecasts
    assert forecast.forecast_on < pilot_clock.today()
    assert forecast.job_key == pilot.LATE_VENDOR_JOB
    late = next(w for w in view.work_items if w.job_id == pilot.LATE_VENDOR_JOB)
    assert late.vendor_forecast == forecast.forecast_on and late.is_stale


def test_pilot_make_refuses_an_existing_target(built, pilot_clock, tmp_path):
    target, _ = built
    before = target.read_bytes()
    with pytest.raises(pilot.PilotTargetExists):
        pilot.build_pilot(target, CONFIG, pilot_clock)
    assert target.read_bytes() == before  # nothing was touched
    result = CliRunner().invoke(cli_app, ["pilot", "make", "--target", str(target)])
    assert result.exit_code == 1 and "fresh trial" in result.output
    assert target.read_bytes() == before
    # a new explicit target is a fresh, separate trial
    other = tmp_path / "pilot-2.db"
    assert pilot.build_pilot(other, CONFIG, pilot_clock).target == other


def test_failed_opening_file_leaves_intake_open_success_locks_and_second_is_refused(
    tmp_path, pilot_clock
):
    settings = pilot_settings(tmp_path, tmp_path / "fresh.db")
    from cadence.store.db import create_all

    engine = make_engine(settings.database_url)
    create_all(engine)
    engine.dispose()
    good = pilot.pilot_rows(pilot_clock.today())
    bad = [dict(good[0]), dict(good[1], market="")]
    name = "opening-12-15-2026_09_00_00.json"

    def upload(client, rows):
        as_user(client, ADMIN)
        csrf = csrf_of(client.get("/admin/imports").text)
        return client.post(
            "/admin/imports", data={"csrf": csrf}, files={"file": (name, json.dumps(rows))}
        )

    with TestClient(create_app(settings, pilot_clock)) as client:
        assert upload(client, bad).status_code == 400
        assert 'name="file"' in as_user(client, ADMIN).get("/admin/imports").text  # still open
        ok = upload(client, good)
        assert ok.status_code == 200 and 'name="file"' not in ok.text  # locked
        assert upload(client, good[:3]).status_code == 409  # a second load is refused
        assert len(as_user(client, ADMIN).get("/api/queue?scope=all").json()["items"]) >= 1


def test_a_saved_note_survives_restarting_the_app(built, pilot_clock, tmp_path):
    target, _ = built
    settings = pilot_settings(tmp_path, target)
    key = pilot.TWO_REVISIONS_JOB
    text = "Synthetic note: confirm the second crossing before approving."
    with TestClient(create_app(settings, pilot_clock)) as client:
        as_user(client, CHLOE)
        page = client.get(f"/items/{key}")
        assert page.status_code == 200
        saved = client.post(
            f"/items/{key}/note",
            follow_redirects=False,
            data={"reason_code": "other", "reason_text": text, "csrf": csrf_of(page.text)},
        )
        assert saved.status_code == 303
        assert text in client.get(f"/items/{key}").text
    # a brand new app and database connection against the same file: nothing is re-imported or reset
    with TestClient(create_app(settings, pilot_clock)) as again:
        as_user(again, CHLOE)
        assert text in again.get(f"/items/{key}").text
        health = as_user(again, ADMIN).get("/health").json()
        assert health["latest_import"] is not None
    view, _cfg = view_of(target, pilot_clock)
    assert len([w for w in view.work_items if w.job_id == key]) == 1
