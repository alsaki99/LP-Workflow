"""Workload comparison on /board (docs/implementation/03-workload.md): every count opens the exact
jobs it counted, and the list, Light Plan CSV, workbook and API all hold the same job IDs."""

from __future__ import annotations

import csv
import io
import re
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse

import pytest
from openpyxl import load_workbook

from cadence.web.queries import WORKLOAD_METRICS
from cadence.web.views import board as board_view
from tests.conftest import ENGINEER, ENGINEER2, ENGINEER3, MANAGER, as_user
from tests.test_roles_sessions import add_user, team  # noqa: F401  (a fixture)
from tests.test_workflow import enc, post

PERMITTING = "permit.one@example.com"


def mgr(client):
    return as_user(client, MANAGER)


def api(client, **params):
    r = mgr(client).get("/api/manager/workload", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def page_keys(html: str) -> list[str]:
    """Job keys in the order the list shows them (each job once)."""
    seen: list[str] = []
    for key in re.findall(r'<tr id="job-\d+".*?href="/items/([^"?]+)\?from=', html, re.S):
        key = unquote(key)
        if key not in seen:
            seen.append(key)
    return seen


def all_pages(client, **params) -> list[str]:
    keys: list[str] = []
    page = 1
    while True:
        html = mgr(client).get("/board", params={**params, "page": page}).text
        keys += page_keys(html)
        if 'rel="next"' not in html:
            return keys
        page += 1


def objectids(app, keys):
    by = app.state.ctx.view().by_key
    return sorted(by[k].objectid for k in keys)


def csv_objectids(client, **params) -> list[int]:
    r = mgr(client).get("/board", params={**params, "format": "csv"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(r.text.lstrip("﻿"))))
    return sorted(int(row["objectid"]) for row in rows)


def xlsx_rows(client, **params):
    r = mgr(client).get("/board", params={**params, "format": "xlsx"})
    assert r.status_code == 200
    book = load_workbook(io.BytesIO(r.content))
    sheet = book["Jobs"]
    head = [c.value for c in sheet[1]]
    return [
        dict(zip(head, [c.value for c in row], strict=True)) for row in sheet.iter_rows(min_row=2)
    ], book


# ---- the comparison ----------------------------------------------------------------------------


def test_one_row_per_engineer_then_unassigned_and_each_job_counted_once(app, client):
    wl = api(client)
    ids = [r["id"] for r in wl["rows"]]
    assert ids[-1] == "unassigned"
    assert {ENGINEER, ENGINEER2, ENGINEER3} <= set(ids)
    view = app.state.ctx.view()
    open_jobs = [
        w for w in view.work_items if w.court in ("engineer", "vendor", "permitting", "authority")
    ]
    assert wl["open_total"] == len(open_jobs) == sum(r["open"] for r in wl["rows"])
    everyone = api(client, engineer="all")
    assert everyone["total"] == len({j["job_key"] for j in everyone["jobs"]}) == len(open_jobs)
    # categories are not additive: late and Priority One overlap, so only `open` is a total
    assert "total" not in wl and set(wl["metrics"]) == set(WORKLOAD_METRICS)
    for r in wl["rows"]:
        assert r["review"] + r["waiting"] == r["open"]
        assert sum(r["waiting_with"].values()) == r["waiting"]


def test_a_shared_market_job_has_one_owner_the_first_assignee(app, client):
    wl = {r["id"]: r for r in api(client)["rows"]}
    view = app.state.ctx.view()
    shared = [w for w in view.work_items if w.market == "MKTB1" and w.court == "engineer"]
    assert shared and all((w.assignees or w.watchers)[0] == ENGINEER2 for w in shared)
    assert wl[ENGINEER2]["review"] >= len(shared)
    got = {j["job_key"] for j in api(client, engineer=ENGINEER3, metric="open")["jobs"]}
    assert not {w.job_key for w in shared} & got  # engineer three is second in that market


def test_unassigned_permitting_is_counted_and_drills_down(app, client):
    row = next(r for r in api(client)["rows"] if r["id"] == "unassigned")
    assert row["waiting_with"]["permitting"] >= 1 and row["open"] >= 1
    jobs = api(client, engineer="unassigned", metric="waiting")["jobs"]
    view = app.state.ctx.view()
    assert any(view.by_key[j["job_key"]].court == "permitting" for j in jobs)
    assert len(jobs) == row["waiting"]
    assert all(
        not (view.by_key[j["job_key"]].assignees or view.by_key[j["job_key"]].watchers)
        for j in jobs
    )


def test_a_zero_work_engineer_still_has_a_row_and_a_list(team):  # noqa: F811
    c, cfg = team
    add_user(cfg, "idle.engineer@example.com", "Idle Engineer", ["engineer"])
    wl = as_user(c, MANAGER).get("/api/manager/workload").json()
    idle = next(r for r in wl["rows"] if r["id"] == "idle.engineer@example.com")
    assert idle["open"] == idle["review"] == idle["late"] == 0 and idle["oldest_review"] is None
    html = as_user(c, MANAGER).get("/board").text
    assert "Idle Engineer" in html and "Nothing to review right now" in html
    table = as_user(c, MANAGER).get("/board", params={"view": "comparison"}).text
    assert "Idle Engineer" in table and "None waiting" in table
    page = as_user(c, MANAGER).get("/board", params={"engineer": "idle.engineer@example.com"}).text
    assert "No jobs match this count" in page


# ---- every count opens exactly the counted jobs -------------------------------------------------


@pytest.mark.parametrize("filters", [{}, {"market": "MKTB1"}, {"court": "vendor", "late": "1"}])
def test_every_count_equals_the_list_the_csv_the_workbook_and_the_api(
    app, client, filters, monkeypatch
):
    monkeypatch.setattr(board_view, "LIST_SIZE", 7)  # force several pages
    api_filters = {k.replace("late", "late_only"): v for k, v in filters.items()}
    wl = api(client, **api_filters)
    for row in [*wl["rows"], {"id": "all", "name": "team", "open": wl["open_total"]}]:
        for metric in WORKLOAD_METRICS:
            if row["id"] == "all" and metric != "open":
                continue
            counted = row[metric]
            params = {**filters, "engineer": row["id"], "metric": metric}
            keys = all_pages(client, **params)
            assert len(keys) == counted == len(set(keys)), (row["id"], metric)
            assert sorted(keys) == sorted(
                j["job_key"]
                for j in api(client, **api_filters, engineer=row["id"], metric=metric)["jobs"]
            )
            assert csv_objectids(client, **params) == objectids(app, keys)
            xl, _ = xlsx_rows(client, **params)
            assert sorted(r["Job ID"] for r in xl) == sorted(keys)


def test_the_count_link_in_the_page_is_the_exact_list(app, client):
    html = mgr(client).get("/board", params={"market": "MKTB1"}).text
    links = re.findall(
        r'<a href="(/board\?[^"#]+)#jobs" aria-label="[^"\d]*?(\d+)([^"]*?) for ([^"]+)"', html
    )
    # the late chip's own words ("Late 5: 1 reviewing, 4 waiting") are its accessible name
    links += [
        (href, n, "", "")
        for href, n in re.findall(
            r'<li class="board-late"><a href="(/board\?[^"#]+)#jobs">.*?Late (\d+)', html
        )
    ]
    assert len(links) >= 3
    for href, n, _label, _who in links:
        q = {k: v[0] for k, v in parse_qs(urlparse(href.replace("&amp;", "&")).query).items()}
        assert q["market"] == "MKTB1"  # filters ride along on every count
        assert len(all_pages(client, **q)) == int(n)


def test_more_jobs_than_the_display_cap_all_reach_the_downloads(app, client):
    # 91 open jobs: the list holds 50 a page but CSV and workbook hold all of them
    params = {"engineer": "all"}
    first = page_keys(mgr(client).get("/board", params=params).text)
    assert len(first) == 50
    assert len(csv_objectids(client, **params)) == api(client)["open_total"] > 50
    rows, _ = xlsx_rows(client, **params)
    assert len(rows) == api(client)["open_total"]
    assert len(all_pages(client, **params)) == len(rows)


def test_a_late_priority_job_is_in_both_lists_but_the_open_total_does_not_move(app, client):
    late = api(client, engineer="all", metric="late")["jobs"]
    key = late[0]["job_key"]
    before = api(client)
    r = post(
        client,
        MANAGER,
        f"/items/{enc(key)}/priority",
        {"state": "on", "reason": "Customer call"},
        key=key,
    )
    assert r.status_code == 303
    after = api(client)
    assert after["open_total"] == before["open_total"]
    assert key in {j["job_key"] for j in api(client, engineer="all", metric="late")["jobs"]}
    prio = api(client, engineer="all", metric="priority")
    assert [j["job_key"] for j in prio["jobs"]] == [key]
    owner = next(r for r in after["rows"] if r["priority"])
    assert owner["priority"] == 1 and owner["late"] >= 1
    rows, _ = xlsx_rows(client, engineer="all", metric="priority")
    assert rows[0]["Priority One"] == "Yes" and rows[0]["Priority reason"] == "Customer call"
    assert rows[0]["Late"] == "Yes" and rows[0]["Priority set by"]
    # Priority One sorts first in every list
    first = page_keys(mgr(client).get("/board", params={"engineer": "all"}).text)[0]
    assert first == key


def test_the_workbook_says_what_it_holds(client):
    _, book = xlsx_rows(client, engineer=ENGINEER, metric="late", market="MKTA1")
    text = book["Scope"]["A2"].value
    assert "late jobs for Engineer One" in text and "market MKTA1" in text


def test_search_narrows_counts_and_lists_together(app, client):
    town = next(w.municipality for w in app.state.ctx.view().work_items if w.municipality)
    wl = api(client, q=town)
    assert 0 < wl["open_total"] < api(client)["open_total"]
    keys = all_pages(client, engineer="all", q=town)
    assert len(keys) == wl["open_total"]
    assert 'name="q" value="%s"' % town in mgr(client).get("/board", params={"q": town}).text


# ---- carrying the filters ------------------------------------------------------------------------


def test_filters_are_carried_through_job_links_pager_and_back(app, client, monkeypatch):
    monkeypatch.setattr(board_view, "LIST_SIZE", 5)
    params = {
        "engineer": ENGINEER,
        "metric": "late",
        "court": "engineer",
        "market": "MKTA1",
        "late": "1",
    }
    html = mgr(client).get("/board", params=params).text
    key = page_keys(html)[0]
    href = re.search(rf'href="(/items/{re.escape(quote(key, safe=""))}\?from=[^"]+)"', html).group(
        1
    )
    back = unquote(href.split("from=")[1].replace("&amp;", "&"))
    q = parse_qs(urlparse(back).query)
    assert urlparse(back).path == "/board"
    assert {k: v[0] for k, v in q.items()} == params
    item = mgr(client).get(href.replace("&amp;", "&")).text
    assert 'href="/board?' in item and "the workload board" in item
    if 'rel="next"' in html:
        nxt = re.search(r'href="(\?[^"]+)" rel="next"', html).group(1).replace("&amp;", "&")
        nq = {k: v[0] for k, v in parse_qs(nxt[1:]).items()}
        assert nq == {**params, "page": "2"}


def test_back_links_accept_only_the_board_path(client):
    key = api(client, engineer="all")["jobs"][0]["job_key"]
    for bad in ("//evil.example/board", "https://evil.example/board?x=1", "/boards?x=1"):
        html = mgr(client).get(f"/items/{enc(key)}", params={"from": bad}).text
        assert "evil.example" not in html


def test_the_item_page_steps_through_the_board_list(client):
    keys = all_pages(client, engineer=ENGINEER)
    back = "/board?" + urlencode({"engineer": ENGINEER})
    html = mgr(client).get(f"/items/{enc(keys[1])}", params={"from": back}).text
    assert f"Job 2 of {len(keys)}" in html


# ---- assign or transfer from the board -----------------------------------------------------------


def csrf(client, **params):
    html = mgr(client).get("/board", params=params).text
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def test_assigning_an_unassigned_job_needs_no_reason_and_returns_to_the_filtered_board(app, client):
    key = api(client, engineer="unassigned", metric="open")["jobs"][0]["job_key"]
    back = "/board?engineer=unassigned&market=" + app.state.ctx.view().by_key[key].market
    page = (
        mgr(client)
        .get(
            "/board",
            params={
                "engineer": "unassigned",
                "assign": key,
                "market": app.state.ctx.view().by_key[key].market,
            },
        )
        .text
    )
    assert "Current owner" in page and "Unassigned" in page and "Not chosen yet" in page
    review = (
        mgr(client)
        .get(
            "/board",
            params={
                "engineer": "unassigned",
                "assign": key,
                "to": ENGINEER3,
                "market": app.state.ctx.view().by_key[key].market,
            },
        )
        .text
    )
    assert (
        "Proposed owner" in review
        and "Engineer Three" in review
        and "Assign to Engineer Three" in review
    )
    r = mgr(client).post(
        "/board/assign",
        data={"csrf": csrf(client), "job_key": key, "person": ENGINEER3, "back": back},
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"] == back
    got = {j["job_key"] for j in api(client, engineer=ENGINEER3, metric="open")["jobs"]}
    assert key in got
    assert key not in {j["job_key"] for j in api(client, engineer="unassigned")["jobs"]}


def test_transferring_needs_a_reason_and_a_direct_assignment_changes_the_owner_everywhere(
    app, client
):
    shared = next(
        j
        for j in api(client, engineer=ENGINEER2, metric="review")["jobs"]
        if j["job_key"].startswith("MKTB1")
    )["job_key"]
    back = "/board?" + urlencode({"engineer": ENGINEER2, "metric": "review", "market": "MKTB1"})
    token = csrf(client)
    r = mgr(client).post(
        "/board/assign", data={"csrf": token, "job_key": shared, "person": ENGINEER3, "back": back}
    )
    assert r.status_code == 400
    assert (
        "reason" in r.text.lower()
        and "Current owner" in r.text
        and "Engineer Two" in r.text
        and "Engineer Three" in r.text
    )
    assert shared in {
        j["job_key"] for j in api(client, engineer=ENGINEER2)["jobs"]
    }  # nothing changed
    r = mgr(client).post(
        "/board/assign",
        data={
            "csrf": token,
            "job_key": shared,
            "person": ENGINEER3,
            "reason_code": "other",
            "reason_text": "Covering a deadline",
            "back": back,
        },
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"] == back
    moved = {j["job_key"] for j in api(client, engineer=ENGINEER3)["jobs"]}
    assert shared in moved and shared not in {
        j["job_key"] for j in api(client, engineer=ENGINEER2)["jobs"]
    }
    for owner in (ENGINEER2, ENGINEER3):
        params = {"engineer": owner, "metric": "open"}
        keys = all_pages(client, **params)
        assert sorted(keys) == sorted(j["job_key"] for j in api(client, **params)["jobs"])
        assert csv_objectids(client, **params) == objectids(app, keys)
    # an outside address is ignored, never followed
    r = mgr(client).post(
        "/board/assign",
        data={
            "csrf": token,
            "job_key": shared,
            "person": ENGINEER2,
            "reason_code": "other",
            "reason_text": "Back",
            "back": "https://evil.example/",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"] == "/board"


def test_the_assign_form_needs_the_csrf_token_and_a_real_engineer(client):
    key = api(client, engineer="all")["jobs"][0]["job_key"]
    r = mgr(client).post(
        "/board/assign", data={"job_key": key, "person": ENGINEER3, "back": "/board"}
    )
    assert r.status_code in (400, 403)
    r = mgr(client).post(
        "/board/assign",
        data={
            "csrf": csrf(client),
            "job_key": key,
            "person": PERMITTING,
            "reason_code": "other",
            "reason_text": "x",
            "back": "/board",
        },
    )
    assert r.status_code == 400 and "role" in r.text


# ---- access, URLs and the menu ---------------------------------------------------------------------


def test_only_managers_and_admins_reach_the_workload_everywhere(client):
    for uid in (ENGINEER, PERMITTING):
        c = as_user(client, uid)
        for url in ("/board", "/board?format=csv", "/board?format=xlsx", "/api/manager/workload"):
            assert c.get(url).status_code == 403, (uid, url)
        assert c.post("/board/assign", data={"job_key": "x", "csrf": "x"}).status_code == 403
    assert as_user(client, "admin.one@example.com").get("/board").status_code == 200


def test_old_board_addresses_still_work_and_columns_stay_available(client):
    for qs in ("?court=vendor&late=1", "?market=MKTA1", "?priority=1", ""):
        assert mgr(client).get("/board" + qs).status_code == 200
    cols = mgr(client).get("/board", params={"view": "columns", "court": "vendor"}).text
    assert 'class="board-col lane' in cols and "Reviewing now" in cols
    assert 'aria-current="page">Board' in cols
    comparison = mgr(client).get("/board", params={"view": "comparison"}).text
    assert 'aria-current="page">Table' in comparison
    assert 'aria-current="page">Board' in mgr(client).get("/board").text
    assert mgr(client).get("/api/manager/board").status_code == 200


def test_column_links_open_the_same_exact_lists(app, client):
    html = mgr(client).get("/board", params={"market": "MKTA1"}).text
    href = (
        re.search(r'<h2 id="lane-h-1"><a href="(/board\?[^"#]+)#jobs"', html)
        .group(1)
        .replace("&amp;", "&")
    )
    q = {k: v[0] for k, v in parse_qs(urlparse(href).query).items()}
    assert q["market"] == "MKTA1" and q["engineer"]
    cols = {
        c["id"]: c
        for c in mgr(client).get("/api/manager/board", params={"market": "MKTA1"}).json()["columns"]
    }
    assert len(all_pages(client, **q)) == cols[q["engineer"]]["total"]


def test_team_menu_groups_four_destinations_with_one_active(client):
    for path, label in (
        ("/manager", "Overview"),
        ("/board", "Workload"),
        ("/todo", "To-do"),
        ("/manager/completed", "Completed Work"),
    ):
        html = mgr(client).get(path).text
        nav = html.split('aria-label="Main"')[1].split("</nav>")[0]
        group = nav.split('<span class="nav-label">Team</span>')[1].split("</div>")[0]
        for name in ("Overview", "Workload", "To-do", "Completed Work"):
            assert group.count(name) == 1
        assert nav.count('aria-current="page"') == 1
        active = re.search(r'<a href="([^"]+)" aria-current="page">', nav).group(1)
        assert active == path and label in group
        assert 'class="tabs"' not in html.split("</nav>")[1].split("<h1>")[1] or path != "/manager"


# ---- board v2: transfer and Priority One stay on the board ------------------------------------


def test_lanes_have_a_jump_bar_a_legend_and_an_inline_transfer_form(client):
    html = mgr(client).get("/board").text
    assert 'class="lane-jump"' in html and 'href="#lane-1"' in html
    assert 'class="board-legend"' in html and "Who has it" in html and "Whose move" not in html
    assert 'action="/board/assign"' in html and 'name="inline"' in html


def test_inline_transfer_returns_to_the_same_board_lane_with_a_confirmation(app, client):
    row = next(j for j in api(client, engineer=ENGINEER2, metric="review")["jobs"])
    key = row["job_key"]
    back = "/board?" + urlencode({"lane": ENGINEER2})
    token = csrf(client)
    r = mgr(client).post(
        "/board/assign",
        data={
            "csrf": token,
            "job_key": key,
            "person": ENGINEER3,
            "back": back,
            "anchor": "lane-2",
            "inline": "1",
            "reason_code": "other",
            "reason_text": "Balance the load",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"] == back + "#lane-2"
    page = mgr(client).get(back).text
    assert f"Moved {key}" in page and "Engineer Three" in page and 'role="status"' in page
    assert "Moved " not in mgr(client).get(back).text  # shown once


def test_inline_transfer_without_a_reason_stays_on_the_board_and_says_why(client):
    key = api(client, engineer=ENGINEER2, metric="review")["jobs"][0]["job_key"]
    r = mgr(client).post(
        "/board/assign",
        data={
            "csrf": csrf(client),
            "job_key": key,
            "person": ENGINEER3,
            "back": "/board",
            "inline": "1",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"] == "/board"
    assert "Not moved" in mgr(client).get("/board").text


def test_priority_one_from_the_card_confirms_and_shows_the_reason(client):
    key = api(client, engineer=ENGINEER2, metric="review")["jobs"][0]["job_key"]
    r = mgr(client).post(
        f"/items/{quote(key, safe='')}/priority",
        data={
            "csrf": csrf(client),
            "state": "on",
            "reason": "Client escalation",
            "back": "/board",
            "anchor": "lane-2",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"] == "/board#lane-2"
    page = mgr(client).get("/board").text
    assert f"Priority One set on {key}" in page and "Why: Client escalation" in page


def test_late_counts_agree_on_overview_board_api_and_list(client, app):
    """One meaning of Late per engineer: every open job of theirs past due, split into
    reviewing (with them) and waiting on others. Overview, board lanes, API and list agree."""
    summary = mgr(client).get("/api/manager/summary").json()["engineers"]
    wl = {r["id"]: r for r in api(client)["rows"]}
    lanes = {
        lane["id"]: lane
        for lane in board_view.board_lanes(
            app.state.ctx.view(), app.state.ctx.cfg, board_view.BoardFilters()
        )["lanes"]
    }
    html = mgr(client).get("/manager").text
    for e in summary:
        row = wl[e["user_id"]]
        assert e["stale"] == row["late"] == lanes[e["user_id"]]["late"]
        assert e["late_reviewing"] == row["late_reviewing"]
        assert e["late_waiting"] == row["late_waiting"]
        assert row["late"] == row["late_reviewing"] + row["late_waiting"]
        listed = all_pages(client, engineer=e["user_id"], metric="late")
        assert len(listed) == e["stale"]
        if e["stale"]:
            assert f"{e['late_reviewing']} reviewing, {e['late_waiting']} waiting on others" in html


def test_overview_late_tiles_open_exactly_the_jobs_they_count(client):
    s = mgr(client).get("/api/manager/summary").json()
    a = s["attention"]
    rows = api(client)["rows"]
    assert a["late_engineer"] == sum(r["late_reviewing"] for r in rows)
    html = mgr(client).get("/manager").text
    for court, key in (("engineer", "late_engineer"), ("vendor", "late_vendor")):
        assert f"/board?engineer=all&amp;metric=late&amp;court={court}" in html
        assert len(all_pages(client, engineer="all", metric="late", court=court)) == a[key]
    assert html.count('class="attn-hint"') >= 4


def test_work_items_carry_business_days_waited_for_the_board(client, app):
    from cadence.rules.aging import business_days_between

    today = app.state.ctx.clock.today()
    holidays = app.state.ctx.cfg.rules.holidays
    seen = 0
    for w in app.state.ctx.view().work_items:
        if w.age_from is None:
            assert w.waited_business_days is None
            continue
        assert w.waited_business_days == business_days_between(w.age_from, today, holidays)
        seen += 1
    assert seen
