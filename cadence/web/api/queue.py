"""GET /api/me and GET /api/queue (handover Chunk 20)."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query

from cadence.core.models import User
from cadence.rules.workitems import visible_markets
from cadence.web.deps import AppContext, ctx, current_user
from cadence.web.queries import QueueFilters, markets_of, user_queue, work_item_json

router = APIRouter(prefix="/api", tags=["queue"])


@router.get("/me", summary="The signed-in user, their roles and markets")
def me(user: User = Depends(current_user), c: AppContext = Depends(ctx)):
    markets = visible_markets(user, markets_of(c.view(), c.cfg))
    return {
        "id": user.id,
        "name": user.name,
        "roles": user.roles,
        "markets": sorted(markets) if markets is not None else "all",
    }


@router.get("/queue", summary="Work items for the signed-in user, oldest first")
def queue(
    tab: Literal["actions", "waiting"] = "actions",
    market: str | None = None,
    vendor: str | None = None,
    action: str | None = None,
    stale: Literal["only", "hide", "all"] = "all",
    q: str | None = Query(None, description="Text in the job ID, town, vendor or permit number"),
    court: str | None = Query(None, description="Managers: any court. Others: within the tab"),
    stage: str | None = Query(None, description="One of the six route stops"),
    engineer: str | None = Query(None, description="Managers: one engineer's user ID"),
    project: str | None = Query(None, description="Job ID part 2, for example A01"),
    segment: str | None = Query(None, description="Job ID part 3; 4 finds 004"),
    section: str | None = Query(None, description="Job ID part 4; 1 finds 0001"),
    letter: str | None = Query(None, description="Job ID part 5, the permit letter"),
    limit: int | None = Query(None, ge=1, le=100000, description="Return at most this many items"),
    offset: int = Query(0, ge=0, description="Skip this many items first"),
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    view = c.view()
    f = QueueFilters.clean(
        tab, market, vendor, action, stale, q, court, stage, engineer,
        project, segment, section, letter,
    )  # fmt: skip
    r = user_queue(user, view, c.cfg, f)
    return {
        "data_as_of": view.data_as_of.isoformat() if view.data_as_of else None,
        "data_is_stale": view.data_is_stale,
        "tab": f.tab,
        "total": len(r.items),
        "tab_counts": r.tab_counts,
        "counts_by_action": r.counts_by_action,
        "offset": offset,
        "returned": len(r.items[offset : offset + limit] if limit else r.items[offset:]),
        "items": [
            work_item_json(w, c.cfg)
            for w in (r.items[offset : offset + limit] if limit else r.items[offset:])
        ],
    }
