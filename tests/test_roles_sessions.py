"""People who hold several roles or markets, people whose access changes while they are signed in,
and sessions that expire or stay alive. Each case below is something a real team has."""

import re
import shutil
import time
from urllib.parse import quote

import pytest
import yaml
from fastapi.testclient import TestClient

from cadence.web.app import create_app
from tests.conftest import ADMIN, ENGINEER, ENGINEER2, ENGINEER3, MANAGER, ROOT, as_user


def edit_config(cfg, name, fn):
    p = cfg / name
    data = yaml.safe_load(p.read_text())
    fn(data)
    time.sleep(0.01)  # a new modification time, so the running app notices
    p.write_text(yaml.safe_dump(data))


@pytest.fixture
def team(tmp_path, settings, clock, loaded):
    """A running app whose config the test can change, as an admin would while people work."""
    cfg = tmp_path / "config"
    shutil.copytree(ROOT / "config", cfg)
    with TestClient(create_app(settings.model_copy(update={"config_dir": cfg}), clock)) as c:
        yield c, cfg


def add_user(cfg, uid, name, roles):
    edit_config(
        cfg, "users.yaml", lambda d: d["users"].append({"id": uid, "name": name, "roles": roles})
    )


def put_in_market(cfg, code, uid, role="engineers"):
    edit_config(
        cfg,
        "markets.yaml",
        lambda d: (
            next(m for m in d["markets"] if m["code"] == code).setdefault(role, []).append(uid)
        ),
    )


def keys(c, uid, qs=""):
    return [i["job_key"] for i in as_user(c, uid).get(f"/api/queue?{qs}").json()["items"]]


# ---- several markets, shared markets -----------------------------------------------------------


def test_an_engineer_in_two_markets_sees_both_and_only_those(team):
    c, cfg = team
    put_in_market(cfg, "MKTB1", ENGINEER)  # engineer.one already owns MKTA1
    me = as_user(c, ENGINEER).get("/api/me").json()
    assert me["markets"] == ["MKTA1", "MKTB1"]
    markets = {k.split(".")[0] for k in keys(c, ENGINEER)}
    assert markets == {"MKTA1", "MKTB1"}
    html = as_user(c, ENGINEER).get("/").text
    options = re.findall(r"<option\s*>(MKT\w+)</option>", html)
    assert set(options) <= {"MKTA1", "MKTB1"} and "MKTC1" not in html
    mkt_c = keys(c, MANAGER, "court=any&market=MKTC1")[0]
    assert as_user(c, ENGINEER).get(f"/items/{quote(mkt_c, safe='')}").status_code == 403
    b = keys(c, MANAGER, "court=any&market=MKTB1")[0]
    assert as_user(c, ENGINEER).get(f"/items/{quote(b, safe='')}").status_code == 200


def test_two_engineers_sharing_a_market_see_the_same_work_and_one_is_primary(team):
    c, cfg = team
    shared = {k for k in keys(c, ENGINEER2) if k.startswith("MKTB1")}
    assert shared and shared <= set(keys(c, ENGINEER3))
    key = sorted(shared)[0]
    html = as_user(c, ENGINEER3).get(f"/items/{quote(key, safe='')}").text
    assert "Engineer Two (primary), Engineer Three" in html


# ---- more than one role ---------------------------------------------------------------------------


def test_an_engineer_who_is_also_a_manager_keeps_my_list_and_still_sees_everything(team):
    c, cfg = team
    add_user(cfg, "lead.one@example.com", "Lead One", ["engineer", "manager"])
    put_in_market(cfg, "MKTC1", "lead.one@example.com")
    lead = "lead.one@example.com"
    r = as_user(c, lead).get("/", follow_redirects=False)
    assert r.status_code == 200, "an engineer-manager lands on their own list, not the team page"
    html = r.text
    assert "<h1>My list</h1>" in html and "need you" in html
    own = keys(c, lead)
    assert own and {k.split(".")[0] for k in own} == {"MKTC1"}
    # the manager powers are still there
    assert as_user(c, lead).get("/manager").status_code == 200
    assert as_user(c, lead).get("/exceptions").status_code == 200
    everyone = keys(c, lead, "court=engineer")
    assert len(everyone) > len(own) and {k.split(".")[0] for k in everyone} > {"MKTC1"}
    nav = html.split('aria-label="Main"')[1].split("</nav>")[0]
    assert "My list" in nav and "Team" in nav
    other = keys(c, MANAGER, "court=any&market=MKTA1")[0]
    assert (
        as_user(c, lead).get(f"/find?q={quote(other, safe='')}", follow_redirects=False).status_code
        == 303
    )


def test_a_permitting_engineer_gets_both_kinds_of_action(team):
    c, cfg = team
    uid = "perm.eng@example.com"
    add_user(cfg, uid, "Permit Engineer", ["permitting", "engineer"])
    put_in_market(cfg, "MKTA1", uid)
    for code in (
        "MKTA1",
        "MKTB1",
    ):  # permitting members see only the markets they are linked to (M3)
        put_in_market(cfg, code, uid, "permitting")
    got = as_user(c, uid).get("/api/queue?tab=actions").json()["items"]
    courts = {i["court"] for i in got}
    assert courts == {"engineer", "permitting"}, courts
    assert {i["market"] for i in got if i["court"] == "engineer"} == {"MKTA1"}
    assert {i["market"] for i in got if i["court"] == "permitting"} == {"MKTA1", "MKTB1"}


def test_a_person_with_no_role_gets_a_clear_refusal(team):
    c, cfg = team
    add_user(cfg, "nobody@example.com", "No Role", [])
    for url in ("/", "/find", "/manager"):
        r = as_user(c, "nobody@example.com").get(url)
        assert r.status_code == 403 and "No access" in r.text, url


# ---- access changes while people are signed in ----------------------------------------------------------


def test_removing_an_engineer_from_a_market_takes_effect_on_their_next_click(team):
    c, cfg = team
    mine = keys(c, ENGINEER)
    assert mine
    edit_config(
        cfg,
        "markets.yaml",
        lambda d: next(m for m in d["markets"] if m["code"] == "MKTA1").update(
            engineers=[ENGINEER3]
        ),
    )
    assert keys(c, ENGINEER) == []
    assert "You are not assigned to a market yet" in as_user(c, ENGINEER).get("/").text
    assert as_user(c, ENGINEER).get(f"/items/{quote(mine[0], safe='')}").status_code == 403
    assert (
        as_user(c, ENGINEER3).get("/api/me").json()["markets"] == ["MKTA1", "MKTB1", "MKTC1"]
        or "MKTA1" in as_user(c, ENGINEER3).get("/api/me").json()["markets"]
    )


def test_a_user_deleted_while_signed_in_is_sent_to_sign_in(tmp_path, settings, clock, loaded):
    cfg = tmp_path / "config"
    shutil.copytree(ROOT / "config", cfg)
    s = settings.model_copy(update={"config_dir": cfg, "env": "dev", "auth_mode": "dev"})
    with TestClient(create_app(s, clock)) as c:
        tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/login").text).group(1)
        c.post(
            "/login", data={"user_id": ENGINEER, "csrf": tok, "next": "/"}, follow_redirects=False
        )
        assert c.get("/").status_code == 200
        # remove from the markets first (otherwise the settings are inconsistent), then from the user list
        edit_config(
            cfg,
            "markets.yaml",
            lambda d: [
                m.update(engineers=[e for e in m["engineers"] if e != ENGINEER])
                for m in d["markets"]
            ],
        )
        edit_config(
            cfg,
            "users.yaml",
            lambda d: d.update(users=[u for u in d["users"] if u["id"] != ENGINEER]),
        )
        r = c.get("/", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/login")
        assert c.get("/api/me").status_code == 401


# ---- sessions ---------------------------------------------------------------------------------------------


def dev_client(settings, clock, hours):
    s = settings.model_copy(update={"env": "dev", "auth_mode": "dev", "session_hours": hours})
    return TestClient(create_app(s, clock))


def sign_in(c, uid):
    tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/login").text).group(1)
    r = c.post("/login", data={"user_id": uid, "csrf": tok, "next": "/"}, follow_redirects=False)
    assert r.status_code == 303


def test_an_idle_session_expires(settings, clock, loaded):
    with dev_client(settings, clock, 0.0008) as c:  # about 3 seconds
        sign_in(c, ENGINEER)
        assert c.get("/").status_code == 200
        time.sleep(3.8)
        r = c.get("/", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/login")


def test_an_active_session_never_expires_but_an_idle_one_does(settings, clock, loaded):
    with dev_client(settings, clock, 0.0014) as c:  # about 5 seconds of idle time allowed
        sign_in(c, ENGINEER)
        for _ in range(5):  # 8 seconds of steady use: longer than one lifetime
            assert c.get("/").status_code == 200
            time.sleep(1.6)
        assert c.get("/").status_code == 200
        time.sleep(6)
        assert c.get("/", follow_redirects=False).status_code == 303


def test_a_form_posted_after_the_session_expired_returns_to_its_page_after_sign_in(
    settings, clock, loaded
):
    with dev_client(settings, clock, 0.0008) as c:
        sign_in(c, MANAGER)
        html = c.get("/lessons").text
        tok = re.search(r'name="csrf" value="([^"]+)"', html).group(1)
        lid = re.search(r"/lessons/(\d+)/tag", html).group(1)
        time.sleep(3.8)
        r = c.post(
            f"/lessons/{lid}/tag", data={"csrf": tok, "reason_tag": "Other"},
            headers={"referer": "http://testserver/lessons?tag=untagged"}, follow_redirects=False,
        )  # fmt: skip
        assert r.status_code == 303
        loc = r.headers["location"]
        assert loc.startswith("/login") and "next=%2Flessons%3Ftag%3Duntagged" in loc, loc
        assert "tag" not in loc.split("next=")[1].split("%3F")[0].replace("lessons", "")


def test_a_stale_form_token_explains_itself(client):
    r = as_user(client, ADMIN).post(
        "/admin/imports", data={"csrf": "old"}, files={"file": ("a.json", b"[]")}
    )
    assert r.status_code == 400
    assert "timed out" in r.text and "Nothing was changed" in r.text and "choosing again" in r.text
