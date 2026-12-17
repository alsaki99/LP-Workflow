"""The engineer board: one column per engineer, cards earliest due first (docs/RUNBOOK.md)."""

import re
from datetime import date, datetime

from cadence.core.clock import FixedClock
from cadence.rules.aging import add_business_days
from cadence.rules.workitems import build_work_items
from cadence.web.queries import BOARD_COURTS, engineer_board
from cadence.workflow.logic import finish
from cadence.workflow.model import Forecast, WorkflowRecords
from tests.conftest import ENGINEER, ENGINEER2, MANAGER, as_user
from tests.test_rules import RULES, item

NOW = FixedClock(datetime(2026, 11, 24, 12))


def board(client, qs=""):
    r = as_user(client, MANAGER).get(f"/api/manager/board{qs}")
    assert r.status_code == 200
    return r.json()


def open_items(client):
    items = as_user(client, MANAGER).get("/api/queue", params={"court": "any"}).json()["items"]
    return [i for i in items if i["court"] in BOARD_COURTS]


# ---- due dates -------------------------------------------------------------------------------


def test_due_on_is_start_plus_threshold_in_business_days(cfg):
    it = item(
        1,
        "MKTA1.A01.001.0001.A",
        status="Engineering Received",
        engineering_received=date(2026, 11, 20),  # a Friday
    )
    (w,) = build_work_items([it], RULES, cfg.markets, NOW).items
    assert w.age_unit == "business_days" and w.stale_days == 2
    assert (
        w.due_on == add_business_days(date(2026, 11, 20), 2, RULES.holidays) == date(2026, 11, 24)
    )
    assert w.is_stale is (NOW.today() > w.due_on) is False
    later = FixedClock(datetime(2026, 11, 25, 12))
    (w2,) = build_work_items([it], RULES, cfg.markets, later).items
    assert w2.is_stale and later.today() > w2.due_on


def test_due_on_uses_calendar_days_and_is_none_without_a_clock(cfg):
    prog = item(
        2,
        "MKTA1.A01.001.0002.A",
        status="Engineering in Progress",
        engineering_in_progress=date(2026, 10, 1),
    )
    done = item(3, "MKTA1.A01.001.0003.A", status="Engineering Approved", permit="Closed")
    ws = {w.objectid: w for w in build_work_items([prog, done], RULES, cfg.markets, NOW).items}
    p = ws[2]
    assert p.age_unit == "calendar_days"
    assert (p.due_on - date(2026, 10, 1)).days == p.stale_days
    assert p.is_stale == (NOW.today() > p.due_on)
    assert ws[3].age_basis == "none" and ws[3].due_on is None


def test_due_on_and_is_stale_agree_on_the_export(client):
    items = as_user(client, MANAGER).get("/api/queue", params={"court": "any"}).json()["items"]
    today = date(2026, 11, 24)
    for i in items:
        if i["due_on"] and i["court"] != "vendor":
            assert i["is_stale"] == (today > date.fromisoformat(i["due_on"])), i["job_key"]


def test_vendor_forecast_overrides_the_due_date(cfg):
    it = item(
        4,
        "MKTA1.A01.001.0004.A",
        status="Engineering Redline",
        permit="Permit Rejected",
        internal_redline=date(2026, 11, 2),
    )
    (w,) = build_work_items([it], RULES, cfg.markets, NOW).items
    assert w.court == "vendor" and w.due_on is not None
    promised = date(2026, 12, 4)
    f = Forecast(
        1, it.job_key, it.status, it.permit_status, promised, "vendor", datetime(2026, 11, 23, 9)
    )
    (out,) = finish(
        [w], {it.job_key: it}, WorkflowRecords(forecasts=[f]), {}, {}, NOW.today(), cfg.markets
    )
    assert out.vendor_forecast == promised and out.due_on == promised
    assert out.is_stale is False


# ---- access ----------------------------------------------------------------------------------


def test_engineers_cannot_open_the_board(client):
    assert as_user(client, ENGINEER).get("/board").status_code == 403
    assert as_user(client, ENGINEER).get("/api/manager/board").status_code == 403
    assert as_user(client, MANAGER).get("/board").status_code == 200


def test_nav_shows_board_only_to_managers(client):
    assert 'href="/board"' in as_user(client, MANAGER).get("/manager").text
    assert 'href="/board"' not in as_user(client, ENGINEER).get("/").text


# ---- the numbers -----------------------------------------------------------------------------


def test_every_open_job_appears_once(client):
    b = board(client)
    keys = [c["job_key"] for col in b["columns"] for c in col["cards"]]
    assert len(keys) == len(set(keys))
    assert sorted(keys) == sorted(i["job_key"] for i in open_items(client))
    assert b["total"] == len(keys)


def test_card_sits_in_its_primary_engineers_column(client):
    b = board(client)
    primary = {
        i["job_key"]: (i["assignees"] or i["watchers"] or [None])[0] for i in open_items(client)
    }
    for col in b["columns"]:
        for card in col["cards"]:
            want = primary[card["job_key"]]
            assert (want if want else "unassigned") == col["id"]


def test_tallies_equal_card_counts(client):
    for qs in ("", "?court=vendor", "?late_only=true", "?market=MKTB1"):
        for col in board(client, qs)["columns"]:
            for c in BOARD_COURTS:
                assert col["tally"][c] == sum(1 for k in col["cards"] if k["court"] == c)
            assert col["total"] == len(col["cards"]) == sum(col["tally"].values())
            assert col["late"] == sum(1 for k in col["cards"] if k["is_stale"])


def test_columns_are_engineers_by_name_then_unassigned(client):
    cols = board(client)["columns"]
    names = [c["name"] for c in cols if c["id"] != "unassigned"]
    assert names == sorted(names)
    assert {ENGINEER, ENGINEER2} <= {c["id"] for c in cols}
    # the demo's MKTZZ has no engineer, so its jobs land in the last column
    assert cols[-1]["id"] == "unassigned" and cols[-1]["name"] == "Unassigned"
    assert "MKTZZ" in {k["market"] for k in cols[-1]["cards"]}
    assert [c["id"] for c in cols].count("unassigned") == 1


def test_markets_come_from_the_markets_page(client):
    cols = {c["id"]: c for c in board(client)["columns"]}
    assert "MKTA1" in cols[ENGINEER]["markets"]
    assert "MKTB1" in cols[ENGINEER2]["markets"]


def test_cards_are_sorted_by_due_date(client):
    for col in board(client)["columns"]:
        dues = [k["due_on"] for k in col["cards"]]
        dated = [d for d in dues if d]
        assert dated == sorted(dated)
        assert dues == dated + [None] * (len(dues) - len(dated))  # no date last


def test_filters_narrow_cards_and_tallies(client):
    full = {c["id"]: c for c in board(client)["columns"]}
    vendor = board(client, "?court=vendor")
    assert vendor["total"] > 0
    for col in vendor["columns"]:
        assert all(k["court"] == "vendor" for k in col["cards"])
        assert col["total"] == col["tally"]["vendor"]
        assert col["total"] <= full[col["id"]]["total"]
    market = board(client, "?market=MKTB1")
    assert all(k["market"] == "MKTB1" for c in market["columns"] for k in c["cards"])
    late = board(client, "?late_only=true")
    assert late["total"] == late["late"] > 0
    assert all(k["is_stale"] for c in late["columns"] for k in c["cards"])
    both = board(client, "?court=engineer&late_only=true")
    assert all(
        k["is_stale"] and k["court"] == "engineer" for c in both["columns"] for k in c["cards"]
    )
    assert as_user(client, MANAGER).get("/api/manager/board?court=bogus").status_code == 422


# ---- the page --------------------------------------------------------------------------------


def test_page_and_api_agree(client, app):
    c = as_user(client, MANAGER)
    for qs, params in (("", {}), ("?court=vendor&late=1", {"court": "vendor", "late": "1"})):
        html = c.get("/board", params=params | {"view": "columns"}).text
        b = board(client, qs.replace("late=1", "late_only=true"))
        assert f"{b['total']} open job" in html
        for col in b["columns"]:
            assert f">{col['name']}</a>" in html
            shown = [k for k in col["cards"][:40]]
            for k in shown:
                assert f"/items/{k['job_key'].replace('#', '%23')}?from=" in html
        assert len(re.findall(r'<li class="board-card[ "]', html)) == sum(
            min(len(col["cards"]), 40) for col in b["columns"]
        )


def test_page_has_filters_region_and_late_marking(client):
    html = as_user(client, MANAGER).get("/board", params={"view": "columns"}).text
    assert 'role="region"' in html and 'tabindex="0"' in html
    for label in ("Whose move", "Market", "Search", "Late only"):
        assert label in html
    assert "<h1>Engineer board</h1>" in html
    assert "Late" in html and "board-card is-stale" in html


def test_page_pending_decision_and_empty_column_text(client):
    html = as_user(client, MANAGER).get("/board", params={"market": "NOPE", "view": "columns"}).text
    assert "No open jobs match" in html or "Nothing pending." in html
    html = as_user(client, MANAGER).get("/board", params={"court": "junk", "view": "columns"}).text
    assert "Engineer board" in html  # an unknown filter value is ignored, not an error


def test_board_helper_reads_the_same_view(app, client):
    c = app.state.ctx
    b = engineer_board(c.view(), c.cfg)
    assert b["total"] == board(client)["total"]
