"""Pick rejection records worth keeping (handover Chunk 27). Pure."""

from __future__ import annotations

from dataclasses import dataclass

from cadence.core.models import Record

REJECTED = "Permit Rejected"


@dataclass(frozen=True)
class Candidate:
    record: Record
    reason: str  # entered_rejected | notes_changed | baseline


def capture_candidates(prev: dict[int, Record] | None, curr: list[Record]) -> list[Candidate]:
    """A candidate when an item first enters Permit Rejected, or when its notes or
    redline summary change while it stays rejected. prev is None for the baseline import."""
    out: list[Candidate] = []
    for r in curr:
        if r.permit_status != REJECTED:
            continue
        if prev is None:
            out.append(Candidate(r, "baseline"))
            continue
        old = prev.get(r.objectid)
        if old is None or old.permit_status != REJECTED:
            out.append(Candidate(r, "entered_rejected"))
        elif (old.engineering_notes, old.redline_summary) != (
            r.engineering_notes,
            r.redline_summary,
        ):
            out.append(Candidate(r, "notes_changed"))
    return out
