from dataclasses import replace
from datetime import datetime
from urllib.parse import quote, urlencode

import pytest

from cadence.core.clock import BUSINESS_TZ
from cadence.store.workflow import NewDecision, record_decision
from tests.conftest import ENGINEER, ENGINEER2, MANAGER, PERMITTING, as_user
from tests.test_report_exports import download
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
    rows = download(c, "/queue", tab="completed", engineer=ENGINEER2, page=2)
    assert [(row["Job ID"], row["Decision"]) for row in rows] == [
        (approved, "Approved"),
        (sent_back, "Sent back"),
    ]
    assert rows[0]["Decision time (Eastern)"].startswith("2026-11-25T00:15")
    assert rows[1]["Decision time (Eastern)"].startswith("2026-11-24T23:45")
    assert rows[1]["Reason"] == "Missing or incomplete drawings"
    assert download(c, "/export/queue.csv", tab="completed") == rows

    params = {"tab": "completed", "start": "2026-11-24", "end": "2026-11-24"}
    assert download(c, "/queue", **params) == rows[1:]
    response = c.get("/queue", params=params)
    assert response.status_code == 200
    assert f'/items/{quote(sent_back, safe="")}' in response.text
    assert f'/items/{quote(approved, safe="")}' not in response.text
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
    rows = download(engineer, "/queue", tab="completed")
    assert [(r["Job ID"], r["Decision"]) for r in rows] == [(key, "Approved"), (key, "Sent back")]
    page = engineer.get("/queue?tab=completed")
    assert '<dd data-total="reviews">2</dd>' in page.text
    assert '<dd data-total="jobs">1</dd>' in page.text
    assert f'/items/{quote(key, safe="")}' not in page.text


@pytest.mark.parametrize("start,end", [("2026-02-30", ""), ("2026-11-25", "2026-11-24")])
def test_completed_work_rejects_invalid_date_filters_for_html_and_csv(client, start, end):
    c = as_user(client, ENGINEER)
    params = {"tab": "completed", "start": start, "end": end}
    response = c.get("/queue", params=params)
    assert response.status_code == 400 and "My Completed Work" in response.text
    assert "Download CSV" not in response.text
    assert c.get("/queue", params={**params, "format": "csv"}).status_code == 400
