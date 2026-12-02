"""Duplicate job IDs (handover 6.5, Chunk 8). Order-independent."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from cadence.core.models import DQIssue, Record
from cadence.core.vocab import DUPLICATE_ACTIVE_JOB_ID


@dataclass(frozen=True)
class KeptRecord:
    record: Record
    job_key: str
    superseded_ids: tuple[int, ...] = ()


@dataclass
class DedupeResult:
    kept: list[KeptRecord] = field(default_factory=list)
    superseded: list[Record] = field(default_factory=list)
    issues: list[DQIssue] = field(default_factory=list)


def _latest(rows: list[Record]) -> Record:
    return max(rows, key=lambda r: (r.last_edited_date or date.min, r.objectid))


def dedupe(records: list[Record]) -> DedupeResult:
    groups: dict[str, list[Record]] = defaultdict(list)
    for r in records:
        groups[r.job_id].append(r)

    result = DedupeResult()
    for job_id in sorted(groups):
        rows = sorted(groups[job_id], key=lambda r: r.objectid)
        if len(rows) == 1:
            result.kept.append(KeptRecord(rows[0], job_id))
            continue
        active = [r for r in rows if r.status != "Cancelled"]
        if len(active) == 1:
            keep = active[0]
        elif not active:
            keep = _latest(rows)
        else:
            others = tuple(r.objectid for r in rows if r.status == "Cancelled")
            for r in active:
                result.kept.append(KeptRecord(r, f"{job_id}#{r.objectid}", others))
                result.issues.append(
                    DQIssue(
                        code=DUPLICATE_ACTIVE_JOB_ID,
                        objectid=r.objectid,
                        job_id=job_id,
                        field="permitname",
                        message=f"{len(active)} live rows share this job ID",
                    )
                )
            result.superseded.extend(r for r in rows if r.status == "Cancelled")
            continue
        others = tuple(r.objectid for r in rows if r is not keep)
        result.kept.append(KeptRecord(keep, job_id, others))
        result.superseded.extend(r for r in rows if r is not keep)
    return result
