"""An engineer flags an issue for a manager, outside the normal stages (task 12, item 5)."""

import re
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from cadence.settings import Settings
from cadence.store.workflow import load_records
from cadence.web.app import create_app
from tests.conftest import ENGINEER, ENGINEER2, MANAGER, PERMITTING, as_user
from tests.test_initial_workflow import JOB, VENDOR, row, upload
from tests.test_intake import OPENING, records, work

CATEGORY = "Needs a decision outside the normal steps"


@pytest.fixture
def opening(settings, sessions, clock):
    config = settings.model_copy(
        update={"import_mode": Settings.model_fields["import_mode"].default}
    )
    with TestClient(create_app(config, clock)) as client:
        yield client


def flag(client, user, key=JOB, **extra):
    as_user(client, user)
    page = client.get("/")
    token = re.search(
        r'name="csrf" value="([^"]+)"', client.get(f"/items/{key}").text
    ) or re.search(r'name="csrf" value="([^"]+)"', page.text)
    data = {
        "csrf": token.group(1) if token else "",
        "category": CATEGORY,
        "detail": "Customer wants the route moved; not a redesign yet",
        "owner": MANAGER,
        "request_id": uuid4().hex,
    } | extra
    return client.post(f"/items/{key}/flag", data=data, follow_redirects=False)


def followup_events(sessions):
    with sessions() as s:
        return [e for e in load_records(s).management_events if e.category == "followup"]


def test_engineer_flags_manager_sees_and_resolves_without_a_status_change(opening, sessions):
    assert upload(opening, OPENING, [row(JOB, 1)]).is_success
    before = work(opening, ENGINEER)["work_item"]
    form = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
    assert "Flag an issue for my manager" in form
    assert (
        "Flag an issue for my manager"
        in as_user(opening, ENGINEER).get(f"/items/{JOB}?pane=1").text
    )
    done = flag(opening, ENGINEER, next_check="2026-12-01")
    assert done.status_code == 303 and "flagged=1" in done.headers["location"]
    (event,) = followup_events(sessions)
    assert event.context["kind"] == "flag" and event.context["owner"] == MANAGER
    assert event.context["next_check"] == "2026-12-01"
    assert (
        "Flagged for your manager" in as_user(opening, ENGINEER).get(done.headers["location"]).text
    )

    todo = as_user(opening, MANAGER).get("/todo").text
    assert "Issues flagged by engineers" in todo and "Customer wants the route moved" in todo
    listing = opening.get("/follow-ups", params={"job": JOB}).text
    assert "Issue flagged by an engineer" in listing and "Customer wants the route moved" in listing

    after = work(opening, ENGINEER)["work_item"]
    assert (after["status"], after["court"], after["decision_id"]) == (
        before["status"],
        before["court"],
        before["decision_id"],
    )  # nothing in Light Plan or the workflow moved
    assert records(sessions).decisions == []

    as_user(opening, MANAGER)
    page = opening.get("/follow-ups", params={"job": JOB})
    token = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
    resolve = opening.post(
        "/follow-ups",
        data={
            "csrf": token,
            "job_key": JOB,
            "subject": event.subject,
            "version": str(event.id),
            "action": "resolve",
            "request_id": uuid4().hex,
            "note": "Customer confirmed the route, no change",
        },
        follow_redirects=False,
    )
    assert resolve.status_code == 303
    assert "Customer wants the route moved" not in opening.get("/todo").text
    assert followup_events(sessions)[-1].context["state"] == "closed"


def test_flag_checks_who_and_what_is_sent(opening, sessions):
    assert upload(opening, OPENING, [row(JOB, 1)]).is_success
    assert flag(opening, VENDOR).status_code == 403  # a vendor, even on its own job
    assert flag(opening, PERMITTING).status_code == 403
    assert flag(opening, ENGINEER2, key=JOB).status_code == 403  # no access to this market
    assert flag(opening, ENGINEER, detail="  ").status_code == 400
    assert flag(opening, ENGINEER, category="not on the list").status_code == 400
    assert flag(opening, ENGINEER, owner=ENGINEER2).status_code == 400  # not a manager
    assert flag(opening, ENGINEER, next_check="2020-01-01").status_code == 400
    assert flag(opening, ENGINEER, csrf="wrong").status_code in (400, 403)
    assert followup_events(sessions) == []
    again = uuid4().hex
    assert flag(opening, ENGINEER, request_id=again, category="other").status_code == 303
    assert flag(opening, ENGINEER, request_id=again, category="other").status_code == 303
    assert len(followup_events(sessions)) == 1  # a repeat saves nothing new
    assert "Flag an issue for my manager" not in as_user(opening, MANAGER).get(f"/items/{JOB}").text
