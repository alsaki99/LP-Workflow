"""Reconciliation report (handover Chunk 18): prove the numbers before anyone sees a screen.

The "daily_report" section approximates the buckets in the existing Engineering Export
Report so the team can compare side by side. Those are approximations from export fields,
not a copy of that report's logic.
"""

from __future__ import annotations

import csv
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from cadence.core.vocab import COURTS, NO_ENGINEER_FOR_MARKET
from cadence.rules.config import MarketMap
from cadence.services import DataView

COLUMNS = ("section", "key", "count")
CLOSED_PERMITS = ("Permit Issued", "Closed", "Canceled")


@dataclass
class Report:
    rows: list[tuple[str, str, int]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    def add(self, section: str, counter: Counter | dict) -> None:
        for k in sorted(counter, key=str):
            self.rows.append((section, str(k), int(counter[k])))

    def get(self, section: str, key: str) -> int:
        return next((c for s, k, c in self.rows if s == section and k == key), 0)

    def write_csv(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(COLUMNS)
            w.writerows(self.rows)

    def as_text(self) -> str:
        lines = []
        current = None
        for section, key, count in self.rows:
            if section != current:
                lines.append(f"\n{section}")
                current = section
            lines.append(f"  {key:<48} {count:>7}")
        if self.problems:
            lines.append("\nPROBLEMS")
            lines += [f"  {p}" for p in self.problems]
        else:
            lines.append("\nTotals reconcile: every kept record is in exactly one court.")
        return "\n".join(lines).lstrip()


def build_report(view: DataView, markets: MarketMap, today: date) -> Report:
    r = Report()
    wis = view.work_items
    courts = Counter({c: 0 for c in COURTS})
    courts.update(w.court for w in wis)
    excluded = courts["excluded"]
    r.add(
        "totals",
        {
            "rows_in_file": view.row_count,
            "records": view.record_count,
            "rows_not_imported": view.row_count - view.record_count,
            "kept_items": len(view.items),
            "superseded": view.superseded_count,
            "excluded": excluded,
            "in_a_queue": sum(courts[c] for c in ("engineer", "vendor", "permitting", "authority")),
            "stale_items": sum(1 for w in wis if w.is_stale),
        },
    )
    r.add("court", courts)
    r.add("action", Counter(w.action for w in wis))
    r.add("market", Counter(w.market for w in wis))
    r.add("rule", Counter(w.rule_id or "none" for w in wis))
    r.add("exception", Counter(i.code for i in view.all_issues))

    buckets: Counter = Counter()
    unassigned = {i.objectid for i in view.computed_issues if i.code == NO_ENGINEER_FOR_MARKET}
    for key, it in view.items.items():
        w = view.by_key[key]
        region = markets.region_of(it.market) or "Unmapped"
        live = w.court not in ("excluded",)
        tests = {
            "approved_permit_not_started": it.status == "Engineering Approved"
            and it.permit_status == "Not Started",
            "permit_rejected": it.permit_status == "Permit Rejected",
            "internal_redline": it.status == "Engineering Redline",
            "forecast_past_due": live
            and it.estimated_issued is not None
            and it.estimated_issued < today
            and it.permit_status not in CLOSED_PERMITS,
            "gdb_outstanding_60_plus": w.rule_id == "R13A" and (w.age_days or 0) > 60,
            "no_engineer_assigned": it.objectid in unassigned,
            "no_in_progress_date": live
            and w.court != "done"
            and it.engineering_in_progress is None,
        }
        for name, hit in tests.items():
            if hit:
                buckets[f"{region} / {name}"] += 1
    r.add("daily_report", buckets)

    if sum(courts.values()) != len(view.items):
        r.problems.append(
            f"Court counts add to {sum(courts.values())} but there are {len(view.items)} items"
        )
    if len(wis) != len(view.items):
        r.problems.append(f"{len(wis)} work items for {len(view.items)} items")
    return r
