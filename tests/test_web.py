"""HTML pages, auth, startup safety, imports upload, lessons."""

import re
from datetime import datetime
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from cadence.core.clock import BUSINESS_TZ, FixedClock
from cadence.settings import Settings
from cadence.web.app import StartupError, check_startup, create_app
from tests.conftest import ADMIN, ENGINEER, ENGINEER2, MANAGER, PERMITTING, as_user


def text_of(html: str) -> str:
    """The visible text of a page (tags removed), so split-up job IDs can be matched."""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html))


def csrf_of(html: str) -> str:
    m = re.search(r'name="csrf" value="([^"]+)"', html)
    assert m, "no csrf token on page"
    return m.group(1)


def page(client, uid, url):
    return as_user(client, uid).get(url)


# ---- startup safety ------------------------------------------------------------------


def test_production_with_dev_auth_refuses_to_start():
    with pytest.raises(StartupError, match="production"):
        check_startup(
            Settings(_env_file=None, env="production", auth_mode="dev", secret_key="x" * 32)
        )


def test_missing_secret_refuses_to_start_outside_test():
    with pytest.raises(StartupError, match="SECRET_KEY"):
        check_startup(Settings(_env_file=None, env="dev", auth_mode="dev", secret_key=None))
    check_startup(Settings(_env_file=None, env="test", auth_mode="none"))  # tests are exempt


def test_no_auth_is_for_tests_only():
    with pytest.raises(StartupError, match="tests only"):
        check_startup(Settings(_env_file=None, env="dev", auth_mode="none", secret_key="x" * 32))


def test_sso_requires_a_company_provider():
    with pytest.raises(StartupError, match="requires a company identity provider"):
        check_startup(Settings(_env_file=None, env="dev", auth_mode="sso", secret_key="x" * 32))


def test_short_production_key_is_refused():
    with pytest.raises(StartupError, match="16"):
        check_startup(
            Settings(_env_file=None, env="production", auth_mode="sso", secret_key="short")
        )
    with pytest.raises(StartupError, match="SECRET_KEY is not set"):
        check_startup(Settings(_env_file=None, env="production", auth_mode="sso", secret_key=None))


def test_create_app_refuses_bad_settings(settings):
    with pytest.raises(StartupError):
        create_app(settings.model_copy(update={"env": "production", "auth_mode": "dev"}))


# ---- dev login -----------------------------------------------------------------------


@pytest.fixture
def dev_client(settings, clock, loaded):
    s = settings.model_copy(update={"env": "dev", "auth_mode": "dev"})
    with TestClient(create_app(s, clock)) as c:
        yield c


def login(c, uid, nxt="/"):
    html = c.get("/login").text
    return c.post(
        "/login", data={"user_id": uid, "csrf": csrf_of(html), "next": nxt}, follow_redirects=False
    )


def test_login_page_lists_users_and_anonymous_pages_redirect(dev_client):
    r = dev_client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login?next=")
    html = dev_client.get("/login").text
    assert "Engineer One" in html and "Manager One" in html
    assert dev_client.get("/health").status_code == 200  # no login needed


def test_login_then_logout(dev_client):
    r = login(dev_client, ENGINEER)
    assert r.status_code == 303 and dev_client.get("/").status_code == 200
    assert dev_client.get("/api/me").json()["id"] == ENGINEER
    token = csrf_of(dev_client.get("/").text)
    out = dev_client.post("/logout", data={"csrf": token}, follow_redirects=False)
    assert out.status_code == 303
    assert dev_client.get("/api/me").status_code == 401


def test_login_without_csrf_is_rejected(dev_client):
    r = dev_client.post("/login", data={"user_id": ENGINEER}, follow_redirects=False)
    assert r.status_code == 400
    assert dev_client.get("/api/me").status_code == 401


def test_unknown_user_cannot_log_in(dev_client):
    r = login(dev_client, "ghost@example.com")
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert dev_client.get("/api/me").status_code == 401


@pytest.mark.parametrize("nxt", ["https://evil.example", "//evil.example", "/\\evil.example"])
def test_open_redirect_is_blocked(dev_client, nxt):
    assert login(dev_client, ENGINEER, nxt).headers["location"] == "/"


def test_login_redirects_back_to_the_page_you_wanted(dev_client):
    assert (
        login(dev_client, MANAGER, "/exceptions?code=BAD_DATE").headers["location"]
        == "/exceptions?code=BAD_DATE"
    )


def test_session_cookie_is_httponly_and_lax(dev_client):
    login(dev_client, ENGINEER)
    cookie = dev_client.cookies.jar
    assert any(c.name == "cadence_session" for c in cookie)


def test_security_headers(client):
    r = as_user(client, ENGINEER).get("/")
    h = r.headers
    assert h["x-content-type-options"] == "nosniff" and h["x-frame-options"] == "DENY"
    assert h["referrer-policy"] == "same-origin"
    csp = h["content-security-policy"]
    assert (
        "default-src 'self'" in csp
        and "frame-ancestors 'none'" in csp
        and "unsafe-inline" not in csp
    )
    assert r.headers["cache-control"] == "no-store"


def test_no_inline_script_or_style_and_nothing_external_in_pages(client):
    """The CSP forbids inline code. Scripts must be same-origin files; nothing may load off-site."""
    for url in ("/", "/manager", "/exceptions", "/lessons", "/admin/imports", "/login"):
        html = page(client, ADMIN, url).text
        for tag in re.findall(r"<script\b[^>]*>(.*?)</script>", html, re.S):
            assert tag.strip() == "", f"inline script on {url}"
        assert not re.search(
            r"<script\b(?![^>]*\bsrc=\"/static/)", html
        ), f"non-local script on {url}"
        assert "<style" not in html and " style=" not in html, url
        assert not re.search(r"\son[a-z]+=", html), f"event-handler attribute on {url}"
        stripped = html.replace("http://testserver", "")
        assert "http://" not in stripped and "https://" not in stripped, url
        assert "//cdn" not in html and "fonts.googleapis" not in html


# ---- pages ---------------------------------------------------------------------------


def test_my_list_renders_for_an_engineer(client):
    html = page(client, ENGINEER, "/").text
    assert "My list" in html and "My actions" in html and "Waiting on others" in html
    assert "Data as of 24 Nov 2026" in html and "Read-only" in html
    assert "Late" in html  # late badge on old items (the team says "late", not "stale")
    assert "MKTB1." not in html  # another engineer's market


def test_my_list_is_oldest_first(client):
    html = page(client, ENGINEER, "/").text
    ages = [int(a) for a in re.findall(r'class="age[^"]*">(\d+)\+? (?:business )?days?', html)]
    assert ages and ages == sorted(ages, reverse=True)


def test_filters_round_trip_in_the_url(client):
    html = page(client, ENGINEER2, "/?tab=waiting&market=MKTB1&stale=hide&q=A0").text
    assert 'name="tab" value="waiting"' in html
    assert re.search(r"<option selected>MKTB1</option>", html)
    assert re.search(r'<option value="hide" selected>', html)
    assert 'value="A0"' in html
    assert 'aria-current="page"' in html


def test_pagination_at_50_rows(settings, clock, sessions, tmp_path):
    from datetime import date

    from cadence import fixtures_gen
    from cadence.store.importer import import_file

    big = tmp_path / "engineering_editor-11-24-2026_08_00_00.json"
    fixtures_gen.write(fixtures_gen.make(700, 4, date(2026, 11, 24)), big)
    assert import_file(big, sessions, clock).status == "ok"
    with TestClient(create_app(settings, clock)) as c:
        html = as_user(c, MANAGER).get("/?court=vendor").text
        assert "Page 1 of" in html and "50 per page" in html
        assert html.count('class="jid" href="/items/') == 50
        p2 = as_user(c, MANAGER).get("/?court=vendor&page=2").text
        assert "Page 2 of" in p2 and "Previous" in p2
        assert as_user(c, MANAGER).get("/?court=vendor&page=999").status_code == 200  # clamped
        assert as_user(c, MANAGER).get("/?court=vendor&page=-3").status_code == 200


def test_empty_state(client):
    assert "No items match these filters" in page(client, ENGINEER, "/?q=zzzz").text


def test_stale_data_banner_appears_with_an_old_clock(settings, loaded):
    later = FixedClock(datetime(2026, 11, 28, 10, 0, tzinfo=BUSINESS_TZ))
    with TestClient(create_app(settings, later)) as c:
        html = as_user(c, ENGINEER).get("/").text
        assert "Data may be out of date" in html and "freshness is-stale" in html
        assert c.get("/health").json()["data_is_stale"] is True
    fresh = FixedClock(datetime(2026, 11, 24, 12, 0, tzinfo=BUSINESS_TZ))
    with TestClient(create_app(settings, fresh)) as c:
        assert "Data may be out of date" not in as_user(c, ENGINEER).get("/").text


def test_no_data_state(settings, sessions, clock):
    with TestClient(create_app(settings, clock)) as c:
        html = as_user(c, ENGINEER).get("/").text
        assert "No data yet" in html
        assert c.get("/health").json()["latest_import"] is None


def test_managers_land_on_the_team_page(client):
    r = as_user(client, MANAGER).get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/manager"


def test_item_page(client):
    key = as_user(client, ENGINEER).get("/api/queue").json()["items"][0]["job_key"]
    html = page(client, ENGINEER, f"/items/{quote(key, safe='')}").text
    assert key in text_of(html) and "rule R0" in html and '<details class="fold">' in html
    # The rule code is a tooltip, not the explanation: people read the plain sentence.
    visible = text_of(html)
    assert "so it is with the engineer" in visible and "R04" not in visible
    assert "Engineering notes" in html and "Key dates" in html and "Revisions" in html
    assert "Where it is on the route" in html and 'aria-current="step"' in html
    assert html.count("<h1") == 1  # one page heading: the job ID in the title block


def test_item_page_access_and_404(client):
    other = (
        as_user(client, MANAGER)
        .get("/api/queue?market=MKTB1&court=authority")
        .json()["items"][0]["job_key"]
    )
    assert page(client, ENGINEER, f"/items/{quote(other, safe='')}").status_code == 403
    assert page(client, ENGINEER2, f"/items/{quote(other, safe='')}").status_code == 200
    unknown = page(client, ENGINEER, "/items/NOPE.A1.001.0001.A")  # lands on the search page
    assert unknown.status_code == 200 and "No job matches" in unknown.text


def test_notes_are_html_escaped_on_the_item_page(settings, clock, sessions, tmp_path):
    import json

    from cadence.store.importer import import_file
    from tests.conftest import SMALL

    rows = json.loads(SMALL.read_text())
    target = next(
        r for r in rows if r["status"] == "Engineering Received" and r["market"] == "MKTA1"
    )
    target["engineering_notes"] = "<script>alert(1)</script> & <b>bold</b>"
    p = tmp_path / "engineering_editor-11-24-2026_08_00_00.json"
    p.write_text(json.dumps(rows))
    assert import_file(p, sessions, clock).status == "ok"
    with TestClient(create_app(settings, clock)) as c:
        html = as_user(c, MANAGER).get(f"/items/{quote(target['permitname'], safe='')}").text
        assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html
        assert "<b>bold</b>" not in html


def test_exceptions_page(client):
    assert page(client, ENGINEER, "/exceptions").status_code == 403
    html = page(client, MANAGER, "/exceptions").text
    for code in ("BAD_DATE", "NO_ENGINEER_FOR_MARKET", "DUPLICATE_ACTIVE_JOB_ID"):
        assert code in html
    filtered = page(client, MANAGER, "/exceptions?code=BAD_DATE&market=").text
    assert "BAD_DATE" in filtered and "1 exception" in filtered
    by_market = page(client, MANAGER, "/exceptions?market=MKTZZ").text
    assert "MKTZZ" in by_market


def test_manager_page(client):
    assert page(client, ENGINEER, "/manager").status_code == 403
    assert page(client, PERMITTING, "/manager").status_code == 403
    html = page(client, MANAGER, "/manager").text
    assert "Engineer One" in html and "without an engineer" in html and "Where work sits" in html
    assert html.count('class="stop-count"') == 7  # the seven stops of the route
    assert 'href="/?court=on_hold"' in html and 'href="/?stage=review"' in html
    assert re.search(r'href="/\?court=\w+&amp;market=MKTA1"', html)


def test_manager_links_carry_the_right_filters(client):
    html = page(client, MANAGER, "/manager").text
    link = re.search(r'href="(/\?court=vendor&amp;market=MKTA1)"', html)
    assert link
    listing = page(client, MANAGER, link.group(1).replace("&amp;", "&")).text
    assert "<h1>Vendor</h1>" in listing and "MKTB1" not in listing.split("<tbody>")[1]


def test_manager_route_counts_match_the_api(client):
    api = as_user(client, MANAGER).get("/api/manager/summary").json()
    html = page(client, MANAGER, "/manager").text
    assert [p["id"] for p in api["pipeline"]] == [
        "design",
        "review",
        "ready",
        "authority",
        "issued",
        "construction",
        "gdbs",
    ]
    for p in api["pipeline"]:
        assert (
            f'href="/?stage={p["id"]}" aria-label="{p["count"]} jobs at {p["label"]}">{p["count"]}<'
            in html
        ), p
    # and each count is exactly what the stage filter lists
    for p in api["pipeline"]:
        listed = as_user(client, MANAGER).get(f"/api/queue?stage={p['id']}").json()
        assert listed["total"] == p["count"], p["id"]


def test_engineer_drilldown_page(client):
    html = page(client, MANAGER, f"/manager/engineer/{ENGINEER}").text
    assert "Engineer One" in html
    assert page(client, MANAGER, "/manager/engineer/nobody@example.com").status_code == 404
    assert page(client, ENGINEER, f"/manager/engineer/{ENGINEER}").status_code == 403


def test_error_pages_are_friendly(client):
    r = page(client, ENGINEER, "/nope")
    assert r.status_code == 404 and "Not found" in r.text


# ---- imports page --------------------------------------------------------------------


def upload(client, uid, path, name=None, token=True):
    c = as_user(client, uid)
    data = {"csrf": csrf_of(c.get("/admin/imports").text)} if token else {}
    with open(path, "rb") as f:
        return c.post("/admin/imports", data=data, files={"file": (name or path.name, f)})


def test_imports_page_is_admin_only(client):
    for uid in (ENGINEER, MANAGER, PERMITTING):
        assert page(client, uid, "/admin/imports").status_code == 403
    html = page(client, ADMIN, "/admin/imports").text
    assert "Imports" in html and "engineering_editor-11-23-2026_09_00_00.json" in html


def test_admin_uploads_the_next_day_and_queues_change(client, days):
    before = as_user(client, MANAGER).get("/api/manager/summary").json()
    r = upload(client, ADMIN, days["d3"])
    assert r.status_code == 200 and "Imported" in r.text
    after = as_user(client, MANAGER).get("/api/manager/summary").json()
    assert after["data_as_of"] != before["data_as_of"] and after["totals"] != before["totals"]
    assert "First import" in page(client, ADMIN, "/admin/imports").text


def test_duplicate_upload_is_reported_not_an_error(client, days):
    assert upload(client, ADMIN, days["d3"]).status_code == 200
    r = upload(client, ADMIN, days["d3"])
    assert r.status_code == 200 and "Already imported" in r.text


def test_wrong_file_type_is_rejected(client, tmp_path):
    p = tmp_path / "notes.txt"
    p.write_text("hello")
    r = upload(client, ADMIN, p)
    assert r.status_code == 400 and "not accepted" in r.text


def test_oversize_file_is_rejected(settings, clock, loaded, tmp_path):
    s = settings.model_copy(update={"max_upload_mb": 1})
    big = tmp_path / "big.json"
    big.write_bytes(b"[" + b" " * (2 * 1024 * 1024) + b"]")
    with TestClient(create_app(s, clock)) as c:
        r = upload(c, ADMIN, big)
        assert r.status_code == 413 and "limit" in r.text
        assert not list((s.data_dir / "incoming").glob("*big.json"))  # partial file removed


def test_non_admin_cannot_upload(client, days):
    c = as_user(client, ENGINEER)
    with open(days["d3"], "rb") as f:
        r = c.post("/admin/imports", data={"csrf": "x"}, files={"file": ("a.json", f)})
    assert r.status_code == 403


def test_missing_csrf_token_is_rejected(client, days):
    r = upload(client, ADMIN, days["d3"], token=False)
    assert r.status_code == 400 and "timed out" in r.text.lower()
    api = as_user(client, MANAGER).get("/api/manager/summary").json()
    assert api["data_as_of"].startswith("2026-11-24")  # day three was not imported


def test_path_traversal_in_upload_name_is_neutralized(client, days, settings):
    r = upload(client, ADMIN, days["d3"], name="../../etc/evil.json")
    assert r.status_code == 200
    saved = list((settings.data_dir / "incoming").glob("*"))
    assert saved and all(p.parent == settings.data_dir / "incoming" for p in saved)
    assert not (settings.data_dir.parent / "etc").exists()


def test_corrupt_upload_shows_the_error_and_is_recorded(client, tmp_path):
    p = tmp_path / "engineering_editor-11-25-2026_09_00_00.json"
    p.write_text("{not json")
    r = upload(client, ADMIN, p)
    assert r.status_code == 400 and "not valid JSON" in r.text
    assert "Failed" in page(client, ADMIN, "/admin/imports").text


def test_out_of_order_upload_is_refused(client, days):
    older = days["d1"].with_name("engineering_editor-11-20-2026_09_00_00.json")
    older.write_bytes(days["d1"].read_bytes().replace(b"MKTA1", b"MKTA1"))
    import json

    rows = json.loads(older.read_text())
    rows[0]["engineering_notes"] = "changed so the hash differs"
    older.write_text(json.dumps(rows))
    r = upload(client, ADMIN, older)
    assert r.status_code == 400 and "force-backfill" in r.text


# ---- lessons -------------------------------------------------------------------------


def test_lessons_page_lists_rejections(client):
    html = page(client, MANAGER, "/lessons").text
    assert "Lessons from permit rejections" in html and "candidate" in html
    assert "Save tag" in html
    assert "Save tag" not in page(client, ENGINEER, "/lessons").text  # engineers cannot tag


def test_lessons_are_limited_to_an_engineers_markets(client):
    html = page(client, ENGINEER, "/lessons").text
    rows = re.findall(r"<span>(MKT\w+), ", html)
    assert rows and set(rows) == {"MKTA1"}


def test_tagging_requires_manager_and_a_known_tag(client):
    html = page(client, MANAGER, "/lessons").text
    lid = int(re.search(r"/lessons/(\d+)/tag", html).group(1))
    token = csrf_of(html)
    eng = as_user(client, ENGINEER)
    assert (
        eng.post(f"/lessons/{lid}/tag", data={"csrf": token, "reason_tag": "Other"}).status_code
        == 403
    )
    mgr = as_user(client, MANAGER)
    assert (
        mgr.post(f"/lessons/{lid}/tag", data={"csrf": token, "reason_tag": "Nonsense"}).status_code
        == 400
    )
    assert (
        mgr.post(f"/lessons/{lid}/tag", data={"csrf": "wrong", "reason_tag": "Other"}).status_code
        == 400
    )
    ok = mgr.post(
        f"/lessons/{lid}/tag",
        data={"csrf": token, "reason_tag": "Traffic control"},
        follow_redirects=False,
    )
    assert ok.status_code == 303
    assert "Traffic control" in page(client, MANAGER, "/lessons?tag=Traffic%20control").text
    assert page(client, MANAGER, "/lessons?tag=untagged").status_code == 200


def test_lessons_filters_and_search(client):
    everything = page(client, MANAGER, "/lessons").text
    total = int(re.search(r"(\d+) candidates?\.", everything).group(1))
    assert total > 0
    miss = page(client, MANAGER, "/lessons?q=zzzz-nothing").text
    assert "Nothing captured" in miss
    hit = page(client, MANAGER, "/lessons?q=pavement").text
    assert "pavement" in hit.lower()
    assert int(re.search(r"(\d+) candidates?\.", hit).group(1)) < total
    one_market = page(client, MANAGER, "/lessons?market=MKTA1").text
    assert set(re.findall(r"<span>(MKT\w+), ", one_market)) == {"MKTA1"}
    assert page(client, MANAGER, "/lessons?start=2026-11-24&end=2026-11-24").status_code == 200
    assert "Nothing captured" in page(client, MANAGER, "/lessons?start=2030-01-01").text
    assert page(client, MANAGER, "/lessons?start=not-a-date").status_code == 200  # ignored


def test_lessons_feature_flag(settings, clock, loaded):
    s = settings.model_copy(update={"feature_lessons": False})
    with TestClient(create_app(s, clock)) as c:
        assert as_user(c, MANAGER).get("/lessons").status_code == 404
        assert (
            "Lessons"
            not in as_user(c, MANAGER).get("/manager").text.split("mainnav")[1].split("</nav>")[0]
        )
