"""The route: six stops that follow the swimlane."""

from datetime import date

import pytest

from cadence.rules.stages import (
    COMPLETE,
    FLAG_TEXT,
    STAGE_IDS,
    STAGES,
    StageInfo,
    route_for,
    stage_for,
)
from tests.conftest import MANAGER, as_user
from tests.test_quality_dedupe import rec

CASES = [
    ("Engineering in Progress", "Not Started", {}, "design", None),
    ("Engineering Received", "Not Started", {}, "review", None),
    ("Engineering Redline", "Not Started", {}, "review", "redline"),
    ("Engineering Approved", "Not Started", {}, "ready", None),
    ("Engineering Approved", "Permit Submitted", {}, "authority", None),
    ("Engineering Approved", "Permit Rejected", {}, "review", "permit_rejected"),
    ("Engineering Redline", "Permit Rejected", {}, "review", "redline"),
    # engineering status comes first, as in the rules (route and rules used to disagree here)
    ("Engineering Redline", "Permit Submitted", {}, "review", "redline"),
    ("Engineering in Progress", "Permit Submitted", {}, "design", None),
    ("Engineering Received", "Permit Approved", {}, "review", None),
    ("Engineering Approved", "Permit Approved", {}, "issued", "awaiting_issue"),
    ("Engineering Approved", "Permit Issued", {}, "gdbs", None),
    (
        "Engineering Approved",
        "Permit Issued",
        {"as_builts_received": date(2026, 11, 2)},
        COMPLETE,
        None,
    ),
    ("Engineering Approved", "Closed", {}, COMPLETE, None),
    ("Cancelled", "Canceled", {}, None, None),
    ("Engineering On Hold", "On Hold", {}, None, None),
    ("Engineering Approved", "On Hold", {}, None, None),
    ("Pending Executed SOW", "Not Started", {}, None, None),
]


@pytest.mark.parametrize("status,permit,extra,stage,flag", CASES)
def test_stage_for(status, permit, extra, stage, flag):
    assert stage_for(rec(status=status, permit=permit, **extra)) == StageInfo(stage, flag)


def test_the_seven_stops_in_swimlane_order():
    assert STAGE_IDS == (
        "design",
        "review",
        "ready",
        "authority",
        "issued",
        "construction",
        "gdbs",
    )
    assert [s.owner for s in STAGES] == [
        "Vendor",
        "Engineering",
        "Permitting",
        "Permit authority",
        "Permitting",
        "Engineering",
        "Vendor",
    ]


def test_route_marks_done_current_and_upcoming():
    r = route_for(StageInfo("review", "permit_rejected"))
    assert [s["state"] for s in r] == [
        "done",
        "current",
        "upcoming",
        "upcoming",
        "upcoming",
        "upcoming",
        "upcoming",
    ]
    assert r[1]["flag"] == FLAG_TEXT["permit_rejected"] and all(
        s["flag"] is None for s in r if s["state"] != "current"
    )


def test_route_complete_and_off_route():
    assert {s["state"] for s in route_for(StageInfo(COMPLETE))} == {"done"}
    assert route_for(StageInfo(None)) is None


def test_every_work_item_has_a_valid_stage(client, app):
    items = app.state.ctx.view().work_items
    assert {w.stage for w in items} <= set(STAGE_IDS) | {COMPLETE, None}
    for w in items:
        if w.court in ("excluded", "on_hold"):
            assert w.stage is None, w.job_key


def test_stage_filter_partitions_the_route(client):
    api = as_user(client, MANAGER).get("/api/manager/summary").json()
    on_route = sum(p["count"] for p in api["pipeline"])
    listed = sum(
        as_user(client, MANAGER).get(f"/api/queue?stage={s}").json()["total"] for s in STAGE_IDS
    )
    assert on_route == listed > 0
    assert as_user(client, MANAGER).get("/api/queue?stage=nonsense").json()["total"] >= 0  # ignored


def test_an_engineer_keeps_their_markets_when_filtering_by_stage(client):
    items = (
        as_user(client, "engineer.one@example.com").get("/api/queue?stage=review").json()["items"]
    )
    assert all(i["market"] == "MKTA1" and i["stage"] == "review" for i in items)


def test_route_and_rules_agree_for_every_status_pair():
    """The route is a view, but it must never put a job at a stop whose owner contradicts the rules."""
    from cadence.core.vocab import ENG_STATUSES, PERMIT_STATUSES
    from tests.test_rules import RULES

    expected = {
        "design": {"vendor"},
        "review": {"engineer", "vendor"},  # vendor while a redline is out
        "ready": {"permitting"},
        "authority": {"authority"},
        "issued": {"permitting"},
        "gdbs": {"vendor"},
        COMPLETE: {"done"},
    }
    for status in ENG_STATUSES:
        for permit in PERMIT_STATUSES:
            for extra in ({}, {"as_builts_received": date(2026, 11, 2)}):
                r = rec(status=status, permit=permit, **extra)
                stage = stage_for(r).stage
                court = RULES.classify(r).court
                # off the route exactly when nobody has a move to make
                off = court in ("on_hold", "excluded", "needs_look")
                assert (stage is None) == off, (status, permit, extra, stage, court)
                if stage is not None:
                    assert court in expected[stage], (status, permit, stage, court)


def test_the_stages_document_matches_the_rules():
    """docs/STAGES.md carries the generated table; regenerate it with `cadence stages`."""
    from cadence.reports.stages_table import (
        construction_markdown,
        exceptions_markdown,
        stages_markdown,
    )
    from tests.conftest import ROOT
    from tests.test_rules import RULES

    path = ROOT / "docs" / "STAGES.md"
    if not path.exists():  # the Docker test image carries tests and config, not docs
        pytest.skip("docs/ is not in this checkout")
    doc = path.read_text()
    assert stages_markdown(RULES) in doc, "docs/STAGES.md is out of date: paste `cadence stages`"
    assert construction_markdown(RULES) in doc, "docs/STAGES.md: paste the construction table"
    assert exceptions_markdown() in doc


def route_states(info, construction=None):
    return {s["id"]: (s["state"], s["flag"]) for s in route_for(info, construction)}


def test_route_between_permit_issue_and_construction_start():
    r = route_states(StageInfo("gdbs"))  # issued, no construction record
    assert r["issued"][0] == "done"
    assert r["construction"] == ("current", "Ready to start")
    assert r["gdbs"] == ("upcoming", None)


def test_route_while_construction_is_open():
    r = route_states(StageInfo("construction"), "in_construction")
    assert r["construction"] == ("current", "In construction")
    assert r["gdbs"][0] == "upcoming" and r["issued"][0] == "done"


def test_route_with_a_field_change_open():
    r = route_states(StageInfo("review", "field_change"), "field_review")
    assert r["review"] == ("current", FLAG_TEXT["field_change"])
    assert r["construction"][0] == "upcoming" and r["gdbs"][0] == "upcoming"


def test_route_when_as_builts_arrived_during_construction():
    r = route_states(StageInfo("construction", "closeout_ready"), "closeout_ready")
    assert r["construction"] == ("current", FLAG_TEXT["closeout_ready"])
    assert r["gdbs"][0] == "done"


def test_route_after_closeout_and_when_complete():
    r = route_states(StageInfo("gdbs"), "closed")
    assert r["construction"][0] == "done" and r["gdbs"][0] == "current"
    done = route_states(StageInfo(COMPLETE), "closed")
    assert {v[0] for v in done.values()} == {"done"}
    older = route_states(StageInfo(COMPLETE))  # no construction record at all
    assert {v[0] for v in older.values()} == {"done"}
