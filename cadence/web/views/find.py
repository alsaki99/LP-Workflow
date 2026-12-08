"""GET /find: find any job you may see, in any court (done and on hold included)."""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse

from cadence.core.models import User
from cadence.core.vocab import COURT_LABELS, ENG_STATUSES, PERMIT_STATUSES
from cadence.rules.stages import COMPLETE, STAGES
from cadence.web.deps import AppContext, ctx, current_user
from cadence.web.queries import QueueFilters, clean_job_query, page_number, paginate, user_queue
from cadence.web.rendering import render
from cadence.web.reporting import csv_response, wants_csv
from cadence.web.views.export import COLUMNS, row_for
from cadence.web.views.queue import applied_filters

router = APIRouter(include_in_schema=False)
SHOWN = 100


@router.get("/find")
def find(
    request: Request,
    q: str | None = None,
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    f = QueueFilters.from_query(request.query_params)
    query = (q or "").strip()[:200]
    f.q = query or None
    r = user_queue(user, c.view(), c.cfg, f, all_jobs=True)
    names = {u.id: u.name for u in c.cfg.users.users.values()}
    params = f.as_query()
    stages = {s.id: s.label for s in STAGES} | {COMPLETE: "Complete"}
    active = applied_filters(params, names, stages, False)
    if wants_csv(request):
        return csv_response("lp-workflow-jobs.csv", COLUMNS, (row_for(w, names) for w in r.items))
    if query and len(active) == 1 and len(r.items) == 1:
        return RedirectResponse(f"/items/{quote(r.items[0].job_key, safe='')}", status_code=303)
    results, page, pages = paginate(r.items, page_number(request.query_params.get("page")), SHOWN)
    return render(
        request,
        "find.html",
        {
            "q": query,
            "cleaned": clean_job_query(query),
            "results": results,
            "total": len(r.items),
            "page": page,
            "pages": pages,
            "names": names,
            "params": params,
            "filter_search_params": {k: v for k, v in params.items() if k != "q"},
            "active_filters": active,
            "filtered": bool(active),
            "find_page": True,
            "f": f,
            "r": r,
            "courts": list(COURT_LABELS.items()),
            "stages": list(stages.items()),
            "eng_statuses": ENG_STATUSES,
            "permit_statuses": PERMIT_STATUSES,
        },
    )
