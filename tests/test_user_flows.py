"""Bugs found by using the app like a hostile, impatient user (scripts/brute_force.py).
Each test is a regression for something that really went wrong."""

import json
import re
import shutil
import time

import pytest
from fastapi.testclient import TestClient

from cadence.core.clock import FixedClock
from cadence.core.vocab import DUPLICATE_OBJECTID, EXCEPTION_CODES
from cadence.ingest.base import RawBatch
from cadence.normalize.normalizer import normalize
from cadence.services import ConfigProvider
from cadence.store.importer import import_file
from cadence.web.app import create_app
from tests.conftest import ADMIN, ENGINEER, ENGINEER2, MANAGER, NOW, ROOT, SMALL, as_user
from tests.test_normalizer import _row


def page(client, uid, url, **kw):
    return as_user(client, uid).get(url, **kw)


# ---- an export that repeats an object ID must still import ---------------------------------


def test_repeated_objectid_keeps_the_newest_row_and_reports_the_rest():
    older = _row(objectid=5, status="Engineering Received", last_edited_date="01/01/2026")
    newer = _row(objectid=5, status="Engineering Approved", last_edited_date="02/01/2026")
    res = normalize(RawBatch([older, newer], "f.json", "x" * 64, NOW), FixedClock(NOW))
    assert [r.status for r in res.records] == ["Engineering Approved"]
    assert [i.code for i in res.issues] == [DUPLICATE_OBJECTID]
    # order in the file must not matter
    res2 = normalize(RawBatch([newer, older], "f.json", "x" * 64, NOW), FixedClock(NOW))
    assert [r.status for r in res2.records] == ["Engineering Approved"]


def test_a_file_with_repeated_objectids_imports_instead_of_failing(sessions, clock, tmp_path):
    rows = json.loads(SMALL.read_text())
    rows[9]["objectid"] = rows[10]["objectid"]
    p = tmp_path / "engineering_editor-11-24-2026_09_00_00.json"
    p.write_text(json.dumps(rows))
    out = import_file(p, sessions, clock)
    assert out.status == "ok", out.message
    assert out.counts["issues"] >= 1


def test_the_new_code_is_documented_in_the_exception_vocabulary():
    from cadence.core.vocab import EXCEPTION_HELP

    assert DUPLICATE_OBJECTID in EXCEPTION_CODES and DUPLICATE_OBJECTID in EXCEPTION_HELP
    assert set(EXCEPTION_CODES) == set(EXCEPTION_HELP)


# ---- a typo in the settings must not take the app down -------------------------------------


@pytest.fixture
def live_config(tmp_path, settings, clock, loaded):
    cfg = tmp_path / "config"
    shutil.copytree(ROOT / "config", cfg)
    s = settings.model_copy(update={"config_dir": cfg})
    with TestClient(create_app(s, clock)) as c:
        yield c, cfg


def test_bad_config_edit_keeps_the_last_working_settings(live_config):
    c, cfg = live_config
    assert as_user(c, ENGINEER2).get("/").status_code == 200
    rules = cfg / "rules.yaml"
    time.sleep(0.01)
    rules.write_text(rules.read_text().replace("court: engineer", "court: nobody", 1))
    for url in ("/", "/api/queue", "/health"):
        assert as_user(c, ENGINEER2).get(url).status_code == 200, url
    assert c.get("/health").json()["config_ok"] is False
    # only admins are told what is wrong
    assert "settings files have a problem" in as_user(c, ADMIN).get("/manager").text
    assert "R04" in as_user(c, ADMIN).get("/manager").text
    assert "settings files have a problem" not in as_user(c, ENGINEER2).get("/").text


def test_config_recovers_when_the_typo_is_fixed(live_config):
    c, cfg = live_config
    rules = cfg / "rules.yaml"
    good = rules.read_text()
    time.sleep(0.01)
    rules.write_text(good.replace("court: engineer", "court: nobody", 1))
    assert c.get("/health").json()["config_ok"] is False
    time.sleep(0.01)
    rules.write_text(good)
    assert as_user(c, ENGINEER2).get("/").status_code == 200
    assert c.get("/health").json()["config_ok"] is True
    assert "settings files have a problem" not in as_user(c, ADMIN).get("/manager").text


def test_a_broken_config_at_startup_still_fails_fast(tmp_path):
    from cadence.rules.config import ConfigError

    bad = tmp_path / "c"
    shutil.copytree(ROOT / "config", bad)
    (bad / "users.yaml").write_text("users: [unclosed")
    with pytest.raises(ConfigError):
        ConfigProvider(bad).get()


# ---- people editing the address bar or submitting odd forms get a sentence, not JSON --------


@pytest.mark.parametrize(
    "url", ["/?page=abc", "/?page=-9", "/?page=", "/lessons?page=zz", "/exceptions?page=1.5"]
)
def test_bad_page_numbers_are_ignored(client, url):
    r = page(client, MANAGER, url)
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]


def test_unknown_tag_and_lesson_id_show_a_readable_page(client):
    html = page(client, MANAGER, "/lessons").text
    tok = re.search(r'name="csrf" value="([^"]+)"', html).group(1)
    lid = re.search(r"/lessons/(\d+)/tag", html).group(1)
    bad = as_user(client, MANAGER).post(
        f"/lessons/{lid}/tag", data={"csrf": tok, "reason_tag": "Nonsense"}
    )
    assert (
        bad.status_code == 400
        and "text/html" in bad.headers["content-type"]
        and "Unknown tag" in bad.text
    )
    weird = as_user(client, MANAGER).post("/lessons/abc/tag", data={"csrf": tok, "reason_tag": ""})
    assert weird.status_code == 400 and "text/html" in weird.headers["content-type"]
    assert "cannot use" in weird.text


def test_blank_sign_in_goes_back_to_the_login_page(settings, clock, loaded):
    s = settings.model_copy(update={"env": "dev", "auth_mode": "dev"})
    with TestClient(create_app(s, clock)) as c:
        tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/login").text).group(1)
        r = c.post("/login", data={"csrf": tok, "user_id": ""}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/login"


def test_api_errors_stay_json(client):
    r = page(client, MANAGER, "/api/queue?tab=nope")
    assert r.status_code == 422 and r.headers["content-type"].startswith("application/json")
    assert page(client, MANAGER, "/api/items/NOPE.A1.001.0001.A").json()["detail"]


def test_wrong_market_says_so(client):
    other = (
        as_user(client, MANAGER)
        .get("/api/queue?market=MKTB1&court=authority")
        .json()["items"][0]["job_key"]
    )
    from urllib.parse import quote

    r = page(client, ENGINEER, f"/items/{quote(other, safe='')}")
    assert r.status_code == 403 and "market you are not assigned to" in r.text
    assert "role does not include" not in r.text
    assert page(client, ENGINEER, f"/api/items/{quote(other, safe='')}").json()["detail"]


# ---- search text is text, not a pattern ----------------------------------------------------


def test_lesson_search_treats_percent_and_underscore_literally(client):
    everything = page(client, MANAGER, "/lessons").text
    total = int(re.search(r"(\d+) candidates?\.", everything).group(1))
    for q in ("%", "_", "%%", "\\"):
        html = page(client, MANAGER, f"/lessons?q={q if q != chr(92) else '%5C'}").text
        m = re.search(r"(\d+) candidates?\.", html)
        assert (int(m.group(1)) if m else 0) < total, q  # a wildcard would have matched everything


# =============================================================================================
# Workflows: what an engineer and a manager actually do all day
# =============================================================================================
import csv  # noqa: E402
import io  # noqa: E402
from urllib.parse import quote  # noqa: E402

from tests.conftest import ENGINEER3, PERMITTING  # noqa: E402


def enc(key):
    return quote(key, safe="")


def api(client, uid, url):
    return as_user(client, uid).get(url).json()


def keys(client, uid, qs=""):
    return [i["job_key"] for i in api(client, uid, f"/api/queue?{qs}")["items"]]


def hrefs(html, rel):
    m = re.search(rf'<a class="btn btn-sm" rel="{rel}" href="([^"]+)"', html)
    return m.group(1).replace("&amp;", "&") if m else None


# ---- Back keeps your place ------------------------------------------------------------------


def test_back_returns_to_the_same_tab_filters_and_page(client):
    key = keys(client, ENGINEER2, "tab=waiting&stale=hide")[0]
    html = (
        as_user(client, ENGINEER2)
        .get(
            f"/items/{enc(key)}",
            headers={"referer": "http://testserver/?tab=waiting&stale=hide&page=1"},
        )
        .text
    )
    assert (
        'href="/?tab=waiting&amp;stale=hide&amp;page=1#row-' in html and "Back to results" in html
    )


@pytest.mark.parametrize(
    "ref,expect",
    [
        ("http://evil.example/?tab=waiting", 'href="/"'),
        ("//evil.example/", 'href="/"'),
        ("http://testserver/admin/imports", 'href="/"'),
        ("not a url at all", 'href="/"'),
        ("", 'href="/"'),
        ("http://testserver/manager", 'href="/manager"'),
        ("http://testserver/exceptions?code=BAD_DATE", 'href="/exceptions?code=BAD_DATE"'),
    ],
)
def test_back_link_only_ever_points_inside_the_app(client, ref, expect):
    key = keys(client, MANAGER, "court=engineer")[0]
    html = as_user(client, MANAGER).get(f"/items/{enc(key)}", headers={"referer": ref}).text
    # a link to the list also names the row to return to (#row-N)
    assert f'<p class="crumb"><a {expect[:-1]}' in html
    assert re.search(r'<p class="crumb"><a href="[^"#]*(#row-\d+)?" class="back-results"', html)


def test_from_parameter_is_validated_too(client):
    key = keys(client, MANAGER, "court=engineer")[0]
    for bad in ("//evil.example", "https://evil.example/", "/admin/imports", "javascript:alert(1)"):
        html = as_user(client, MANAGER).get(f"/items/{enc(key)}?from={quote(bad, safe='')}").text
        assert re.search(
            r'<p class="crumb"><a href="/(#row-\d+)?" class="back-results">', html
        ), bad


# ---- Previous and next walk the list you came from -------------------------------------------


def test_previous_and_next_follow_the_list_in_order(client):
    order = keys(client, ENGINEER2, "tab=actions")
    assert len(order) >= 3
    mid = order[1]
    html = (
        as_user(client, ENGINEER2)
        .get(f"/items/{enc(mid)}", headers={"referer": "http://testserver/"})
        .text
    )
    assert f"Job 2 of {len(order)}" in html
    assert hrefs(html, "prev").startswith(f"/items/{enc(order[0])}?from=")
    assert hrefs(html, "next").startswith(f"/items/{enc(order[2])}?from=")


def test_first_and_last_jobs_have_no_dead_links(client):
    order = keys(client, ENGINEER2, "tab=actions")
    first = (
        as_user(client, ENGINEER2)
        .get(f"/items/{enc(order[0])}", headers={"referer": "http://testserver/"})
        .text
    )
    last = (
        as_user(client, ENGINEER2)
        .get(f"/items/{enc(order[-1])}", headers={"referer": "http://testserver/"})
        .text
    )
    assert hrefs(first, "prev") is None and "is-disabled" in first and hrefs(first, "next")
    assert hrefs(last, "next") is None and hrefs(last, "prev")


def test_stepping_stays_inside_a_filtered_list(client):
    stale = keys(client, ENGINEER2, "tab=actions&stale=only")
    if len(stale) < 2:
        pytest.skip("demo data has fewer than two stale items")
    html = (
        as_user(client, ENGINEER2)
        .get(
            f"/items/{enc(stale[0])}",
            headers={"referer": "http://testserver/?tab=actions&stale=only"},
        )
        .text
    )
    assert f"Job 1 of {len(stale)}" in html
    # following Next keeps the same context through the from parameter
    nxt = hrefs(html, "next")
    html2 = as_user(client, ENGINEER2).get(nxt).text
    assert f"Job 2 of {len(stale)}" in html2 and "stale=only" in html2


def test_no_stepper_when_the_job_is_not_in_the_list(client):
    done = keys(client, MANAGER, "court=done")[0]
    html = (
        as_user(client, MANAGER)
        .get(f"/items/{enc(done)}", headers={"referer": "http://testserver/"})
        .text
    )
    assert "Move through this list" not in html and "Where it is on the route" in html


# ---- Find a job -------------------------------------------------------------------------------


def test_find_box_is_in_the_header_everywhere_except_the_find_page(client):
    for url in ("/", "/manager", "/exceptions", "/lessons", "/admin/imports"):
        html = page(client, ADMIN, url).text
        assert 'id="find-q"' in html and 'aria-label="Jobs"' in html, url
    assert 'id="find-q"' not in page(client, ADMIN, "/find").text


@pytest.mark.parametrize(
    "variant", ["{id}", "{id_lower}", "  {id}  ", "{id}.", "({id})", "{id_dashes}", "{id_spaces}"]
)
def test_pasted_ids_find_the_job_however_they_were_copied(client, variant):
    key = [k for k in keys(client, ENGINEER2, "tab=actions") if "#" not in k][0]
    q = variant.format(
        id=key,
        id_lower=key.lower(),
        id_dashes=key.replace(".", "-"),
        id_spaces=key.replace(".", " "),
    )
    r = as_user(client, ENGINEER2).get(f"/find?q={quote(q, safe='')}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/items/{enc(key)}", q


def test_find_reaches_finished_and_on_hold_jobs_that_are_in_no_list(client):
    for court in ("done", "on_hold"):
        key = [k for k in keys(client, MANAGER, f"court={court}") if "#" not in k][0]
        assert key not in keys(client, MANAGER, "tab=actions") + keys(
            client, MANAGER, "tab=waiting"
        )
        r = as_user(client, MANAGER).get(f"/find?q={quote(key, safe='')}", follow_redirects=False)
        assert r.status_code == 303, court


def test_a_plain_id_for_a_duplicated_job_lists_both_rows(client):
    dup = [i for i in api(client, MANAGER, "/api/queue?court=any")["items"] if "#" in i["job_key"]]
    plain = dup[0]["job_key"].split("#")[0]
    html = as_user(client, MANAGER).get(f"/find?q={quote(plain, safe='')}").text
    assert html.count('class="jid" href="/items/') == 2 and "more than one live row" in html
    via_item = as_user(client, MANAGER).get(f"/items/{enc(plain)}")  # redirects to the same list
    assert via_item.status_code == 200 and "more than one live row" in via_item.text


def test_find_by_town_vendor_and_permit_number(client):
    items = api(client, MANAGER, "/api/queue?court=any")["items"]
    town = next(i["municipality"] for i in items if i["municipality"])
    vendor = next(i["vendor"] for i in items if i["vendor"])
    permit = next((i["permit_number"] for i in items if i["permit_number"]), None)
    for text in filter(None, (town, vendor, permit)):
        r = as_user(client, MANAGER).get(f"/find?q={quote(text, safe='')}", follow_redirects=False)
        assert r.status_code in (200, 303), text
        if r.status_code == 200:
            assert 'class="jid" href="/items/' in r.text, text


def test_find_only_returns_jobs_you_may_see(client):
    other = next(
        i
        for i in api(client, MANAGER, "/api/queue?court=any&market=MKTB1")["items"]
        if "#" not in i["job_key"]
    )
    r = as_user(client, ENGINEER).get(
        f"/find?q={quote(other['job_key'], safe='')}", follow_redirects=False
    )
    assert (
        r.status_code == 200
        and "No job matches" in r.text
        and other["job_key"] not in text_of_ids(r.text)
    )
    assert (
        as_user(client, ENGINEER2)
        .get(f"/find?q={quote(other['job_key'], safe='')}", follow_redirects=False)
        .status_code
        == 303
    )


def text_of_ids(html):
    return re.sub(r"<[^>]+>", "", " ".join(re.findall(r'<a class="jid"[^>]*>.*?</a>', html, re.S)))


def test_find_states_and_escaping(client):
    assert "Start with a job ID" in page(client, ENGINEER, "/find").text
    html = as_user(client, ENGINEER).get("/find", params={"q": "<script>alert(1)</script>"}).text
    assert "<script>alert(1)" not in html and "&lt;script&gt;" in html
    assert page(client, ENGINEER, "/find?q=" + "a" * 5000).status_code == 200


def test_the_list_search_matches_town_and_vendor_too(client):
    item = next(i for i in api(client, ENGINEER2, "/api/queue")["items"] if i["municipality"])
    for text in (item["municipality"], item["vendor"], item["job_key"][3:12].lower()):
        got = keys(client, ENGINEER2, f"q={quote(text, safe='')}")
        assert item["job_key"] in got, text


# ---- Manager: drill into one engineer, vendors, stale ------------------------------------------


def test_manager_can_filter_to_one_engineer_and_engineers_cannot(client):
    mine = set(keys(client, ENGINEER2))
    everyone = set(keys(client, MANAGER, "court=engineer"))
    one = set(keys(client, MANAGER, f"tab=actions&engineer={ENGINEER2}"))
    assert one == mine and one < everyone
    # an engineer asking for someone else's list still gets only their own
    assert set(keys(client, ENGINEER2, f"engineer={ENGINEER}")) == mine


def test_engineer_filter_has_a_name_heading_and_old_address_redirects(client):
    html = page(client, MANAGER, f"/?engineer={quote(ENGINEER2, safe='')}").text
    assert "<h1>Engineer Two</h1>" in html and "need Engineer Two" in html
    r = as_user(client, MANAGER).get(
        f"/manager/engineer/{quote(ENGINEER2, safe='')}", follow_redirects=False
    )
    assert r.status_code == 303 and r.headers["location"].startswith("/?engineer=")
    assert as_user(client, MANAGER).get("/manager/engineer/nobody@example.com").status_code == 404


def test_team_page_numbers_are_links_that_match_what_they_open(client):
    html = page(client, MANAGER, "/manager").text
    summary = api(client, MANAGER, "/api/manager/summary")
    for e in summary["engineers"]:
        assert (
            f"/?engineer={quote(e['user_id'], safe='').replace('%40', '%40')}"
            in html.replace("&amp;", "&")
            or e["actions"] == 0
        )
        assert len(keys(client, MANAGER, f"tab=actions&engineer={e['user_id']}")) == e["actions"]
        assert len(keys(client, MANAGER, f"tab=waiting&engineer={e['user_id']}")) == e["waiting"]
        stale = keys(client, MANAGER, f"tab=actions&engineer={e['user_id']}&stale=only")
        assert len(stale) >= e["late_reviewing"]


def test_court_any_lists_all_active_work(client):
    any_keys = set(keys(client, MANAGER, "court=any"))
    parts = set()
    for c in ("engineer", "vendor", "permitting", "authority", "on_hold", "needs_look"):
        parts |= set(keys(client, MANAGER, f"court={c}"))
    assert any_keys == parts and not set(keys(client, MANAGER, "court=done")) & any_keys


def test_vendors_holding_work_adds_up(client):
    s = api(client, MANAGER, "/api/manager/summary")
    assert s["vendors"], "demo data has vendors with work"
    vendor_items = api(client, MANAGER, "/api/queue?court=vendor")["items"]
    all_rows = {v["vendor"]: v for v in s["vendors"]}
    for name, row in all_rows.items():
        mine = [i for i in vendor_items if (i["vendor"] or "No vendor") == name]
        assert row["count"] == len(mine) and row["stale"] == sum(
            1 for i in mine if i["is_stale"]
        ), name
        listed = keys(client, MANAGER, f"court=vendor&vendor={quote(name, safe='')}")
        if name != "No vendor":
            assert len(listed) == row["count"]
    stales = [v["stale"] for v in s["vendors"]]
    assert stales == sorted(stales, reverse=True)
    assert "Vendors holding work" in page(client, MANAGER, "/manager").text
    assert "Vendors holding work" not in page(client, ENGINEER, "/api/me").text


# ---- Export ----------------------------------------------------------------------------------------


def read_csv(resp):
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/csv")
    text = resp.content.decode("utf-8")
    assert text.startswith("\ufeff")
    return list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))


def test_csv_matches_the_list_row_for_row(client):
    for qs in (
        "tab=actions",
        "tab=waiting&stale=hide",
        "court=vendor&stale=only",
        "court=any&stage=authority",
    ):
        rows = read_csv(as_user(client, MANAGER).get(f"/export/queue.csv?{qs}"))
        assert rows[0][:5] == [
            "objectid",
            "permitname",
            "status",
            "permitstatus",
            "engineering_vendor",
        ]
        assert [(int(r[0]), r[1]) for r in rows[1:]] == [
            (w["objectid"], w["job_id"]) for w in api(client, MANAGER, f"/api/queue?{qs}")["items"]
        ], qs
        assert all(len(r) == len(rows[0]) for r in rows)


def test_csv_respects_markets_and_roles(client):
    rows = read_csv(as_user(client, ENGINEER).get("/export/queue.csv?tab=actions"))
    market = rows[0].index("market")
    assert rows[1:] and {r[market] for r in rows[1:]} == {"MKTA1"}
    assert [(int(r[0]), r[1]) for r in rows[1:]] == [
        (w["objectid"], w["job_id"])
        for w in api(client, ENGINEER, "/api/queue?tab=actions")["items"]
    ]
    assert (
        as_user(client, ENGINEER).get("/export/queue.csv?market=MKTB1").content.decode().count("\n")
        <= 2
    )


def test_csv_needs_sign_in_and_names_the_file_by_date(client):
    assert client.get("/export/queue.csv", follow_redirects=False).status_code in (303, 401)
    r = as_user(client, MANAGER).get("/export/queue.csv?court=vendor")
    assert r.headers["content-disposition"].startswith(
        'attachment; filename="engineering_editor-11-24-2026_'
    )


def test_csv_cells_cannot_run_as_formulas():
    from cadence.web.reporting import safe_cell

    for bad in ("=1+1", "+cmd", "-2+3", "@SUM(A1)", "\tx", "\rx"):
        assert safe_cell(bad).startswith("'"), bad
    assert safe_cell("Vendor A") == "Vendor A" and safe_cell(None) == "" and safe_cell(7) == "7"


def test_a_hostile_vendor_name_is_neutralized_in_the_export(settings, clock, sessions, tmp_path):
    rows = json.loads(SMALL.read_text())
    target = next(
        r for r in rows if r["status"] == "Engineering Received" and r["market"] == "MKTA1"
    )
    target["engineering_vendor"] = '=HYPERLINK("http://evil.example","x")'
    p = tmp_path / "engineering_editor-11-24-2026_08_00_00.json"
    p.write_text(json.dumps(rows))
    assert import_file(p, sessions, clock).status == "ok"
    with TestClient(create_app(settings, clock)) as c:
        text = as_user(c, MANAGER).get("/export/queue.csv?court=engineer").content.decode()
        assert "'=HYPERLINK" in text and ",=HYPERLINK" not in text


# ---- Smaller things that cost people time -------------------------------------------------------------


def test_rejection_notes_are_open_without_a_click(client):
    items = api(client, MANAGER, "/api/queue?court=any")["items"]
    rejected = next(i for i in items if i["permit_status"] == "Permit Rejected")
    calm = next(i for i in items if i["permit_status"] == "Permit Submitted")
    assert (
        '<details class="fold" open>'
        in page(client, MANAGER, f"/items/{enc(rejected['job_key'])}").text
    )
    assert '<details class="fold">' in page(client, MANAGER, f"/items/{enc(calm['job_key'])}").text


def test_an_engineer_with_no_market_is_told_why_the_list_is_empty(
    tmp_path, settings, clock, loaded
):
    cfg = tmp_path / "config"
    shutil.copytree(ROOT / "config", cfg)
    users = cfg / "users.yaml"
    users.write_text(
        users.read_text()
        + "  - id: engineer.four@example.com\n    name: Engineer Four\n    roles: [engineer]\n"
    )
    with TestClient(create_app(settings.model_copy(update={"config_dir": cfg}), clock)) as c:
        html = as_user(c, "engineer.four@example.com").get("/").text
        assert "You are not assigned to a market yet" in html and "All clear" in html
    with TestClient(create_app(settings, clock)) as c:
        assert "not assigned to a market" not in as_user(c, ENGINEER).get("/").text


def test_importing_tells_you_what_to_do_next(client, days):
    html = as_user(client, ADMIN).get("/admin/imports").text
    tok = re.search(r'name="csrf" value="([^"]+)"', html).group(1)
    with open(days["d3"], "rb") as f:
        ok = as_user(client, ADMIN).post(
            "/admin/imports", data={"csrf": tok}, files={"file": (days["d3"].name, f)}
        )
    assert "See what changed on the Team page" in ok.text
    bad = as_user(client, ADMIN).post(
        "/admin/imports",
        data={"csrf": tok},
        files={"file": ("engineering_editor-11-26-2026_09_00_00.json", b"[]")},
    )
    assert (
        bad.status_code == 400 and "has no rows" in bad.text and "nothing was changed" in bad.text
    )


def test_permitting_can_find_and_step_through_their_own_list(client):
    order = keys(client, PERMITTING, "tab=actions")
    assert order
    html = (
        as_user(client, PERMITTING)
        .get(f"/items/{enc(order[0])}", headers={"referer": "http://testserver/"})
        .text
    )
    assert f"Job 1 of {len(order)}" in html
    assert (
        as_user(client, PERMITTING)
        .get(f"/find?q={quote(order[0], safe='')}", follow_redirects=False)
        .status_code
        == 303
    )
    assert ENGINEER3 != PERMITTING
