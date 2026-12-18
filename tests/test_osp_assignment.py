"""Who a job belongs to: a manager's choice, then Light Plan's OSP Engineer column, then the market.
Synthetic data only (the invented people in config/users.yaml)."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from cadence.core.clock import FixedClock
from cadence.core.models import ItemState, Record
from cadence.core.vocab import EXCEPTION_CODES, EXCEPTION_HELP, UNKNOWN_OSP_ENGINEER
from cadence.rules.assignment import match_person, osp_engineer_for
from cadence.rules.config import UserDirectory, load_config
from cadence.rules.workitems import build_work_items
from cadence.settings import Settings
from cadence.web.app import create_app
from tests.conftest import ENGINEER, ENGINEER2, ENGINEER3, MANAGER, NOW, ROOT, as_user
from tests.test_initial_workflow import JOB, OTHER, csrf_of, row, upload


@pytest.fixture
def opening(settings, sessions, clock):
    config = settings.model_copy(
        update={"import_mode": Settings.model_fields["import_mode"].default}
    )
    with TestClient(create_app(config, clock)) as client:
        yield client


CFG = load_config(ROOT / "config")
OPENING = "opening-11-23-2026_09_00_00.json"
THIRD = "MKTA1.A01.001.0003.A"
FOURTH = "MKTA1.A01.001.0004.A"
FIFTH = "MKTA1.A01.001.0005.A"


def record(**changes) -> Record:
    base = dict(
        objectid=1,
        job_id="MKTA1.A01.001.0001.A",
        status="Engineering Received",
        permit_status="Not Started",
        market="MKTA1",
        engineering_received=date(2026, 11, 20),
    )
    return Record(**(base | changes))


@pytest.mark.parametrize(
    "written,expected",
    [
        ("engineer.two@example.com", ENGINEER2),  # exact email
        ("ENGINEER.TWO@example.com ", ENGINEER2),
        ("Engineer Two", ENGINEER2),  # full name
        ("  engineer   TWO ", ENGINEER2),  # case and spacing
        ("Two, Engineer", ENGINEER2),  # "Last, First"
        ("Engineer", None),
        ("Nobody Listed", None),
        ("", None),
        (None, None),
    ],
)
def test_the_name_in_light_plan_is_matched_to_a_known_person(written, expected):
    found = match_person(written, CFG.users)
    assert (found.id if found else None) == expected


def test_a_name_shared_by_two_people_matches_nobody():
    users = UserDirectory()
    for uid in ("a@example.com", "b@example.com"):
        users.users[uid] = CFG.users.get(ENGINEER).model_copy(update={"id": uid})
    assert match_person("Engineer One", users) is None
    assert match_person("a@example.com", users).id == "a@example.com"


def test_osp_engineer_outcomes():
    assert osp_engineer_for(record(), CFG.users) is None  # blank: the market rule, no exception
    assert osp_engineer_for(record(osp_engineer="  "), CFG.users) is None
    ok = osp_engineer_for(record(osp_engineer="Engineer Three"), CFG.users)
    assert ok.person == ENGINEER3 and ok.problem is None
    stranger = osp_engineer_for(record(osp_engineer="Nobody Listed"), CFG.users)
    assert stranger.person is None and "matches nobody" in stranger.problem
    manager = osp_engineer_for(record(osp_engineer="Manager One"), CFG.users)
    assert manager.person is None and "not an engineer" in manager.problem


def work(rec: Record, users=CFG.users):
    state = ItemState(
        **rec.model_dump(), job_key=rec.job_id, first_seen_in_state=date(2026, 11, 20)
    )
    return build_work_items([state], CFG.rules, CFG.markets, FixedClock(NOW), users)


def test_light_plan_names_the_engineer_even_in_another_markets_team():
    result = work(record(osp_engineer="Engineer Three"))
    (w,) = result.items
    assert w.assignees == [ENGINEER3] and w.primary_assignee == ENGINEER3
    assert (w.assignment_source, w.osp_engineer_id) == ("lightplan", ENGINEER3)
    assert not result.issues


def test_the_market_assigns_when_light_plan_names_nobody():
    (w,) = work(record()).items
    assert w.assignees == [ENGINEER] and w.assignment_source == "market"


@pytest.mark.parametrize("written", ["Nobody Listed", "Manager One"])
def test_an_unusable_osp_engineer_raises_an_exception_and_falls_back_to_the_market(written):
    result = work(record(osp_engineer=written))
    (w,) = result.items
    assert w.assignees == [ENGINEER] and w.assignment_source == "market"
    (issue,) = result.issues
    assert issue.code == UNKNOWN_OSP_ENGINEER and issue.field == "osp_engineer"
    assert issue.job_id == "MKTA1.A01.001.0001.A"


def test_without_a_directory_only_the_market_rule_applies():
    (w,) = work(record(osp_engineer="Engineer Three"), users=None).items
    assert w.assignees == [ENGINEER] and w.assignment_source == "market"


def test_an_unmapped_market_with_an_osp_engineer_is_assigned_and_without_one_is_not():
    (placed,) = work(record(market="MKTZZ", osp_engineer="Engineer Two")).items
    assert placed.assignees == [ENGINEER2]
    nobody = work(record(market="MKTZZ"))
    assert nobody.items[0].assignees == [] and nobody.issues[0].code == "NO_ENGINEER_FOR_MARKET"
    both = work(record(market="MKTZZ", osp_engineer="Nobody Listed"))
    assert {i.code for i in both.issues} == {"NO_ENGINEER_FOR_MARKET", UNKNOWN_OSP_ENGINEER}


def test_a_job_that_is_not_with_the_engineer_lists_the_osp_engineer_as_its_watcher():
    (w,) = work(record(status="Engineering in Progress", osp_engineer="Engineer Two")).items
    assert w.court == "vendor" and w.assignees == [] and w.watchers == [ENGINEER2]


def test_the_new_exception_code_is_in_the_fixed_vocabulary():
    assert UNKNOWN_OSP_ENGINEER in EXCEPTION_CODES and EXCEPTION_HELP[UNKNOWN_OSP_ENGINEER]
    assert set(EXCEPTION_CODES) == set(EXCEPTION_HELP)


# ---- through the running app: queues, the owner card, the manager's override -----------------------


def item(client, key, user=MANAGER):
    return as_user(client, user).get(f"/api/items/{key}").json()


def upload_jobs(opening):
    rows = [
        row(JOB, 1, osp_engineer="Engineer Two"),  # Light Plan names Engineer Two (market: One)
        row(OTHER, 2),  # nobody named: the market's Engineer One
        row(THIRD, 3, osp_engineer="Nobody Listed"),  # unknown: market, plus an exception
        row(FOURTH, 4, osp_engineer="Manager One"),  # not an engineer: market, plus an exception
        row(FIFTH, 5, osp_engineer="Three, Engineer"),
    ]
    assert upload(opening, OPENING, rows).is_success


def test_queues_and_the_owner_card_follow_the_osp_engineer(opening):
    upload_jobs(opening)
    keys = lambda user: {  # noqa: E731
        i["job_key"] for i in as_user(opening, user).get("/api/queue").json()["items"]
    }
    assert keys(ENGINEER2) == {JOB}
    assert keys(ENGINEER3) == {FIFTH}
    assert keys(ENGINEER) == {OTHER, THIRD, FOURTH}
    assert item(opening, JOB)["work_item"]["assignment_source"] == "lightplan"
    assert item(opening, OTHER)["work_item"]["assignment_source"] == "market"
    page = as_user(opening, MANAGER).get(f"/items/{JOB}").text
    assert "Assigned from Light Plan (OSP Engineer)" in page
    assert "Assigned from the market" in as_user(opening, MANAGER).get(f"/items/{OTHER}").text
    # an engineer only sees what is theirs: Light Plan's choice opens the job to them
    assert as_user(opening, ENGINEER2).get(f"/api/items/{JOB}").status_code == 200
    assert as_user(opening, ENGINEER3).get(f"/api/items/{JOB}").status_code == 403


def test_unknown_osp_engineers_appear_on_the_exceptions_page(opening):
    upload_jobs(opening)
    rows = as_user(opening, MANAGER).get("/api/exceptions", params={"code": UNKNOWN_OSP_ENGINEER})
    found = {r["job_id"] for r in rows.json()["items"]}
    assert found == {THIRD, FOURTH}
    page = as_user(opening, MANAGER).get("/exceptions", params={"code": UNKNOWN_OSP_ENGINEER}).text
    assert UNKNOWN_OSP_ENGINEER in page and EXCEPTION_HELP[UNKNOWN_OSP_ENGINEER] in page


def test_a_managers_choice_beats_light_plans_osp_engineer(opening):
    upload_jobs(opening)
    as_user(opening, MANAGER)
    response = opening.post(
        f"/items/{JOB}/assign",
        follow_redirects=False,
        data={
            "role": "engineer",
            "person": ENGINEER3,
            "reason_text": "Synthetic cover for a specialist review",
            "csrf": csrf_of(opening.get(f"/items/{JOB}").text),
        },
    )
    assert response.status_code == 303
    w = item(opening, JOB)["work_item"]
    assert (w["assignees"], w["assignment_source"]) == ([ENGINEER3], "manager")
    assert "Assigned by a manager" in as_user(opening, MANAGER).get(f"/items/{JOB}").text
    queue = lambda user: {  # noqa: E731
        i["job_key"] for i in as_user(opening, user).get("/api/queue").json()["items"]
    }
    assert JOB in queue(ENGINEER3) and JOB not in queue(ENGINEER2)


def test_the_board_and_the_to_do_use_the_same_assignment(opening):
    upload_jobs(opening)
    view = opening.app.state.ctx.view()
    by_engineer = {}
    for w in view.work_items:
        by_engineer.setdefault(w.primary_assignee, set()).add(w.job_id)
    manager = as_user(opening, MANAGER)
    summary = manager.get("/api/manager/summary").json()
    per_engineer = {r["user_id"]: r["actions"] for r in summary["engineers"]}
    assert per_engineer[ENGINEER2] == len(by_engineer[ENGINEER2]) == 1
    assert per_engineer[ENGINEER3] == len(by_engineer[ENGINEER3]) == 1
    assert per_engineer[ENGINEER] == len(by_engineer[ENGINEER]) == 3
    board = manager.get("/api/manager/workload").json()
    open_by = {r["id"]: r["open"] for r in board["rows"]}
    assert (open_by[ENGINEER2], open_by[ENGINEER3], open_by[ENGINEER]) == (1, 1, 3)
