"""The manager's weekly review, based on the same events as Completed Work."""

from __future__ import annotations

import statistics
from collections import Counter
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder

from cadence.core.clock import BUSINESS_TZ
from cadence.core.models import User
from cadence.normalize.normalizer import to_light_plan_row
from cadence.rules.aging import business_days_between
from cadence.rules.stages import STAGES
from cadence.web.deps import AppContext, ctx, require_role
from cadence.web.queries import page_number, paginate
from cadence.web.rendering import render
from cadence.web.reporting import (
    choices,
    light_plan_csv,
    report_date,
    report_params,
    wants_csv,
    wants_xlsx,
    xlsx_sections,
)
from cadence.workflow.management import (
    event_history,
    latest_events,
    pending_corrections,
    verification_status,
)
from cadence.workflow.weekly import pilot_activity, review_backlog

router = APIRouter(include_in_schema=False)
MANAGER = require_role("manager", "admin")
MEASURES = {
    "opening": "Opening backlog",
    "movement": "Backlog movements",
    "closing": "Closing backlog",
    "reviews": "Reviews completed",
    "approved": "Approvals",
    "returned": "Returns",
    "late": "Overdue now",
    "receipts": "New receipts",
    "timed": "Timed reviews",
    "permit_rejections": "Permit rejections",
    "construction": "Construction returns",
    "escalations": "Open escalations",
    "repeat_returns": "Repeat redlines",
    "commitments": "Vendor commitments",
    "manual_entry": "Awaiting Light Plan entry",
}


@router.get("/api/manager/weekly")
@router.get("/performance/weekly")
def weekly(request: Request, _: User = Depends(MANAGER), c: AppContext = Depends(ctx)):
    view = c.view()
    if not view.workflow_owned:
        if request.url.path.startswith("/api/"):
            raise HTTPException(409, "Use Team performance for recurring export history.")
        return render(
            request,
            "error.html",
            {
                "title": "The weekly review is not available in this mode",
                "message": "The weekly review reads the work recorded in LP Flow from the first "
                "import onward, so it needs the initial-import pilot mode. This site is "
                "tracking recurring exports instead, and Team performance already shows "
                "that history.",
                "action_href": "/performance",
                "action_label": "Open Team performance",
            },
        )
    params = report_params(
        request, "start", "end", "market", "engineer", "vendor", "priority", "stage", "metric"
    )
    end = report_date(params.get("end")) or c.clock.today()
    start = report_date(params.get("start")) or (end - timedelta(days=end.weekday()))
    if (
        any(name in params and not report_date(params[name]) for name in ("start", "end"))
        or start > end
        or end > c.clock.today()
    ):
        raise HTTPException(400, "Choose a valid period ending today or earlier.")
    params |= {"start": start.isoformat(), "end": end.isoformat()}
    report = weekly_report(view, c.cfg, start, end, params)
    if request.url.path.startswith("/api/"):
        return jsonable_encoder(report)
    keys = report["keys"]
    if wants_csv(request):
        return light_plan_csv(
            (view.effective[key] for key in sorted(keys) if key in view.effective),
            c.clock.now(),
            layout=c.cfg.layout,
        )
    if wants_xlsx(request):
        return workbook(report)
    visible, page, pages = paginate(report["detail"], page_number(request.query_params.get("page")))
    return render(
        request,
        "weekly.html",
        report
        | dict(
            rows=visible,
            page=page,
            pages=pages,
            params=params,
            measures=MEASURES,
            fields=[
                ("start", "From", "date"),
                ("end", "Through", "date"),
                ("market", "Market", choices(w.market for w in view.work_items)),
                ("engineer", "Engineer", report["engineer_choices"]),
                ("vendor", "Vendor", choices(w.vendor for w in view.work_items)),
                ("priority", "Priority", [("1", "Priority One")]),
                ("stage", "Current stage", [(s.id, s.label) for s in STAGES]),
            ],
        ),
    )


def _review_details(r) -> str:
    """One line for a review row. An approval's permit outcome happened later, so say so; the reason
    category belongs to send-backs, and only a send-back without one is Unclassified."""
    parts = [r.reference] if r.reference else []
    if r.kind == "send_back":
        parts.append(r.reason or "Unclassified")
    elif r.permit_outcome:
        parts.append(f"Later: {r.permit_outcome.lower()}")
    return " — ".join(parts)


def weekly_report(view, cfg, start, end, params):
    activity = pilot_activity(view, cfg)
    jobs = view.by_key
    market, engineer, vendor = (params.get(key) for key in ("market", "engineer", "vendor"))
    priority = params.get("priority") == "1"
    stage = params.get("stage")
    eligible = {key for key, job in jobs.items() if not stage or job.stage == stage}
    movements = [m for m in activity.movements if m.key in eligible]
    opening, closing, flow = review_backlog(
        movements, start, end, engineer=engineer, market=market, vendor=vendor, priority=priority
    )
    reviews = [
        r
        for r in activity.reviews
        if start <= r.on <= end
        and r.job_key in eligible
        and (not market or r.market == market)
        and (not vendor or r.vendor == vendor)
        and (not engineer or r.by == engineer)
        and (not priority or r.priority)
    ]
    samples = {}
    holidays = cfg.rules.holidays
    target = cfg.kpis["review_days"] if cfg.kpis else 2
    for index, r in enumerate(reviews):
        if r.received_on and r.received_on <= r.on:
            samples[index] = business_days_between(r.received_on, r.on, holidays)
    on_time = sum(value <= target for value in samples.values())
    names = {u.id: u.name for u in cfg.users.with_role("engineer")}
    names.update({r.by: names.get(r.by, r.by) for r in activity.reviews if r.by})
    counts = Counter(r.by for r in reviews)
    totals = {
        "opening": len(opening),
        "closing": len(closing),
        "entries": sum(
            delta > 0 or delta == 0 and m.event == "submit_drawings" for m, delta in flow
        ),
        "exits": sum(delta < 0 or delta == 0 and m.event == "submit_drawings" for m, delta in flow),
        "reviews": len(reviews),
        "approved": sum(r.kind == "approve" for r in reviews),
        "returned": sum(r.kind == "send_back" for r in reviews),
        "jobs_reviewed": len({r.objectid for r in reviews}),
        "on_time": on_time,
        "timed": len(samples),
        "unknown": len(reviews) - len(samples),
        "median": statistics.median(samples.values()) if samples else None,
        "permit_rejections": sum(r.permit_outcome == "Permit Rejected" for r in reviews),
    }
    current = []
    for job in jobs.values():
        if (
            job.job_key not in eligible
            or (market and job.market != market)
            or (vendor and job.vendor != vendor)
        ):
            continue
        if engineer and engineer != (job.assignees or job.watchers or [None])[0]:
            continue
        if not priority or job.priority_one:
            current.append(job)
    late = [w for w in current if w.is_stale and w.court == "engineer"]
    current_keys = {w.job_key for w in current}
    directory = {u.id: u.name for u in cfg.users.users.values()}
    ledger = latest_events(view.records, "reconcile")
    created = latest_events(view.records, "local_job")
    corrections = {}
    for event in event_history(view.records, "correction"):
        corrections.setdefault(event.subject, []).append(event)
    manual_entry = []
    for job in current:
        key = job.job_key
        if pending_corrections(corrections.get(key, [])):
            continue
        opening_row, effective_row = view.items[key], view.effective[key]
        changed = opening_row != effective_row and (
            to_light_plan_row(opening_row) != to_light_plan_row(effective_row)
        )
        if not (changed or key in ledger or key in created):
            continue
        _, status = verification_status(
            view, job, ledger.get(key), has_changes=changed, is_local=key in created
        )
        if status == "Awaiting manual entry":
            manual_entry.append((key, None, status, job.waiting_on, None, None, None))
    # An action whose job is already done or cancelled has no obligation left to show.
    actions = [
        e
        for e in latest_events(view.records, "followup").values()
        if e.context["job"] in current_keys
        and e.context["state"] != "closed"
        and jobs[e.context["job"]].court not in ("done", "excluded")
    ]
    current_objects = {w.objectid for w in current}
    issues = [i for i in view.all_issues if i.objectid in current_objects]
    reviews_detail = [
        (
            r.job_key,
            r.on.isoformat(),
            r.kind.replace("_", " ").capitalize(),
            names.get(r.by, r.by),
            r.received_on.isoformat() if r.received_on else None,
            samples.get(i),
            _review_details(r),
        )
        for i, r in enumerate(reviews)
    ]
    movement_detail = [
        (
            m.key,
            m.day.isoformat(),
            m.event.replace("_", " ").capitalize(),
            names.get(m.before, m.before) if delta < 0 else names.get(m.after, m.after),
            None,
            None,
            "Entered and exited" if delta == 0 else "Entered" if delta > 0 else "Exited",
        )
        for m, delta in flow
    ]

    def backlog_details(source, label):
        return [
            (key, None, label, names.get(m.after, m.after), None, None, None)
            for key, m in source.items()
        ]

    details = {
        "reviews": reviews_detail,
        "approved": [row for row in reviews_detail if row[2] == "Approve"],
        "returned": [row for row in reviews_detail if row[2] == "Send back"],
        "repeat_returns": [
            row for row, review in zip(reviews_detail, reviews, strict=True) if review.repeat_return
        ],
        "opening": backlog_details(opening, "Opening review backlog"),
        "closing": backlog_details(closing, "Closing review backlog"),
        "movement": movement_detail,
        "receipts": [row for row in movement_detail if row[2] == "Submit drawings"],
        "timed": [row for i, row in enumerate(reviews_detail) if i in samples],
        "permit_rejections": [
            row
            for row, review in zip(reviews_detail, reviews, strict=True)
            if review.permit_outcome == "Permit Rejected"
        ],
        "construction": [
            (
                m.key,
                m.day.isoformat(),
                m.event.capitalize(),
                names.get(m.after, m.after),
                None,
                None,
                None,
            )
            for m in movements
            if start <= m.day <= end
            and m.key in current_keys
            and m.event in ("Construction field change", "Construction supplement rejected")
        ],
        "escalations": [
            (
                e.context["job"],
                e.recorded_at.astimezone(BUSINESS_TZ).date().isoformat(),
                "Escalated",
                names.get(e.context["owner"], e.context["owner"]),
                None,
                None,
                e.context["outcome"],
            )
            for e in actions
            if e.context["state"] == "escalated"
        ],
        "late": [
            (
                w.job_key,
                None,
                "Overdue now",
                directory.get(w.assignees[0]) if w.assignees else None,
                None,
                w.age_days,
                None,
            )
            for w in late
        ],
        "manual_entry": manual_entry,
    }
    commitments = [
        f
        for f in view.records.forecasts
        if f.job_key in current_keys and start <= f.entered_at.astimezone(BUSINESS_TZ).date() <= end
    ]
    deliveries = {d.id: d for d in view.records.deliveries}
    events = [
        e
        for e in event_history(view.records, "followup")
        if e.recorded_at.astimezone(BUSINESS_TZ).date() <= end
    ]
    followups = {e.subject: e for e in events}
    promises = []
    for event in events:
        data = event.context
        if (
            data["job"] not in current_keys
            or data["kind"] != "return"
            or event.action not in ("create", "promise")
            or not data.get("promise")
            or not start <= event.recorded_at.astimezone(BUSINESS_TZ).date() <= end
        ):
            continue
        final = followups[event.subject].context
        matched = deliveries.get(final.get("delivery_id"))
        actual = matched.received_at.astimezone(BUSINESS_TZ).date().isoformat() if matched else None
        if data["promise"] in final["misses"]:
            result = "Missed"
        elif actual:
            result = "Met" if actual <= data["promise"] else "Missed"
        elif final["state"] == "closed":
            result = "Closed without a matching revision"
        else:
            result = "Overdue" if data["promise"] < end.isoformat() else "Awaiting revision"
        promises.append(
            (
                data["job"],
                data["promise"],
                event.recorded_at.astimezone(BUSINESS_TZ).isoformat(),
                event.actor,
                data["party"],
                data["revision"],
                actual,
                result,
            )
        )
    commitment_rows = [
        (
            f.job_key,
            f.forecast_on.isoformat(),
            f.entered_at.astimezone(BUSINESS_TZ).isoformat(),
            f.entered_by,
            None,
            None,
            None,
            "Forecast recorded",
        )
        for f in commitments
    ] + promises
    details["commitments"] = [
        (
            job,
            entered[:10],
            outcome,
            directory.get(owner, owner),
            arrived,
            None,
            ", ".join(part for part in (f"Promised {promise}", vendor, revision) if part),
        )
        for job, promise, entered, owner, vendor, revision, arrived, outcome in commitment_rows
    ]
    metric = params.get("metric", "reviews")
    if metric not in details:
        raise HTTPException(400, "Unknown performance measure.")
    detail = details[metric]
    return dict(
        totals=totals,
        start=start,
        end=end,
        target=target,
        detail=detail,
        metric=metric,
        keys=sorted({row[0] for row in detail}),
        late_count=len(late),
        current_open=sum(w.court not in ("done", "excluded") for w in current),
        detail_counts={name: len(rows) for name, rows in details.items()},
        by_engineer=[
            (name, counts[uid])
            for uid, name in sorted(names.items(), key=lambda p: p[1])
            if not engineer or uid == engineer
        ],
        engineer_choices=sorted(names.items(), key=lambda p: p[1]),
        pre_cutover=view.data_as_of is None
        or start < view.data_as_of.astimezone(BUSINESS_TZ).date(),
        partial=end.weekday() < 6,
        reviews=reviews_detail,
        movements=movement_detail,
        commitments=commitment_rows,
        issues=[(i.job_id, i.code, i.message) for i in issues],
        actions=[
            (
                e.context["job"],
                directory.get(e.context["owner"], e.context["owner"]),
                e.context["next_check"],
                e.context["outcome"],
                e.subject,
            )
            for e in actions
        ],
    )


def workbook(report):
    columns = ("Job", "Day", "Event", "Person", "Received", "Business days", "Details")
    return xlsx_sections(
        "lp-flow-weekly-review.xlsx",
        ("Summary", ("Measure", "Value"), list(report["totals"].items())),
        ("Reviews", columns, report["reviews"]),
        ("Backlog movements", columns, report["movements"]),
        (
            "Vendor commitments",
            ("Job", "Promise", "Recorded", "By", "Vendor", "Revision", "Arrived", "Outcome"),
            report["commitments"],
        ),
        ("Exceptions", ("Job", "Code", "Details"), report["issues"]),
        (
            "Assigned actions",
            ("Job", "Owner", "Next check", "Outcome", "Follow-up"),
            report["actions"],
        ),
    )
