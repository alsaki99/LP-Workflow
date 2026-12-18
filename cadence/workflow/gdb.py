"""The GDB clock. Pure functions: no I/O, no globals.

"We usually ask vendors to get us GDBs within 7 days of permit approval so construction can use it too."
When a permit is approved, the vendor owes the GDBs a configured number of days later (5 PM New York by
default). The clock runs beside permitting and construction: it never changes who holds the job on the
main route. It stops when an as-builts receipt that includes GDBs is recorded (config: receipt_contents).

The approval day is the earliest of: an authority approval recorded here (its effective day), the day an
export first showed "Permit Approved", and, for a job that shows "Permit Approved" with neither, the day
it was first seen in that state. A job with none of these (for example one first seen already issued) has
no clock, because LP Flow cannot know when it was approved.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from cadence.core.clock import BUSINESS_TZ
from cadence.rules.aging import DEFAULT_BUSINESS_DAY_ENDS, add_business_days, end_of_business
from cadence.rules.config import GdbRules
from cadence.workflow.model import (
    APPROVE_PERMIT,
    AS_BUILTS,
    WorkflowRecords,
    split_as_builts_note,
)

OPEN_PERMITS = ("Permit Approved", "Permit Issued")


@dataclass(frozen=True)
class GdbClock:
    job_key: str
    objectid: int
    vendor: str | None
    approved_on: date
    due_at: datetime
    received_on: date | None  # None until a GDB receipt is recorded
    late: bool  # open and past due
    days_late: int  # whole days since the due day, 0 when not late

    @property
    def open(self) -> bool:
        return self.received_on is None

    @property
    def on_time(self) -> bool | None:
        """For a received clock: whether the receipt came by the deadline. None while open."""
        if self.received_on is None:
            return None
        return self.received_on <= self.due_at.date()


def due_at_for(
    approved_on: date,
    rules: GdbRules,
    holidays: frozenset[date] = frozenset(),
    ends: time = DEFAULT_BUSINESS_DAY_ENDS,
) -> datetime:
    """The moment GDBs are due: N days after approval, at the end of that day's business hours."""
    n = rules.due_after_permit_approval
    if rules.unit == "business_days":
        return end_of_business(add_business_days(approved_on, n, holidays), ends)
    return end_of_business(approved_on + timedelta(days=n), ends)


def gdb_receipts(
    records: WorkflowRecords, rules: GdbRules, voided: frozenset[int] | set[int] = frozenset()
) -> dict[str, date]:
    """job key -> the earliest day a receipt that includes GDBs arrived. As-builts alone do not count."""
    out: dict[str, date] = {}
    for d in records.deliveries:
        if d.kind != AS_BUILTS or (d.decision_id is not None and d.decision_id in voided):
            continue
        contents, _ = split_as_builts_note(d.note)
        if contents not in rules.receipt_contents:
            continue
        day = d.received_at.astimezone(BUSINESS_TZ).date()
        if d.job_key not in out or day < out[d.job_key]:
            out[d.job_key] = day
    return out


def approval_days(
    records: WorkflowRecords, effective: dict, voided: frozenset[int] | set[int] = frozenset()
) -> dict[str, date]:
    """job key -> the earliest permit approval day known."""
    out: dict[str, date] = {}

    def see(key: str, day: date) -> None:
        if key not in out or day < out[key]:
            out[key] = day

    for d in records.decisions:
        if d.action == APPROVE_PERMIT and d.id not in voided:
            see(d.job_key, d.effective_day)
    for key, it in effective.items():
        lp = records.lp_permit_approved.get(it.objectid)
        if lp is not None:
            see(key, lp)
        if it.permit_status == "Permit Approved" and key not in out:
            see(key, it.first_seen_in_state)
    return out


def derive_all(
    records: WorkflowRecords,
    effective: dict,
    work_items: list,
    rules: GdbRules,
    *,
    now: datetime,
    holidays: frozenset[date] = frozenset(),
    ends: time = DEFAULT_BUSINESS_DAY_ENDS,
    voided: frozenset[int] | set[int] = frozenset(),
) -> dict[str, GdbClock]:
    """The GDB clock of every job that has one. A cancelled, held, completed or reopened job has none."""
    if not rules.enabled:
        return {}
    approvals = approval_days(records, effective, voided)
    receipts = gdb_receipts(records, rules, voided)
    out: dict[str, GdbClock] = {}
    for w in work_items:
        it = effective.get(w.job_key)
        approved = approvals.get(w.job_key)
        if it is None or approved is None or w.court in ("excluded", "done", "on_hold"):
            continue
        if it.status != "Engineering Approved" or it.permit_status not in OPEN_PERMITS:
            continue
        if rules.start_from is not None and approved < rules.start_from:
            continue
        due = due_at_for(approved, rules, holidays, ends)
        received = receipts.get(w.job_key)
        late = received is None and now >= due
        days = max((now.astimezone(BUSINESS_TZ).date() - due.date()).days, 0) if late else 0
        out[w.job_key] = GdbClock(
            w.job_key, w.objectid, w.vendor, approved, due, received, late, days
        )
    return out
