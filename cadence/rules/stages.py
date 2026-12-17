"""Where an item sits on the engineering route (the swimlane, as seven stops).

This is a pure view of the data, not a business rule: it reads the two Light Plan statuses and says
which stop the job is at. Whose move it is stays in rules.yaml. Stops follow docs/SWIMLANE_MAPPING.md,
with one addition: Construction, which only a job with an LP Flow construction record reaches (the stop
is set from that record in workflow/construction.py, never from the two Light Plan statuses).
"""

from __future__ import annotations

from dataclasses import dataclass

from cadence.core.models import Record


@dataclass(frozen=True)
class Stage:
    id: str
    label: str
    owner: str  # the swimlane that normally works this stop


STAGES: tuple[Stage, ...] = (
    Stage("design", "Vendor design", "Vendor"),
    Stage("review", "Engineering review", "Engineering"),
    Stage("ready", "Ready to permit", "Permitting"),
    Stage("authority", "Authority review", "Permit authority"),
    Stage("issued", "Permit issued", "Permitting"),
    Stage("construction", "Construction", "Engineering"),
    Stage("gdbs", "GDBs and as-builts", "Vendor"),
)
STAGE_IDS = tuple(s.id for s in STAGES)
COMPLETE = "complete"
FLAG_TEXT = {
    "redline": "Redline with the vendor",
    "permit_rejected": "Permit rejected, back with engineering",
    "awaiting_issue": "Approved, awaiting issue",
    "field_change": "Field change in engineering review",
    "supplement": "Supplement for an issued permit",
    "closeout_ready": "As-builts received, ready to close out",
}


@dataclass(frozen=True)
class StageInfo:
    stage: str | None  # one of STAGE_IDS, COMPLETE, or None when the job is not on the route
    flag: str | None = None


def stage_for(it: Record) -> StageInfo:
    """Engineering status first, as the rules read it: a job still in design, review or redline is at
    that stop whatever its permit says. A permit rejection sends an approved job back to engineering
    review (team answer, December 2026); the engineer then sends it to the vendor with a redline."""
    status, permit = it.status, it.permit_status
    if status == "Cancelled" or permit == "Canceled":
        return StageInfo(None)
    if status == "Engineering On Hold":
        return StageInfo(None)
    # A held permit holds the whole job, vendor work included (team decision, December 2026;
    # R04, R07 and R08 all exclude a held permit, so R12 puts it on hold).
    if permit == "On Hold":
        return StageInfo(None)
    if status == "Engineering in Progress":
        return StageInfo("design")
    if status == "Engineering Redline":
        return StageInfo("review", "redline")
    if status == "Engineering Received":
        return StageInfo("review")
    if permit == "Closed":
        return StageInfo(COMPLETE)
    if permit == "Permit Issued":  # R13A and R13 read the permit only
        return StageInfo(COMPLETE) if it.as_builts_received else StageInfo("gdbs")
    if status != "Engineering Approved":
        return StageInfo(None)
    if permit == "Permit Approved":
        return StageInfo("issued", "awaiting_issue")
    if permit == "Permit Rejected":
        return StageInfo("review", "permit_rejected")
    if permit == "Permit Submitted":
        return StageInfo("authority")
    if permit == "Not Started":
        return StageInfo("ready")
    return StageInfo(None)


def route_for(info: StageInfo, construction_state: str | None = None) -> list[dict] | None:
    """The seven stops with done / current / upcoming state, or None if the job is off the route.

    Construction sits before GDBs on the route, but a just-issued job has not been built. Its stop is
    done only once the construction record is closed out ("closed"; the state comes from
    workflow/construction.py), current while construction is open, and upcoming before it starts. A job
    complete with no construction record at all (older jobs) shows it done."""
    if info.stage is None:
        return None
    current = len(STAGES) if info.stage == COMPLETE else STAGE_IDS.index(info.stage)
    out = []
    for i, s in enumerate(STAGES):
        state = "done" if i < current else "current" if i == current else "upcoming"
        if s.id == "construction" and state == "done":
            closed = construction_state == "closed" or (
                info.stage == COMPLETE and construction_state is None
            )
            state = "done" if closed else "upcoming"
        out.append(
            {
                "id": s.id,
                "label": s.label,
                "owner": s.owner,
                "state": state,
                "flag": FLAG_TEXT.get(info.flag or "") if state == "current" else None,
            }
        )
    return out
