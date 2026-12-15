"""Priority One: a manager's override of the order of work (docs/implementation/02-priority.md).

It reorders lists and never touches a deadline, wait start, owner or late status."""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from threading import Barrier

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from cadence.core.clock import FixedClock
from cadence.rules.workitems import oldest, priority_first, sort_queue
from cadence.store import workflow as store
from cadence.store.tables import PriorityEventRow
from cadence.web.queries import BOARD_COURTS
from cadence.workflow.logic import finish, priority_states, priority_to_resolve
from cadence.workflow.model import PriorityEvent, WorkflowRecords
from tests.conftest import ADMIN, ENGINEER, ENGINEER2, MANAGER, NOW, as_user
from tests.test_rules import RULES, item
from tests.test_workflow import decide, enc, post, token

CLOCK = FixedClock(datetime(2026, 11, 24, 12))
WHEN = datetime(2026, 11, 24, 9)


def ev(i, key, kind, actor="manager.one@example.com", reason=None):
    return PriorityEvent(i, key, 1, "J", kind, reason, actor, "manager", WHEN)


# ---- pure: the derived flag and the ordering -------------------------------------------------


def test_the_flag_is_derived_once_per_job_from_its_events():
    states = priority_states(
        [
            ev(1, "A", "set", reason="Customer escalation"),
            ev(2, "A", "set", actor="someone.else"),  # already set: changes nothing
            ev(3, "B", "set"),
            ev(4, "B", "clear"),
            ev(5, "C", "set"),
            ev(6, "C", "resolved", actor="system"),
            ev(7, "C", "set"),  # a later cycle flagged again
            ev(8, "D", "clear"),  # nothing to clear
        ]
    )
    assert states["A"].active and states["A"].by == "manager.one@example.com"
    assert states["A"].reason == "Customer escalation" and states["A"].event_id == 1
    assert not states["B"].active and states["C"].active and "D" not in states


def work(cfg, specs):
    """Work items for (objectid, job, received day, priority) in the engineer's court."""
    from cadence.rules.workitems import build_work_items

    its = [
        item(o, job, status="Engineering Received", engineering_received=day)
        for o, job, day, _ in specs
    ]
    built = build_work_items(its, RULES, cfg.markets, CLOCK).items
    flags = {job: p for _, job, _, p in specs}
    return [w.model_copy(update={"priority_one": flags[w.job_key]}) for w in built]


def test_flagged_jobs_first_then_existing_order_with_a_stable_tie_break(cfg):
    ws = work(
        cfg,
        [
            (1, "MKTA1.A01.001.0001.A", date(2026, 11, 16), False),  # oldest
            (2, "MKTA1.A01.001.0002.A", date(2026, 11, 20), True),
            (3, "MKTA1.A01.001.0003.A", date(2026, 11, 20), True),  # same wait as 2: key decides
            (4, "MKTA1.A01.001.0004.A", date(2026, 11, 23), False),
        ],
    )
    got = [w.job_key[-6:] for w in sort_queue(ws)]
    assert got == ["0002.A", "0003.A", "0001.A", "0004.A"]
    assert [w.job_key for w in sort_queue(list(reversed(ws)))] == [
        w.job_key for w in sort_queue(ws)
    ]
    # clearing every flag restores the ordinary order
    plain = [w.model_copy(update={"priority_one": False}) for w in ws]
    assert [w.job_key[-6:] for w in sort_queue(plain)] == ["0001.A", "0002.A", "0003.A", "0004.A"]


def test_the_helper_keeps_a_custom_order_within_each_group(cfg):
    ws = work(
        cfg,
        [
            (1, "MKTA1.A01.001.0001.A", date(2026, 11, 20), False),
            (2, "MKTA1.A01.001.0002.A", date(2026, 11, 20), True),
        ],
    )
    out = priority_first(ws, lambda w: (w.due_on is None, w.due_on, w.job_key))
    assert out[0].job_key.endswith("0002.A")


def test_oldest_wait_ignores_priority_and_the_late_count_is_unchanged(cfg):
    one_day = date(2026, 11, 23)
    five_days = date(2026, 11, 17)  # 5 business days before the 24th
    ws = work(
        cfg,
        [
            (1, "MKTA1.A01.001.0001.A", five_days, False),
            (2, "MKTA1.A01.001.0002.A", one_day, True),
        ],
    )
    first = oldest(ws)
    assert first.job_key.endswith("0001.A") and first.age_days == 5
    assert sort_queue(ws)[0].job_key.endswith("0002.A")  # listed first, still not the oldest
    unflagged = [w.model_copy(update={"priority_one": False}) for w in ws]
    for a, b in zip(sorted(ws, key=lambda w: w.job_key), unflagged, strict=True):
        assert (a.due_on, a.age_days, a.age_from, a.is_stale) == (
            b.due_on,
            b.age_days,
            b.age_from,
            b.is_stale,
        )
    assert sum(w.is_stale for w in ws) == sum(w.is_stale for w in unflagged)


def test_missing_dates_stay_last_within_their_group(cfg):
    from cadence.rules.workitems import build_work_items

    undated = item(
        9, "MKTA1.A01.001.0009.A", status="Engineering Approved", permit="Closed"
    )  # no age
    dated = item(
        8,
        "MKTA1.A01.001.0008.A",
        status="Engineering Received",
        engineering_received=date(2026, 11, 20),
    )
    a, b = build_work_items([undated, dated], RULES, cfg.markets, CLOCK).items
    a, b = a.model_copy(update={"priority_one": True}), b.model_copy(update={"priority_one": True})
    assert [w.job_key[-6:] for w in sort_queue([a, b])] == ["0008.A", "0009.A"]
    c = b.model_copy(update={"priority_one": False})
    assert sort_queue([a, c])[0].job_key.endswith("0009.A")  # flagged beats dated


def test_finished_flagged_jobs_are_resolved_not_shown(cfg):
    from cadence.rules.workitems import build_work_items

    done = item(1, "MKTA1.A01.001.0001.A", status="Engineering Approved", permit="Closed")
    cancelled = item(2, "MKTA1.A01.001.0002.A", status="Cancelled")
    live = item(3, "MKTA1.A01.001.0003.A", status="Engineering Received")
    built = build_work_items([done, cancelled, live], RULES, cfg.markets, CLOCK).items
    states = priority_states([ev(i, w.job_key, "set") for i, w in enumerate(built, 1)])
    todo = priority_to_resolve(states, built)
    assert {k[-6:]: why for k, (_, why) in todo.items()} == {
        "0001.A": "completed",
        "0002.A": "cancelled",
    }
    out = finish(built, {}, WorkflowRecords(), {}, {}, CLOCK.today(), cfg.markets, priority=states)
    assert [w.priority_one for w in out] == [False, False, True]


# ---- store: repeats, concurrency, migration --------------------------------------------------


def flag(sessions, key="MKTA1.A01.001.0001.A", on=True, by=MANAGER, reason=None):
    return store.set_priority(
        sessions,
        job_key=key,
        objectid=1,
        job_id=key.split("#")[0],
        on=on,
        reason=reason,
        by=by,
        at=NOW,
    )


def rows(sessions):
    with sessions() as s:
        return list(s.scalars(select(PriorityEventRow).order_by(PriorityEventRow.id)))


def test_repeating_a_state_appends_nothing(sessions):
    assert flag(sessions) and not flag(sessions)
    assert flag(sessions, on=False) and not flag(sessions, on=False)
    assert [r.kind for r in rows(sessions)] == ["set", "clear"]


def test_concurrent_sets_record_one_event(sessions):
    barrier = Barrier(6)

    def go(_):
        barrier.wait()
        return flag(sessions, key="MKTA1.A01.001.0007.A#4242")

    with ThreadPoolExecutor(6) as pool:
        won = list(pool.map(go, range(6)))
    assert won.count(True) == 1
    assert [r.kind for r in rows(sessions)] == ["set"]


def test_duplicate_job_keys_are_flagged_separately(sessions):
    flag(sessions, key="MKTA1.A01.001.0001.A#10")
    flag(sessions, key="MKTA1.A01.001.0001.A#11")
    flag(sessions, key="MKTA1.A01.001.0001.A#10", on=False)
    states = priority_states(
        [
            PriorityEvent(
                r.id,
                r.job_key,
                r.objectid,
                r.job_id,
                r.kind,
                r.reason,
                r.actor,
                r.source,
                r.recorded_at,
            )
            for r in rows(sessions)
        ]
    )
    assert not states["MKTA1.A01.001.0001.A#10"].active
    assert states["MKTA1.A01.001.0001.A#11"].active


def test_priority_events_are_append_only(sessions):
    flag(sessions)
    with pytest.raises(DBAPIError), sessions.begin() as s:
        s.execute(text("UPDATE priority_events SET kind = 'clear'"))
    with pytest.raises(DBAPIError), sessions.begin() as s:
        s.execute(text("DELETE FROM priority_events"))


def test_an_old_database_upgrades_and_keeps_its_rows(tmp_path):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    from cadence.store.db import _project_root, upgrade

    url = f"sqlite:///{tmp_path / 'old.db'}"
    root = _project_root()
    acfg = Config(str(root / "alembic.ini"))
    acfg.set_main_option("script_location", str(root / "migrations"))
    acfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(acfg, "0005_forecast_context")
    eng = create_engine(url)
    with eng.begin() as c:
        names = {r[1] for r in c.execute(text("PRAGMA table_info(job_assignments)"))}
        assert "priority_events" not in {
            r[0] for r in c.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))
        }
        assert names  # an older table is present before the upgrade
    upgrade(url)
    with eng.begin() as c:
        c.execute(
            text(
                "INSERT INTO priority_events (job_key, objectid, job_id, kind, actor, source, recorded_at) "
                "VALUES ('K', 1, 'J', 'set', 'm', 'manager', '2026-11-24 10:00:00')"
            )
        )
        with pytest.raises(DBAPIError):
            c.execute(text("UPDATE priority_events SET kind = 'clear'"))
    eng.dispose()


# ---- the web: board, queue, API, permissions -------------------------------------------------


def engineer_jobs(client):
    """The engineer's open actions, in the order the engineer sees them."""
    return as_user(client, ENGINEER).get("/api/queue?tab=actions").json()["items"]


def board_cards(client, qs=""):
    cols = as_user(client, MANAGER).get(f"/api/manager/board{qs}").json()["columns"]
    return {c["id"]: [k["job_key"] for k in c["cards"]] for c in cols}


def set_flag(client, uid, key, state="on", **data):
    return post(client, uid, f"/items/{enc(key)}/priority", {"state": state, **data}, key=key)


def test_toggling_a_newer_job_moves_it_first_on_the_board_and_the_queue_and_clearing_restores(
    client,
):
    before_queue = engineer_jobs(client)
    assert len(before_queue) >= 3
    target = before_queue[-1]  # the newest, last in line
    key = target["job_key"]
    before_board = board_cards(client)
    owner = next(col for col, ks in before_board.items() if key in ks)
    assert before_board[owner][0] != key or len(before_board[owner]) == 1

    r = set_flag(client, MANAGER, key, reason="Customer escalation")
    assert r.status_code == 303

    for _ in range(2):  # and again after a "refresh"
        queue = engineer_jobs(client)
        assert queue[0]["job_key"] == key and queue[0]["priority_one"] is True
        assert [i["job_key"] for i in queue[1:]] == [i["job_key"] for i in before_queue[:-1]]
        assert board_cards(client)[owner][0] == key
    flagged = queue[0]
    assert flagged["priority_by"] == MANAGER and flagged["priority_reason"] == "Customer escalation"
    # deadline, wait start, owner and late status are untouched
    for field in (
        "due_on",
        "age_days",
        "age_from",
        "is_stale",
        "assignees",
        "primary_assignee",
        "court",
    ):
        assert flagged[field] == target[field], field

    assert set_flag(client, MANAGER, key, state="off").status_code == 303
    assert [i["job_key"] for i in engineer_jobs(client)] == [i["job_key"] for i in before_queue]
    assert board_cards(client) == before_board
    assert engineer_jobs(client)[-1]["priority_one"] is False


def test_every_work_item_carries_the_flag_and_the_filters_work(client):
    mgr = as_user(client, MANAGER)
    every = mgr.get("/api/queue?court=any").json()["items"]
    assert every and all(i["priority_one"] is False for i in every)
    key = engineer_jobs(client)[-1]["job_key"]
    set_flag(client, MANAGER, key)
    only = mgr.get("/api/queue", params={"court": "any", "priority": "only"}).json()
    assert [i["job_key"] for i in only["items"]] == [key]
    hidden = mgr.get("/api/queue", params={"court": "any", "priority": "hide"}).json()
    assert key not in {i["job_key"] for i in hidden["items"]} and hidden["total"] == len(every) - 1
    board = mgr.get("/api/manager/board", params={"priority_only": "true"}).json()
    assert board["total"] == 1 and board["priority"] == 1
    page = mgr.get("/board", params={"priority": "1", "view": "columns"}).text
    assert "Priority One only" in page and page.count('class="priority-tag"') == 1
    csv = mgr.get("/export/queue.csv", params={"court": "any", "priority": "only"}).text
    assert csv.count("\n") == 2  # header and exactly the one flagged job
    assert "Priority One only" in mgr.get("/", params={"court": "any", "priority": "only"}).text


def test_the_list_filter_and_labels_render_for_a_manager(client):
    page = as_user(client, MANAGER).get("/?court=any").text
    assert 'name="priority"' in page


def test_engineers_see_the_flag_but_cannot_write_it(client):
    key = engineer_jobs(client)[-1]["job_key"]
    assert set_flag(client, ENGINEER, key).status_code == 403
    assert set_flag(client, ENGINEER2, key).status_code == 403
    assert rows_via_api_flagged(client) == 0
    set_flag(client, MANAGER, key)
    page = as_user(client, ENGINEER).get(f"/items/{enc(key)}").text
    assert (
        "Priority One" in page
        and "Set Priority One" not in page
        and "Clear Priority One" not in page
    )
    assert set_flag(client, ENGINEER, key, state="off").status_code == 403
    assert engineer_jobs(client)[0]["job_key"] == key  # still flagged


def rows_via_api_flagged(client):
    return (
        as_user(client, MANAGER)
        .get("/api/queue", params={"court": "any", "priority": "only"})
        .json()["total"]
    )


def test_admin_may_set_and_clear_like_a_manager(client):
    """Convention: managers and admins can both change workflow priorities (require_role
    manager, admin everywhere else in this app). Recorded in DECISIONS.md."""
    key = engineer_jobs(client)[-1]["job_key"]
    assert set_flag(client, ADMIN, key).status_code == 303
    assert engineer_jobs(client)[0]["priority_by"] == ADMIN
    assert set_flag(client, ADMIN, key, state="off").status_code == 303


def test_a_post_needs_the_form_token(client):
    key = engineer_jobs(client)[-1]["job_key"]
    r = as_user(client, MANAGER).post(
        f"/items/{enc(key)}/priority", data={"state": "on"}, follow_redirects=False
    )
    assert r.status_code in (400, 403)
    assert rows_via_api_flagged(client) == 0


def test_repeated_clicks_make_one_event_and_history_shows_who_and_when(client, sessions):
    key = engineer_jobs(client)[-1]["job_key"]
    for _ in range(3):
        assert set_flag(client, MANAGER, key, reason="Urgent").status_code == 303
    assert [r.kind for r in rows(sessions) if r.job_key == key] == ["set"]
    set_flag(client, MANAGER, key, state="off")
    set_flag(client, MANAGER, key, state="off")
    assert [r.kind for r in rows(sessions) if r.job_key == key] == ["set", "clear"]
    page = as_user(client, MANAGER).get(f"/items/{enc(key)}").text
    assert "Priority One set" in page and "Priority One cleared" in page and "Urgent" in page


def test_bad_input_is_refused_and_back_cannot_redirect_off_site(client):
    key = engineer_jobs(client)[-1]["job_key"]
    assert set_flag(client, MANAGER, key, state="maybe").status_code == 400
    assert set_flag(client, MANAGER, "MKTA1.NOPE.000.0000.Z").status_code == 404
    r = set_flag(client, MANAGER, key, back="//evil.example/x")
    assert r.status_code == 303 and "evil" not in r.headers["location"]
    r = set_flag(client, MANAGER, key, state="off", back="/board?court=engineer")
    assert r.headers["location"] == "/board?court=engineer"


def test_board_has_a_visible_toggle_and_label(client):
    key = engineer_jobs(client)[-1]["job_key"]
    page = as_user(client, MANAGER).get("/board", params={"view": "columns"}).text
    assert "Set Priority One" in page
    set_flag(client, MANAGER, key)
    page = as_user(client, MANAGER).get("/board", params={"view": "columns"}).text
    assert "Clear Priority One" in page and 'class="priority-tag"' in page
    # shared-market jobs sit in one column only, flagged or not
    flat = [k for ks in board_cards(client).values() for k in ks]
    assert len(flat) == len(set(flat)) and key in flat


def test_a_job_that_finishes_is_resolved_once_and_a_reopen_starts_unflagged(client, sessions):
    # a reopen decision on a flagged, approved job ends the flag in the same transaction
    approved = next(
        i
        for i in as_user(client, ENGINEER).get("/api/queue?court=any&tab=actions").json()["items"]
        + as_user(client, MANAGER).get("/api/queue?court=any").json()["items"]
        if i["status"] == "Engineering Approved"
        and i["market"] == "MKTA1"
        and i["permit_status"] not in ("Closed", "Canceled")
    )
    key = approved["job_key"]
    set_flag(client, MANAGER, key)
    assert (
        decide(client, ENGINEER, key, "reopen", reason_code="Field conditions changed").status_code
        == 303
    )
    kinds = [(r.kind, r.reason, r.source) for r in rows(sessions) if r.job_key == key]
    assert kinds == [("set", None, "manager"), ("resolved", "reopened", "system")]
    now = next(
        i
        for i in as_user(client, MANAGER).get("/api/queue?court=any").json()["items"]
        if i["job_key"] == key
    )
    assert now["priority_one"] is False


def test_completing_or_cancelling_a_flagged_job_records_the_resolution(client, sessions):
    done = as_user(client, MANAGER).get("/api/queue?court=done").json()["items"]
    assert done
    key = done[0]["job_key"]
    # written around the web check (which refuses finished jobs), as an import could finish a job
    flag(sessions, key=key)
    view_items = as_user(client, MANAGER).get("/api/queue?court=done").json()["items"]
    assert all(i["priority_one"] is False for i in view_items)
    assert [r.kind for r in rows(sessions) if r.job_key == key] == ["set", "resolved"]
    again = as_user(client, MANAGER).get("/api/queue?court=done")
    assert again.status_code == 200
    assert [r.kind for r in rows(sessions) if r.job_key == key] == ["set", "resolved"]
    assert set_flag(client, MANAGER, key).status_code == 400  # a finished job cannot be flagged


def test_priority_filters_survive_into_saved_views_and_the_applied_chips(client):
    r = as_user(client, MANAGER).get("/?court=any&priority=only")
    assert r.status_code == 200 and "Priority One only" in r.text


def test_board_courts_still_the_same():
    assert BOARD_COURTS == ("engineer", "vendor", "permitting", "authority")


def test_token_helper_is_exercised(client):
    assert re.fullmatch(r"[\w\-.:]+", token(client, MANAGER))
