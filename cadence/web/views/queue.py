"""GET / : My list (handover Chunk 23)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse

from cadence.core.models import User
from cadence.rules.stages import STAGES
from cadence.web.app import render
from cadence.web.deps import AppContext, ctx, current_user
from cadence.web.queries import (
    QueueFilters,
    markets_of,
    page_number,
    paginate,
    queue_summary,
    user_queue,
)

router = APIRouter(include_in_schema=False)


@router.get("/")
def my_list(
    request: Request,
    tab: str | None = None,
    market: str | None = None,
    vendor: str | None = None,
    action: str | None = None,
    stale: str | None = None,
    q: str | None = None,
    court: str | None = None,
    stage: str | None = None,
    engineer: str | None = None,
    project: str | None = None,
    segment: str | None = None,
    section: str | None = None,
    letter: str | None = None,
    page: str | None = None,
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    if user.sees_everything and not request.query_params and not user.has_role("engineer"):
        return RedirectResponse("/manager", status_code=303)
    view = c.view()
    f = QueueFilters.clean(
        tab, market, vendor, action, stale, q, court, stage, engineer,
        project, segment, section, letter,
    )  # fmt: skip
    r = user_queue(user, view, c.cfg, f)
    rows, page, pages = paginate(r.items, page_number(page))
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
            "stages": [(s.id, s.label) for s in STAGES],
            "engineer_name": (
                c.cfg.users.get(f.engineer).name
                if f.engineer and user.sees_everything and c.cfg.users.get(f.engineer)
                else None
            ),
            "no_markets": user.has_role("engineer")
            and not user.sees_everything
            and not markets_of(view, c.cfg).markets_for(user.id),
            "filtered": any(
                (f.market, f.vendor, f.action, f.q, f.court, f.stage, f.engineer, f.stale != "all")
                + (f.project, f.segment, f.section, f.letter)
            ),
            "names": {u.id: u.name for u in c.cfg.users.users.values()},
        },
    )
