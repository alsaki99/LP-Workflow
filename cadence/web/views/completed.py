"""Reports of engineering approvals and redline returns from the decision log."""

from __future__ import annotations

from collections import Counter, defaultdict

from fastapi import HTTPException, Request

from cadence.core.clock import BUSINESS_TZ
from cadence.core.models import User
from cadence.rules.workitems import can_view_item
from cadence.web.deps import AppContext, RoleRequired
from cadence.web.queries import QueueFilters, markets_of, page_number, paginate, user_queue
from cadence.web.rendering import render
from cadence.web.reporting import (
    light_plan_csv,
    report_date,
    report_params,
    wants_csv,
    wants_xlsx,
    xlsx_response,
)
from cadence.workflow.model import ACTION_PAST, APPROVE, SEND_BACK, Decision


def _totals(decisions: list[Decision]) -> dict[str, int]:
    counts = Counter(d.action for d in decisions)
    return {
        "total_reviews": len(decisions),
        "approved": counts[APPROVE],
        "sent_back": counts[SEND_BACK],
        "total_jobs": len({d.objectid for d in decisions}),
    }


def completed_work(request: Request, user: User, c: AppContext, *, download: bool = False):
    if not user.has_role("engineer"):
        raise RoleRequired(("engineer",))
    return _completed_report(request, user, c, {user.id: user.name}, download=download)


def team_completed_work(request: Request, user: User, c: AppContext):
    engineers = sorted(c.cfg.users.with_role("engineer"), key=lambda u: (u.name.casefold(), u.id))
    names = Counter(u.name.casefold() for u in engineers)
    labels = {
        u.id: u.name if names[u.name.casefold()] == 1 else f"{u.name} ({u.id})" for u in engineers
    }
    return _completed_report(request, user, c, labels, team=True)


def _completed_report(
    request: Request,
    user: User,
    c: AppContext,
    reviewers: dict[str, str],
    *,
    team: bool = False,
    download: bool = False,
):
    field_names = ("engineer", "start", "end") if team else ("start", "end")
    params = report_params(request, *field_names)
    engineer = params.get("engineer")
    start, end = report_date(params.get("start")), report_date(params.get("end"))
    error = None
    if engineer and engineer not in reviewers:
        error = "Choose an engineer from the list."
    elif ("start" in params and start is None) or ("end" in params and end is None):
        error = "Enter valid dates for the review period."
    elif start is not None and end is not None and start > end:
        error = "The through date must be on or after the from date."
    download = download or wants_csv(request)
    workbook = wants_xlsx(request) or (download and request.query_params.get("report") == "totals")
    if error and (download or workbook):
        raise HTTPException(status_code=400, detail=error)

    selected = {engineer: reviewers[engineer]} if engineer in reviewers else reviewers
    view = c.view()
    markets = markets_of(view, c.cfg)
    jobs = {w.objectid: w for w in view.work_items if can_view_item(user, w, markets)}
    rows = []
    if not error:
        from cadence.workflow.management import voided_decisions

        voided = voided_decisions(view.records)
        for decision in view.records.decisions:
            if (
                decision.id in voided
                or decision.decided_by not in selected
                or decision.action not in (APPROVE, SEND_BACK)
            ):
                continue
            decided = decision.decided_at.astimezone(BUSINESS_TZ)
            day = decided.date()
            if (start and day < start) or (end and day > end):
                continue
            rows.append((decision, decided, jobs.get(decision.objectid)))
        rows.sort(key=lambda row: (row[0].decided_at, row[0].id), reverse=True)

    engineer_totals = []
    if team:
        by_engineer: dict[str, list[Decision]] = defaultdict(list)
        for d, _, _ in rows:
            by_engineer[d.decided_by].append(d)
        engineer_totals = [
            {"id": uid, "name": name, **_totals(by_engineer[uid])} for uid, name in selected.items()
        ]
        if workbook and request.query_params.get("report") == "totals":
            return xlsx_response(
                "lp-workflow-completed-work-totals.xlsx",
                ("Engineer", "Reviews recorded", "Approved", "Sent back", "Jobs reviewed"),
                (
                    (r["name"], r["total_reviews"], r["approved"], r["sent_back"], r["total_jobs"])
                    for r in engineer_totals
                ),
            )

    if download and not workbook:
        keys = {job.job_key for _, _, job in rows if job is not None}
        return light_plan_csv(
            (item for key, item in view.effective.items() if key in keys),
            c.clock.now(),
            layout=c.cfg.layout,
        )

    if workbook:
        columns = (
            "Job ID",
            "Project name",
            "Market",
            "Decision",
            "Decision time (Eastern)",
            "Reason",
        )
        return xlsx_response(
            "lp-workflow-completed-work.xlsx" if team else "lp-workflow-my-completed-work.xlsx",
            ("Engineer", *columns) if team else columns,
            (
                (
                    *((reviewers[d.decided_by],) if team else ()),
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
    report_fields = [("start", "Decided from", "date"), ("end", "Decided through", "date")]
    if team:
        report_fields.insert(0, ("engineer", "Engineer", list(reviewers.items())))
    return render(
        request,
        "completed_work.html",
        {
            "rows": page_rows,
            "page": page,
            "pages": pages,
            **_totals([d for d, _, _ in rows]),
            "team_view": team,
            "reviewers": reviewers,
            "engineer_totals": engineer_totals,
            "action_labels": ACTION_PAST,
            "report_fields": report_fields,
            "report_params": params,
            "report_keep": {} if team else {"tab": "completed"},
            "tab_counts": {} if team else user_queue(user, view, c.cfg, QueueFilters()).tab_counts,
            "error": error,
        },
        status=400 if error else 200,
    )
