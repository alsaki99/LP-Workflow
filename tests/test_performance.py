"""Team performance (M9) and trends (M12): definitions checked on small, hand-made histories."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from cadence.web.charts import Series, line_chart
from cadence.workflow.performance import (
    AppDecision,
    Change,
    JobFacts,
    Targets,
    engineer_kpis,
    reviews,
    trend_weeks,
    vendor_kpis,
    week_of,
    weekly_flow,
    weekly_open_work,
)
from tests.conftest import ENGINEER, ENGINEER2, MANAGER, as_user
from tests.test_rules import RULES

MON, TUE, WED, THU, FRI = (date(2026, 11, d) for d in (16, 17, 18, 19, 20))
NEXT_MON, NEXT_WED = date(2026, 11, 23), date(2026, 11, 25)
T = Targets()


def st(oid, old, new, on):
    return Change(oid, "status", old, new, on)


def pm(oid, old, new, on):
    return Change(oid, "permit_status", old, new, on)


JOBS = {
    1: JobFacts("eng.a", "Vendor A", None),
    2: JobFacts("eng.a", "Vendor A", None),
    3: JobFacts("eng.b", "Vendor B", None),
}
CHANGES = [
    # job 1: received Monday, approved Wednesday (2 business days), later permit rejected
    st(1, "Engineering in Progress", "Engineering Received", MON),
    st(1, "Engineering Received", "Engineering Approved", WED),
    pm(1, "Not Started", "Permit Submitted", THU),
    pm(1, "Permit Submitted", "Permit Rejected", NEXT_MON),
    # job 2: received Monday, sent back Friday (4 business days), vendor returns next Wednesday
    st(2, "Engineering in Progress", "Engineering Received", MON),
    st(2, "Engineering Received", "Engineering Redline", FRI),
    st(2, "Engineering Redline", "Engineering Received", NEXT_WED),
    # job 3: received Tuesday, approved Thursday by eng.b, permit approved
    st(3, "Engineering in Progress", "Engineering Received", TUE),
    st(3, "Engineering Received", "Engineering Approved", THU),
    pm(3, "Permit Submitted", "Permit Approved", FRI),
]


def test_reviews_come_from_exports_and_from_decisions_made_here():
    made_here = [
        AppDecision(3, "approve", "eng.manager", THU, pending=False),  # also in the export
        AppDecision(2, "approve", "eng.b", NEXT_WED, pending=True),  # not in Light Plan yet
    ]
    got = reviews(CHANGES, made_here, JOBS)
    assert len(got) == 4  # three from the exports + one still pending, nothing twice
    by = {(r.objectid, r.kind, r.on): r for r in got}
    assert by[(3, "approve", THU)].by == "eng.manager"  # whoever decided here
    assert by[(1, "approve", WED)].by == "eng.a"  # the job's engineer when only Light Plan saw it
    assert by[(1, "approve", WED)].received_on == MON
    assert by[(2, "approve", NEXT_WED)].received_on == NEXT_WED


def test_engineer_kpis_follow_the_definitions():
    k = engineer_kpis(
        reviews(CHANGES, [], JOBS), CHANGES, {1: [NEXT_WED]}, MON, NEXT_WED, frozenset(), T
    )
    a = k["eng.a"]
    assert (a["reviews"], a["approved"], a["sent_back"]) == (2, 1, 1)
    assert a["median_days"] == 3  # 2 and 4 business days
    assert a["within_rate"] == 0.5 and a["send_back_rate"] == 0.5
    assert (a["permit_rejected"], a["permit_decided"], a["permit_rejection_rate"]) == (1, 1, 1.0)
    assert a["reengineering_rate"] == 1.0  # job 1 was reopened after its approval
    b = k["eng.b"]
    assert b["reviews"] == 1 and b["permit_rejection_rate"] == 0.0 and b["within_rate"] == 1.0
    # outside the period nothing counts
    assert (
        engineer_kpis(reviews(CHANGES, [], JOBS), CHANGES, {}, NEXT_MON, NEXT_WED, frozenset(), T)
        == {}
    )


def test_vendor_kpis_follow_the_definitions():
    forecasts = [
        SimpleNamespace(objectid=2, forecast_on=NEXT_MON, entered_on=FRI),  # returned Wed: missed
        SimpleNamespace(objectid=3, forecast_on=FRI, entered_on=THU),  # moved Fri: met
    ]
    k = vendor_kpis(
        reviews(CHANGES, [], JOBS), CHANGES, JOBS, forecasts, MON, NEXT_WED, frozenset(), T
    )
    a, b = k["Vendor A"], k["Vendor B"]
    assert a["send_back_rate"] == 0.5 and a["median_return_days"] == 3 and a["on_time_rate"] == 0.0
    assert a["forecast_rate"] == 0.0 and b["forecast_rate"] == 1.0


def test_weekly_open_work_uses_the_last_export_of_each_week():
    weeks = [week_of(MON), week_of(NEXT_MON)]
    counts = [
        (MON, "Engineering Received", "Not Started", True, 5),  # superseded by Friday's export
        (FRI, "Engineering Received", "Not Started", True, 3),
        (FRI, "Engineering in Progress", "Not Started", True, 4),
        (FRI, "Engineering Approved", "Permit Submitted", True, 2),
        (FRI, "Engineering Approved", "Closed", False, 9),  # done: not open work
    ]
    rows = weekly_open_work(counts, lambda p: RULES.classify(p).court, weeks)
    assert rows[0] | {} == {
        "week": weeks[0], "has_data": True, "engineer": 3, "vendor": 4, "permitting": 0, "authority": 2,
    }  # fmt: skip
    assert rows[1]["has_data"] is False


def test_weekly_flow_counts_decisions_and_the_rejection_rate():
    weeks = trend_weeks(NEXT_WED, 2)
    rows = weekly_flow(reviews(CHANGES, [], JOBS), CHANGES, weeks)
    first, second = rows
    assert (first["approved"], first["sent_back"]) == (2, 1)
    assert first["rejection_rate"] == 0.0 and second["rejection_rate"] == 1.0


def test_line_chart_geometry():
    c = line_chart(
        "x", ["a", "b", "c"], [Series("One", 1, [1, None, 3]), Series("Two", 2, [2, 2, 3])]
    )
    assert not c.empty and len(c.lines[0]["paths"]) == 2  # a gap breaks the line
    ys = [e["y"] for e in c.end_labels]
    assert all(b - a >= 15 for a, b in zip(ys, ys[1:], strict=False))  # labels never overlap
    assert line_chart("x", ["a"], [Series("One", 1, [1])]).empty
    pct = line_chart("x", ["a", "b"], [Series("Rate", 1, [0.25, None])], percent=True)
    assert pct.ticks[-1]["label"] == "100%" and pct.lines[0]["points"][0]["title"] == "a: Rate 25%"


# ---- the page and the API --------------------------------------------------------------------


def test_performance_page_and_api(client):
    assert as_user(client, ENGINEER).get("/performance").status_code == 403
    page = as_user(client, MANAGER).get("/performance?days=90")
    assert page.status_code == 200
    for text in ("Team performance", "Engineers", "Vendors", "Trends", "Show the numbers"):
        assert text in page.text
    assert as_user(client, MANAGER).get("/performance?days=13").status_code == 200  # falls back
    d = as_user(client, MANAGER).get("/api/manager/performance?days=30").json()
    assert d["days"] == 30 and {e["id"] for e in d["engineers"]} >= {ENGINEER, ENGINEER2}
    assert len(d["open_work"]) == 12 and len(d["flow"]) == 12


def test_a_decision_made_here_counts_at_once(client):
    from tests.test_workflow import decide, received

    before = {
        e["id"]: e["reviews"]
        for e in as_user(client, MANAGER).get("/api/manager/performance").json()["engineers"]
    }
    decide(client, ENGINEER, received(client)["job_key"], "approve")
    after = {
        e["id"]: e["reviews"]
        for e in as_user(client, MANAGER).get("/api/manager/performance").json()["engineers"]
    }
    assert after[ENGINEER] == before[ENGINEER] + 1


def test_axis_steps_are_whole_and_readable():
    from cadence.web.charts import _nice_max

    assert [_nice_max(v) for v in (0, 3, 5, 9, 138, 210)] == [4.0, 4, 8, 20, 200, 400]
    c = line_chart("x", ["a", "b"], [Series("One", 1, [5, 4])])
    assert [t["label"] for t in c.ticks] == ["0", "2", "4", "6", "8"]


def test_empty_performance_columns_are_left_out(client):
    from tests.conftest import MANAGER, as_user

    html = as_user(client, MANAGER).get("/performance?days=7").text
    assert "None yet" not in html
    if "Columns with no data yet" in html:
        # Every header still shown has at least one real value behind it.
        assert html.count("No data yet") < html.count("<tr>") * 5
