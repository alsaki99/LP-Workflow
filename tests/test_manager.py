"""Manager round: markets and people, per-job reassignment, the manager to-do (docs/PLAN.md)."""

from __future__ import annotations

import csv
import io
from datetime import datetime

import pytest
from sqlalchemy import text

from cadence.core.vocab import DECISION_NOT_IN_EXPORT, NO_ENGINEER_FOR_MARKET
from cadence.rules.config import Market, MarketMap
from cadence.workflow.logic import market_state
from cadence.workflow.model import MarketChange
from tests.conftest import ADMIN, ENGINEER, ENGINEER2, ENGINEER3, MANAGER, PERMITTING, as_user
from tests.test_workflow import enc, import_day3, item, items, post, token

UTC = datetime(2026, 11, 24, 12).astimezone()


def change(i, kind, market, person=None, role=None, name=None):
    return MarketChange(i, kind, market, name, None, person, role, "manager", MANAGER, UTC)


# ---- pure logic ------------------------------------------------------------------------------


def test_market_state_replays_changes_from_the_seed():
    base = MarketMap({"A": Market("A", "A", None, ("e1",), ("p1",))})
    assert market_state(base, []) is base  # nothing recorded: the settings file
    got = market_state(
        base,
        [
            change(1, "market", "A", name="Alpha"),
            change(2, "link", "A", "e1", "engineer"),
            change(3, "link", "A", "e2", "engineer"),
            change(4, "primary", "A", "e2", "engineer"),
            change(5, "link", "A", "p1", "permitting"),
            change(6, "link", "A", "p2", "permitting"),
            change(7, "unlink", "A", "p1", "permitting"),
            change(8, "link", "Z", "e1", "engineer"),  # unknown market: ignored
        ],
    )
    m = got.markets["A"]
    assert (m.name, m.engineers, m.permitting) == ("Alpha", ("e2", "e1"), ("p2",))
    assert set(got.markets) == {"A"}


# ---- helpers ---------------------------------------------------------------------------------


def people(client, code, action, person, role):
    return post(
        client,
        MANAGER,
        f"/markets/{code}/people",
        {"action": action, "person": person, "role": role},
    )


def market_jobs(client, code, court=None):
    return [
        i for i in items(client) if i["market"] == code and (court is None or i["court"] == court)
    ]


# ---- markets and people (M3) -----------------------------------------------------------------


def test_only_managers_reach_markets_and_todo(client):
    for uid in (ENGINEER, PERMITTING):
        for path in ("/markets", "/todo"):
            assert as_user(client, uid).get(path).status_code == 403, (uid, path)
    for path in ("/markets", "/todo"):
        assert as_user(client, MANAGER).get(path).status_code == 200
    assert as_user(client, MANAGER).get("/coverage", follow_redirects=False).status_code == 303


def test_the_first_change_copies_the_settings_file_in(client, loaded):
    page = as_user(client, MANAGER).get("/markets").text
    assert "still come from the settings file" in page
    assert people(client, "MKTA1", "link", ENGINEER2, "engineer").status_code == 303
    with loaded() as s:
        seed = s.execute(text("SELECT count(*) FROM market_changes WHERE source = 'seed'")).scalar()
    assert seed >= 3 + 4 + 3  # three markets, their engineers and permitting members
    assert "was copied in on" in as_user(client, MANAGER).get("/markets").text


def test_linking_an_engineer_gives_them_the_market(client):
    job = market_jobs(client, "MKTA1", "engineer")[0]["job_key"]
    assert as_user(client, ENGINEER2).get(f"/items/{enc(job)}").status_code == 403
    assert people(client, "MKTA1", "link", ENGINEER2, "engineer").status_code == 303
    assert as_user(client, ENGINEER2).get(f"/items/{enc(job)}").status_code == 200
    assert ENGINEER2 in item(client, job)["assignees"]
    assert people(client, "MKTA1", "primary", ENGINEER2, "engineer").status_code == 303
    assert item(client, job)["primary_assignee"] == ENGINEER2
    assert people(client, "MKTA1", "unlink", ENGINEER2, "engineer").status_code == 303
    assert as_user(client, ENGINEER2).get(f"/items/{enc(job)}").status_code == 403


def test_several_permitting_members_and_their_own_lists(client, loaded):
    from tests.test_roles_sessions import add_user  # noqa: F401  (users come from the file)

    mine = as_user(client, PERMITTING).get("/api/queue?tab=actions").json()["items"]
    assert mine and {i["court"] for i in mine} == {"permitting"}
    assert people(client, "MKTA1", "unlink", PERMITTING, "permitting").status_code == 303
    after = as_user(client, PERMITTING).get("/api/queue?tab=actions").json()["items"]
    assert "MKTA1" not in {i["market"] for i in after}
    perm_job = market_jobs(client, "MKTA1", "permitting")
    if perm_job:
        assert perm_job[0]["permitting_assignees"] == []
        assert perm_job[0]["job_id"] in as_user(client, MANAGER).get("/todo").text


def test_changes_are_checked(client):
    assert (
        people(client, "MKTA1", "link", MANAGER, "engineer").status_code == 400
    )  # not an engineer
    assert people(client, "MKTA1", "link", ENGINEER, "engineer").status_code == 400  # already
    assert people(client, "MKTA1", "unlink", ENGINEER2, "engineer").status_code == 400  # not linked
    assert people(client, "MKTA1", "primary", PERMITTING, "permitting").status_code == 400
    assert people(client, "MKTA1", "drop", ENGINEER, "engineer").status_code == 400
    assert people(client, "NOPE", "link", ENGINEER, "engineer").status_code == 404
    for code in ("", "1ABC", "a b", "X" * 30, "MKT-1"):
        r = post(client, MANAGER, "/markets/add", {"code": code})
        assert r.status_code == 400, code
    assert post(client, MANAGER, "/markets/add", {"code": "MKTA1"}).status_code == 400


def test_a_new_market_from_the_export_is_added_and_linked(client):
    zz = market_jobs(client, "MKTZZ", "engineer")
    assert zz and all(not i["assignees"] for i in zz)
    todo = as_user(client, MANAGER).get("/todo").text
    assert "MKTZZ" in todo and "/markets?add=MKTZZ" in todo
    assert (
        post(client, MANAGER, "/markets/add", {"code": "mktzz", "name": "Zed"}).status_code == 303
    )
    assert "not linked yet" not in as_user(client, MANAGER).get("/markets").text
    assert people(client, "MKTZZ", "link", ENGINEER3, "engineer").status_code == 303
    assert all(ENGINEER3 in i["assignees"] for i in market_jobs(client, "MKTZZ", "engineer"))
    issues = as_user(client, MANAGER).get(f"/exceptions?code={NO_ENGINEER_FOR_MARKET}").text
    assert zz[0]["job_id"] not in issues


# ---- per-job reassignment (M11) --------------------------------------------------------------


def assign(client, key, role, person, **extra):
    return post(
        client, MANAGER, f"/items/{enc(key)}/assign", {"role": role, "person": person, **extra}, key
    )


def test_a_manager_gives_one_job_to_another_engineer(client):
    job = market_jobs(client, "MKTA1", "engineer")[0]
    key = job["job_key"]
    assert (
        assign(client, key, "engineer", ENGINEER2).status_code == 400
    )  # someone holds it: a reason
    r = assign(client, key, "engineer", ENGINEER2, reason_code="Balancing the workload")
    assert r.status_code == 303
    now = item(client, key)
    assert now["assignees"] == [ENGINEER2] and now["engineer_reassigned"] is True
    assert key in [i["job_key"] for i in items(client, ENGINEER2, "tab=actions")]
    assert key not in [i["job_key"] for i in items(client, ENGINEER, "tab=actions")]
    assert as_user(client, ENGINEER2).get(f"/items/{enc(key)}").status_code == 200
    page = as_user(client, MANAGER).get(f"/items/{enc(key)}").text
    assert "Engineer reassigned" in page and "Balancing the workload" in page
    assert assign(client, key, "engineer", "").status_code == 303  # back to the market's people
    assert item(client, key)["assignees"] == [ENGINEER]


def test_only_managers_reassign_and_only_to_real_people(client):
    key = market_jobs(client, "MKTA1", "engineer")[0]["job_key"]
    tok = token(client, ENGINEER, key)
    r = as_user(client, ENGINEER).post(
        f"/items/{enc(key)}/assign",
        data={"csrf": tok, "role": "engineer", "person": ENGINEER},
        follow_redirects=False,
    )
    assert r.status_code == 403
    assert (
        assign(
            client, key, "engineer", "nobody@example.com", reason_code="other", reason_text="x"
        ).status_code
        == 400
    )
    assert (
        assign(
            client, key, "engineer", PERMITTING, reason_code="other", reason_text="x"
        ).status_code
        == 400
    )
    assert assign(client, key, "boss", MANAGER).status_code == 400
    assert (
        assign(
            client, key, "vendor", "Not A Vendor", reason_code="other", reason_text="x"
        ).status_code
        == 400
    )


def test_assigning_from_the_todo_needs_no_reason_and_returns_there(client):
    zz = market_jobs(client, "MKTZZ", "engineer")[0]["job_key"]
    r = assign(client, zz, "engineer", ENGINEER3, back="/todo#unassigned")
    assert r.status_code == 303 and r.headers["location"] == "/todo#unassigned"
    assert item(client, zz)["assignees"] == [ENGINEER3]
    still = {
        i["objectid"]
        for i in as_user(client, MANAGER)
        .get(f"/api/exceptions?code={NO_ENGINEER_FOR_MARKET}")
        .json()["items"]
    }
    assert item(client, zz)["objectid"] not in still


def test_reassigning_the_permitting_member(client):
    perm = [i for i in items(client) if i["court"] == "permitting"]
    assert perm
    key = perm[0]["job_key"]
    r = assign(client, key, "permitting", PERMITTING, reason_code="Covering while someone is out")
    assert r.status_code == 303
    now = item(client, key)
    assert now["permitting_assignees"] == [PERMITTING] and now["permitting_reassigned"] is True


def vendor_switch(client, key):
    vendors = {i["vendor"] for i in items(client) if i["vendor"]}
    current = item(client, key)["vendor"]
    return sorted(v for v in vendors if v != current)[0]


def test_a_vendor_change_waits_for_light_plan(client, loaded, days):
    job = market_jobs(client, "MKTA1")[0]
    key = job["job_key"]
    new = vendor_switch(client, key)
    assert assign(client, key, "vendor", new).status_code == 400  # a vendor change needs a reason
    r = assign(client, key, "vendor", new, reason_code="Vendor changed for this job")
    assert r.status_code == 303
    now = item(client, key)
    assert now["vendor"] == new and now["vendor_change"] == "pending"
    rows = list(
        csv.DictReader(
            io.StringIO(as_user(client, ADMIN).get("/admin/lp-updates.csv").text.lstrip("﻿"))
        )
    )
    row = next(r for r in rows if r["permitname"] == job["job_id"])
    assert row["engineering_vendor"] == new and row["objectid"] == str(job["objectid"])
    assert job["job_id"] in as_user(client, MANAGER).get("/todo").text
    import_day3(days, loaded, {job["objectid"]: {"engineering_vendor": new}})
    assert item(client, key)["vendor_change"] == "confirmed"


def test_a_vendor_change_light_plan_contradicts_is_flagged(client, loaded, days):
    job = market_jobs(client, "MKTA1")[0]
    key = job["job_key"]
    new = vendor_switch(client, key)
    assign(client, key, "vendor", new, reason_code="Vendor changed for this job")
    import_day3(days, loaded, {job["objectid"]: {"engineering_vendor": "Somebody Else"}})
    now = item(client, key)
    assert now["vendor_change"] == "contradicted" and now["vendor"] == "Somebody Else"
    page = as_user(client, MANAGER).get(f"/exceptions?code={DECISION_NOT_IN_EXPORT}").text
    assert job["job_id"] in page


def test_the_menu_counts_the_managers_todo(client):
    page = as_user(client, MANAGER).get("/").text
    assert 'href="/todo"' in page and 'class="count"' in page
    assert 'href="/todo"' not in as_user(client, ENGINEER).get("/").text


def test_market_and_assignment_records_cannot_be_changed(client, loaded):
    people(client, "MKTA1", "link", ENGINEER2, "engineer")
    key = market_jobs(client, "MKTA1", "engineer")[0]["job_key"]
    assign(client, key, "engineer", ENGINEER2, reason_code="Balancing the workload")
    with loaded() as s:
        for table in ("market_changes", "job_assignments"):
            for sql in (f"UPDATE {table} SET id = id", f"DELETE FROM {table}"):
                with pytest.raises(Exception, match="append-only"):
                    s.execute(text(sql))
                s.rollback()


# ---- more filters and saved views (M2) -------------------------------------------------------


def api_items(client, uid, params):
    return as_user(client, uid).get("/api/queue", params=params).json()["items"]


def test_more_filters_narrow_the_list(client):
    every = api_items(client, MANAGER, {"court": "any"})
    some = every[0]
    for params, check in (
        ({"status": some["status"]}, lambda i: i["status"] == some["status"]),
        ({"permit": some["permit_status"]}, lambda i: i["permit_status"] == some["permit_status"]),
        ({"older": 5}, lambda i: i["age_days"] is not None and i["age_days"] > 5),
        ({"permitting": PERMITTING}, lambda i: PERMITTING in i["permitting_assignees"]),
        ({"assigned": "none"}, lambda i: i["court"] in ("engineer", "permitting")),
    ):
        got = api_items(client, MANAGER, {"court": "any", **params})
        assert got and all(check(i) for i in got), params
        assert len(got) <= len(every)
    town = next(i["municipality"] for i in every if i["municipality"])
    assert all(
        i["municipality"] == town
        for i in api_items(client, MANAGER, {"court": "any", "town": town})
    )
    dated = [i for i in every if i["received_on"]]
    day = sorted(i["received_on"] for i in dated)[len(dated) // 2]
    got = api_items(client, MANAGER, {"court": "any", "received_from": day})
    assert got and all(i["received_on"] >= day for i in got)
    got = api_items(client, MANAGER, {"court": "any", "received_to": day})
    assert got and all(i["received_on"] <= day for i in got)


def test_nonsense_filter_values_are_ignored(client):
    every = api_items(client, MANAGER, {"court": "any"})
    page = as_user(client, MANAGER).get(
        "/",
        params={
            "court": "any",
            "status": "Nope",
            "older": "-3",
            "received_from": "2026-02-30",
            "decision": "x",
        },
    )
    assert page.status_code == 200
    csv_rows = (
        as_user(client, MANAGER)
        .get("/export/queue.csv", params={"court": "any", "older": "abc"})
        .text
    )
    assert csv_rows.count("\n") == len(every) + 1


def test_decision_and_reengineering_filters(client):
    from tests.test_workflow import decide, received

    job = received(client)
    decide(client, ENGINEER, job["job_key"], "approve")
    got = api_items(client, MANAGER, {"court": "any", "decision": "pending"})
    assert [i["job_key"] for i in got] == [job["job_key"]]
    assert api_items(client, MANAGER, {"court": "any", "reeng": "open"}) == []


def test_saved_views_belong_to_their_owner(client):
    r = post(
        client,
        ENGINEER,
        "/views/save",
        {"name": "Late ones", "query": "tab=actions&stale=only&evil=1"},
    )
    assert (
        r.status_code == 303
        and "stale=only" in r.headers["location"]
        and "evil" not in r.headers["location"]
    )
    page = as_user(client, ENGINEER).get("/").text
    assert "Late ones" in page
    assert "Late ones" not in as_user(client, ENGINEER2).get("/").text
    vid = int(page.split('action="/views/')[1].split("/delete")[0])
    assert post(client, ENGINEER2, f"/views/{vid}/delete", {}).status_code == 404  # not theirs
    assert (
        post(client, ENGINEER, "/views/save", {"name": "", "query": "tab=actions"}).status_code
        == 400
    )
    assert post(client, ENGINEER, f"/views/{vid}/delete", {}).status_code == 303
    assert "Late ones" not in as_user(client, ENGINEER).get("/").text


# ---- the walk-through as a manager (December 2026) -------------------------------------------


def test_team_page_leads_with_what_needs_a_manager(client):
    s = as_user(client, MANAGER).get("/api/manager/summary").json()
    a = s["attention"]
    every = items(client, MANAGER, "court=any")
    assert a["late_engineer"] == sum(1 for i in every if i["court"] == "engineer" and i["is_stale"])
    assert a["late_vendor"] == sum(1 for i in every if i["court"] == "vendor" and i["is_stale"])
    assert a["todo"] >= 1  # the demo's unlinked market at least
    page = as_user(client, MANAGER).get("/manager").text.lower()
    assert (
        "on your to-do" in page
        and "late with engineering" in page
        and "waiting for light plan" in page
    )


def test_each_route_stop_says_who_holds_its_jobs(client):
    s = as_user(client, MANAGER).get("/api/manager/summary").json()
    for stop in s["pipeline"]:
        assert sum(b["count"] for b in stop["by_court"]) == stop["count"]
    review = next(p for p in s["pipeline"] if p["id"] == "review")
    courts = {b["court"] for b in review["by_court"]}
    assert courts <= {"engineer", "vendor"}
    if len(courts) > 1:  # the link opens exactly those jobs
        b = next(b for b in review["by_court"] if b["court"] == "vendor")
        got = items(client, MANAGER, "stage=review&court=vendor")
        assert len(got) == b["count"]


def test_the_list_names_the_engineer_for_every_job(client):
    html = as_user(client, MANAGER).get("/?court=vendor").text
    assert "Not applicable" not in html and "waiting on others" in html


# ---- waiting on you, and a calmer to-do -------------------------------------------------------


def test_a_manager_decision_note_reaches_the_top_of_the_todo(client):
    from tests.test_workflow import received

    job = received(client)
    key = job["job_key"]
    page = as_user(client, MANAGER).get("/todo")
    before = as_user(client, MANAGER).get("/api/manager/summary").json()["attention"]["todo"]
    assert "Customer wants a bore" not in page.text
    r = post(
        client,
        ENGINEER,
        f"/items/{enc(key)}/note",
        {"reason_code": "Needs a manager's decision", "reason_text": "Customer wants a bore"},
        key,
    )
    assert r.status_code == 303
    assert item(client, key)["latest_note_reason"] == "Needs a manager's decision"
    html = as_user(client, MANAGER).get("/todo").text
    assert "Waiting on you" in html and "Customer wants a bore" in html
    assert html.index("Waiting on you") < html.index("Nothing else needs you today")
    assert f'href="/items/{enc(key)}"' in html or "Open" in html
    after = as_user(client, MANAGER).get("/api/manager/summary").json()["attention"]["todo"]
    assert after == before + 1
    # An ordinary note does not reach the manager.
    post(
        client,
        ENGINEER,
        f"/items/{enc(key)}/note",
        {"reason_code": "Waiting on a field visit"},
        key,
    )
    assert "Customer wants a bore" not in as_user(client, MANAGER).get("/todo").text


def test_empty_todo_sections_collapse_to_one_line(client):
    html = as_user(client, MANAGER).get("/todo").text
    assert "Nothing else needs you today" in html
    assert html.count("<h2") < 6  # not a wall of empty headings


def test_weekly_review_in_recurring_mode_is_a_friendly_page_not_an_error(client):
    r = as_user(client, MANAGER).get("/performance/weekly")
    assert r.status_code == 200
    assert "That did not work" not in r.text and "initial-import" in r.text
    assert 'href="/performance"' in r.text
    assert "/performance/weekly" not in as_user(client, MANAGER).get("/manager").text
    assert as_user(client, MANAGER).get("/api/manager/weekly").status_code == 409
