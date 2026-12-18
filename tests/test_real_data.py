"""Real-data readiness: data mode, people in the database, back up / clear / restore.

Everything here is synthetic. SQLite always; Postgres too when CADENCE_TEST_POSTGRES_URL is set.
"""

from __future__ import annotations

import io
import json
import logging
import re
import secrets
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from typer.testing import CliRunner

from cadence import demo
from cadence.cli import app as cli_app
from cadence.core.clock import FixedClock
from cadence.services import ConfigProvider
from cadence.settings import Settings, get_settings
from cadence.store import backup as bk
from cadence.store import db
from cadence.store.importer import import_file
from cadence.store.people import DbPeople
from cadence.store.tables import (
    Base,
    ImportRow,
    MarketChangeRow,
    PersonRow,
)
from cadence.web.app import StartupError, check_startup, create_app

from .conftest import ADMIN, DAY1, ENGINEER, NOW, POSTGRES, ROOT

GATE = secrets.token_urlsafe(18)
NAMES = "Real Person"  # never a real name: these are invented placeholders
CSV = (
    "email,name,title,roles,markets,vendor\n"
    "boss@example.org,Boss One,Director,admin;manager,,\n"
    "eng.a@example.org,Engineer A,,engineer,MKTX1:primary;MKTY1:backup,\n"
    "eng.b@example.org,Engineer B,,engineer,MKTX1,\n"
    "permit@example.org,Permit P,,permitting,MKTX1,\n"
    "vend@example.org,Vendor V,,vendor,,Vendor Co\n"
)


@pytest.fixture(params=["sqlite", "postgres"])
def url(request, tmp_path):
    """A freshly migrated empty database of each kind."""
    if request.param == "sqlite":
        target = f"sqlite:///{tmp_path / 'real.db'}"
        db.upgrade(target)
        yield target
        return
    if not POSTGRES:
        pytest.skip("set CADENCE_TEST_POSTGRES_URL")
    base = make_url(POSTGRES)
    name = f"t_{uuid.uuid4().hex[:16]}"
    admin = create_engine(base, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'CREATE DATABASE "{name}"'))
    target = base.set(database=name).render_as_string(hide_password=False)
    db.upgrade(target)
    yield target
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture
def opening(tmp_path) -> Path:
    """A synthetic opening export."""
    path = tmp_path / "in" / DAY1
    rows = [
        {
            "objectid": 1000 + i,
            "permitname": f"MKTA1.A01.001.{i:04d}.A",
            "status": "Engineering Received",
            "permitstatus": "Not Started",
            "market": "MKTA1",
            "engineering_vendor": "Vendor A",
            "engineering_received": "2026-11-23",
        }
        for i in range(1, 31)
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows))
    return path


def make_settings(tmp_path, url, **overrides) -> Settings:
    values = {
        "env": "test",
        "auth_mode": "none",
        "import_mode": "initial",
        "secret_key": "test-secret-key-0123456789",
        "database_url": url,
        "config_dir": ROOT / "config",
        "data_dir": tmp_path / "data",
        "outbox_dir": tmp_path / "outbox",
        "base_url": "http://testserver",
    }
    return Settings(_env_file=None, **(values | overrides))


@pytest.fixture
def stack(url, tmp_path):
    settings = make_settings(tmp_path, url)
    engine = db.make_engine(url)
    yield settings, engine, db.make_session_factory(engine)
    engine.dispose()


def csrf_of(html: str) -> str:
    m = re.search(r'name="csrf" value="([^"]+)"', html)
    assert m, "no csrf token on page"
    return m.group(1)


def web(settings, as_user=ADMIN, clock=None):
    app = create_app(settings, clock or FixedClock(NOW))
    client = TestClient(app)
    client.headers["x-cadence-test-user"] = as_user
    return client


def counts(engine) -> dict[str, int]:
    with engine.connect() as c:
        return {
            t.name: c.execute(select(func.count()).select_from(t)).scalar_one()
            for t in Base.metadata.sorted_tables
            if t.name not in bk.KEEP
        }


def load_something(settings, sessions, opening):
    """An opening import, a person version and market changes: rows in many tables."""
    clock = FixedClock(NOW)
    out = import_file(opening, sessions, clock, initial_only=True)
    assert out.status == "ok", out.message
    with sessions.begin() as s:
        s.add(
            PersonRow(
                email="x@example.org",
                name=NAMES,
                roles="admin",
                active=True,
                source="manual",
                changed_by="t",
                changed_at=NOW,
            )
        )
        s.add(
            MarketChangeRow(
                kind="market",
                market="MKTX1",
                name="X",
                source="manager",
                changed_by="t",
                changed_at=NOW,
            )
        )


# ---- data mode ---------------------------------------------------------------------------------


def test_real_mode_refuses_an_in_memory_database(tmp_path):
    s = make_settings(tmp_path, "sqlite:///:memory:", data_mode="real")
    with pytest.raises(StartupError, match="keeps its data"):
        check_startup(s)
    demo_memory = make_settings(
        tmp_path,
        "sqlite://",
        data_mode="real",
        auth_mode="demo",
        env="dev",
        email_backend="disabled",
    )
    with pytest.raises(StartupError, match="keeps its data"):
        check_startup(demo_memory)


def test_real_mode_is_never_the_hosted_seed_demo(tmp_path):
    hosted = dict(
        auth_mode="demo",
        env="production",
        base_url="https://x.example.com",
        email_backend="disabled",
        demo_username="u",
        demo_password="p",
    )
    s = make_settings(tmp_path, "postgresql://u:p@example.com/db", data_mode="real", **hosted)
    assert s.real_data and not s.hosted_seed_demo and not s.demo_workspace
    assert s.config_dir == ROOT / "config" and s.import_mode == "initial"
    check_startup(s)  # a real database behind the demo password gate is allowed
    synthetic = make_settings(tmp_path, "postgresql://u:p@example.com/db", **hosted)
    assert synthetic.hosted_seed_demo and synthetic.demo_workspace


def test_real_mode_never_seeds_and_refuses_the_generators(stack, tmp_path, clock):
    settings = make_settings(tmp_path, stack[0].database_url, data_mode="real")
    _, engine, sessions = stack
    with pytest.raises(RuntimeError, match="never loaded"):
        demo.prepare_hosted_seed(sessions, settings, clock)
    with pytest.raises(RuntimeError, match="never loaded"):
        demo.seed_demo_state(sessions, settings, clock)
    client = web(settings)  # migrates, loads nothing
    assert client.get("/health").json()["latest_import"] is None
    with sessions() as s:
        assert s.scalar(select(func.count()).select_from(ImportRow)) == 0
    page = client.get("/admin/imports")
    assert "Live data" in page.text and "Practice the first import" not in page.text
    assert client.get("/demo-scenarios").status_code == 404
    assert client.get("/admin/imports/sample/valid").status_code == 404
    assert (
        "Live data"
        not in web(make_settings(tmp_path, settings.database_url)).get("/admin/imports").text
    )


def test_real_mode_cli_refuses_synthetic_records(tmp_path, monkeypatch, url):
    for k, v in {
        "CADENCE_ENV": "test",
        "CADENCE_AUTH_MODE": "none",
        "CADENCE_DATA_MODE": "real",
        "CADENCE_DATABASE_URL": url,
        "CADENCE_DATA_DIR": str(tmp_path / "data"),
    }.items():
        monkeypatch.setenv(k, v)
    get_settings.cache_clear()
    try:
        out = CliRunner().invoke(cli_app, ["seed", "records"])
        assert out.exit_code == 1 and "CADENCE_DATA_MODE=real" in out.output
    finally:
        get_settings.cache_clear()


# ---- people ------------------------------------------------------------------------------------


def upload(client, body: str, *, token=None):
    page = client.get("/admin/people")
    return client.post(
        "/admin/people/upload",
        data={"csrf": token or csrf_of(page.text)},
        files={"file": ("people.csv", io.BytesIO(body.encode()), "text/csv")},
    )


def confirm_form(html: str) -> dict:
    return {
        "csrf": csrf_of(html),
        "payload": re.search(r'name="payload" value="([^"]*)"', html)
        .group(1)
        .replace("&#34;", '"'),
        "digest": re.search(r'name="digest" value="([^"]*)"', html).group(1),
    }


def test_people_csv_preview_then_confirm(stack, tmp_path):
    settings, engine, sessions = stack
    client = web(settings)
    page = upload(client, CSV)
    assert page.status_code == 200 and "Check the file" in page.text
    assert "<strong>5</strong> new" in page.text and "MKTX1 (primary)" in page.text
    with sessions() as s:  # a preview saves nothing
        assert s.scalar(select(func.count()).select_from(PersonRow)) == 0
    assert "eng.a@example.org" not in {u for u in client.app.state.ctx.cfg.users.users}
    done = client.post(
        "/admin/people/confirm", data=confirm_form(page.text), follow_redirects=False
    )
    assert done.status_code == 303
    ctx = client.app.state.ctx
    users = ctx.cfg.users.users
    assert set(users) == {
        "boss@example.org",
        "eng.a@example.org",
        "eng.b@example.org",
        "permit@example.org",
        "vend@example.org",
    }  # the database replaces the placeholder people entirely
    assert (
        users["vend@example.org"].vendor == "Vendor Co"
        and users["boss@example.org"].title == "Director"
    )
    markets = ctx.cfg.markets  # empty seed: the markets only exist in the database
    assert not markets.markets
    base = ctx.view().base_markets
    assert base.markets["MKTX1"].engineers == ("eng.a@example.org", "eng.b@example.org")
    assert base.markets["MKTX1"].permitting == ("permit@example.org",)
    assert base.markets["MKTY1"].engineers == ("eng.a@example.org",)
    # the old placeholder admin can no longer act; the new admin can
    again = web(settings, "boss@example.org")
    assert again.get("/admin/people").status_code == 200
    assert web(settings, ADMIN).get("/admin/people", follow_redirects=False).status_code in (
        303,
        401,
        403,
    )
    # uploading the same file again changes nothing, an edit adds one version
    second = upload(again, CSV)
    assert "<strong>0</strong> new" in second.text and "<strong>5</strong> unchanged" in second.text
    edited = CSV.replace("Engineer B", "Engineer Bee")
    third = upload(again, edited)
    assert "<strong>1</strong> changed" in third.text
    again.post("/admin/people/confirm", data=confirm_form(third.text))
    with sessions() as s:
        versions = list(s.scalars(select(PersonRow).where(PersonRow.email == "eng.b@example.org")))
    assert [v.name for v in versions] == ["Engineer B", "Engineer Bee"]
    assert again.app.state.ctx.cfg.users.get("eng.b@example.org").name == "Engineer Bee"


def test_people_csv_row_errors_save_nothing(stack):
    settings, _, sessions = stack
    client = web(settings)
    bad = (
        "email,name,title,roles,markets,vendor\n"
        "boss@example.org,Boss,,admin,,\n"
        "not-an-email,Nobody,,engineer,,\n"
        "eng@example.org,Eng,,wizard,,\n"
        "v@example.org,V,,vendor,,\n"
        "e2@example.org,E2,,engineer,bad code,\n"
        "e3@example.org,E3,,permitting,MKTA1:primary,\n"
        "boss@example.org,Boss again,,admin,,\n"
    )
    page = upload(client, bad)
    assert page.status_code == 400 and "Nothing was saved" in page.text
    for expected in (
        "needs a valid email",
        "unknown wizard",
        "needs a vendor name",
        "is not a market code",
        "only engineers can be primary",
        "already on line 2",
    ):
        assert expected in page.text
    assert 'name="payload"' not in page.text  # there is nothing to confirm
    with sessions() as s:
        assert s.scalar(select(func.count()).select_from(PersonRow)) == 0
    for body, why in (
        ("email,name\nx@example.org,X\n", "missing column"),
        ("email,name,roles,extra\nx@example.org,X,admin,1\n", "unknown column"),
        ("", "empty"),
    ):
        out = upload(client, body)
        assert out.status_code == 400 and why in out.text


def test_people_csv_needs_an_admin_and_confirm_is_checked(stack):
    settings, _, sessions = stack
    client = web(settings)
    page = upload(client, "email,name,roles\neng@example.org,Eng,engineer\n")
    assert page.status_code == 400 and "nobody who can sign in as an admin" in page.text
    good = upload(client, CSV)
    form = confirm_form(good.text)
    assert client.post("/admin/people/confirm", data=form | {"csrf": "bad"}).status_code == 400
    assert client.post("/admin/people/confirm", data=form | {"digest": "x"}).status_code == 409
    with sessions() as s:
        assert s.scalar(select(func.count()).select_from(PersonRow)) == 0


def test_people_pages_are_admin_only_and_csrf_checked(stack):
    settings, _, sessions = stack
    engineer = web(settings, ENGINEER)
    assert engineer.get("/admin/people").status_code == 403
    assert engineer.get("/admin/data").status_code == 403
    assert engineer.post(
        "/admin/data/clear", data={"confirm": "CLEAR", "csrf": "x"}
    ).status_code in (
        400,
        403,
    )
    admin = web(settings)
    form = {"email": "n@example.org", "name": "N", "roles": ["admin"]}
    assert (
        admin.post("/admin/people/save", data=form | {"adding": "1", "csrf": "x"}).status_code
        == 400
    )
    token = csrf_of(admin.get("/admin/people").text)
    ok = admin.post(
        "/admin/people/save", data=form | {"adding": "1", "csrf": token}, follow_redirects=False
    )
    assert ok.status_code == 303


def test_manual_add_edit_and_deactivate_keep_history_and_an_admin(stack):
    settings, _, sessions = stack
    client = web(settings)
    token = csrf_of(client.get("/admin/people").text)
    add = lambda **f: client.post(  # noqa: E731
        "/admin/people/save", data={"csrf": token, "adding": "1", **f}, follow_redirects=False
    )
    assert add(email="first@example.org", name="First", roles=["engineer"]).status_code == 400
    assert add(email="a@example.org", name="A", roles=["admin"]).status_code == 303
    client.headers["x-cadence-test-user"] = "a@example.org"  # the database list is now the list
    assert add(email="a@example.org", name="A", roles=["admin"]).status_code == 400  # duplicate
    assert add(email="e@example.org", name="E", roles=["engineer"]).status_code == 303
    edit = client.post(
        "/admin/people/save",
        data={
            "csrf": token,
            "email": "e@example.org",
            "name": "E2",
            "roles": ["engineer", "permitting"],
        },
        follow_redirects=False,
    )
    assert edit.status_code == 303
    me = web(settings, "a@example.org")
    t2 = csrf_of(me.get("/admin/people").text)
    off = lambda who: me.post(  # noqa: E731
        "/admin/people/active",
        data={"csrf": t2, "email": who, "active": "0"},
        follow_redirects=False,
    )
    assert off("a@example.org").status_code == 400  # not yourself, and not the last admin
    assert off("e@example.org").status_code == 303
    users = me.app.state.ctx.cfg.users.users
    assert "e@example.org" not in users and "a@example.org" in users
    with sessions() as s:
        rows = list(s.scalars(select(PersonRow).where(PersonRow.email == "e@example.org")))
    assert [(r.name, r.active) for r in rows] == [("E", True), ("E2", True), ("E2", False)]
    page = me.get("/admin/people/edit", params={"email": "e@example.org"})
    assert page.status_code == 200 and "Edit E2" in page.text
    # the people table is append-only on the database as well
    with sessions.begin() as s, pytest.raises(Exception, match="append-only"):
        s.execute(text("UPDATE people SET name = 'x'"))


def test_database_people_override_the_config_files(stack):
    _, engine, sessions = stack
    provider = ConfigProvider(ROOT / "config", DbPeople(sessions))
    assert provider.get().users.get(ADMIN) is not None  # config until the database has people
    assert provider.get().markets.markets
    with sessions.begin() as s:
        s.add(
            PersonRow(
                email="only@example.org",
                name="Only",
                roles="admin,manager",
                active=True,
                source="manual",
                changed_by="t",
                changed_at=NOW,
            )
        )
    cfg = provider.get()
    assert list(cfg.users.users) == ["only@example.org"] and not cfg.markets.markets
    with sessions.begin() as s:
        s.add(
            PersonRow(
                email="only@example.org",
                name="Only",
                roles="admin",
                active=False,
                source="manual",
                changed_by="t",
                changed_at=NOW,
            )
        )
    assert not provider.get().users.users  # the newest version is the person


# ---- back up, clear, restore -------------------------------------------------------------------


def clear(stack, tmp_path, now=NOW):
    settings, engine, sessions = stack
    return bk.backup_and_clear(
        engine, sessions, actor="t@example.org", now=now, backup_dir=tmp_path / "backups"
    )


def test_backup_and_clear_copies_counts_exactly_and_keeps_the_schema(stack, opening, tmp_path):
    settings, engine, sessions = stack
    load_something(settings, sessions, opening)
    before = counts(engine)
    assert (
        before["snapshot_records"] > 0 and before["people"] == 1 and before["market_changes"] == 1
    )
    done = clear(stack, tmp_path)
    assert done.counts == before
    assert not any(counts(engine).values())  # every application table is empty
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM alembic_version")).scalar_one() == 1
    [listed] = bk.list_backups(sessions)
    assert listed.name == done.name == "backup_20261124_1000" and listed.counts == before
    if engine.dialect.name == "postgresql":
        with engine.connect() as c:
            copy = {
                r[0]: c.execute(text(f'SELECT count(*) FROM "{done.name}"."{r[0]}"')).scalar_one()
                for r in c.execute(
                    text("SELECT table_name FROM information_schema.tables WHERE table_schema=:s"),
                    {"s": done.name},
                )
            }
        assert copy.pop("alembic_version") == 1 and copy == before
    else:
        assert (tmp_path / "backups" / f"{done.name}.db").exists()
    # the append-only protection survived the clearing
    load_something(settings, sessions, opening)
    with pytest.raises(Exception, match="append-only"), sessions.begin() as s:
        s.execute(text("UPDATE market_changes SET name = 'y'"))
    with pytest.raises(Exception, match="append-only"), sessions.begin() as s:
        s.execute(text("DELETE FROM people"))
    # ids start again
    assert counts(engine)["people"] == 1
    # a second backup in the same minute gets its own name
    assert clear(stack, tmp_path).name == "backup_20261124_1000_2"


def test_a_fresh_opening_import_is_accepted_after_clearing(stack, opening, tmp_path):
    settings, engine, sessions = stack
    client = web(settings)
    token = csrf_of(client.get("/admin/imports").text)
    send = lambda: client.post(  # noqa: E731
        "/admin/imports",
        data={"csrf": csrf_of(client.get("/admin/imports").text)},
        files={"file": (opening.name, opening.read_bytes(), "application/json")},
    )
    assert token and send().status_code == 200
    assert send().status_code == 409  # the opening import is done
    clear(stack, tmp_path)
    client.app.state.ctx.reader.invalidate()
    out = send()
    assert out.status_code == 200 and "Imported" in out.text
    with sessions() as s:
        assert s.scalar(select(func.count()).select_from(ImportRow)) == 1


def test_restore_round_trip(stack, opening, tmp_path):
    settings, engine, sessions = stack
    load_something(settings, sessions, opening)
    before = counts(engine)
    done = clear(stack, tmp_path)
    assert not any(counts(engine).values())
    later = NOW.replace(hour=11)
    restore = lambda at: bk.restore(  # noqa: E731
        engine, sessions, done.name, actor="t@example.org", now=at, backup_dir=tmp_path / "backups"
    )
    assert restore(later) == before and counts(engine) == before
    assert [b.name for b in bk.list_backups(sessions)] == [done.name]  # nothing was there to lose
    # restoring over a non-empty database first saves what was there
    assert restore(later.replace(hour=12)) == before and counts(engine) == before
    listed = bk.list_backups(sessions)
    assert [(b.name, b.kind) for b in listed] == [
        ("backup_20261124_1200", "pre-restore"),
        (done.name, "clear"),
    ]
    assert listed[0].counts == before
    # ids carry on after the restore (sequences were set)
    with sessions.begin() as s:
        s.add(
            PersonRow(
                email="n@example.org",
                name="N",
                roles="admin",
                active=True,
                source="manual",
                changed_by="t",
                changed_at=NOW,
            )
        )
    assert counts(engine)["people"] == before["people"] + 1
    with pytest.raises(bk.BackupError, match="not in the list"):
        bk.restore(
            engine, sessions, "backup_20200101_0000", actor="t", now=later, backup_dir=tmp_path
        )
    with pytest.raises(bk.BackupError, match="not a backup name"):
        bk.restore(
            engine,
            sessions,
            'x"; DROP TABLE imports; --',
            actor="t",
            now=later,
            backup_dir=tmp_path,
        )


def test_data_page_needs_typed_confirmation_and_never_logs_data(stack, opening, tmp_path, caplog):
    settings, engine, sessions = stack
    load_something(settings, sessions, opening)
    client = web(settings, "x@example.org")  # the person load_something put in the database
    before = counts(engine)
    page = client.get("/admin/data")
    assert page.status_code == 200 and "Back up and clear" in page.text
    for wrong in ("", "clear", "CLEAR!"):
        out = client.post("/admin/data/clear", data={"csrf": csrf_of(page.text), "confirm": wrong})
        assert out.status_code == 400 and "Type CLEAR" in out.text
    assert (
        client.post("/admin/data/clear", data={"csrf": "bad", "confirm": "CLEAR"}).status_code
        == 400
    )
    assert counts(engine) == before
    with caplog.at_level(logging.DEBUG):
        done = client.post(
            "/admin/data/clear",
            data={"csrf": csrf_of(page.text), "confirm": "CLEAR"},
            follow_redirects=False,
        )
    assert done.status_code == 303 and not any(counts(engine).values())
    client.headers["x-cadence-test-user"] = ADMIN  # people are back to the configuration files
    log_text = caplog.text
    assert "backup taken" in log_text and "x@example.org" not in log_text and NAMES not in log_text
    assert "t@example.org" not in log_text
    listing = client.get("/admin/data")
    [backup] = bk.list_backups(sessions)
    assert backup.name in listing.text and "Restore this backup" in listing.text
    bad = client.post(
        "/admin/data/restore",
        data={"csrf": csrf_of(listing.text), "name": backup.name, "confirm": "yes"},
    )
    assert bad.status_code == 400 and not any(counts(engine).values())
    ok = client.post(
        "/admin/data/restore",
        data={"csrf": csrf_of(listing.text), "name": backup.name, "confirm": "RESTORE"},
        follow_redirects=False,
    )
    assert ok.status_code == 303 and counts(engine) == before
    assert client.app.state.ctx.view().import_id  # the loaded jobs are visible again


def test_clear_cli_needs_the_word(tmp_path, monkeypatch, url, opening):
    for k, v in {
        "CADENCE_ENV": "test",
        "CADENCE_AUTH_MODE": "none",
        "CADENCE_DATABASE_URL": url,
        "CADENCE_DATA_DIR": str(tmp_path / "data"),
    }.items():
        monkeypatch.setenv(k, v)
    get_settings.cache_clear()
    try:
        engine = db.make_engine(url)
        sessions = db.make_session_factory(engine)
        load_something(None, sessions, opening)
        runner = CliRunner()
        assert runner.invoke(cli_app, ["data", "backup-and-clear"]).exit_code == 1
        assert (
            runner.invoke(cli_app, ["data", "backup-and-clear", "--confirm", "clear"]).exit_code
            == 1
        )
        assert counts(engine)["people"] == 1
        out = runner.invoke(cli_app, ["data", "backup-and-clear", "--confirm", "CLEAR"])
        assert out.exit_code == 0, out.output
        assert "x@example.org" not in out.output and NAMES not in out.output
        assert not any(counts(engine).values())
        assert "rows" in runner.invoke(cli_app, ["data", "backups"]).output
        engine.dispose()
    finally:
        get_settings.cache_clear()


def sign_in(client, user_id):
    token = csrf_of(client.get("/login").text)
    assert client.post("/login", data={"user_id": user_id, "csrf": token}).is_success


def test_demo_workspace_has_neither_page(tmp_path):
    s = Settings(
        _env_file=None,
        env="test",
        auth_mode="demo",
        database_url="sqlite://",
        secret_key="test-secret-key-0123456789",
        email_backend="disabled",
        config_dir=ROOT / "config",
        data_dir=tmp_path / "data",
    )
    with TestClient(create_app(s)) as client:
        sign_in(client, ADMIN)
        for path in ("/admin/people", "/admin/data"):
            assert client.get(path).status_code == 404
        assert "/admin/people" not in client.get("/admin/imports").text


@pytest.mark.skipif(not POSTGRES, reason="set CADENCE_TEST_POSTGRES_URL")
def test_hosted_real_mode_on_postgres_keeps_the_password_gate_and_loads_nothing(url, tmp_path):
    if not url.startswith("postgresql"):
        pytest.skip("Postgres only")
    s = make_settings(
        tmp_path,
        url,
        data_mode="real",
        auth_mode="demo",
        env="production",
        base_url="https://live.example.com",
        email_backend="disabled",
        demo_username="gate-user",
        demo_password=GATE,
    )
    with TestClient(create_app(s), base_url="https://live.example.com") as client:
        assert client.get("/", follow_redirects=False).headers["location"] == "/demo-access"
        token = csrf_of(client.get("/demo-access").text)
        client.post(
            "/demo-access",
            data={"username": "gate-user", "password": GATE, "csrf": token},
        )
        login = client.get("/login")
        assert "Choose your name" in login.text and "Live data" in login.text
        sign_in(client, ADMIN)  # the setup admin from config/, until people are added
        page = client.get("/admin/data")
        assert page.status_code == 200 and "Live data" in page.text
        assert client.get("/health").json()["latest_import"] is None
