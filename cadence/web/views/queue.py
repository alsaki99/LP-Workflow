"""GET / : My list (handover Chunk 23)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse

from cadence.core.models import User
from cadence.core.vocab import ENG_STATUSES, PERMIT_STATUSES
from cadence.rules.stages import STAGES
from cadence.web.deps import AppContext, ctx, current_user, optional_user
from cadence.web.queries import (
    QueueFilters,
    markets_of,
    page_number,
    paginate,
    queue_summary,
    user_queue,
)
from cadence.web.rendering import render

router = APIRouter(include_in_schema=False)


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
    if user.sees_everything and not request.query_params and not user.has_role("engineer"):
        return RedirectResponse("/manager", status_code=303)
    view = c.view()
    f = QueueFilters.from_query(request.query_params)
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
            )
            or f.more,
            "eng_statuses": ENG_STATUSES,
            "permit_statuses": PERMIT_STATUSES,
            "saved_views": saved_views_for(c, user),
            "names": {u.id: u.name for u in c.cfg.users.users.values()},
        },
    )
