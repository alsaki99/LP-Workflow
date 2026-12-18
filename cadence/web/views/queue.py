"""GET / : My list (handover Chunk 23)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse

from cadence.core.models import User
from cadence.core.vocab import COURT_LABELS, ENG_STATUSES, PERMIT_STATUSES
from cadence.rules.stages import COMPLETE, STAGES
from cadence.web.deps import AppContext, check_csrf, ctx, current_user, optional_user
from cadence.web.queries import (
    QueueFilters,
    gdb_rows,
    markets_of,
    page_number,
    paginate,
    permit_recorder_line,
    queue_summary,
    user_queue,
)
from cadence.web.rendering import render
from cadence.web.reporting import wants_csv
from cadence.web.views.completed import completed_work
from cadence.web.views.export import export_queue
from cadence.web.views.items import back_link

router = APIRouter(include_in_schema=False)

FILTER_LABELS = {
    "q": "Search",
    "court": "With",
    "market": "Market",
    "vendor": "Vendor",
    "stage": "Route stop",
    "stale": "Age",
    "priority": "Priority One",
    "action": "Needed",
    "engineer": "Engineer",
    "project": "Project",
    "segment": "Segment",
    "section": "Section",
    "letter": "Permit letter",
    "permitting": "Permitting",
    "status": "Engineering status",
    "permit": "Permit status",
    "town": "Town",
    "decision": "LP Flow decision",
    "reeng": "Re-engineering",
    "older": "Waiting more than (days)",
    "received_from": "Received from",
    "received_to": "Received to",
    "assigned": "Assignment",
}


def applied_filters(
    params: dict[str, str], names: dict[str, str], stages: dict[str, str], wide: bool
) -> list[tuple[str, str, dict[str, str]]]:
    labels = {
        "court": COURT_LABELS,
        "stale": {"only": "Late only", "hide": "Hide late"},
        "priority": {"only": "Priority One only", "hide": "Hide Priority One"},
        "stage": stages,
        "engineer": names,
        "permitting": names,
        "decision": {
            "any": "Any decision",
            "pending": "Waiting for Light Plan",
            "contradicted": "Light Plan differs",
        },
        "reeng": {"open": "Open", "any": "Ever"},
        "assigned": {"none": "Unassigned", "reassigned": "Reassigned"},
    }
    filters = []
    for key, label in FILTER_LABELS.items():
        value = params.get(key)
        if value is None or (key, value) in {("stale", "all"), ("court", "any")}:
            continue
        remaining = dict(params)
        del remaining[key]
        if wide and "court" not in remaining and "stage" not in remaining:
            remaining["court"] = "any"
        filters.append((label, labels.get(key, {}).get(value, value), remaining))
    return filters


def saved_views_for(c: AppContext, user: User) -> list:
    from cadence.store.workflow import list_views

    return list_views(c.sessions, user.id)


@router.get("/")
@router.get("/queue", name="work_queue")
def my_list(
    request: Request,
    page: str | None = None,
    user: User | None = Depends(optional_user),
    c: AppContext = Depends(ctx),
):
    if c.settings.auth_mode == "demo" and request.url.path == "/" and not request.query_params:
        return render(request, "portal.html", {"analysis_url": c.settings.ai_analysis_url})
    user = current_user(user)
    if request.query_params.get("tab") == "completed":
        return completed_work(request, user, c)
    if wants_csv(request):
        return export_queue(request, user, c)
    if user.sees_everything and not request.query_params and not user.has_role("engineer"):
        return RedirectResponse("/manager", status_code=303)
    view = c.view()
    f = QueueFilters.from_query(request.query_params)
    r = user_queue(user, view, c.cfg, f)
    rows, page, pages = paginate(r.items, page_number(page))
    names = {u.id: u.name for u in c.cfg.users.users.values()}
    stages = {s.id: s.label for s in STAGES} | {COMPLETE: "Complete"}
    params = f.as_query()
    wide = user.sees_everything and bool(f.court or f.stage)
    filters = applied_filters(params, names, stages, wide)
    clear_params = {"tab": f.tab}
    if wide:
        clear_params["court"] = "any"
    return render(
        request,
        "queue.html",
        {
            "f": f,
            "r": r,
            "rows": rows,
            "page": page,
            "pages": pages,
            "total": len(r.items),
            "summary": queue_summary(r.items),
            "stages": list(stages.items()),
            "courts": list(COURT_LABELS.items()),
            "params": params,
            "filter_search_params": {k: v for k, v in params.items() if k != "q"},
            "active_filters": filters,
            "clear_params": clear_params,
            "engineer_name": (
                c.cfg.users.get(f.engineer).name
                if f.engineer and user.sees_everything and c.cfg.users.get(f.engineer)
                else None
            ),
            "no_markets": user.has_role("engineer")
            and not user.sees_everything
            and not markets_of(view, c.cfg).markets_for(user.id)
            and not any(r.tab_counts.values()),
            "filtered": bool(filters),
            "eng_statuses": ENG_STATUSES,
            "permit_statuses": PERMIT_STATUSES,
            "saved_views": saved_views_for(c, user),
            "names": names,
            "permit_line": lambda w: permit_recorder_line(user, w, c.cfg),
            "gdb_items": (
                gdb_rows(view, vendor=user.vendor)
                if user.has_role("vendor") and user.vendor and f.tab == "actions"
                else []
            ),
        },
    )


@router.post("/preferences/density")
def set_density(
    request: Request,
    density: str = Form(""),
    back: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(current_user),
):
    """Remember compact or comfortable rows for this viewer, then return to the same page."""
    check_csrf(request, csrf)
    response = RedirectResponse(back_link(request, "/", return_to=back)["url"], status_code=303)
    response.set_cookie(
        "lpf_density",
        "compact" if density == "compact" else "comfortable",
        max_age=60 * 60 * 24 * 365,
        samesite="lax",
        path="/",
    )
    return response
