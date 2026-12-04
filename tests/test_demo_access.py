import re
import secrets

import pytest
from fastapi.testclient import TestClient

from cadence.settings import Settings
from cadence.web.app import StartupError, check_startup, create_app
from cadence.web.demo_access import ACCESS_COOKIE, ACCESS_PATH

PASSWORD = secrets.token_urlsafe(24)


def demo_settings(**overrides):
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


def csrf_token(page):
    return re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)


def test_hosted_demo_requires_shared_password():
    with pytest.raises(StartupError, match="CADENCE_DEMO_PASSWORD"):
        check_startup(demo_settings(demo_password=None))
    with pytest.raises(StartupError, match="CADENCE_DEMO_USERNAME"):
        check_startup(demo_settings(demo_username=""))


def test_shared_password_unlocks_workspace_and_all_four_roles():
    with TestClient(create_app(demo_settings()), base_url="https://demo.example.com") as client:
        assert client.get("/manager", follow_redirects=False).headers["location"] == ACCESS_PATH
        assert client.get("/api/openapi.json").status_code == 401
        assert client.post("/login", follow_redirects=False).headers["location"] == ACCESS_PATH
        page = client.get(ACCESS_PATH)
        assert "Sign in to the demo" in page.text

        wrong = client.post(
            ACCESS_PATH,
            data={"username": "sample-user", "password": "incorrect", "csrf": csrf_token(page)},
        )
        assert wrong.status_code == 401
        assert ACCESS_COOKIE not in client.cookies
        wrong = client.post(
            ACCESS_PATH,
            data={"username": "incorrect", "password": PASSWORD, "csrf": csrf_token(wrong)},
        )
        assert wrong.status_code == 401
        assert ACCESS_COOKIE not in client.cookies

        unlocked = client.post(
            ACCESS_PATH,
            data={"username": "sample-user", "password": PASSWORD, "csrf": csrf_token(wrong)},
            follow_redirects=False,
        )
        assert unlocked.headers["location"] == "/"
        cookie = next(
            h for h in unlocked.headers.get_list("set-cookie") if h.startswith(ACCESS_COOKIE)
        )
        assert "HttpOnly" in cookie and "Secure" in cookie
        assert "Choose a workspace" in client.get("/").text
        assert client.get("/ai-analysis").status_code == 200

        for short_name, role, page_name in (
            ("engineer", "Engineer One", "My list"),
            ("manager", "Manager One", "Team"),
            ("permit", "Permitting One", "My list"),
            ("vendor", "Vendor One", "My list"),
        ):
            selector = client.get("/login")
            signed_in = client.post(
                "/login",
                data={"user_id": f"{short_name}.one@example.com", "csrf": csrf_token(selector)},
            )
            assert role in signed_in.text and page_name in signed_in.text
            assert "Switch role" in signed_in.text
            home = client.get("/")
            assert "Choose a workspace" in home.text
            assert "AI Analysis" in home.text and "Choose a demo role" in home.text
            assert "Choose a role" in client.get("/login").text
            signed_out = client.post("/logout", data={"csrf": csrf_token(signed_in)})
            assert "Choose a role" in signed_out.text
