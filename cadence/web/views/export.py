"""GET /export/queue.csv: the list you are looking at, as a spreadsheet (all pages, same filters)."""

from __future__ import annotations

import csv
import io

from fastapi import APIRouter, Depends, Response

from cadence.core.models import User, WorkItem
from cadence.core.vocab import COURT_LABELS
from cadence.rules.stages import STAGES
from cadence.web.deps import AppContext, ctx, current_user
from cadence.web.queries import QueueFilters, user_queue

router = APIRouter(include_in_schema=False)
COLUMNS = (
    "Job ID", "Market", "Project", "Segment", "Section", "Permit letter", "Vendor", "Municipality",
    "Engineering status", "Permit status", "Permit number", "With", "Waiting on", "What is needed",
    "Stop on the route", "Days waiting", "Days counted as", "Waiting is a minimum", "Stale",
    "Stale after (days)", "Assigned to", "Rule",
)  # fmt: skip
_STAGE = {s.id: s.label for s in STAGES}


def safe_cell(value) -> str:
    """Stop a spreadsheet from running a cell as a formula (CSV injection)."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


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
    ]  # fmt: skip


@router.get("/export/queue.csv")
def export_queue(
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
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    f = QueueFilters.clean(
        tab, market, vendor, action, stale, q, court, stage, engineer,
        project, segment, section, letter,
    )  # fmt: skip
    items = user_queue(user, c.view(), c.cfg, f).items
    names = {u.id: u.name for u in c.cfg.users.users.values()}
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(COLUMNS)
    for it in items:
        w.writerow([safe_cell(v) for v in row_for(it, names)])
    label = f.court or f.stage or f.tab
    filename = f"cadence-{label}-{c.clock.today().isoformat()}.csv"
    return Response(
        content="\ufeff" + buf.getvalue(),  # the BOM makes Excel read UTF-8 correctly
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
