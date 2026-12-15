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


@router.get(
    "/queue", summary="Work items for the signed-in user: Priority One first, then oldest first"
)
def queue(
    tab: Literal["actions", "waiting"] = "actions",
    market: str | None = None,
    vendor: str | None = None,
    action: str | None = None,
    stale: Literal["only", "hide", "all"] = "all",
    priority: Literal["only", "hide"] | None = Query(
        None, description="only: Priority One jobs. hide: everything else"
    ),
    q: str | None = Query(None, description="Text in the job ID, town, vendor or permit number"),
    court: str | None = Query(None, description="Managers: any court. Others: within the tab"),
    stage: str | None = Query(None, description="One of the six route stops"),
    engineer: str | None = Query(None, description="Managers: one engineer's user ID"),
    project: str | None = Query(None, description="Job ID part 2, for example A01"),
    segment: str | None = Query(None, description="Job ID part 3; 4 finds 004"),
    section: str | None = Query(None, description="Job ID part 4; 1 finds 0001"),
    letter: str | None = Query(None, description="Job ID part 5, the permit letter"),
    permitting: str | None = Query(None, description="A permitting member's user ID"),
    status: str | None = Query(None, description="Engineering status, as LP-Workflow sees it"),
    permit: str | None = Query(None, description="Permit status"),
    town: str | None = Query(None, description="Municipality, exactly"),
    decision: str | None = Query(None, description="pending, contradicted or any"),
    reeng: str | None = Query(None, description="Re-engineering: open or any"),
    older: int | None = Query(None, ge=0, description="Waiting longer than this many days"),
    received_from: str | None = Query(
        None, description="Engineering received on or after (YYYY-MM-DD)"
    ),
    received_to: str | None = Query(
        None, description="Engineering received on or before (YYYY-MM-DD)"
    ),
    assigned: str | None = Query(None, description="none (nobody holds it) or reassigned"),
    limit: int | None = Query(None, ge=1, le=100000, description="Return at most this many items"),
    offset: int = Query(0, ge=0, description="Skip this many items first"),
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    view = c.view()
    f = QueueFilters.clean(
        tab=tab, market=market, vendor=vendor, action=action, stale=stale, priority=priority, q=q, court=court,
        stage=stage, engineer=engineer, project=project, segment=segment, section=section,
        letter=letter, permitting=permitting, status=status, permit=permit, town=town,
        decision=decision, reeng=reeng, older=older, received_from=received_from,
        received_to=received_to, assigned=assigned,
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
