"""The persistent local pilot: a new SQLite database, one stable invented opening export, imported once.

Everything here is invented (names, markets, job IDs). Nothing comes from Light Plan. The people and
markets live in ``pilot/config``; the opening export is built from the clock's "today" so the dates
never look stale, and the same day always gives the same file.

``build_pilot`` refuses an existing target: a running trial is never reset by mistake. Start a fresh
trial by naming a new path.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from cadence import fixtures_gen
from cadence.core.clock import Clock
from cadence.fixtures_gen import fmt
from cadence.rules.lightplan import DEFAULT_LAYOUT

VENDOR = "Pilot Vendor"
PILOT_CONFIG = Path("pilot/config")

# job id, status, permit status, business days since the milestone, footage, notes, extras
# Markets (pilot/config/markets.yaml): MKPN1 Ava; MKPS1 Ben; MKPE1 Chloe + Dev (shared);
# MKPW1 Elena; MKPC1 Farid (deliberately no jobs: the empty queue); MKPX1 Gwen (the specialist);
# MKPH1 Hugo; MKPZ9 has no engineer (the unassigned job).
LATE_VENDOR_JOB = "MKPS1.A02.001.0003.A"  # the vendor promised a date that has passed
OVERDUE_REVIEW_JOB = "MKPN1.A01.001.0002.A"
TWO_REVISIONS_JOB = "MKPE1.A03.001.0001.A"
VENDOR_WALKTHROUGH_JOB = "MKPW1.A04.001.0001.A"
UNASSIGNED_JOB = "MKPZ9.A09.001.0001.A"
SPECIALIST_JOB = "MKPX1.A05.001.0001.A"

# The OSP Engineer column: the market's engineer by name (the most common case), with a few jobs that
# name someone else, one a stranger, and the unassigned market left blank.
OSP = {
    "MKPN1": "Ava Brightwell",
    "MKPS1": "Ben Castellano",
    "MKPE1": "Chloe Dunmore",
    "MKPW1": "Elena Farrow",
    "MKPC1": "Farid Haldane",
    "MKPX1": "Gwen Ibarra",
    "MKPH1": "Hugo Jessop",
}
OSP_JOB = {
    "MKPE1.A03.001.0002.A": "Dev Okonkwo",  # the shared market's second engineer
    "MKPS1.A02.001.0002.A": "Unlisted Person",  # nobody in LP Flow: raises UNKNOWN_OSP_ENGINEER
    "MKPH1.A06.001.0002.A": "Okonkwo, Dev",  # written "Last, First" in Light Plan
}

JOBS = (
    ("MKPN1.A01.001.0001.A", "Engineering Received", "Not Started", 1, 1850, "Rev 1 package received."),
    (OVERDUE_REVIEW_JOB, "Engineering Received", "Not Started", 7, 920, "Waiting on review since last week."),
    (LATE_VENDOR_JOB, "Engineering Redline", "Not Started", 3, 2400, "Redline went back to the vendor."),
    ("MKPS1.A02.001.0001.A", "Engineering Received", "Not Started", 0, 640, "Arrived this morning."),
    (TWO_REVISIONS_JOB, "Engineering Received", "Not Started", 1, 3100, "Can go back and forth twice."),
    ("MKPE1.A03.001.0002.A", "Engineering Received", "Not Started", 2, 780, "Second job in the shared market."),
    (VENDOR_WALKTHROUGH_JOB, "Engineering in Progress", "Not Started", 6, 4200, "Vendor is designing."),
    (SPECIALIST_JOB, "Engineering Received", "Not Started", 1, 1500, "Needs specialist knowledge: rail crossing."),
    ("MKPH1.A06.001.0001.A", "Engineering Approved", "Not Started", 2, 1100, "Ready for permit submission."),
    ("MKPH1.A06.001.0002.A", "Engineering Approved", "Permit Submitted", 9, 870, "With the authority."),
    ("MKPN1.A01.001.0003.A", "Engineering Approved", "Permit Rejected", 2, 1320, "Permit comments received."),
    ("MKPS1.A02.001.0002.A", "Engineering Approved", "Permit Approved", 4, 540, "Awaiting issue."),
    ("MKPE1.A03.001.0003.A", "Engineering Approved", "Permit Issued", 20, 1960, "GDBs outstanding."),
    ("MKPW1.A04.001.0002.A", "Engineering Approved", "Permit Issued", 30, 700, "GDBs received."),
    (UNASSIGNED_JOB, "Engineering Received", "Not Started", 1, 980, "Market has no engineer yet."),
)  # fmt: skip


def business_days_back(today: date, n: int) -> date:
    day = today
    while n > 0:
        day -= timedelta(days=1)
        if day.weekday() < 5:
            n -= 1
    return day


def pilot_rows(today: date) -> list[dict]:
    """The opening export as it would come from Light Plan, with invented content."""
    rows = []
    for i, (job_id, status, permit, back, footage, notes) in enumerate(JOBS, start=1):
        market = job_id.split(".")[0]
        project, segment, section, letter = job_id.split(".")[1:]
        milestone = business_days_back(today, back)
        approved = status == "Engineering Approved"
        returned = status == "Engineering Redline"
        design = status == "Engineering in Progress"
        received = milestone - timedelta(days=4) if approved else milestone
        start = milestone if design else received - timedelta(days=18)
        rows.append(
            dict.fromkeys(DEFAULT_LAYOUT.keys)
            | {
                "objectid": 970_000 + i * 10,
                "permitname": job_id,
                "market": market,
                "project": project,
                "segment": segment,
                "section": section,
                "status": status,
                "permitstatus": permit,
                "engineering_vendor": VENDOR,
                "municipality": "Pilot Township",
                "permit_identifier": letter,
                "related_section": job_id.rsplit(".", 1)[0],
                "osp_engineer": OSP_JOB.get(job_id, OSP.get(market)),
                "engineering_notes": notes,
                "engineering_in_progress": fmt(start),
                "for_engineering_received": None if design else fmt(received),
                "engineering_received": None if design else fmt(received),
                "engineering_approved": fmt(milestone) if approved else None,
                "internal_redline": fmt(milestone) if returned else None,
                "estimated_issued": fmt(today + timedelta(days=14))
                if permit in ("Permit Submitted", "Permit Approved")
                else None,
                "total_distance_ft": footage,
                "engineering_version": "2" if returned else "1",
                "build_type": "Underground",
                "ug_route_type": "Bore",
                "conduit_count": "2",
                "depth_in": "48",
                "permitnumber": f"ROW-PILOT-{i:04d}"
                if permit in ("Permit Approved", "Permit Issued")
                else None,
                "created_date": fmt(start - timedelta(days=7)),
                "last_edited_date": fmt(milestone),
            }
        )
    return rows


@dataclass
class PilotResult:
    target: Path
    jobs: int
    import_message: str


class PilotTargetExists(Exception):
    """The target database already exists, so nothing was changed."""


def build_pilot(target: Path, config_dir: Path, clock: Clock) -> PilotResult:
    """Migrate a NEW database at ``target`` and import the invented opening export once."""
    from cadence.rules.config import load_config
    from cadence.services import ConfigProvider, Reader
    from cadence.store import db
    from cadence.store import workflow as store
    from cadence.store.importer import import_file

    target = Path(target)
    if target.exists():
        raise PilotTargetExists(
            f"{target} already exists. A running trial is never reset: choose a new --target for a fresh trial."
        )
    url = f"sqlite:///{target}"
    config = load_config(config_dir)
    db.upgrade(url)
    engine = db.make_engine(url)
    sessions = db.make_session_factory(engine)
    try:
        today = clock.today()
        with tempfile.TemporaryDirectory(prefix="lp-flow-pilot-") as folder:
            path = Path(folder) / clock.now().strftime("engineering_editor-%m-%d-%Y_%H_%M_%S.json")
            fixtures_gen.write(pilot_rows(today), path)
            outcome = import_file(
                path,
                sessions,
                clock,
                emit_removed=config.rules.emit_removed_events,
                capture_lessons=True,
                imported_by="synthetic-pilot",
                initial_only=True,
            )
        if outcome.status != "ok":
            raise RuntimeError(f"Could not load the pilot opening export: {outcome.message}")
        # the one vendor commitment that has already been missed
        provider = ConfigProvider(config_dir)
        reader = Reader(sessions, provider, clock, 30 * 24, workflow_owned=True)
        item = next(w for w in reader.view().work_items if w.job_id == LATE_VENDOR_JOB)
        eng = provider.get().markets.markets[item.market].engineers[0]
        store.add_forecast(
            sessions,
            job_key=item.job_key,
            objectid=item.objectid,
            job_id=item.job_id,
            for_status=item.status,
            for_permit_status=item.permit_status,
            forecast_on=business_days_back(today, 2),
            entered_by=eng,
            entered_at=clock.now(),  # must not predate the job's first appearance
        )
    finally:
        engine.dispose()
    return PilotResult(target, len(JOBS), outcome.message)
