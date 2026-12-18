"""Manager triage for deliveries that need a job or a disposition."""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select

from cadence.core.clock import BUSINESS_TZ
from cadence.core.jobid import parse_job_id
from cadence.core.models import ItemState, User
from cadence.store import management
from cadence.store import workflow as store
from cadence.store.tables import SnapshotRecord
from cadence.web.deps import AppContext, check_csrf, ctx, require_role
from cadence.web.queries import (
    DELIVERY_FROM,
    find_job_matches,
    page_number,
    paginate,
    responsible_engineer,
)
from cadence.web.rendering import render
from cadence.web.reporting import (
    choices,
    light_plan_csv,
    matches,
    report_params,
    wants_csv,
    wants_xlsx,
    xlsx_response,
)
from cadence.workflow.management import event_history, intake_market, latest_events
from cadence.workflow.model import DRAWINGS, SUBMIT_DRAWINGS, VIA_OUTSIDE

router = APIRouter(include_in_schema=False)
MANAGER = require_role("manager", "admin")


def case_status(event):
    if event is None or event.action == "reopen":
        return "open"
    return {
        "claim": "assigned",
        "clarify": "waiting",
        "duplicate": "resolved",
        "match": "resolved",
        "create": "resolved",
    }[event.action]


@router.get("/intake/cases")
def cases(request: Request, user: User = Depends(MANAGER), c: AppContext = Depends(ctx)):
    params = report_params(request, "q", "status", "owner", "market", "age", "reason")
    view = c.view()
    current = latest_events(view.records, "intake")
    rows = []
    for case in reversed(view.records.intake_cases):
        event = current.get(str(case.id))
        status = case_status(event)
        context = event.context if event else {}
        owner = context.get("owner")
        job = view.by_key.get(context.get("job"))
        market = job.market if job else intake_market(case.job_text)
        age = (c.clock.today() - case.received_at.astimezone(BUSINESS_TZ).date()).days
        if params.get("status") == "mine" and owner != user.id:
            continue
        if params.get("status") not in (None, "all", "mine", status):
            continue
        if not params.get("status") and status == "resolved":
            continue
        if params.get("owner", owner) != owner or params.get("market", market) != market:
            continue
        if params.get("reason", case.reason) != case.reason:
            continue
        if params.get("age", "").isdigit() and age < int(params["age"]):
            continue
        if matches(params.get("q"), case.job_text, case.reference, case.vendor, case.reason):
            rows.append((case, status, owner, job, age))
    if wants_csv(request):
        keys = {job.job_key for _, _, _, job, _ in rows if job}
        return light_plan_csv(
            (view.effective[key] for key in sorted(keys)), c.clock.now(), layout=c.cfg.layout
        )
    if wants_xlsx(request):
        return xlsx_response(
            "lp-flow-intake-cases.xlsx",
            (
                "Case",
                "Entered job",
                "Revision",
                "Arrived",
                "Reason",
                "Status",
                "Owner",
                "Job",
                "Age",
            ),
            (
                (
                    case.id,
                    case.job_text,
                    case.reference,
                    case.received_at.isoformat(),
                    case.reason,
                    status,
                    owner,
                    job.job_key if job else None,
                    age,
                )
                for case, status, owner, job, age in rows
            ),
        )
    selected, page, pages = paginate(rows, page_number(request.query_params.get("page")))
    return render(
        request,
        "intake_cases.html",
        dict(
            rows=selected,
            page=page,
            pages=pages,
            params=params,
            total=len(rows),
            names={u.id: u.name for u in c.cfg.users.users.values()},
            job_count=len({job.objectid for _, _, _, job, _ in rows if job}),
            fields=[
                ("q", "Search job or reference", None),
                (
                    "status",
                    "Status",
                    [
                        (s, label)
                        for s, label in (
                            ("all", "All including resolved"),
                            ("open", "Open"),
                            ("assigned", "Assigned"),
                            ("mine", "Assigned to me"),
                            ("waiting", "Waiting for information"),
                            ("resolved", "Resolved"),
                        )
                    ],
                ),
                (
                    "owner",
                    "Owner",
                    [
                        (u.id, u.name)
                        for u in c.cfg.users.users.values()
                        if u.has_role("manager", "admin")
                    ],
                ),
                ("market", "Market", choices(c.cfg.markets.markets)),
                ("reason", "Reason", choices(case.reason for case in view.records.intake_cases)),
                ("age", "At least this many days old", None),
            ],
        ),
    )


def _case(view, case_id):
    case = next((case for case in view.records.intake_cases if case.id == case_id), None)
    if case is None:
        raise HTTPException(404)
    return case


def _can_create(c):
    return c.view().workflow_owned and (
        c.settings.env == "test"
        or c.settings.auth_mode == "demo"
        or c.settings.config_dir.parent.name == "pilot"
    )


@router.get("/intake/cases/{case_id}")
def case_page(
    case_id: int, request: Request, user: User = Depends(MANAGER), c: AppContext = Depends(ctx)
):
    view = c.view()
    case = _case(view, case_id)
    history = event_history(view.records, "intake", str(case_id))
    latest = history[-1] if history else None
    params = report_params(request, "q", "job_id", "objectid")
    candidates = find_job_matches(user, view, c.cfg, params.get("q", case.job_text))
    proposal = None
    if "job_id" in params and params.get("objectid", "").isdigit() and _can_create(c):
        proposal = _proposed(params["job_id"], int(params["objectid"]), case, c)
    return render(
        request,
        "intake_case.html",
        dict(
            case=case,
            status=case_status(latest),
            history=list(reversed(history)),
            version=latest.id if latest else 0,
            request_id=uuid.uuid4().hex,
            candidates=candidates,
            revisions={
                job.job_key: view.effective[job.job_key].engineering_version for job in candidates
            },
            params=params,
            allow_create=_can_create(c),
            proposal=proposal,
        ),
    )


def _proposed(job_id, objectid, case, c):
    parsed = parse_job_id(job_id.upper())
    if not parsed or parsed.market not in c.cfg.markets.markets or not 0 < objectid < 2**63:
        raise HTTPException(
            400, "Enter a valid job ID in a configured market and a positive object ID."
        )
    return ItemState(
        job_key=str(parsed),
        job_id=str(parsed),
        objectid=objectid,
        market=parsed.market,
        project=parsed.project,
        segment=parsed.segment,
        section=parsed.section,
        permit_letter=parsed.letter,
        related_section=parsed.related_section,
        vendor=case.vendor,
        status="Engineering in Progress",
        permit_status="Not Started",
        first_seen_in_state=case.received_at.astimezone(BUSINESS_TZ).date(),
    )


def _apply_delivery(session, view, case, record, user, now, request_id, reviewer):
    assigned = max(
        (a.id for a in view.records.assignments if a.job_key == record.job_key), default=0
    )
    seen = max((d.id for d in view.decisions.get(record.job_key, [])), default=None)
    if record.status not in DELIVERY_FROM or record.permit_status in (
        "On Hold",
        "Canceled",
        "Closed",
    ):
        raise HTTPException(
            409, "Review the job's current hold or closeout before applying this delivery."
        )
    decision = store.NewDecision(
        record.job_key,
        record.objectid,
        record.job_id,
        record.market,
        SUBMIT_DRAWINGS,
        None,
        case.note,
        None,
        record.status,
        record.permit_status,
        view.import_id,
        user.id,
        now,
        effective_at=case.received_at,
        reference=case.reference,
        via=VIA_OUTSIDE,
    )
    delivery = store.NewDelivery(
        job_key=record.job_key,
        objectid=record.objectid,
        job_id=record.job_id,
        kind=DRAWINGS,
        vendor=case.vendor or record.vendor,
        reference=case.reference,
        received_at=case.received_at,
        recorded_at=now,
        recorded_by=user.id,
        note=case.note,
        request_id=request_id,
        flags=() if reviewer else ("no_reviewer",),
        source=case.source,
    )
    return store.append_delivery(session, delivery, decision, seen, assigned)


@router.post("/intake/cases/{case_id}")
def resolve_case(
    case_id: int,
    request: Request,
    action: str = Form(...),
    version: int = Form(...),
    request_id: str = Form(...),
    reason: str = Form(""),
    job: str = Form(""),
    job_id: str = Form(""),
    objectid: int | None = Form(None),
    next_check: date | None = Form(None),
    csrf: str = Form(""),
    user: User = Depends(MANAGER),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    reason = store.clean_text(reason)
    if action not in ("claim", "clarify", "duplicate", "match", "create", "reopen"):
        raise HTTPException(400)
    if not request_id.isalnum() or len(request_id) > 64:
        raise HTTPException(400, "Reload the case before saving.")
    if action != "claim" and not reason:
        raise HTTPException(400, "Enter a reason for this action.")
    if action == "clarify" and (next_check is None or next_check < c.clock.today()):
        raise HTTPException(400, "Choose a next check date of today or later.")
    if action == "create" and not _can_create(c):
        raise HTTPException(403, "New job creation is available in the synthetic pilot.")
    subject = str(case_id)
    now = c.clock.now()
    target = f"/intake/cases/{case_id}"
    try:
        with c.sessions.begin() as session:
            store._lock(session)
            if management.repeated(session, request_id, "intake", subject):
                return RedirectResponse(target, status_code=303)
            management.expect(session, "intake", subject, version)
            view = c.reader.transaction_view(session)
            case = _case(view, case_id)
            state = case_status(latest_events(view.records, "intake").get(subject))
            if (state == "resolved") != (action == "reopen"):
                raise store.Conflict(subject)
            context = {
                "owner": user.id,
                "reason": reason,
                "next_check": next_check.isoformat() if next_check else None,
            }
            if action in ("match", "create"):
                if not view.workflow_owned or view.import_id is None:
                    raise HTTPException(
                        409, "A one-time opening import is required before applying a delivery."
                    )
                if action == "create":
                    if objectid is None:
                        raise HTTPException(400, "Enter the source object ID.")
                    record = _proposed(job_id, objectid, case, c)
                    exists = session.scalar(
                        select(func.count())
                        .select_from(SnapshotRecord)
                        .where(
                            SnapshotRecord.import_id == view.import_id,
                            (SnapshotRecord.objectid == record.objectid)
                            | (SnapshotRecord.job_id == record.job_id),
                        )
                    )
                    if exists or any(
                        w.job_id == record.job_id or w.objectid == record.objectid
                        for w in view.work_items
                    ):
                        raise HTTPException(
                            409, "That job ID or object ID already exists. Review the matching job."
                        )
                    management.append(
                        session,
                        "local_job",
                        record.job_key,
                        "create",
                        {"record": record.model_dump(mode="json")},
                        user.id,
                        now,
                        uuid.uuid4().hex,
                    )
                    reviewer = c.cfg.markets.engineers_for(record.market)
                else:
                    record = view.effective.get(job)
                    if record is None or job not in view.by_key:
                        raise HTTPException(
                            400, "Select an exact job before matching the delivery."
                        )
                    reviewer = responsible_engineer(view.by_key[job])
                result = _apply_delivery(
                    session, view, case, record, user, now, request_id, reviewer
                )
                context.update(
                    job=record.job_key, delivery_id=result.delivery_id, outcome=result.outcome
                )
            management.append(session, "intake", subject, action, context, user.id, now, request_id)
    except store.Conflict as exc:
        raise HTTPException(
            409, "This case or job changed. Review it before trying again."
        ) from exc
    return RedirectResponse(target, status_code=303)
