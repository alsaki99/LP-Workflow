"""Read and write the records LP-Workflow keeps itself. Every write appends; nothing is updated.

Decisions are written one at a time under a lock, each carrying the hash of the one before it.
"""

from __future__ import annotations

import json
import logging
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from cadence.core.clock import BUSINESS_TZ
from cadence.rules.config import ConstructionRules
from cadence.store import job_files
from cadence.store.tables import (
    ConstructionEventRow,
    CoverageChangeRow,
    DecisionRow,
    DeliveryRow,
    EscalationRow,
    EscalationStepRow,
    EventRow,
    IntakeCaseRow,
    ItemNoteRow,
    JobAssignmentRow,
    ManagementEventRow,
    MarketChangeRow,
    PriorityEventRow,
    SavedViewRow,
    VendorForecastRow,
)
from cadence.workflow.construction import check_event
from cadence.workflow.logic import GENESIS, decision_hash, normal_reference, verify_chain
from cadence.workflow.model import (
    APPROVE,
    AS_BUILTS,
    AS_BUILTS_LOGGED,
    C_FIELD_CHANGE,
    DRAWINGS,
    DUPLICATE,
    PRIORITY_CLEAR,
    PRIORITY_RESOLVED,
    PRIORITY_SET,
    RECEIVE_AS_BUILTS,
    REFILE_PERMIT,
    REJECT_PERMIT,
    REOPEN,
    RESOLVED_REOPENED,
    REVIEW_STARTED,
    Assignment,
    ConstructionEvent,
    Cover,
    Decision,
    Delivery,
    Escalation,
    Forecast,
    IntakeCase,
    ManagementEvent,
    MarketChange,
    Note,
    PriorityEvent,
    Step,
    WorkflowRecords,
)

log = logging.getLogger("cadence.workflow")
DECISION_LOCK_KEY = 7312002
MAX_TEXT = 1000


class Conflict(Exception):
    """Someone else recorded a decision on this job a moment ago."""


def clean_text(value: str | None, limit: int = MAX_TEXT) -> str | None:
    """Free text from a form: trimmed, no NUL bytes (Postgres rejects them), bounded length."""
    if value is None:
        return None
    v = value.replace("\x00", "").strip()
    return v[:limit] or None


def _lock(s: Session) -> None:
    dialect = s.get_bind().dialect.name
    if dialect == "postgresql":
        s.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": DECISION_LOCK_KEY})
    elif dialect == "sqlite":
        s.execute(text("BEGIN IMMEDIATE"))


# ---- reading ---------------------------------------------------------------------------------


def signature(s: Session) -> tuple:
    """Changes whenever any workflow record is added (all tables are append-only)."""
    tables = (
        DecisionRow,
        VendorForecastRow,
        ItemNoteRow,
        CoverageChangeRow,
        EscalationRow,
        EscalationStepRow,
        MarketChangeRow,
        JobAssignmentRow,
        PriorityEventRow,
        DeliveryRow,
        IntakeCaseRow,
        ConstructionEventRow,
        ManagementEventRow,
    )
    q = select(*[select(func.max(t.id)).scalar_subquery() for t in tables])
    return tuple(s.execute(q).one())


def _decision(r: DecisionRow) -> Decision:
    return Decision(
        id=r.id,
        job_key=r.job_key,
        objectid=r.objectid,
        job_id=r.job_id,
        market=r.market,
        action=r.action,
        reason_code=r.reason_code,
        reason_text=r.reason_text,
        redline_due_on=r.redline_due_on,
        based_on_status=r.based_on_status,
        based_on_permit_status=r.based_on_permit_status,
        based_on_import_id=r.based_on_import_id,
        decided_by=r.decided_by,
        decided_at=r.decided_at,
        prev_hash=r.prev_hash,
        row_hash=r.row_hash,
        effective_at=r.effective_at,
        reference=r.reference,
        via=r.via,
        request_id=r.request_id,
    )


def load_decisions(s: Session) -> list[Decision]:
    return [_decision(r) for r in s.scalars(select(DecisionRow).order_by(DecisionRow.id))]


def load_records(s: Session) -> WorkflowRecords:
    out = WorkflowRecords()
    out.decisions = load_decisions(s)
    out.forecasts = [
        Forecast(
            r.id,
            r.job_key,
            r.for_status,
            r.for_permit_status,
            r.forecast_on,
            r.entered_by,
            r.entered_at,
            r.decision_id,
            r.vendor_assignment_id,
        )
        for r in s.scalars(select(VendorForecastRow).order_by(VendorForecastRow.id))
    ]
    out.notes = [
        Note(r.id, r.job_key, r.reason_code, r.reason_text, r.written_by, r.written_at)
        for r in s.scalars(select(ItemNoteRow).order_by(ItemNoteRow.id))
    ]
    out.covers = _covers(list(s.scalars(select(CoverageChangeRow).order_by(CoverageChangeRow.id))))
    steps: dict[int, list[Step]] = defaultdict(list)
    for r in s.scalars(select(EscalationStepRow).order_by(EscalationStepRow.id)):
        steps[r.escalation_id].append(Step(r.step, r.owner, r.note, r.taken_by, r.taken_at))
    out.escalations = [
        Escalation(
            id=r.id,
            job_key=r.job_key,
            objectid=r.objectid,
            job_id=r.job_id,
            market=r.market,
            source=r.source,
            decision_id=r.decision_id,
            reason_code=r.reason_code,
            reason_text=r.reason_text,
            raised_by=r.raised_by,
            raised_at=r.raised_at,
            steps=tuple(steps.get(r.id, [])),
        )
        for r in s.scalars(select(EscalationRow).order_by(EscalationRow.id))
    ]
    out.market_changes = [
        MarketChange(
            r.id,
            r.kind,
            r.market,
            r.name,
            r.region,
            r.person,
            r.role,
            r.source,
            r.changed_by,
            r.changed_at,
        )
        for r in s.scalars(select(MarketChangeRow).order_by(MarketChangeRow.id))
    ]
    out.assignments = [
        Assignment(
            id=r.id,
            job_key=r.job_key,
            objectid=r.objectid,
            job_id=r.job_id,
            role=r.role,
            person=r.person,
            based_on_vendor=r.based_on_vendor,
            based_on_import_id=r.based_on_import_id,
            reason_code=r.reason_code,
            reason_text=r.reason_text,
            assigned_by=r.assigned_by,
            assigned_at=r.assigned_at,
        )
        for r in s.scalars(select(JobAssignmentRow).order_by(JobAssignmentRow.id))
    ]
    out.priority_events = [
        PriorityEvent(
            r.id,
            r.job_key,
            r.objectid,
            r.job_id,
            r.kind,
            r.reason,
            r.actor,
            r.source,
            r.recorded_at,
        )
        for r in s.scalars(select(PriorityEventRow).order_by(PriorityEventRow.id))
    ]
    out.deliveries = [
        Delivery(
            r.id,
            r.job_key,
            r.objectid,
            r.job_id,
            r.kind,
            r.vendor,
            r.reference,
            r.received_at,
            r.recorded_at,
            r.recorded_by,
            r.source,
            r.outcome,
            r.decision_id,
            tuple(f for f in r.flags.split(",") if f),
            r.note,
            r.request_id,
        )
        for r in s.scalars(select(DeliveryRow).order_by(DeliveryRow.id))
    ]
    out.intake_cases = [
        IntakeCase(
            r.id,
            r.job_text,
            r.reason,
            r.vendor,
            r.reference,
            r.received_at,
            r.recorded_at,
            r.recorded_by,
            r.source,
            r.note,
            r.request_id,
        )
        for r in s.scalars(select(IntakeCaseRow).order_by(IntakeCaseRow.id))
    ]
    out.construction_events = [
        _construction_event(r)
        for r in s.scalars(select(ConstructionEventRow).order_by(ConstructionEventRow.id))
    ]
    out.management_events = [
        ManagementEvent(
            r.id, r.category, r.subject, r.action, json.loads(r.context), r.actor, r.recorded_at
        )
        for r in s.scalars(select(ManagementEventRow).order_by(ManagementEventRow.id))
    ]
    if out.decisions:
        oids = {d.objectid for d in out.decisions}
        since = min(d.based_on_import_id for d in out.decisions)
        q = select(EventRow.objectid, EventRow.new_value, EventRow.import_id).where(
            EventRow.field == "status",
            EventRow.import_id > since,
            EventRow.objectid.in_(oids),
        )
        out.status_changes = {(o, v, i) for o, v, i in s.execute(q).all() if v}
    q = (
        select(EventRow.objectid, func.min(EventRow.occurred_on))
        .where(
            EventRow.kind == "STATUS_CHANGED",
            EventRow.field == "permit_status",
            EventRow.new_value == "Permit Approved",
        )
        .group_by(EventRow.objectid)
    )
    out.lp_permit_approved = {o: d for o, d in s.execute(q).all()}
    return out


def _construction_event(r: ConstructionEventRow) -> ConstructionEvent:
    return ConstructionEvent(
        id=r.id,
        job_key=r.job_key,
        objectid=r.objectid,
        job_id=r.job_id,
        market=r.market,
        kind=r.kind,
        cycle=r.cycle,
        reason_category=r.reason_category,
        detail=r.detail,
        revision=r.revision,
        source=r.source,
        owner=r.owner,
        reference=r.reference,
        routing=r.routing,
        effective_at=r.effective_at,
        recorded_at=r.recorded_at,
        actor=r.actor,
        source_kind=r.source_kind,
        request_id=r.request_id,
        based_on_import_id=r.based_on_import_id,
        via=r.via,
    )


def _covers(rows: list[CoverageChangeRow]) -> list[Cover]:
    ended = {r.ends_change_id: r for r in rows if r.action == "end" and r.ends_change_id}
    out = []
    for r in rows:
        if r.action != "add":
            continue
        e = ended.get(r.id)
        out.append(
            Cover(
                id=r.id,
                market=r.market,
                engineer=r.engineer,
                starts_on=r.starts_on,
                ends_on=r.ends_on,
                added_by=r.changed_by,
                added_at=r.changed_at,
                ended_by=e.changed_by if e else None,
                ended_at=e.changed_at if e else None,
            )
        )
    return out


def chain_problems(sessions: sessionmaker[Session]) -> tuple[int, list[str]]:
    with sessions() as s:
        decisions = load_decisions(s)
    return len(decisions), verify_chain(decisions)


# ---- writing ---------------------------------------------------------------------------------


@dataclass
class NewDecision:
    job_key: str
    objectid: int
    job_id: str
    market: str
    action: str
    reason_code: str | None
    reason_text: str | None
    redline_due_on: date | None
    based_on_status: str
    based_on_permit_status: str
    based_on_import_id: int
    decided_by: str
    decided_at: datetime
    effective_at: datetime | None = None  # when it really happened, if that is not `decided_at`
    reference: str | None = None
    via: str | None = None
    request_id: str | None = None  # the form's retry key: a repeat of it appends nothing


def _check_unchanged(s: Session, new: NewDecision, seen: int | None, assignment_id: int | None):
    """Call inside the lock: refuse when the job has a newer decision or assignment than the one the
    person looked at."""
    latest_here = s.scalar(
        select(func.max(DecisionRow.id)).where(DecisionRow.job_key == new.job_key)
    )
    if (latest_here or None) != (seen or None):
        raise Conflict(new.job_key)
    if assignment_id is not None:
        assigned = s.scalar(
            select(func.max(JobAssignmentRow.id)).where(JobAssignmentRow.job_key == new.job_key)
        )
        if (assigned or 0) != assignment_id:
            raise Conflict(new.job_key)


def _append_decision(s: Session, new: NewDecision) -> DecisionRow:
    last = s.scalars(select(DecisionRow).order_by(DecisionRow.id.desc()).limit(1)).first()
    prev = last.row_hash if last else GENESIS
    fields = new.__dict__ | {
        "decided_at": new.decided_at.replace(microsecond=0),
        "effective_at": new.effective_at.replace(microsecond=0) if new.effective_at else None,
        "prev_hash": prev,
    }
    row = DecisionRow(**fields, row_hash=decision_hash(fields))
    s.add(row)
    s.flush()
    if new.action == REOPEN:
        # a reopened cycle starts without Priority One
        _end_priority(
            s, new.job_key, new.objectid, new.job_id, RESOLVED_REOPENED, fields["decided_at"]
        )
        s.add(
            EscalationRow(
                job_key=new.job_key,
                objectid=new.objectid,
                job_id=new.job_id,
                market=new.market,
                source="decision",
                decision_id=row.id,
                reason_code=new.reason_code,
                reason_text=new.reason_text,
                raised_by=new.decided_by,
                raised_at=fields["decided_at"],
            )
        )
    elif new.action == REJECT_PERMIT:
        from cadence.store.management import append

        day = (new.effective_at or new.decided_at).astimezone(BUSINESS_TZ).date()
        append(
            s,
            "followup",
            f"permit-{row.id}",
            "create",
            dict(
                job=new.job_key,
                objectid=new.objectid,
                kind="permit",
                owner=new.decided_by,
                party="Permit authority",
                outcome="Respond to permit rejection",
                revision=new.reference,
                promise=None,
                next_check=day.isoformat(),
                state="open",
                misses=[],
                note=new.reason_text,
            ),
            new.decided_by,
            new.decided_at,
            f"permit-followup-{row.id}",
        )
    elif new.action in (REFILE_PERMIT, APPROVE):
        # a refile, or a re-approval after a send-back, answers the authority's rejection
        reason = (
            f"Refiled in house: {new.reason_text}"
            if new.action == REFILE_PERMIT
            else "Re-approved after the rejection; ready to refile."
        )
        _resolve_permit_followups(s, new, row.id, reason)
    return row


def _resolve_permit_followups(s: Session, new: NewDecision, decision_id: int, reason: str) -> None:
    """Close this job's open "Respond to permit rejection" follow-ups with an explicit resolve
    event (the original obligation stays in history)."""
    from cadence.store.management import append

    latest = (
        select(func.max(ManagementEventRow.id))
        .where(ManagementEventRow.category == "followup")
        .group_by(ManagementEventRow.subject)
    )
    at = new.decided_at.replace(microsecond=0)
    for event in s.scalars(
        select(ManagementEventRow).where(ManagementEventRow.id.in_(latest))
    ).all():
        data = json.loads(event.context)
        if (
            data.get("job") != new.job_key
            or data.get("objectid") != new.objectid
            or data.get("kind") != "permit"
            or data.get("outcome") != "Respond to permit rejection"
            or data.get("state") == "closed"
        ):
            continue
        data.update(state="closed", note=reason, decision_id=decision_id)
        append(
            s,
            "followup",
            event.subject,
            "resolve",
            data,
            new.decided_by,
            at,
            f"permit-resolve-{event.id}-{decision_id}",
        )


def record_decision(
    sessions: sessionmaker[Session],
    new: NewDecision,
    seen_decision_id: int | None,
    *,
    assignment_id: int | None = None,
    files: Sequence[job_files.NewFile] = (),
    file_direction: str = job_files.MARKUP,
) -> int:
    """Append one decision to the chain. `seen_decision_id` is the latest decision on this job the
    person saw; if another one was recorded since, refuse instead of deciding twice. A repeat of a
    request that was already saved returns the first decision instead of adding another."""
    with sessions.begin() as s:
        _lock(s)
        if new.request_id:
            earlier = s.scalar(
                select(DecisionRow.id).where(DecisionRow.request_id == new.request_id)
            )
            if earlier is not None:
                return earlier
        _check_unchanged(s, new, seen_decision_id, assignment_id)
        decision_id = _append_decision(s, new).id
        job_files.attach_files(
            s,
            files,
            job_key=new.job_key,
            objectid=new.objectid,
            job_id=new.job_id,
            direction=file_direction,
            by=new.decided_by,
            at=new.decided_at,
            decision_id=decision_id,
        )
    log.info("decision recorded id=%s job=%s action=%s", decision_id, new.job_id, new.action)
    return decision_id


def decision_for_request(
    sessions: sessionmaker[Session], request_id: str, job_key: str
) -> int | None:
    """The decision this job's form already saved under that retry key, if any."""
    with sessions() as s:
        return s.scalar(
            select(DecisionRow.id).where(
                DecisionRow.request_id == request_id, DecisionRow.job_key == job_key
            )
        )


@dataclass
class NewDelivery:
    job_key: str
    objectid: int
    job_id: str
    kind: str
    vendor: str | None
    reference: str
    received_at: datetime
    recorded_at: datetime
    recorded_by: str
    note: str | None
    request_id: str
    flags: tuple[str, ...] = ()
    source: str = "manual"


@dataclass
class DeliveryResult:
    outcome: str
    decision_id: int | None
    delivery_id: int
    repeated: bool = False  # this request had already been saved; nothing was added


def record_delivery(
    sessions: sessionmaker[Session],
    delivery: NewDelivery,
    decision: NewDecision,
    seen_decision_id: int | None,
    *,
    assignment_id: int | None = None,
    files: Sequence[job_files.NewFile] = (),
) -> DeliveryResult:
    """Save a delivery and, unless it only repeats the revision already under review, the decision
    that moves the job. Both are written in one transaction under the same lock as every other
    decision, so two people submitting at once produce one review period, not two."""
    with sessions.begin() as s:
        _lock(s)
        return append_delivery(s, delivery, decision, seen_decision_id, assignment_id, files)


def append_delivery(
    s: Session,
    delivery: NewDelivery,
    decision: NewDecision,
    seen_decision_id: int | None,
    assignment_id: int | None,
    files: Sequence[job_files.NewFile] = (),
) -> DeliveryResult:
    """Append an already validated delivery inside the workflow lock."""
    again = s.scalar(select(DeliveryRow).where(DeliveryRow.request_id == delivery.request_id))
    if again is not None:
        return DeliveryResult(again.outcome, again.decision_id, again.id, repeated=True)
    _check_unchanged(s, decision, seen_decision_id, assignment_id)
    outcome = AS_BUILTS_LOGGED if delivery.kind == AS_BUILTS else REVIEW_STARTED
    decision_id = None
    if delivery.kind == DRAWINGS and decision.based_on_status == "Engineering Received":
        previous = s.scalars(
            select(DeliveryRow)
            .where(
                DeliveryRow.job_key == delivery.job_key,
                DeliveryRow.kind == DRAWINGS,
                DeliveryRow.outcome == REVIEW_STARTED,
            )
            .order_by(DeliveryRow.id.desc())
            .limit(1)
        ).first()
        if previous is not None and normal_reference(previous.reference) == normal_reference(
            delivery.reference
        ):
            outcome = DUPLICATE  # the same revision again: the clock keeps running
    if outcome != DUPLICATE:
        decision_id = _append_decision(s, decision).id
    row = DeliveryRow(
        **{k: v for k, v in delivery.__dict__.items() if k != "flags"},
        outcome=outcome,
        decision_id=decision_id,
        flags=",".join(delivery.flags),
    )
    s.add(row)
    s.flush()
    delivery_id = row.id
    job_files.attach_files(
        s,
        files,
        job_key=delivery.job_key,
        objectid=delivery.objectid,
        job_id=delivery.job_id,
        direction=job_files.INCOMING,
        by=delivery.recorded_by,
        at=delivery.recorded_at,
        decision_id=decision_id,
        delivery_id=delivery_id,
        revision=delivery.reference,
    )
    if outcome == REVIEW_STARTED:
        _complete_return_followups(s, delivery, delivery_id)
    log.info("delivery recorded id=%s job=%s outcome=%s", delivery_id, delivery.job_id, outcome)
    return DeliveryResult(outcome, decision_id, delivery_id)


def _complete_return_followups(s: Session, delivery: NewDelivery, delivery_id: int) -> None:
    from cadence.store.management import append

    latest = (
        select(func.max(ManagementEventRow.id))
        .where(ManagementEventRow.category == "followup")
        .group_by(ManagementEventRow.subject)
    )
    for event in s.scalars(
        select(ManagementEventRow).where(ManagementEventRow.id.in_(latest))
    ).all():
        data = json.loads(event.context)
        if (
            data.get("job") != delivery.job_key
            or data.get("objectid") != delivery.objectid
            or data.get("kind") != "return"
            or data.get("state") == "closed"
            or not data.get("revision")
            or normal_reference(data["revision"]) != normal_reference(delivery.reference)
        ):
            continue
        actual = delivery.received_at.astimezone(BUSINESS_TZ).date().isoformat()
        if data.get("promise") and data["promise"] < actual:
            data["misses"] = list(dict.fromkeys([*data["misses"], data["promise"]]))
        data.update(
            state="closed", note=f"Matching revision received on {actual}.", delivery_id=delivery_id
        )
        append(
            s,
            "followup",
            event.subject,
            "resolve",
            data,
            delivery.recorded_by,
            delivery.recorded_at,
            f"return-followup-{event.id}-{delivery_id}",
        )


def add_intake_case(sessions, **kw) -> int:
    """Keep a delivery that matched no job for a manager. A repeat of the same request adds nothing."""
    with sessions.begin() as s:
        _lock(s)
        earlier = s.scalar(
            select(IntakeCaseRow.id).where(IntakeCaseRow.request_id == kw["request_id"])
        )
        if earlier is not None:
            return earlier
        row = IntakeCaseRow(**kw)
        s.add(row)
        s.flush()
        case_id = row.id
    log.info("intake case recorded id=%s", case_id)
    return case_id


def _flagged(s: Session, job_key: str) -> bool:
    """Is the newest priority event on this job a set? Call inside the lock."""
    kind = s.scalar(
        select(PriorityEventRow.kind)
        .where(PriorityEventRow.job_key == job_key)
        .order_by(PriorityEventRow.id.desc())
        .limit(1)
    )
    return kind == PRIORITY_SET


def _end_priority(
    s: Session, job_key: str, objectid: int, job_id: str, why: str, at: datetime
) -> bool:
    if not _flagged(s, job_key):
        return False
    s.add(
        PriorityEventRow(
            job_key=job_key,
            objectid=objectid,
            job_id=job_id,
            kind=PRIORITY_RESOLVED,
            reason=why,
            actor="system",
            source="system",
            recorded_at=at,
        )
    )
    return True


def set_priority(
    sessions,
    *,
    job_key: str,
    objectid: int,
    job_id: str,
    on: bool,
    reason: str | None,
    by: str,
    at: datetime,
) -> bool:
    """Flag or unflag one job. The current state is read inside the lock, so a repeated click or a
    concurrent edit appends nothing (returns False) instead of a duplicate or contradictory event."""
    with sessions.begin() as s:
        _lock(s)
        if _flagged(s, job_key) == on:
            return False
        s.add(
            PriorityEventRow(
                job_key=job_key,
                objectid=objectid,
                job_id=job_id,
                kind=PRIORITY_SET if on else PRIORITY_CLEAR,
                reason=clean_text(reason, 200),
                actor=by,
                source="manager",
                recorded_at=at.replace(microsecond=0),
            )
        )
    log.info("priority %s job=%s", "set" if on else "cleared", job_id)
    return True


def resolve_priority(sessions, jobs: list[tuple[str, int, str, str]], at: datetime) -> int:
    """Record that flagged jobs finished (job_key, objectid, job_id, why). Idempotent."""
    n = 0
    with sessions.begin() as s:
        _lock(s)
        for key, oid, jid, why in jobs:
            n += _end_priority(s, key, oid, jid, why, at.replace(microsecond=0))
    if n:
        log.info("priority resolved count=%s", n)
    return n


def add_forecast(sessions, **kw) -> None:
    with sessions.begin() as s:
        s.add(VendorForecastRow(**kw))
    log.info("vendor forecast recorded job=%s", kw.get("job_id"))


def add_note(sessions, **kw) -> None:
    with sessions.begin() as s:
        s.add(ItemNoteRow(**kw))
    log.info("note recorded job=%s", kw.get("job_id"))


def add_cover(sessions, **kw) -> None:
    with sessions.begin() as s:
        _lock(s)
        s.add(CoverageChangeRow(action="add", **kw))
    log.info("coverage added market=%s", kw.get("market"))


def end_cover(sessions, cover_id: int, by: str, at: datetime) -> bool:
    with sessions.begin() as s:
        # Serialize the check and append across workers so repeated concurrent POSTs stay idempotent.
        _lock(s)
        return append_cover_end(s, cover_id, by, at)


def append_cover_end(s: Session, cover_id: int, by: str, at: datetime) -> bool:
    """End cover inside the caller's workflow lock."""
    row = s.get(CoverageChangeRow, cover_id)
    if row is None or row.action != "add":
        return False
    already = s.scalar(
        select(func.count())
        .select_from(CoverageChangeRow)
        .where(CoverageChangeRow.action == "end", CoverageChangeRow.ends_change_id == cover_id)
    )
    if not already:
        s.add(
            CoverageChangeRow(
                action="end",
                market=row.market,
                engineer=row.engineer,
                ends_change_id=cover_id,
                changed_by=by,
                changed_at=at,
            )
        )
        log.info("coverage ended id=%s", cover_id)
    return True


def add_step(sessions, **kw) -> None:
    with sessions.begin() as s:
        s.add(EscalationStepRow(**kw))
    log.info("re-engineering step=%s escalation=%s", kw.get("step"), kw.get("escalation_id"))


def change_markets(sessions, base, changes: list[dict], by: str, at: datetime) -> None:
    """Record changes to markets and their people. The first change ever copies `base`
    (markets.yaml) in as `seed` rows, so from then on this table is the only source (M3)."""
    with sessions.begin() as s:
        _lock(s)
        append_market_changes(s, base, changes, by, at)


def append_market_changes(s: Session, base, changes: list[dict], by: str, at: datetime) -> None:
    """Save roster changes inside the caller's workflow lock."""
    seeded = s.scalar(select(func.count()).select_from(MarketChangeRow))
    if not seeded:
        for code, m in base.markets.items():
            s.add(
                MarketChangeRow(
                    kind="market",
                    market=code,
                    name=m.name,
                    region=m.region,
                    source="seed",
                    changed_by=by,
                    changed_at=at,
                )
            )
            for role, people in (("engineer", m.engineers), ("permitting", m.permitting)):
                for person in people:
                    s.add(
                        MarketChangeRow(
                            kind="link",
                            market=code,
                            person=person,
                            role=role,
                            source="seed",
                            changed_by=by,
                            changed_at=at,
                        )
                    )
    for ch in changes:
        s.add(MarketChangeRow(source="manager", changed_by=by, changed_at=at, **ch))
    log.info("markets changed count=%s", len(changes))


def add_assignment(sessions, **kw) -> None:
    with sessions.begin() as s:
        _lock(s)
        s.add(JobAssignmentRow(**kw))
    log.info("job reassigned job=%s role=%s", kw.get("job_id"), kw.get("role"))


# ---- saved views (preferences, not records) --------------------------------------------------

MAX_VIEWS = 20


def list_views(sessions, user_id: str) -> list[SavedViewRow]:
    with sessions() as s:
        return list(
            s.scalars(
                select(SavedViewRow)
                .where(SavedViewRow.user_id == user_id)
                .order_by(SavedViewRow.name)
            )
        )


def save_view(sessions, user_id: str, name: str, query: str, at: datetime) -> bool:
    """False when the person already has MAX_VIEWS. A view with the same name is replaced."""
    with sessions.begin() as s:
        mine = list(s.scalars(select(SavedViewRow).where(SavedViewRow.user_id == user_id)))
        same = [v for v in mine if v.name == name]
        if not same and len(mine) >= MAX_VIEWS:
            return False
        for v in same:
            s.delete(v)
        s.add(SavedViewRow(user_id=user_id, name=name, query=query, created_at=at))
    return True


def delete_view(sessions, user_id: str, view_id: int) -> bool:
    with sessions.begin() as s:
        v = s.get(SavedViewRow, view_id)
        if v is None or v.user_id != user_id:  # only your own
            return False
        s.delete(v)
    return True


# ---- what the performance page reads ---------------------------------------------------------


def status_changes_since(s: Session, since: date) -> list:
    """Engineering and permit status changes seen in exports on or after `since`."""
    from cadence.workflow.performance import Change

    q = select(
        EventRow.objectid,
        EventRow.field,
        EventRow.old_value,
        EventRow.new_value,
        EventRow.occurred_on,
    ).where(
        EventRow.kind == "STATUS_CHANGED",
        EventRow.field.in_(("status", "permit_status")),
        EventRow.occurred_on >= since,
    )
    return [Change(o, f, old, new, on) for o, f, old, new, on in s.execute(q).all()]


def snapshot_counts_since(s: Session, since: datetime) -> list[tuple]:
    """(export date, status, permit status, as-builts blank, rows) for each export since `since`."""
    from cadence.store.tables import ImportRow, SnapshotRecord

    blank = SnapshotRecord.as_builts_received.is_(None)
    q = (
        select(
            ImportRow.taken_at,
            SnapshotRecord.status,
            SnapshotRecord.permit_status,
            blank,
            func.count(),
        )
        .join(ImportRow, ImportRow.id == SnapshotRecord.import_id)
        .where(ImportRow.status == "ok", ImportRow.taken_at >= since)
        .group_by(
            ImportRow.id,
            ImportRow.taken_at,
            SnapshotRecord.status,
            SnapshotRecord.permit_status,
            blank,
        )
    )
    return [(t.date(), st, ps, bool(b), n) for t, st, ps, b, n in s.execute(q).all()]


# ---- construction ----------------------------------------------------------------------------


@dataclass
class NewConstruction:
    job_key: str
    objectid: int
    job_id: str
    market: str
    kind: str
    recorded_at: datetime
    actor: str
    request_id: str
    reason_category: str | None = None
    detail: str | None = None
    revision: str | None = None
    source: str | None = None
    owner: str | None = None
    reference: str | None = None  # hook: task 06's attachments link to the event id instead
    routing: str | None = None
    effective_at: datetime | None = None
    based_on_import_id: int | None = None
    via: str | None = None
    source_kind: str = "manual"


@dataclass
class ConstructionResult:
    event_id: int
    repeated: bool = False  # this request had already been saved; nothing was added


def _job_receipts(s: Session, job_key: str) -> list:
    """As-built receipts for one job, read inside the transaction (see workflow.construction)."""
    out = [
        (r.recorded_at, r.received_at.astimezone(BUSINESS_TZ).date())
        for r in s.scalars(
            select(DeliveryRow).where(DeliveryRow.job_key == job_key, DeliveryRow.kind == AS_BUILTS)
        )
    ]
    out += [
        (r.decided_at, (r.effective_at or r.decided_at).astimezone(BUSINESS_TZ).date())
        for r in s.scalars(
            select(DecisionRow).where(
                DecisionRow.job_key == job_key, DecisionRow.action == RECEIVE_AS_BUILTS
            )
        )
    ]
    return out


def record_construction(
    sessions: sessionmaker[Session],
    new: NewConstruction,
    seen_event_id: int | None,
    rules: ConstructionRules,
) -> ConstructionResult:
    """Append one construction step. Inside the lock it checks that nobody recorded a step on this job
    since the person looked (`seen_event_id`), that the step still fits the job's record, and that a
    repeat of the same request adds nothing. Raises Conflict, or ConstructionError with a message."""
    with sessions.begin() as s:
        _lock(s)
        again = s.scalar(
            select(ConstructionEventRow.id).where(ConstructionEventRow.request_id == new.request_id)
        )
        if again is not None:
            return ConstructionResult(again, repeated=True)
        rows = list(
            s.scalars(
                select(ConstructionEventRow)
                .where(ConstructionEventRow.job_key == new.job_key)
                .order_by(ConstructionEventRow.id)
            )
        )
        latest = rows[-1].id if rows else None
        if (latest or None) != (seen_event_id or None):
            raise Conflict(new.job_key)
        events = [_construction_event(r) for r in rows]
        rec = check_event(
            events,
            _job_receipts(s, new.job_key),
            rules,
            new.kind,
            reason_category=new.reason_category,
            routing=new.routing,
        )
        cycle = (rec.cycle if rec else 0) + (1 if new.kind == C_FIELD_CHANGE else 0)
        row = ConstructionEventRow(
            **{
                **new.__dict__,
                "recorded_at": new.recorded_at.replace(microsecond=0),
                "effective_at": new.effective_at.replace(microsecond=0)
                if new.effective_at
                else None,
            },
            cycle=cycle,
        )
        s.add(row)
        s.flush()
        event_id = row.id
    log.info("construction recorded id=%s job=%s kind=%s", event_id, new.job_id, new.kind)
    return ConstructionResult(event_id)
