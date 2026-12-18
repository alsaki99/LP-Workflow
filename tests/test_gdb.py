"""The GDB clock: vendors owe GDBs 7 days after permit approval, beside the main route. Synthetic data."""

from datetime import date, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from cadence.core.clock import BUSINESS_TZ
from cadence.rules.config import GdbRules
from cadence.settings import Settings
from cadence.web.app import create_app
from cadence.workflow import gdb as wg
from cadence.workflow.model import Decision, Delivery, WorkflowRecords, as_builts_note
from tests.conftest import ENGINEER, MANAGER, as_user
from tests.test_initial_workflow import JOB, VENDOR, row, upload
from tests.test_intake import outside, post_form

OPENING = "opening-11-23-2026_09_00_00.json"
OTHER_VENDOR_JOB = "MKTA1.A01.001.0002.A"


def at(day, hour=12, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=BUSINESS_TZ)


# ---- the pure clock -----------------------------------------------------------------------------


def decision(i, action, effective, job="J", **kw):
    base = dict(
        id=i, job_key=job, objectid=1, job_id=job, market="M", action=action, reason_code=None,
        reason_text=None, redline_due_on=None, based_on_status="s", based_on_permit_status="p",
        based_on_import_id=1, decided_by="a", decided_at=effective, prev_hash="", row_hash="",
        effective_at=effective,
    )  # fmt: skip
    return Decision(**(base | kw))


def delivery(i, contents, received, job="J", decision_id=None):
    return Delivery(
        id=i, job_key=job, objectid=1, job_id=job, kind="as_builts", vendor="Vendor A",
        reference=contents, received_at=received, recorded_at=received, recorded_by="a",
        source="manual", outcome="recorded", decision_id=decision_id, flags=(),
        note=as_builts_note(contents, None), request_id=f"r{i}",
    )  # fmt: skip


def world(records, rules=GdbRules(enabled=True), now=at(18), status="Engineering Approved",
          permit="Permit Issued", court="vendor"):  # fmt: skip
    eff = {"J": SimpleNamespace(objectid=1, status=status, permit_status=permit,
                                first_seen_in_state=date(2026, 12, 1))}  # fmt: skip
    work = [SimpleNamespace(job_key="J", objectid=1, vendor="Vendor A", court=court)]
    return wg.derive_all(records, eff, work, rules, now=now)


def approved(day=14):
    return WorkflowRecords(decisions=[decision(1, "approve_permit", at(day, 9))])


def test_a_monday_approval_is_due_the_next_monday_at_five_calendar_days():
    g = world(approved(), now=at(15))["J"]
    assert g.approved_on == date(2026, 12, 14) and g.due_at == at(21, 17)


def test_the_same_approval_with_business_days_is_due_wednesday():
    rules = GdbRules(enabled=True, unit="business_days")
    assert world(approved(), rules, now=at(15))["J"].due_at == at(23, 17)


def test_not_late_at_1659_late_at_1700_and_the_days_count():
    assert not world(approved(), now=at(21, 16, 59))["J"].late
    g = world(approved(), now=at(21, 17))["J"]
    assert g.late and g.days_late == 0
    assert world(approved(), now=at(23, 9))["J"].days_late == 2


def test_a_gdb_receipt_clears_it_but_as_builts_alone_do_not():
    def records(contents):
        r = approved()
        r.deliveries.append(delivery(1, contents, at(17)))
        return r

    assert world(records("As-builts"), now=at(22))["J"].late
    for contents in ("GDB", "As-builts and GDB"):
        g = world(records(contents), now=at(22))["J"]
        assert not g.late and g.received_on == date(2026, 12, 17) and g.on_time is True
    late = approved()
    late.deliveries.append(delivery(1, "GDB", at(22)))
    g = world(late, now=at(23))["J"]
    assert g.received_on == date(2026, 12, 22) and g.on_time is False and not g.late


def test_a_voided_receipt_does_not_clear_it():
    r = approved()
    r.deliveries.append(delivery(1, "GDB", at(17), decision_id=9))
    assert not world(r, now=at(22))["J"].late  # counted
    out = wg.derive_all(
        r,
        {"J": SimpleNamespace(objectid=1, status="Engineering Approved",
                              permit_status="Permit Issued", first_seen_in_state=date(2026, 12, 1))},
        [SimpleNamespace(job_key="J", objectid=1, vendor="Vendor A", court="vendor")],
        GdbRules(enabled=True), now=at(22), voided={9},
    )  # fmt: skip
    assert out["J"].late


@pytest.mark.parametrize(
    ("status", "permit", "court"),
    [
        ("Cancelled", "Permit Approved", "excluded"),
        ("Engineering Approved", "Canceled", "excluded"),
        ("Engineering Approved", "On Hold", "on_hold"),
        ("Engineering Approved", "Closed", "done"),
        ("Engineering Received", "Permit Approved", "engineer"),
    ],
)
def test_a_cancelled_held_or_finished_job_has_no_clock(status, permit, court):
    assert world(approved(), status=status, permit=permit, court=court) == {}


def test_a_job_first_seen_already_issued_has_no_known_approval_and_no_clock():
    assert world(WorkflowRecords()) == {}


def test_a_permit_approved_job_starts_from_when_it_was_first_seen_and_an_export_date_wins():
    g = world(WorkflowRecords(), permit="Permit Approved", court="permitting")["J"]
    assert g.approved_on == date(2026, 12, 1)
    r = WorkflowRecords(lp_permit_approved={1: date(2026, 11, 30)})
    assert world(r, permit="Permit Approved", court="permitting")["J"].approved_on == date(
        2026, 11, 30
    )


def test_it_is_config_and_can_be_off_or_start_later():
    assert world(approved(), GdbRules()) == {}  # off unless enabled
    assert world(approved(), GdbRules(enabled=True, start_from=date(2026, 12, 15))) == {}
    with pytest.raises(ValueError):
        GdbRules(due_after_permit_approval=0)
    with pytest.raises(ValueError):
        GdbRules(unit="weeks")
    assert GdbRules().due_after_permit_approval == 7


def test_the_shipped_configs_turn_it_on_with_seven_calendar_days(cfg):
    assert cfg.rules.gdb.enabled and cfg.rules.gdb.due_after_permit_approval == 7
    assert cfg.rules.gdb.unit == "calendar_days" and cfg.rules.gdb.owner == "vendor"


# ---- through the real pages -----------------------------------------------------------------------


@pytest.fixture
def opening(settings, sessions, clock):
    config = settings.model_copy(
        update={"import_mode": Settings.model_fields["import_mode"].default}
    )
    with TestClient(create_app(config, clock)) as client:
        yield client


def ready(key, oid, vendor="Vendor A"):
    return row(
        key,
        oid,
        status="Engineering Approved",
        permitstatus="Not Started",
        engineering_approved="2026-12-01",
        engineering_vendor=vendor,
    )


def view(client):
    return client.app.state.ctx.view()


def setup(opening, clock, approve_day="2026-12-14"):
    clock._now = at(14, 11)
    rows = [ready(JOB, 1), ready(OTHER_VENDOR_JOB, 2, vendor="Vendor B")]
    assert upload(opening, OPENING, rows).is_success
    for key in (JOB, OTHER_VENDOR_JOB):
        assert (
            outside(
                opening, ENGINEER, "submit_permit", "SUB-1", day="2026-12-14", key=key
            ).status_code
            == 303
        )
        assert (
            outside(
                opening, ENGINEER, "approve_permit", "AUTH-1", day=approve_day, key=key
            ).status_code
            == 303
        )


def receive(opening, contents, key=JOB, vendor="Vendor A"):
    return post_form(
        opening, ENGINEER, key, "delivery",
        {"action": "receive_as_builts", "contents": contents, "vendor": vendor,
         "reference": "G-1", "received_at": "2026-12-21T09:00"},
    )  # fmt: skip


def test_approval_starts_a_vendor_clock_that_leaves_the_main_route_alone(opening, clock):
    setup(opening, clock)
    w = view(opening).by_key[JOB]
    assert w.court == "permitting" and w.action == "Permit approved, awaiting issue"
    assert w.gdb_due_at == at(21, 17) and not w.gdb_late
    page = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
    assert (
        "GDBs due from Vendor A: Mon 21 Dec, 5 PM" in page
        and "Late</span>" not in page.split("GDBs due")[1][:400]
    )


def test_late_at_five_and_the_job_page_and_todo_say_so(opening, clock):
    setup(opening, clock)
    clock._now = at(21, 16, 59)
    assert not view(opening).by_key[JOB].gdb_late
    clock._now = at(21, 17)
    w = view(opening).by_key[JOB]
    assert w.gdb_late and w.court == "permitting"  # still permitting's move
    page = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
    assert "GDBs due from Vendor A: Mon 21 Dec, 5 PM" in page and "past due" in page
    todo = as_user(opening, MANAGER).get("/todo").text
    assert "GDBs late from vendors" in todo and todo.count("Vendor A") >= 1
    api = as_user(opening, MANAGER).get("/api/manager/todo").json()
    assert set(api["gdbs_late"]) == {JOB, OTHER_VENDOR_JOB} and api["actionable"] >= 2


def test_the_todo_count_includes_late_gdbs_and_clears_when_received(opening, clock):
    setup(opening, clock)
    clock._now = at(22, 9)
    before = as_user(opening, MANAGER).get("/api/manager/todo").json()
    assert JOB in before["gdbs_late"]
    assert receive(opening, "GDB").status_code == 303
    after = as_user(opening, MANAGER).get("/api/manager/todo").json()
    assert JOB not in after["gdbs_late"] and after["actionable"] == before["actionable"] - 1
    page = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
    assert "GDBs received 21 Dec 2026" in page


def test_as_builts_alone_do_not_clear_it_and_as_builts_and_gdb_do(opening, clock):
    setup(opening, clock)
    clock._now = at(22, 9)
    assert receive(opening, "As-builts").status_code == 303
    assert view(opening).by_key[JOB].gdb_late
    assert receive(opening, "As-builts and GDB").status_code == 303
    assert not view(opening).by_key[JOB].gdb_late


def test_the_vendor_sees_only_their_own_gdbs_and_other_vendors_do_not(opening, clock):
    setup(opening, clock)
    clock._now = at(22, 9)
    page = as_user(opening, VENDOR).get("/").text
    assert "Send GDBs" in page and JOB in page and OTHER_VENDOR_JOB not in page
    assert "Late" in page.split("Send GDBs")[1][:900]
    assert as_user(opening, ENGINEER).get("/").text.count("Send GDBs") == 0


def test_the_board_counts_gdbs_late_in_the_lane_and_the_count_opens_those_jobs(opening, clock):
    setup(opening, clock)
    clock._now = at(22, 9)
    wl = as_user(opening, MANAGER).get("/api/manager/workload").json()
    assert "gdb" in wl["metrics"] and sum(r["gdb"] for r in wl["rows"]) == 2
    row_ = next(r for r in wl["rows"] if r["gdb"])
    jobs = (
        as_user(opening, MANAGER)
        .get("/api/manager/workload", params={"engineer": row_["id"], "metric": "gdb"})
        .json()["jobs"]
    )
    assert len(jobs) == row_["gdb"]
    html = as_user(opening, MANAGER).get("/board").text
    assert "GDBs late" in html


def test_the_recap_names_gdbs_that_became_late_in_the_window(opening, clock):
    setup(opening, clock)
    clock._now = at(22, 11)
    page = as_user(opening, ENGINEER).get("/recap", params={"day": "2026-12-22"}).text
    assert "GDBs late from the vendor" in page


def test_the_vendor_table_shows_gdbs_on_time(opening, clock):
    setup(opening, clock)
    clock._now = at(21, 12)
    assert receive(opening, "GDB").status_code == 303  # on the deadline day
    clock._now = at(22, 9)
    page = as_user(opening, MANAGER).get("/performance").text
    assert "GDBs on time" in page and "1 of 1" in page and "0 of 1" in page
