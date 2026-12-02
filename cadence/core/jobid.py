"""Job ID parsing (handover 6.3): MARKET.PROJECT.SEGMENT.SECTION.LETTER."""

from __future__ import annotations

import re
from dataclasses import dataclass

_JOB_ID_RE = re.compile(r"^([A-Z][A-Z0-9]*)\.([A-Z]\d+)\.(\d{3})\.(\d{4})\.([A-Z]+)$")


@dataclass(frozen=True)
class JobId:
    market: str
    project: str
    segment: str
    section: str
    letter: str

    @property
    def related_section(self) -> str:
        """The first four parts, which related_section should equal."""
        return f"{self.market}.{self.project}.{self.segment}.{self.section}"

    def __str__(self) -> str:
        return f"{self.related_section}.{self.letter}"


def parse_job_id(s: str | None) -> JobId | None:
    """Parse a job ID, or return None if it does not follow the format exactly."""
    if not s:
        return None
    m = _JOB_ID_RE.match(s)
    if not m:
        return None
    return JobId(*m.groups())
