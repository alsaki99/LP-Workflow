"""Named fictional jobs for hands-on testing in the shared demo."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from cadence.fixtures_gen import MARKET_ENGINEER, UNKNOWN_ENGINEER, fmt
from cadence.rules.lightplan import DEFAULT_LAYOUT

MUNICIPALITIES = {
    ("MKTA1", "A04"): "Brookfield Township",
    ("MKTA1", "A07"): "Borough of North Mill",
    ("MKTA1", "A11"): "South Meadow Township",
    ("MKTB1", "B03"): "West Basin Borough",
    ("MKTZZ", "A12"): "Pine Terrace Township",
}


@dataclass(frozen=True)
class Scenario:
    number: int
    title: str
    persona: str
    task: str
    status: str
    permit: str
    court: str
    route: str
    footage: int
    notes: str
    market: str = "MKTA1"
    vendor: str | None = "Vendor A"
    days_waiting: int = 1
    duplicates: bool = False
    osp: str | None = (
        "market"  # the OSP Engineer column: the market's engineer, a name, or None (blank)
    )
    method: str = "Bore"
    redline: str | None = None

    @property
    def job_id(self) -> str:
        return f"{self.market}.{self.route}"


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
            "A04.006.0042.A",
            2860,
            "Review the revised bore profile and handhole callouts along the industrial park frontage.\n"
            "Rev 2 package includes sheets C-03 through C-07 and the updated utility survey.",
        ),
        Scenario(
            2,
            "Copperline Crossing",
            "Manager One",
            "Assign the B1 review to Engineer One. Switch to Engineer One, open the assigned review, and send it back.",
            "Engineering Received",
            "Not Started",
            "engineer",
            "B03.014.0106.A",
            410,
            "County road crossing package is in. Check casing length and entry pit setbacks.",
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
            "A04.006.0043.A",
            1720,
            "Move the proposed handhole clear of the driveway apron and revise the restoration limits.",
            redline="C-04: Shift HH-06 8 ft east, outside the driveway flare. Update the paving detail.",
        ),
        Scenario(
            4,
            "Stonegate Redline",
            "Vendor One",
            "Find a late redline and add a promised date. Compare the job detail with the queue CSV.",
            "Engineering Redline",
            "Not Started",
            "vendor",
            "A04.006.0044.A",
            980,
            "Return a profile showing the storm sewer clearance and proposed pothole locations.",
            days_waiting=8,
            redline="C-05: Add rim and invert elevations at the storm crossing.\n"
            "Mark two test pits and confirm the proposed vertical clearance in the profile.",
        ),
        Scenario(
            5,
            "Boundary Span Design",
            "Vendor One",
            "Forecast a delivery date, then submit the first drawings for review.",
            "Engineering in Progress",
            "Not Started",
            "vendor",
            "A04.009.0071.A",
            3460,
            "Walkout complete. Show existing handholes and the tie-in to the neighboring section.",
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
            "B03.014.0108.A",
            2180,
            "Check that the plan ties to the latest survey at both ends of the frontage.",
            market="MKTB1",
            vendor="Vendor B",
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
            "A07.011.0095.A",
            1240,
            "Engineering cleared the local road package. Include the traffic control and restoration sheets.",
            method="Open cut",
        ),
        Scenario(
            8,
            "Harborfield Authority Review",
            "Permitting One",
            "Record authority approval and check that the permit comes back for issuance.",
            "Engineering Approved",
            "Permit Submitted",
            "authority",
            "A07.011.0096.A",
            2670,
            "Borough acknowledged the right-of-way application. Review is pending.",
            days_waiting=12,
        ),
        Scenario(
            9,
            "North Mill Rejection",
            "Engineer One",
            "Send a rejected permit back with a redline. Resubmit as Vendor One, then approve and check that permitting can file again.",
            "Engineering Approved",
            "Permit Rejected",
            "engineer",
            "A07.012.0104.A",
            2160,
            "Reviewer returned the package for missing storm sewer crossing depths on sheet 4.\n"
            "Resubmit the bore profile and utility clearance table together under the original application.",
            days_waiting=3,
            redline="Authority comment 2: Show the depth to the proposed conduit and the existing storm pipe "
            "at the North Mill Road crossing. Add the survey date and utility locating reference.",
        ),
        Scenario(
            10,
            "Silver Brook Issuance",
            "Permitting One",
            "Record permit issuance and check that the job moves to Vendor One for as-builts.",
            "Engineering Approved",
            "Permit Approved",
            "permitting",
            "A07.012.0105.A",
            790,
            "Road occupancy permit approved. Confirm the issuance notice and work window.",
            days_waiting=4,
        ),
        Scenario(
            11,
            "Alder Yard As-Builts",
            "Vendor One",
            "Record the as-built receipt. Verify the job leaves the active queue and is searchable as complete.",
            "Engineering Approved",
            "Permit Issued",
            "vendor",
            "A11.018.0164.A",
            3820,
            "Collect redlines and the final GDB from the field crew for the installed conduit.",
            days_waiting=14,
        ),
        Scenario(
            12,
            "South Meadow Closeout",
            "Manager One",
            "Find a completed job by name and check its route and recorded dates.",
            "Engineering Approved",
            "Closed",
            "done",
            "A11.018.0165.A",
            1940,
            "Final GDB and as-built sheet set received. Field footage and handholes reconciled.\n"
            "The installed route is 1,940 ft, including the extra slack at HH-12.",
            days_waiting=35,
        ),
        Scenario(
            19,
            "Maple Commerce State Road Crossing",
            "Permitting One",
            "Compare the state road crossing with the borough frontage permit in the same section.",
            "Engineering Approved",
            "Permit Submitted",
            "authority",
            "A07.011.0095.B",
            340,
            "Separate state ROW application for the highway crossing. Bore profile and MOT included.",
            days_waiting=19,
        ),
        Scenario(
            20,
            "Quarry Road Restoration",
            "Manager One",
            "Find the closed permit and verify it stays out of active work.",
            "Engineering Approved",
            "Closed",
            "done",
            "A11.019.0172.A",
            5650,
            "Final paving inspection passed. The township closed the road opening permit.",
            vendor="Vendor B",
            days_waiting=42,
            method="Open cut",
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
            "A11.019.0170.A",
            1510,
            "Hold the revision while the township confirms its planned drainage replacement.",
            days_waiting=12,
            redline="Hold the proposed route on C-02 pending township confirmation of the storm main limits.",
        ),
        Scenario(
            14,
            "East Parcel Cancellation",
            "Manager One",
            "Find the canceled job and check that it has no active workflow action.",
            "Engineering Approved",
            "Canceled",
            "excluded",
            "A11.019.0173.A",
            670,
            "This crossing was canceled after the route shifted to the existing conduit bank.",
            days_waiting=20,
        ),
        Scenario(
            15,
            "Orchard Crossing Unassigned Vendor",
            "Manager One",
            "Open the No vendor count on Team and check that this late design appears in the drill-down.",
            "Engineering in Progress",
            "Not Started",
            "vendor",
            "A04.009.0072.A",
            2970,
            "Walkout notes are available. This design is waiting for a vendor assignment.",
            vendor=None,
            days_waiting=55,
            osp=None,
        ),
        Scenario(
            16,
            "Pine Terrace Unassigned Review",
            "Manager One",
            "Find this unmapped-market review in To-do and assign it to Engineer One.",
            "Engineering Received",
            "Not Started",
            "engineer",
            "A12.002.0018.A",
            2370,
            "First review package arrived before engineering coverage was set up for this market.",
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
            "A11.018.0166.A",
            1375,
            "Two active records were returned for the same permit. Confirm which plan is current.",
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
            "A04.009.0073.A",
            4720,
            "The route limits are scoped. Awaiting the signed statement of work to start design.",
            vendor=None,
            osp=UNKNOWN_ENGINEER,
        ),
        Scenario(
            21,
            "West Basin Pole Line",
            "Manager One",
            "Filter to market B1 and find the aerial route waiting for design.",
            "Engineering in Progress",
            "Not Started",
            "vendor",
            "B03.015.0112.A",
            6230,
            "Complete pole inventory and confirm existing attachments before preparing the design.",
            market="MKTB1",
            vendor="Vendor B",
            days_waiting=11,
            method="Aerial",
        ),
    ),
}


def scenario_titles() -> dict[str, str]:
    return {case.job_id: case.title for group in SCENARIOS.values() for case in group}


def scenario_rows(today: date) -> list[dict]:
    rows = []
    for group in SCENARIOS.values():
        for case in group:
            milestone = today - timedelta(days=case.days_waiting)
            permitted = case.permit in {
                "Permit Submitted",
                "Permit Rejected",
                "Permit Approved",
                "Permit Issued",
                "Closed",
            }
            reviewed = case.status == "Engineering Approved"
            returned = case.status == "Engineering Redline"
            started = case.status != "Pending Executed SOW"
            design = case.status == "Engineering in Progress"
            approved = milestone - timedelta(days=14) if permitted else milestone
            received = approved - timedelta(days=3) if reviewed or returned else milestone
            start = milestone if design else received - timedelta(days=18)
            project, segment, section, letter = case.route.split(".")
            underground = case.method != "Aerial"
            rows.append(
                dict.fromkeys(DEFAULT_LAYOUT.keys)
                | {
                    "objectid": 980_000 + case.number * 10,
                    "permitname": case.job_id,
                    "market": case.market,
                    "project": project,
                    "segment": segment,
                    "section": section,
                    "status": case.status,
                    "permitstatus": case.permit,
                    "engineering_vendor": case.vendor,
                    "municipality": MUNICIPALITIES[case.market, project],
                    "permit_identifier": letter,
                    "related_section": case.job_id.rsplit(".", 1)[0],
                    "osp_engineer": MARKET_ENGINEER.get(case.market)
                    if case.osp == "market"
                    else case.osp,
                    "engineering_notes": case.notes,
                    "redline_summary": case.redline,
                    "received_conduit_package": "Yes"
                    if underground and started and not design
                    else None,
                    "received_conduit_package_details": (
                        "Plan and profile, utility crossings, conduit quantities, and typical trench or bore details."
                        if underground and started and not design
                        else None
                    ),
                    "engineering_in_progress": fmt(start) if started else None,
                    "for_engineering_received": fmt(received) if started and not design else None,
                    "engineering_received": fmt(received) if started and not design else None,
                    "engineering_approved": fmt(approved) if reviewed else None,
                    "internal_redline": fmt(milestone) if returned else None,
                    "estimated_issued": fmt(today + timedelta(days=14))
                    if case.permit in ("Permit Submitted", "Permit Approved")
                    else None,
                    "total_distance_ft": case.footage,
                    "engineering_version": "2" if returned else "1" if started else None,
                    "build_type": "Underground" if underground else "Aerial",
                    "ug_route_type": case.method if underground else None,
                    "conduit_count": "2" if underground else None,
                    "depth_in": ("48" if case.method == "Bore" else "36") if underground else None,
                    "permitnumber": f"ROW-{milestone:%Y}-{400 + case.number:04d}"
                    if case.permit in ("Permit Approved", "Permit Issued", "Closed")
                    else None,
                    "created_date": fmt(start - timedelta(days=7) if started else milestone),
                    "last_edited_date": fmt(milestone),
                }
            )
            if case.duplicates:
                rows.append(
                    rows[-1]
                    | {"objectid": rows[-1]["objectid"] + 1, "engineering_vendor": "Vendor B"}
                )
    return rows
