"""One test per provisional rule, plus the swimlane flow walked through the engine."""

from datetime import date

import pytest

from cadence.core.models import ItemState
from cadence.rules.aging import business_days_between, compute_age
from cadence.rules.assignment import assignees
from cadence.rules.config import parse_rules
from cadence.rules.engine import RuleSet
from cadence.rules.workitems import build_work_items, can_view_item, queue_for, sort_queue
from tests.conftest import ENGINEER, ENGINEER2, ENGINEER3, MANAGER, PERMITTING, ROOT
from tests.test_quality_dedupe import rec

RULES = RuleSet.from_yaml(ROOT / "config" / "rules.yaml")
TODAY = date(2026, 11, 24)


def item(
    oid=1, job="MKTA1.A01.001.0001.A", since=date(2026, 11, 10), baseline=False, **kw
) -> ItemState:
    r = rec(oid, job, **kw)
    return ItemState(
        **r.model_dump(), job_key=job, first_seen_in_state=since, first_seen_is_baseline=baseline
    )


# (rule id, engineering status, permit status, extra fields, court, action)
CASES = [
    ("R01", "Cancelled", "Not Started", {}, "excluded", "Cancelled"),
    ("R02", "Engineering Approved", "Canceled", {}, "excluded", "Cancelled"),
    ("R03", "Engineering On Hold", "Not Started", {}, "on_hold", "On hold"),
    ("R04", "Engineering Received", "Not Started", {}, "engineer", "Review submission"),
    (
        "R05",
        "Engineering Approved",
        "Permit Rejected",
        {},
        "engineer",
        "Permit rejected: send back with a redline",
    ),
    (
        "R06",
        "Engineering Redline",
        "Permit Rejected",
        {},
        "vendor",
        "Vendor revising after permit rejection",
    ),
    ("R07", "Engineering Redline", "Not Started", {}, "vendor", "Vendor revising redline"),
    ("R08", "Engineering in Progress", "Not Started", {}, "vendor", "Vendor designing"),
    ("R09", "Engineering Approved", "Not Started", {}, "permitting", "Submit permit"),
    (
        "R10",
        "Engineering Approved",
        "Permit Submitted",
        {},
        "authority",
        "Awaiting authority decision",
    ),
    (
        "R11",
        "Engineering Approved",
        "Permit Approved",
        {},
        "permitting",
        "Permit approved, awaiting issue",
    ),
    ("R12", "Engineering Approved", "On Hold", {}, "on_hold", "Permit on hold"),
    (
        "R13A",
        "Engineering Approved",
        "Permit Issued",
        {},
        "vendor",
        "GDBs and as-builts outstanding",
    ),
    (
        "R13",
        "Engineering Approved",
        "Permit Issued",
        {"as_builts_received": date(2026, 11, 1)},
        "done",
        "Permit issued",
    ),
    ("R14", "Engineering Approved", "Closed", {}, "done", "Closed"),
]


@pytest.mark.parametrize("rid,status,permit,extra,court,action", CASES, ids=[c[0] for c in CASES])
def test_each_provisional_rule(rid, status, permit, extra, court, action):
    c = RULES.classify(item(status=status, permit=permit, **extra))
    assert (c.rule_id, c.court, c.action) == (rid, court, action)


def test_unmatched_goes_to_needs_look():
    for status in ("Pending Executed SOW", "Engineering Mystery"):
        c = RULES.classify(item(status=status, permit="Not Started"))
        assert c.rule_id is None and c.court == "needs_look"


def test_r04_excludes_permit_on_hold():
    c = RULES.classify(item(status="Engineering Received", permit="On Hold"))
    assert c.rule_id == "R12"


def test_cancelled_beats_everything():
    assert RULES.classify(item(status="Cancelled", permit="Permit Rejected")).rule_id == "R01"


def test_rule_order_matters():
    h, specs, p = parse_rules(
        {
            "version": 1,
            "rules": [
                {
                    "id": "A",
                    "when": {"status": ["Engineering Received"]},
                    "court": "engineer",
                    "action": "a",
                },
                {
                    "id": "B",
                    "when": {"status": ["Engineering Received"]},
                    "court": "vendor",
                    "action": "b",
                },
            ],
        }
    )
    assert not p
    it = item(status="Engineering Received")
    assert RuleSet(h, specs).classify(it).rule_id == "A"
    assert RuleSet(h, list(reversed(specs))).classify(it).rule_id == "B"


def test_classification_does_not_depend_on_dict_ordering():
    a = item(status="Engineering Redline", permit="Permit Rejected")
    assert RULES.classify(a) == RULES.classify(a.model_copy())


def test_explain_sentences():
    it = item(status="Engineering Received", permit="Not Started")
    assert RULES.explain(it, RULES.classify(it)) == (
        "Engineering Received with permit status Not Started, so rule R04 places it with the engineer."
    )
    odd = item(status="Pending Executed SOW")
    assert "needs a look" in RULES.explain(odd, RULES.classify(odd))


# ---- the swimlane, step by step ------------------------------------------------------

SWIMLANE = [
    (
        "Vendor lane: MS1 due diligence, vendor designs",
        "Engineering in Progress",
        "Not Started",
        "vendor",
    ),
    (
        "Vendor emails plans; QC populates Engineering received",
        "Engineering Received",
        "Not Started",
        "engineer",
    ),
    (
        "Plans rejected: internal redline populated, vendor revises",
        "Engineering Redline",
        "Not Started",
        "vendor",
    ),
    (
        "Plans approved: goes to permitting for submission",
        "Engineering Approved",
        "Not Started",
        "permitting",
    ),
    (
        "Permitting submitted to the authority",
        "Engineering Approved",
        "Permit Submitted",
        "authority",
    ),
    (
        "Authority rejected: loops back to engineering",
        "Engineering Approved",
        "Permit Rejected",
        "engineer",
    ),
    ("Engineering redlines it, vendor revises", "Engineering Redline", "Permit Rejected", "vendor"),
    (
        "Permit approved, waiting to be issued",
        "Engineering Approved",
        "Permit Approved",
        "permitting",
    ),
    ("Permit issued, request GDBs from vendor", "Engineering Approved", "Permit Issued", "vendor"),
]


@pytest.mark.parametrize("step,status,permit,court", SWIMLANE, ids=[s[0][:40] for s in SWIMLANE])
def test_swimlane_step_lands_in_the_right_lane(step, status, permit, court):
    assert RULES.classify(item(status=status, permit=permit)).court == court


def test_swimlane_complete_step_is_done():
    it = item(
        status="Engineering Approved", permit="Permit Issued", as_builts_received=date(2026, 11, 2)
    )
    assert RULES.classify(it).court == "done"  # "Provides GDBs ... Complete"


def test_gdb_outstanding_goes_stale_after_60_days():
    it = item(status="Engineering Approved", permit="Permit Issued", since=date(2026, 9, 1))
    c = RULES.classify(it)
    age = compute_age(it, c, today=TODAY)
    assert c.rule_id == "R13A" and age.days == 84 and age.is_stale
    young = item(status="Engineering Approved", permit="Permit Issued", since=date(2026, 11, 1))
    assert not compute_age(young, RULES.classify(young), today=TODAY).is_stale


# ---- aging ---------------------------------------------------------------------------


def test_age_from_field_and_stale_boundary():
    # Team decision (E2): an engineer item is late after 2 business days. TODAY is a Tuesday.
    it = item(status="Engineering Received", engineering_received=date(2026, 11, 20))  # Friday
    c = RULES.classify(it)
    a = compute_age(it, c, today=TODAY)
    assert a.days == 2 and not a.is_stale  # stale means strictly greater than 2
    it2 = item(status="Engineering Received", engineering_received=date(2026, 11, 19))
    assert compute_age(it2, c, today=TODAY).is_stale


@pytest.mark.parametrize(
    "status,permit",
    [("Engineering Received", "Not Started"), ("Engineering Approved", "Permit Rejected")],
)
def test_engineer_items_are_late_after_two_business_days(status, permit):
    c = RULES.classify(item(status=status, permit=permit))
    assert (c.court, c.age_unit, c.stale_days) == ("engineer", "business_days", 2)


def test_redline_is_late_after_two_business_days():
    """D18: the vendor has 2 business days to return a redline; the weekend does not count."""
    thu = date(2026, 11, 19)
    it = item(status="Engineering Redline", internal_redline=thu)
    c = RULES.classify(it)
    assert compute_age(it, c, today=date(2026, 11, 23)).is_stale is False  # Fri, Mon
    assert compute_age(it, c, today=TODAY).is_stale is True  # Fri, Mon, Tue


def test_other_waits_keep_calendar_days():
    """Only engineer items and redlines changed; vendors will set their own forecast later."""
    for status, permit in (
        ("Engineering in Progress", "Not Started"),
        ("Engineering Approved", "Permit Submitted"),
        ("Engineering Approved", "Not Started"),
    ):
        c = RULES.classify(item(status=status, permit=permit))
        assert c.age_unit is None and RULES.age_unit == "calendar_days"


def test_a_rule_age_unit_overrides_the_file_default():
    h, specs, p = parse_rules(
        {
            "version": 1,
            "age_unit": "calendar_days",
            "rules": [
                {
                    "id": "X",
                    "court": "engineer",
                    "action": "x",
                    "age_basis": "first_seen_in_state",
                    "age_unit": "business_days",
                }
            ],
        }
    )
    assert not p
    it = item(since=date(2026, 11, 20))
    assert compute_age(it, RuleSet(h, specs).classify(it), today=TODAY).days == 2
    _, _, p = parse_rules(
        {"version": 1, "rules": [{"id": "Y", "court": "engineer", "action": "y", "age_unit": "x"}]}
    )
    assert p


def test_age_from_first_seen_in_state_and_baseline_marker():
    it = item(
        status="Engineering Approved",
        permit="Permit Submitted",
        since=date(2026, 11, 20),
        baseline=True,
    )
    a = compute_age(it, RULES.classify(it), today=TODAY)
    assert a.days == 4 and a.at_least is True
    it = item(status="Engineering Approved", permit="Permit Submitted", since=date(2026, 11, 20))
    assert compute_age(it, RULES.classify(it), today=TODAY).at_least is False


def test_missing_age_date_falls_back_and_raises():
    it = item(status="Engineering Received", since=date(2026, 11, 20))
    a = compute_age(it, RULES.classify(it), today=TODAY)
    assert (  # Friday to Tuesday: 2 business days (R04 counts business days)
        a.days == 2 and a.issue.code == "MISSING_AGE_DATE" and a.basis_used == "first_seen_in_state"
    )


def test_future_age_date_floors_at_zero():
    it = item(status="Engineering Received", engineering_received=date(2026, 12, 25))
    assert compute_age(it, RULES.classify(it), today=TODAY).days == 0


def test_no_age_for_done_items():
    it = item(status="Engineering Approved", permit="Closed")
    a = compute_age(it, RULES.classify(it), today=TODAY)
    assert a.days is None and not a.is_stale


def test_business_days_skip_weekends_and_holidays():
    fri, tue = date(2026, 11, 20), date(2026, 11, 24)  # Fri to Tue
    assert business_days_between(fri, tue, frozenset()) == 2
    assert business_days_between(fri, tue, frozenset({date(2026, 11, 23)})) == 1
    assert business_days_between(tue, fri, frozenset()) == 0
    it = item(status="Engineering Received", engineering_received=fri)
    a = compute_age(it, RULES.classify(it), today=tue, age_unit="business_days")
    assert a.days == 2


def test_default_stale_days_used_when_rule_has_none():
    h, specs, _ = parse_rules(
        {
            "version": 1,
            "default_stale_days": 3,
            "rules": [
                {"id": "X", "court": "engineer", "action": "x", "age_basis": "first_seen_in_state"}
            ],
        }
    )
    rs = RuleSet(h, specs)
    it = item(since=date(2026, 11, 20))
    assert compute_age(
        it, rs.classify(it), today=TODAY, default_stale_days=rs.default_stale_days
    ).is_stale


# ---- assignment and work items -------------------------------------------------------


def test_assignees(cfg):
    assert assignees(rec(market="MKTA1"), cfg.markets) == [ENGINEER]
    assert assignees(rec(market="MKTB1"), cfg.markets) == [ENGINEER2, ENGINEER3]  # primary first
    assert assignees(rec(market="MKTZZ"), cfg.markets) == []


def test_work_items_assignment_watchers_and_issues(cfg, clock):
    items = [
        item(
            1,
            "MKTB1.A01.001.0001.A",
            status="Engineering Received",
            engineering_received=date(2026, 11, 20),
        ),
        item(2, "MKTB1.A01.001.0002.A", status="Engineering Approved", permit="Permit Submitted"),
        item(
            3,
            "MKTZZ.A01.001.0003.A",
            status="Engineering Received",
            engineering_received=date(2026, 11, 20),
        ),
        item(4, "MKTA1.A01.001.0004.A", status="Pending Executed SOW"),
    ]
    res = build_work_items(items, RULES, cfg.markets, clock)
    by = {w.objectid: w for w in res.items}
    assert by[1].assignees == [ENGINEER2, ENGINEER3] and by[1].primary_assignee == ENGINEER2
    assert by[2].assignees == [] and by[2].watchers == [ENGINEER2, ENGINEER3]
    assert by[3].assignees == [] and by[3].court == "engineer"
    assert sorted(i.code for i in res.issues) == ["NO_ENGINEER_FOR_MARKET", "NO_RULE_MATCHED"]


def _items(cfg, clock):
    items = [
        item(
            1,
            "MKTA1.A01.001.0001.A",
            status="Engineering Received",
            engineering_received=date(2026, 11, 1),
        ),
        item(
            2,
            "MKTA1.A01.001.0002.A",
            status="Engineering Received",
            engineering_received=date(2026, 11, 20),
        ),
        item(
            3,
            "MKTA1.A01.001.0003.A",
            status="Engineering Received",
            engineering_received=date(2026, 11, 1),
        ),
        item(
            4,
            "MKTA1.A01.001.0004.A",
            status="Engineering in Progress",
            engineering_in_progress=date(2026, 10, 1),
        ),
        item(5, "MKTA1.A01.001.0005.A", status="Cancelled", permit="Canceled"),
        item(6, "MKTA1.A01.001.0006.A", status="Engineering Approved", permit="Closed"),
        item(
            7,
            "MKTC1.A01.001.0007.A",
            status="Engineering Approved",
            permit="Not Started",
            engineering_approved=date(2026, 11, 5),
        ),
        item(8, "MKTA1.A01.001.0008.A", status="Engineering Approved", permit="Permit Submitted"),
    ]
    return build_work_items(items, RULES, cfg.markets, clock).items


def test_queue_order_oldest_first_with_job_key_tiebreak(cfg, clock):
    wis = _items(cfg, clock)
    u = cfg.users.get(ENGINEER)
    q = queue_for(u, wis, "actions")
    assert [w.job_key[-6:] for w in q] == [
        "0001.A",
        "0003.A",
        "0002.A",
    ]  # 23d, 23d (tie by key), 4d


def test_tabs_by_role_and_hidden_courts(cfg, clock):
    wis = _items(cfg, clock)
    eng = cfg.users.get(ENGINEER)
    waiting = queue_for(eng, wis, "waiting")
    assert {w.court for w in waiting} == {"vendor", "authority"}
    everything = {w.job_key for t in ("actions", "waiting") for w in queue_for(eng, wis, t)}
    assert not any(k.endswith(("0005.A", "0006.A")) for k in everything)  # excluded and done
    permit = cfg.users.get(PERMITTING)
    assert {w.court for w in queue_for(permit, wis, "actions")} == {"permitting"}
    assert {w.court for w in queue_for(permit, wis, "waiting")} == {"authority"}
    mgr = cfg.users.get(MANAGER)
    assert {w.court for w in queue_for(mgr, wis, "actions")} == {"engineer"}
    assert {w.court for w in queue_for(mgr, wis, "waiting")} <= {
        "vendor",
        "permitting",
        "authority",
    }


def test_a_permitting_assignment_does_not_hide_actions_for_a_users_vendor_role(cfg, clock):
    user = cfg.users.get(PERMITTING).model_copy(
        update={"roles": ["permitting", "vendor"], "vendor": "Vendor A"}
    )
    work = next(w for w in _items(cfg, clock) if w.court == "vendor").model_copy(
        update={"vendor": user.vendor, "permitting_assignees": [user.id]}
    )
    assert queue_for(user, [work], "actions") == [work]


def test_items_without_age_sort_last():
    from cadence.core.models import WorkItem

    def w(key, days):
        return WorkItem(
            job_key=key,
            job_id=key,
            objectid=1,
            market="M",
            vendor=None,
            project=None,
            municipality=None,
            status="s",
            permit_status="p",
            permit_number=None,
            court="engineer",
            action="a",
            rule_id=None,
            age_days=days,
            age_is_at_least=False,
            age_basis="none",
            age_from=None,
            is_stale=False,
            stale_days=None,
        )

    assert [x.job_key for x in sort_queue([w("a", None), w("b", 3), w("c", 9)])] == ["c", "b", "a"]


def test_can_view_item_by_market(cfg, clock):
    wis = {w.job_key[-6:]: w for w in _items(cfg, clock)}
    eng = cfg.users.get(ENGINEER)  # MKTA1 only
    assert can_view_item(eng, wis["0001.A"], cfg.markets)
    assert not can_view_item(eng, wis["0007.A"], cfg.markets)  # MKTC1
    assert can_view_item(cfg.users.get(MANAGER), wis["0007.A"], cfg.markets)


def test_a_held_permit_holds_vendor_work_too():
    """Team decision (December 2026): design and redline work stop while the permit is on hold."""
    for status in ("Engineering in Progress", "Engineering Redline", "Engineering Received"):
        c = RULES.classify(item(status=status, permit="On Hold"))
        assert (c.rule_id, c.court) == ("R12", "on_hold"), status
    assert (
        RULES.classify(item(status="Engineering Redline", permit="Permit Rejected")).rule_id
        == "R06"
    )
