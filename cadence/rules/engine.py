"""Rule engine (handover 7.2, Chunk 14). First match wins; unmatched goes to needs_look."""

from __future__ import annotations

from datetime import date, time
from pathlib import Path

import yaml

from cadence.core.models import Classification, Record
from cadence.rules.config import ConfigError, RulesHeader, RuleSpec, parse_rules

UNMATCHED = Classification(
    rule_id=None, court="needs_look", action="Needs a look", age_basis="none", stale_days=None
)


class RuleSet:
    def __init__(self, header: RulesHeader, rules: list[RuleSpec]):
        self.header = header
        self.rules = list(rules)

    @classmethod
    def from_yaml(cls, path: Path) -> RuleSet:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        header, specs, problems = parse_rules(data)
        if problems or header is None:
            raise ConfigError(problems or ["rules.yaml is empty"])
        return cls(header, specs)

    @property
    def default_stale_days(self) -> int:
        return self.header.default_stale_days

    @property
    def age_unit(self) -> str:
        return self.header.age_unit

    @property
    def holidays(self) -> frozenset[date]:
        return frozenset(self.header.holidays)

    @property
    def business_day_ends(self) -> time:
        return self.header.business_day_ends_time

    @property
    def intake(self):
        return self.header.intake

    @property
    def construction(self):
        return self.header.construction

    @property
    def gdb(self):
        return self.header.gdb

    @property
    def emit_removed_events(self) -> bool:
        return self.header.emit_removed_events

    def rule(self, rule_id: str) -> RuleSpec | None:
        return next((r for r in self.rules if r.id == rule_id), None)

    @staticmethod
    def _matches(spec: RuleSpec, item: Record) -> bool:
        w = spec.when
        if w.status is not None and item.status not in w.status:
            return False
        if w.status_not is not None and item.status in w.status_not:
            return False
        if w.permit_status is not None and item.permit_status not in w.permit_status:
            return False
        if w.permit_status_not is not None and item.permit_status in w.permit_status_not:
            return False
        if w.blank is not None and any(getattr(item, f) is not None for f in w.blank):
            return False
        return True

    def classify(self, item: Record) -> Classification:
        """Never raises for data problems."""
        for spec in self.rules:
            if self._matches(spec, item):
                return Classification(
                    rule_id=spec.id,
                    court=spec.court,
                    action=spec.action,
                    age_basis=spec.age_basis,
                    stale_days=spec.stale_days,
                    age_unit=spec.age_unit,
                )
        return UNMATCHED

    def explain(self, item: Record, c: Classification, *, plain: bool = False) -> str:
        """Plain-English 'why is this here' sentence. `plain` leaves the rule code out (the job
        page shows the code only as a tooltip)."""
        pair = f"{item.status} with permit status {item.permit_status}"
        if c.rule_id is None:
            return f"{pair} matches no rule, so it needs a look."
        from cadence.core.vocab import COURT_LABELS

        court = COURT_LABELS.get(c.court, c.court).lower()
        where = {
            "engineer": "places it with the engineer",
            "vendor": "places it with the vendor",
            "permitting": "places it with permitting",
            "authority": "means it is waiting on the permit authority",
            "on_hold": "puts it on hold",
            "done": "marks it done",
            "excluded": "excludes it from queues",
        }.get(c.court, f"places it in {court}")
        if plain:
            here = {
                "engineer": "it is with the engineer",
                "vendor": "it is with the vendor",
                "permitting": "it is with permitting",
                "authority": "it is waiting on the permit authority",
                "on_hold": "it is on hold",
                "done": "it is done",
                "excluded": "it is left out of queues",
            }.get(c.court, f"it is in {court}")
            return f"{pair}, so {here}."
        return f"{pair}, so rule {c.rule_id} {where}."
