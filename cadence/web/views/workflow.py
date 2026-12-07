"""Forms that record things in LP-Workflow: decisions, vendor forecasts, notes, coverage and
re-engineering. Every one checks the form token and the person's access on the server, and every
record is appended (nothing is changed or removed)."""

from __future__ import annotations

import csv
import io
import re
from datetime import date, timedelta
from urllib.parse import parse_qsl, quote, urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from cadence.core.models import User
from cadence.store import workflow as store
from cadence.web.deps import AccessDenied, AppContext, check_csrf, ctx, current_user, require_role
from cadence.web.queries import (
    QueueFilters,
    base_markets_of,
    can_act,
    can_view_item,
    job_actions,
    known_vendors,
    lp_update_rows,
    manager_todo,
    market_rows,
    markets_of,
    performance,
    redline_due,
    reengineering_rows,
    unlinked_markets,
)
from cadence.web.rendering import render
from cadence.web.views.export import safe_cell
from cadence.workflow.logic import custom_reason_counts, latest_assignments
from cadence.workflow.model import ACTION_PAST, OTHER, SEND_BACK, UPDATES_WITH_REASON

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
            "Only the people responsible for this job and managers can record this update. "
            "Ask a manager about a job assignment if you need access."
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
    if action not in job_actions(user, w, markets_of(view, c.cfg), eff, view.workflow_owned):
        raise HTTPException(
            409,
            "That decision is not possible for this job in its current state. Reload the job to see it.",
        )
    code, words = _reason(
        c.cfg, action, reason_code, reason_text, required=action in UPDATES_WITH_REASON
    )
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
        assigned = max((a.id for a in view.records.assignments if a.job_key == job_key), default=0)
        store.record_decision(c.sessions, new, seen, assignment_id=assigned)
    except store.Conflict:
        raise HTTPException(
            409,
            "This job's status or assignment just changed. Reload it before recording your update.",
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
    view, w, eff = _job(c, user, job_key)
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
    assignment = latest_assignments(view.records.assignments).get((w.job_key, "vendor"))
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
        decision_id=w.decision_id,
        vendor_assignment_id=assignment.id if assignment else None,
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
def coverage_page(user: User = Depends(require_role("manager", "admin"))):
    """Cover moved to the Markets & people page."""
    return RedirectResponse("/markets#cover", status_code=303)


@router.get("/markets")
def markets_page(
    request: Request,
    add: str = "",
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    today = c.clock.today()
    view = c.view()
    seed = next((ch for ch in view.records.market_changes if ch.source == "seed"), None)
    return render(
        request,
        "markets.html",
        {
            "rows": market_rows(view, c.cfg, today),
            "unlinked": unlinked_markets(view, c.cfg),
            "engineers": sorted(c.cfg.users.with_role("engineer"), key=lambda u: u.name),
            "permitting": sorted(c.cfg.users.with_role("permitting"), key=lambda u: u.name),
            "names": {u.id: u.name for u in c.cfg.users.users.values()},
            "today": today,
            "seeded_at": seed.changed_at if seed else None,
            "add_code": add.strip().upper()[:20]
            if MARKET_CODE.fullmatch(add.strip().upper())
            else "",
        },
    )


MARKET_CODE = re.compile(r"[A-Z][A-Z0-9]{0,19}")


def _person(cfg, person: str, role: str):
    u = cfg.users.get(person)
    if u is None or not u.has_role(role):
        raise HTTPException(400, f"Pick a person with the {role} role from the list.")
    return u


@router.post("/markets/add")
def markets_add(
    request: Request,
    code: str = Form(""),
    name: str = Form(""),
    region: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    code = code.strip().upper()
    if not MARKET_CODE.fullmatch(code):
        raise HTTPException(
            400, "A market code is letters and digits, starting with a letter, like MKTA1."
        )
    base = base_markets_of(c.view(), c.cfg)
    if code in base.markets:
        raise HTTPException(400, "That market is already on the list.")
    store.change_markets(
        c.sessions,
        base,
        [
            {
                "kind": "market",
                "market": code,
                "name": store.clean_text(name, 80) or code,
                "region": store.clean_text(region, 40),
            }
        ],
        user.id,
        c.clock.now(),
    )
    return RedirectResponse(f"/markets#m-{code}", status_code=303)


@router.post("/markets/{code}/people")
def markets_people(
    request: Request,
    code: str,
    action: str = Form(""),
    person: str = Form(""),
    role: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    """Link or unlink an engineer or permitting member, or make an engineer the primary."""
    check_csrf(request, csrf)
    base = base_markets_of(c.view(), c.cfg)
    m = base.markets.get(code)
    if m is None:
        raise HTTPException(404)
    if role not in ("engineer", "permitting") or action not in ("link", "unlink", "primary"):
        raise HTTPException(400, "That change is not possible.")
    if action != "unlink":
        _person(c.cfg, person, role)
    linked = m.engineers if role == "engineer" else m.permitting
    if action == "link" and person in linked:
        raise HTTPException(400, "That person is already linked to this market.")
    if action in ("unlink", "primary") and person not in linked:
        raise HTTPException(400, "That person is not linked to this market.")
    if action == "primary" and role != "engineer":
        raise HTTPException(400, "Only engineers have a primary.")
    store.change_markets(
        c.sessions,
        base,
        [{"kind": action, "market": code, "person": person, "role": role}],
        user.id,
        c.clock.now(),
    )
    return RedirectResponse(f"/markets#m-{code}", status_code=303)


# ---- per-job reassignment (M11) --------------------------------------------------------------


@router.post("/items/{job_key:path}/assign")
def assign(
    request: Request,
    job_key: str,
    role: str = Form(""),
    person: str = Form(""),
    reason_code: str = Form(""),
    reason_text: str = Form(""),
    back: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    view = c.view()
    w = view.by_key.get(job_key)
    lp = view.items.get(job_key)
    if w is None or lp is None:
        raise HTTPException(404)
    if role not in ("engineer", "permitting", "vendor"):
        raise HTTPException(400, "Choose engineer, permitting member or vendor.")
    person = person.strip()
    if role == "vendor":
        if person and person not in known_vendors(view):
            raise HTTPException(400, "Pick a vendor from the list.")
        if person == (lp.vendor or ""):
            person = ""  # choosing Light Plan's own vendor withdraws a change
    elif person:
        _person(c.cfg, person, role)
    # Giving a job that nobody holds to someone needs no reason; taking it from someone does.
    held = {
        "engineer": bool(w.assignees or w.watchers),
        "permitting": bool(w.permitting_assignees),
        "vendor": True,
    }[role]
    code, words = _reason(
        c.cfg, "reassign", reason_code, reason_text, required=bool(person) and held
    )
    store.add_assignment(
        c.sessions,
        job_key=w.job_key,
        objectid=w.objectid,
        job_id=w.job_id,
        role=role,
        person=person or None,
        based_on_vendor=lp.vendor,
        based_on_import_id=view.import_id,
        reason_code=code,
        reason_text=words,
        assigned_by=user.id,
        assigned_at=c.clock.now(),
    )
    if back in ("/todo#unassigned", "/todo#permitting"):  # assigned in place from the to-do
        return RedirectResponse(back, status_code=303)
    return _back_to_job(job_key, back)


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
    base = base_markets_of(c.view(), cfg)
    if market not in base.markets:
        raise HTTPException(400, "Pick a market from the list.")
    person = cfg.users.get(engineer)
    if person is None or not person.has_role("engineer"):
        raise HTTPException(400, "Pick an engineer from the list.")
    if engineer in base.markets[market].engineers:
        raise HTTPException(400, "That engineer is already linked to this market.")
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
    return RedirectResponse("/markets#cover", status_code=303)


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
    return RedirectResponse("/markets#cover", status_code=303)


# ---- the Light Plan update file --------------------------------------------------------------

# New columns go at the end so a reader of the older file keeps working.
LP_COLUMNS = (
    "decision_id", "job_id", "objectid", "action", "set_status", "set_engineering_approved",
    "clear_engineering_approved", "set_internal_redline", "set_engineering_in_progress",
    "expect_status", "expect_permit_status", "reason", "decided_by", "decided_at", "row_hash",
    "assignment_id", "set_vendor", "expect_vendor",
    "set_permit_status", "set_engineering_received", "set_as_builts_received", "clear_vendor",
)  # fmt: skip


def lp_updates_csv(rows: list[dict]) -> str:
    buf = io.StringIO()
    out = csv.writer(buf)
    out.writerow(LP_COLUMNS)
    for r in rows:
        out.writerow([safe_cell(r.get(k)) for k in LP_COLUMNS])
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


# ---- manager to-do (D16) ---------------------------------------------------------------------


@router.get("/todo")
def todo_page(
    request: Request,
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    view = c.view()
    today = c.clock.today()
    return render(
        request,
        "todo.html",
        manager_todo(view, c.cfg, today)
        | {
            "engineers": sorted(c.cfg.users.with_role("engineer"), key=lambda u: u.name),
            "permitting": sorted(c.cfg.users.with_role("permitting"), key=lambda u: u.name),
            "names": {u.id: u.name for u in c.cfg.users.users.values()},
            "custom_reasons": custom_reason_counts(
                view.records, c.clock.now() - timedelta(days=90)
            ),
            "action_past": ACTION_PAST,
        },
    )


# ---- saved views (M2) ------------------------------------------------------------------------


@router.post("/views/save")
def save_view(
    request: Request,
    name: str = Form(""),
    query: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    label = store.clean_text(name, 60)
    if not label:
        raise HTTPException(400, 'Give the view a name, for example "My late redlines".')
    f = QueueFilters.from_query(dict(parse_qsl(query[:2000])))  # only known filters survive
    clean = urlencode(f.as_query())
    if not store.save_view(c.sessions, user.id, label, clean, c.clock.now()):
        raise HTTPException(400, f"You can keep {store.MAX_VIEWS} saved views. Delete one first.")
    return RedirectResponse(f"/?{clean}", status_code=303)


@router.post("/views/{view_id}/delete")
def delete_view(
    request: Request,
    view_id: int,
    csrf: str = Form(""),
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    if not store.delete_view(c.sessions, user.id, view_id):
        raise HTTPException(404)
    return RedirectResponse("/queue" if c.settings.auth_mode == "demo" else "/", status_code=303)


# ---- team performance (M9, M12) --------------------------------------------------------------


def _performance_charts(d: dict) -> list:
    from cadence.web.charts import Series, line_chart

    labels = [r["week"].strftime("%d %b").lstrip("0") for r in d["open_work"]]
    open_rows = d["open_work"]

    def col(rows, key, when="has_data"):
        return [r[key] if r.get(when, True) else None for r in rows]

    flow = d["flow"]
    return [
        line_chart(
            "Open jobs by whose move, end of each week",
            labels,
            [
                Series("Engineer", 1, col(open_rows, "engineer")),
                Series("Vendor", 2, col(open_rows, "vendor")),
                Series("Permitting", 3, col(open_rows, "permitting")),
                Series("Authority", 4, col(open_rows, "authority")),
            ],
        ),
        line_chart(
            "Submissions decided each week",
            labels,
            [
                Series("Approved", 1, col(flow, "approved")),
                Series("Sent back", 2, col(flow, "sent_back")),
            ],
        ),
        line_chart(
            "Permit rejection rate each week",
            labels,
            [Series("Rejected", 1, [r["rejection_rate"] for r in flow])],
            percent=True,
        ),
    ]


@router.get("/performance")
def performance_page(
    request: Request,
    days: int | None = None,
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    view = c.view()
    with c.sessions() as s:
        d = performance(s, view, c.cfg, c.clock.today(), days)
    return render(request, "performance.html", d | {"charts": _performance_charts(d)})
