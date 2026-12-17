# ruff: noqa: F811
"""Fixes found in the one-job demo rehearsal (arrival to closeout)."""

from tests.conftest import ENGINEER, ENGINEER2, MANAGER, PERMITTING, as_user
from tests.test_initial_workflow import JOB, upload
from tests.test_intake import (  # noqa: F401
    OPENING,
    decide,
    deliver,
    in_progress,
    opening,
    outside,
)


def seeded(opening):
    assert upload(opening, OPENING, [in_progress()]).is_success
    assert deliver(opening, ENGINEER).status_code == 303
    assert decide(opening, ENGINEER, "approve").status_code == 303


def test_recap_defaults_to_the_window_open_now(opening):
    seeded(opening)
    page = as_user(opening, ENGINEER).get("/recap")
    assert "So far today (until 4 PM)" in page.text
    assert "Previous window" in page.text
    assert "0 recorded events" not in page.text and "Approved" in page.text


def test_recap_manager_sees_team_summary_and_any_engineer(opening):
    seeded(opening)
    team = as_user(opening, MANAGER).get("/recap")
    assert team.status_code == 200 and "whole team" in team.text
    assert "Recorded events" in team.text
    one = as_user(opening, MANAGER).get("/recap", params={"engineer": ENGINEER})
    assert "Approved" in one.text
    other = as_user(opening, MANAGER).get("/recap", params={"engineer": ENGINEER2})
    assert "Approved" not in other.text
    assert as_user(opening, MANAGER).get("/recap", params={"engineer": "nobody"}).status_code == 400


def test_engineer_cannot_widen_the_recap_to_someone_else(opening):
    seeded(opening)
    page = as_user(opening, ENGINEER2).get("/recap", params={"engineer": ENGINEER})
    assert page.status_code == 200 and "Approved" not in page.text
    assert 'id="recap-engineer"' not in page.text


def issued_job(opening):
    approved = in_progress(status="Engineering Approved")
    approved["permitstatus"] = "Not Started"
    assert upload(opening, OPENING, [approved]).is_success
    for action, ref in (
        ("submit_permit", "SUB-1"),
        ("approve_permit", "AUTH-1"),
        ("issue_permit", "ISS-1"),
    ):
        assert outside(opening, ENGINEER, action, ref).status_code == 303


def test_route_does_not_mark_construction_done_at_issuance(opening):
    issued_job(opening)
    route = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
    section = route[route.index('id="route-h"') :]
    assert section.count("Construction") >= 1
    from cadence.rules.stages import StageInfo, route_for

    gdbs = {r["id"]: r["state"] for r in route_for(StageInfo("gdbs"))}
    assert gdbs["construction"] == "upcoming" and gdbs["issued"] == "done"
    assert gdbs["gdbs"] == "current"
    closed = {r["id"]: r["state"] for r in route_for(StageInfo("gdbs"), "closed")}
    assert closed["construction"] == "done"
    open_ = {r["id"]: r["state"] for r in route_for(StageInfo("construction"), "in_construction")}
    assert open_["construction"] == "current" and open_["gdbs"] == "upcoming"
    complete = {r["id"]: r["state"] for r in route_for(StageInfo("complete"), "closed")}
    assert set(complete.values()) == {"done"}


def test_permitting_user_is_told_who_records_permit_events(opening):
    from cadence.web.queries import permit_recorder_line

    assert upload(opening, OPENING, [in_progress()]).is_success
    assert deliver(opening, ENGINEER).status_code == 303
    assert decide(opening, ENGINEER, "approve").status_code == 303
    ctx = opening.app.state.ctx
    w = ctx.view().by_key[JOB]
    permitting, engineer = ctx.cfg.users.get(PERMITTING), ctx.cfg.users.get(ENGINEER)
    # The assigned permitting member can act, so they get the actions and no explanation.
    assert permit_recorder_line(permitting, w, ctx.cfg) == ""
    page = as_user(opening, PERMITTING).get(f"/items/{JOB}").text
    assert "Permitting One" in page and "Permitting / Permitting" not in page
    # Someone who cannot update the job is told who does.
    stranger = w.model_copy(update={"permitting_assignees": []})
    assert permit_recorder_line(permitting, stranger, ctx.cfg) == (
        "The engineer records permit events for now: Engineer One"
    )
    assert permit_recorder_line(engineer, stranger, ctx.cfg) == ""
    assert (
        permit_recorder_line(permitting, stranger.model_copy(update={"court": "vendor"}), ctx.cfg)
        == ""
    )


def test_file_revision_shows_the_latest_delivery(opening):
    assert upload(opening, OPENING, [in_progress()]).is_success
    assert "No file revision recorded yet" in as_user(opening, ENGINEER).get(f"/items/{JOB}").text
    assert deliver(opening, ENGINEER, "Rev B").status_code == 303
    page = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
    assert "No file revision recorded yet" not in page and "Rev B" in page
