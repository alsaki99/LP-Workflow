"""GET /api/manager/summary and /api/manager/engineer/{user_id} (handover Chunk 22)."""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException

from cadence.core.models import User
from cadence.rules.workitems import queue_for
from cadence.web.deps import AppContext, ctx, require_role
from cadence.web.queries import manager_summary, work_item_json

router = APIRouter(prefix="/api/manager", tags=["manager"])


@router.get("/summary", summary="Who has what, and where work is stuck")
def summary(user: User = Depends(require_role("manager", "admin")), c: AppContext = Depends(ctx)):
    view = c.view()
    s = manager_summary(view, c.cfg)
    return {
        "data_as_of": view.data_as_of.isoformat() if view.data_as_of else None,
        "data_is_stale": view.data_is_stale,
        "engineers": [asdict(r) for r in s.engineers],
        "court_by_market": s.court_by_market,
        "unassigned": s.unassigned,
        "exceptions_by_code": s.exceptions_by_code,
        "totals": s.totals,
        "pipeline": s.pipeline,
        "vendors": s.vendors,
    }


@router.get("/engineer/{user_id}", summary="One engineer's queue")
def engineer(
    user_id: str,
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    eng = c.cfg.users.get(user_id)
    if eng is None or "engineer" not in eng.roles:
        raise HTTPException(404, "No such engineer")
    view = c.view()
    acts = queue_for(eng, view.work_items, "actions")
    return {
        "user": {"id": eng.id, "name": eng.name},
        "total": len(acts),
        "items": [work_item_json(w, c.cfg) for w in acts],
    }
