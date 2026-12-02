"""End to end (handover Chunk 30): generate, import, check queues, evolve, import again,
check events and the 'new since' digest, upload day 3 through the UI, check manager totals
against reconcile. Must run in under 60 seconds and never touch the network."""

import ipaddress
import re
import socket
import time
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from cadence import fixtures_gen
from cadence.digest.backends import FileBackend
from cadence.digest.runner import run_digests
from cadence.reports.reconcile import build_report
from cadence.store.importer import import_file
from cadence.store.tables import EventRow
from cadence.web.app import create_app
from tests.conftest import ADMIN, DAY1, DAY2, DAY3, ENGINEER2, MANAGER, as_user


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    connect = socket.socket.connect
    create_connection = socket.create_connection

    def is_loopback(address):
        if not isinstance(address, tuple) or not address:
            return False
        try:
            return ipaddress.ip_address(address[0]).is_loopback
        except ValueError:
            return False

    def guarded_connect(sock, address):
        if not is_loopback(address):
            raise AssertionError("the end-to-end test must not touch the network")
        return connect(sock, address)

    def guarded_create_connection(address, *args, **kwargs):
        if not is_loopback(address):
            raise AssertionError("the end-to-end test must not touch the network")
        return create_connection(address, *args, **kwargs)

    # Starlette's in-process TestClient uses a loopback socketpair fallback on Windows.
    # Keep that local transport available while rejecting every non-loopback connection.
    monkeypatch.setattr(socket, "create_connection", guarded_create_connection)
    monkeypatch.setattr(socket.socket, "connect", guarded_connect)


def test_whole_journey(settings, clock, sessions, tmp_path):
    started = time.perf_counter()
    d1, d2, d3 = (tmp_path / "x" / n for n in (DAY1, DAY2, DAY3))
    fixtures_gen.write(fixtures_gen.make(300, 21, date(2026, 11, 23)), d1)
    fixtures_gen.evolve_file(d1, d2, 1, 22)
    fixtures_gen.evolve_file(d2, d3, 1, 23)

    # day 1: baseline, queues exist, nothing has history yet
    assert import_file(d1, sessions, clock).status == "ok"
    app = create_app(settings, clock)
    with TestClient(app) as c:
        q1 = as_user(c, ENGINEER2).get("/api/queue").json()
        assert q1["total"] > 0
        with sessions() as s:
            assert s.scalars(select(EventRow)).all() == []

        # day 2: events appear and the digest shows what is new
        assert import_file(d2, sessions, clock).status == "ok"
        app.state.ctx.reader.invalidate()
        with sessions() as s:
            kinds = {e.kind for e in s.scalars(select(EventRow))}
        assert {"ADDED", "STATUS_CHANGED"} <= kinds
        q2 = as_user(c, ENGINEER2).get("/api/queue").json()
        assert q2["data_as_of"] != q1["data_as_of"]

        ctx = app.state.ctx
        out = run_digests(
            sessions,
            ctx.view(),
            ctx.cfg,
            FileBackend(tmp_path / "ob"),
            clock,
            digest_date=date(2026, 11, 24),
            base_url="http://testserver",
            max_items=25,
            sender="cadence@example.com",
            preview=True,
        )
        assert len(out.sent) == 3
        mails = [(tmp_path / "ob" / "2026-11-24" / f"{u}.html").read_text() for u in out.sent]
        assert any("New since last import" in m for m in mails)

        # day 3: the admin uploads through the browser
        page = as_user(c, ADMIN).get("/admin/imports").text
        token = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
        with open(d3, "rb") as f:
            r = c.post("/admin/imports", data={"csrf": token}, files={"file": (DAY3, f)})
        assert r.status_code == 200 and "Imported" in r.text

        # manager totals reconcile with the report
        summary = as_user(c, MANAGER).get("/api/manager/summary").json()
        rep = build_report(ctx.view(), ctx.cfg.markets, ctx.clock.today())
        assert rep.problems == []
        for court, n in summary["totals"].items():
            if court != "items":
                assert rep.get("court", court) == n
        assert summary["data_as_of"].startswith("2026-11-25")
        for row in summary["engineers"]:
            q = as_user(c, row["user_id"]).get("/api/queue").json()
            assert q["total"] == row["actions"]

    assert time.perf_counter() - started < 60
