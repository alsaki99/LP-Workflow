"""The shared demo kept in a hosted Postgres database (Neon connected to Vercel). Synthetic data only."""

import csv
import io
import re
import secrets
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from cadence import demo, seed
from cadence.settings import Settings
from cadence.store.db import make_engine, make_session_factory
from cadence.store.tables import ImportRow
from cadence.web.app import StartupError, check_startup, create_app
from cadence.web.demo_access import ACCESS_PATH

from .conftest import POSTGRES

PASSWORD = secrets.token_urlsafe(24)
NEEDS_POSTGRES = pytest.mark.skipif(not POSTGRES, reason="set CADENCE_TEST_POSTGRES_URL")


def hosted(**overrides):
    values = {
        "env": "production",
        "auth_mode": "demo",
        "base_url": "https://demo.example.com",
        "database_url": "postgresql://user:pw@example.com/neondb?sslmode=require",
        "email_backend": "disabled",
        "secret_key": "test-signing-key-for-demo",
        "demo_username": "sample-user",
        "demo_password": PASSWORD,
    }
    return Settings(_env_file=None, **(values | overrides))


def test_vercel_neon_variables_are_used_when_ours_is_not_set(monkeypatch):
    for name in ("CADENCE_DATABASE_URL", "DATABASE_URL_UNPOOLED", "DATABASE_URL", "POSTGRES_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@example.com/pooled?sslmode=require")
    assert Settings(_env_file=None).database_url == (
        "postgresql+psycopg://u:p@example.com/pooled?sslmode=require"
    )
    monkeypatch.setenv("DATABASE_URL_UNPOOLED", "postgresql://u:p@example.com/direct")
    assert Settings(_env_file=None).database_url == "postgresql+psycopg://u:p@example.com/direct"
    monkeypatch.setenv("CADENCE_DATABASE_URL", "sqlite:///data/mine.db")
    assert Settings(_env_file=None).database_url == "sqlite:///data/mine.db"


def test_hosted_postgres_demo_defaults_to_the_seed_team_and_daily_imports(monkeypatch):
    monkeypatch.delenv("CADENCE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("CADENCE_IMPORT_MODE", raising=False)
    s = hosted()
    assert s.hosted_seed_demo
    assert s.database_url.startswith("postgresql+psycopg://")
    assert s.config_dir == Path("seed/config") and s.import_mode == "recurring"
    chosen = hosted(config_dir=Path("config"), import_mode="initial")
    assert chosen.config_dir == Path("config") and chosen.import_mode == "initial"
    memory = hosted(database_url="sqlite:///:memory:")
    assert not memory.hosted_seed_demo and memory.config_dir == Path("config")


def test_demo_mode_still_refuses_a_database_file():
    check_startup(hosted())
    with pytest.raises(StartupError, match="hosted Postgres"):
        check_startup(hosted(database_url="sqlite:///data/demo.db"))


@NEEDS_POSTGRES
def test_seed_loads_once_resumes_after_a_cut_and_leaves_other_data_alone(
    monkeypatch, database_url, clock
):
    monkeypatch.setattr(demo, "SEED_PROJECTS", 60)
    monkeypatch.setattr(demo, "SEED_DAYS", 4)
    s = hosted(database_url=database_url)
    sessions = make_session_factory(make_engine(s.database_url))

    real_import = demo.import_file
    real_write = seed.write_exports
    calls = {"n": 0}

    def write_old_files(by_day, out):
        paths = real_write(by_day, out)
        for path in paths:
            # Simulate an earlier seed version with different bytes on the same export day.
            with path.open("a", encoding="utf-8") as file:
                file.write("\n")
        return paths

    def cut_after_two(*args, **kwargs):  # a serverless time limit in the middle of the load
        calls["n"] += 1
        if calls["n"] > 2:
            raise TimeoutError("function timed out")
        return real_import(*args, **kwargs)

    monkeypatch.setattr(demo, "import_file", cut_after_two)
    monkeypatch.setattr(seed, "write_exports", write_old_files)
    with pytest.raises(TimeoutError):
        demo.prepare_hosted_seed(sessions, s, clock)
    monkeypatch.setattr(demo, "import_file", real_import)
    monkeypatch.setattr(seed, "write_exports", real_write)

    assert demo.prepare_hosted_seed(sessions, s, clock) == 2  # carries on with the missing days
    assert demo.prepare_hosted_seed(sessions, s, clock) == 0  # complete: nothing more to do
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(ImportRow)) == 4


@NEEDS_POSTGRES
@pytest.mark.parametrize("mode", ["recurring", "initial"])
def test_hosted_demo_on_postgres_supports_every_role_and_the_selected_workflow(
    monkeypatch, database_url, mode
):
    monkeypatch.setattr(demo, "SEED_PROJECTS", 60)
    monkeypatch.setattr(demo, "SEED_DAYS", 3)
    app = create_app(hosted(database_url=database_url, import_mode=mode))
    with TestClient(app, base_url="https://demo.example.com") as client:
        unlock = client.get(ACCESS_PATH)
        token = re.search(r'name="csrf" value="([^"]+)"', unlock.text).group(1)
        client.post(
            ACCESS_PATH,
            data={"username": "sample-user", "password": PASSWORD, "csrf": token},
        )
        login = client.get("/login")
        assert "Dana Whitfield" in login.text and "Maya Okafor" in login.text
        assert "/demo-scenarios" not in login.text
        for user_id, route, expected in (
            ("kai.anderssen@example.com", "/admin/imports", "Imports"),
            ("maya.okafor@example.com", "/queue", "My list"),
            ("nora.pelletier@example.com", "/queue", "My list"),
            ("alderbrook.vendor@example.com", "/queue", "My list"),
            ("dana.whitfield@example.com", "/board", "Maya Okafor"),
        ):
            login = client.get("/login")
            token = re.search(r'name="csrf" value="([^"]+)"', login.text).group(1)
            assert client.post("/login", data={"user_id": user_id, "csrf": token}).is_success
            page = client.get(route)
            assert page.is_success and expected in page.text
            if route != "/board":
                token = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
                logout = client.post("/logout", data={"csrf": token})
                assert logout.is_success and "Choose a role" in logout.text

        rows = list(csv.reader(io.StringIO(client.get("/manager?format=csv").text)))
        assert len(rows[0]) == 45 and len(rows) >= 61
        # Recurring mode shows a friendly "not available" page; the API still refuses with 409.
        assert client.get("/performance/weekly").status_code == 200
        assert client.get("/api/manager/weekly").status_code == (200 if mode == "initial" else 409)
        assert client.get("/demo-scenarios").status_code == 404
