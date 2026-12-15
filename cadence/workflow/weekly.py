"""Replay recorded workflow events for initial-import performance reports."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from functools import cache

from cadence.core.clock import BUSINESS_TZ
from cadence.workflow import construction
from cadence.workflow.logic import decision_result, effective_markets, market_state
from cadence.workflow.management import event_history, voided_decisions
from cadence.workflow.model import APPROVE, CS_CLOSED, RECEIVE_AS_BUILTS, SEND_BACK, SUBMIT_DRAWINGS
from cadence.workflow.performance import PERMIT_DECIDED, Change, Review

OPENING_SNAPSHOT = "Opening snapshot"


@dataclass(frozen=True)
class QueueMovement:
    key: str
    objectid: int
    market: str
    vendor: str | None
    at: datetime
    event: str
    before: str | None
    after: str | None
    prior_court: str | None
    court: str
    priority: bool

    @property
    def day(self) -> date:
        return self.at.astimezone(BUSINESS_TZ).date()


@dataclass
class PilotActivity:
    reviews: list[Review]
    changes: list[Change]
    movements: list[QueueMovement]


def pilot_activity(view, cfg) -> PilotActivity:
    """Replay once over saved events. Period activity uses the time LP Flow recorded the change."""
    activity = PilotActivity([], [], [])
    if view.data_as_of is None:
        return activity
    entries = defaultdict(list)
    market_entries = defaultdict(set)
    for change in view.records.market_changes:
        market_entries[change.market].add(change.changed_at)
    for cover in view.records.covers:
        market_entries[cover.market].add(cover.added_at)
        if cover.starts_on:
            market_entries[cover.market].add(
                datetime.combine(cover.starts_on, time.min, BUSINESS_TZ)
            )
        if cover.ends_on and cover.ends_on < date.max:
            market_entries[cover.market].add(
                datetime.combine(cover.ends_on + timedelta(days=1), time.min, BUSINESS_TZ)
            )
        if cover.ended_at:
            market_entries[cover.market].add(cover.ended_at)

    @cache
    def markets_at(at):
        base = market_state(
            cfg.markets, [event for event in view.records.market_changes if event.changed_at <= at]
        )
        covers = [
            replace(c, ended_at=None)
            for c in view.records.covers
            if c.added_at <= at and (not c.ended_at or at < c.ended_at)
        ]
        return effective_markets(base, covers, at.astimezone(BUSINESS_TZ).date())[0]

    voided = voided_decisions(view.records)
    deliveries = {d.decision_id: d for d in view.records.deliveries if d.decision_id}
    for decision in view.records.decisions:
        if decision.id not in voided:
            entries[(decision.job_key, decision.objectid)].append(
                (decision.decided_at, 1, decision.id, decision)
            )
    for assignment in view.records.assignments:
        if assignment.role in ("engineer", "vendor"):
            entries[(assignment.job_key, assignment.objectid)].append(
                (assignment.assigned_at, 0, assignment.id, assignment)
            )
    for priority in view.records.priority_events:
        entries[(priority.job_key, priority.objectid)].append(
            (priority.recorded_at, 2, priority.id, priority)
        )
    for event in view.records.construction_events:
        entries[(event.job_key, event.objectid)].append((event.recorded_at, 3, event.id, event))
    local = {event.subject: event.recorded_at for event in event_history(view.records, "local_job")}
    for opening in view.items.values():
        created = local.get(opening.job_key)
        cutover = created or view.data_as_of
        events = entries[(opening.job_key, opening.objectid)] + [
            (at, 4, 0, None) for at in market_entries[opening.market] if at > cutover
        ]
        _replay_job(
            opening,
            events,
            activity,
            cfg,
            cutover,
            "Job created" if created else OPENING_SNAPSHOT,
            markets_at,
            deliveries,
        )
    activity.movements.sort(key=lambda m: (m.at, m.key))
    return activity


def _replay_job(opening, events, activity, cfg, cutover, opening_event, markets_at, deliveries):
    item = opening
    priority, override = False, None
    construction_events, as_built_receipts = [], []
    package = None
    returned_before = False
    court = cfg.rules.classify(item).court
    roster = markets_at(cutover).engineers_for(item.market)
    owner = roster[0] if roster else "unassigned"
    approval = None
    activity.movements.append(
        QueueMovement(
            item.job_key,
            item.objectid,
            item.market,
            item.vendor,
            cutover,
            opening_event,
            None,
            owner,
            None,
            court,
            priority,
        )
    )
    for at, kind, _, event in sorted(events):
        prior_court, previous_owner = court, owner
        label = "Market roster or coverage changed"
        if kind == 0:
            if event.role == "engineer":
                override = event.person
            else:
                item = item.model_copy(update={"vendor": event.person or opening.vendor})
            label = "Engineer transfer" if event.role == "engineer" else "Vendor transfer"
        elif kind == 1:
            if (item.status, item.permit_status) != (
                event.based_on_status,
                event.based_on_permit_status,
            ):
                continue
            on = at.astimezone(BUSINESS_TZ).date()
            result = decision_result(item, event.action, event.effective_day, workflow_owned=True)
            if event.action == SUBMIT_DRAWINGS:
                package = deliveries.get(event.id)
            if event.action == RECEIVE_AS_BUILTS:
                as_built_receipts.append((at, event.effective_day))
            if event.action in (APPROVE, SEND_BACK):
                activity.reviews.append(
                    Review(
                        item.objectid,
                        event.action,
                        on,
                        event.decided_by,
                        item.engineering_received,
                        vendor=package.vendor if package and package.vendor else item.vendor,
                        job_key=item.job_key,
                        market=item.market,
                        priority=priority,
                        reference=event.reference or (package.reference if package else None),
                        reason=event.reason_code,
                        repeat_return=event.action == SEND_BACK and returned_before,
                    )
                )
                returned_before |= event.action == SEND_BACK
                approval = len(activity.reviews) - 1 if event.action == APPROVE else None
            if (
                approval is not None
                and result.permit_status != item.permit_status
                and result.permit_status in PERMIT_DECIDED
            ):
                activity.reviews[approval] = replace(
                    activity.reviews[approval], permit_outcome=result.permit_status
                )
                approval = None
            for field in ("status", "permit_status"):
                old, new = getattr(item, field), getattr(result, field)
                if old != new:
                    activity.changes.append(Change(item.objectid, field, old, new, on))
            item = result
            label = event.action
        elif kind == 2:
            priority = event.kind == "set"
            label = "Priority set" if priority else "Priority cleared"
        elif kind == 3:
            construction_events.append(event)
            label = "Construction " + event.kind.replace("_", " ")
        court = cfg.rules.classify(item).court
        roster = markets_at(at).engineers_for(item.market)
        owner = override or (roster[0] if roster else "unassigned")
        if construction_events and construction.eligible_for_construction(item):
            record = construction.derive(
                construction_events, as_built_receipts, cfg.rules.construction
            )
            if record:
                owner = override or record.owner or owner
                if record.state == CS_CLOSED:
                    court = "done"
                else:
                    court = (
                        cfg.rules.construction.states[record.state].court
                        if owner != "unassigned"
                        else "engineer"
                    )
        activity.movements.append(
            QueueMovement(
                item.job_key,
                item.objectid,
                item.market,
                item.vendor,
                at,
                label,
                previous_owner,
                owner,
                prior_court,
                court,
                priority,
            )
        )


def review_backlog(
    movements, start, end, *, engineer=None, market=None, vendor=None, priority=False
):
    """Return opening and closing rows plus movements into and out of the review queue."""

    opening, closing, inside = {}, {}, []
    for m in movements:
        if m.day > end:
            break
        if market and m.market != market:
            continue
        current = (
            m.court == "engineer"
            and (not engineer or engineer == m.after)
            and (not vendor or m.vendor == vendor)
            and (not priority or m.priority)
        )
        previous = m.key in closing
        if current:
            closing[m.key] = m
        else:
            closing.pop(m.key, None)
        if m.day < start or m.event == OPENING_SNAPSHOT:
            if current:
                opening[m.key] = m
            else:
                opening.pop(m.key, None)
        elif previous != current or (previous and current and m.event == "submit_drawings"):
            inside.append((m, int(current) - int(previous)))
    return opening, closing, inside


def weekly_open_work(movements: list[QueueMovement], weeks: list[date], today: date) -> list[dict]:
    """Take the last state of every job through each period end, capping the current week at today."""
    current = {}
    index = 0
    output = []
    for week in weeks:
        end = min(today, week + timedelta(days=6))
        while index < len(movements) and movements[index].day <= end:
            movement = movements[index]
            current[movement.key] = movement.court
            index += 1
        counts = Counter(current.values())
        output.append(
            {
                "week": week,
                "has_data": bool(current),
                **{
                    court: counts[court]
                    for court in ("engineer", "vendor", "permitting", "authority")
                },
            }
        )
    return output
