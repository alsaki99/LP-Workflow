"""The sign-in page says who is what, and the header says who you are acting as."""

import re
import secrets
from pathlib import Path

from fastapi.testclient import TestClient

from cadence.settings import Settings
from cadence.web.app import create_app
from cadence.web.demo_access import ACCESS_PATH

PASSWORD = secrets.token_urlsafe(24)


def settings(**overrides):
    values = {
        "env": "production",
        "auth_mode": "demo",
        "base_url": "https://demo.example.com",
        "database_url": "sqlite:///:memory:",
        "email_backend": "disabled",
        "secret_key": "test-signing-key-for-demo",
        "demo_username": "sample-user",
        "demo_password": PASSWORD,
    }
    return Settings(_env_file=None, **(values | overrides))


def unlocked(app):
    client = TestClient(app, base_url="https://demo.example.com")
    token = re.search(r'name="csrf" value="([^"]+)"', client.get(ACCESS_PATH).text).group(1)
    client.post(ACCESS_PATH, data={"username": "sample-user", "password": PASSWORD, "csrf": token})
    return client


def headings(html):
    return re.findall(r"<h([1-6])[ >]", html)


def test_seed_team_is_grouped_with_role_labels_and_markets():
    app = create_app(settings(config_dir=Path("seed/config")))
    with unlocked(app) as client:
        page = client.get("/login").text
        order = [
            page.index(f'id="group-{g}"')
            for g in ("manager", "engineer", "permitting", "vendor", "admin")
        ]
        assert order == sorted(order)
        assert "Not sure who to pick?" in page
        assert "Dana Whitfield" in page and "Director" in page
        assert "Primary engineer for MKNTH" in page
        assert "backup for" in page
        assert "Alderbrook Design Group" in page
        assert "Permitting for" in page
        assert "·" not in page
        # engineers are sorted by name within their group
        engineers = page[page.index('id="group-engineer"') : page.index('id="group-permitting"')]
        names = re.findall(r'class="user-name">([^<]+?) <span', engineers)
        assert names == sorted(names) and len(names) == 8
        # one h1, then h2 headings only
        assert set(headings(page)) <= {"1", "2"} and headings(page)[0] == "1"


def test_header_shows_name_and_role_after_sign_in():
    app = create_app(settings(config_dir=Path("seed/config")))
    with unlocked(app) as client:
        token = re.search(r'name="csrf" value="([^"]+)"', client.get("/login").text).group(1)
        client.post("/login", data={"user_id": "dana.whitfield@example.com", "csrf": token})
        page = client.get("/manager").text
        assert re.search(r'class="who-name">Dana Whitfield<', page)
        assert re.search(r'class="who-role">Director<', page)
        assert "Switch role" in page


def test_in_memory_demo_keeps_its_five_personas_with_labels():
    with unlocked(create_app(settings())) as client:
        page = client.get("/login").text
        assert page.count('class="user-pick"') == 5
        for label in ("Manager", "Engineer", "Permitting", "Vendor", "Admin"):
            assert f'class="role-chip">{label}<' in page
