"""Ages and stale flags (handover 7.2, Chunk 16)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from cadence.core.clock import BUSINESS_TZ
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


def roll_to_business_day(d: date, holidays: frozenset[date] = frozenset()) -> date:
    """d itself on a business day; otherwise the next business day (weekend or listed holiday)."""
    while d.weekday() >= 5 or d in holidays:
        d += timedelta(days=1)
    return d


def business_days_between(start: date, end: date, holidays: frozenset[date]) -> int:
    """Business days after start up to and including end. A start on a weekend or holiday counts from
    the next business day, so a weekend receipt has waited 0 days on Monday."""
    start = roll_to_business_day(start, holidays)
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
    """The date n working days after start (Saturday, Sunday and listed holidays skipped). A start that
    is not a business day rolls forward to the next one first (Saturday 2 days -> Wednesday)."""
    d = roll_to_business_day(start, holidays)
    left = n
    while left > 0:
        d += timedelta(days=1)
        if d.weekday() < 5 and d not in holidays:
            left -= 1
    return d


DEFAULT_BUSINESS_DAY_ENDS = time(17, 0)


def end_of_business(day: date, ends: time = DEFAULT_BUSINESS_DAY_ENDS) -> datetime:
    """The moment a business day ends (wall-clock time in the business time zone)."""
    return datetime.combine(day, ends, tzinfo=BUSINESS_TZ)


def due_at(
    from_date: date | None,
    threshold: int | None,
    *,
    age_unit: str,
    holidays: frozenset[date] = frozenset(),
    ends: time = DEFAULT_BUSINESS_DAY_ENDS,
) -> datetime | None:
    """For a business-day clock: the end of the threshold-th business day after the start date, and a
    job is late once now is at or after it. The time of day of the start does not matter. None for a
    calendar-day clock (late from the day after `due_date`) or when there is no clock."""
    if from_date is None or threshold is None or age_unit != "business_days":
        return None
    return end_of_business(add_business_days(from_date, threshold, holidays), ends)


def due_date(
    from_date: date | None,
    threshold: int | None,
    *,
    age_unit: str,
    holidays: frozenset[date] = frozenset(),
) -> date | None:
    """The day an item is due: the day the clock started plus its threshold. A calendar-day item is
    late once today is after this date; a business-day item is late at the end of this day (see
    `due_at`). None when there is no clock."""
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
    now: datetime | None = None,
    age_unit: str = "calendar_days",
    holidays: frozenset[date] = frozenset(),
    default_stale_days: int = 30,
    business_day_ends: time = DEFAULT_BUSINESS_DAY_ENDS,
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
    unit = c.age_unit or age_unit
    if from_date > today:
        days = 0  # FUTURE_DATE is already raised by quality checks
    elif unit == "business_days":
        days = business_days_between(from_date, today, holidays)
    else:
        days = (today - from_date).days
    threshold = c.stale_days if c.stale_days is not None else default_stale_days
    if unit == "business_days":
        # Late once now reaches the end of the threshold-th business day (a future start is never late).
        if now is None:
            now = datetime.combine(today, time(0, 0), tzinfo=BUSINESS_TZ)
        limit = due_at(
            from_date, threshold, age_unit=unit, holidays=holidays, ends=business_day_ends
        )
        stale = from_date <= today and limit is not None and now >= limit
    else:
        stale = days > threshold
    return Age(days, at_least, basis, from_date, stale, issue)
