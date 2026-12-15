"""The engineer review workspace (task 04): list, review pane partial, handoff and Review next.

These run at the HTTP level: filters kept in Back and Next links, the draft kept on a validation
error, Review next pointing at the right job, and a stale save never advancing."""

from __future__ import annotations

import re
from urllib.parse import parse_qs, quote, urlparse

from tests.conftest import ENGINEER, ENGINEER2, MANAGER, as_user
from tests.test_user_flows import keys

FILTER = "tab=actions&status=Engineering+Received"
LIST_URL = f"/?{FILTER}"


def enc(key: str) -> str:
    return quote(key, safe="")


def csrf(client, uid, key):
    html = as_user(client, uid).get(f"/items/{enc(key)}").text
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def seen(client, uid, key):
    html = as_user(client, uid).get(f"/items/{enc(key)}").text
    m = re.search(r'name="seen_decision" value="([^"]*)"', html)
    return m.group(1) if m else ""


def send(client, uid, key, action, back=LIST_URL, pane=True, **data):
    form = {
        "csrf": csrf(client, uid, key),
        "action": action,
        "back": back,
        "seen_decision": seen(client, uid, key),
        **({"pane": "1"} if pane else {}),
        **data,
    }
    return as_user(client, uid).post(f"/items/{enc(key)}/decide", data=form, follow_redirects=False)


def order(client, uid=ENGINEER2):
    found = keys(client, uid, FILTER)
    assert len(found) >= 4, "the fixtures should give the engineer a few jobs to step through"
    return found


# ---- the list ---------------------------------------------------------------------------------


def test_rows_lead_with_project_then_id_holder_received_due_and_action(client):
    html = as_user(client, ENGINEER2).get(f"/?{FILTER}").text
    heads = re.findall(r'<th scope="col"[^>]*>([^<]+)</th>', html)
    assert heads == ["Project", "Job ID", "Holder", "Received", "Due", "Next action"]
    first = order(client)[0]
    assert f'href="/items/{enc(first)}?from=' in html  # every row link carries the list it is in
    assert "data-pane-link" in html and 'id="review-pane"' in html


def test_downloads_keep_the_all_assigned_label_apart_from_the_filtered_list(client):
    html = as_user(client, ENGINEER2).get(f"/?{FILTER}").text
    assert "This filtered list" in html and "Download Light Plan CSV" in html
    assert "All assigned jobs, ignores filters" in html
    assert "Light Plan JSON (all assigned)" in html
    assert html.count("Light Plan JSON (all assigned)") == 1


def test_density_is_remembered_in_a_cookie_and_the_back_target_is_safe(client):
    c = as_user(client, ENGINEER2)
    token = re.search(r'name="csrf" value="([^"]+)"', c.get(f"/?{FILTER}").text).group(1)
    r = c.post(
        "/preferences/density",
        data={"csrf": token, "density": "compact", "back": f"/?{FILTER}"},
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"].startswith("/?")
    assert "lpf_density=compact" in r.headers["set-cookie"]
    assert 'class="compact-rows"' in c.get("/").text
    evil = c.post(
        "/preferences/density",
        data={"csrf": token, "density": "comfortable", "back": "//evil.example/"},
        follow_redirects=False,
    )
    assert evil.headers["location"] == "/"
    assert c.post("/preferences/density", data={"density": "compact"}).status_code == 400


# ---- the pane partial and the full page --------------------------------------------------------


def test_pane_partial_is_only_the_partial_and_keeps_the_filters(client):
    third = order(client)[2]
    r = as_user(client, ENGINEER2).get(
        f"/items/{enc(third)}", params={"pane": "1", "from": LIST_URL}
    )
    assert r.status_code == 200
    html = r.text
    assert "<html" not in html and 'class="pane-body"' in html
    for part in ("Owner", "Deadline", "Latest note", "File revision", "Move this job"):
        assert part in html
    # owner, deadline and actions come before the history
    assert (
        html.index("Move this job") < html.index("Recorded in LP-Workflow")
        if ("Recorded in LP-Workflow" in html)
        else True
    )
    assert html.index("Latest note") < html.index("Move this job")
    # Previous and Next stay on this filtered list and load in place
    nxt = (
        re.search(r'rel="next" href="([^"]+)" data-pane-link', html).group(1).replace("&amp;", "&")
    )
    assert nxt.startswith(f"/items/{enc(order(client)[3])}?from=")
    assert parse_qs(urlparse(nxt).query)["from"] == [LIST_URL]
    assert "Job 3 of" in html


def test_pane_has_the_same_access_checks_as_the_job_page(client):
    other = as_user(client, MANAGER).get("/api/queue?market=MKTB1").json()["items"][0]["job_key"]
    assert as_user(client, ENGINEER).get(f"/items/{enc(other)}").status_code == 403
    assert as_user(client, ENGINEER).get(f"/items/{enc(other)}?pane=1").status_code == 403
    assert as_user(client, ENGINEER2).get(f"/items/{enc(other)}?pane=1").status_code == 200
    gone = as_user(client, ENGINEER2).get("/items/NOPE.A1.001.0001.A?pane=1")
    assert gone.status_code == 404 and "pane-body" not in gone.text


def test_phone_path_is_the_full_page_with_back_to_results(client):
    third = order(client)[2]
    html = as_user(client, ENGINEER2).get(f"/items/{enc(third)}", params={"from": LIST_URL}).text
    m = re.search(
        r'<a href="([^"]+)" class="back-results">[^<]*(?:<svg.*?</svg>)?Back to results', html, re.S
    )
    assert m, "Back to results must be visible on the full page"
    target = m.group(1).replace("&amp;", "&")
    path, _, fragment = target.partition("#")
    assert path == LIST_URL and re.fullmatch(r"row-\d+", fragment)
    assert "Move this job" in html and "Latest note" in html and 'class="pane-body"' not in html


# ---- keyboard user: third filtered job, reason, validation error, complete, Review next -----------


def test_review_third_job_fix_error_complete_and_review_next(client):
    jobs = order(client)
    third, fourth = jobs[2], jobs[3]
    # a reason is required for a redline: a wrong choice keeps the draft and says why, beside the field
    bad = send(
        client,
        ENGINEER2,
        third,
        "send_back",
        reason_code="not-a-reason",
        reason_text="Conduit size unclear",
    )
    assert bad.status_code == 400
    assert "Conduit size unclear" in bad.text and "job-form-error" in bad.text
    assert 'class="pane-body"' in bad.text and "Review next" not in bad.text
    assert keys(client, ENGINEER2, FILTER)[2] == third  # nothing was saved

    ok = send(client, ENGINEER2, third, "send_back", reason_text="Conduit size unclear")
    assert ok.status_code == 303
    loc = ok.headers["location"]
    q = parse_qs(urlparse(loc).query)
    assert urlparse(loc).path == f"/items/{enc(third)}"
    assert q["done"] == ["send_back"] and q["after"] == [fourth] and q["pane"] == ["1"]
    assert q["from"] == [LIST_URL]

    page = as_user(client, ENGINEER2).get(loc)
    assert 'class="pane-body"' in page.text and "<html" not in page.text
    assert "This job is now with" in page.text
    nxt = re.search(
        r'<a class="btn btn-primary" href="([^"]+)" data-pane-link data-review-next', page.text
    )
    target = nxt.group(1).replace("&amp;", "&")
    assert target.startswith(f"/items/{enc(fourth)}?from=")
    assert parse_qs(urlparse(target).query)["from"] == [LIST_URL]
    # the same result on the full page (no JavaScript), with the same next job
    full = as_user(client, ENGINEER2).get(loc.replace("&pane=1", ""))
    assert "Review next" in full.text and f"/items/{enc(fourth)}?from=" in full.text


def test_confirming_twice_records_one_decision(client):
    third = order(client)[2]
    c = as_user(client, ENGINEER2)
    form = {
        "csrf": csrf(client, ENGINEER2, third),
        "action": "send_back",
        "back": LIST_URL,
        "seen_decision": seen(client, ENGINEER2, third),
        "reason_text": "Dimensions missing",
    }
    first = c.post(f"/items/{enc(third)}/decide", data=form, follow_redirects=False)
    second = c.post(f"/items/{enc(third)}/decide", data=form, follow_redirects=False)
    assert first.status_code == 303 and second.status_code == 409
    assert "Review next" not in second.text


def test_stale_save_from_a_second_tab_does_not_advance(client):
    jobs = order(client)
    third = jobs[2]
    stale_form = {
        "csrf": csrf(client, ENGINEER2, third),
        "action": "send_back",
        "back": LIST_URL,
        "seen_decision": seen(client, ENGINEER2, third),
        "reason_text": "Second tab",
        "pane": "1",
    }
    # the other tab approves it first
    other = send(client, ENGINEER2, third, "approve")
    assert other.status_code == 303
    stale = as_user(client, ENGINEER2).post(
        f"/items/{enc(third)}/decide", data=stale_form, follow_redirects=False
    )
    assert stale.status_code == 409 and "location" not in stale.headers
    assert "Review next" not in stale.text and "changed" in stale.text


def test_last_job_in_the_list_offers_routes_instead_of_a_next_job(client):
    jobs = order(client)
    last = jobs[-1]
    ok = send(client, ENGINEER2, last, "send_back", reason_text="Last one")
    assert ok.status_code == 303
    q = parse_qs(urlparse(ok.headers["location"]).query)
    assert "after" not in q and q["done"] == ["send_back"]
    html = as_user(client, ENGINEER2).get(ok.headers["location"]).text
    assert "That was the last job in this list" in html and "Review next" not in html
    assert "My completed work" in html and "Jobs waiting on others" in html


def test_rare_actions_sit_behind_more_actions_but_approval_and_redline_do_not(client):
    html = (
        as_user(client, ENGINEER2)
        .get(f"/items/{enc(order(client)[0])}", params={"pane": "1", "from": LIST_URL})
        .text
    )
    assert 'data-stage-action="approve"' in html and 'data-stage-action="send_back"' in html
    assert "More actions" not in html  # nothing rare is offered on a job in review
