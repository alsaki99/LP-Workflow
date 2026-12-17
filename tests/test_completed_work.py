import re
from dataclasses import replace
from datetime import datetime
from urllib.parse import quote, urlencode

import pytest

from cadence.core.clock import BUSINESS_TZ
from cadence.store.workflow import NewDecision, record_decision
from tests.conftest import ADMIN, ENGINEER, ENGINEER2, MANAGER, PERMITTING, as_user
from tests.test_report_exports import download, download_workbook
from tests.test_workflow import decide, items, received


def test_completed_work_is_an_engineer_tab(client):
    assert 'href="?tab=completed"' in as_user(client, ENGINEER).get("/queue").text
    empty = as_user(client, ENGINEER).get("/queue", params={"tab": "completed"})
    assert empty.status_code == 200
    assert "<h1>My Completed Work</h1>" in empty.text
    assert "No completed reviews yet" in empty.text
    for user in (MANAGER, PERMITTING):
        assert "My Completed Work" not in as_user(client, user).get("/queue?tab=actions").text
        for path in (
            "/queue?tab=completed",
            "/queue?tab=completed&format=csv",
            "/export/queue.csv?tab=completed",
        ):
            assert as_user(client, user).get(path).status_code == 403


def test_completed_work_filters_the_signed_in_engineers_decisions_by_business_day(client, clock):
    jobs = [
        r for r in items(client, ENGINEER, "tab=actions") if r["status"] == "Engineering Received"
    ]
    sent_back, approved = (r["job_key"] for r in jobs[:2])
    other = received(client, ENGINEER2)["job_key"]

    # These two reviews straddle midnight in New York and share the same UTC date.
    clock._now = datetime(2026, 11, 24, 23, 45, tzinfo=BUSINESS_TZ)
    assert (
        decide(
            client, ENGINEER, sent_back, "send_back", reason_code="Missing or incomplete drawings"
        ).status_code
        == 303
    )
    clock._now = datetime(2026, 11, 25, 0, 15, tzinfo=BUSINESS_TZ)
    assert decide(client, ENGINEER, approved, "approve").status_code == 303
    assert decide(client, ENGINEER2, other, "approve").status_code == 303

    c = as_user(client, ENGINEER)
    rows = download_workbook(c, "/queue", tab="completed", engineer=ENGINEER2, page=2)
    assert [(row["Job ID"], row["Decision"]) for row in rows] == [
        (approved, "Approved"),
        (sent_back, "Sent back"),
    ]
    assert rows[0]["Decision time (Eastern)"].startswith("2026-11-25T00:15")
    assert rows[1]["Decision time (Eastern)"].startswith("2026-11-24T23:45")
    assert rows[1]["Reason"] == "Missing or incomplete drawings"
    expected = {sent_back.split("#")[0], approved.split("#")[0]}
    source = download(c, "/queue", tab="completed", engineer=ENGINEER2, page=2)
    assert {r["permitname"] for r in source} == expected
    assert download(c, "/export/queue.csv", tab="completed") == source

    params = {"tab": "completed", "start": "2026-11-24", "end": "2026-11-24"}
    assert download_workbook(c, "/queue", **params) == rows[1:]
    assert [r["permitname"] for r in download(c, "/queue", **params)] == [sent_back.split("#")[0]]
    response = c.get("/queue", params=params)
    assert response.status_code == 200
    assert f"/items/{quote(sent_back, safe='')}" in response.text
    assert f"/items/{quote(approved, safe='')}" not in response.text
    assert '<dd data-total="approved">0</dd>' in response.text
    assert '<dd data-total="sent-back">1</dd>' in response.text
    assert '<dd data-total="reviews">1</dd>' in response.text
    assert '<dd data-total="jobs">1</dd>' in response.text

    back = "/queue?" + urlencode(params)
    history = c.get(f"/items/{quote(sent_back, safe='')}", params={"from": back})
    assert "Back to my completed work" in history.text
    assert "Move through this list" not in history.text


def test_repeat_reviews_count_separately_when_current_job_access_has_ended(client, app, clock):
    key = received(client, ENGINEER2)["job_key"]
    c = app.state.ctx
    view = c.view()
    job = view.items[key]
    # Seed the engineer's past decisions on a job that is now in another engineer's market.
    review = NewDecision(
        job_key=key,
        objectid=job.objectid,
        job_id=job.job_id,
        market=job.market,
        action="send_back",
        reason_code="Missing or incomplete drawings",
        reason_text=None,
        redline_due_on=None,
        based_on_status=job.status,
        based_on_permit_status=job.permit_status,
        based_on_import_id=view.import_id,
        decided_by=ENGINEER,
        decided_at=clock.now(),
    )
    first = record_decision(c.sessions, review, None)
    second = record_decision(c.sessions, replace(review, action="approve", reason_code=None), first)
    record_decision(c.sessions, replace(review, action="reopen"), second)

    engineer = as_user(client, ENGINEER)
    assert download(engineer, "/queue", tab="completed") == []
    rows = download_workbook(engineer, "/queue", tab="completed")
    assert [(r["Job ID"], r["Decision"]) for r in rows] == [(key, "Approved"), (key, "Sent back")]
    page = engineer.get("/queue?tab=completed")
    assert '<dd data-total="reviews">2</dd>' in page.text
    assert '<dd data-total="jobs">1</dd>' in page.text
    assert f"/items/{quote(key, safe='')}" not in page.text


@pytest.mark.parametrize("start,end", [("2026-02-30", ""), ("2026-11-25", "2026-11-24")])
def test_completed_work_rejects_invalid_date_filters_for_html_and_csv(client, start, end):
    c = as_user(client, ENGINEER)
    params = {"tab": "completed", "start": start, "end": end}
    response = c.get("/queue", params=params)
    assert response.status_code == 400 and "My Completed Work" in response.text
    assert "Download Light Plan CSV" not in response.text
    assert "Download review history" not in response.text
    assert c.get("/queue", params={**params, "format": "csv"}).status_code == 400


def test_team_completed_work_tab_uses_team_access_rules(client):
    team = as_user(client, MANAGER).get("/manager")
    assert re.search(
        r'href="/manager/completed"[^>]*>(<svg.*?</svg>)?Completed Work</a>', team.text, re.S
    )
    assert "<h1>Completed Work</h1>" in as_user(client, ADMIN).get("/manager/completed").text
    for user in (ENGINEER, PERMITTING):
        c = as_user(client, user)
        assert "/manager/completed" not in c.get("/queue").text
        for path in (
            "/manager/completed",
            "/manager/completed?format=csv",
            "/manager/completed?format=csv&report=totals",
        ):
            assert c.get(path).status_code == 403


def test_manager_can_filter_engineering_decisions_and_export_the_details_and_totals(client, clock):
    first = received(client, ENGINEER)["job_key"]
    other = received(client, ENGINEER2)["job_key"]
    assert decide(client, ENGINEER, first, "approve").status_code == 303
    assert (
        decide(
            client, ENGINEER2, other, "send_back", reason_code="Missing or incomplete drawings"
        ).status_code
        == 303
    )

    clock._now = datetime(2026, 11, 25, 0, 15, tzinfo=BUSINESS_TZ)
    second = received(client, ENGINEER)["job_key"]
    assert (
        decide(
            client, ENGINEER, second, "send_back", reason_code="Missing or incomplete drawings"
        ).status_code
        == 303
    )
    manager_job = received(client, ENGINEER2)["job_key"]
    assert decide(client, MANAGER, manager_job, "approve").status_code == 303

    c = as_user(client, MANAGER)
    path = "/manager/completed"
    rows = download_workbook(c, path, page=2)
    assert [(r["Engineer"], r["Job ID"], r["Decision"]) for r in rows] == [
        ("Engineer One", second, "Sent back"),
        ("Engineer Two", other, "Sent back"),
        ("Engineer One", first, "Approved"),
    ]
    totals = {r["Engineer"]: r for r in download_workbook(c, path, report="totals")}
    assert totals["Engineer One"] == {
        "Engineer": "Engineer One",
        "Reviews recorded": 2,
        "Approved": 1,
        "Sent back": 1,
        "Jobs reviewed": 2,
    }
    assert totals["Engineer Two"]["Sent back"] == 1
    assert totals["Engineer Three"]["Reviews recorded"] == 0

    params = {"engineer": ENGINEER, "start": "2026-11-24", "end": "2026-11-24"}
    assert download_workbook(c, path, **params) == rows[2:]
    assert [r["permitname"] for r in download(c, path, **params)] == [first.split("#")[0]]
    assert download_workbook(c, path, **params, report="totals") == [
        {
            "Engineer": "Engineer One",
            "Reviews recorded": 1,
            "Approved": 1,
            "Sent back": 0,
            "Jobs reviewed": 1,
        },
    ]
    page = c.get(path, params=params)
    assert page.status_code == 200
    assert '<dd data-total="approved">1</dd>' in page.text
    assert '<dd data-total="sent-back">0</dd>' in page.text
    assert f"/items/{quote(first, safe='')}" in page.text
    assert f"/items/{quote(other, safe='')}" not in page.text
    history = c.get(
        f"/items/{quote(first, safe='')}", params={"from": path + "?" + urlencode(params)}
    )
    assert "Back to completed work" in history.text
    assert "Move through this list" not in history.text


def test_invalid_team_filters_do_not_download_a_broader_report(client):
    c = as_user(client, MANAGER)
    for params in ({"engineer": MANAGER}, {"start": "2026-11-26", "end": "2026-11-25"}):
        page = c.get("/manager/completed", params=params)
        assert page.status_code == 400 and 'role="alert"' in page.text
        assert c.get("/manager/completed", params={**params, "format": "csv"}).status_code == 400
        assert (
            c.get(
                "/manager/completed", params={**params, "format": "csv", "report": "totals"}
            ).status_code
            == 400
        )


def test_manager_can_distinguish_engineers_with_the_same_name(client, app):
    app.state.ctx.cfg.users.get(ENGINEER2).name = "Engineer One"
    rows = download_workbook(as_user(client, MANAGER), "/manager/completed", report="totals")
    assert {r["Engineer"] for r in rows} >= {
        f"Engineer One ({ENGINEER})",
        f"Engineer One ({ENGINEER2})",
    }
