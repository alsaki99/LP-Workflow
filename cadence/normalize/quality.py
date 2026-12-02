"""Data quality checks after normalizing (Chunk 7). Records are never removed here."""

from __future__ import annotations

from cadence.core.clock import Clock
from cadence.core.jobid import parse_job_id
from cadence.core.models import DATE_FIELDS, DQIssue, Record
from cadence.core.vocab import (
    BAD_JOB_ID,
    ENG_STATUSES,
    FUTURE_DATE,
    PERMIT_STATUSES,
    UNKNOWN_PERMITSTATUS,
    UNKNOWN_STATUS,
)

# Forecast fields are expected to be in the future, so they are not flagged.
FORECAST_FIELDS = ("estimated_issued",)


def check(records: list[Record], clock: Clock) -> list[DQIssue]:
    today = clock.today()
    issues: list[DQIssue] = []
    for r in records:

        def add(code: str, field: str | None, message: str, r: Record = r) -> None:
            issues.append(
                DQIssue(
                    code=code, objectid=r.objectid, job_id=r.job_id, field=field, message=message
                )
            )

        for f in DATE_FIELDS:
            d = getattr(r, f)
            if d is not None and d > today and f not in FORECAST_FIELDS:
                add(FUTURE_DATE, f, f"{f} is {d.isoformat()}, after today")

        jid = parse_job_id(r.job_id)
        if jid is None:
            add(BAD_JOB_ID, "permitname", f"'{r.job_id}' does not parse")
        else:
            mismatches = [
                name
                for name, mine, theirs in (
                    ("market", jid.market, r.market),
                    ("project", jid.project, r.project),
                    ("segment", jid.segment, r.segment),
                    ("section", jid.section, r.section),
                    ("permit_identifier", jid.letter, r.permit_letter),
                    ("related_section", jid.related_section, r.related_section),
                )
                if theirs is not None and theirs != mine
            ]
            if mismatches:
                add(BAD_JOB_ID, "permitname", f"Job ID disagrees with: {', '.join(mismatches)}")

        if r.status not in ENG_STATUSES:
            add(UNKNOWN_STATUS, "status", f"Unknown engineering status '{r.status}'")
        if r.permit_status not in PERMIT_STATUSES:
            add(UNKNOWN_PERMITSTATUS, "permitstatus", f"Unknown permit status '{r.permit_status}'")
    return issues
