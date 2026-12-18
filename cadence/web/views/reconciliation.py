"""Review source-field differences and the activity behind them."""

from __future__ import annotations

import uuid
from collections import Counter
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from cadence.core.clock import BUSINESS_TZ
from cadence.core.models import User
from cadence.format import pluralise
from cadence.normalize.normalizer import to_light_plan_row
from cadence.rules.workitems import can_view_item
from cadence.store import management
from cadence.store import workflow as store
from cadence.store.tables import JobFileRow
from cadence.web.deps import AppContext, check_csrf, ctx, current_user
from cadence.web.queries import markets_of, page_number, paginate, workflow_detail
from cadence.web.rendering import render
from cadence.web.reporting import (
    choices,
    light_plan_csv,
    matches,
    report_params,
    wants_csv,
    wants_xlsx,
    xlsx_sections,
)
from cadence.workflow.logic import decision_result
from cadence.workflow.management import (
    event_history,
    latest_events,
    pending_corrections,
    source_version,
    verification_status,
    voided_decisions,
)
from cadence.workflow.model import ACTION_PAST

router = APIRouter(include_in_schema=False)

VERIFICATION_STATES = (
    "Awaiting manual entry",
    "Reported applied",
    "Needs review",
    "Superseded",
)
LEDGER_STATE = {"confirm": "Reported applied", "review": "Needs review", "revoke": "Revoked"}
AUDIT_COLUMNS = (
    "Job",
    "Event",
    "Actor",
    "Time (Eastern)",
    "Field",
    "Prior value",
    "New value",
    "Reason",
    "Version",
    "Reference",
)


def differences(before, after):
    return [
        (key, before.get(key), value) for key, value in after.items() if before.get(key) != value
    ]


def source_changes(view, job):
    baseline = view.items[job.job_key]
    item = baseline
    events = []
    voided = voided_decisions(view.records)
    for decision in view.decisions.get(job.job_key, []):
        if decision.objectid != job.objectid or decision.id in voided:
            continue
        if (item.status, item.permit_status) != (
            decision.based_on_status,
            decision.based_on_permit_status,
        ):
            continue
        result = decision_result(
            item, decision.action, decision.effective_day, workflow_owned=view.workflow_owned
        )
        for field, old, new in differences(to_light_plan_row(item), to_light_plan_row(result)):
            events.append((field, old, new, decision))
        item = result
    opening = to_light_plan_row(baseline)
    effective = to_light_plan_row(view.effective[job.job_key])
    return opening, effective, events


def _recorded_banner(request: Request) -> str:
    """The line shown once after a verification is saved (the redirect carries action and count)."""
    action = request.query_params.get("recorded", "")
    try:
        n = int(request.query_params.get("count", "0"))
    except ValueError:
        return ""
    if n < 1 or action not in ("confirm", "review", "revoke"):
        return ""
    return {
        "confirm": f"Recorded: {pluralise(n, 'job')} reported applied.",
        "review": f"Recorded: review requested for {pluralise(n, 'job')}.",
        "revoke": f"Recorded: {pluralise(n, 'confirmation')} revoked.",
    }[action]


@router.get("/reconciliation")
def changes_page(
    request: Request,
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    params = report_params(request, "job", "market", "q", "status")
    view = c.view()
    market_map = markets_of(view, c.cfg)
    specific = params.get("job")
    if not specific and not user.sees_everything:
        raise HTTPException(403, "Open Changes from a job you can view.")
    jobs = [w for w in view.work_items if can_view_item(user, w, market_map)]
    if specific and not any(w.job_key == specific for w in jobs):
        raise HTTPException(404)
    data = []
    ledger = latest_events(view.records, "reconcile")
    local_jobs = latest_events(view.records, "local_job")
    followups = latest_events(view.records, "followup")
    for job in jobs:
        if specific and job.job_key != specific:
            continue
        if params.get("market", job.market) != job.market or not matches(
            params.get("q"), job.job_id, job.project_title, job.vendor
        ):
            continue
        opening, effective, events = source_changes(view, job)
        fields = differences(opening, effective)
        history = event_history(view.records, "reconcile", job.job_key)
        confirmations = [
            e for e in history if e.action == "confirm" and e.context["objectid"] == job.objectid
        ]
        confirmed = confirmations[-1].context["values"] if confirmations else None
        since_confirmation = differences(confirmed, effective) if confirmed else []
        corrections = event_history(view.records, "correction", job.job_key)
        pending = pending_corrections(corrections)
        if not specific and not (
            fields or events or corrections or job.job_key in ledger or job.job_key in local_jobs
        ):
            continue
        version, status = verification_status(
            view,
            job,
            ledger.get(job.job_key),
            has_changes=bool(fields),
            is_local=job.job_key in local_jobs,
        )
        if pending:
            status = "Needs review"
        # A confirmation for an older version stays on record as Superseded once the job changed
        # again; the new version is Awaiting manual entry.
        newest = ledger.get(job.job_key)
        superseded = (
            newest
            if newest
            and newest.action == "confirm"
            and newest.context["objectid"] == job.objectid
            and newest.context["version"] != version
            else None
        )
        latest = {field: (old, decision) for field, old, _, decision in events}
        data.append(
            {
                "job": job,
                "opening": opening,
                "effective": effective,
                "fields": [
                    (field, old, latest.get(field, (old, None))[0], value)
                    for field, old, value in fields
                ],
                "events": events,
                "version": version,
                "status": status,
                "superseded": superseded,
                "ledger": history,
                "corrections": corrections,
                "pending": pending,
                "since_confirmation": since_confirmation,
                "construction": view.construction.get(job.job_key),
                "blockers": [
                    e
                    for e in followups.values()
                    if specific
                    and user.has_role("engineer", "manager", "admin")
                    and e.context["job"] == job.job_key
                    and e.context["objectid"] == job.objectid
                    and e.context["state"] != "closed"
                ],
            }
        )
    state_counts = Counter(d["status"] for d in data)
    state_counts["Superseded"] = sum(1 for d in data if d["superseded"])
    wanted = params.get("status")
    if wanted:
        data = [
            d
            for d in data
            if (d["superseded"] is not None if wanted == "Superseded" else d["status"] == wanted)
        ]
    if wants_csv(request):
        return light_plan_csv(
            (view.effective[d["job"].job_key] for d in data), c.clock.now(), layout=c.cfg.layout
        )
    if request.query_params.get("format") == "json":
        from cadence.web.reporting import light_plan_response

        return light_plan_response(
            (view.effective[d["job"].job_key] for d in data), c.clock.now(), layout=c.cfg.layout
        )
    if wants_xlsx(request):
        if request.query_params.get("report") == "audit":
            return audit_workbook(data, view, c)
        return change_workbook(data, view, user, c)
    rows, page, pages = paginate(data, page_number(request.query_params.get("page")))
    return render(
        request,
        "reconciliation.html",
        {
            "rows": rows,
            "total": len(data),
            "page": page,
            "pages": pages,
            "params": params,
            "specific": specific,
            "markets": choices(w.market for w in jobs),
            "names": {u.id: u.name for u in c.cfg.users.users.values()},
            "download_json": "/reconciliation?" + urlencode(params | {"format": "json"}),
            "workflow_owned": view.workflow_owned,
            "state_counts": [(name, state_counts.get(name, 0)) for name in VERIFICATION_STATES],
            "audit_url": "/reconciliation?"
            + urlencode(params | {"format": "xlsx", "report": "audit"}),
            "request_id": uuid.uuid4().hex,
            "decisions": view.decisions.get(specific, []),
            "recorded": _recorded_banner(request),
        },
    )


def change_workbook(data, view, user, c):
    fields, activity, audit = [], [], []
    totals: Counter[str] = Counter()
    reviewed_jobs = set()
    for row in data:
        job = row["job"]
        for field, opening, previous, current in row["fields"]:
            fields.append(
                (job.job_key, field, opening, previous, current, job.waiting_on or job.court)
            )
        details = workflow_detail(user, view, c.cfg, job, view.effective[job.job_key])
        for event in details["timeline"]:
            activity.append(
                (
                    job.job_key,
                    event["at"].astimezone(BUSINESS_TZ).isoformat(),
                    event["what"],
                    event["by"],
                    event.get("detail"),
                )
            )
        for decision in details["decision_history"]:
            if decision.action in ("approve", "send_back") and decision.id not in voided_decisions(
                view.records
            ):
                totals[decision.action] += 1
                reviewed_jobs.add(job.objectid)
        for event in row["ledger"] + row["corrections"]:
            audit.append(
                (
                    job.job_key,
                    event.recorded_at.astimezone(BUSINESS_TZ).isoformat(),
                    event.actor,
                    event.action,
                    event.context.get("reason"),
                    event.context.get("version"),
                    event.context.get("decision"),
                    event.context.get("reference"),
                )
            )
    return xlsx_sections(
        "lp-flow-changes.xlsx",
        ("Changed fields", ("Job", "Field", "Opening", "Previous", "Current", "With"), fields),
        ("Activity", ("Job", "Time (Eastern)", "Event", "Actor", "Details"), activity),
        (
            "Manual verification",
            (
                "Job",
                "Time (Eastern)",
                "Actor",
                "Action",
                "Reason",
                "Version",
                "Decision",
                "Reference",
            ),
            audit,
        ),
        (
            "Verification states",
            ("Job", "State", "Superseded confirmation", "Version"),
            [
                (
                    row["job"].job_key,
                    row["status"],
                    "Yes" if row["superseded"] else "No",
                    row["version"],
                )
                for row in data
            ],
        ),
        (
            "Review totals",
            ("Measure", "Count"),
            (
                ("Approved", totals["approve"]),
                ("Sent back", totals["send_back"]),
                ("Distinct jobs", len(reviewed_jobs)),
            ),
        ),
    )


def audit_workbook(data, view, c):
    """Every recorded event behind the filtered jobs: decisions (one row per Light Plan field they
    changed), manual verification and corrections. Read-only; no file storage paths."""
    names = {u.id: u.name for u in c.cfg.users.users.values()}
    voided = voided_decisions(view.records)
    out = []
    for row in data:
        job = row["job"]
        rows = []
        fields_by_decision: dict[int, list] = {}
        for field, old, new, decision in row["events"]:
            fields_by_decision.setdefault(decision.id, []).append((field, old, new))
        for d in view.decisions.get(job.job_key, []):
            if d.objectid != job.objectid:
                continue
            what = ACTION_PAST.get(d.action, d.action) + (" (corrected)" if d.id in voided else "")
            reason = ". ".join(x for x in (d.reason_code, d.reason_text) if x) or None
            changes = fields_by_decision.get(d.id) or [(None, None, None)]
            for field, old, new in changes:
                rows.append(
                    (
                        d.decided_at,
                        (
                            job.job_key,
                            what,
                            names.get(d.decided_by, d.decided_by),
                            d.decided_at.astimezone(BUSINESS_TZ).isoformat(),
                            field,
                            old,
                            new,
                            reason,
                            f"Decision {d.id}",
                            d.reference,
                        ),
                    )
                )
        state = "Awaiting manual entry"
        for event in row["ledger"]:
            new_state = LEDGER_STATE.get(event.action, event.action)
            rows.append(
                (
                    event.recorded_at,
                    (
                        job.job_key,
                        f"Verification: {event.action}",
                        names.get(event.actor, event.actor),
                        event.recorded_at.astimezone(BUSINESS_TZ).isoformat(),
                        "Verification state",
                        state,
                        new_state,
                        event.context.get("reason"),
                        event.context.get("version"),
                        event.context.get("reference"),
                    ),
                )
            )
            state = new_state
        for event in row["corrections"]:
            rows.append(
                (
                    event.recorded_at,
                    (
                        job.job_key,
                        f"Correction: {event.action}",
                        names.get(event.actor, event.actor),
                        event.recorded_at.astimezone(BUSINESS_TZ).isoformat(),
                        "Correction",
                        None,
                        event.action,
                        event.context.get("reason"),
                        None,
                        f"Decision {event.context.get('decision')}",
                    ),
                )
            )
        out.extend(values for _, values in sorted(rows, key=lambda r: r[0]))
    return xlsx_sections("lp-flow-audit-history.xlsx", ("Audit history", AUDIT_COLUMNS, out))


@router.post("/reconciliation/verification")
def verify_changes(
    request: Request,
    action: str = Form(...),
    selections: list[str] = Form(default=[]),
    request_id: str = Form(...),
    reason: str = Form(""),
    reference: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    if not user.has_role("engineer", "manager", "admin") or (
        action != "review" and not user.sees_everything
    ):
        raise HTTPException(403)
    if action not in ("confirm", "review", "revoke") or not 1 <= len(selections) <= 50:
        raise HTTPException(400, "Select between one and 50 jobs and choose a verification action.")
    if not request_id.isalnum() or len(request_id) > 48:
        raise HTTPException(400, "Reload the report before submitting.")
    reason = store.clean_text(reason)
    if action != "confirm" and not reason:
        raise HTTPException(400, "Enter the reason for review or revocation.")
    keys = dict(selection.rsplit("|", 1) for selection in selections if "|" in selection)
    if not keys:
        raise HTTPException(400, "Select a job.")
    try:
        with c.sessions.begin() as s:
            store._lock(s)
            if management.repeated(s, request_id, "verification_batch", request_id):
                return RedirectResponse(
                    "/reconciliation?" + urlencode({"job": next(iter(keys))}), status_code=303
                )
            view = c.reader.transaction_view(s)
            if not view.workflow_owned:
                raise HTTPException(
                    409, "Manual verification is available in the one-time import workflow."
                )
            journal = latest_events(view.records, "reconcile")
            jobs = view.by_key
            market_map = markets_of(view, c.cfg)
            for key, version in keys.items():
                job = jobs.get(key)
                if not job or not can_view_item(user, job, market_map):
                    raise HTTPException(404)
                current = source_version(view, view.effective[key])
                if current != version:
                    raise HTTPException(
                        409,
                        f"{job.job_key} changed after you opened this report. Reload it before confirming.",
                    )
                previous = journal.get(key)
                if action == "revoke" and not (
                    previous
                    and previous.action == "confirm"
                    and previous.context["version"] == version
                ):
                    raise HTTPException(
                        409, "Only the current reported confirmation can be revoked."
                    )
                if (
                    action == "confirm"
                    and previous
                    and previous.action == "confirm"
                    and previous.context["version"] == version
                ):
                    continue
                management.append(
                    s,
                    "reconcile",
                    key,
                    action,
                    dict(
                        objectid=job.objectid,
                        version=current,
                        values=to_light_plan_row(view.effective[key]),
                        reference=store.clean_text(reference),
                        reason=reason,
                    ),
                    user.id,
                    c.clock.now(),
                    uuid.uuid4().hex,
                )
            management.append(
                s,
                "verification_batch",
                request_id,
                action,
                {"jobs": list(keys)},
                user.id,
                c.clock.now(),
                request_id,
            )
    except store.Conflict as exc:
        raise HTTPException(409, "This request changed. Review the current report.") from exc
    done = {"recorded": action, "count": len(keys)}
    return RedirectResponse(
        "/reconciliation?"
        + urlencode(({"job": next(iter(keys))} if len(keys) == 1 else {}) | done),
        status_code=303,
    )


@router.post("/reconciliation/correction")
def correction(
    request: Request,
    job_key: str = Form(...),
    decision_id: int = Form(...),
    request_id: str = Form(...),
    reason: str = Form(...),
    action: str = Form("request"),
    csrf: str = Form(""),
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    if not user.has_role("engineer", "manager", "admin"):
        raise HTTPException(403)
    if action not in ("request", "resolve") or (action == "resolve" and not user.sees_everything):
        raise HTTPException(403)
    if not (reason := store.clean_text(reason)) or not request_id.isalnum() or len(request_id) > 64:
        raise HTTPException(400, "Identify the decision and give the correction reason.")
    destination = "/reconciliation?" + urlencode({"job": job_key})
    with c.sessions.begin() as s:
        store._lock(s)
        if management.repeated(s, request_id, "correction", job_key):
            return RedirectResponse(destination, status_code=303)
        view = c.reader.transaction_view(s)
        job = view.by_key.get(job_key)
        if (
            not view.workflow_owned
            or not job
            or not can_view_item(user, job, markets_of(view, c.cfg))
        ):
            raise HTTPException(404)
        history = view.decisions.get(job_key, [])
        decision = next(
            (item for item in history if item.id == decision_id and item.objectid == job.objectid),
            None,
        )
        if not decision:
            raise HTTPException(400, "Choose a decision from this job.")
        if decision_id in voided_decisions(view.records):
            raise HTTPException(409, "That decision has already been corrected.")
        if action == "resolve":
            outstanding = [
                e
                for e in event_history(view.records, "correction", job_key)
                if e.context["decision"] == decision_id
            ]
            if not outstanding or outstanding[-1].action != "review":
                raise HTTPException(409, "That decision has no outstanding correction request.")
            management.append(
                s,
                "correction",
                job_key,
                "resolve",
                dict(decision=decision_id, reason=reason),
                user.id,
                c.clock.now(),
                request_id,
            )
            return RedirectResponse(destination, status_code=303)
        attached = s.scalar(
            select(JobFileRow.id).where(JobFileRow.decision_id == decision_id).limit(1)
        )
        dependencies = []
        if history[-1].id != decision_id:
            dependencies.append("Later decisions")
        if attached or any(d.decision_id == decision_id for d in view.records.deliveries):
            dependencies.append("Files or a delivery")
        if any(
            event.recorded_at >= decision.decided_at
            for event in event_history(view.records, "reconcile", job_key)
        ):
            dependencies.append("Manual verification")
        if any(
            event.job_key == job_key and event.recorded_at >= decision.decided_at
            for event in view.records.construction_events
        ):
            dependencies.append("Construction activity")
        safe = (
            user.sees_everything
            and not dependencies
            and decision.action in ("approve", "send_back")
        )
        management.append(
            s,
            "correction",
            job_key,
            "void" if safe else "review",
            dict(decision=decision_id, reason=reason, dependencies=dependencies),
            user.id,
            c.clock.now(),
            request_id,
        )
    return RedirectResponse(destination, status_code=303)
