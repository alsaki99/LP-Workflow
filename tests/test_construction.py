"""Construction and post-issuance rework (task 07). Synthetic data only."""

import re
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from cadence.core.clock import BUSINESS_TZ
from cadence.rules.config import ConstructionRules
from cadence.settings import Settings
from cadence.store.workflow import load_records
from cadence.web.app import create_app
from cadence.workflow import construction as wc
from cadence.workflow.model import ConstructionEvent
from tests.conftest import ENGINEER, ENGINEER2, MANAGER, PERMITTING, as_user
from tests.test_initial_workflow import JOB, row, upload

OPENING = "opening-11-23-2026_09_00_00.json"
OTHER = "MKTA1.A01.001.0002.A"


@pytest.fixture
def opening(settings, sessions, clock):
    config = settings.model_copy(
        update={"import_mode": Settings.model_fields["import_mode"].default}
    )
    with TestClient(create_app(config, clock)) as client:
        yield client


def issued(key=JOB, objectid=1, **changes):
    base = {
        "status": "Engineering Approved",
        "permitstatus": "Permit Issued",
        "engineering_approved": "2026-10-01",
        "engineering_received": "2026-09-20",
    }
    return row(key, objectid, **(base | changes))


def view(client):
    return client.app.state.ctx.view()


def wi(client, key=JOB):
    return view(client).by_key[key]


def seen(client, key=JOB):
    events = [e.id for e in view(client).records.construction_events if e.job_key == key]
    return max(events, default="")


def page_token(client, key=JOB):
    return re.search(r'name="csrf" value="([^"]+)"', client.get(f"/items/{key}").text).group(1)


def construct(client, user, action, key=JOB, *, follow=False, **fields):
    as_user(client, user)
    data = {
        "csrf": page_token(client, key),
        "action": action,
        "seen_construction": seen(client, key),
        "effective_on": "2026-11-24",
    }
    if action == "field_change":
        data |= {
            "reason_category": "addendum",
            "detail": "Crew found a conflict",
            "revision": "Rev B",
            "source": "Field crew",
        }
    if action in ("supplement_submitted", "supplement_issued", "supplement_rejected"):
        data["reference"] = "SUP-1"
    return client.post(f"/items/{key}/construction", follow_redirects=follow, data=data | fields)


def as_builts(client, user, key=JOB, at="2026-11-24T09:00", ref="GDB-1"):
    as_user(client, user)
    return client.post(
        f"/items/{key}/delivery",
        follow_redirects=False,
        data={
            "csrf": page_token(client, key),
            "action": "receive_as_builts",
            "contents": "As-builts",
            "vendor": "Vendor A",
            "reference": ref,
            "received_at": at,
            "seen_decision": max(
                (d.id for d in view(client).records.decisions if d.job_key == key), default=""
            ),
        },
    )


def tick(clock, **delta):
    clock._now = clock._now + timedelta(**delta)


def state(client, key=JOB):
    rec = view(client).construction.get(key)
    return rec.state if rec else None


def go(opening, rows=None):
    assert upload(opening, OPENING, rows or [issued()]).is_success


# ---- the pure state machine ------------------------------------------------------------------


def ev(i, kind, cycle=0, *, minute=0, day=24, **kw):
    at = datetime(2026, 11, day, 10, minute, tzinfo=BUSINESS_TZ)
    base = dict(
        id=i, job_key="J", objectid=1, job_id="J", market="M", kind=kind, cycle=cycle,
        reason_category=None, detail=None, revision=None, source=None, owner=None,
        reference=None, routing=None, effective_at=at, recorded_at=at, actor="a",
        source_kind="manual", request_id=f"r{i}",
    )  # fmt: skip
    return ConstructionEvent(**(base | kw))


def test_the_default_config_validates_and_every_category_has_a_route():
    rules = ConstructionRules()
    assert [r.id for r in rules.reasons] == ["redesign", "supplement", "addendum", "other"]
    assert wc.routing_choices("supplement", rules) == ["refile"]
    assert wc.routing_choices("addendum", rules) == ["resume"]
    assert wc.routing_choices("redesign", rules) == ["resume", "refile"]
    assert wc.routing_choices("nonsense", rules) == ["resume", "refile"]


def test_a_rejected_supplement_can_be_configured_to_go_back_to_construction():
    events = [
        ev(1, "field_change", 1, reason_category="supplement"),
        ev(2, "review", 1, routing="refile"),
        ev(3, "supplement_submitted", 1),
        ev(4, "supplement_rejected", 1),
    ]
    assert wc.derive(events, [], ConstructionRules()).state == "field_review"
    resume = ConstructionRules(supplement_rejected_goes_to="resume")
    assert wc.derive(events, [], resume).state == "in_construction"


def test_steps_that_do_not_fit_are_ignored_when_reading_and_refused_when_recording():
    rules = ConstructionRules()
    events = [ev(1, "field_change", 1, reason_category="addendum")]
    for kind in ("closeout", "supplement_issued", "start", "field_change"):
        with pytest.raises(wc.ConstructionError):
            wc.check_event(events, [], rules, kind, reason_category="addendum")
    assert wc.derive([ev(1, "review", 0, routing="resume")], [], rules) is None


def test_the_steps_each_state_offers_match_the_documented_table():
    rules = ConstructionRules()
    events = [ev(1, "field_change", 1, reason_category="addendum")]
    rec = wc.derive(events, [], rules)
    assert wc.allowed_kinds(rec, rules) == list(wc.STEPS_BY_STATE["field_review"])
    assert wc.allowed_kinds(None, rules) == list(wc.STEPS_BY_STATE[None])
    assert wc.allowed_kinds(None, rules, eligible=False) == []


# ---- the acceptance examples, through the real pages ------------------------------------------


def test_a_direct_closeout_needs_the_receipt_and_the_explicit_action(opening, sessions, clock):
    go(opening)
    assert wi(opening).court == "vendor"  # Light Plan reading, before any construction record
    assert construct(opening, ENGINEER, "start").status_code == 303
    w = wi(opening)
    assert (w.court, w.stage, w.construction_state) == (
        "engineer",
        "construction",
        "in_construction",
    )
    assert w.assignees == [ENGINEER] and w.primary_assignee == ENGINEER and w.action
    assert (w.permit_status, w.status) == ("Permit Issued", "Engineering Approved")  # LP intact

    refused = construct(opening, ENGINEER, "closeout")
    assert refused.status_code == 409 and "Record the as-built receipt first" in refused.text
    tick(clock, hours=1)
    assert as_builts(opening, ENGINEER).status_code == 303
    assert state(opening) == "closeout_ready"
    assert wi(opening).court == "engineer"  # still open: nothing closes on its own
    tick(clock, hours=1)
    assert construct(opening, ENGINEER, "closeout").status_code == 303
    assert state(opening) == "closed"
    done = wi(opening)
    assert done.court == "done" and done.stage == "complete"  # Light Plan's reading applies again
    kinds = [e.kind for e in load_records_of(sessions).construction_events]
    assert kinds == ["start", "closeout"]


def load_records_of(sessions):
    with sessions() as s:
        return load_records(s)


def test_repeated_field_changes_keep_every_cycle(opening, sessions, clock):
    go(opening)
    assert construct(opening, ENGINEER, "field_change").status_code == 303  # addendum
    assert state(opening) == "field_review" and wi(opening).court == "engineer"
    assert wi(opening).stage == "review" and wi(opening).stage_flag == "field_change"
    # a second field change cannot be stacked on an open one
    assert construct(opening, ENGINEER, "field_change").status_code == 409
    wrong = construct(opening, ENGINEER, "review", routing="refile")
    assert wrong.status_code == 409 and "can only be routed to" in wrong.text
    assert construct(opening, ENGINEER, "review", routing="resume").status_code == 303
    assert state(opening) == "in_construction"
    tick(clock, hours=1)
    as_builts(opening, ENGINEER, ref="GDB-A")
    tick(clock, hours=1)
    assert construct(opening, ENGINEER, "closeout").status_code == 303
    tick(clock, days=2)
    second = construct(
        opening, ENGINEER, "field_change", reason_category="redesign", revision="Rev C",
        effective_on="2026-11-26",
    )  # fmt: skip
    assert second.status_code == 303
    ambiguous = construct(opening, ENGINEER, "review")
    assert ambiguous.status_code == 400 and "Record where this goes next" in ambiguous.text
    assert construct(opening, ENGINEER, "review", routing="resume").status_code == 303
    rec = view(opening).construction[JOB]
    assert rec.cycle == 2 and [c.number for c in rec.cycles] == [1, 2]
    assert rec.cycles[0].closed and not rec.cycles[1].closed
    assert rec.cycles[0].reason_category == "addendum" and rec.cycles[1].revision == "Rev C"
    assert rec.cycles[1].routing == "resume"
    # the first cycle's receipt is old news for the second cycle: it is not auto-closed
    assert rec.state == "in_construction" and rec.receipt_on is None
    page = as_user(opening, MANAGER).get(f"/items/{JOB}").text
    assert "Field change 1" in page and "Field change 2" in page


def test_a_supplement_goes_back_for_refiling_and_keeps_permit_history(opening, sessions, clock):
    go(opening)
    construct(opening, ENGINEER, "field_change", reason_category="supplement", detail="Extra bore")
    before = len(load_records_of(sessions).decisions)
    resume = construct(opening, ENGINEER, "review", routing="resume")
    assert resume.status_code == 409 and "can only be routed to" in resume.text
    assert construct(opening, ENGINEER, "review", routing="refile").status_code == 303
    w = wi(opening)
    assert (w.court, w.stage, w.construction_state) == ("permitting", "ready", "refile_ready")
    assert ENGINEER in w.watchers  # an engineer still answers for it
    no_ref = construct(opening, ENGINEER, "supplement_submitted", reference="")
    assert no_ref.status_code == 400
    assert construct(opening, ENGINEER, "supplement_submitted").status_code == 303
    w = wi(opening)
    assert (w.court, w.stage) == ("authority", "authority") and w.waiting_on
    assert construct(opening, ENGINEER, "supplement_issued", reference="SUP-9").status_code == 303
    assert state(opening) == "in_construction" and wi(opening).court == "engineer"
    # the original issuance and Light Plan's permit status were never touched
    found = load_records_of(sessions)
    assert len(found.decisions) == before == 0
    w = wi(opening)
    assert (w.status, w.permit_status) == ("Engineering Approved", "Permit Issued")
    steps = [e.kind for e in found.construction_events]
    assert steps == ["field_change", "review", "supplement_submitted", "supplement_issued"]
    assert found.construction_events[2].via == "outside_event"  # the engineer, for the authority


def test_a_rejected_supplement_returns_to_engineering_review(opening, sessions):
    go(opening)
    construct(opening, ENGINEER, "field_change", reason_category="supplement")
    construct(opening, ENGINEER, "review", routing="refile")
    construct(opening, ENGINEER, "supplement_submitted")
    nothing = construct(opening, ENGINEER, "supplement_rejected", detail="")
    assert nothing.status_code == 400
    assert (
        construct(opening, ENGINEER, "supplement_rejected", detail="Wrong scale").status_code == 303
    )
    w = wi(opening)
    assert (w.construction_state, w.court, w.stage_flag) == (
        "field_review",
        "engineer",
        "field_change",
    )
    assert construct(opening, ENGINEER, "review", routing="refile").status_code == 303
    assert state(opening) == "refile_ready"
    rows = [e.kind for e in view(opening).records.construction_events]
    assert rows.count("supplement_rejected") == 1 and len(rows) == 5


def test_an_issued_job_with_prior_asbuilts_is_not_closed_by_the_old_receipt(opening, clock):
    go(opening)
    assert as_builts(opening, ENGINEER, at="2026-11-20T09:00", ref="OLD").status_code == 303
    assert wi(opening).stage == "complete"  # Light Plan reading: issued with as-builts
    tick(clock, hours=1)
    assert construct(opening, ENGINEER, "field_change").status_code == 303
    assert construct(opening, ENGINEER, "review", routing="resume").status_code == 303
    rec = view(opening).construction[JOB]
    assert rec.state == "in_construction" and rec.receipt_on is None
    assert wi(opening).court == "engineer"  # open work, not complete
    closed = construct(opening, ENGINEER, "closeout")
    assert closed.status_code == 409
    # an old-dated receipt entered now still arrived before the change: it does not count
    tick(clock, hours=1)
    as_builts(opening, ENGINEER, at="2026-11-20T09:00", ref="OLD-AGAIN")
    assert state(opening) == "in_construction"
    tick(clock, hours=1)
    assert as_builts(opening, ENGINEER, at="2026-11-24T11:00", ref="NEW").status_code == 303
    assert state(opening) == "closeout_ready"
    assert construct(opening, ENGINEER, "closeout").status_code == 303


def record_directly(sessions, client, key, kind="start", objectid=1):
    """What an earlier, issued state of the job would have left behind (Light Plan changed since)."""
    from cadence.store import workflow as store

    store.record_construction(
        sessions,
        store.NewConstruction(
            job_key=key, objectid=objectid, job_id=key, market="MKTA1", kind=kind,
            recorded_at=datetime(2026, 11, 20, 10, 0, tzinfo=BUSINESS_TZ), actor=ENGINEER,
            request_id=f"direct-{key}", effective_at=datetime(2026, 11, 20, 10, 0, tzinfo=BUSINESS_TZ),
        ),
        None,
        ConstructionRules(),
    )  # fmt: skip


def test_held_and_cancelled_jobs_keep_a_paused_record_and_refuse_new_steps(opening, sessions):
    held, gone = "MKTA1.A01.001.0003.A", "MKTA1.A01.001.0004.A"
    go(
        opening,
        [
            issued(held, 3, status="Engineering On Hold", engineering_on_hold="2026-11-23"),
            issued(gone, 4, permitstatus="Canceled"),
        ],
    )
    record_directly(sessions, opening, held, objectid=3)
    record_directly(sessions, opening, gone, objectid=4)
    opening.app.state.ctx.reader.invalidate() if hasattr(opening.app.state.ctx, "reader") else None
    v = view(opening)
    assert v.by_key[held].court == "on_hold" and v.by_key[gone].court == "excluded"
    for key, word in ((held, "on hold"), (gone, "cancelled")):
        w = v.by_key[key]
        assert w.construction_state == "in_construction" and w.construction_paused is True
        for action in ("field_change", "start", "closeout"):
            r = construct(opening, ENGINEER, action, key=key)
            assert r.status_code == 409 and word in r.text, (key, action)
    assert len(load_records_of(sessions).construction_events) == 2  # nothing new, nothing lost


def test_a_reopened_job_pauses_its_record_while_re_engineering_runs(opening):
    go(opening)
    construct(opening, ENGINEER, "start")
    as_user(opening, ENGINEER)
    r = opening.post(
        f"/items/{JOB}/decide",
        follow_redirects=False,
        data={
            "csrf": page_token(opening), "action": "reopen", "reason_text": "Customer change",
            "seen_decision": "",
        },
    )  # fmt: skip
    assert r.status_code == 303
    w = wi(opening)
    assert w.status == "Engineering in Progress" and w.construction_paused
    assert w.court == "vendor"  # the re-engineering flow owns the job again
    assert view(opening).construction[JOB].state == "in_construction"  # history kept
    assert construct(opening, ENGINEER, "field_change").status_code == 409


# ---- who may record, and how it saves --------------------------------------------------------


def test_only_the_assigned_engineer_and_managers_record_construction(opening, sessions):
    go(opening)
    assert construct(opening, ENGINEER2, "start").status_code == 403  # another market's engineer
    assert construct(opening, PERMITTING, "start").status_code == 403
    assert not load_records_of(sessions).construction_events
    assert construct(opening, MANAGER, "start").status_code == 303
    assert load_records_of(sessions).construction_events[0].actor == MANAGER


def test_a_missing_csrf_token_is_refused(opening):
    go(opening)
    as_user(opening, ENGINEER)
    r = opening.post(
        f"/items/{JOB}/construction",
        data={"action": "start", "csrf": "bad", "seen_construction": ""},
    )
    assert r.status_code in (400, 403)
    assert wi(opening).construction_state is None


def test_a_retried_request_and_a_stale_page_save_once(opening, sessions):
    go(opening)
    as_user(opening, ENGINEER)
    token = page_token(opening)
    data = {
        "csrf": token, "action": "start", "seen_construction": "", "request_id": "retry1",
        "effective_on": "2026-11-24",
    }  # fmt: skip
    assert (
        opening.post(f"/items/{JOB}/construction", data=data, follow_redirects=False).status_code
        == 303
    )
    assert (
        opening.post(f"/items/{JOB}/construction", data=data, follow_redirects=False).status_code
        == 303
    )
    assert len(load_records_of(sessions).construction_events) == 1
    # a page loaded before the start still shows no record: a new request on it is refused
    stale = data | {"action": "field_change", "request_id": "retry2", "reason_category": "addendum",
                    "detail": "x", "revision": "B", "source": "Crew"}  # fmt: skip
    r = opening.post(f"/items/{JOB}/construction", data=stale, follow_redirects=False)
    assert r.status_code == 409 and "just changed" in r.text
    assert len(load_records_of(sessions).construction_events) == 1


def test_field_changes_need_their_details_and_a_real_date(opening):
    go(opening)
    for missing, message in (
        ("detail", "Describe the field change"),
        ("revision", "Enter the revision"),
        ("source", "Say where the change came from"),
        ("reason_category", "Choose a reason category"),
    ):
        r = construct(opening, ENGINEER, "field_change", **{missing: ""})
        assert r.status_code == 400 and message in r.text, missing
    future = construct(opening, ENGINEER, "field_change", effective_on="2099-01-01")
    assert future.status_code == 400 and "in the future" in future.text
    assert state(opening) is None


def test_construction_only_starts_on_an_issued_permit(opening):
    approved = issued(permitstatus="Not Started")
    go(opening, [approved])
    r = construct(opening, ENGINEER, "start")
    assert r.status_code == 409 and "once the permit is issued" in r.text


def test_older_issued_and_completed_jobs_keep_their_reading(opening):
    done = row(OTHER, 2, status="Engineering Approved", permitstatus="Permit Issued",
               as_builts_received="2026-11-01", engineering_approved="2026-10-01")  # fmt: skip
    go(opening, [issued(), done])
    assert wi(opening, OTHER).court == "done" and wi(opening, OTHER).construction_state is None
    assert wi(opening).court == "vendor" and wi(opening).construction_state is None
    page = as_user(opening, ENGINEER).get(f"/items/{OTHER}").text
    assert "no construction record for this job yet" in page


# ---- visibility ------------------------------------------------------------------------------


def test_open_construction_shows_on_the_board_workload_timeline_and_report(opening, clock):
    go(opening)
    construct(opening, ENGINEER, "field_change")
    mgr = as_user(opening, MANAGER)
    assert JOB in mgr.get("/board").text
    summary = mgr.get("/api/manager/summary").json()
    assert summary  # the manager summary reads the same work items
    board = mgr.get("/board?engineer=" + ENGINEER)
    assert board.status_code == 200 and JOB in board.text
    page = mgr.get(f"/items/{JOB}").text
    assert "Field change recorded" in page and "Crew found a conflict" in page
    report = mgr.get("/reengineering").text
    assert "Field changes after issuance" in report and "Field change 1" in report
    sheet = mgr.get("/reengineering?format=xlsx")
    assert sheet.status_code == 200
    from io import BytesIO

    from openpyxl import load_workbook

    book = load_workbook(BytesIO(sheet.content))
    assert book.sheetnames == ["Re-engineering", "Field changes"]
    assert book["Field changes"].max_row == 2


def test_a_cycle_with_nobody_to_hold_it_lands_on_the_manager_todo(opening):
    from cadence.store.workflow import add_assignment  # noqa: F401

    go(opening, [issued(market="MKTZZ")])  # a market no engineer is linked to
    construct(opening, MANAGER, "field_change")
    w = wi(opening)
    assert w.court == "engineer" and not w.assignees
    todo = as_user(opening, MANAGER).get("/todo").text
    assert JOB in todo


def test_the_stage_filter_and_export_know_the_construction_stop(opening):
    go(opening)
    construct(opening, ENGINEER, "start")
    api = as_user(opening, MANAGER).get("/api/queue?stage=construction").json()
    assert [i["job_key"] for i in api["items"]] == [JOB]
    csv = as_user(opening, MANAGER).get("/queue?stage=construction&format=csv")
    assert csv.status_code == 200


def test_timestamps_are_stored_in_utc_and_read_back_with_the_zone(opening, sessions):
    go(opening)
    construct(opening, ENGINEER, "start")
    (e,) = load_records_of(sessions).construction_events
    assert e.recorded_at.utcoffset() is not None
    assert e.recorded_at.astimezone(UTC).hour == 15
    assert e.effective_day == date(2026, 11, 24)


# ---- the database ----------------------------------------------------------------------------


def test_construction_events_are_append_only(opening, sessions):
    from sqlalchemy import text

    go(opening)
    construct(opening, ENGINEER, "start")
    with sessions() as s:
        with pytest.raises(Exception, match="append-only"):
            s.execute(text("UPDATE construction_events SET kind = 'closeout'"))
    with sessions() as s:
        with pytest.raises(Exception, match="append-only"):
            s.execute(text("DELETE FROM construction_events"))


def test_a_database_at_0007_upgrades_and_old_jobs_keep_their_reading(tmp_path):
    import sqlite3

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, text

    from cadence.store.db import _project_root, make_session_factory

    url = f"sqlite:///{tmp_path / 'old.db'}"
    root = _project_root()
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "0008_markups")
    with sqlite3.connect(tmp_path / "old.db") as db:
        assert not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='construction_events'"
        ).fetchall()
    command.upgrade(cfg, "0009_construction")
    with make_session_factory(create_engine(url))() as s:
        assert s.scalar(text("SELECT count(*) FROM construction_events")) == 0
        s.execute(
            text(
                "INSERT INTO construction_events (job_key, objectid, job_id, market, kind, cycle,"
                " recorded_at, actor, source_kind, request_id) VALUES ('J', 1, 'J', 'M', 'start', 0,"
                " '2026-11-24 15:00:00', 'a', 'manual', 'r1')"
            )
        )
        s.commit()
        with pytest.raises(Exception, match="append-only"):
            s.execute(text("UPDATE construction_events SET kind = 'closeout'"))
    command.upgrade(cfg, "head")
    with make_session_factory(create_engine(url))() as s:
        records = load_records(s)
        (e,) = records.construction_events
        assert e.kind == "start" and e.recorded_at.tzinfo is not None
        assert records.management_events == []


def test_the_job_page_offers_the_steps_that_fit_and_only_to_those_who_may(opening):
    go(opening)
    mine = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
    assert "Construction and field changes" in mine and "Record field change" in mine
    assert 'name="reason_category"' in mine and "Start construction" in mine
    theirs = as_user(opening, PERMITTING).get(f"/items/{JOB}").text
    assert "Record field change" not in theirs
    construct(opening, ENGINEER, "field_change", reason_category="redesign")
    page = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
    assert "Complete engineering review" in page and "Choose where it goes" in page
    assert "Record field change" not in page  # one open change at a time


def post_as_builts(client, user, **fields):
    as_user(client, user)
    data = {
        "csrf": page_token(client),
        "action": "receive_as_builts",
        "vendor": "Vendor A",
        "received_at": "2026-11-24T09:00",
        "seen_decision": max(
            (d.id for d in view(client).records.decisions if d.job_key == JOB), default=""
        ),
    } | fields
    return client.post(f"/items/{JOB}/delivery", follow_redirects=False, data=data)


def test_the_as_builts_form_is_its_own_titled_form_with_its_own_fields(opening, clock):
    go(opening)
    page = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
    assert "Record as-builts / GDBs received" in page
    assert page.count('id="ab-what-out"') == 1 and 'id="ab-what-con"' not in page
    for label in (
        "What arrived",
        "Received",
        "From (vendor or contractor)",
        "Reference (optional)",
    ):
        assert label in page
    assert "As-builts and GDB" in page and 'type="file"' in page
    assert construct(opening, ENGINEER, "start").status_code == 303
    tick(clock, hours=1)
    page = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
    assert "Waiting for as-builts" in page  # the button also sits with the closeout prerequisite
    assert 'id="ab-what-con"' in page and 'id="ab-what-out"' in page


def test_as_builts_need_what_arrived_but_not_a_reference(opening, sessions, clock):
    go(opening)
    assert construct(opening, ENGINEER, "start").status_code == 303
    tick(clock, hours=1)
    refused = post_as_builts(opening, ENGINEER)
    assert refused.status_code == 400 and "Choose what arrived" in refused.text
    assert post_as_builts(opening, ENGINEER, contents="Everything").status_code == 400
    ok = post_as_builts(opening, ENGINEER, contents="GDB", note="By email")
    assert ok.status_code == 303
    assert state(opening) == "closeout_ready"  # the closeout check counts it as before
    found = load_records_of(sessions).deliveries[-1]
    assert (found.kind, found.reference, found.vendor) == ("as_builts", "GDB", "Vendor A")
    page = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
    assert "GDB received" in page and "GDB from Vendor A" in page and "By email" in page
    assert "Contents:" not in page


def test_the_as_builts_history_names_what_arrived(opening, clock):
    go(opening)
    assert construct(opening, ENGINEER, "start").status_code == 303
    tick(clock, hours=1)
    assert (
        post_as_builts(opening, ENGINEER, contents="As-builts", reference="AB-7").status_code == 303
    )
    page = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
    assert "As-builts received" in page and "As-builts from Vendor A, AB-7" in page


def test_the_as_builts_choices_come_from_config():
    from cadence.rules.config import IntakeRules

    assert IntakeRules().as_builts_contents == ["As-builts", "GDB", "As-builts and GDB"]
    with pytest.raises(ValueError):
        IntakeRules(as_builts_contents=[])
