"""Describe the shape of an export without showing its contents (handover review gate 1).

Run on a real export on your own machine. The output is counts, formats and lengths, plus the
exception counts the import would produce. With shareable=True it contains no job IDs, no names and
no market codes, so it is safe to paste into a ticket or a chat when asking for help tuning the rules.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date
from pathlib import Path

from cadence.core.clock import Clock
from cadence.core.models import DATE_FIELDS
from cadence.core.vocab import ENG_STATUSES, PERMIT_STATUSES
from cadence.ingest import read_any
from cadence.normalize.dedupe import dedupe
from cadence.normalize.normalizer import blank_to_none, normalize
from cadence.normalize.quality import check
from cadence.rules.lightplan import DEFAULT_LAYOUT, LightPlanLayout

DATE_SOURCE = (
    "engineering_in_progress", "for_engineering_received", "engineering_received", "internal_redline",
    "engineering_approved", "engineering_on_hold", "engineering_cancelled",
    "estimated_issued", "created_date", "last_edited_date",
)  # fmt: skip
_PATTERNS = (
    ("MM/DD/YYYY", re.compile(r"^\d{1,2}/\d{1,2}/\d{4}$")),
    ("MM/DD/YYYY hh:mm", re.compile(r"^\d{1,2}/\d{1,2}/\d{4}[ T]\d{1,2}:\d{2}")),
    ("YYYY-MM-DD", re.compile(r"^\d{4}-\d{2}-\d{2}$")),
    ("YYYY-MM-DD hh:mm", re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}")),
)


def _shape(v) -> str:
    if v is None:
        return "blank"
    if isinstance(v, int | float) and not isinstance(v, bool):
        return "epoch milliseconds" if v > 10**11 else "number"
    s = str(v).strip()
    for name, rx in _PATTERNS:
        if rx.match(s):
            return name
    return "other"


def profile(
    path: Path, clock: Clock, shareable: bool = False, layout: LightPlanLayout | None = None
) -> str:
    layout = layout or DEFAULT_LAYOUT
    batch = read_any(Path(path), layout)
    rows = batch.rows
    out: list[str] = []
    w = out.append
    w(f"Export profile: {len(rows)} rows" + ("" if shareable else f", file {batch.source_name}"))

    present = set().union(*(r.keys() for r in rows)) if rows else set()
    expected = layout.keys
    missing = [layout.label_of(c) for c in expected if c not in present]
    w(f"\nColumns: {len(present & set(expected))} of {len(expected)} expected present")
    if missing:
        w(f"  missing: {', '.join(missing)}")
    legacy = sorted(c for c in present if layout.is_legacy(c))
    if legacy:
        w(f"  older columns, read but no longer in the layout: {', '.join(legacy)}")
    if batch.unknown_columns:
        w(
            f"  unexpected: {len(batch.unknown_columns)} extra columns, ignored"
            + ("" if shareable else f" ({', '.join(batch.unknown_columns[:10])})")
        )

    w("\nBlank rate for the columns the rules depend on:")
    for col in ("status", "permitstatus", "market", "engineering_received", "internal_redline", "engineering_approved",
                "engineering_in_progress", "estimated_issued", "osp_engineer", "permitnumber", "engineering_notes", "engineering_vendor"):  # fmt: skip
        n = sum(1 for r in rows if blank_to_none(r.get(col)) is None)
        w(f"  {col:<26}{n:>7}  ({100 * n / max(len(rows), 1):.0f}% blank)")

    w("\nStatus values (these are the vocabulary the rules match on):")
    for col, known in (("status", ENG_STATUSES), ("permitstatus", PERMIT_STATUSES)):
        counts = Counter(str(blank_to_none(r.get(col)) or "(blank)") for r in rows)
        for value, n in counts.most_common():
            tag = "" if value in known else "   <-- NOT in the known list"
            w(f"  {col:<13}{value!r:<34}{n:>6}{tag}")

    w("\nDate formats seen (the importer reads MM/DD/YYYY and YYYY-MM-DD):")
    for col in DATE_SOURCE:
        shapes = Counter(_shape(blank_to_none(r.get(col))) for r in rows)
        parts = ", ".join(f"{k} {v}" for k, v in shapes.most_common())
        w(f"  {col:<26}{parts}")

    w("\nText fields:")
    for col in ("engineering_notes", "redline_summary", "permitname"):
        lens = [len(str(r.get(col))) for r in rows if blank_to_none(r.get(col)) is not None]
        w(
            f"  {col:<20} longest {max(lens, default=0)} characters, {sum(1 for n in lens if n > 2000)} over 2000"
        )
    nul = sum(1 for r in rows for v in r.values() if isinstance(v, str) and "\x00" in v)
    nonascii = sum(1 for r in rows for v in r.values() if isinstance(v, str) and not v.isascii())
    w(f"  rows with null bytes: {nul}; rows with non-ASCII text: {nonascii}")

    markets = Counter(str(blank_to_none(r.get("market")) or "(blank)") for r in rows)
    w(f"\nMarkets: {len(markets)} distinct")
    for i, (m, n) in enumerate(markets.most_common(), 1):
        w(f"  {('market ' + str(i)) if shareable else m:<14}{n:>6} rows")

    res = normalize(batch, clock, layout)
    issues = res.issues + check(res.records, clock)
    dd = dedupe(res.records)
    issues += dd.issues
    w("\nWhat the import would do:")
    w(
        f"  rows in file {len(rows)}; kept as records {len(res.records)}; rows not imported {len(rows) - len(res.records)}"
    )
    w(
        f"  after the duplicate rule: {len(dd.kept)} jobs ({len(dd.superseded)} cancelled or replaced rows set aside)"
    )
    w("  exceptions it would raise:")
    for code, n in sorted(Counter(i.code for i in issues).items()):
        w(f"    {code:<28}{n:>6}")
    if not issues:
        w("    none")
    dates = [
        getattr(r, f)
        for r in res.records
        for f in DATE_FIELDS
        if f != "estimated_issued" and getattr(r, f)
    ]
    if dates:
        w(
            f"\nDate range seen: {min(dates).isoformat()} to {max(dates).isoformat()} (today is {clock.today().isoformat()})"
        )
    jobs = Counter(r.job_id for r in res.records)
    w(f"Job IDs that appear more than once: {sum(1 for n in jobs.values() if n > 1)}")
    _ = date
    return "\n".join(out)
