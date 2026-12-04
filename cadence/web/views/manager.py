"""GET /manager (handover Chunk 25)."""

from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request

from cadence.core.models import User
from cadence.core.vocab import COURTS
from cadence.web.deps import AppContext, ctx, require_role
from cadence.web.queries import manager_summary
from cadence.web.rendering import render

router = APIRouter(include_in_schema=False)
GRID_COURTS = ("engineer", "vendor", "permitting", "authority", "on_hold", "needs_look", "done")


@router.get("/manager")
def manager_page(
    request: Request,
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    s = manager_summary(c.view(), c.cfg)
    return render(
        request,
        "manager.html",
        {"s": s, "grid_courts": GRID_COURTS, "all_courts": COURTS},
    )


@router.get("/manager/engineer/{user_id}")
def engineer_page(
    user_id: str,
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    """Old address kept working: one engineer's list is the normal list, filtered."""
    from fastapi import HTTPException
    from fastapi.responses import RedirectResponse

    eng = c.cfg.users.get(user_id)
    if eng is None or "engineer" not in eng.roles:
        raise HTTPException(404)
    return RedirectResponse(f"/?{urlencode({'engineer': user_id})}", status_code=303)
