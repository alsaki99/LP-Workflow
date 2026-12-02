"""Display formatting shared by pages, CLI and email (handover section 10)."""

from __future__ import annotations

from datetime import date, datetime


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
