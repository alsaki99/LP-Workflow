"""Light Plan no longer exports an as-builts date. Route, completion and closeout read LP Flow's own
receipts; an older file that still carries the date keeps working. Synthetic data only."""

import pytest
from fastapi.testclient import TestClient

from cadence.settings import Settings
from cadence.web.app import create_app
from tests.conftest import ENGINEER, MANAGER, as_user
from tests.test_construction import as_builts, construct, issued, state, tick, wi
from tests.test_initial_workflow import VENDOR, current, record, upload

JOB_KEY = "MKTA1.A01.001.0001.A"
OPENING = "opening-11-23-2026_09_00_00.json"


@pytest.fixture
def opening(settings, sessions, clock):
    config = settings.model_copy(
        update={"import_mode": Settings.model_fields["import_mode"].default}
    )
    with TestClient(create_app(config, clock)) as client:
        yield client


def test_an_issued_job_waits_for_a_gdb_receipt_in_lp_flow_not_for_a_light_plan_date(opening):
    assert upload(opening, OPENING, [issued()]).is_success
    w = wi(opening)
    assert (w.court, w.stage) == ("vendor", "gdbs")  # R13A: GDBs and as-builts outstanding
    assert w.action == "GDBs and as-builts outstanding"
    assert record(opening, VENDOR, "receive_as_builts").status_code == 303
    done = current(opening, MANAGER)["work_item"]
    assert (done["stage"], done["decision_sync"]) == ("complete", "recorded")
    assert (
        opening.app.state.ctx.view().effective[JOB_KEY].as_builts_received is not None
    )  # LP Flow's date
    # the Light Plan file has no column for it, so nothing is asked of anyone in Light Plan
    lp = as_user(opening, MANAGER).get("/admin/lp-updates.csv").text.lstrip("\ufeff")
    assert "as_builts" not in lp.splitlines()[0]


def test_an_older_file_that_still_carries_the_date_completes_the_job_at_once(opening):
    old = issued(as_builts_recieved="11/01/2026", customer_ntp="Yes")
    assert upload(opening, OPENING, [old]).is_success
    w = wi(opening)
    assert (w.court, w.stage) == ("done", "complete")


def test_a_gdb_receipt_in_lp_flow_is_all_construction_closeout_needs(opening, clock):
    assert upload(opening, OPENING, [issued()]).is_success
    assert construct(opening, ENGINEER, "start").status_code == 303
    assert state(opening) == "in_construction"
    refused = construct(opening, ENGINEER, "closeout")
    assert refused.status_code == 409 and "Record the as-built receipt first" in refused.text
    tick(clock, hours=1)
    assert as_builts(opening, ENGINEER).status_code == 303
    tick(clock, hours=1)
    assert construct(opening, ENGINEER, "closeout").status_code == 303
    assert state(opening) == "closed" and wi(opening).stage == "complete"
