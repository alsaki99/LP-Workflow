"""GET /items/{job_key} and GET /exceptions (handover Chunk 24)."""

from __future__ import annotations

import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from urllib.parse import parse_qsl, quote, urlencode, urlparse

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from cadence.core.clock import BUSINESS_TZ
from cadence.core.models import User
from cadence.core.vocab import COURT_LABELS, EXCEPTION_CODES
from cadence.files.samples import SAMPLE_LABELS
from cadence.format import fmt_due, fmt_due_at
from cadence.rules.aging import due_at, due_date, end_of_business
from cadence.rules.config import AppConfig
from cadence.rules.workitems import waiting_on
from cadence.store import job_files
from cadence.store.convert import row_to_record
from cadence.store.tables import SnapshotRecord
from cadence.web.changes import SAVED_LABEL, build_job_changes, workbook_sections
from cadence.web.deps import AccessDenied, AppContext, ctx, current_user, require_role
from cadence.web.queries import (
    Forbidden,
    NotFound,
    board_neighbours,
    item_detail,
    list_exceptions,
    neighbours,
    page_number,
    paginate,
    redline_due,
)
from cadence.web.rendering import render
from cadence.web.reporting import (
    choices,
    light_plan_csv,
    matches,
    report_date,
    report_params,
    wants_csv,
    wants_xlsx,
    xlsx_response,
    xlsx_sections,
)
from cadence.workflow.logic import decision_result, group_files
from cadence.workflow.model import CONSTRUCTION_KINDS, DRAWINGS, FLAG_LABELS, REVIEW_STARTED

router = APIRouter(include_in_schema=False)

BACK_LABELS = {
    "/": "results",
    "/queue": "results",
    "/manager": "the team page",
    "/manager/completed": "completed work",
    "/board": "the workload board",
    "/exceptions": "exceptions",
    "/lessons": "lessons",
    "/find": "search results",
    "/todo": "the to-do list",
    "/reengineering": "re-engineering",
}


def back_link(request: Request, list_path: str = "/", *, return_to: str = "") -> dict:
    """Where the person came from, so Back returns to the same tab, filters and page.
    Only same-site pages from a fixed list are honoured; anything else falls back to the list."""
    default = {"url": list_path, "label": "results", "path": list_path, "query": {}}
    ref = return_to or request.query_params.get("from") or request.headers.get("referer", "")
    try:
        u = urlparse(ref)
    except ValueError:
        return default
    if (
        not ref
        or ref.startswith("//")
        or (u.netloc and u.netloc != request.url.netloc)
        or u.path not in BACK_LABELS
    ):
        return default
    query = dict(parse_qsl(u.query, keep_blank_values=False))
    if u.path == "/" and not query:
        return default
    url = u.path + (f"?{urlencode(query)}" if query else "")
    label = BACK_LABELS[u.path]
    if u.path in ("/", "/queue") and query.get("tab") == "completed":
        label = "my completed work"
    return {"url": url, "label": label, "path": u.path, "query": query}


KEY_DATES = (
    ("engineering_in_progress", "Engineering in progress"),
    ("engineering_received", "Engineering received"),
    ("internal_redline", "Internal redline"),
    ("engineering_approved", "Engineering approved"),
    ("estimated_issued", "Estimated issued"),
    ("as_builts_received", "As-builts received"),
    ("engineering_on_hold", "On hold"),
    ("engineering_cancelled", "Cancelled"),
    ("last_edited_date", "Last edited in LP"),
)

JOB_HISTORY_SECTIONS = (
    ("activity", "Workflow activity"),
    ("revisions", "Revisions"),
    ("related", "Related Light Plan rows"),
)


def _history_data(data: dict, params: dict) -> dict:
    names = data["names"]
    start, end = report_date(params.get("start")), report_date(params.get("end"))

    def include(section, when, *values):
        day = when.astimezone(BUSINESS_TZ).date() if isinstance(when, datetime) else when
        return (
            params.get("section", section) == section
            and (not start or (day and day >= start))
            and (not end or (day and day <= end))
            and matches(params.get("q"), *values)
        )

    revisions = [
        (len(data["events"]) - index, e)
        for index, e in enumerate(data["events"])
        if include(
            "revisions", e.occurred_on, e.kind.replace("_", " "), e.field, e.old_value, e.new_value
        )
    ]
    return {
        "timeline": [
            r
            for r in data["timeline"]
            if include(
                "activity",
                r["at"],
                r["what"],
                names.get(r["by"], r["by"]),
                r.get("sub"),
                r.get("detail"),
                fmt_due_at(r.get("due")) if r.get("due") else None,
                r.get("forecast"),
            )
        ],
        "events": [e for _, e in revisions],
        "revisions": revisions,
        "superseded": [
            r
            for r in data["superseded"]
            if include(
                "related", r["last_edited_date"], r["objectid"], r["status"], r["permit_status"]
            )
        ],
    }


def _changes_export(job_changes, view, c: AppContext):
    def who(uid):
        person = c.cfg.users.get(uid) if uid else None
        return person.name if person else (uid or "")

    decisions = list(view.decisions.get(job_changes.job_key, []))
    scope = f"One job, {job_changes.job_key}, with every decision recorded on it."
    return xlsx_sections(
        "lp-flow-job-changes.xlsx",
        *workbook_sections(
            [job_changes], decisions, scope, c.settings.base_url, who, c.clock.now()
        ),
    )


def _job_export(data: dict, workflow_owned: bool):
    w, item, names = data["work_item"], data["item"], data["names"]
    record = data["effective"] if workflow_owned else item
    escalation = data["escalation"]
    info = (
        ("Job ID", w.job_key),
        ("Project", w.project_title),
        ("Market", w.market),
        ("Vendor", w.vendor),
        ("Town", item.municipality),
        ("With", w.court),
        ("Waiting on", w.waiting_on),
        ("Next step", w.action),
        ("Reason", data["why"]),
        ("Engineering status", record.status),
        ("Permit status", record.permit_status),
        ("Permit number", item.permit_number),
        ("Rule", w.rule_id),
        ("Waiting days", w.age_days),
        ("Age unit", w.age_unit),
        ("Late after (days)", w.stale_days),
        ("Late", w.is_stale),
        ("Redline due", fmt_due(w) if w.redline_due else None),
        ("Vendor forecast", w.vendor_forecast),
        ("Engineers", "; ".join(name for _, name in data["assignees"])),
        ("Watching engineers", "; ".join(name for _, name in data["watchers"])),
        ("Permitting", "; ".join(names.get(person, person) for person in w.permitting_assignees)),
        ("Build type", item.build_type),
        ("Route type", item.ug_route_type),
        ("Distance (ft)", item.total_distance_ft),
        ("Object ID", item.objectid),
        ("In this state since", record.first_seen_in_state),
        ("Engineering notes", item.engineering_notes),
        ("Redline summary", item.redline_summary),
        ("Re-engineering stage", w.escalation_stage),
        (
            "Re-engineering owner",
            names.get(escalation.owner, escalation.owner) if escalation else None,
        ),
    )
    return xlsx_sections(
        "lp-workflow-job-history.xlsx",
        ("Job overview", ("Field", "Value"), info),
        (
            "Key dates",
            ("Field", "Date"),
            ((label, getattr(record, key)) for key, label in KEY_DATES),
        ),
        (
            "Engineering route",
            ("Stage", "With", "State", "Details"),
            ((r["label"], r["owner"], r["state"], r.get("flag")) for r in data["route"] or []),
        ),
        (
            "Data problems",
            ("Code", "Field", "Details"),
            ((i.code, i.field, i.message) for i in data["issues"]),
        ),
        (
            "Workflow activity",
            ("Date", "Action", "By", "Details", "Status", "Due", "Forecast"),
            (
                (
                    r["at"],
                    r["what"],
                    names.get(r["by"], r["by"]),
                    r.get("detail"),
                    r.get("sub"),
                    fmt_due_at(r.get("due")) if r.get("due") else None,
                    r.get("forecast"),
                )
                for r in data["timeline"]
            ),
        ),
        (
            "Revisions",
            ("Revision", "Date", "Action", "Field", "From", "To", "Object ID"),
            (
                (number, e.occurred_on, e.kind, e.field, e.old_value, e.new_value, e.objectid)
                for number, e in data["revisions"]
            ),
        ),
        (
            "Related Light Plan rows",
            ("Object ID", "Engineering status", "Permit status", "Date"),
            (
                (r["objectid"], r["status"], r["permit_status"], r["last_edited_date"])
                for r in data["superseded"]
            ),
        ),
        (
            "Re-engineering",
            ("Date", "Action", "By", "With", "Details"),
            (
                (
                    r.taken_at,
                    r.step,
                    names.get(r.taken_by, r.taken_by),
                    names.get(r.owner, r.owner),
                    r.note,
                )
                for r in escalation.steps
            )
            if escalation
            else (),
        ),
    )


def _decision_previews(data: dict, cfg: AppConfig, today: date, workflow_owned: bool) -> dict:
    item, work = data["effective"], data["work_item"]
    previews = {}
    people = {
        "engineer": work.assignees or work.watchers,
        "permitting": work.permitting_assignees,
    }
    for action, _, _ in data["actions"]:
        result = decision_result(item, action, today, workflow_owned=workflow_owned)
        next_work = cfg.rules.classify(result)
        owners = people.get(next_work.court, ())
        recipient = (
            ", ".join(data["names"].get(person, person) for person in owners)
            if owners
            else waiting_on(next_work.court, result)
        )
        previews[action] = {
            "court": next_work.court,
            "owner": recipient if recipient != COURT_LABELS.get(next_work.court) else None,
            "next_action": next_work.action,
            "status": result.status if result.status != item.status else None,
            "permit_status": result.permit_status
            if result.permit_status != item.permit_status
            else None,
        }
    return previews


DONE_ACTIONS = {
    "approve",
    "send_back",
    "reopen",
    "submit_drawings",
    "receive_as_builts",
    "submit_permit",
    "approve_permit",
    "reject_permit",
    "refile_permit",
    "issue_permit",
    "duplicate",  # a delivery that repeats the revision already under review
    *(f"construction_{kind}" for kind in CONSTRUCTION_KINDS),
}


def list_steps(user: User, view, cfg: AppConfig, job_key: str, back: dict) -> dict | None:
    """Position of a job in the list the person came from, when that list is the work queue."""
    if back["path"] in ("/", "/queue") and back["query"].get("tab") != "completed":
        return neighbours(user, view, cfg, job_key, back["query"])
    if back["path"] == "/board" and user.sees_everything:
        return board_neighbours(view, cfg, job_key, back["query"])
    return None


def record_defaults(c: AppContext, d: dict, today: date) -> dict:
    """What the delivery and outside-event forms start with. `request_id` is new on every render and
    rides in the form, so a double click or a retry after a lost reply saves once."""
    now = c.clock.now()
    work = d["work_item"]
    return {
        "now_local": now.strftime("%Y-%m-%dT%H:%M"),
        "today": today.isoformat(),
        "request_id": uuid.uuid4().hex,
        "vendor": work.vendor or "",
        "has_reviewer": bool(work.assignees or work.watchers),
        "review_due": review_due(c.cfg, d["effective"], today),
    }


@router.get("/items/{job_key:path}")
def item_page(
    request: Request, job_key: str, user: User = Depends(current_user), c: AppContext = Depends(ctx)
):
    return render_job_page(request, job_key, user, c, pane=request.query_params.get("pane") == "1")


@dataclass(frozen=True)
class JobFormError:
    panel: str
    message: str
    reason_code: str = ""
    reason_text: str = ""
    forecast_on: str = ""
    values: dict = field(default_factory=dict)  # what the person typed in a record form


def _markup_note_rounds(view, job_key: str) -> list:
    """Send-backs with written markup notes, each with the review round it belongs to (the number
    of reviews started by then, at least 1)."""
    starts = sorted(
        x.recorded_at
        for x in view.records.deliveries
        if x.job_key == job_key and x.kind == DRAWINGS and x.outcome == REVIEW_STARTED
    )
    return [
        (max(sum(1 for t in starts if t <= d.decided_at), 1), d)
        for d in view.decisions.get(job_key, [])
        if d.action == "send_back" and d.reference
    ]


def review_due(cfg: AppConfig, eff, received_on: date) -> date | datetime | None:
    """When a review that started on `received_on` is due: rule R04's threshold from that day."""
    probe = eff.model_copy(
        update={"status": "Engineering Received", "engineering_received": received_on}
    )
    c = cfg.rules.classify(probe)
    if c.stale_days is None:
        return None
    unit = c.age_unit or cfg.rules.age_unit
    return due_at(
        received_on,
        c.stale_days,
        age_unit=unit,
        holidays=cfg.rules.holidays,
        ends=cfg.rules.business_day_ends,
    ) or due_date(received_on, c.stale_days, age_unit=unit, holidays=cfg.rules.holidays)


def render_job_page(
    request: Request,
    job_key: str,
    user: User,
    c: AppContext,
    *,
    return_to: str = "",
    form_error: JobFormError | None = None,
    status: int = 200,
    pane: bool = False,
):
    view = c.view()
    with c.sessions() as s:
        try:
            d = item_detail(s, user, view, c.cfg, job_key)
        except NotFound:
            if pane:
                raise HTTPException(404, "That job is not in the data.") from None
            return RedirectResponse(f"/find?{urlencode({'q': job_key})}", status_code=303)
        except Forbidden:
            raise AccessDenied(
                "This job is in a market you are not assigned to. Ask a manager if you need access."
            ) from None
    back = back_link(
        request, "/queue" if c.settings.auth_mode == "demo" else "/", return_to=return_to
    )
    params = report_params(request, "q", "section", "start", "end")
    d.update(_history_data(d, params))
    if form_error and form_error.panel:
        available = {action for action, _, _ in d["actions"]}
        if d["can_forecast"]:
            available.add("forecast")
        if d["can_act"]:
            available.add("note")
        available |= {f"construction_{k}" for k, _ in d["construction"]["kinds"]}
        if form_error.panel not in available:
            form_error = JobFormError("", form_error.message)
    if form_error is None and not pane and wants_csv(request):
        return light_plan_csv((d["effective"],), c.clock.now(), layout=c.cfg.layout)
    job_changes = build_job_changes(view, c.cfg, job_key)
    if (
        form_error is None
        and not pane
        and wants_xlsx(request)
        and request.query_params.get("report") == "changes"
        and job_changes is not None
    ):
        return _changes_export(job_changes, view, c)
    if form_error is None and not pane and wants_xlsx(request):
        return _job_export(d, c.settings.import_mode == "initial")
    steps = list_steps(user, view, c.cfg, job_key, back)
    today = c.clock.today()
    with c.sessions() as s:
        attached, removed = job_files.list_files(s, job_key)
    done = request.query_params.get("done", "")
    removed_ids = set(removed)
    latest_file = max(
        (f for f in attached if f.direction == job_files.INCOMING and f.id not in removed_ids),
        key=lambda f: f.id,
        default=None,
    )
    extra = {
        "latest_file": latest_file,
        "pane": pane,
        "done": done if done in DONE_ACTIONS else "",
        "after": request.query_params.get("after", "") if done in DONE_ACTIONS else "",
        "row_id": f"row-{d['work_item'].objectid}",
        "key_dates": KEY_DATES,
        "back": back,
        "steps": steps,
        "decision_previews": _decision_previews(d, c.cfg, today, view.workflow_owned),
        "redline_due_preview": end_of_business(
            redline_due(c.cfg, d["effective"], today), c.cfg.rules.business_day_ends
        ),
        "today": today,
        "record": record_defaults(c, d, today),
        "flag_request_id": uuid.uuid4().hex,
        "flag_managers": sorted(
            (u for u in c.cfg.users.users.values() if u.has_role("manager", "admin")),
            key=lambda u: u.name,
        ),
        "flag_saved": request.query_params.get("flagged") == "1",
        "file_groups": group_files(attached, removed, _markup_note_rounds(view, job_key)),
        "file_labels": job_files.SENT_LABELS,
        "demo_files": c.settings.auth_mode == "demo",
        "sample_labels": SAMPLE_LABELS,
        "file_accept": ".pdf,.png,.jpg,.jpeg",
        "file_limit_mb": c.settings.max_file_mb,
        "flagged": [f for f in request.query_params.get("flag", "").split(",") if f in FLAG_LABELS]
        if done in DONE_ACTIONS
        else [],
        "job_url": f"/items/{quote(job_key, safe='')}",
        "changes": None if pane else job_changes,
        "changes_saved_label": SAVED_LABEL,
        "form_error": form_error,
        "report_fields": (
            ("q", "Search job history", None),
            ("section", "History section", JOB_HISTORY_SECTIONS),
            ("start", "From", "date"),
            ("end", "Through", "date"),
        ),
        "report_params": params,
        "report_keep": {"from": back["url"]},
    }
    return render(request, "_review_pane.html" if pane else "item.html", d | extra, status)


@router.get("/exceptions")
def exceptions_page(
    request: Request,
    code: str | None = None,
    market: str | None = None,
    page: str | None = None,
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    view = c.view()
    code = code or None
    market = market or None
    with c.sessions() as s:
        everything = list_exceptions(s, view)
        rows = list_exceptions(s, view, code=code, market=market)
    params = report_params(request, "code", "market", "field", "q")
    query, field = params.get("q"), params.get("field")
    rows = [
        r
        for r in rows
        if (not field or r["field"] == field)
        and matches(
            query, r["job_id"], r["objectid"], r["code"], r["market"], r["field"], r["message"]
        )
    ]
    if wants_csv(request):
        objectids = {r["objectid"] for r in rows}
        records = [item for item in view.effective.values() if item.objectid in objectids]
        unmatched = objectids - {item.objectid for item in records} - {None}
        if unmatched and view.import_id is not None:
            with c.sessions() as s:
                snapshots = s.scalars(
                    select(SnapshotRecord).where(
                        SnapshotRecord.import_id == view.import_id,
                        SnapshotRecord.objectid.in_(unmatched),
                    )
                )
                records.extend(row_to_record(row) for row in snapshots)
        return light_plan_csv(records, c.clock.now(), layout=c.cfg.layout)
    if wants_xlsx(request):
        return xlsx_response(
            "lp-workflow-exceptions.xlsx",
            ("Code", "Job ID", "Object ID", "Market", "Field", "What happened"),
            (
                (
                    r["code"],
                    r["job_key"] or r["job_id"],
                    r["objectid"],
                    r["market"],
                    r["field"],
                    r["message"],
                )
                for r in rows
            ),
        )
    counts = Counter(r["code"] for r in everything)
    shown, page, pages = paginate(rows, page_number(page))
    return render(
        request,
        "exceptions.html",
        {
            "counts": [(cd, counts.get(cd, 0)) for cd in EXCEPTION_CODES],
            "rows": shown,
            "total": len(rows),
            "page": page,
            "pages": pages,
            "code": code,
            "market": market,
            "report_params": params,
            "report_fields": (
                ("q", "Search exceptions", None),
                ("code", "Code", choices(EXCEPTION_CODES)),
                ("market", "Market", choices(r["market"] for r in everything)),
                ("field", "Field", choices(r["field"] for r in everything)),
            ),
        },
    )
