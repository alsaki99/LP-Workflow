# ruff: noqa: F811
"""Fixes found in the one-job demo rehearsal (arrival to closeout)."""

import re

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
    # Issued but not started: Construction is the current stop (the old order showed GDBs here)
    assert gdbs["issued"] == "done" and gdbs["construction"] == "current"
    assert gdbs["gdbs"] == "upcoming"
    closed = {r["id"]: r["state"] for r in route_for(StageInfo("gdbs"), "closed")}
    assert closed["construction"] == "done" and closed["gdbs"] == "current"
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


def test_weekly_review_labels_plurals_and_closed_actions(opening):
    assert upload(opening, OPENING, [in_progress()]).is_success
    assert deliver(opening, ENGINEER, "Rev B email").status_code == 303
    assert decide(opening, ENGINEER, "approve").status_code == 303
    assert outside(opening, ENGINEER, "submit_permit", "SUB-1").status_code == 303
    rejected = outside(opening, ENGINEER, "reject_permit", "REJ-1", reason_text="Synthetic")
    assert rejected.status_code == 303
    page = as_user(opening, MANAGER).get("/performance/weekly", params={"metric": "approved"})
    assert page.status_code == 200
    text = " ".join(page.text.split())
    assert "Rev B email — Later: permit rejected" in text
    assert "Unclassified — Permit Rejected" not in text
    assert "1 review decision: 1 approval, 0 send-backs." in text
    assert "1 distinct job reviewed." in text
    assert "1 subsequent permit rejection." in text
    assert "1 distinct jobs" not in text and "1 subsequent permit rejections" not in text


def test_pluralise_helper():
    from cadence.format import pluralise

    assert pluralise(1, "job") == "1 job" and pluralise(0, "job") == "0 jobs"
    assert (
        pluralise(2, "send-back") == "2 send-backs"
        and pluralise(3, "entry", "entries") == "3 entries"
    )


def test_weekly_actions_drop_once_the_job_is_done(opening):
    from tests.test_construction import as_builts

    approved = in_progress(status="Engineering Approved")
    approved["permitstatus"] = "Not Started"
    assert upload(opening, OPENING, [approved]).is_success
    assert outside(opening, ENGINEER, "submit_permit", "SUB-1").status_code == 303
    assert outside(opening, ENGINEER, "reject_permit", "REJ-1", reason_text="x").status_code == 303
    url = "/performance/weekly"
    assert "Respond to permit rejection" in as_user(opening, MANAGER).get(url).text
    assert decide(opening, ENGINEER, "send_back", reason_text="Synthetic").status_code == 303
    assert deliver(opening, ENGINEER, "Rev C", at="2026-11-24T09:15").status_code == 303
    assert decide(opening, ENGINEER, "approve").status_code == 303
    for action, ref in (("submit_permit", "S2"), ("approve_permit", "A2"), ("issue_permit", "I2")):
        assert outside(opening, ENGINEER, action, ref).status_code == 303
    assert as_builts(opening, ENGINEER).status_code == 303
    page = as_user(opening, MANAGER).get(url).text
    assert "Respond to permit rejection" not in page


def test_pane_response_names_the_new_holder_for_the_row(opening):
    from tests.test_initial_workflow import record  # noqa: F401
    from tests.test_web import csrf_of

    assert upload(opening, OPENING, [in_progress()]).is_success
    assert deliver(opening, ENGINEER).status_code == 303
    page = as_user(opening, ENGINEER).get(f"/items/{JOB}", params={"pane": "1"})
    assert 'data-holder-label="With engineer"' in page.text
    token = csrf_of(opening.get(f"/items/{JOB}").text)
    seen = opening.get(f"/api/items/{JOB}").json()["work_item"]["decision_id"] or ""
    sent = opening.post(
        f"/items/{JOB}/decide",
        data={
            "csrf": token,
            "action": "send_back",
            "reason_text": "Synthetic redline",
            "seen_decision": seen,
            "pane": "1",
        },
        follow_redirects=True,
    )
    assert 'data-holder-label="With vendor"' in sent.text and 'class="pane-body"' in sent.text


def test_verification_page_uses_plain_labels_and_confirms_what_was_saved(opening):
    from uuid import uuid4

    from tests.test_management_pilot import post as form_post

    assert upload(opening, OPENING, [in_progress()]).is_success
    assert deliver(opening, ENGINEER).status_code == 303
    assert decide(opening, ENGINEER, "approve").status_code == 303
    page = f"/reconciliation?job={JOB}"
    text = as_user(opening, MANAGER).get(page).text
    assert "Engineering status" in text
    assert ">permitstatus<" not in text and ">status<" not in text
    assert "With done" not in text
    # The action bar follows the list, so it sits next to the ticked jobs.
    assert text.index("data-verify-select") < text.index('id="verify-changes"')
    selection = re.search(r'name="selections" value="([^"]+)"', text).group(1)
    sent = form_post(
        opening,
        MANAGER,
        page,
        "/reconciliation/verification",
        action="confirm",
        selections=selection,
        request_id=uuid4().hex,
    )
    assert sent.status_code == 303
    banner = as_user(opening, MANAGER).get(sent.headers["location"]).text
    assert "Recorded: 1 job reported applied." in banner
    assert "Recorded:" not in as_user(opening, MANAGER).get(page).text


def test_done_job_is_not_described_as_with_done():
    from cadence.format import lp_field_label

    assert lp_field_label("as_builts_recieved") == "As-builts received"
    assert lp_field_label("some_new_field") == "Some new field"


def rejected_job(opening):
    approved = in_progress(status="Engineering Approved")
    approved["permitstatus"] = "Not Started"
    assert upload(opening, OPENING, [approved]).is_success
    assert outside(opening, ENGINEER, "submit_permit", "SUB-1").status_code == 303
    rejected = outside(opening, ENGINEER, "reject_permit", "REJ-1", reason_text="Pole location")
    assert rejected.status_code == 303


def test_engineer_can_refile_after_a_rejection_without_a_new_revision(opening, sessions):
    from tests.test_intake import records, work

    rejected_job(opening)
    page = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
    assert "Refile the permit (fixed in house)" in page
    # A correction note is required, with a plain message when it is missing.
    empty = decide(opening, ENGINEER, "refile_permit")
    assert empty.status_code == 400 and "Write the correction note" in empty.text
    assert work(opening, ENGINEER)["record"]["permit_status"] == "Permit Rejected"
    ok = decide(opening, ENGINEER, "refile_permit", reason_text="Moved the pole 4 ft east")
    assert ok.status_code == 303
    record = work(opening, ENGINEER)
    assert record["record"]["permit_status"] == "Not Started"
    assert record["record"]["status"] == "Engineering Approved"
    assert record["work_item"]["court"] == "permitting"
    # ...and the loop finishes: submit again, authority approves, permit issues.
    for action, ref in (("submit_permit", "SUB-2"), ("approve_permit", "AUTH-2")):
        assert outside(opening, ENGINEER, action, ref).status_code == 303
    assert outside(opening, ENGINEER, "issue_permit", "ISS-2").status_code == 303
    assert work(opening, ENGINEER)["record"]["permit_status"] == "Permit Issued"
    actions = [d.action for d in records(sessions).decisions]
    assert actions == [
        "submit_permit",
        "reject_permit",
        "refile_permit",
        "submit_permit",
        "approve_permit",
        "issue_permit",
    ]
    refile = records(sessions).decisions[2]
    assert refile.reason_text == "Moved the pole 4 ft east" and refile.row_hash


def test_refile_is_config_gated_and_chain_stays_intact(opening, sessions):
    from cadence.store.workflow import chain_problems

    rejected_job(opening)
    ctx = opening.app.state.ctx
    ctx.cfg.rules.intake.allow_inhouse_refile = False
    try:
        page = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
        assert "Refile the permit" not in page
        assert decide(opening, ENGINEER, "refile_permit", reason_text="x").status_code == 409
    finally:
        ctx.cfg.rules.intake.allow_inhouse_refile = True
    assert decide(opening, ENGINEER, "refile_permit", reason_text="Fixed").status_code == 303
    assert chain_problems(sessions)[1] == []


def test_config_dirs_agree_on_refile_flag():
    from pathlib import Path

    texts = {Path(d, "rules.yaml").read_text() for d in ("config", "seed/config", "pilot/config")}
    assert len(texts) == 1 and "allow_inhouse_refile: true" in texts.pop()


def test_required_fields_are_labelled_and_checked_on_the_server(opening):
    rejected = in_progress(status="Engineering Approved")
    rejected["permitstatus"] = "Permit Submitted"
    assert upload(opening, OPENING, [rejected]).is_success
    page = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
    assert "Required: the authority&#39;s reference or letter number" in page or (
        "Required: the authority's reference or letter number" in page
    )
    assert (
        'aria-describedby="rr-help-reject_permit"' in page and 'id="rr-help-reject_permit"' in page
    )
    assert 'aria-describedby="rn-help-reject_permit"' in page
    empty = outside(opening, ENGINEER, "reject_permit", "", reason_text="No")
    assert empty.status_code == 400
    assert "Enter the permit or authority reference" in empty.text
    assert "Required: what the authority said" in empty.text  # the form comes back with its hints


def test_polish_items(opening):
    from tests.test_construction import as_builts

    assert upload(opening, OPENING, [in_progress()]).is_success
    # A vendor-held job with no receipt does not say "Received: Not recorded".
    held = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
    assert "<dt>Received</dt>" not in held
    queue = as_user(opening, ENGINEER).get("/queue", params={"tab": "waiting"}).text
    assert "Not received yet" in queue
    # The pane names the job once when it has no project title.
    pane = as_user(opening, ENGINEER).get(f"/items/{JOB}", params={"pane": "1"}).text
    assert pane.count('class="jid"') == 1
    assert deliver(opening, ENGINEER).status_code == 303
    page = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
    assert "Pole or route change" in page
    assert decide(opening, ENGINEER, "approve").status_code == 303
    for action, ref in (("submit_permit", "S"), ("approve_permit", "A"), ("issue_permit", "I")):
        assert outside(opening, ENGINEER, action, ref).status_code == 303
    assert as_builts(opening, ENGINEER).status_code == 303
    done = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
    assert "This job is done." in done and "More actions" in done
    assert "Source (who reported it, e.g. field crew, inspector)" in done
    assert "Drawing revision affected" in done and "Where it came from" not in done


def followup_events(sessions):
    from sqlalchemy import select

    from cadence.store.tables import ManagementEventRow

    with sessions() as s:
        return [
            (e.subject, e.action, e.actor, e.context)
            for e in s.scalars(
                select(ManagementEventRow)
                .where(ManagementEventRow.category == "followup")
                .order_by(ManagementEventRow.id)
            )
        ]


def test_refile_closes_the_permit_followup_with_an_explicit_resolution(opening, sessions):
    import json

    rejected_job(opening)
    url = "/performance/weekly"
    assert "Respond to permit rejection" in as_user(opening, MANAGER).get(url).text
    assert (
        decide(opening, ENGINEER, "refile_permit", reason_text="Moved the pole").status_code == 303
    )
    events = followup_events(sessions)
    assert [e[1] for e in events] == ["create", "resolve"]  # history keeps both
    subject, _, actor, context = events[1]
    assert subject == events[0][0] and actor == ENGINEER
    data = json.loads(context)
    assert data["state"] == "closed" and data["note"] == "Refiled in house: Moved the pole"
    assert json.loads(events[0][3])["state"] == "open"
    assert "Respond to permit rejection" not in as_user(opening, MANAGER).get(url).text
    todo = as_user(opening, ENGINEER).get("/follow-ups").text
    assert "Respond to permit rejection" not in todo
    shown = as_user(opening, ENGINEER).get("/follow-ups", params={"status": "all"}).text
    assert "Respond to permit rejection" in shown


def test_refile_retry_does_not_add_a_second_resolution(opening, sessions):
    rejected_job(opening)
    assert decide(opening, ENGINEER, "refile_permit", reason_text="Fixed").status_code == 303
    assert decide(opening, ENGINEER, "refile_permit", reason_text="Fixed").status_code in (303, 409)
    assert [e[1] for e in followup_events(sessions)] == ["create", "resolve"]


def test_resubmit_and_reapproval_also_resolve_the_permit_followup(opening, sessions):
    approved = in_progress(status="Engineering Approved")
    approved["permitstatus"] = "Not Started"
    assert upload(opening, OPENING, [approved]).is_success
    assert outside(opening, ENGINEER, "submit_permit", "SUB-1").status_code == 303
    assert outside(opening, ENGINEER, "reject_permit", "REJ-1", reason_text="x").status_code == 303
    assert decide(opening, ENGINEER, "send_back", reason_text="Synthetic").status_code == 303
    assert [e[1] for e in followup_events(sessions)] == ["create"]
    assert deliver(opening, ENGINEER, "Rev C", at="2026-11-24T09:15").status_code == 303
    assert decide(opening, ENGINEER, "approve").status_code == 303
    assert [e[1] for e in followup_events(sessions)] == ["create", "resolve"]
