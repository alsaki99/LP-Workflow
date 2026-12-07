"""Named fictional jobs for hands-on testing in the shared demo."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(frozen=True)
class Scenario:
    number: int
    title: str
    persona: str
    task: str
    status: str
    permit: str
    court: str
    market: str = "MKTA1"
    vendor: str | None = "Vendor A"
    days_waiting: int = 1
    duplicates: bool = False
    as_builts: bool = False

    @property
    def job_id(self) -> str:
        return f"{self.market}.D{self.number:02d}.001.0001.A"


SCENARIOS = {
    "Engineering and vendor handoffs": (
        Scenario(
            1,
            "Brookfield Backbone",
            "Engineer One",
            "Approve the design and check that it appears in Permitting One's actions.",
            "Engineering Received",
            "Not Started",
            "engineer",
        ),
        Scenario(
            2,
            "Copperline Crossing",
            "Manager One",
            "Assign the B1 review to Engineer One. Switch to Engineer One, open the assigned review, and send it back.",
            "Engineering Received",
            "Not Started",
            "engineer",
            market="MKTB1",
        ),
        Scenario(
            3,
            "Willow Span Revision",
            "Vendor One",
            "Submit revised drawings. Switch to Engineer One and check that the job is back in their actions.",
            "Engineering Redline",
            "Not Started",
            "vendor",
        ),
        Scenario(
            4,
            "Stonegate Redline",
            "Vendor One",
            "Find a late redline and add a promised date. Compare the job detail with the queue CSV.",
            "Engineering Redline",
            "Not Started",
            "vendor",
            days_waiting=8,
        ),
        Scenario(
            5,
            "Boundary Span Design",
            "Vendor One",
            "Forecast a delivery date, then submit the first drawings for review.",
            "Engineering in Progress",
            "Not Started",
            "vendor",
            days_waiting=8,
        ),
        Scenario(
            6,
            "West Basin Survey",
            "Manager One",
            "Check that Engineer One can open the assigned Copperline review while this other B1 job stays outside their access.",
            "Engineering Received",
            "Not Started",
            "engineer",
            market="MKTB1",
        ),
    ),
    "Permitting and closeout": (
        Scenario(
            7,
            "Maple Commerce Filing",
            "Permitting One",
            "Record a permit submission and find the job under Waiting while the authority has it.",
            "Engineering Approved",
            "Not Started",
            "permitting",
        ),
        Scenario(
            8,
            "Harborfield Authority Review",
            "Permitting One",
            "Record authority approval and check that the permit comes back for issuance.",
            "Engineering Approved",
            "Permit Submitted",
            "authority",
        ),
        Scenario(
            9,
            "North Mill Rejection",
            "Engineer One",
            "Send a rejected permit back with a redline. Resubmit as Vendor One, then approve and check that permitting can file again.",
            "Engineering Approved",
            "Permit Rejected",
            "engineer",
        ),
        Scenario(
            10,
            "Silver Brook Issuance",
            "Permitting One",
            "Record permit issuance and check that the job moves to Vendor One for as-builts.",
            "Engineering Approved",
            "Permit Approved",
            "permitting",
        ),
        Scenario(
            11,
            "Alder Yard As-Builts",
            "Vendor One",
            "Record the as-built receipt. Verify the job leaves the active queue and is searchable as complete.",
            "Engineering Approved",
            "Permit Issued",
            "vendor",
        ),
        Scenario(
            12,
            "South Meadow Closeout",
            "Manager One",
            "Find a completed job by name and check its route and recorded dates.",
            "Engineering Approved",
            "Permit Issued",
            "done",
            as_builts=True,
        ),
    ),
    "Exceptions and oversight": (
        Scenario(
            13,
            "Juniper Corridor Hold",
            "Vendor One",
            "Find the held design and verify it stays out of the active list while the permit is on hold.",
            "Engineering Redline",
            "On Hold",
            "on_hold",
            days_waiting=12,
        ),
        Scenario(
            14,
            "East Parcel Cancellation",
            "Manager One",
            "Find the canceled job and check that it has no active workflow action.",
            "Engineering Approved",
            "Canceled",
            "excluded",
        ),
        Scenario(
            15,
            "Orchard Crossing Unassigned Vendor",
            "Manager One",
            "Open the No vendor count on Team and check that this late design appears in the drill-down.",
            "Engineering in Progress",
            "Not Started",
            "vendor",
            vendor=None,
            days_waiting=55,
        ),
        Scenario(
            16,
            "Pine Terrace Unassigned Review",
            "Manager One",
            "Find this unmapped-market review in To-do and assign it to Engineer One.",
            "Engineering Received",
            "Not Started",
            "engineer",
            market="MKTZZ",
            days_waiting=8,
        ),
        Scenario(
            17,
            "Moss Landing Duplicate",
            "Manager One",
            "Search the job ID and inspect both active versions before deciding which to work on.",
            "Engineering Received",
            "Not Started",
            "engineer",
            duplicates=True,
        ),
        Scenario(
            18,
            "Birch Passage Pending SOW",
            "Manager One",
            "Use Exceptions and verify this status lands in the review list for rows without a matching rule.",
            "Pending Executed SOW",
            "Not Started",
            "needs_look",
        ),
    ),
}


def scenario_rows(today: date) -> list[dict]:
    rows = []
    for group in SCENARIOS.values():
        for case in group:
            waiting_since = today - timedelta(days=case.days_waiting)
            start = (
                waiting_since
                if case.status == "Engineering in Progress"
                else waiting_since - timedelta(days=20)
            )
            received = None
            if case.status == "Engineering Received":
                received = waiting_since.isoformat()
            elif case.status in ("Engineering Approved", "Engineering Redline"):
                received = (waiting_since - timedelta(days=2)).isoformat()
            rows.append(
                {
                    "objectid": 980_000 + case.number * 10,
                    "permitname": case.job_id,
                    "market": case.market,
                    "project": case.title,
                    "status": case.status,
                    "permitstatus": case.permit,
                    "engineering_vendor": case.vendor,
                    "municipality": "Sample Borough",
                    "permit_identifier": "A",
                    "related_section": case.job_id.rsplit(".", 1)[0],
                    "engineering_in_progress": start.isoformat(),
                    "engineering_received": received,
                    "engineering_approved": waiting_since.isoformat()
                    if case.status == "Engineering Approved"
                    else None,
                    "internal_redline": waiting_since.isoformat()
                    if case.status == "Engineering Redline"
                    else None,
                    "as_builts_recieved": today.isoformat() if case.as_builts else None,
                    "last_edited_date": today.isoformat(),
                }
            )
            if case.duplicates:
                rows.append(
                    rows[-1]
                    | {"objectid": rows[-1]["objectid"] + 1, "engineering_vendor": "Vendor B"}
                )
    return rows
