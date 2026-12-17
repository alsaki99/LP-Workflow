"""Construction and post-issuance rework. Pure functions: no I/O, no globals.

Light Plan keeps saying "Permit Issued" through construction. LP Flow keeps its own construction record
beside it (append-only events, one row per step) and works out the state from those events:

    issuance -> in construction -> field change -> engineering review
        -> resume construction (direct)            -> in construction
        -> route for refiling (a supplement needs a permit)
              -> supplement submitted -> issued    -> in construction
                                      -> rejected  -> engineering review (or construction, by config)
    in construction -> as-builts received -> explicit closeout

A job gets a construction state only once an explicit construction event is recorded; every older issued
or completed job keeps what Light Plan says. A closeout needs the explicit action, and (by config) an
as-built receipt entered and dated after the cycle began, so an old receipt never closes a new cycle.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time

from cadence.core.clock import BUSINESS_TZ
from cadence.rules.aging import (
    DEFAULT_BUSINESS_DAY_ENDS,
    business_days_between,
    due_at,
    due_date,
)
from cadence.rules.config import ConstructionRules
from cadence.workflow.model import (
    AS_BUILTS,
    C_CLOSEOUT,
    C_FIELD_CHANGE,
    C_REVIEW,
    C_START,
    C_SUPP_ISSUED,
    C_SUPP_REJECTED,
    C_SUPP_SUBMITTED,
    CS_CLOSED,
    CS_CLOSEOUT_READY,
    CS_FIELD_REVIEW,
    CS_IN_CONSTRUCTION,
    CS_REFILE_READY,
    CS_REFILE_SUBMITTED,
    RECEIVE_AS_BUILTS,
    ROUTE_REFILE,
    ROUTE_RESUME,
    ConstructionCycle,
    ConstructionEvent,
    ConstructionRecord,
    WorkflowRecords,
)

ROUTES = (ROUTE_RESUME, ROUTE_REFILE)
# (a) the receipt was entered at this time, (b) it says it arrived on this day
Receipt = tuple[datetime, date]


class ConstructionError(ValueError):
    """A construction step that cannot be recorded. The message is shown to the person."""


def eligible_for_construction(eff) -> bool:
    """Only a job whose permit is issued has a construction record. Older issued and completed jobs
    that nobody has recorded anything on keep their Light Plan interpretation."""
    return eff.status == "Engineering Approved" and eff.permit_status == "Permit Issued"


def receipts_for(records: WorkflowRecords, job_key: str) -> list[Receipt]:
    """As-built receipts recorded in LP Flow for a job: deliveries and receive-as-built decisions."""
    out: list[Receipt] = [
        (d.recorded_at, d.received_at.astimezone(BUSINESS_TZ).date())
        for d in records.deliveries
        if d.job_key == job_key and d.kind == AS_BUILTS
    ]
    out += [
        (d.decided_at, d.effective_day)
        for d in records.decisions
        if d.job_key == job_key and d.action == RECEIVE_AS_BUILTS
    ]
    return out


def _next_state(state: str | None, e: ConstructionEvent, rules: ConstructionRules) -> str | None:
    """The state after an event, or None when the event does not fit (such a row is ignored)."""
    live = (CS_IN_CONSTRUCTION, CS_CLOSEOUT_READY)
    if e.kind == C_START:
        return CS_IN_CONSTRUCTION if state is None else None
    if e.kind == C_FIELD_CHANGE:
        return CS_FIELD_REVIEW if state in (None, CS_CLOSED, *live) else None
    if e.kind == C_REVIEW and state == CS_FIELD_REVIEW:
        return {ROUTE_RESUME: CS_IN_CONSTRUCTION, ROUTE_REFILE: CS_REFILE_READY}.get(
            e.routing or ""
        )
    if e.kind == C_SUPP_SUBMITTED and state == CS_REFILE_READY:
        return CS_REFILE_SUBMITTED
    if e.kind == C_SUPP_ISSUED and state == CS_REFILE_SUBMITTED:
        return CS_IN_CONSTRUCTION
    if e.kind == C_SUPP_REJECTED and state == CS_REFILE_SUBMITTED:
        return (
            CS_IN_CONSTRUCTION if rules.supplement_rejected_goes_to == "resume" else CS_FIELD_REVIEW
        )
    if e.kind == C_CLOSEOUT and state in live:
        return CS_CLOSED
    return None


def _receipt_on(start: ConstructionEvent, receipts: list[Receipt]) -> date | None:
    """An as-built receipt that counts for the cycle that began with `start`: entered after it
    began and dated on or after the day it happened. Anything older never counts."""
    ok = [
        day
        for entered, day in receipts
        if entered > start.recorded_at and day >= start.effective_day
    ]
    return max(ok) if ok else None


def derive(
    events: list[ConstructionEvent], receipts: list[Receipt], rules: ConstructionRules
) -> ConstructionRecord | None:
    """The job's construction record, or None when nothing is recorded."""
    state: str | None = None
    start: ConstructionEvent | None = None  # the event that began the current cycle
    cycle = 0
    since: date | None = None
    owner: str | None = None
    reason: str | None = None
    kept: list[ConstructionEvent] = []
    for e in sorted(events, key=lambda x: x.id):
        nxt = _next_state(state, e, rules)
        if nxt is None:
            continue
        kept.append(e)
        if e.kind == C_FIELD_CHANGE:
            cycle += 1
            start, owner, reason = e, e.owner, e.reason_category
        elif e.kind == C_START:
            start, owner = e, e.owner
        state, since = nxt, e.effective_day
    if state is None or start is None or since is None:
        return None
    receipt = _receipt_on(start, receipts)
    if state == CS_IN_CONSTRUCTION and receipt is not None:
        state, since = CS_CLOSEOUT_READY, max(receipt, since)
    return ConstructionRecord(
        job_key=kept[0].job_key,
        state=state,
        cycle=cycle,
        owner=owner,
        since=since,
        cycle_event_id=start.id,
        cycle_started_at=start.recorded_at,
        cycle_started_on=start.effective_day,
        reason_category=reason,
        last_event_id=kept[-1].id,
        receipt_on=receipt,
        cycles=_cycles(kept),
    )


def _cycles(events: list[ConstructionEvent]) -> tuple[ConstructionCycle, ...]:
    by_cycle: dict[int, list[ConstructionEvent]] = defaultdict(list)
    for e in events:
        by_cycle[e.cycle].append(e)
    out = []
    for number in sorted(by_cycle):
        evs = by_cycle[number]
        head = evs[0]
        review = next((e for e in reversed(evs) if e.kind == C_REVIEW), None)
        closed = evs[-1].kind == C_CLOSEOUT
        out.append(
            ConstructionCycle(
                number=number,
                events=tuple(evs),
                reason_category=head.reason_category,
                detail=head.detail,
                revision=head.revision,
                source=head.source,
                owner=head.owner,
                routing=review.routing if review else None,
                started_on=head.effective_day,
                ended_on=evs[-1].effective_day if closed else None,
                closed=closed,
            )
        )
    return tuple(out)


def derive_all(records: WorkflowRecords, rules: ConstructionRules) -> dict[str, ConstructionRecord]:
    by_job: dict[str, list[ConstructionEvent]] = defaultdict(list)
    for e in records.construction_events:
        by_job[e.job_key].append(e)
    out = {}
    for key, evs in by_job.items():
        rec = derive(evs, receipts_for(records, key), rules)
        if rec is not None:
            out[key] = rec
    return out


def current_state(rec: ConstructionRecord | None) -> str | None:
    return rec.state if rec else None


def allowed_kinds(
    rec: ConstructionRecord | None, rules: ConstructionRules, *, eligible: bool = True
) -> list[str]:
    """The construction steps that fit the job's state right now."""
    state = current_state(rec)
    if state is None:
        return [C_START, C_FIELD_CHANGE] if eligible else []
    if state in (CS_IN_CONSTRUCTION, CS_CLOSEOUT_READY):
        out = [C_FIELD_CHANGE] if eligible else []
        if closeout_allowed(rec, rules):
            out.append(C_CLOSEOUT)
        return out
    if state == CS_CLOSED:
        return [C_FIELD_CHANGE] if eligible else []
    return {
        CS_FIELD_REVIEW: [C_REVIEW],
        CS_REFILE_READY: [C_SUPP_SUBMITTED],
        CS_REFILE_SUBMITTED: [C_SUPP_ISSUED, C_SUPP_REJECTED],
    }.get(state, [])


# The steps each state offers (closeout also needs its evidence; field changes need an issued permit).
STEPS_BY_STATE = {
    None: (C_START, C_FIELD_CHANGE),
    CS_IN_CONSTRUCTION: (C_FIELD_CHANGE, C_CLOSEOUT),
    CS_CLOSEOUT_READY: (C_FIELD_CHANGE, C_CLOSEOUT),
    CS_FIELD_REVIEW: (C_REVIEW,),
    CS_REFILE_READY: (C_SUPP_SUBMITTED,),
    CS_REFILE_SUBMITTED: (C_SUPP_ISSUED, C_SUPP_REJECTED),
    CS_CLOSED: (C_FIELD_CHANGE,),
}


def closeout_allowed(rec: ConstructionRecord | None, rules: ConstructionRules) -> bool:
    if rec is None or rec.state not in (CS_IN_CONSTRUCTION, CS_CLOSEOUT_READY):
        return False
    return rules.closeout_evidence == "explicit" or rec.receipt_on is not None


def routing_choices(reason_category: str | None, rules: ConstructionRules) -> list[str]:
    """Where a field change may be routed after review. A category that settles the route offers only
    that route; one that does not (`ask`) offers both and the engineer must choose."""
    policy = rules.route_for(reason_category)
    return list(ROUTES) if policy == "ask" else [policy]


def check_event(
    events: list[ConstructionEvent],
    receipts: list[Receipt],
    rules: ConstructionRules,
    kind: str,
    *,
    reason_category: str | None = None,
    routing: str | None = None,
) -> ConstructionRecord | None:
    """Raise ConstructionError unless this step fits the job's record as it stands. Called again inside
    the database transaction, so a stale form can never record a step twice or out of order."""
    rec = derive(events, receipts, rules)
    state = current_state(rec)
    if kind == C_START:
        if state is not None:
            raise ConstructionError("Construction is already recorded for this job.")
    elif kind == C_FIELD_CHANGE:
        if state in (CS_FIELD_REVIEW, CS_REFILE_READY, CS_REFILE_SUBMITTED):
            raise ConstructionError(
                "A field change is already open on this job. Finish its review before recording another."
            )
        if rules.reason(reason_category) is None:
            raise ConstructionError("Choose a reason category from the list.")
    elif kind == C_REVIEW:
        if state != CS_FIELD_REVIEW:
            raise ConstructionError("No field change is waiting for engineering review.")
        assert rec is not None
        choices = routing_choices(rec.reason_category, rules)
        if routing not in ROUTES:
            raise ConstructionError(
                "Record where this goes next: resume construction, or route it for refiling."
            )
        if routing not in choices:
            raise ConstructionError(
                f"A {rec.reason_category or 'this kind of'} change can only be routed to: "
                + ", ".join(c.replace("_", " ") for c in choices)
                + "."
            )
    elif kind == C_SUPP_SUBMITTED:
        if state != CS_REFILE_READY:
            raise ConstructionError("No supplement is waiting to be submitted.")
    elif kind in (C_SUPP_ISSUED, C_SUPP_REJECTED):
        if state != CS_REFILE_SUBMITTED:
            raise ConstructionError("No supplement is with the permit authority.")
    elif kind == C_CLOSEOUT:
        if state not in (CS_IN_CONSTRUCTION, CS_CLOSEOUT_READY):
            raise ConstructionError("There is no open construction to close out.")
        if not closeout_allowed(rec, rules):
            raise ConstructionError(
                "Record the as-built receipt first. A receipt dated or entered before this "
                "cycle began does not count."
            )
    else:
        raise ConstructionError("Unknown construction step.")
    return rec


# ---- what the rest of LP Flow sees -----------------------------------------------------------

STAGE_OF = {
    CS_IN_CONSTRUCTION: ("construction", None),
    CS_CLOSEOUT_READY: ("construction", "closeout_ready"),
    CS_FIELD_REVIEW: ("review", "field_change"),
    CS_REFILE_READY: ("ready", "supplement"),
    CS_REFILE_SUBMITTED: ("authority", "supplement"),
}


def work_item_update(
    w,
    rec: ConstructionRecord,
    rules: ConstructionRules,
    *,
    engineers: list[str],
    today: date,
    holidays: frozenset[date] = frozenset(),
    now: datetime | None = None,
    business_day_ends: time = DEFAULT_BUSINESS_DAY_ENDS,
) -> dict:
    """How an open construction state changes a job's work item: whose move it is, what is needed, the
    clock, and who holds it. `engineers` is the cycle's owner first (when still an eligible engineer),
    then the market's engineers."""
    spec = rules.states[rec.state]
    people = list(engineers)
    # With nobody to hold it, the item stays in the engineer court with no one on it, which lands it
    # on the manager's To-do (the manager exception for a cycle with no owner).
    court = spec.court if people else "engineer"
    days = (
        business_days_between(rec.since, today, holidays)
        if spec.age_unit == "business_days"
        else max((today - rec.since).days, 0)
    )
    stage, flag = STAGE_OF[rec.state]
    limit = due_at(
        rec.since,
        spec.stale_days,
        age_unit=spec.age_unit,
        holidays=holidays,
        ends=business_day_ends,
    )
    if limit is not None:
        late = (
            now if now is not None else datetime.combine(today, time(0, 0), tzinfo=BUSINESS_TZ)
        ) >= limit
    else:
        late = spec.stale_days is not None and days > spec.stale_days
    update: dict = {
        "court": court,
        "action": spec.action,
        "rule_id": f"C-{rec.state}",
        "age_days": days,
        "age_is_at_least": False,
        "age_basis": "construction",
        "age_from": rec.since,
        "age_unit": spec.age_unit,
        "stale_days": spec.stale_days,
        "is_stale": late,
        "due_at": limit,
        "due_on": due_date(rec.since, spec.stale_days, age_unit=spec.age_unit, holidays=holidays),
        "stage": stage,
        "stage_flag": flag,
        "construction_state": rec.state,
        "construction_cycle": rec.cycle,
        "construction_owner": people[0] if people else None,
    }
    if court == "engineer":
        update.update(assignees=people, primary_assignee=people[0] if people else None)
        update["watchers"] = []
        update["waiting_on"] = None
    else:
        update.update(assignees=[], primary_assignee=None, watchers=people)
        update["waiting_on"] = (
            f"Permit authority for {w.municipality}"
            if court == "authority" and w.municipality
            else "Permit authority"
            if court == "authority"
            else "Permitting"
            if court == "permitting"
            else w.vendor
        )
    return update


def explain(rec: ConstructionRecord) -> str:
    return (
        f"Light Plan shows the permit issued. LP Flow's construction record "
        f"(field change {rec.cycle}) says {rec.state.replace('_', ' ')}."
        if rec.cycle
        else "Light Plan shows the permit issued. LP Flow's construction record says "
        f"{rec.state.replace('_', ' ')}."
    )
