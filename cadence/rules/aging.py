"""Ages and stale flags (handover 7.2, Chunk 16)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from cadence.core.models import Classification, DQIssue, ItemState
from cadence.core.vocab import MISSING_AGE_DATE


@dataclass(frozen=True)
class Age:
    days: int | None
    at_least: bool
    basis_used: str
    from_date: date | None
    is_stale: bool
    issue: DQIssue | None = None


def business_days_between(start: date, end: date, holidays: frozenset[date]) -> int:
    """Weekdays after start up to and including end, skipping holidays."""
    if end <= start:
        return 0
    days = 0
    d = start + timedelta(days=1)
    while d <= end:
        if d.weekday() < 5 and d not in holidays:
            days += 1
        d += timedelta(days=1)
    return days


def add_business_days(start: date, n: int, holidays: frozenset[date] = frozenset()) -> date:
    """The date n working days after start (Saturday, Sunday and listed holidays skipped)."""
    d = start
    left = n
    while left > 0:
        d += timedelta(days=1)
        if d.weekday() < 5 and d not in holidays:
            left -= 1
    return d


def due_date(
    from_date: date | None,
    threshold: int | None,
    *,
    age_unit: str,
    holidays: frozenset[date] = frozenset(),
) -> date | None:
    """When an item becomes late: the day the clock started plus its threshold. It is late once
    today is after this date (age > threshold). None when there is no clock."""
    if from_date is None or threshold is None:
        return None
    if age_unit == "business_days":
        return add_business_days(from_date, threshold, holidays)
    return from_date + timedelta(days=threshold)


def compute_age(
    item: ItemState,
    c: Classification,
    *,
    today: date,
    age_unit: str = "calendar_days",
    holidays: frozenset[date] = frozenset(),
    default_stale_days: int = 30,
) -> Age:
    basis = c.age_basis
    if basis == "none":
        return Age(None, False, "none", None, False)

    issue = None
    at_least = False
    from_date: date | None
    if basis.startswith("field:"):
        fname = basis.split(":", 1)[1]
        from_date = getattr(item, fname)
        if from_date is None:
            issue = DQIssue(
                code=MISSING_AGE_DATE,
                objectid=item.objectid,
                job_id=item.job_id,
                field=fname,
                message=f"{fname} is blank; using time in state",
            )
            basis = "first_seen_in_state"
    if basis == "first_seen_in_state":
        from_date = item.first_seen_in_state
        at_least = item.first_seen_is_baseline

    assert from_date is not None
    if from_date > today:
        days = 0  # FUTURE_DATE is already raised by quality checks
    elif (c.age_unit or age_unit) == "business_days":
        days = business_days_between(from_date, today, holidays)
    else:
        days = (today - from_date).days
    threshold = c.stale_days if c.stale_days is not None else default_stale_days
    return Age(days, at_least, basis, from_date, days > threshold, issue)
