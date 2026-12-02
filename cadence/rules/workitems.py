"""Build work items and queues (handover 7.5, Chunk 17). Pure functions."""

from __future__ import annotations

from dataclasses import dataclass, field

from cadence.core.clock import Clock
from cadence.core.models import DQIssue, ItemState, User, WorkItem
from cadence.core.vocab import (
    NO_ENGINEER_FOR_MARKET,
    NO_RULE_MATCHED,
    QUEUE_HIDDEN_COURTS,
    WAITING_COURTS,
)
from cadence.rules.aging import compute_age
from cadence.rules.assignment import assignees
from cadence.rules.config import MarketMap
from cadence.rules.engine import RuleSet
from cadence.rules.stages import stage_for


@dataclass
class WorkItemResult:
    items: list[WorkItem] = field(default_factory=list)
    issues: list[DQIssue] = field(default_factory=list)


def build_work_items(
    items: list[ItemState], rules: RuleSet, markets: MarketMap, clock: Clock
) -> WorkItemResult:
    today = clock.today()
    result = WorkItemResult()
    for it in items:
        c = rules.classify(it)
        if c.rule_id is None:
            result.issues.append(
                DQIssue(
                    code=NO_RULE_MATCHED,
                    objectid=it.objectid,
                    job_id=it.job_id,
                    field="status",
                    message=f"No rule for '{it.status}' with '{it.permit_status}'",
                )
            )
        age = compute_age(
            it,
            c,
            today=today,
            age_unit=rules.age_unit,
            holidays=rules.holidays,
            default_stale_days=rules.default_stale_days,
        )
        if age.issue:
            result.issues.append(age.issue)
        si = stage_for(it)
        people = assignees(it, markets)
        who: list[str] = []
        watchers: list[str] = []
        if c.court == "engineer":
            who = people
            if not people:
                result.issues.append(
                    DQIssue(
                        code=NO_ENGINEER_FOR_MARKET,
                        objectid=it.objectid,
                        job_id=it.job_id,
                        field="market",
                        message=f"Market '{it.market}' has no engineer in markets.yaml",
                    )
                )
        elif c.court in WAITING_COURTS:
            watchers = people
        result.items.append(
            WorkItem(
                job_key=it.job_key,
                job_id=it.job_id,
                objectid=it.objectid,
                market=it.market,
                vendor=it.vendor,
                project=it.project,
                municipality=it.municipality,
                status=it.status,
                permit_status=it.permit_status,
                permit_number=it.permit_number,
                court=c.court,
                action=c.action,
                rule_id=c.rule_id,
                age_days=age.days,
                age_is_at_least=age.at_least,
                age_basis=age.basis_used,
                age_from=age.from_date,
                is_stale=age.is_stale,
                stale_days=c.stale_days
                if c.stale_days is not None
                else (rules.default_stale_days if age.days is not None else None),
                assignees=who,
                primary_assignee=who[0] if who else None,
                watchers=watchers,
                stage=si.stage,
                stage_flag=si.flag,
            )
        )
    return result


def sort_queue(items: list[WorkItem]) -> list[WorkItem]:
    """Oldest first; items without an age last; ties by job key."""
    return sorted(
        items,
        key=lambda w: (w.age_days is None, -(w.age_days or 0), w.job_key),
    )


def visible_markets(user: User, markets: MarketMap) -> set[str] | None:
    """None means every market."""
    if user.sees_everything or user.has_role("permitting"):
        return None
    return markets.markets_for(user.id)


def can_view_item(user: User, item: WorkItem, markets: MarketMap) -> bool:
    if user.sees_everything:
        return True
    if user.has_role("permitting") and item.court in ("permitting", "authority"):
        return True
    return user.has_role("engineer") and item.market in markets.markets_for(user.id)


def queue_for(user: User, items: list[WorkItem], tab: str) -> list[WorkItem]:
    """Tab membership by role (handover 7.5). Excluded and done never appear."""
    out: list[WorkItem] = []
    for w in items:
        if w.court in QUEUE_HIDDEN_COURTS:
            continue
        if user.sees_everything and not user.has_role("engineer"):
            ok = w.court == "engineer" if tab == "actions" else w.court in WAITING_COURTS
        elif user.has_role("engineer") and tab == "actions" and user.id in w.assignees:
            ok = True
        elif user.has_role("engineer") and tab == "waiting" and user.id in w.watchers:
            ok = True
        elif user.has_role("permitting"):
            ok = w.court == "permitting" if tab == "actions" else w.court == "authority"
        else:
            ok = False
        if ok:
            out.append(w)
    return sort_queue(out)
