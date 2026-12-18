"""Synthetic Light Plan exports (handover Chunk 3). No real names, markets or job IDs.

Deterministic for a given seed. Planted edge cases come first so tests can find them.
"""

from __future__ import annotations

import json
import random
from datetime import date, timedelta
from pathlib import Path

from cadence.ingest.base import taken_at_for
from cadence.rules.lightplan import DEFAULT_LAYOUT

MARKETS = ("MKTA1", "MKTB1", "MKTC1", "MKTZZ")
MARKET_WEIGHTS = (0.5, 0.27, 0.2, 0.03)
VENDORS = tuple(f"Vendor {c}" for c in "ABCDEF")
NOTES = (
    "Add EOP/ROW dimension references on sheet 6.",
    "Change bore to open cut in plan view; update notes and quantities.",
    "Add full-lane pavement restoration callout.",
    "Authority asked for traffic control plan.",
    "Offsets from utility poles missing.",
    "Resubmitted with revised profile.",
)
STATES: tuple[tuple[str, str, float], ...] = (
    ("Engineering in Progress", "Not Started", 0.15),
    ("Engineering Received", "Not Started", 0.08),
    ("Engineering Redline", "Not Started", 0.07),
    ("Engineering Approved", "Not Started", 0.05),
    ("Engineering Approved", "Permit Submitted", 0.24),
    ("Engineering Approved", "Permit Approved", 0.04),
    ("Engineering Approved", "Permit Issued", 0.2),
    ("Engineering Approved", "Permit Rejected", 0.03),
    ("Engineering Redline", "Permit Rejected", 0.03),
    ("Engineering On Hold", "On Hold", 0.03),
    ("Engineering Approved", "Closed", 0.04),
    ("Cancelled", "Canceled", 0.04),
)
BLANKS = (None, "", " ")
# The engineer each market's jobs usually carry in the OSP Engineer column: the invented names in
# config/users.yaml. A few jobs name someone else, a few nobody, and one planted job a stranger.
MARKET_ENGINEER = {
    "MKTA1": "Engineer One",
    "MKTB1": "Engineer Two",
    "MKTC1": "Engineer Three",
}
ENGINEER_NAMES = ("Engineer One", "Engineer Two", "Engineer Three")
UNKNOWN_ENGINEER = "Nobody Listed"
EDGE_CASES = (
    "cancelled_twin",
    "duplicate_active",
    "future_date",
    "bad_date",
    "unknown_status",
    "bad_job_id",
    "unmapped_market",
    "rejected_under_approved",
    "rejected_under_redline",
    "unknown_osp_engineer",
    "pending_sow",
    "missing_required",
    "missing_age_date",
    "blank_osp_engineer",
)


def fmt(d: date | None) -> str | None:
    return d.strftime("%m/%d/%Y") if d else None


class _Gen:
    def __init__(self, seed: int, as_of: date, osp: bool = True):
        self.rng = random.Random(seed)
        self.osp = osp
        self.as_of = as_of
        self.next_oid = 1001
        self.used_ids: set[str] = set()

    def blank(self):
        return self.rng.choice(BLANKS)

    def osp_engineer(self, oid: int, market: str) -> str | None:
        """Mostly the market's engineer; some jobs name another engineer, some nobody. Drawn from its
        own generator so the rest of the row is the same whatever this column holds."""
        if not self.osp or market not in MARKET_ENGINEER:  # the unmapped market stays unassigned
            return None
        pick = random.Random(f"{oid}-osp-{market}")
        roll = pick.random()
        if roll < 0.06:
            return None
        if roll < 0.18:
            return pick.choice([n for n in ENGINEER_NAMES if n != MARKET_ENGINEER[market]])
        return MARKET_ENGINEER[market]

    def ago(self, lo: int, hi: int) -> date:
        return self.as_of - timedelta(days=self.rng.randint(lo, hi))

    def job_id(self, market: str) -> tuple[str, str, str, str, str]:
        while True:
            parts = (
                market,
                f"A{self.rng.randint(1, 9):02d}",
                f"{self.rng.randint(1, 40):03d}",
                f"{self.rng.randint(1, 120):04d}",
                self.rng.choice("AAAAB"),
            )
            jid = ".".join(parts)
            if jid not in self.used_ids:
                self.used_ids.add(jid)
                return parts

    def row(self, status: str, permit: str, market: str | None = None, parts=None) -> dict:
        rng = self.rng
        market = market or rng.choices(MARKETS, MARKET_WEIGHTS)[0]
        parts = parts or self.job_id(market)
        oid = self.next_oid
        self.next_oid += 1
        start = self.ago(20, 420)
        d_in_progress = start
        d_received = d_redline = d_approved = d_on_hold = d_cancelled = None
        if status != "Engineering in Progress":
            d_received = min(self.as_of, start + timedelta(days=rng.randint(10, 90)))
        if status == "Engineering Received":  # fresh submissions: days to weeks, a few old
            d_received = self.ago(0, 12 if rng.random() < 0.85 else 60)
            start = d_received - timedelta(days=rng.randint(20, 120))
            d_in_progress = start
        if status == "Engineering Redline" or (permit == "Permit Rejected") or rng.random() < 0.3:
            if d_received:
                d_redline = min(self.as_of, d_received + timedelta(days=rng.randint(1, 20)))
        if status == "Engineering Approved" and d_received:
            d_approved = min(
                self.as_of, (d_redline or d_received) + timedelta(days=rng.randint(1, 30))
            )
        if status == "Engineering On Hold":
            d_on_hold = self.ago(5, 200)
        if status == "Cancelled":
            d_cancelled = self.ago(5, 300)
        if permit in ("Permit Issued", "Closed") and rng.random() < 0.6 and d_approved:
            rng.randint(20, 120)  # the as-builts date's draws: its column is gone from Light Plan,
            # but the draws stay so every other value matches the fixtures made before the change
        est = (d_approved or self.as_of) + timedelta(days=rng.randint(-30, 90))
        last_edit = max(d for d in (d_in_progress, d_received, d_redline, d_approved) if d)
        notes = rng.choice(NOTES) if (permit == "Permit Rejected" or rng.random() < 0.5) else None
        colors = [rng.choice(("Orange", "Blue", "Green", "Red"))] if rng.random() < 0.7 else []
        r = {}
        for i, c in enumerate(DEFAULT_LAYOUT.keys):
            if i == 17:
                self.blank()  # the retired as-builts column's draw (see above)
            r[c] = self.blank()
        vendor = rng.choice(VENDORS)
        rng.choice(("Yes", "No", None))  # the retired customer_ntp draw (see above)
        r.update(
            {
                "objectid": oid,
                "permitname": ".".join(parts),
                "status": status,
                "permitstatus": permit,
                "engineering_vendor": vendor,
                "osp_engineer": self.osp_engineer(oid, market),
                "cx_pm_name": f"Person {rng.randint(1, 30)}",
                "cx_cm_name": f"Person {rng.randint(31, 60)}",
                "engineering_notes": notes,
                "redline_summary": rng.choice(NOTES) if rng.random() < 0.05 else self.blank(),
                "engineering_in_progress": fmt(d_in_progress),
                "for_engineering_received": fmt(d_received),
                "engineering_received": fmt(d_received),
                "internal_redline": fmt(d_redline),
                "engineering_approved": fmt(d_approved),
                "engineering_on_hold": fmt(d_on_hold),
                "engineering_cancelled": fmt(d_cancelled),
                "estimated_issued": fmt(est),
                "total_distance_ft": round(rng.uniform(0, 8000), 1),
                "engineering_version": str(rng.randint(1, 4)),
                "build_type": rng.choice(("Underground", "Aerial", "Hybrid")),
                "ug_route_type": rng.choice(("Bore", "Open cut", None)),
                "conduit_count": str(rng.randint(1, 4)),
                "depth_in": str(rng.choice((24, 30, 36, 42))),
                "width": rng.choice(("4", "6", None)),
                "market": parts[0],
                "project": parts[1],
                "municipality": f"Town {rng.randint(1, 25)}",
                "segment": parts[2],
                "section": parts[3],
                "permitnumber": f"P-{rng.randint(10000, 99999)}"
                if permit in ("Permit Issued", "Permit Approved") and rng.random() < 0.7
                else self.blank(),
                "permit_identifier": parts[4],
                "related_section": ".".join(parts[:4]),
                "creator": f"Person {rng.randint(61, 70)}",
                "created_date": fmt(start - timedelta(days=rng.randint(0, 30))),
                "editor": f"Person {rng.randint(61, 70)}",
                "last_edited_date": fmt(last_edit),
            }
        )
        for i, key in enumerate(("first", "second", "third", "fourth", "fifth"), start=0):
            r[f"{key}_route_color"] = colors[i] if i < len(colors) else self.blank()
        return r


def make(rows: int, seed: int, as_of: date, osp: bool = True) -> list[dict]:
    """Make `rows` rows (at least the planted edge cases) as of a given date. With osp=False the OSP
    Engineer column is blank except on the two planted jobs, so the market alone assigns the work."""
    g = _Gen(seed, as_of, osp)
    out: list[dict] = []

    twin = g.row("Cancelled", "Canceled", "MKTA1")
    twin["last_edited_date"] = fmt(as_of - timedelta(days=40))
    live = g.row(
        "Engineering Received", "Not Started", "MKTA1", tuple(twin["permitname"].split("."))
    )
    out += [twin, live]  # cancelled_twin

    d1 = g.row("Engineering Received", "Not Started", "MKTB1")
    d2 = g.row(
        "Engineering Approved", "Permit Submitted", "MKTB1", tuple(d1["permitname"].split("."))
    )
    out += [d1, d2]  # duplicate_active

    fut = g.row("Engineering Received", "Not Started", "MKTA1")
    fut["engineering_received"] = fmt(as_of + timedelta(days=10))
    out.append(fut)  # future_date

    bad = g.row("Engineering Redline", "Not Started", "MKTA1")
    bad["internal_redline"] = "13/45/2026"
    out.append(bad)  # bad_date

    unk = g.row("Engineering Review Pending", "Not Started", "MKTC1")
    out.append(unk)  # unknown_status

    bj = g.row("Engineering Approved", "Permit Submitted", "MKTA1")
    bj["permitname"] = "MKTA1.A1.02.0003"
    out.append(bj)  # bad_job_id

    out.append(g.row("Engineering Received", "Not Started", "MKTZZ"))  # unmapped_market
    rej_a = g.row("Engineering Approved", "Permit Rejected", "MKTA1")
    rej_a["engineering_notes"] = NOTES[0]
    out.append(rej_a)  # rejected_under_approved
    rej_r = g.row("Engineering Redline", "Permit Rejected", "MKTB1")
    rej_r["engineering_notes"] = NOTES[2]
    out.append(rej_r)  # rejected_under_redline

    ab = g.row("Engineering Approved", "Permit Issued", "MKTC1")
    ab["osp_engineer"] = UNKNOWN_ENGINEER
    out.append(ab)  # unknown_osp_engineer

    out.append(g.row("Pending Executed SOW", "Not Started", "MKTC1"))  # pending_sow

    miss = g.row("Engineering Received", "Not Started", "MKTA1")
    miss["market"] = " "
    out.append(miss)  # missing_required

    mad = g.row("Engineering Received", "Not Started", "MKTB1")
    mad["engineering_received"] = None
    out.append(mad)  # missing_age_date

    gdb = g.row("Engineering Approved", "Permit Issued", "MKTA1")
    gdb["osp_engineer"] = None
    out.append(gdb)  # blank_osp_engineer

    weights = [w for _, _, w in STATES]
    while len(out) < rows:
        status, permit, _ = g.rng.choices(STATES, weights)[0]
        out.append(g.row(status, permit))
    return out


_NEXT = {
    ("Engineering in Progress", "Not Started"): [(("Engineering Received", "Not Started"), 1.0)],
    ("Engineering Received", "Not Started"): [
        (("Engineering Approved", "Not Started"), 0.6),
        (("Engineering Redline", "Not Started"), 0.4),
    ],
    ("Engineering Redline", "Not Started"): [(("Engineering Received", "Not Started"), 1.0)],
    ("Engineering Approved", "Not Started"): [(("Engineering Approved", "Permit Submitted"), 1.0)],
    ("Engineering Approved", "Permit Submitted"): [
        (("Engineering Approved", "Permit Approved"), 0.4),
        (("Engineering Approved", "Permit Rejected"), 0.2),
        (("Engineering Approved", "Permit Issued"), 0.4),
    ],
    ("Engineering Approved", "Permit Rejected"): [
        (("Engineering Redline", "Permit Rejected"), 1.0)
    ],
    ("Engineering Redline", "Permit Rejected"): [
        (("Engineering Approved", "Permit Submitted"), 1.0)
    ],
    ("Engineering Approved", "Permit Approved"): [(("Engineering Approved", "Permit Issued"), 1.0)],
}


def evolve(rows: list[dict], days: int, seed: int, as_of: date, osp: bool = True) -> list[dict]:
    """Next day's export: move some items one step, add a few rows, remove one."""
    rng = random.Random(seed)
    new_day = as_of + timedelta(days=days)
    out = [dict(r) for r in rows]
    for r in out:
        key = (r.get("status"), r.get("permitstatus"))
        if key not in _NEXT or rng.random() > 0.2:
            continue
        options = _NEXT[key]
        (status, permit) = rng.choices([o for o, _ in options], [w for _, w in options])[0]
        r["status"], r["permitstatus"] = status, permit
        if status == "Engineering Received":
            r["engineering_received"] = fmt(new_day)
        if status == "Engineering Redline":
            r["internal_redline"] = fmt(new_day)
        if status == "Engineering Approved" and key[0] != "Engineering Approved":
            r["engineering_approved"] = fmt(new_day)
        if permit == "Permit Rejected":
            r["engineering_notes"] = rng.choice(NOTES)
        r["last_edited_date"] = fmt(new_day)
    g = _Gen(seed + 10_000, new_day, osp)
    g.next_oid = max(int(r["objectid"]) for r in out if r.get("objectid") is not None) + 1
    g.used_ids = {r["permitname"] for r in out if r.get("permitname")}
    for _ in range(3):
        out.append(g.row("Engineering in Progress", "Not Started"))
    removable = [i for i, r in enumerate(out) if i >= len(EDGE_CASES) + 4]
    if removable:
        out.pop(rng.choice(removable))
    return out


def write(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows, indent=1), encoding="utf-8")


def evolve_file(src: Path, dst: Path, days: int, seed: int, osp: bool = True) -> list[dict]:
    rows = json.loads(src.read_text(encoding="utf-8"))
    out = evolve(rows, days, seed, taken_at_for(src).date(), osp)
    write(out, dst)
    return out
