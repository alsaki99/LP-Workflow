"""A realistic, invented backlog for demos: every project is simulated step by step.

`fixtures_gen.py` draws random dates per status, which gives 400-day waits and nearly everything
late. This module instead walks each project through the real process (vendor design, engineer
review, redlines, permit submission, authority decision, rejection loop, issue, as-builts, closing)
with realistic durations, as a list of dated changes. The export for any morning is that list
replayed up to the morning, so the daily files agree with each other and the app sees real
day-to-day movement.

Everything is invented: names, markets, towns, vendors and phrases. Deterministic for a given seed.
Pure except `write_exports` and `write_projects_csv`.

Duplicate IDs include cancelled predecessors and a few conflicting active rows.
Two other deliberate data problems are planted:
  1. one job in Engineering Received has no engineering_received date (MISSING_AGE_DATE);
  2. one job's related_section disagrees with its job ID (BAD_JOB_ID).
Two Pending Executed SOW rows also appear as "no rule" exceptions (the rules do not cover that status).
"""

from __future__ import annotations

import csv
import random
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import yaml

from cadence.fixtures_gen import fmt, write
from cadence.rules.lightplan import DEFAULT_LAYOUT

SEED_CONFIG_DIR = Path(__file__).resolve().parents[1] / "seed" / "config"

VENDORS = (
    "Alderbrook Design Group",
    "Copperfield Engineering",
    "Larkspur Network Design",
    "Northwind Plans & Surveys",
    "Stonebridge Outside Plant",
    "Wrenfield Associates",
)
MUNICIPALITIES = (
    "Ashford",
    "Bellmere",
    "Cranwick",
    "Dunmoor",
    "Elmstead",
    "Fairhollow",
    "Glenrock",
    "Hartwell",
    "Ivywood",
    "Juniper Falls",
    "Kettering Green",
    "Lindenmoor",
    "Marlow Bridge",
    "Norwick",
    "Oakhaven",
    "Pinecrest",
    "Quarry Hill",
    "Redfern",
    "Saltmarsh",
    "Thornbury",
    "Upland Park",
    "Verdane",
    "Westerly Cross",
    "Yarrow",
    "Zephyr Heights",
)
# Relative project volume per market (markets without an entry count as 1).
MARKET_WEIGHTS = {
    "MKNTH": 20,
    "MKSTH": 16,
    "MKEST": 14,
    "MKWST": 13,
    "MKCTR": 11,
    "MKRVR": 10,
    "MKLKE": 9,
    "MKHLL": 7,
}
REDLINE_PHRASES = (
    "Bore depth under rail crossing not shown",
    "Pole attachment heights missing on sheet 4",
    "Add EOP and ROW dimension references on sheet 6",
    "Change bore to open cut in plan view; update notes and quantities",
    "Offsets from existing utilities missing on the profile",
    "Handhole spacing exceeds the design standard between stations 12 and 15",
    "Traffic control plan not included for the arterial crossing",
    "Conduit count on the callout does not match the quantities table",
    "Full-lane pavement restoration callout needed on Main Street",
    "Existing gas main conflict not addressed at the intersection",
    "Aerial span exceeds the allowed length; add an intermediate pole",
    "Sheet index and revision block out of date",
)
REJECTION_PHRASES = (
    "Authority requires a traffic control plan for the state route crossing",
    "Authority wants the restoration detail revised to match the town standard",
    "Right-of-way width differs from the town record; revise the plan view",
    "Authority asked for potholing locations at the water main crossing",
    "Permit application needs the revised pole loading sheet",
    "Authority rejected the open-cut crossing; bore is required",
)
BUILD_TYPES = ("Underground", "Underground", "Underground", "Aerial", "Hybrid")
ROUTE_COLOURS = ("Orange", "Blue", "Green", "Red")

SPAN_DAYS = 300  # starts spread over about ten months
STREAM = 5  # a label for the random streams; changing it reshuffles the whole dataset
OVERRUN_SHARE = 0.15  # designs that run past the 45-day mark (late for the vendor)
PACKAGE_SHARE = 0.35  # share of work that arrives in multi-section packages
RAMP = 2.0  # >1 puts more starts in recent weeks (a programme that is ramping up)
DUPLICATE_SHARE = 0.04
ACTIVE_DUPLICATE_SHARE = 0.01
MISSING_PERMIT_NUMBER_SHARE = 0.40
EXTRA_DAYS_FOR_SIDE = {  # side-state projects start early enough for the side state to be reached
    "cancel": (30, 250),
    "reeng": (65, 140),
}


# ---- calendar helpers ------------------------------------------------------------------------


def roll(d: date) -> date:
    """Move a weekend date to the nearest weekday (Saturday to Friday, Sunday to Monday), so work
    is not piled onto Mondays."""
    if d.weekday() == 5:
        return d - timedelta(days=1)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def roll_back(d: date) -> date:
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def add_bdays(d: date, n: int) -> date:
    """n business days after d (d is rolled to a weekday first)."""
    d = roll(d)
    while n > 0:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def business_days_back(as_of: date, count: int) -> list[date]:
    """The last `count` business days up to and including as_of, oldest first."""
    out: list[date] = []
    d = as_of
    while len(out) < count:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out[::-1]


# ---- people and places -----------------------------------------------------------------------


@dataclass(frozen=True)
class Place:
    code: str
    primary: str  # engineer id
    vendors: tuple[str, str]
    backup: str | None = None  # the market's second engineer, when it has one


def load_people(config_dir: Path = SEED_CONFIG_DIR):
    """(markets in file order, engineer id -> name) from the seed config."""
    markets = yaml.safe_load((config_dir / "markets.yaml").read_text())["markets"]
    users = yaml.safe_load((config_dir / "users.yaml").read_text())["users"]
    names = {u["id"]: u["name"] for u in users}
    places = [
        Place(
            m["code"],
            m["engineers"][0],
            (VENDORS[i % 6], VENDORS[(i + 1) % 6]),
            m["engineers"][1] if len(m["engineers"]) > 1 else None,
        )
        for i, m in enumerate(markets)
    ]
    return places, names


# ---- the simulation --------------------------------------------------------------------------


@dataclass
class Project:
    index: int
    objectid: int
    market: str
    vendor: str
    parts: tuple[str, str, str, str, str]  # market, project, segment, section, letter
    start: date
    created: date
    side: str | None
    seed_key: str
    municipality: str
    distance: float
    build_type: str
    ug_route: str | None
    conduits: int
    depth: int
    width: str | None
    osp: str | None  # the OSP Engineer column
    pm: str
    cm: str
    colours: list[str]
    events: list[tuple[date, dict[str, Any]]] = field(default_factory=list)
    problem: str | None = None  # "missing_received" | "bad_related"
    design_days: int | None = None  # a package's shared vendor design time
    hold_on: date | None = None  # when a held project was put on hold

    @property
    def job_id(self) -> str:
        return ".".join(self.parts)


class _Sim:
    """Builds one project's dated changes. Each project has its own random stream."""

    def __init__(self, p: Project, rng: random.Random, as_of: date):
        self.p, self.rng, self.as_of = p, rng, as_of
        self.version = 1
        self.notes: list[str] = []

    def ev(self, d: date, **f: Any) -> None:
        self.p.events.append((d, f))

    def add_note(self, day: date, text: str) -> str:
        self.notes.append(f"{day:%m/%d/%Y} {text}")
        return "\n".join(self.notes)

    # durations
    def design_days(self) -> int:
        return int(round(self.rng.triangular(15, 45, 25)))

    def review_bdays(self) -> int:
        r = self.rng
        if r.random() < 0.22:  # a slow review, past the 2 business day target
            return r.choices([3, 4, 5, 6, 7, 8], [28, 26, 18, 14, 9, 5])[0]
        return r.choices([0, 1, 2, 3], [18, 36, 36, 10])[0]

    def vendor_return_bdays(self) -> int:
        return self.rng.choices([1, 2, 3, 4, 5], [28, 36, 20, 10, 6])[0]

    def design(self, start: date, low: int = 15, high: int = 45, days: int | None = None) -> date:
        if days is None:
            days = int(round(self.rng.triangular(low, high, 25)))
            if high == 45 and self.rng.random() < OVERRUN_SHARE:
                days = self.rng.randint(46, 80)
        d = roll(start + timedelta(days=days))
        details = {}
        if self.p.index % 7 == 0:
            details["engineering_notes"] = self.add_note(
                d,
                f"Vendor print Rev {self.version} received for QC.\n"
                f"Check the cover sheet and route limits for {self.p.municipality}.",
            )
        self.ev(
            d,
            status="Engineering Received",
            for_engineering_received=d,
            engineering_received=d,
            engineering_version=str(self.version),
            **details,
        )
        return d

    def review(self, t_recv: date, first: bool, resubmit: bool) -> date:
        """Review (and any redline loops) from a Received date; returns the approval date and
        records the approval event."""
        rng = self.rng
        n = 0
        while True:
            t_dec = add_bdays(t_recv, self.review_bdays())
            redline_p = 0.30 if (first and n == 0) else 0.15
            n += 1
            if rng.random() < redline_p:
                phrase = rng.choice(REDLINE_PHRASES)
                summary = (
                    f"Rev {self.version} QC: {phrase}.\n"
                    f"Cloud the correction and return the revised drawing set as Rev {self.version + 1}."
                )
                self.ev(
                    t_dec,
                    status="Engineering Redline",
                    internal_redline=t_dec,
                    redline_summary=summary,
                    engineering_notes=self.add_note(
                        t_dec, f"Sent Rev {self.version} back to vendor. {phrase}."
                    ),
                )
                back = add_bdays(t_dec, self.vendor_return_bdays())
                self.version += 1
                self.ev(
                    back,
                    status="Engineering Received",
                    engineering_received=back,
                    engineering_version=str(self.version),
                    engineering_notes=self.add_note(
                        back,
                        f"Rev {self.version} received. Check the area marked on the prior print.",
                    ),
                )
                t_recv = back
                continue
            up: dict[str, Any] = {
                "status": "Engineering Approved",
                "engineering_approved": t_dec,
                "permitstatus": "Permit Submitted" if resubmit else "Not Started",
            }
            if self.notes:
                next_action = "Ready to refile." if resubmit else "Release the print to Permitting."
                up["engineering_notes"] = self.add_note(
                    t_dec, f"QC approved Rev {self.version}. {next_action}"
                )
            self.ev(t_dec, **up)
            return t_dec

    def build(self) -> None:
        p, rng = self.p, self.rng
        self.ev(
            p.start,
            status="Engineering in Progress",
            permitstatus="Not Started",
            engineering_in_progress=p.start,
            engineering_version="1",
        )
        t_recv = self.design(p.start, days=p.design_days)
        t_appr = self.review(t_recv, first=True, resubmit=False)
        self.ev(t_appr, estimated_issued=t_appr + timedelta(days=rng.randint(35, 80)))
        if p.side == "reeng":
            r = t_appr + timedelta(days=rng.randint(4, 24))
            r = roll(r)
            s = roll(t_appr + timedelta(days=rng.randint(2, 6)))
            if s < r:  # permitting had already submitted when engineering reopened the job
                self.ev(s, permitstatus="Permit Submitted")
            self.ev(
                r,
                status="Engineering in Progress",
                permitstatus="Not Started",
                engineering_approved=None,
                engineering_in_progress=r,
            )
            self.version += 1
            t_recv = self.design(r, 12, 30)
            t_appr = self.review(t_recv, first=False, resubmit=False)
        self.permit_phase(t_appr)

    def submit_delay(self) -> int:
        return int(round(self.rng.triangular(2, 10, 5)))

    def authority_days(self) -> int:
        return int(round(self.rng.triangular(15, 60, 30)))

    def permit_phase(self, t_appr: date) -> None:
        rng = self.rng
        sub = roll(t_appr + timedelta(days=self.submit_delay()))
        self.ev(sub, permitstatus="Permit Submitted")
        for attempt in range(3):
            decision = roll(sub + timedelta(days=self.authority_days()))
            if rng.random() < (0.15, 0.08, 0.0)[attempt]:
                note = rng.choice(REJECTION_PHRASES)
                self.ev(
                    decision,
                    permitstatus="Permit Rejected",
                    engineering_notes=self.add_note(decision, f"Permit returned. {note}."),
                )
                y = add_bdays(decision, rng.randint(1, 3))
                self.ev(
                    y,
                    status="Engineering Redline",
                    internal_redline=y,
                    redline_summary=(
                        f"Rev {self.version} permit correction: {note}.\n"
                        "Include a response to the authority comment with the revised sheets."
                    ),
                    engineering_notes=self.add_note(y, "Sent authority markups to the vendor."),
                )
                z = roll(y + timedelta(days=rng.randint(2, 6)))
                self.version += 1
                self.ev(
                    z,
                    status="Engineering Received",
                    engineering_received=z,
                    engineering_version=str(self.version),
                    engineering_notes=self.add_note(
                        z,
                        f"Rev {self.version} received for a check against the authority comments.",
                    ),
                )
                sub = self.review(z, first=False, resubmit=True)
                continue
            break
        number = f"P-{rng.randint(10000, 99999)}"
        number_rng = random.Random(f"{self.p.seed_key}:permit-number")
        if number_rng.random() < MISSING_PERMIT_NUMBER_SHARE:
            number = None
        self.ev(decision, permitstatus="Permit Approved", permitnumber=number)
        issued = roll(decision + timedelta(days=rng.randint(3, 15)))
        self.ev(issued, permitstatus="Permit Issued")
        builts = roll(issued + timedelta(days=rng.randint(20, 90)))
        self.ev(builts, as_builts_recieved=builts)
        if rng.random() < 0.5:
            self.ev(roll(builts + timedelta(days=rng.randint(5, 40))), permitstatus="Closed")


def _cut(events: list[tuple[date, dict]], before: date) -> list[tuple[date, dict]]:
    return [e for e in events if e[0] < before]


def _first(events, key: str, value: Any) -> date | None:
    for d, f in events:
        if f.get(key) == value:
            return d
    return None


def _apply_side(p: Project, rng: random.Random, as_of: date) -> None:
    """Side states cut the natural timeline short and add one change."""
    ev = p.events
    if p.side == "cancel":
        last = max(d for d, _ in ev)
        hi = min(as_of - timedelta(days=1), last)
        lo = p.start + timedelta(days=5)
        c = roll_back(lo + timedelta(days=rng.randint(0, max(0, (hi - lo).days))))
        p.events = _cut(ev, c) + [
            (
                c,
                dict(
                    status="Cancelled",
                    permitstatus="Canceled",
                    engineering_cancelled=c,
                ),
            )
        ]
    elif p.side == "eng_hold":
        h = p.hold_on
        p.events = _cut(ev, h) + [(h, dict(status="Engineering On Hold", engineering_on_hold=h))]
    elif p.side == "permit_hold":
        sub = _first(ev, "permitstatus", "Permit Submitted") or p.start + timedelta(days=60)
        h = roll_back(min(max(p.hold_on, roll(sub + timedelta(days=1))), as_of - timedelta(days=1)))
        p.events = _cut(ev, h) + [(h, dict(permitstatus="On Hold"))]


def _job_parts(rng: random.Random, market: str, used: set[str]) -> tuple[str, str, str, str, str]:
    while True:
        parts = (
            market,
            f"{rng.choice('ABCDE')}{rng.randint(1, 24):02d}",
            f"{rng.randint(1, 30):03d}",
            f"{rng.randint(1001, 1180):04d}",
            rng.choice("AAAAAB"),
        )
        if ".".join(parts) not in used:
            used.add(".".join(parts))
            return parts


UNKNOWN_OSP = "Nobody Listed"  # one job names a person LP Flow does not know


def _osp_engineer(seed: int, index: int, place: Place, names: dict[str, str]) -> str | None:
    """The OSP Engineer column: mostly the market's engineer, some the backup, a few blank, and one
    stranger. Drawn from its own stream so no other field of the backlog moves."""
    if index == 3:
        return UNKNOWN_OSP
    roll = random.Random(f"{seed}:{STREAM}:{index}:osp").random()
    if roll < 0.04:
        return None
    if roll < 0.12 and place.backup:
        return names[place.backup]
    return names[place.primary]


def simulate(
    as_of: date, projects: int = 120, seed: int = 7, config_dir: Path = SEED_CONFIG_DIR
) -> list[Project]:
    """Simulate every project's whole life. Pure and deterministic."""
    places, names = load_people(config_dir)
    rng = random.Random(f"{seed}:{STREAM}")
    weights = [MARKET_WEIGHTS.get(pl.code, 1) for pl in places]
    n = projects
    quotas = {
        "cancel": round(0.04 * n),
        "eng_hold": max(2, round(0.03 * n)),
        "permit_hold": max(2, round(0.02 * n)),
        "reeng": max(2, round(0.03 * n)),
        "sow": 2,  # fixed: each one is an exception on the Exceptions page, which should stay small
    }
    sides: list[str | None] = [None] * n
    slots = rng.sample(range(n), sum(quotas.values()))
    k = 0
    for side, count in quotas.items():
        for _ in range(count):
            sides[slots[k]] = side
            k += 1

    # Work arrives in packages: a customer releases several sections in one area, one vendor designs
    # them together and submits them within a few days of each other. This is what fills the
    # engineers' review queue in waves instead of one job at a time.
    packages: dict[int, dict] = {}
    plain = [i for i in range(n) if sides[i] is None]
    j = 0
    while j < len(plain):
        size = rng.choice((2, 2, 3, 4)) if rng.random() < PACKAGE_SHARE else 1
        place = rng.choices(places, weights)[0]
        pkg = {
            "start": roll_back(as_of - timedelta(days=int(SPAN_DAYS * rng.random() ** RAMP))),
            "place": place,
            "vendor": rng.choices(place.vendors, [65, 35])[0],
            "municipality": rng.choice(MUNICIPALITIES),
            "design": rng.randint(46, 80)
            if rng.random() < OVERRUN_SHARE
            else int(round(rng.triangular(17, 42, 26))),
        }
        for i in plain[j : j + size]:
            packages[i] = pkg
        j += size

    used: set[str] = set()
    out: list[Project] = []
    for i in range(n):
        side = sides[i]
        pr = random.Random(f"{seed}:{STREAM}:{i}")
        pkg = packages.get(i)
        place = pkg["place"] if pkg else pr.choices(places, weights)[0]
        if pkg:
            start = roll_back(pkg["start"] - timedelta(days=pr.randint(0, 2)))
        elif side in ("eng_hold", "permit_hold"):
            # most holds are recent; a few drag on for months (an exponential wait, mean 45 days)
            hold_age = min(240, int(pr.expovariate(1 / 45)) + 2)
            hold_on = roll_back(as_of - timedelta(days=hold_age))
            back = pr.randint(10, 28) if side == "eng_hold" else pr.randint(50, 95)
            start = roll_back(hold_on - timedelta(days=back))
        elif side in EXTRA_DAYS_FOR_SIDE:
            lo, hi = EXTRA_DAYS_FOR_SIDE[side]
            start = roll_back(as_of - timedelta(days=pr.randint(lo, hi)))
        else:
            start = roll_back(as_of - timedelta(days=pr.randint(0, 150)))
        parts = _job_parts(pr, place.code, used)
        build = pr.choice(BUILD_TYPES)
        p = Project(
            index=i,
            objectid=0,
            market=place.code,
            vendor=pkg["vendor"] if pkg else pr.choices(place.vendors, [65, 35])[0],
            parts=parts,
            start=start,
            created=start - timedelta(days=pr.randint(0, 12)),
            side=side,
            seed_key=f"{seed}:{STREAM}:{i}",
            municipality=pkg["municipality"] if pkg else pr.choice(MUNICIPALITIES),
            hold_on=hold_on if side in ("eng_hold", "permit_hold") else None,
            design_days=min(80, max(15, pkg["design"] + pr.randint(-2, 3))) if pkg else None,
            distance=round(pr.uniform(300, 7500), 1),
            build_type=build,
            ug_route=None if build == "Aerial" else pr.choice(("Bore", "Open cut", "Bore")),
            conduits=pr.randint(1, 4),
            depth=pr.choice((24, 30, 36, 42)),
            width=pr.choice(("4", "6", None)),
            osp=_osp_engineer(seed, i, place, names),
            pm=f"Person {pr.randint(1, 30)}",
            cm=f"Person {pr.randint(31, 60)}",
            colours=[pr.choice(ROUTE_COLOURS) for _ in range(pr.choice((0, 1, 1, 2)))],
        )
        if side == "sow":
            p.events = [
                (
                    start,
                    dict(status="Pending Executed SOW", permitstatus="Not Started"),
                )
            ]
        else:
            _Sim(p, pr, as_of).build()
            if side in ("cancel", "eng_hold", "permit_hold"):
                _apply_side(p, pr, as_of)
        out.append(p)

    out.sort(key=lambda p: (p.start, p.index))
    for oid, p in enumerate(out, start=1001):
        p.objectid = oid
    _plant_problems(out, as_of)
    return out + _duplicate_projects(out, as_of, seed)


def _duplicate_projects(projects: list[Project], as_of: date, seed: int) -> list[Project]:
    """Add source rows for existing job IDs while keeping the distinct project count."""
    rng = random.Random(f"{seed}:duplicate-projects")
    pool = [p for p in projects if p.side is None and p.problem is None]
    designing = [p for p in pool if _state(p, as_of)["status"] == "Engineering in Progress"]
    live = rng.sample(designing, min(len(designing), round(len(projects) * ACTIVE_DUPLICATE_SHARE)))
    live_ids = {p.objectid for p in live}
    eligible = [p for p in pool if p.objectid not in live_ids]
    old_count = round(len(projects) * DUPLICATE_SHARE) - len(live)
    predecessors = rng.sample(eligible, min(len(eligible), old_count))
    duplicates = []
    next_id = projects[-1].objectid + 1

    for p in live:
        start = max(p.start, roll_back(as_of - timedelta(days=rng.randint(1, 8))))
        alternate = rng.choice([vendor for vendor in VENDORS if vendor != p.vendor])
        state = dict(
            status="Engineering in Progress",
            permitstatus="Not Started",
            engineering_in_progress=start,
            engineering_version="1",
            engineering_notes=(
                f"{start:%m/%d/%Y} Alternate vendor package logged.\n"
                "Confirm which assignment is current before accepting a drawing."
            ),
        )
        duplicates.append(
            replace(
                p,
                objectid=next_id + len(duplicates),
                start=start,
                created=start,
                vendor=alternate,
                events=[(start, state)],
            )
        )

    for p in predecessors:
        start = roll_back(p.start - timedelta(days=14))
        cancelled = roll_back(p.start - timedelta(days=4))
        opened = dict(
            status="Engineering in Progress",
            permitstatus="Not Started",
            engineering_in_progress=start,
            engineering_version="1",
        )
        retired = dict(
            status="Cancelled",
            permitstatus="Canceled",
            engineering_cancelled=cancelled,
            engineering_notes=(
                f"{cancelled:%m/%d/%Y} Original design request cancelled.\n"
                "Replacement scope will use the same job ID. Keep this row for reference."
            ),
        )
        duplicates.append(
            replace(
                p,
                objectid=next_id + len(duplicates),
                start=start,
                created=start,
                side="cancel",
                events=[(start, opened), (cancelled, retired)],
            )
        )
    return duplicates


def _plant_problems(projects: list[Project], as_of: date) -> None:
    """The two deliberate data problems, picked from the state on the last day."""
    received = [p for p in projects if _state(p, as_of).get("status") == "Engineering Received"]
    submitted = [
        p
        for p in projects
        if _state(p, as_of).get("permitstatus") == "Permit Submitted"
        and _state(p, as_of).get("status") == "Engineering Approved"
    ]
    if received:
        received[len(received) // 2].problem = "missing_received"
    if submitted:
        submitted[len(submitted) // 2].problem = "bad_related"


# ---- the state of a project on a given morning -----------------------------------------------


def _state(p: Project, day: date) -> dict[str, Any]:
    s: dict[str, Any] = {}
    last: date | None = None
    for d, f in p.events:  # insertion order is the order things happened; dates are non-decreasing
        if d <= day:
            s.update(f)
            last = d if last is None or d > last else last
    if last is not None:
        s["_last_edit"] = last
    return s


def row_for(p: Project, day: date) -> dict | None:
    """One export row as of the morning of `day`, or None if the project does not exist yet."""
    if p.created > day or not any(d <= day for d, _ in p.events):
        return None
    s = _state(p, day)
    status, permit = s["status"], s["permitstatus"]
    r = {c: None for c in DEFAULT_LAYOUT.keys}
    r_rng = random.Random(p.seed_key + ":row")
    received = s.get("engineering_received")
    if p.problem == "missing_received" and status == "Engineering Received":
        received = None
    related = ".".join(p.parts[:4])
    if p.problem == "bad_related":
        related = ".".join((*p.parts[:3], f"{(int(p.parts[3]) % 9000) + 1001:04d}"))
    r.update(
        {
            "objectid": p.objectid,
            "permitname": p.job_id,
            "status": status,
            "permitstatus": permit,
            "engineering_vendor": p.vendor,
            "osp_engineer": p.osp,
            "cx_pm_name": p.pm,
            "cx_cm_name": p.cm,
            "engineering_notes": s.get("engineering_notes"),
            "redline_summary": s.get("redline_summary"),
            "engineering_in_progress": fmt(s.get("engineering_in_progress")),
            "for_engineering_received": fmt(s.get("for_engineering_received")),
            "engineering_received": fmt(received),
            "internal_redline": fmt(s.get("internal_redline")),
            "engineering_approved": fmt(s.get("engineering_approved")),
            "engineering_on_hold": fmt(s.get("engineering_on_hold")),
            "engineering_cancelled": fmt(s.get("engineering_cancelled")),
            "estimated_issued": fmt(s.get("estimated_issued")),
            "total_distance_ft": p.distance,
            "engineering_version": s.get("engineering_version"),
            "build_type": p.build_type,
            "ug_route_type": p.ug_route,
            "conduit_count": str(p.conduits),
            "depth_in": str(p.depth),
            "width": p.width,
            "market": p.market,
            "project": p.parts[1],
            "municipality": p.municipality,
            "segment": p.parts[2],
            "section": p.parts[3],
            "permitnumber": s.get("permitnumber")
            if permit in ("Permit Approved", "Permit Issued", "Closed")
            else None,
            "permit_identifier": p.parts[4],
            "related_section": related,
            "creator": f"Person {61 + p.index % 10}",
            "created_date": fmt(p.created),
            "editor": f"Person {61 + r_rng.randint(0, 9)}",
            "last_edited_date": fmt(s["_last_edit"]),
        }
    )
    keys = ("first", "second", "third", "fourth", "fifth")
    for i, key in enumerate(keys):
        r[f"{key}_route_color"] = p.colours[i] if i < len(p.colours) else None
    return r


def rows_for_day(projects: list[Project], day: date) -> list[dict]:
    return [r for p in projects if (r := row_for(p, day)) is not None]


def export_name(day: date) -> str:
    return f"engineering_editor-{day:%m-%d-%Y}_06_00_00.json"


def make_days(
    as_of: date,
    projects: int = 120,
    days: int = 30,
    seed: int = 7,
    config_dir: Path = SEED_CONFIG_DIR,
) -> tuple[list[Project], dict[date, list[dict]]]:
    sim = simulate(as_of, projects, seed, config_dir)
    return sim, {d: rows_for_day(sim, d) for d in business_days_back(as_of, days)}


# ---- writing ---------------------------------------------------------------------------------


def write_exports(by_day: dict[date, list[dict]], out: Path) -> list[Path]:
    paths = []
    for day, rows in by_day.items():
        path = out / export_name(day)
        write(rows, path)
        paths.append(path)
    return paths


CSV_COLUMNS = (
    "job_id",
    "market",
    "primary_engineer",
    "vendor",
    "engineering_status",
    "permit_status",
    "engineering_in_progress",
    "engineering_received",
    "internal_redline",
    "engineering_approved",
    "osp_engineer",
    "estimated_issued",
    "last_edited",
)


def write_projects_csv(
    projects: list[Project], day: date, out: Path, config_dir: Path = SEED_CONFIG_DIR
) -> int:
    places, names = load_people(config_dir)
    primary = {pl.code: names[pl.primary] for pl in places}
    out.parent.mkdir(parents=True, exist_ok=True)
    rows = [row_for(p, day) for p in projects]
    n = 0
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(CSV_COLUMNS)
        for r in rows:
            if r is None:
                continue
            w.writerow(
                [
                    r["permitname"],
                    r["market"],
                    primary[r["market"]],
                    r["engineering_vendor"],
                    r["status"],
                    r["permitstatus"],
                    r["engineering_in_progress"] or "",
                    r["engineering_received"] or "",
                    r["internal_redline"] or "",
                    r["engineering_approved"] or "",
                    r["osp_engineer"] or "",
                    r["estimated_issued"] or "",
                    r["last_edited_date"] or "",
                ]
            )
            n += 1
    return n


# ---- LP-Workflow records on top of the loaded data -------------------------------------------


def add_workflow_records(
    sessions, view, cfg, clock, seed: int = 7, forecasts: int = 8, notes: int = 6
):
    """A few vendor forecasts and notes, written through the normal store functions, so the
    demo shows the workflow features in use. Returns (forecasts added, notes added)."""
    from cadence.store import workflow as store

    rng = random.Random(f"{seed}:records")
    today, now = clock.today(), clock.now()
    primary = {
        code: (m.engineers[0] if m.engineers else None) for code, m in view.markets.markets.items()
    }
    items = sorted(view.work_items, key=lambda w: w.job_id)

    def eff(w):
        return view.effective.get(w.job_key)

    vendor_held = [w for w in items if w.court == "vendor" and primary.get(w.market) and eff(w)]
    late_eng = [w for w in items if w.court == "engineer" and w.is_stale and primary.get(w.market)]
    n_f = n_n = 0
    for w in rng.sample(vendor_held, min(forecasts, len(vendor_held))):
        e = eff(w)
        # most vendors promise a date in the next two weeks; one in four has already slipped
        offset = rng.randint(-4, -1) if rng.random() < 0.25 else rng.randint(2, 14)
        store.add_forecast(
            sessions,
            job_key=w.job_key,
            objectid=w.objectid,
            job_id=w.job_id,
            for_status=e.status,
            for_permit_status=e.permit_status,
            forecast_on=today + timedelta(days=offset),
            entered_by=primary[w.market],
            entered_at=now,
        )
        n_f += 1
    reasons = cfg.reasons.get("on_list", [])
    for w in rng.sample(late_eng, min(notes, len(late_eng))):
        store.add_note(
            sessions,
            job_key=w.job_key,
            objectid=w.objectid,
            job_id=w.job_id,
            reason_code=rng.choice(reasons) if reasons else None,
            reason_text=None,
            written_by=primary[w.market],
            written_at=now,
        )
        n_n += 1
    return n_f, n_n
