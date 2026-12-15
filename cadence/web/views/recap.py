"""The exact period and scope linked from each engineer's recap."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from cadence.core.models import User
from cadence.digest.builder import recap_activity
from cadence.digest.runner import completed_period, recap_window
from cadence.web.deps import AppContext, ctx, require_role
from cadence.web.queries import page_number, paginate
from cadence.web.rendering import render
from cadence.web.reporting import light_plan_csv, report_date, wants_csv, wants_xlsx, xlsx_response

router = APIRouter(include_in_schema=False)


@router.get("/recap")
def recap(
    request: Request,
    day: str = "",
    user: User = Depends(require_role("engineer")),
    c: AppContext = Depends(ctx),
):
    view = c.view()
    if not view.workflow_owned:
        raise HTTPException(409, "The recorded recap requires initial-import mode.")
    cutoff = c.settings.digest_cutoff_hour
    selected = report_date(day) if day else completed_period(c.clock.now(), cutoff)
    if selected is None or selected > c.clock.today() or selected.weekday() > 4:
        raise HTTPException(400, "Choose a weekday today or earlier.")
    start, end = recap_window(selected, cutoff)
    rows = recap_activity(user, view, (start, end))
    if wants_csv(request):
        keys = dict.fromkeys(r["job"].job_key for r in rows)
        return light_plan_csv((view.effective[key] for key in keys), c.clock.now())
    if wants_xlsx(request):
        return xlsx_response(
            "lp-flow-recap.xlsx",
            ("Job", "Event", "Reference", "Received Eastern", "Recorded Eastern"),
            (
                (r["job"].job_key, r["label"], r["reference"], r["received_at"], r["recorded_at"])
                for r in rows
            ),
        )
    visible, page, pages = paginate(rows, page_number(request.query_params.get("page")))
    return render(
        request,
        "recap.html",
        dict(
            rows=visible,
            start=start,
            end=end,
            total=len(rows),
            params={"day": selected.isoformat()},
            page=page,
            pages=pages,
        ),
    )
