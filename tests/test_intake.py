"""Recording deliveries and outside permit events by hand (task 05). Synthetic data only."""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from cadence.core.clock import BUSINESS_TZ, FixedClock
from cadence.settings import Settings
from cadence.store import workflow as store
from cadence.store.workflow import load_records
from cadence.web.app import create_app
from tests.conftest import ADMIN, ENGINEER, ENGINEER2, ENGINEER3, MANAGER, PERMITTING, as_user
from tests.test_initial_workflow import JOB, VENDOR, row, upload
from tests.test_web import csrf_of

OPENING = "opening-11-23-2026_09_00_00.json"


@pytest.fixture
def opening(settings, sessions, clock):
    config = settings.model_copy(
        update={"import_mode": Settings.model_fields["import_mode"].default}
    )
    with TestClient(create_app(config, clock)) as client:
        yield client


def in_progress(key=JOB, objectid=1, **changes):
    """A job the vendor still holds (the state a delivery moves into engineering review)."""
    base = {
        "status": "Engineering in Progress",
        "engineering_in_progress": "2026-11-16",
        "engineering_received": None,
    }
    return row(key, objectid, **(base | changes))


def work(client, user, key=JOB):
    return as_user(client, user).get(f"/api/items/{key}").json()


def post_form(client, user, key, path, data, *, seen=None, follow=False):
    as_user(client, user)
    page = client.get(f"/items/{key}")
    token = re.search(r'name="csrf" value="([^"]+)"', page.text) or re.search(
        r'name="csrf" value="([^"]+)"', client.get("/").text
    )
    if seen is None:
        item = work(client, user, key).get("work_item") or {}
        seen = item.get("decision_id") or ""
    return client.post(
        f"/items/{key}/{path}",
        follow_redirects=follow,
        data={"csrf": token.group(1), "seen_decision": seen} | data,
    )


def deliver(client, user, reference="Rev A", at="2026-11-24T08:30", key=JOB, **extra):
    follow = extra.pop("follow", False)
    data = {
        "action": "submit_drawings",
        "vendor": "Vendor A",
        "reference": reference,
        "received_at": at,
    }
    return post_form(client, user, key, "delivery", data | extra, follow=follow)


def outside(client, user, action, reference="REF-1", day="2026-11-24", key=JOB, **extra):
    data = {"action": action, "reference": reference, "effective_on": day}
    return post_form(client, user, key, "outside", data | extra)


def decide(client, user, action, key=JOB, **extra):
    return post_form(client, user, key, "decide", {"action": action} | extra)


def records(sessions):
    with sessions() as s:
        return load_records(s)


def test_one_engineer_records_the_whole_scenario_without_impersonating_anyone(opening, sessions):
    assert upload(opening, OPENING, [in_progress()]).is_success
    assert work(opening, ENGINEER)["work_item"]["court"] == "vendor"
    assert deliver(opening, ENGINEER, "Rev A").status_code == 303
    item = work(opening, ENGINEER)
    assert item["work_item"]["court"] == "engineer"
    assert item["record"]["engineering_received"] == "2026-11-24"
    assert decide(opening, ENGINEER, "approve").status_code == 303
    assert outside(opening, ENGINEER, "submit_permit", "SUB-1").status_code == 303
    assert work(opening, ENGINEER)["work_item"]["court"] == "authority"
    assert outside(opening, ENGINEER, "approve_permit", "AUTH-9").status_code == 303
    assert outside(opening, ENGINEER, "issue_permit", "PERMIT-77").status_code == 303
    assert work(opening, ENGINEER)["work_item"]["stage"] != "complete"
    assert (
        post_form(
            opening,
            ENGINEER,
            JOB,
            "delivery",
            {
                "action": "receive_as_builts",
                "contents": "As-builts",
                "vendor": "Vendor A",
                "reference": "GDB-1",
                "received_at": "2026-11-24T09:00",
            },
        ).status_code
        == 303
    )
    assert work(opening, ENGINEER)["work_item"]["stage"] == "complete"

    found = records(sessions)
    assert {d.decided_by for d in found.decisions} == {ENGINEER}  # nobody else was impersonated
    by_action = {d.action: d for d in found.decisions}
    assert by_action["submit_permit"].via == "outside_event"
    assert by_action["submit_permit"].reference == "SUB-1"
    assert by_action["approve"].via is None  # a decision is the engineer's own
    assert [d.kind for d in found.deliveries] == ["drawings", "as_builts"]
    html = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
    assert "Recorded by the engineer for an outside event. Responsible: Permitting." in html
    assert "Responsible: Permit authority" in html
    assert "Arrived 24 Nov 2026, 8:30 AM; entered 24 Nov 2026, 10:00 AM" in html


def test_both_times_are_stored_and_the_receipt_shows_in_the_list(opening, sessions):
    assert upload(opening, OPENING, [in_progress()]).is_success
    assert deliver(opening, ENGINEER, "Rev A", at="2026-11-23T15:15").status_code == 303
    (delivery,) = records(sessions).deliveries
    assert delivery.received_at == datetime(2026, 11, 23, 15, 15, tzinfo=BUSINESS_TZ)
    assert delivery.recorded_at == datetime(2026, 11, 24, 10, 0, tzinfo=BUSINESS_TZ)
    assert delivery.recorded_by == ENGINEER and delivery.source == "manual"
    queue = as_user(opening, ENGINEER).get("/queue").text
    assert 'data-label="Received">23 Nov 2026<' in queue


def test_same_revision_again_does_not_restart_the_clock_but_a_new_one_does(opening, sessions):
    assert upload(opening, OPENING, [in_progress()]).is_success
    assert deliver(opening, ENGINEER, "Rev A", at="2026-11-23T09:00").status_code == 303
    first = work(opening, ENGINEER)
    assert first["record"]["engineering_received"] == "2026-11-23"
    # the vendor forwards the same email again later the same day
    again = deliver(opening, ENGINEER, " rev-a ", at="2026-11-24T09:30", follow=False)
    assert again.status_code == 303 and "done=duplicate" in again.headers["location"]
    after = work(opening, ENGINEER)
    assert after["record"]["engineering_received"] == "2026-11-23"
    assert after["work_item"]["due_on"] == first["work_item"]["due_on"]
    found = records(sessions)
    assert len(found.decisions) == 1
    assert [d.outcome for d in found.deliveries] == ["review_started", "duplicate"]
    # a genuinely new revision starts one new review period
    assert deliver(opening, ENGINEER, "Rev B", at="2026-11-24T09:45").status_code == 303
    new = work(opening, ENGINEER)
    assert new["record"]["engineering_received"] == "2026-11-24"
    assert len(records(sessions).decisions) == 2
    # and the repeat is in the job's history
    assert "Delivery repeated" in as_user(opening, ENGINEER).get(f"/items/{JOB}").text


def test_a_friday_arrival_entered_on_monday_is_due_from_friday_and_survives_a_restart(
    settings, sessions, clock
):
    config = settings.model_copy(
        update={"import_mode": Settings.model_fields["import_mode"].default}
    )
    monday = FixedClock(datetime(2026, 11, 30, 9, 0, tzinfo=BUSINESS_TZ))
    with TestClient(create_app(config, clock)) as client:
        assert upload(client, OPENING, [in_progress()]).is_success
    with TestClient(create_app(config, monday)) as client:
        assert deliver(client, ENGINEER, "Rev A", at="2026-11-27T16:45").status_code == 303
        item = work(client, ENGINEER)
    assert item["record"]["engineering_received"] == "2026-11-27"  # Friday, not Monday
    assert item["work_item"]["due_on"] == "2026-12-01"  # two business days from Friday
    with TestClient(create_app(config, monday)) as restarted:  # a fresh process replays the log
        again = work(restarted, ENGINEER)
    assert again["record"]["engineering_received"] == "2026-11-27"
    assert again["work_item"]["due_on"] == "2026-12-01"
    (decision,) = records(sessions).decisions
    assert decision.decided_at.date().isoformat() == "2026-11-30"
    assert decision.effective_day.isoformat() == "2026-11-27"


def test_the_copy_file_dates_a_late_entered_receipt_by_when_it_arrived(opening):
    import csv
    import io

    assert upload(opening, OPENING, [in_progress()]).is_success
    assert deliver(opening, ENGINEER, "Rev A", at="2026-11-20T10:00").status_code == 303
    text = as_user(opening, MANAGER).get("/admin/lp-updates.csv").text.lstrip("﻿")
    (mirror,) = csv.DictReader(io.StringIO(text))
    assert mirror["engineering_received"] == "11/20/2026"


def test_a_future_receipt_is_refused_and_an_old_one_is_flagged_for_a_manager(opening, sessions):
    assert upload(opening, OPENING, [in_progress()]).is_success
    future = deliver(opening, ENGINEER, "Rev A", at="2026-11-24T18:00")
    assert future.status_code == 400 and "cannot have arrived in the future" in future.text
    assert "Rev A" in future.text  # the draft is kept
    nonsense = deliver(opening, ENGINEER, "Rev A", at="yesterday")
    assert nonsense.status_code == 400
    assert not records(sessions).decisions
    assert deliver(opening, ENGINEER, "Rev A", at="2026-11-10T09:00").status_code == 303
    (delivery,) = records(sessions).deliveries
    assert delivery.flags == ("old_date",)
    todo = as_user(opening, MANAGER).get("/todo").text
    assert "Deliveries to check" in todo and "well before it was entered" in todo
    assert "Rev A" in todo


def test_no_assignee_still_records_and_warns_the_manager(opening, sessions):
    unmapped = "MKTZZ.A01.001.0001.A"
    assert upload(opening, OPENING, [in_progress(unmapped, 7, market="MKTZZ")]).is_success
    # an engineer has no say on a job nobody holds; a manager records it
    assert deliver(opening, ENGINEER, key=unmapped).status_code == 403
    response = deliver(opening, MANAGER, "Rev A", key=unmapped)
    assert response.status_code == 303
    (delivery,) = records(sessions).deliveries
    assert "no_reviewer" in delivery.flags
    todo = as_user(opening, MANAGER).get("/todo").text
    assert "No engineer holds this job" in todo
    assert unmapped in todo  # also in the unassigned-engineering section


def test_an_unknown_job_id_becomes_a_durable_case_a_manager_can_see(opening, sessions, clock):
    assert upload(opening, OPENING, [in_progress()]).is_success
    as_user(opening, ENGINEER)
    page = opening.get("/intake", params={"job_id": "MKTA1.Z99.999.9999.A"})
    assert page.status_code == 200 and "No job with this ID" in page.text
    sent = opening.post(
        "/intake/unmatched",
        follow_redirects=False,
        data={
            "csrf": csrf_of(page.text),
            "job_id": "MKTA1.Z99.999.9999.A",
            "vendor": "Vendor A",
            "reference": "Rev A",
            "received_at": "2026-11-24T08:00",
            "request_id": "abc123",
        },
    )
    assert sent.status_code == 303
    retry = opening.post(
        "/intake/unmatched",
        follow_redirects=False,
        data={
            "csrf": csrf_of(opening.get("/intake").text),
            "job_id": "MKTA1.Z99.999.9999.A",
            "reference": "Rev A",
            "received_at": "2026-11-24T08:00",
            "request_id": "abc123",
        },
    )
    assert retry.status_code == 303
    (case,) = records(sessions).intake_cases
    assert case.reason == "not_found" and case.recorded_by == ENGINEER
    todo = as_user(opening, MANAGER).get("/todo").text
    assert "Deliveries without a matching job" in todo and "MKTA1.Z99.999.9999.A" in todo
    # the case survives a restart, and a known ID goes to the job's own form instead
    assert (
        as_user(opening, ENGINEER)
        .get("/intake", params={"job_id": JOB.lower()}, follow_redirects=False)
        .headers["location"]
        .startswith(f"/items/{JOB}")
    )
    assert as_user(opening, PERMITTING).get("/intake").status_code == 403


def test_wrong_assignment_and_roles_are_refused_on_the_server(opening, sessions):
    shared = "MKTB1.B01.001.0001.A"  # engineer two is primary, engineer three is second
    assert upload(
        opening, OPENING, [in_progress(), in_progress(shared, 2, market="MKTB1")]
    ).is_success
    assert deliver(opening, ENGINEER2, key=JOB).status_code == 403  # another market
    assert deliver(opening, ENGINEER3, key=shared).status_code == 403  # can decide, not responsible
    assert deliver(opening, PERMITTING, key=JOB).status_code == 403
    assert not records(sessions).decisions
    assert deliver(opening, ENGINEER2, key=shared).status_code == 303


def test_any_engineer_with_access_records_permit_events_others_are_refused(opening, sessions):
    shared = "MKTB1.B01.001.0001.A"
    approved = in_progress(
        shared, 2, market="MKTB1", status="Engineering Approved", engineering_vendor="Vendor B"
    )
    approved["permitstatus"] = "Not Started"
    assert upload(opening, OPENING, [approved]).is_success
    assert outside(opening, ENGINEER, "submit_permit", key=shared).status_code == 403  # no access
    assert outside(opening, VENDOR, "submit_permit", key=shared).status_code == 403  # not theirs
    assert "Record permit submission" not in as_user(opening, ENGINEER).get(f"/items/{shared}").text
    html = as_user(opening, ENGINEER3).get(f"/items/{shared}").text
    assert "Record permit submission" in html  # covering, not responsible: still allowed now

    assert "Record permit submission" in as_user(opening, ENGINEER2).get(f"/items/{shared}").text
    assert outside(opening, ENGINEER3, "submit_permit", "SUB-3", key=shared).status_code == 303
    (permit,) = records(sessions).decisions
    assert permit.via == "outside_event" and permit.decided_by == ENGINEER3
    assert outside(opening, PERMITTING, "approve_permit", key=shared).status_code == 303
    (_, permit) = records(sessions).decisions
    assert permit.via is None  # permitting recording its own event is not "outside"


def test_decide_does_not_become_a_way_round_the_record_forms(opening, sessions):
    assert upload(opening, OPENING, [in_progress()]).is_success
    assert decide(opening, ENGINEER, "submit_drawings").status_code == 409
    assert not records(sessions).decisions


def test_held_and_cancelled_jobs_are_refused_with_a_clear_message(opening, sessions):
    held, gone = "MKTA1.A01.001.0002.A", "MKTA1.A01.001.0003.A"
    assert upload(
        opening,
        OPENING,
        [
            in_progress(),
            in_progress(held, 2, status="Engineering On Hold", engineering_on_hold="2026-11-20"),
            in_progress(gone, 3, status="Cancelled"),
        ],
    ).is_success
    on_hold = deliver(opening, ENGINEER, key=held)
    assert on_hold.status_code == 409 and "This job is on hold" in on_hold.text
    cancelled = deliver(opening, ENGINEER, key=gone)
    assert cancelled.status_code == 409 and "This job is cancelled" in cancelled.text
    assert not records(sessions).decisions


def test_rejection_then_refile_and_reapproval(opening, sessions):
    approved = in_progress(status="Engineering Approved")
    approved["permitstatus"] = "Not Started"
    assert upload(opening, OPENING, [approved]).is_success
    assert outside(opening, ENGINEER, "submit_permit", "SUB-1", day="2026-11-23").status_code == 303
    rejected = outside(opening, ENGINEER, "reject_permit", "REJ-1", reason_text="Synthetic comment")
    assert rejected.status_code == 303
    assert work(opening, ENGINEER)["work_item"]["court"] == "engineer"
    assert (
        decide(opening, ENGINEER, "send_back", reason_text="Synthetic redline").status_code == 303
    )
    assert deliver(opening, ENGINEER, "Rev C", at="2026-11-24T09:15").status_code == 303
    assert decide(opening, ENGINEER, "approve").status_code == 303
    assert work(opening, ENGINEER)["work_item"]["court"] == "permitting"
    assert outside(opening, ENGINEER, "submit_permit", "SUB-2").status_code == 303
    assert outside(opening, ENGINEER, "approve_permit", "AUTH-2").status_code == 303
    assert outside(opening, ENGINEER, "issue_permit", "ISSUED-2").status_code == 303
    assert work(opening, ENGINEER)["record"]["permit_status"] == "Permit Issued"
    refs = [d.reference for d in records(sessions).decisions if d.reference]
    assert refs == ["SUB-1", "REJ-1", "Rev C", "SUB-2", "AUTH-2", "ISSUED-2"]


def test_outside_events_need_a_reference_and_a_real_date(opening, sessions):
    approved = in_progress(status="Engineering Approved")
    approved["permitstatus"] = "Not Started"
    assert upload(opening, OPENING, [approved]).is_success
    assert outside(opening, ENGINEER, "submit_permit", "").status_code == 400
    assert outside(opening, ENGINEER, "submit_permit", day="2026-12-30").status_code == 400
    assert not records(sessions).decisions
    assert outside(opening, ENGINEER, "approve_permit", day="x").status_code == 409  # not submitted


def test_a_retried_request_and_a_stale_page_save_once(opening, sessions):
    assert upload(opening, OPENING, [in_progress()]).is_success
    first = deliver(opening, ENGINEER, "Rev A", request_id="same-request")
    assert first.status_code == 303
    seen_before = ""  # the page the second tab was looking at, before the first save
    retry = deliver(opening, ENGINEER, "Rev A", request_id="same-request")
    assert retry.status_code == 303  # a lost reply and a second click: nothing added
    stale = post_form(
        opening,
        ENGINEER,
        JOB,
        "delivery",
        {
            "action": "submit_drawings",
            "vendor": "Vendor A",
            "reference": "Rev B",
            "received_at": "2026-11-24T09:00",
        },
        seen=seen_before,
    )
    assert stale.status_code == 409
    found = records(sessions)
    assert len(found.decisions) == 1 and len(found.deliveries) == 1


def test_two_simultaneous_submissions_make_one_review_period(opening, sessions, clock):
    assert upload(opening, OPENING, [in_progress()]).is_success
    item = work(opening, ENGINEER)["work_item"]

    def attempt(n):
        now = clock.now()
        return store.record_delivery(
            sessions,
            store.NewDelivery(
                job_key=JOB, objectid=1, job_id=JOB, kind="drawings", vendor="Vendor A",
                reference="Rev A", received_at=now, recorded_at=now, recorded_by=ENGINEER,
                note=None, request_id=f"req-{n}",
            ),
            store.NewDecision(
                job_key=JOB, objectid=1, job_id=JOB, market="MKTA1", action="submit_drawings",
                reason_code=None, reason_text=None, redline_due_on=None,
                based_on_status=item["status"], based_on_permit_status=item["permit_status"],
                based_on_import_id=1, decided_by=ENGINEER, decided_at=now, effective_at=now,
                reference="Rev A",
            ),
            None,
        )  # fmt: skip

    outcomes = []
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(attempt, n) for n in (1, 2)]
        for f in futures:
            try:
                outcomes.append(f.result().outcome)
            except store.Conflict:
                outcomes.append("conflict")
    assert sorted(outcomes) == ["conflict", "review_started"]
    found = records(sessions)
    assert len(found.decisions) == 1 and len(found.deliveries) == 1


def test_a_note_alone_never_moves_a_job(opening, sessions):
    assert upload(opening, OPENING, [in_progress()]).is_success
    assert (
        post_form(
            opening, ENGINEER, JOB, "note", {"reason_code": "other", "reason_text": "Rev A arrived"}
        ).status_code
        == 303
    )
    assert work(opening, ENGINEER)["work_item"]["court"] == "vendor"
    assert not records(sessions).decisions


def test_decision_hashes_of_older_rows_are_unchanged(opening, sessions):
    from cadence.workflow.logic import decision_hash, verify_chain

    assert upload(opening, OPENING, [row(JOB, 1)]).is_success
    assert decide(opening, ENGINEER, "approve").status_code == 303
    (plain,) = records(sessions).decisions
    assert plain.effective_at is None
    body = plain.__dict__ | {"effective_at": None, "reference": None, "via": None}
    assert decision_hash(body) == plain.row_hash
    assert (
        deliver(opening, ENGINEER, "Rev A", key=JOB).status_code == 409
    )  # approved, not delivering
    assert verify_chain(records(sessions).decisions) == []


def test_the_chain_verifies_with_effective_times(opening, sessions):
    from cadence.workflow.logic import verify_chain

    assert upload(opening, OPENING, [in_progress()]).is_success
    assert deliver(opening, ENGINEER, "Rev A", at="2026-11-20T10:00").status_code == 303
    assert verify_chain(records(sessions).decisions) == []


def test_the_review_pane_offers_the_same_forms(opening):
    assert upload(opening, OPENING, [in_progress()]).is_success
    pane = as_user(opening, ENGINEER).get(f"/items/{JOB}", params={"pane": "1"}).text
    assert 'data-stage-action="submit_drawings"' in pane
    assert f'action="/items/{JOB}/delivery"' in pane and 'name="pane" value="1"' in pane
    page = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
    assert 'data-stage-action="submit_drawings"' in page
    viewer = as_user(opening, ENGINEER3).get(f"/items/{JOB}")
    assert viewer.status_code == 403 or 'data-stage-action="submit_drawings"' not in viewer.text
    assert json.loads(as_user(opening, ADMIN).get("/health").text)["latest_import"]


def test_a_database_from_before_this_task_upgrades_and_reads_back(tmp_path):
    """Old decisions keep their hash, and the new tables arrive append-only."""
    import sqlite3

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, text

    from cadence.store.db import _project_root, make_session_factory
    from cadence.workflow.logic import GENESIS, decision_hash, verify_chain

    url = f"sqlite:///{tmp_path / 'old.db'}"
    root = _project_root()
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "0006_priority")
    fields = dict(
        job_key="J1", objectid=1, job_id="J1", market="MKTA1", action="approve",
        reason_code=None, reason_text=None, redline_due_on=None,
        based_on_status="Engineering Received", based_on_permit_status="Not Started",
        based_on_import_id=1, decided_by=ENGINEER, decided_at="2026-11-24T15:00:00Z",
        prev_hash=GENESIS,
    )  # fmt: skip
    legacy = decision_hash(fields)
    with sqlite3.connect(tmp_path / "old.db") as db:
        db.execute(
            "INSERT INTO decisions (job_key, objectid, job_id, market, action, based_on_status,"
            " based_on_permit_status, based_on_import_id, decided_by, decided_at, prev_hash,"
            " row_hash) VALUES ('J1', 1, 'J1', 'MKTA1', 'approve', 'Engineering Received',"
            " 'Not Started', 1, ?, '2026-11-24 15:00:00', ?, ?)",
            (ENGINEER, GENESIS, legacy),
        )
    command.upgrade(cfg, "head")
    with make_session_factory(create_engine(url))() as s:
        found = load_records(s)
        (old,) = found.decisions
        assert old.effective_at is None and old.reference is None and old.via is None
        assert old.effective_day == old.decided_at.date()
        assert verify_chain(found.decisions) == []
        with pytest.raises(Exception, match="append-only"):
            s.execute(text("DELETE FROM deliveries"))
            s.execute(
                text(
                    "INSERT INTO intake_cases VALUES (1,'x','not_found',NULL,'r','2026-01-01','2026-01-01','a','manual',NULL,'q')"
                )
            )
            s.execute(text("UPDATE intake_cases SET reason='ambiguous'"))


def _approved_job(opening, vendor="Vendor A", key=JOB):
    r = row(key, 1, status="Engineering Approved", engineering_vendor=vendor)
    r["permitstatus"] = "Not Started"
    assert upload(opening, OPENING, [r]).is_success


def test_vendor_records_permit_events_only_on_their_own_jobs(opening, sessions):
    other = "MKTA1.B01.001.0002.A"
    rows = []
    for key, oid, vendor in ((JOB, 1, "Vendor A"), (other, 2, "Vendor B")):
        r = row(key, oid, status="Engineering Approved", engineering_vendor=vendor)
        r["permitstatus"] = "Not Started"
        rows.append(r)
    assert upload(opening, OPENING, rows).is_success
    page = as_user(opening, VENDOR).get(f"/items/{JOB}")
    assert page.status_code == 200 and "Record permit submission" in page.text
    assert as_user(opening, VENDOR).get(f"/items/{other}").status_code == 403
    assert outside(opening, VENDOR, "submit_permit", key=other).status_code == 403
    assert outside(opening, VENDOR, "submit_permit", "SUB-V").status_code == 303
    (d,) = records(sessions).decisions
    assert d.decided_by == VENDOR and d.via == "outside_event" and d.reference == "SUB-V"
    assert "Recorded by the vendor for an outside event" in (
        as_user(opening, MANAGER).get(f"/items/{JOB}").text
    )


def test_permitting_still_records_and_config_can_block_vendors(opening, sessions, monkeypatch):
    _approved_job(opening)
    assert outside(opening, PERMITTING, "submit_permit").status_code == 303
    from cadence.rules.config import IntakeRules

    assert IntakeRules().permit_events_recorded_by == ["engineer", "vendor"]
    with pytest.raises(ValueError):
        IntakeRules(permit_events_recorded_by=["intern"])
    assert IntakeRules(permit_events_recorded_by=["engineer"]).permit_events_recorded_by == [
        "engineer"
    ]


def test_config_without_vendor_blocks_vendors_from_recording():
    from cadence.core.models import User
    from cadence.rules.config import IntakeRules
    from cadence.web.queries import can_record_outside

    vendor = User(id="v@example.com", name="V", roles=["vendor"], vendor="Vendor A")

    class W:
        vendor = "Vendor A"

    assert can_record_outside(vendor, W, IntakeRules(), None, permit=True)
    off = IntakeRules(permit_events_recorded_by=["engineer"])
    assert not can_record_outside(vendor, W, off, None, permit=True)
