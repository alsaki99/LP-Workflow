"""Downloads for the current work list and an engineer's assigned jobs."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from cadence.core.models import User, WorkItem
from cadence.core.vocab import COURT_LABELS
from cadence.rules.stages import STAGES
from cadence.rules.workitems import queue_for
from cadence.web.deps import AppContext, ctx, current_user, require_role
from cadence.web.queries import QueueFilters, user_queue
from cadence.web.reporting import csv_response, light_plan_response
from cadence.web.reporting import safe_cell as safe_cell
from cadence.web.views.completed import completed_work

router = APIRouter(include_in_schema=False)
COLUMNS = (
    "Job ID", "Market", "Project", "Segment", "Section", "Permit letter", "Vendor", "Municipality",
    "Engineering status", "Permit status", "Permit number", "With", "Waiting on", "What is needed",
    "Stop on the route", "Days waiting", "Days counted as", "Waiting is a minimum", "Late",
    "Late after (days)", "Assigned to", "Rule",
    "Redline return due", "Vendor promised date", "Project name",
)  # fmt: skip
_STAGE = {s.id: s.label for s in STAGES}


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
    }
    return light_plan_response((view.effective[key] for key in keys), c.clock.now())


def row_for(w: WorkItem, names: dict[str, str]) -> list:
    people = w.assignees or w.watchers
    return [
        w.job_key, w.market, w.project, w.segment, w.section, w.permit_letter, w.vendor,
        w.municipality, w.status, w.permit_status, w.permit_number,
        COURT_LABELS.get(w.court, w.court), w.waiting_on, w.action, _STAGE.get(w.stage or "", "Complete" if w.stage == "complete" else ""),
        "" if w.age_days is None else w.age_days,
        "Business days" if w.age_unit == "business_days" else "Calendar days",
        "Yes" if w.age_is_at_least else "No",
        "Yes" if w.is_stale else "No", "" if w.stale_days is None else w.stale_days,
        "; ".join(names.get(p, p) for p in people), w.rule_id or "",
        w.redline_due, w.vendor_forecast, w.project_title,
    ]  # fmt: skip


@router.get("/export/queue.csv")
def export_queue(
    request: Request,
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    if request.query_params.get("tab") == "completed":
        return completed_work(request, user, c, download=True)
    f = QueueFilters.from_query(request.query_params)
    items = user_queue(user, c.view(), c.cfg, f).items
    names = {u.id: u.name for u in c.cfg.users.users.values()}
    label = f.court or f.stage or f.tab
    filename = f"cadence-{label}-{c.clock.today().isoformat()}.csv"
    return csv_response(filename, COLUMNS, (row_for(item, names) for item in items))
