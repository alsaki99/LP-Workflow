"""Team performance (M9) and weekly trends (M12). Pure functions: no I/O.

Everything is worked out from what LP-Workflow already keeps: the status changes seen between exports,
decisions made here, re-engineering, vendor forecasts and the daily snapshots. Definitions are in
docs/RUNBOOK.md ("Team performance") so the numbers can be checked by hand.

Attribution: an engineering decision belongs to whoever made it in LP-Workflow; a decision that only
appears in Light Plan belongs to the job's engineer now (its primary engineer, or the manager's choice).
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from types import SimpleNamespace

from cadence.rules.aging import business_days_between

RECEIVED = "Engineering Received"
APPROVED = "Engineering Approved"
REDLINE = "Engineering Redline"
REJECTED = "Permit Rejected"
PERMIT_DECIDED = ("Permit Rejected", "Permit Approved", "Permit Issued")


@dataclass(frozen=True)
class Change:
    """A status or permit status change seen between two exports."""

    objectid: int
    field: str  # status | permit_status
    old: str | None
    new: str | None
    on: date


@dataclass(frozen=True)
class Review:
    """An engineering decision on a submission: approved or sent back with a redline."""

    objectid: int
    kind: str  # approve | send_back
    on: date
    by: str | None
    received_on: date | None
    vendor: str | None = None
    job_key: str | None = None
    market: str | None = None
    priority: bool = False
    reference: str | None = None
    reason: str | None = None
    permit_outcome: str | None = None
    repeat_return: bool = False


@dataclass
class Targets:
    review_days: int = 2  # business days to decide a submission (team decision E2)
    return_days: int = 2  # business days for a vendor to return a redline (D18)
    weeks: int = 12  # weeks of trends
    periods: tuple[int, ...] = (7, 30, 90, 365)


@dataclass
class JobFacts:
    """What the performance pages need to know about one job now."""

    engineer: str | None
    vendor: str | None
    received_on: date | None


@dataclass
class AppDecision:
    objectid: int
    action: str
    by: str
    on: date
    pending: bool  # Light Plan does not show it yet


def reviews(
    changes: list[Change], decisions: list[AppDecision], jobs: dict[int, JobFacts]
) -> list[Review]:
    """Every decision on a submission: from the exports (Received to Approved or Redline) plus
    decisions made here that Light Plan does not show yet. Each counts once."""
    by_job: dict[int, list[Change]] = defaultdict(list)
    for c in sorted(changes, key=lambda c: c.on):
        if c.field == "status":
            by_job[c.objectid].append(c)
    made_here: dict[tuple[int, str], list[AppDecision]] = defaultdict(list)
    for d in decisions:
        made_here[(d.objectid, d.action)].append(d)

    def who(oid: int, kind: str, on: date) -> str | None:
        near = [
            d for d in made_here.get((oid, kind), []) if timedelta(0) <= on - d.on <= timedelta(14)
        ]
        if near:
            return max(near, key=lambda d: d.on).by
        facts = jobs.get(oid)
        return facts.engineer if facts else None

    def received(oid: int, on: date) -> date | None:
        into = [c.on for c in by_job.get(oid, []) if c.new == RECEIVED and c.on <= on]
        if into:
            return max(into)
        facts = jobs.get(oid)
        if facts and facts.received_on and facts.received_on <= on:
            return facts.received_on
        return None

    out = []
    for oid, cs in by_job.items():
        for c in cs:
            if c.old == RECEIVED and c.new in (APPROVED, REDLINE):
                kind = "approve" if c.new == APPROVED else "send_back"
                out.append(Review(oid, kind, c.on, who(oid, kind, c.on), received(oid, c.on)))
    for d in decisions:
        if d.pending and d.action in ("approve", "send_back"):
            out.append(Review(d.objectid, d.action, d.on, d.by, received(d.objectid, d.on)))
    return out


def _median(xs: list[int]) -> float | None:
    return statistics.median(xs) if xs else None


def _rate(n: int, d: int) -> float | None:
    return round(n / d, 3) if d else None


def engineer_kpis(
    all_reviews: list[Review],
    changes: list[Change],
    reengineered: dict[int, list[date]],
    start: date,
    end: date,
    holidays: frozenset[date],
    targets: Targets,
) -> dict[str, dict]:
    """Per engineer, for reviews made between start and end (inclusive)."""
    permit_after: dict[int, list[Change]] = defaultdict(list)
    for c in changes:
        if c.field == "permit_status":
            permit_after[c.objectid].append(c)
    out: dict[str, dict] = {}
    for r in all_reviews:
        if not (start <= r.on <= end) or r.by is None:
            continue
        k = out.setdefault(
            r.by,
            {"reviews": 0, "approved": 0, "sent_back": 0, "days": [], "within": 0, "timed": 0,
             "permit_decided": 0, "permit_rejected": 0, "reengineered": 0},
        )  # fmt: skip
        k["reviews"] += 1
        if r.received_on is not None:
            d = business_days_between(r.received_on, r.on, holidays)
            k["days"].append(d)
            k["timed"] += 1
            k["within"] += d <= targets.review_days
        if r.kind == "send_back":
            k["sent_back"] += 1
            continue
        k["approved"] += 1
        if r.job_key is not None:
            k["permit_decided"] += r.permit_outcome is not None
            k["permit_rejected"] += r.permit_outcome == REJECTED
        else:
            later = [c for c in permit_after.get(r.objectid, []) if c.on >= r.on]
            if any(c.new in PERMIT_DECIDED for c in later):
                k["permit_decided"] += 1
                k["permit_rejected"] += any(c.new == REJECTED for c in later)
        k["reengineered"] += any(d >= r.on for d in reengineered.get(r.objectid, []))
    for k in out.values():
        days = k.pop("days")
        k["median_days"] = _median(days)
        k["within_rate"] = _rate(k["within"], k["timed"])
        k["send_back_rate"] = _rate(k["sent_back"], k["reviews"])
        k["permit_rejection_rate"] = _rate(k["permit_rejected"], k["permit_decided"])
        k["reengineering_rate"] = _rate(k["reengineered"], k["approved"])
    return out


def vendor_kpis(
    all_reviews: list[Review],
    changes: list[Change],
    jobs: dict[int, JobFacts],
    forecasts: list[SimpleNamespace],
    start: date,
    end: date,
    holidays: frozenset[date],
    targets: Targets,
) -> dict[str, dict]:
    """Per vendor: how often their plans are sent back, how fast redlines come back, and how often
    they finish by the date they gave."""
    out: dict[str, dict] = defaultdict(
        lambda: {
            "reviews": 0,
            "sent_back": 0,
            "returns": [],
            "forecast_hit": 0,
            "forecast_missed": 0,
        }
    )
    for r in all_reviews:
        v = (
            r.vendor
            if r.job_key is not None
            else (jobs[r.objectid].vendor if r.objectid in jobs else None)
        )
        if v and start <= r.on <= end:
            out[v]["reviews"] += 1
            out[v]["sent_back"] += r.kind == "send_back"
    status: dict[int, list[Change]] = defaultdict(list)
    for c in sorted(changes, key=lambda c: c.on):
        if c.field == "status":
            status[c.objectid].append(c)
    for oid, cs in status.items():
        v = jobs[oid].vendor if oid in jobs else None
        if not v:
            continue
        out_at = None
        for c in cs:
            if c.new == REDLINE:
                out_at = c.on
            elif c.old == REDLINE and c.new == RECEIVED and out_at is not None:
                if start <= c.on <= end:
                    out[v]["returns"].append(business_days_between(out_at, c.on, holidays))
                out_at = None
    every: dict[int, list[Change]] = defaultdict(list)
    for c in sorted(changes, key=lambda c: c.on):
        every[c.objectid].append(c)
    for f in forecasts:
        v = jobs[f.objectid].vendor if f.objectid in jobs else None
        if not v:
            continue
        # the first change after the day the date was given (that day's own change put it there)
        moved = next((c.on for c in every.get(f.objectid, []) if c.on > f.entered_on), None)
        if moved is not None:
            if start <= moved <= end:
                out[v]["forecast_hit" if moved <= f.forecast_on else "forecast_missed"] += 1
        elif f.forecast_on < end and start <= f.forecast_on + timedelta(days=1) <= end:
            out[v]["forecast_missed"] += 1
    result = {}
    for v, k in out.items():
        returns = k.pop("returns")
        k["returned"] = len(returns)
        k["median_return_days"] = _median(returns)
        k["on_time_rate"] = _rate(sum(1 for d in returns if d <= targets.return_days), len(returns))
        k["send_back_rate"] = _rate(k["sent_back"], k["reviews"])
        k["forecast_rate"] = _rate(k["forecast_hit"], k["forecast_hit"] + k["forecast_missed"])
        result[v] = k
    return result


# ---- weekly trends (M12) ---------------------------------------------------------------------


def week_of(d: date) -> date:
    """The Monday that starts d's week."""
    return d - timedelta(days=d.weekday())


def weekly_open_work(snapshot_counts: list[tuple], classify, weeks: list[date]) -> list[dict]:
    """Open jobs by whose move, from the last export of each week.
    snapshot_counts: (taken_on, status, permit_status, as_builts_blank, count)."""
    last_day: dict[date, date] = {}
    for taken_on, *_ in snapshot_counts:
        w = week_of(taken_on)
        last_day[w] = max(last_day.get(w, taken_on), taken_on)
    totals: dict[date, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    cache: dict[tuple, str] = {}
    for taken_on, status, permit, blank, n in snapshot_counts:
        w = week_of(taken_on)
        if taken_on != last_day[w]:
            continue
        key = (status, permit, bool(blank))
        if key not in cache:
            probe = SimpleNamespace(
                status=status,
                permit_status=permit,
                as_builts_received=None if blank else date.min,
            )
            cache[key] = classify(probe)
        totals[w][cache[key]] += n
    return [
        {
            "week": w,
            "has_data": w in totals,
            **{c: totals[w].get(c, 0) for c in ("engineer", "vendor", "permitting", "authority")},
        }
        for w in weeks
    ]


def weekly_flow(
    all_reviews: list[Review],
    changes: list[Change],
    weeks: list[date],
    history_from: date | None = None,
) -> list[dict]:
    """Per week: submissions approved, sent back, and the permit rejection rate. Weeks before the
    first export (`history_from`) have no data, which is not the same as zero."""
    rows = {w: {"approved": 0, "sent_back": 0, "rejected": 0, "permit_decided": 0} for w in weeks}
    for r in all_reviews:
        w = week_of(r.on)
        if w in rows:
            rows[w]["approved" if r.kind == "approve" else "sent_back"] += 1
    for c in changes:
        w = week_of(c.on)
        if w in rows and c.field == "permit_status" and c.new in PERMIT_DECIDED:
            rows[w]["permit_decided"] += 1
            rows[w]["rejected"] += c.new == REJECTED
    start = week_of(history_from) if history_from else None
    return [
        {
            "week": w,
            "has_data": start is not None and w >= start,
            **v,
            "rejection_rate": _rate(v["rejected"], v["permit_decided"]),
        }
        for w, v in rows.items()
    ]


def trend_weeks(today: date, n: int) -> list[date]:
    last = week_of(today)
    return [last - timedelta(weeks=i) for i in range(n - 1, -1, -1)]
