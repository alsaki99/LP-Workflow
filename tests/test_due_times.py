"""Business-day clocks are due at 5 PM on the last day and late from then (docs/DECISIONS.md, 2026-12-17)."""

from datetime import date, datetime

import pytest

from cadence.core.clock import BUSINESS_TZ, FixedClock
from cadence.format import fmt_due, fmt_due_at
from cadence.rules.config import parse_rules
from cadence.rules.engine import RuleSet
from cadence.rules.workitems import build_work_items
from cadence.web.queries import redline_due
from cadence.web.views.items import review_due
from cadence.workflow.logic import finish
from cadence.workflow.model import WorkflowRecords
from tests.test_rules import RULES, item


def at(y, m, d, hh=0, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=BUSINESS_TZ)


def review(received: date, clock: datetime, rules=RULES, cfg=None):
    it = item(1, status="Engineering Received", engineering_received=received)
    (w,) = build_work_items([it], rules, cfg.markets, FixedClock(clock)).items
    return w


# 2026-12-14 is a Monday
@pytest.mark.parametrize(
    "received, due",
    [
        (at(2026, 12, 14, 12), at(2026, 12, 16, 17)),  # Mon 12:00 -> Wed 17:00
        (at(2026, 12, 14, 8), at(2026, 12, 16, 17)),
        (at(2026, 12, 14, 18, 30), at(2026, 12, 16, 17)),  # time of day does not matter
        (at(2026, 12, 18, 12), at(2026, 12, 22, 17)),  # Fri 12:00 -> Tue 17:00
        (at(2026, 12, 18, 18), at(2026, 12, 22, 17)),  # Fri evening stays Fri -> Tue 17:00
        (at(2026, 12, 19, 10), at(2026, 12, 23, 17)),  # Saturday rolls to Monday: Wed 17:00
        (at(2026, 12, 20, 23), at(2026, 12, 23, 17)),  # Sunday 23:00 too
        (at(2026, 12, 14, 7, 30), at(2026, 12, 16, 17)),  # early Monday: Wed 17:00
    ],
)
def test_review_is_due_at_five_on_the_second_business_day(cfg, received, due):
    w = review(received.date(), received, cfg=cfg)
    assert w.due_at == due and w.due_on == due.date()


def test_late_exactly_at_five(cfg):
    start = date(2026, 12, 14)
    assert not review(start, at(2026, 12, 16, 16, 59), cfg=cfg).is_stale
    assert review(start, at(2026, 12, 16, 17, 0), cfg=cfg).is_stale
    assert review(start, at(2026, 12, 17, 9), cfg=cfg).is_stale
    assert not review(start, at(2026, 12, 15, 23, 59), cfg=cfg).is_stale


def test_calendar_clocks_keep_date_based_lateness(cfg):
    it = item(2, status="Engineering in Progress", engineering_in_progress=date(2026, 11, 1))
    due = date(2026, 12, 16)  # 1 Nov plus the rule's 45 calendar days
    for now, late in ((at(2026, 12, 16, 23, 0), False), (at(2026, 12, 17, 0, 5), True)):
        (w,) = build_work_items([it], RULES, cfg.markets, FixedClock(now)).items
        assert w.age_unit == "calendar_days" and w.due_at is None and w.due_on == due
        assert w.is_stale is late


def test_due_time_follows_the_daylight_saving_change(cfg):
    # clocks go forward Sunday 14 March 2027: Thursday 11th -> Monday 15th is 17:00 EDT (UTC-4)
    w = review(date(2027, 3, 11), at(2027, 3, 11, 12), cfg=cfg)
    assert w.due_at == at(2027, 3, 15, 17) and w.due_at.utcoffset().total_seconds() == -4 * 3600
    assert not review(date(2027, 3, 11), at(2027, 3, 15, 16, 59), cfg=cfg).is_stale
    assert review(date(2027, 3, 11), at(2027, 3, 15, 17), cfg=cfg).is_stale
    # and falling back on Sunday 1 November 2026: Friday 30 October -> Tuesday 3 November 17:00 EST
    w = review(date(2026, 10, 30), at(2026, 10, 30, 12), cfg=cfg)
    assert w.due_at == at(2026, 11, 3, 17) and w.due_at.utcoffset().total_seconds() == -5 * 3600


def test_end_of_day_is_config(cfg):
    header = RULES.header.model_copy(update={"business_day_ends": "16:30"})
    rules = RuleSet(header, RULES.rules)
    start = date(2026, 12, 14)
    w = review(start, at(2026, 12, 16, 16, 29), rules, cfg)
    assert w.due_at == at(2026, 12, 16, 16, 30) and not w.is_stale
    assert review(start, at(2026, 12, 16, 16, 30), rules, cfg).is_stale
    assert fmt_due_at(w.due_at) == "Wed 16 Dec, 4:30 PM"


def test_end_of_day_is_validated():
    data = {"version": 1, "business_day_ends": "5pm", "rules": []}
    _, _, problems = parse_rules(data)
    assert any("HH:MM" in p for p in problems)
    _, _, problems = parse_rules({"version": 1, "business_day_ends": "25:00", "rules": []})
    assert any("HH:MM" in p for p in problems)


def test_the_due_label_has_the_time():
    w = type("W", (), {"due_at": at(2026, 12, 16, 17), "due_on": date(2026, 12, 16)})
    assert fmt_due(w) == "Wed 16 Dec, 5 PM"
    d = type("D", (), {"due_at": None, "due_on": date(2026, 12, 16)})
    assert fmt_due(d) == "16 Dec 2026"


def test_redline_due_back_uses_the_same_rule(cfg):
    it = item(3, status="Engineering Received", engineering_received=date(2026, 12, 14))
    assert redline_due(cfg, it, date(2026, 12, 14)) == date(2026, 12, 16)
    assert redline_due(cfg, it, date(2026, 12, 18)) == date(2026, 12, 22)
    redline = item(4, status="Engineering Redline", internal_redline=date(2026, 12, 14))
    for now, late in ((at(2026, 12, 16, 16, 59), False), (at(2026, 12, 16, 17), True)):
        (w,) = build_work_items([redline], RULES, cfg.markets, FixedClock(now)).items
        assert w.due_at == at(2026, 12, 16, 17) and w.is_stale is late


def test_review_due_preview_has_the_time(cfg):
    it = item(5, status="Engineering Received")
    assert review_due(cfg, it, date(2026, 12, 14)) == at(2026, 12, 16, 17)


def test_late_counts_agree_at_the_boundary(cfg):
    its = [
        item(
            i,
            f"MKTA1.A01.001.000{i}.A",
            status="Engineering Received",
            engineering_received=date(2026, 12, 14),
        )
        for i in (1, 2, 3)
    ]
    for now, count in ((at(2026, 12, 16, 16, 59), 0), (at(2026, 12, 16, 17), 3)):
        clock = FixedClock(now)
        built = build_work_items(its, RULES, cfg.markets, clock).items
        out = finish(
            built,
            {},
            WorkflowRecords(),
            {},
            {},
            clock.today(),
            cfg.markets,
            now=clock.now(),
            business_day_ends=RULES.business_day_ends,
        )
        assert sum(w.is_stale for w in built) == sum(w.is_stale for w in out) == count


def test_weekend_receipt_rolls_over_a_holiday_monday(cfg):
    from cadence.rules.aging import add_business_days, business_days_between

    hol = frozenset({date(2026, 12, 21)})
    assert add_business_days(date(2026, 12, 19), 2, hol) == date(2026, 12, 24)  # Thu
    assert business_days_between(date(2026, 12, 19), date(2026, 12, 21), hol) == 0
    assert business_days_between(date(2026, 12, 19), date(2026, 12, 22), hol) == 0


def test_weekend_receipt_lateness_and_age(cfg):
    from cadence.rules.aging import business_days_between

    sat = date(2026, 12, 19)
    assert not review(sat, at(2026, 12, 23, 16, 59), cfg=cfg).is_stale
    assert review(sat, at(2026, 12, 23, 17, 0), cfg=cfg).is_stale
    assert business_days_between(sat, date(2026, 12, 21), frozenset()) == 0  # Monday
    assert business_days_between(sat, date(2026, 12, 22), frozenset()) == 1
