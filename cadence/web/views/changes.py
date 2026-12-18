"""Changes: the opening Light Plan row against the current row, for a manager's selection.

Every route here only reads. Downloads never write a record or an event.
"""

from __future__ import annotations

from collections import Counter

from fastapi import APIRouter, Depends, HTTPException, Request

from cadence.core.models import User
from cadence.rules.workitems import can_view_item
from cadence.web.changes import (
    MANUAL_LABEL,
    SAVED_LABEL,
    review_decisions,
    select_changes,
    workbook_sections,
)
from cadence.web.deps import AppContext, ctx, require_role
from cadence.web.queries import PAGE_SIZE, markets_of, page_number, paginate
from cadence.web.rendering import render
from cadence.web.reporting import (
    light_plan_csv,
    light_plan_response,
    report_date,
    report_params,
    wants_csv,
    wants_xlsx,
    xlsx_sections,
)
from cadence.web.views.completed import _totals

router = APIRouter(include_in_schema=False)


@router.get("/manager/changes")
def manager_changes(
    request: Request,
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    params = report_params(request, "engineer", "market", "q", "start", "end")
    engineers = {u.id: u.name for u in c.cfg.users.with_role("engineer")}
    start, end = report_date(params.get("start")), report_date(params.get("end"))
    error = None
    if params.get("engineer") and params["engineer"] not in engineers:
        error = "Choose an engineer from the list."
    elif ("start" in params and start is None) or ("end" in params and end is None):
        error = "Enter valid dates for the review period."
    elif start and end and start > end:
        error = "The through date must be on or after the from date."
    download = (
        wants_csv(request) or wants_xlsx(request) or request.query_params.get("format") == "json"
    )
    if error and download:
        raise HTTPException(status_code=400, detail=error)

    view = c.view()
    markets = markets_of(view, c.cfg)
    selection = (
        select_changes(
            view,
            c.cfg,
            lambda w: can_view_item(user, w, markets),
            engineer=params.get("engineer"),
            start=start,
            end=end,
            market=params.get("market"),
            query=params.get("q"),
            names=engineers,
        )
        if not error
        else None
    )

    def who(uid: str | None) -> str:
        person = c.cfg.users.get(uid) if uid else None
        return person.name if person else (uid or "")

    if selection and download:
        keys = [j.job_key for j in selection.jobs]
        if wants_csv(request):
            return light_plan_csv(
                (view.effective[k] for k in keys), c.clock.now(), layout=c.cfg.layout
            )
        if request.query_params.get("format") == "json":
            return light_plan_response(
                (view.effective[k] for k in keys), c.clock.now(), layout=c.cfg.layout
            )
        return xlsx_sections(
            "lp-flow-changes.xlsx",
            *workbook_sections(
                selection.jobs,
                selection.decisions,
                selection.scope,
                c.settings.base_url,
                who,
                c.clock.now(),
            ),
        )

    jobs, page, pages = paginate(
        selection.jobs if selection else [],
        page_number(request.query_params.get("page")),
        PAGE_SIZE,
    )
    reviews = review_decisions(selection.decisions) if selection else []
    kinds = Counter(f.manual_entry for j in (selection.jobs if selection else []) for f in j.fields)
    return render(
        request,
        "changes.html",
        {
            "jobs": jobs,
            "total_jobs_selected": len(selection.jobs) if selection else 0,
            "scope": selection.scope if selection else "",
            "workflow_owned": view.workflow_owned,
            "page": page,
            "pages": pages,
            "error": error,
            "manual_fields": kinds[True],
            **_totals(reviews),
            "saved_label": SAVED_LABEL,
            "manual_label": MANUAL_LABEL,
            "report_params": params,
            "report_keep": {},
            "report_fields": (
                ("engineer", "Engineer", list(engineers.items())),
                (
                    "market",
                    "Market",
                    sorted((m, m) for m in view.markets.markets) if view.markets else [],
                ),
                ("q", "Search jobs", None),
                ("start", "Decided from", "date"),
                ("end", "Decided through", "date"),
            ),
        },
        status=400 if error else 200,
    )
