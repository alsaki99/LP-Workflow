"""GET /find: find any job you may see, in any court (done and on hold included)."""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse

from cadence.core.models import User
from cadence.web.deps import AppContext, ctx, current_user
from cadence.web.queries import clean_job_query, find_jobs
from cadence.web.rendering import render

router = APIRouter(include_in_schema=False)
SHOWN = 100


@router.get("/find")
def find(
    request: Request,
    q: str | None = None,
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    query = (q or "").strip()[:200]
    results = find_jobs(user, c.view(), c.cfg, query) if query else []
    if len(results) == 1:
        return RedirectResponse(f"/items/{quote(results[0].job_key, safe='')}", status_code=303)
    return render(
        request,
        "find.html",
        {
            "q": query,
            "cleaned": clean_job_query(query),
            "results": results[:SHOWN],
            "total": len(results),
            "shown": SHOWN,
            "names": {u.id: u.name for u in c.cfg.users.users.values()},
        },
    )
