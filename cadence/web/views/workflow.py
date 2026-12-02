"""Forms that record things in LP-Workflow: decisions, vendor forecasts, notes, coverage and
re-engineering. Every one checks the form token and the person's access on the server, and every
record is appended (nothing is changed or removed)."""

from __future__ import annotations

import csv
import io
from datetime import date, timedelta
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from cadence.core.models import User
from cadence.store import workflow as store
from cadence.web.app import render
from cadence.web.deps import AccessDenied, AppContext, check_csrf, ctx, current_user, require_role
from cadence.web.queries import (
    can_act,
    can_view_item,
    coverage_rows,
    lp_update_rows,
    markets_of,
    redline_due,
    reengineering_rows,
)
from cadence.web.views.export import safe_cell
from cadence.workflow.logic import allowed_actions, custom_reason_counts
from cadence.workflow.model import ACTION_PAST, OTHER, SEND_BACK

router = APIRouter(include_in_schema=False)

NO_ACCESS = "This job is in a market you are not assigned to. Ask a manager if you need access."


def _job(c: AppContext, user: User, job_key: str):
    view = c.view()
    w = view.by_key.get(job_key)
    eff = view.effective.get(job_key)
    if w is None or eff is None:
        raise HTTPException(404)
    markets = markets_of(view, c.cfg)
    if not can_view_item(user, w, markets):
        raise AccessDenied(NO_ACCESS)
    if not can_act(user, w, markets):
        raise AccessDenied(
            "Only engineers on this job's market and managers can record this. "
            "Ask a manager to add you to the market if you are covering it."
        )
    return view, w, eff


def _back_to_job(job_key: str, back: str) -> RedirectResponse:
    url = f"/items/{quote(job_key, safe='')}"
    if back.startswith("/") and not back.startswith("//"):
        url += f"?from={quote(back, safe='')}"
    return RedirectResponse(url, status_code=303)


def _reason(
    cfg, purpose: str, code: str, text: str, required: bool
) -> tuple[str | None, str | None]:
    """A reason from config/reasons.yaml, or "Other" with the person's own words."""
    code = (code or "").strip()
    words = store.clean_text(text)
    if code == OTHER or (not code and words):
        if not words:
            raise HTTPException(
                400, "Write the reason in your own words, or pick one from the list."
            )
        return None, words
    if not code:
        if required:
            raise HTTPException(400, "Pick a reason, or choose Other and write your own.")
        return None, words
    if code not in cfg.reasons.get(purpose, []):
        raise HTTPException(400, "That reason is not on the list. Choose Other and write your own.")
    return code, words


# ---- decisions -------------------------------------------------------------------------------


@router.post("/items/{job_key:path}/decide")
def decide(
    request: Request,
    job_key: str,
    action: str = Form(""),
    reason_code: str = Form(""),
    reason_text: str = Form(""),
    seen_decision: str = Form(""),
    back: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    view, w, eff = _job(c, user, job_key)
    if action not in allowed_actions(eff):
        raise HTTPException(
            409,
            "That decision is not possible for this job in its current state. Reload the job to see it.",
        )
    code, words = _reason(c.cfg, action, reason_code, reason_text, required=action != "approve")
    today = c.clock.today()
    try:
        seen = int(seen_decision) if seen_decision.strip() else None
    except ValueError:
        seen = None
    new = store.NewDecision(
        job_key=w.job_key,
        objectid=w.objectid,
        job_id=w.job_id,
        market=w.market,
        action=action,
        reason_code=code,
        reason_text=words,
        redline_due_on=redline_due(c.cfg, eff, today) if action == SEND_BACK else None,
        based_on_status=eff.status,
        based_on_permit_status=eff.permit_status,
        based_on_import_id=view.import_id,
        decided_by=user.id,
        decided_at=c.clock.now(),
    )
    try:
        store.record_decision(c.sessions, new, seen)
    except store.Conflict:
        raise HTTPException(
            409,
            "Someone recorded a decision on this job a moment ago. Reload it and check before deciding.",
        ) from None
    return _back_to_job(job_key, back)


# ---- vendor forecasts and notes --------------------------------------------------------------


@router.post("/items/{job_key:path}/forecast")
def forecast(
    request: Request,
    job_key: str,
    forecast_on: str = Form(""),
    back: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    _view, w, eff = _job(c, user, job_key)
    if w.court != "vendor":
        raise HTTPException(
            409, "A vendor forecast can only be recorded while the vendor holds the job."
        )
    try:
        day = date.fromisoformat(forecast_on.strip())
    except ValueError:
        raise HTTPException(
            400, "Enter the vendor's date as a date, for example 2026-12-15."
        ) from None
    today = c.clock.today()
    if day < today:
        raise HTTPException(400, "The vendor's forecast cannot be in the past.")
    if day > today + timedelta(days=730):
        raise HTTPException(400, "That date is more than two years away. Check the year.")
    store.add_forecast(
        c.sessions,
        job_key=w.job_key,
        objectid=w.objectid,
        job_id=w.job_id,
        for_status=eff.status,
        for_permit_status=eff.permit_status,
        forecast_on=day,
        entered_by=user.id,
        entered_at=c.clock.now(),
    )
    return _back_to_job(job_key, back)


@router.post("/items/{job_key:path}/note")
def note(
    request: Request,
    job_key: str,
    reason_code: str = Form(""),
    reason_text: str = Form(""),
    back: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    _view, w, _eff = _job(c, user, job_key)
    code, words = _reason(c.cfg, "on_list", reason_code, reason_text, required=True)
    store.add_note(
        c.sessions,
        job_key=w.job_key,
        objectid=w.objectid,
        job_id=w.job_id,
        reason_code=code,
        reason_text=words,
        written_by=user.id,
        written_at=c.clock.now(),
    )
    return _back_to_job(job_key, back)


# ---- re-engineering --------------------------------------------------------------------------


@router.get("/reengineering")
def reengineering_page(
    request: Request,
    show: str = "open",
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    show = show if show in ("open", "all") else "open"
    rows = reengineering_rows(user, c.view(), c.cfg, show)
    return render(
        request,
        "reengineering.html",
        {
            "rows": rows,
            "show": show,
            "names": {u.id: u.name for u in c.cfg.users.users.values()},
        },
    )


def _escalation(c: AppContext, user: User, escalation_id: int):
    view = c.view()
    e = next((x for x in view.records.escalations if x.id == escalation_id), None)
    if e is None:
        raise HTTPException(404)
    w = view.by_key.get(e.job_key)
    if w is None or not can_view_item(user, w, markets_of(view, c.cfg)):
        raise AccessDenied(NO_ACCESS)
    return view, e, w


@router.post("/reengineering/{escalation_id}/triage")
def triage(
    request: Request,
    escalation_id: int,
    owner: str = Form(""),
    note_text: str = Form(""),
    back: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    view, e, w = _escalation(c, user, escalation_id)
    engineers = markets_of(view, c.cfg).engineers_for(e.market)
    owner = owner.strip()
    if owner and owner not in engineers:
        raise HTTPException(400, "Pick an engineer on this job's market as the owner.")
    store.add_step(
        c.sessions,
        escalation_id=e.id,
        step="triaged",
        owner=owner or None,
        note=store.clean_text(note_text),
        taken_by=user.id,
        taken_at=c.clock.now(),
    )
    return _back_to_job(e.job_key, back)


@router.post("/reengineering/{escalation_id}/close")
def close(
    request: Request,
    escalation_id: int,
    note_text: str = Form(""),
    back: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    _view, e, _w = _escalation(c, user, escalation_id)
    words = store.clean_text(note_text)
    if not words:
        raise HTTPException(400, "Say why the re-engineering is closed.")
    store.add_step(
        c.sessions,
        escalation_id=e.id,
        step="closed",
        owner=None,
        note=words,
        taken_by=user.id,
        taken_at=c.clock.now(),
    )
    return _back_to_job(e.job_key, back)


# ---- coverage --------------------------------------------------------------------------------


@router.get("/coverage")
def coverage_page(
    request: Request,
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    today = c.clock.today()
    view = c.view()
    return render(
        request,
        "coverage.html",
        {
            "rows": coverage_rows(view, c.cfg, today),
            "engineers": sorted(c.cfg.users.with_role("engineer"), key=lambda u: u.name),
            "names": {u.id: u.name for u in c.cfg.users.users.values()},
            "today": today,
            "custom_reasons": custom_reason_counts(
                view.records, c.clock.now() - timedelta(days=90)
            ),
            "action_past": ACTION_PAST,
        },
    )


@router.post("/coverage/add")
def coverage_add(
    request: Request,
    market: str = Form(""),
    engineer: str = Form(""),
    starts_on: str = Form(""),
    ends_on: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    cfg = c.cfg
    if market not in cfg.markets.markets:
        raise HTTPException(400, "Pick a market from the list.")
    person = cfg.users.get(engineer)
    if person is None or not person.has_role("engineer"):
        raise HTTPException(400, "Pick an engineer from the list.")
    if engineer in cfg.markets.markets[market].engineers:
        raise HTTPException(400, "That engineer already covers this market permanently.")
    try:
        start = date.fromisoformat(starts_on) if starts_on.strip() else None
        end = date.fromisoformat(ends_on) if ends_on.strip() else None
    except ValueError:
        raise HTTPException(400, "Enter dates as dates, for example 2026-12-15.") from None
    if start and end and end < start:
        raise HTTPException(400, "The last day is before the first day.")
    if end and end < c.clock.today():
        raise HTTPException(400, "The last day has already passed.")
    store.add_cover(
        c.sessions,
        market=market,
        engineer=engineer,
        starts_on=start,
        ends_on=end,
        changed_by=user.id,
        changed_at=c.clock.now(),
    )
    return RedirectResponse("/coverage", status_code=303)


@router.post("/coverage/{cover_id}/end")
def coverage_end(
    request: Request,
    cover_id: int,
    csrf: str = Form(""),
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    if not store.end_cover(c.sessions, cover_id, user.id, c.clock.now()):
        raise HTTPException(404)
    return RedirectResponse("/coverage", status_code=303)


# ---- the Light Plan update file --------------------------------------------------------------

LP_COLUMNS = (
    "decision_id", "job_id", "objectid", "action", "set_status", "set_engineering_approved",
    "clear_engineering_approved", "set_internal_redline", "set_engineering_in_progress",
    "expect_status", "expect_permit_status", "reason", "decided_by", "decided_at", "row_hash",
)  # fmt: skip


def lp_updates_csv(rows: list[dict]) -> str:
    buf = io.StringIO()
    out = csv.writer(buf)
    out.writerow(LP_COLUMNS)
    for r in rows:
        out.writerow([safe_cell(r[k]) for k in LP_COLUMNS])
    return buf.getvalue()


@router.get("/admin/lp-updates.csv")
def lp_updates(
    user: User = Depends(require_role("admin", "manager")),
    c: AppContext = Depends(ctx),
):
    body = lp_updates_csv(lp_update_rows(c.view()))
    name = f"lp-workflow-lp-updates-{c.clock.today().isoformat()}.csv"
    return Response(
        content="﻿" + body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
