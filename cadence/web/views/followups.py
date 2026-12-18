"""Manager follow-ups with separate workflow deadlines, promises and reminders."""

from __future__ import annotations

import uuid
from collections import Counter
from datetime import date
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse

from cadence.core.models import User
from cadence.format import fmt_due
from cadence.rules.workitems import can_view_item
from cadence.store import management
from cadence.store import workflow as store
from cadence.web.deps import AccessDenied, AppContext, check_csrf, ctx, current_user, require_role
from cadence.web.queries import markets_of, page_number, paginate, responsible_engineer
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
from cadence.workflow.management import event_history, latest_events

router = APIRouter(include_in_schema=False)
FOLLOWUP_READER = require_role("engineer", "manager", "admin")
KINDS = {
    "flag": "Issue flagged by an engineer",
    "return": "Vendor return",
    "permit": "Permit response",
    "field": "Field or closeout issue",
    "other": "Other blocker",
}
STATES = {"open": "Waiting for reply", "escalated": "Escalated", "closed": "Resolved"}


def _can_view(user, view, cfg, job):
    return job is not None and can_view_item(user, job, markets_of(view, cfg))


def _owners(c):
    return sorted(
        (u for u in c.cfg.users.users.values() if u.has_role("engineer", "manager", "admin")),
        key=lambda user: user.name,
    )


@router.get("/follow-ups")
def followups(
    request: Request,
    user: User = Depends(FOLLOWUP_READER),
    c: AppContext = Depends(ctx),
):
    view = c.view()
    jobs = view.by_key
    today = c.clock.today().isoformat()
    params = report_params(request, "q", "job", "market", "status", "owner", "preview")
    selected = jobs.get(params.get("job"))
    if "job" in params and not _can_view(user, view, c.cfg, selected):
        raise HTTPException(404)
    rows = []
    for event in reversed(list(latest_events(view.records, "followup").values())):
        data = event.context
        job = jobs.get(data["job"])
        if not _can_view(user, view, c.cfg, job) or job.objectid != data["objectid"]:
            continue
        if selected and job.job_key != selected.job_key:
            continue
        if (
            params.get("market", job.market) != job.market
            or params.get("owner", data["owner"]) != data["owner"]
        ):
            continue
        state = data["state"]
        due = data.get("next_check")
        when = "overdue" if due and due < today else "today" if due == today else "scheduled"
        if params.get("status") not in (None, "all", state, when if state != "closed" else None):
            continue
        if not params.get("status") and state == "closed":
            continue
        if matches(
            params.get("q"), job.job_key, data["party"], data["outcome"], data.get("revision")
        ):
            rows.append(dict(event=event, job=job, data=data, when=when))
    if wants_csv(request):
        keys = {row["job"].job_key for row in rows}
        return light_plan_csv(
            (view.effective[key] for key in sorted(keys)), c.clock.now(), layout=c.cfg.layout
        )
    if wants_xlsx(request):
        return xlsx_response(
            "lp-flow-follow-ups.xlsx",
            (
                "Job",
                "Type",
                "Owner",
                "Outside party",
                "Action",
                "Workflow due",
                "Promise",
                "Next check",
                "Status",
                "Missed promises",
            ),
            (
                (
                    r["job"].job_key,
                    KINDS[r["data"]["kind"]],
                    r["data"]["owner"],
                    r["data"]["party"],
                    r["data"]["outcome"],
                    fmt_due(r["job"]),
                    r["data"].get("promise"),
                    r["data"].get("next_check"),
                    STATES[r["data"]["state"]],
                    ", ".join(r["data"]["misses"]),
                )
                for r in rows
            ),
        )
    subset, page, pages = paginate(rows, page_number(request.query_params.get("page")))
    totals = Counter(row["data"]["state"] for row in rows)
    names = {u.id: u.name for u in _owners(c)}
    waiting = Counter()
    if user.sees_everything:
        for job in jobs.values():
            if (not selected or job.job_key == selected.job_key) and params.get(
                "market", job.market
            ) == job.market:
                if job.is_stale and job.court in ("engineer", "vendor", "permitting", "authority"):
                    waiting[job.court] += 1
                if job.court == "on_hold":
                    waiting["held"] += 1
    return render(
        request,
        "followups.html",
        dict(
            rows=subset,
            page=page,
            pages=pages,
            params=params,
            selected=selected,
            kinds=KINDS,
            states=STATES,
            totals=totals,
            waiting=waiting,
            names=names,
            request_id=uuid.uuid4().hex,
            owners=_owners(c),
            preview=params.get("preview") == "1",
            today=today,
            fields=[
                ("q", "Find follow-ups", None),
                (
                    "market",
                    "Market",
                    choices(w.market for w in jobs.values() if _can_view(user, view, c.cfg, w)),
                ),
                ("owner", "Owner", [(u.id, u.name) for u in _owners(c)]),
                (
                    "status",
                    "Status",
                    [
                        *STATES.items(),
                        ("today", "Due today"),
                        ("overdue", "Overdue"),
                        ("all", "All including resolved"),
                    ],
                ),
            ],
        ),
    )


@router.post("/follow-ups")
def change(
    request: Request,
    job_key: str = Form(...),
    action: str = Form(...),
    request_id: str = Form(...),
    subject: str = Form(""),
    version: int = Form(0),
    owner: str = Form(""),
    kind: str = Form("other"),
    party: str = Form(""),
    outcome: str = Form(""),
    note: str = Form(""),
    revision: str = Form(""),
    promise: date | None = Form(None),
    next_check: date | None = Form(None),
    csrf: str = Form(""),
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    if not request_id.isalnum() or len(request_id) > 64:
        raise HTTPException(400, "Reload the follow-up before saving.")
    manager = user.has_role("manager", "admin")
    if not manager and (action != "create" or not user.has_role("engineer")):
        raise HTTPException(403)
    destination = "/follow-ups?" + urlencode({"job": job_key, "status": "all"})
    subject = subject or request_id
    now = c.clock.now()
    today = c.clock.today().isoformat()
    note = store.clean_text(note)
    try:
        with c.sessions.begin() as session:
            store._lock(session)
            if management.repeated(session, request_id, "followup", subject):
                return RedirectResponse(destination, status_code=303)
            management.expect(session, "followup", subject, version)
            view = c.reader.transaction_view(session)
            job = view.by_key.get(job_key)
            if not _can_view(user, view, c.cfg, job):
                raise HTTPException(404)
            current = latest_events(view.records, "followup").get(subject)
            if action == "create" and current is None:
                if not manager and user.id != responsible_engineer(job):
                    raise HTTPException(403, "Only the assigned engineer can flag this job.")
                owner = owner if manager else user.id
                if kind == "flag":
                    raise HTTPException(400, "Use Flag an issue on the job page for this.")
                if (
                    kind not in KINDS
                    or not (outcome := store.clean_text(outcome))
                    or not next_check
                ):
                    raise HTTPException(400, "Enter the requested outcome and next check date.")
                data = dict(
                    job=job_key,
                    objectid=job.objectid,
                    kind=kind,
                    party=store.clean_text(party),
                    owner=owner,
                    outcome=outcome,
                    revision=store.clean_text(revision, 120),
                    promise=promise and promise.isoformat(),
                    next_check=next_check.isoformat(),
                    state="open",
                    misses=[],
                    note=note,
                )
            elif (
                current
                and current.context["job"] == job_key
                and current.context["objectid"] == job.objectid
            ):
                data = current.context.copy()
                if not note:
                    raise HTTPException(400, "Enter a note explaining the update.")
                data.update(note=note)
                if (data["state"] == "closed") != (action == "reopen"):
                    raise store.Conflict(subject)
                if data.get("promise") and data["promise"] < today:
                    data["misses"] = list(dict.fromkeys([*data["misses"], data["promise"]]))
                if action in ("response", "resolve"):
                    data["state"] = "closed" if action == "resolve" else data["state"]
                elif action in ("escalate", "reopen"):
                    data["state"] = "escalated" if action == "escalate" else "open"
                elif action == "transfer":
                    data["owner"] = owner
                elif action == "promise" and promise:
                    data["promise"] = promise.isoformat()
                elif action == "snooze" and next_check and next_check >= c.clock.today():
                    data["next_check"] = next_check.isoformat()
                else:
                    raise HTTPException(
                        400, "Choose a valid action and provide its date where needed."
                    )
            else:
                raise store.Conflict(subject)
            if action in ("create", "transfer") and data["owner"] not in {u.id for u in _owners(c)}:
                raise HTTPException(400, "Choose an active internal owner.")
            management.append(session, "followup", subject, action, data, user.id, now, request_id)
    except store.Conflict as exc:
        raise HTTPException(409, "This follow-up changed. Review the latest version.") from exc
    return RedirectResponse(destination, status_code=303)


@router.get("/follow-ups/{subject}")
def history(
    subject: str,
    request: Request,
    user: User = Depends(FOLLOWUP_READER),
    c: AppContext = Depends(ctx),
):
    view = c.view()
    history = event_history(view.records, "followup", subject)
    if not history:
        raise HTTPException(404)
    job = view.by_key.get(history[-1].context["job"])
    if not _can_view(user, view, c.cfg, job) or history[-1].context["objectid"] != job.objectid:
        raise HTTPException(404)
    return render(
        request,
        "followup.html",
        dict(
            rows=list(reversed(history)),
            job=job,
            manager=user.has_role("manager", "admin"),
            owners=_owners(c),
            request_id=uuid.uuid4().hex,
        ),
    )


# ---- an engineer flags something outside the normal stages for a manager ----------------------


def _managers(c):
    return sorted(
        (u for u in c.cfg.users.users.values() if u.has_role("manager", "admin")),
        key=lambda user: user.name,
    )


@router.post("/items/{job_key:path}/flag")
def flag_issue(
    request: Request,
    job_key: str,
    category: str = Form(""),
    detail: str = Form(""),
    owner: str = Form(""),
    next_check: date | None = Form(None),
    request_id: str = Form(""),
    back: str = Form(""),
    pane: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    """Flag something that does not fit the normal stages. It becomes a follow-up owned by a
    manager. It changes nothing in Light Plan and is not a re-engineering reopen."""
    check_csrf(request, csrf)
    if not user.has_role("engineer"):
        raise AccessDenied("Only engineers can flag an issue for a manager.")
    if not request_id.isalnum() or len(request_id) > 64:
        raise HTTPException(400, "Reload the job before flagging an issue.")
    view = c.view()
    job = view.by_key.get(job_key)
    if job is None:
        raise HTTPException(404)
    if not _can_view(user, view, c.cfg, job):
        raise AccessDenied("This job is in a market you are not assigned to.")
    detail = store.clean_text(detail, 1000)
    if category not in c.cfg.reasons.get("flag", []) and category != "other":
        raise HTTPException(400, "Choose the kind of issue, or Other.")
    if not detail:
        raise HTTPException(400, "Describe the issue so the manager can act on it.")
    if owner not in {u.id for u in _managers(c)}:
        raise HTTPException(400, "Choose the manager to flag this for.")
    if next_check is not None and next_check < c.clock.today():
        raise HTTPException(400, "The next check date cannot be in the past.")
    label = "Other" if category == "other" else category
    data = dict(
        job=job_key,
        objectid=job.objectid,
        kind="flag",
        party=None,
        owner=owner,
        category=label,
        detail=detail,
        outcome=f"{label}: {detail}"[:1000],
        revision=None,
        promise=None,
        next_check=next_check.isoformat() if next_check else None,
        state="open",
        misses=[],
        note=None,
    )
    try:
        with c.sessions.begin() as session:
            store._lock(session)
            if not management.repeated(session, request_id, "followup", request_id):
                management.expect(session, "followup", request_id, 0)
                management.append(
                    session,
                    "followup",
                    request_id,
                    "create",
                    data,
                    user.id,
                    c.clock.now(),
                    request_id,
                )
    except store.Conflict as exc:
        raise HTTPException(409, "This flag was already saved.") from exc
    url = f"/items/{quote(job_key, safe='')}?flagged=1"
    if back.startswith("/") and not back.startswith("//"):
        url += f"&from={quote(back, safe='')}"
    if pane == "1":
        url += "&pane=1"
    return RedirectResponse(url, status_code=303)
