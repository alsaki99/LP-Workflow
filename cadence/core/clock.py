"""Time source. Nothing else in the codebase calls datetime.now() or date.today()."""

from __future__ import annotations

from datetime import date, datetime
from typing import Protocol
from zoneinfo import ZoneInfo

BUSINESS_TZ = ZoneInfo("America/New_York")


class Clock(Protocol):
    def now(self) -> datetime:
        ...  # timezone-aware, America/New_York

    def today(self) -> date:
        ...


class SystemClock:
    """Real time in the business time zone."""

    def __init__(self, tz: str = "America/New_York") -> None:
        self._tz = ZoneInfo(tz)

    def now(self) -> datetime:
        return datetime.now(tz=self._tz)

    def today(self) -> date:
        return self.now().date()


class FixedClock:
    """A clock frozen at a given moment, for tests and replays."""

    def __init__(self, now: datetime) -> None:
        if now.tzinfo is None:
            now = now.replace(tzinfo=BUSINESS_TZ)
        self._now = now.astimezone(BUSINESS_TZ)

    def now(self) -> datetime:
        return self._now

    def today(self) -> date:
        return self._now.date()


def file_mtime(ts: float) -> datetime:
    """Convert a file modification timestamp to an aware business-time datetime."""
    return datetime.fromtimestamp(ts, tz=BUSINESS_TZ)
