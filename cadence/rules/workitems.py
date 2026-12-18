"""Build work items and queues (handover 7.5, Chunk 17). Pure functions."""

from __future__ import annotations

from dataclasses import dataclass, field

from cadence.core.clock import Clock
from cadence.core.jobid import parse_job_id
from cadence.core.models import DQIssue, ItemState, User, WorkItem
from cadence.core.vocab import (
    NO_ENGINEER_FOR_MARKET,
    NO_RULE_MATCHED,
    QUEUE_HIDDEN_COURTS,
    UNKNOWN_OSP_ENGINEER,
    WAITING_COURTS,
)
from cadence.rules.aging import business_days_between, compute_age, due_at, due_date
from cadence.rules.assignment import LIGHTPLAN, MARKET, assignees, osp_engineer_for
from cadence.rules.config import MarketMap, UserDirectory
from cadence.rules.engine import RuleSet
from cadence.rules.stages import stage_for


@dataclass
class WorkItemResult:
    items: list[WorkItem] = field(default_factory=list)
    issues: list[DQIssue] = field(default_factory=list)


def build_work_items(
    items: list[ItemState],
    rules: RuleSet,
    markets: MarketMap,
    clock: Clock,
    users: UserDirectory | None = None,
) -> WorkItemResult:
    """`users` lets the OSP Engineer column name the engineer; without it only the market rule applies."""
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
            now=clock.now(),
            business_day_ends=rules.business_day_ends,
            age_unit=rules.age_unit,
            holidays=rules.holidays,
            default_stale_days=rules.default_stale_days,
        )
        if age.issue:
            result.issues.append(age.issue)
        stale_days = (
            c.stale_days
            if c.stale_days is not None
            else (rules.default_stale_days if age.days is not None else None)
        )
        unit = c.age_unit or rules.age_unit
        si = stage_for(it)
        people = assignees(it, markets)
        source = MARKET
        osp = osp_engineer_for(it, users)
        if osp is not None and osp.person:
            people, source = [osp.person], LIGHTPLAN
        elif osp is not None:
            result.issues.append(
                DQIssue(
                    code=UNKNOWN_OSP_ENGINEER,
                    objectid=it.objectid,
                    job_id=it.job_id,
                    field="osp_engineer",
                    message=f"{osp.problem}; the market's engineer was used",
                )
            )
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
        jid = parse_job_id(it.job_id)
        result.items.append(
            WorkItem(
                job_key=it.job_key,
                job_id=it.job_id,
                objectid=it.objectid,
                market=it.market,
                vendor=it.vendor,
                project=jid.project if jid else it.project,
                project_title=it.project if jid and it.project != jid.project else None,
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
                waited_business_days=(
                    business_days_between(age.from_date, today, rules.holidays)
                    if age.from_date
                    else None
                ),
                is_stale=age.is_stale,
                stale_days=stale_days,
                due_on=due_date(age.from_date, stale_days, age_unit=unit, holidays=rules.holidays),
                due_at=due_at(
                    age.from_date,
                    stale_days,
                    age_unit=unit,
                    holidays=rules.holidays,
                    ends=rules.business_day_ends,
                ),
                assignees=who,
                primary_assignee=who[0] if who else None,
                assignment_source=source,
                osp_engineer_id=osp.person if osp is not None else None,
                watchers=watchers,
                stage=si.stage,
                stage_flag=si.flag,
                permitting_assignees=markets.permitting_for(it.market),
                received_on=it.engineering_received,
                approved_on=it.engineering_approved,
                age_unit=unit,
                waiting_on=waiting_on(c.court, it),
                segment=jid.segment if jid else it.segment,
                section=jid.section if jid else it.section,
                permit_letter=jid.letter if jid else it.permit_letter,
            )
        )
    return result


def waiting_on(court: str, it: ItemState) -> str | None:
    """Who holds an item that is not with the engineer, in words a person can act on."""
    if court == "vendor":
        return it.vendor or "Vendor (none named in Light Plan)"
    if court == "authority":
        return f"Permit authority for {it.municipality}" if it.municipality else "Permit authority"
    if court == "permitting":
        return "Permitting"
    return None


def _wait_key(w: WorkItem):
    """Waited longest first. Compares the date the wait started, not the day count, because some
    rules count business days and others calendar days. Items without an age go last."""
    started = w.age_from.toordinal() if w.age_from is not None else 0
    return (w.age_days is None, started, -(w.age_days or 0), w.job_key)


def priority_first(items: list[WorkItem], key=None) -> list[WorkItem]:
    """The one ordering helper for worklists: Priority One jobs first, then the list's own order
    (`key`, which must end in the job key so ties are stable). Deadlines are never touched."""
    key = key or _wait_key
    return sorted(items, key=lambda w: (not w.priority_one, key(w)))


def sort_queue(items: list[WorkItem]) -> list[WorkItem]:
    """Priority One first, then oldest first; items without an age last; ties by job key."""
    return priority_first(items, _wait_key)


def oldest(items: list[WorkItem]) -> WorkItem | None:
    """The item that has waited longest, whatever unit its age is counted in. Independent of
    Priority One: a flagged recent job must not become the reported oldest."""
    aged = [w for w in items if w.age_days is not None]
    return min(aged, key=_wait_key) if aged else None


def visible_markets(user: User, markets: MarketMap) -> set[str] | None:
    """None means every market. Engineers and permitting members see the markets they are linked to."""
    if user.sees_everything:
        return None
    mine: set[str] = set()
    if user.has_role("engineer"):
        mine |= markets.markets_for(user.id)
    if user.has_role("permitting"):
        mine |= markets.markets_for_permitting(user.id)
    return mine


def can_view_item(user: User, item: WorkItem, markets: MarketMap) -> bool:
    if user.sees_everything:
        return True
    if (
        user.id in item.assignees
        or user.id in item.watchers
        or user.id in item.permitting_assignees
    ):
        return True  # given this job by a manager, or linked to its market
    if user.has_role("vendor") and user.vendor and user.vendor == item.vendor:
        return True
    if user.has_role("engineer") and item.market in markets.markets_for(user.id):
        return True
    return user.has_role("permitting") and item.market in markets.markets_for_permitting(user.id)


def queue_for(user: User, items: list[WorkItem], tab: str) -> list[WorkItem]:
    """Tab membership by role (handover 7.5). Excluded and done never appear."""
    acting = tab == "actions"
    engineer = user.has_role("engineer")
    permitting = user.has_role("permitting")
    vendor = user.vendor if user.has_role("vendor") else None
    out: list[WorkItem] = []
    for w in items:
        if w.court in QUEUE_HIDDEN_COURTS:
            continue
        if user.sees_everything and not engineer:
            ok = w.court == "engineer" if acting else w.court in WAITING_COURTS
        else:
            permit_rework = w.permit_status == "Permit Rejected" and w.court in (
                "engineer",
                "vendor",
            )
            permit_tab = (
                w.court == "permitting" if acting else w.court == "authority" or permit_rework
            )
            vendor_tab = (
                w.court == "vendor"
                if acting
                else w.court in ("engineer", "permitting", "authority")
            )
            ok = (
                (engineer and user.id in (w.assignees if acting else w.watchers))
                or (permitting and user.id in w.permitting_assignees and permit_tab)
                or (bool(vendor) and vendor == w.vendor and vendor_tab)
            )
        if ok:
            out.append(w)
    return sort_queue(out)
