"""Downloads for the current work list and an engineer's assigned jobs."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from cadence.core.models import User
from cadence.rules.workitems import queue_for
from cadence.web.deps import AppContext, ctx, current_user, require_role
from cadence.web.queries import QueueFilters, user_queue
from cadence.web.reporting import light_plan_csv, light_plan_response
from cadence.web.reporting import safe_cell as safe_cell
from cadence.web.views.completed import completed_work

router = APIRouter(include_in_schema=False)


@router.get("/export/assigned-light-plan.json")
def export_assigned_light_plan(
    user: User = Depends(require_role("engineer")),
    c: AppContext = Depends(ctx),
):
    view = c.view()
    keys = {
        item.job_key
        for tab in ("actions", "waiting")
        for item in queue_for(user, view.work_items, tab)
        if user.id in item.assignees or user.id in item.watchers
    }
    return light_plan_response(
        (view.effective[key] for key in keys), c.clock.now(), layout=c.cfg.layout
    )


@router.get("/export/queue.csv")
def export_queue(
    request: Request,
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    if request.query_params.get("tab") == "completed":
        return completed_work(request, user, c, download=True)
    f = QueueFilters.from_query(request.query_params)
    view = c.view()
    items = user_queue(user, view, c.cfg, f).items
    return light_plan_csv(
        (view.effective[item.job_key] for item in items), c.clock.now(), layout=c.cfg.layout
    )
