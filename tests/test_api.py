from dataclasses import asdict

import pytest
from fastapi.testclient import TestClient

from cadence.reports.reconcile import build_report
from cadence.rules.workitems import queue_for
from tests.conftest import ADMIN, ENGINEER, ENGINEER2, ENGINEER3, MANAGER, PERMITTING, as_user

ENGINEERS = (ENGINEER, ENGINEER2, ENGINEER3)


def enc(key: str) -> str:
    """Percent-encode a job key the way the app's own links do (duplicates contain '#')."""
    from urllib.parse import quote

    return quote(key, safe="")


def get(client, uid, url):
    return as_user(client, uid).get(url)


def test_unauthenticated_requests_are_401_on_api_and_health_is_open(client):
    assert client.get("/health").status_code == 200
    assert client.get("/api/queue").status_code == 401
    assert client.get("/api/manager/summary").status_code == 401


def test_me(client):
    d = get(client, ENGINEER, "/api/me").json()
    assert d["id"] == ENGINEER and d["roles"] == ["engineer"] and d["markets"] == ["MKTA1"]
    assert get(client, MANAGER, "/api/me").json()["markets"] == "all"
    b = get(client, ENGINEER2, "/api/me").json()
    assert b["markets"] == ["MKTB1"]


def test_queue_is_oldest_first_and_has_the_documented_fields(client):
    d = get(client, ENGINEER, "/api/queue").json()
    assert {
        "data_as_of",
        "data_is_stale",
        "counts_by_action",
        "items",
        "total",
        "tab_counts",
    } <= set(d)
    assert d["total"] == len(d["items"]) > 0 and d["data_is_stale"] is False
    ages = [i["age_days"] for i in d["items"] if i["age_days"] is not None]
    assert ages == sorted(ages, reverse=True)
    assert sum(d["counts_by_action"].values()) == d["total"]


def test_queue_filters(client):
    base = get(client, ENGINEER2, "/api/queue").json()
    assert base["total"] > 3
    one = base["items"][0]
    for param, value, test in (
        ("vendor", one["vendor"], lambda i: i["vendor"] == one["vendor"]),
        ("action", one["action"], lambda i: i["action"] == one["action"]),
        ("market", "MKTB1", lambda i: i["market"] == "MKTB1"),
    ):
        d = get(client, ENGINEER2, f"/api/queue?{param}={value}").json()
        assert d["items"] and all(test(i) for i in d["items"]), param
    q = one["job_key"][6:14].lower()
    d = get(client, ENGINEER2, f"/api/queue?q={q}").json()
    assert d["items"] and all(q in i["job_key"].lower() for i in d["items"])
    only = get(client, ENGINEER2, "/api/queue?stale=only").json()["items"]
    hide = get(client, ENGINEER2, "/api/queue?stale=hide").json()["items"]
    assert all(i["is_stale"] for i in only) and not any(i["is_stale"] for i in hide)
    assert len(only) + len(hide) == base["total"]


def test_empty_results(client):
    d = get(client, ENGINEER, "/api/queue?q=zzzz-no-such-job").json()
    assert d["total"] == 0 and d["items"] == [] and d["counts_by_action"] == {}


def test_bad_filter_values_are_rejected_cleanly(client):
    assert get(client, ENGINEER, "/api/queue?tab=nope").status_code == 422
    assert get(client, ENGINEER, "/api/queue?stale=maybe").status_code == 422


def test_engineer_can_never_see_another_market_even_by_asking(client):
    mine = get(client, ENGINEER, "/api/queue?market=MKTB1").json()
    assert mine["total"] == 0
    everything = [
        i["market"]
        for tab in ("actions", "waiting")
        for i in get(client, ENGINEER, f"/api/queue?tab={tab}").json()["items"]
    ]
    assert set(everything) == {"MKTA1"}
    # court filter must not widen access either
    d = get(client, ENGINEER, "/api/queue?court=on_hold").json()
    assert d["total"] == 0


def test_manager_can_filter_by_any_court(client):
    d = get(client, MANAGER, "/api/queue?court=on_hold").json()
    assert d["total"] > 0 and {i["court"] for i in d["items"]} == {"on_hold"}


def test_permitting_user_sees_permitting_court_everywhere(client):
    d = get(client, PERMITTING, "/api/queue").json()
    assert d["total"] > 0 and {i["court"] for i in d["items"]} == {"permitting"}
    assert len({i["market"] for i in d["items"]}) > 1


def test_item_detail(client):
    first = get(client, ENGINEER, "/api/queue").json()["items"][0]
    d = get(client, ENGINEER, f"/api/items/{enc(first['job_key'])}").json()
    assert d["job_key"] == first["job_key"]
    assert d["why"].endswith("places it with the engineer.") and "rule R0" in d["why"]
    assert d["assignees"][0]["id"] == ENGINEER and d["age_basis"]
    assert "engineering_notes" not in d["record"] and "engineering_notes" in d["notes"]
    assert isinstance(d["events"], list) and isinstance(d["superseded"], list)


def test_item_detail_for_a_status_change_has_history(client):
    items = get(client, MANAGER, "/api/queue?court=engineer").json()["items"]
    from urllib.parse import quote

    with_events = [
        i
        for i in items
        if get(client, MANAGER, f"/api/items/{quote(i['job_key'], safe='')}").json()["events"]
    ]
    assert with_events


def test_item_detail_denied_across_markets_but_not_for_managers(client):
    other = get(client, MANAGER, "/api/queue?market=MKTB1").json()["items"][0]["job_key"]
    assert get(client, ENGINEER, f"/api/items/{enc(other)}").status_code == 403
    assert get(client, ENGINEER2, f"/api/items/{enc(other)}").status_code == 200
    assert get(client, MANAGER, f"/api/items/{enc(other)}").status_code == 200
    assert get(client, MANAGER, "/api/items/NOPE.A1.001.0001.A").status_code == 404


def test_duplicate_active_items_are_addressable_by_key(client):
    items = get(client, MANAGER, "/api/queue?court=authority").json()["items"]
    items += get(client, MANAGER, "/api/queue?court=engineer").json()["items"]
    dup = [i for i in items if "#" in i["job_key"]]
    assert dup
    from urllib.parse import quote

    r = get(client, MANAGER, f"/api/items/{quote(dup[0]['job_key'], safe='')}")
    assert r.status_code == 200 and r.json()["issues"]


def test_exceptions_require_manager_or_admin(client):
    assert get(client, ENGINEER, "/api/exceptions").status_code == 403
    assert get(client, PERMITTING, "/api/exceptions").status_code == 403
    assert get(client, MANAGER, "/api/exceptions").status_code == 200
    assert get(client, ADMIN, "/api/exceptions").status_code == 200


def test_exception_filters_and_every_demo_code_is_reachable(client):
    allx = get(client, MANAGER, "/api/exceptions").json()
    codes = {r["code"] for r in allx["items"]}
    planted = {
        "BAD_DATE",
        "FUTURE_DATE",
        "UNKNOWN_STATUS",
        "BAD_JOB_ID",
        "MISSING_REQUIRED_FIELD",
        "DUPLICATE_ACTIVE_JOB_ID",
        "NO_RULE_MATCHED",
        "NO_ENGINEER_FOR_MARKET",
        "MISSING_AGE_DATE",
    }
    assert planted <= codes
    for code in codes:
        d = get(client, MANAGER, f"/api/exceptions?code={code}").json()
        assert d["total"] > 0 and {r["code"] for r in d["items"]} == {code}
    d = get(client, MANAGER, "/api/exceptions?market=MKTZZ").json()
    assert d["total"] > 0 and {r["market"] for r in d["items"]} == {"MKTZZ"}
    assert get(client, MANAGER, "/api/exceptions?import_id=1").json()["total"] > 0
    assert get(client, MANAGER, "/api/exceptions?code=NOPE").json()["total"] == 0


def test_manager_summary_requires_manager(client):
    assert get(client, ENGINEER, "/api/manager/summary").status_code == 403
    assert get(client, MANAGER, "/api/manager/summary").status_code == 200


def test_per_engineer_totals_equal_the_sum_of_their_queue_totals(client):
    """The handover requires this to be an actual test (Chunk 22)."""
    s = get(client, MANAGER, "/api/manager/summary").json()
    for row in s["engineers"]:
        q = get(client, row["user_id"], "/api/queue?tab=actions").json()
        assert row["actions"] == q["total"], row["user_id"]
        # "Late" is every open job of theirs past due (the board's number), split by who holds it.
        assert row["stale"] == row["late_reviewing"] + row["late_waiting"]
        w = get(client, row["user_id"], "/api/queue?tab=waiting").json()
        assert row["waiting"] == w["total"]
        drill = get(client, MANAGER, f"/api/manager/engineer/{row['user_id']}").json()
        assert drill["total"] == row["actions"]


def test_summary_matches_reconcile(client, app):
    s = get(client, MANAGER, "/api/manager/summary").json()
    ctx = app.state.ctx
    rep = build_report(ctx.view(), ctx.cfg.markets, ctx.clock.today())
    for court, n in s["totals"].items():
        if court != "items":
            assert rep.get("court", court) == n, court
    assert rep.get("totals", "kept_items") == s["totals"]["items"]
    assert s["unassigned"] == rep.get("exception", "NO_ENGINEER_FOR_MARKET")
    for code, n in s["exceptions_by_code"].items():
        assert rep.get("exception", code) == n


def test_grid_counts_add_up(client):
    s = get(client, MANAGER, "/api/manager/summary").json()
    assert sum(sum(row.values()) for row in s["court_by_market"].values()) == s["totals"]["items"]
    assert "MKTZZ" in s["court_by_market"]


def test_unassigned_items_show_up_for_managers(client):
    s = get(client, MANAGER, "/api/manager/summary").json()
    assert s["unassigned"] >= 1
    d = get(client, MANAGER, "/api/queue?court=engineer&market=MKTZZ").json()
    assert d["total"] >= 1 and all(i["primary_assignee"] is None for i in d["items"])


def test_manager_engineer_404(client):
    assert get(client, MANAGER, "/api/manager/engineer/nobody@example.com").status_code == 404
    assert get(client, MANAGER, f"/api/manager/engineer/{MANAGER}").status_code == 404


def test_openapi_documents_the_endpoints(client):
    spec = client.get("/api/openapi.json").json()
    for path in (
        "/api/me",
        "/api/queue",
        "/api/items/{job_key}",
        "/api/exceptions",
        "/api/manager/summary",
        "/api/manager/engineer/{user_id}",
        "/health",
    ):
        assert path in spec["paths"], path
    assert client.get("/api/docs").status_code == 200


def test_the_api_is_read_only(client):
    paths = client.get("/api/openapi.json").json()["paths"]
    for path, methods in paths.items():
        assert set(methods) <= {"get"}, path


@pytest.mark.parametrize("uid", ENGINEERS)
def test_queue_matches_the_cli_logic(client, app, uid):
    ctx = app.state.ctx
    expected = [
        w.job_key for w in queue_for(ctx.cfg.users.get(uid), ctx.view().work_items, "actions")
    ]
    got = [i["job_key"] for i in get(client, uid, "/api/queue").json()["items"]]
    assert got == expected


def test_work_item_json_is_complete(client):
    i = get(client, ENGINEER, "/api/queue").json()["items"][0]
    assert {
        "job_key",
        "court",
        "action",
        "rule_id",
        "age_days",
        "age_is_at_least",
        "is_stale",
        "assignees",
        "primary_assignee",
        "watchers",
        "primary_assignee_name",
    } <= set(i)
    assert asdict  # keep import used
    assert TestClient
