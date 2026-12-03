"""Every stage a job can be in, worked out from the live rules (`cadence stages`, docs/STAGES.md).

For every pair of Light Plan statuses this says whose move it is, what is needed, where the job sits on the
route, when it goes late, and which decisions LP-Workflow offers. Generated, so it can never disagree with
config/rules.yaml or rules/stages.py; a test compares it with the copy in docs/STAGES.md.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from cadence.core.vocab import (
    COURT_LABELS,
    ENG_STATUSES,
    EXCEPTION_CODES,
    EXCEPTION_HELP,
    PERMIT_STATUSES,
)
from cadence.rules.stages import COMPLETE, FLAG_TEXT, STAGES, stage_for
from cadence.workflow.logic import allowed_actions
from cadence.workflow.model import ACTION_LABELS

STOP_LABELS = {s.id: s.label for s in STAGES} | {COMPLETE: "Complete"}
BASIS_TEXT = {"first_seen_in_state": "time in this state"}


def _clock(c, rules) -> str:
    if c.age_basis == "none":
        return "No clock"
    n = c.stale_days if c.stale_days is not None else rules.default_stale_days
    unit = "business days" if (c.age_unit or rules.age_unit) == "business_days" else "days"
    basis = BASIS_TEXT.get(c.age_basis, c.age_basis.removeprefix("field:").replace("_", " "))
    return f"Late after {n} {unit} (from {basis})"


def stage_rows(rules) -> list[dict]:
    rows = []
    for status in ENG_STATUSES:
        for permit in PERMIT_STATUSES:
            variants = [None, date(2026, 1, 1)] if permit == "Permit Issued" else [None]
            for as_builts in variants:
                job = SimpleNamespace(
                    status=status, permit_status=permit, as_builts_received=as_builts
                )
                c = rules.classify(job)
                si = stage_for(job)
                stop = STOP_LABELS.get(si.stage, "Off the route") if si.stage else "Off the route"
                if si.flag:
                    stop += f" ({FLAG_TEXT[si.flag].lower()})"
                rows.append(
                    {
                        "status": status,
                        "permit": permit
                        + (
                            ""
                            if permit != "Permit Issued"
                            else (
                                ", as-builts received" if as_builts else ", as-builts not received"
                            )
                        ),
                        "rule": c.rule_id or "none",
                        "with": COURT_LABELS.get(c.court, c.court),
                        "needed": c.action,
                        "stop": stop,
                        "clock": _clock(c, rules),
                        "decisions": ", ".join(ACTION_LABELS[a] for a in allowed_actions(job))
                        or "None",
                    }
                )
    return rows


def stages_markdown(rules) -> str:
    head = (
        "| Engineering status | Permit status | Rule | Whose move | What is needed | Route stop | Clock "
        "| Decisions offered |\n|---|---|---|---|---|---|---|---|\n"
    )
    body = "".join(
        f"| {r['status']} | {r['permit']} | {r['rule']} | {r['with']} | {r['needed']} | {r['stop']} "
        f"| {r['clock']} | {r['decisions']} |\n"
        for r in stage_rows(rules)
    )
    return head + body


def exceptions_markdown() -> str:
    rows = "".join(f"| `{code}` | {EXCEPTION_HELP[code]} |\n" for code in EXCEPTION_CODES)
    return "| Code | What it means |\n|---|---|\n" + rows
