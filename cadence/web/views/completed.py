"""The signed-in engineer's recorded approvals and redline returns."""

from __future__ import annotations

from collections import Counter

from fastapi import HTTPException, Request

from cadence.core.clock import BUSINESS_TZ
from cadence.core.models import User
from cadence.rules.workitems import can_view_item
from cadence.web.deps import AppContext, RoleRequired
from cadence.web.queries import QueueFilters, markets_of, page_number, paginate, user_queue
from cadence.web.rendering import render
from cadence.web.reporting import csv_response, report_date, report_params, wants_csv
from cadence.workflow.model import ACTION_PAST, APPROVE, SEND_BACK


def completed_work(request: Request, user: User, c: AppContext, *, download: bool = False):
    if not user.has_role("engineer"):
        raise RoleRequired(("engineer",))

    params = report_params(request, "start", "end")
    start, end = report_date(params.get("start")), report_date(params.get("end"))
    error = None
    if ("start" in params and start is None) or ("end" in params and end is None):
        error = "Enter valid dates for the review period."
    elif start is not None and end is not None and start > end:
        error = "The through date must be on or after the from date."
    if error and (download or wants_csv(request)):
        raise HTTPException(status_code=400, detail=error)

    view = c.view()
    markets = markets_of(view, c.cfg)
    jobs = {w.objectid: w for w in view.work_items if can_view_item(user, w, markets)}
    rows = []
    if not error:
        for decision in view.records.decisions:
            if decision.decided_by != user.id or decision.action not in (APPROVE, SEND_BACK):
                continue
            decided = decision.decided_at.astimezone(BUSINESS_TZ)
            if (start and decided.date() < start) or (end and decided.date() > end):
                continue
            rows.append((decision, decided, jobs.get(decision.objectid)))
        rows.sort(key=lambda row: (row[0].decided_at, row[0].id), reverse=True)

    if download or wants_csv(request):
        return csv_response(
            "lp-workflow-my-completed-work.csv",
            ("Job ID", "Project name", "Market", "Decision", "Decision time (Eastern)", "Reason"),
            (
                (
                    d.job_key,
                    job.project_title if job else None,
                    d.market,
                    ACTION_PAST[d.action],
                    decided.isoformat(timespec="seconds"),
                    d.reason_text or d.reason_code,
                )
                for d, decided, job in rows
            ),
        )

    page_rows, page, pages = paginate(rows, page_number(request.query_params.get("page")))
    totals = Counter(d.action for d, _, _ in rows)
    return render(
        request,
        "completed_work.html",
        {
            "rows": page_rows,
            "page": page,
            "pages": pages,
            "total_reviews": len(rows),
            "total_jobs": len({d.objectid for d, _, _ in rows}),
            "approved": totals[APPROVE],
            "sent_back": totals[SEND_BACK],
            "action_labels": ACTION_PAST,
            "report_fields": (
                ("start", "Decided from", "date"),
                ("end", "Decided through", "date"),
            ),
            "report_params": params,
            "report_keep": {"tab": "completed"},
            "tab_counts": user_queue(user, view, c.cfg, QueueFilters()).tab_counts,
            "error": error,
        },
        status=400 if error else 200,
    )
