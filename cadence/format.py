"""Display formatting shared by pages, CLI and email (handover section 10)."""

from __future__ import annotations

from datetime import date, datetime, time


def pluralise(n: int | None, singular: str, plural: str | None = None) -> str:
    """ "1 job", "3 jobs", "0 jobs". Pass the plural for irregular words."""
    n = int(n or 0)
    return f"{n} {singular if n == 1 else (plural or singular + 's')}"


def fmt_date(d: date | None) -> str:
    if d is None:
        return "—"
    return f"{d.day} {d:%b %Y}"


def fmt_datetime(dt: datetime | None) -> str:
    if dt is None:
        return "—"
    hour = dt.hour % 12 or 12
    return f"{dt.day} {dt:%b %Y}, {hour}:{dt:%M} {dt:%p}"


def fmt_age(days: int | None, at_least: bool = False, business: bool = False) -> str:
    if days is None:
        return "—"
    unit = "day" if days == 1 and not at_least else "days"
    if business:
        unit = f"business {unit}"
    return f"{days}{'+' if at_least else ''} {unit}"


def fmt_due_at(dt: datetime | None) -> str:
    """A due moment for a sentence or a column: "Wed 17 Dec, 5 PM" ("Wed 17 Dec, 4:30 PM" if not on the hour)."""
    if dt is None:
        return "—"
    if not isinstance(dt, datetime):
        return fmt_date(dt)
    hour = dt.hour % 12 or 12
    clock = f"{hour} {dt:%p}" if dt.minute == 0 else f"{hour}:{dt:%M} {dt:%p}"
    return f"{dt:%a} {dt.day} {dt:%b}, {clock}"


def fmt_due(w) -> str:
    """When a job is due. Business-day clocks carry a time; calendar clocks and forecasts are dates."""
    at = getattr(w, "due_at", None)
    if at is not None:
        return fmt_due_at(at)
    return fmt_date(getattr(w, "due_on", None))


def fmt_clock(t: time) -> str:
    """A time of day: "5 PM" or "4:30 PM"."""
    hour = t.hour % 12 or 12
    suffix = "AM" if t.hour < 12 else "PM"
    return f"{hour} {suffix}" if t.minute == 0 else f"{hour}:{t.minute:02d} {suffix}"
