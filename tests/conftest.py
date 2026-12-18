"""Shared fixtures. Everything uses synthetic data and a fixed clock."""

from __future__ import annotations

import os
import shutil
import uuid
from datetime import date, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cadence import fixtures_gen
from cadence.core.clock import BUSINESS_TZ, FixedClock
from cadence.rules.config import load_config
from cadence.settings import Settings
from cadence.store.db import create_all, make_engine, make_session_factory
from cadence.store.importer import import_file
from cadence.web.app import create_app

ROOT = Path(__file__).resolve().parents[1]
SMALL = ROOT / "tests" / "fixtures" / "small_export.json"
NOW = datetime(2026, 11, 24, 10, 0, tzinfo=BUSINESS_TZ)
DAY1 = "engineering_editor-11-23-2026_09_00_00.json"
DAY2 = "engineering_editor-11-24-2026_09_00_00.json"
DAY3 = "engineering_editor-11-25-2026_09_00_00.json"

ENGINEER = "engineer.one@example.com"
ENGINEER2 = "engineer.two@example.com"
ENGINEER3 = "engineer.three@example.com"
MANAGER = "manager.one@example.com"
PERMITTING = "permit.one@example.com"
ADMIN = "admin.one@example.com"


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock(NOW)


POSTGRES = os.environ.get(
    "CADENCE_TEST_POSTGRES_URL"
)  # e.g. postgresql+psycopg://user:pw@host/postgres


@pytest.fixture
def database_url(tmp_path):
    """SQLite by default. With CADENCE_TEST_POSTGRES_URL set, every test gets its own throwaway
    Postgres database, so the whole suite can run against the real production database."""
    if not POSTGRES:
        yield f"sqlite:///{tmp_path / 'test.db'}"
        return
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    base = make_url(POSTGRES)
    name = f"t_{uuid.uuid4().hex[:16]}"
    admin = create_engine(base, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'CREATE DATABASE "{name}"'))
    yield base.set(database=name).render_as_string(hide_password=False)
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture
def settings(tmp_path, database_url) -> Settings:
    return Settings(
        _env_file=None,
        env="test",
        auth_mode="none",
        import_mode="recurring",  # existing snapshot reconciliation tests exercise this mode
        secret_key="test-secret-key-0123456789",
        database_url=database_url,
        config_dir=ROOT / "config",
        data_dir=tmp_path / "data",
        outbox_dir=tmp_path / "outbox",
        base_url="http://testserver",
    )


@pytest.fixture
def sessions(settings):
    engine = make_engine(settings.database_url)
    create_all(engine)
    yield make_session_factory(engine)
    engine.dispose()


@pytest.fixture
def cfg():
    return load_config(ROOT / "config")


@pytest.fixture
def days(tmp_path) -> dict[str, Path]:
    """Three consecutive synthetic days on disk with realistic file names."""
    d1, d2, d3 = (tmp_path / "in" / n for n in (DAY1, DAY2, DAY3))
    fixtures_gen.write(fixtures_gen.make(120, 11, date(2026, 11, 23), osp=False), d1)
    fixtures_gen.evolve_file(d1, d2, 1, 12, osp=False)
    fixtures_gen.evolve_file(d2, d3, 1, 13, osp=False)
    return {"d1": d1, "d2": d2, "d3": d3}


@pytest.fixture
def small_file(tmp_path) -> Path:
    p = tmp_path / DAY1
    shutil.copy(SMALL, p)
    return p


@pytest.fixture
def loaded(sessions, clock, days):
    """Database with days 1 and 2 imported."""
    for k in ("d1", "d2"):
        out = import_file(days[k], sessions, clock)
        assert out.status == "ok", out.message
    return sessions


@pytest.fixture
def app(settings, clock, loaded):
    return create_app(settings, clock)


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


def as_user(client: TestClient, uid: str) -> TestClient:
    client.headers["x-cadence-test-user"] = uid
    return client
