import csv
import io
import re
import secrets

import pytest
from fastapi.testclient import TestClient

from cadence.demo_scenarios import SCENARIOS
from cadence.ingest.base import SOURCE_COLUMNS
from cadence.settings import Settings
from cadence.web.app import StartupError, check_startup, create_app
from cadence.web.demo_access import ACCESS_COOKIE, ACCESS_PATH
from cadence.web.demo_import import RECEIPT_COOKIE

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


def test_shared_password_unlocks_workspace_and_all_five_roles():
    with TestClient(create_app(demo_settings()), base_url="https://demo.example.com") as client:
        assert client.get("/manager", follow_redirects=False).headers["location"] == ACCESS_PATH
        assert (
            client.get("/admin/imports", follow_redirects=False).headers["location"] == ACCESS_PATH
        )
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
            ("admin", "Admin One", "Imports"),
            ("engineer", "Engineer One", "My list"),
            ("manager", "Manager One", "Team"),
            ("permit", "Permitting One", "My list"),
            ("vendor", "Vendor One", "My list"),
        ):
            selector = client.get("/login")
            assert selector.text.count('class="user-pick"') == 5
            signed_in = client.post(
                "/login",
                data={"user_id": f"{short_name}.one@example.com", "csrf": csrf_token(selector)},
            )
            assert role in signed_in.text and page_name in signed_in.text
            assert "Switch role" in signed_in.text
            if short_name == "admin":
                assert signed_in.url.path == "/admin/imports"
                imports = client.get("/admin/imports")
                assert imports.status_code == 200 and "Practice the first import" in imports.text
                assert client.get("/admin/lp-updates.csv").status_code == 200
            else:
                assert client.get("/admin/imports").status_code == 403
            home = client.get("/")
            assert "Choose a workspace" in home.text
            assert "AI Analysis" in home.text and "Choose a demo role" in home.text
            assert "Choose a role" in client.get("/login").text
            signed_out = client.post("/logout", data={"csrf": csrf_token(signed_in)})
            assert "Choose a role" in signed_out.text


def test_named_demo_scenarios_are_seeded_and_searchable(clock):
    app = create_app(demo_settings(), clock)
    named = [case for group in SCENARIOS.values() for case in group]
    view = app.state.ctx.view()
    for case in named:
        found = [job for job in view.work_items if job.job_id == case.job_id]
        assert len(found) == (2 if case.duplicates else 1), case.title
        assert all(job.project_title == case.title and job.court == case.court for job in found), (
            case.title
        )
    assert len({job.job_id for job in view.work_items}) == len(named) == 21
    assert len(view.work_items) == 22  # the duplicate has two source rows
    assert not any(issue.code == "BAD_JOB_ID" for issue in view.all_issues)

    with TestClient(app, base_url="https://demo.example.com") as client:
        response = client.get("/demo-scenarios", follow_redirects=False)
        assert response.headers["location"] == ACCESS_PATH
        client.post(
            ACCESS_PATH,
            data={
                "username": "sample-user",
                "password": PASSWORD,
                "csrf": csrf_token(client.get(ACCESS_PATH)),
            },
        )
        page = client.get("/demo-scenarios")
        assert page.status_code == 200 and all(case.title in page.text for case in named)
        report = client.get(
            "/demo-scenarios", params={"q": "North Mill Rejection", "format": "csv"}
        )
        rows = csv.DictReader(io.StringIO(report.content.decode("utf-8-sig"), newline=""))
        assert tuple(rows.fieldnames) == SOURCE_COLUMNS
        (north_mill,) = rows
        assert "missing storm sewer crossing depths" in north_mill["engineering_notes"]
        assert "\n" in north_mill["engineering_notes"]
        assert "Authority comment 2" in north_mill["redline_summary"]
        client.post(
            "/login",
            data={"user_id": "manager.one@example.com", "csrf": csrf_token(client.get("/login"))},
        )
        response = client.get("/find", params={"q": "Copperline Crossing"}, follow_redirects=False)
        copperline = next(case for case in named if case.title == "Copperline Crossing")
        assert response.headers["location"] == f"/items/{copperline.job_id}"
        report = client.get("/find", params={"q": "Moss Landing Duplicate"})
        assert "2 jobs match" in report.text


def test_demo_practice_import_locks_after_success_across_role_and_instance_changes(clock):
    app = create_app(demo_settings(), clock)
    shared = app.state.ctx.view()
    origin = "https://demo.example.com"
    path = "/admin/imports"
    with TestClient(app, base_url=origin) as client:
        client.post(
            ACCESS_PATH,
            data={
                "username": "sample-user",
                "password": PASSWORD,
                "csrf": csrf_token(client.get(ACCESS_PATH)),
            },
        )

        def select_role(name):
            return client.post(
                "/login",
                data={
                    "user_id": f"{name}.one@example.com",
                    "csrf": csrf_token(client.get("/login")),
                },
            )

        select_role("manager")
        assert client.get(f"{path}/sample/valid").status_code == 403
        assert (
            client.post(
                f"{path}/sample/valid", data={"csrf": csrf_token(client.get("/manager"))}
            ).status_code
            == 403
        )
        select_role("admin")
        valid = client.get(f"{path}/sample/valid")
        invalid = client.get(f"{path}/sample/invalid")
        assert valid.status_code == invalid.status_code == 200
        assert valid.headers["Content-Disposition"].startswith("attachment;")
        assert len(valid.json()) == 22
        assert tuple(valid.json()[0]) == SOURCE_COLUMNS

        def upload_sample(contents):
            return client.post(
                path,
                data={"csrf": csrf_token(client.get(path))},
                files={"file": ("synthetic.json", contents, "application/json")},
            )

        unknown = upload_sample(b"[]")
        assert unknown.status_code == 400 and "upload it as-is" in unknown.text
        failed = upload_sample(invalid.content)
        assert failed.status_code == 400 and "1 row lacks required fields" in failed.text
        direct_failure = client.post(
            f"{path}/sample/invalid", data={"csrf": csrf_token(client.get(path))}
        )
        assert (
            direct_failure.status_code == 400
            and "1 row lacks required fields" in direct_failure.text
        )
        assert RECEIPT_COOKIE not in client.cookies
        assert 'name="file"' in client.get(path).text

        success = client.post(f"{path}/sample/valid", data={"csrf": csrf_token(client.get(path))})
        assert success.status_code == 200 and "Practice import locked" in success.text
        assert "Open workflow test scenarios" in success.text
        assert 'name="file"' not in success.text and RECEIPT_COOKIE in client.cookies
        assert upload_sample(valid.content).status_code == 409
        assert (
            client.post(
                f"{path}/sample/valid", data={"csrf": csrf_token(client.get(path))}
            ).status_code
            == 409
        )
        assert app.state.ctx.view().import_id == shared.import_id
        assert app.state.ctx.view().by_key == shared.by_key

        client.post("/logout", data={"csrf": csrf_token(client.get(path))})
        select_role("vendor")
        assert client.get(path).status_code == 403
        client.post("/logout", data={"csrf": csrf_token(client.get("/queue"))})
        select_role("admin")
        assert "Practice import locked" in client.get(path).text

        with TestClient(create_app(demo_settings(), clock), base_url=origin) as restarted:
            restarted.cookies.update(client.cookies)
            locked = restarted.get(path)
            assert locked.status_code == 200 and "Practice import locked" in locked.text
            assert 'name="file"' not in locked.text


def test_demo_role_switch_reopens_the_job_only_when_the_selected_role_can_view_it(clock):
    app = create_app(demo_settings(), clock)
    fixture = {case.title: case.job_id for group in SCENARIOS.values() for case in group}
    with TestClient(app, base_url="https://demo.example.com") as client:
        client.post(
            ACCESS_PATH,
            data={
                "username": "sample-user",
                "password": PASSWORD,
                "csrf": csrf_token(client.get(ACCESS_PATH)),
            },
        )
        client.post(
            "/login",
            data={"user_id": "manager.one@example.com", "csrf": csrf_token(client.get("/login"))},
        )
        for title, expected in (
            ("Brookfield Backbone", f"/items/{fixture['Brookfield Backbone']}"),
            ("West Basin Survey", "/queue"),
        ):
            job = fixture[title]
            page = client.get(f"/items/{job}")
            assert f'name="job" value="{job}"' in page.text
            picker = client.post("/logout", data={"job": job, "csrf": csrf_token(page)})
            assert f'name="job" value="{job}"' in picker.text
            restored = client.post(
                "/login",
                data={
                    "user_id": "vendor.one@example.com",
                    "job": job,
                    "csrf": csrf_token(picker),
                },
                follow_redirects=False,
            )
            assert restored.headers["location"] == expected
            client.post(
                "/login",
                data={
                    "user_id": "manager.one@example.com",
                    "csrf": csrf_token(client.get("/login")),
                },
            )
