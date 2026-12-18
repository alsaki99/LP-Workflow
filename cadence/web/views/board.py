"""GET /board: one lane per engineer showing what each is reviewing now. Every count opens the
jobs behind it, and the comparison table (?view=comparison) shows the same numbers side by side.
A job can be handed to someone else from its card. (?view=columns, the old name, is the board.)"""

from __future__ import annotations

import re
from datetime import datetime
from urllib.parse import parse_qsl, urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse

from cadence.core.models import User
from cadence.format import fmt_due
from cadence.web.deps import AppContext, check_csrf, ctx, require_role
from cadence.web.queries import (
    BOARD_ALL,
    BOARD_CARD_LIMIT,
    BOARD_COURTS,
    BOARD_UNASSIGNED,
    BOARD_WAITING_LIMIT,
    METRIC_HELP,
    METRIC_LABELS,
    BoardFilters,
    board_jobs,
    board_lanes,
    board_owner,
    clean_engineer,
    paginate,
    workload,
)
from cadence.web.rendering import render
from cadence.web.reporting import (
    light_plan_csv,
    wants_csv,
    wants_xlsx,
    xlsx_sections,
)
from cadence.web.views.workflow import assign as assign_job

router = APIRouter(include_in_schema=False)

# Only the board itself, with the query characters the board writes. Anything else is ignored.
BOARD_BACK = re.compile(r"^/board(\?[A-Za-z0-9_=&%.+~-]*)?$")
LIST_SIZE = 50  # jobs per page in the list; downloads always hold every matching job
COURT_LABELS = {
    "engineer": "With the engineer",
    "vendor": "With the vendor",
    "permitting": "With permitting",
    "authority": "With the authority",
}


def board_params(request: Request) -> BoardFilters:
    """The filters from the address, cleaned: unknown values are ignored."""
    return BoardFilters.from_query(request.query_params)


def scope_text(cfg, f: BoardFilters, count: int) -> str:
    """One sentence saying exactly what a list or download holds."""
    names = {u.id: u.name for u in cfg.users.users.values()}
    if f.engineer == BOARD_UNASSIGNED:
        who = "with no engineer"
    elif f.engineer and f.engineer != BOARD_ALL:
        who = f"for {names.get(f.engineer, f.engineer)}"
    else:
        who = "across the team"
    what = {
        "open": "open jobs",
        "review": "jobs needing review",
        "priority": "Priority One jobs",
        "late": "late jobs",
        "waiting": "jobs waiting on others",
        "gdb": "jobs with GDBs late from the vendor",
    }[f.metric]
    parts = [f"{count} {what} {who}"]
    narrowed = []
    if f.court:
        narrowed.append(COURT_LABELS[f.court].lower())
    if f.market:
        narrowed.append(f"market {f.market}")
    if f.late:
        narrowed.append("late only")
    if f.priority:
        narrowed.append("Priority One only")
    if f.q:
        narrowed.append(f"matching “{f.q}”")
    if narrowed:
        parts.append("narrowed to " + ", ".join(narrowed))
    return ", ".join(parts) + "."


LANE_ANCHOR = re.compile(r"^lane-\d+$")


def with_anchor(url: str, anchor: str) -> str:
    """The board address plus a lane anchor, only when the anchor looks like one of ours."""
    return f"{url}#{anchor}" if LANE_ANCHOR.fullmatch(anchor or "") else url


def flash(request: Request, kind: str, text: str) -> None:
    """One confirmation or error line, shown on the next board page (signed session cookie)."""
    request.session["board_flash"] = {"kind": kind, "text": text[:300]}


def return_filters(back: str) -> BoardFilters:
    if not BOARD_BACK.fullmatch(back or ""):
        return BoardFilters()
    return BoardFilters.from_query(dict(parse_qsl(back.partition("?")[2])))


def _export(request: Request, c: AppContext, f: BoardFilters, jobs):
    """Every matching job, not just the page on screen. CSV is Light Plan's own format; the
    workbook adds the owner and Priority One details."""
    view = c.view()
    if wants_csv(request):
        return light_plan_csv(
            (view.effective[w.job_key] for w in jobs), c.clock.now(), layout=c.cfg.layout
        )
    names = {u.id: u.name for u in c.cfg.users.users.values()}
    known = {u.id for u in c.cfg.users.with_role("engineer")}
    rows = []
    for w in jobs:
        owner = board_owner(w, known)
        rows.append(
            (
                w.job_key,
                w.objectid,
                w.project_title,
                w.market,
                w.municipality,
                "Unassigned" if owner == BOARD_UNASSIGNED else names.get(owner, owner),
                COURT_LABELS.get(w.court, w.court),
                w.waiting_on,
                w.vendor,
                w.action,
                fmt_due(w),
                "Yes" if w.is_stale else "No",
                "Yes" if w.priority_one else "No",
                names.get(w.priority_by, w.priority_by) if w.priority_one else None,
                w.priority_at.date().isoformat()
                if w.priority_one and isinstance(w.priority_at, datetime)
                else None,
                w.priority_reason if w.priority_one else None,
            )
        )
    columns = (
        "Job ID", "Object ID", "Project", "Market", "Town", "Engineer", "Holder", "Waiting on",
        "Vendor", "Next action", "Due", "Late", "Priority One", "Priority set by",
        "Priority set on", "Priority reason",
    )  # fmt: skip
    return xlsx_sections(
        "lp-flow-workload.xlsx",
        ("Jobs", columns, rows),
        ("Scope", ("What this holds",), [(scope_text(c.cfg, f, len(jobs)),)]),
    )


def _render_board(
    request: Request,
    user: User,
    c: AppContext,
    f: BoardFilters,
    *,
    assign: str = "",
    to: str = "",
    lane: str = "",
    error: str = "",
    form: dict | None = None,
    status: int = 200,
):
    view = c.view()
    f = clean_engineer(c.cfg, f)
    notice = request.session.pop("board_flash", None)
    names = {u.id: u.name for u in c.cfg.users.users.values()}
    engineer_ids = {u.id for u in c.cfg.users.with_role("engineer")}
    ctx_ = {
        "f": f,
        "courts": BOARD_COURTS,
        "court_labels": COURT_LABELS,
        "card_limit": BOARD_CARD_LIMIT,
        "waiting_limit": BOARD_WAITING_LIMIT,
        "metric_labels": METRIC_LABELS,
        "metric_help": METRIC_HELP,
        "names": names,
        "today": c.clock.today(),
        "unassigned": BOARD_UNASSIGNED,
        "all_id": BOARD_ALL,
        "notice": notice if isinstance(notice, dict) else None,
    }
    here = "/board" + (f"?{urlencode(f.as_query())}" if f.as_query() else "")
    if f.view == "board" and not f.engineer:
        data = board_lanes(view, c.cfg, f)
        ids = [r["id"] for r in data["lanes"]]
        for lane_row in data["lanes"]:  # the split comes from workload(), the one source of numbers
            if "late_reviewing" not in lane_row:
                lane_row["late_reviewing"] = sum(1 for w in lane_row["reviewing"] if w.is_stale)
            if "late_waiting" not in lane_row:
                lane_row["late_waiting"] = sum(
                    1
                    for items in lane_row["waiting_by_court"].values()
                    for w in items
                    if w.is_stale
                )
        ctx_.update(
            lanes=data["lanes"],
            wl=data,
            markets=data["markets"],
            deliveries=data["deliveries"],
            lane=lane
            if lane in ids
            else next((r["id"] for r in data["lanes"] if r["review"]), ids[0]),
            here=here,
            engineers=sorted(c.cfg.users.with_role("engineer"), key=lambda u: (u.name, u.id)),
            reasons=c.cfg.reasons.get("reassign", []),
        )
        return render(request, "board.html", ctx_, status)
    wl = workload(view, c.cfg, f)
    ctx_["wl"] = wl
    ctx_["markets"] = wl["markets"]
    selected = None
    if f.engineer:
        selected = next((r for r in wl["rows"] if r["id"] == f.engineer), None)
        if f.engineer == BOARD_ALL:
            selected = {"id": BOARD_ALL, "name": "The whole team", "open": wl["open_total"]}
        jobs = board_jobs(view, c.cfg, f)
        shown, page, pages = paginate(jobs, f.page, LIST_SIZE)
        f = BoardFilters(**{**f.__dict__, "page": page})
        ctx_.update(f=f, jobs=shown, total=len(jobs), page=page, pages=pages)
        ctx_["scope"] = scope_text(c.cfg, f, len(jobs))
        ctx_["owners"] = {w.job_key: board_owner(w, engineer_ids) for w in shown}
    ctx_["selected"] = selected
    ctx_["here"] = "/board" + (f"?{urlencode(f.as_query())}" if f.as_query() else "")
    ctx_["engineers"] = sorted(c.cfg.users.with_role("engineer"), key=lambda u: (u.name, u.id))
    if assign and selected is not None:
        w = view.by_key.get(assign)
        if w is not None:
            current = board_owner(w, engineer_ids)
            ctx_["panel"] = {
                "w": w,
                "current": current,
                "to": to if to in engineer_ids or to == "market" else "",
                "reasons": c.cfg.reasons.get("reassign", []),
                "error": error,
                "form": form or {},
            }
    params = f.as_query(page=None)
    ctx_["export_params"] = params
    return render(request, "board.html", ctx_, status)


@router.get("/board")
def board_page(
    request: Request,
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    f = clean_engineer(c.cfg, board_params(request))
    if wants_csv(request) or wants_xlsx(request):
        return _export(request, c, f, board_jobs(c.view(), c.cfg, f))
    q = request.query_params
    return _render_board(
        request, user, c, f, assign=q.get("assign", ""), to=q.get("to", ""), lane=q.get("lane", "")
    )


@router.post("/board/assign")
def board_assign(
    request: Request,
    job_key: str = Form(""),
    person: str = Form(""),
    reason_code: str = Form(""),
    reason_text: str = Form(""),
    back: str = Form(""),
    anchor: str = Form(""),
    inline: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    """Assign or transfer one job from the board. This is the existing per-job reassignment
    (it checks the CSRF token, the person's role and whether a reason is needed); this route only
    adds the way back to the same filtered board."""
    check_csrf(request, csrf)
    back = back if BOARD_BACK.fullmatch(back) else "/board"
    f = return_filters(back)
    try:
        assign_job(
            request,
            job_key,
            role="engineer",
            person=person,
            reason_code=reason_code,
            reason_text=reason_text,
            back="",
            csrf=csrf,
            user=user,
            c=c,
        )
    except HTTPException as exc:
        if exc.status_code == 404:
            raise
        if inline:  # the form on a lane card: say what went wrong and stay on the board
            flash(request, "error", f"Not moved. {exc.detail}")
            return RedirectResponse(with_anchor(back, anchor), status_code=303)
        return _render_board(
            request,
            user,
            c,
            f,
            assign=job_key,
            to=person or "market",
            error=str(exc.detail),
            form={"reason_code": reason_code, "reason_text": reason_text},
            status=400,
        )
    if inline:
        names = {u.id: u.name for u in c.cfg.users.users.values()}
        w = c.view().by_key.get(job_key)
        title = "" if w is None else (w.project_title or w.municipality or "")
        who = names.get(person, person) if person else "the market's people"
        flash(request, "ok", f"Moved {job_key}{f' ({title})' if title else ''} to {who}.")
    return RedirectResponse(with_anchor(back, anchor), status_code=303)
