"""Preview and apply an exact set of engineering assignments."""

from __future__ import annotations

import uuid
from collections import Counter
from urllib.parse import parse_qsl, urlsplit

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from itsdangerous import BadData, URLSafeTimedSerializer

from cadence.core.models import User
from cadence.format import fmt_due
from cadence.store import management
from cadence.store import workflow as store
from cadence.store.tables import JobAssignmentRow
from cadence.web.deps import AppContext, check_csrf, ctx, require_role
from cadence.web.queries import BoardFilters, board_jobs, board_owner
from cadence.web.rendering import render
from cadence.web.reporting import light_plan_csv, wants_csv, wants_xlsx, xlsx_response
from cadence.web.views.board import BOARD_BACK
from cadence.workflow.logic import latest_assignments
from cadence.workflow.management import event_history

router = APIRouter(include_in_schema=False)
MANAGER = require_role("manager", "admin")


def _token(c):
    return URLSafeTimedSerializer(c.settings.secret_key, salt="lp-flow-transfer")


def _preview(view, cfg, keys, targets):
    work = view.by_key
    latest = latest_assignments(view.records.assignments)
    engineers = {u.id for u in cfg.users.with_role("engineer")}
    rows = []
    for key, to in zip(keys, targets, strict=True):
        job = work.get(key)
        if not job or job.court in ("done", "excluded"):
            raise HTTPException(
                409, "An entered job is missing, completed or cancelled. Check the exact job keys."
            )
        if to and to not in engineers:
            raise HTTPException(400, "Choose a current engineer.")
        assignment = latest.get((key, "engineer"))
        owner = board_owner(job, engineers)
        fallback = view.markets.engineers_for(job.market)
        rows.append(
            dict(
                key=key,
                objectid=job.objectid,
                market=job.market,
                import_id=view.import_id,
                assignment=assignment.id if assignment else 0,
                decision=job.decision_id,
                previous=assignment.person if assignment else None,
                owner=owner,
                to=to,
                next_owner=to or (fallback[0] if fallback else "unassigned"),
                due=fmt_due(job) if job.due_on else None,
                priority=job.priority_one,
                review=job.court == "engineer",
            )
        )
    return rows


def _back(value: str) -> str:
    return value if BOARD_BACK.fullmatch(value) else "/board"


def _render(request, c, **values):
    return render(
        request,
        "transfers.html",
        dict(
            engineers=sorted(c.cfg.users.with_role("engineer"), key=lambda u: u.name),
            names={u.id: u.name for u in c.cfg.users.users.values()},
        )
        | values,
    )


@router.get("/board/transfer")
def transfer_page(
    request: Request, back: str = "/board", _: User = Depends(MANAGER), c: AppContext = Depends(ctx)
):
    view = c.view()
    back = _back(back)
    filters = BoardFilters.from_query(dict(parse_qsl(urlsplit(back).query)))
    candidates = board_jobs(view, c.cfg, filters)
    history = list(reversed(event_history(view.records, "transfer")))
    return _render(request, c, history=history, back=back, candidates=candidates[:100])


@router.post("/board/transfer/preview")
def preview(
    request: Request,
    keys: str = Form(""),
    selected: list[str] = Form(default=[]),
    to: str = Form(""),
    back: str = Form("/board"),
    csrf: str = Form(""),
    user: User = Depends(MANAGER),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    selection = list(dict.fromkeys([*selected, *keys.split()]))
    if not 1 <= len(selection) <= 100:
        raise HTTPException(400, "Select or enter one to 100 exact job keys.")
    view = c.view()
    rows = _preview(view, c.cfg, selection, [to] * len(selection))
    return _review(request, c, view, user, rows, _back(back))


def _review(request, c, view, user, rows, back, reversal=None):
    owners = {u.id for u in c.cfg.users.with_role("engineer")}
    current = Counter(board_owner(w, owners) for w in view.work_items if w.court == "engineer")
    projected = current.copy()
    for row in rows:
        if row["review"]:
            projected[row["owner"]] -= 1
            projected[row["next_owner"]] += 1
    counts = [(u, current[u], projected[u]) for u in sorted({*current, *projected})]
    token = _token(c).dumps(
        dict(rows=rows, back=back, user=user.id, id=uuid.uuid4().hex, reversal=reversal)
    )
    return _render(request, c, rows=rows, token=token, counts=counts, back=back)


@router.post("/board/transfer")
def apply(
    request: Request,
    token: str = Form(...),
    reason: str = Form(...),
    csrf: str = Form(""),
    user: User = Depends(MANAGER),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    try:
        data = _token(c).loads(token, max_age=3600)
    except BadData as exc:
        raise HTTPException(400, "Open a fresh assignment preview.") from exc
    if data["user"] != user.id or not (reason := store.clean_text(reason)):
        raise HTTPException(400, "Enter a transfer reason and submit your own preview.")
    rows = data["rows"]
    batch = data["id"]
    try:
        with c.sessions.begin() as s:
            store._lock(s)
            if management.repeated(s, batch, "transfer", batch):
                return RedirectResponse(f"/board/transfer/{batch}", status_code=303)
            view = c.reader.transaction_view(s)
            actual = _preview(view, c.cfg, [r["key"] for r in rows], [r["to"] for r in rows])
            if actual != rows:
                raise store.Conflict(batch)
            now = c.clock.now()
            for row in rows:
                record = view.items[row["key"]]
                assignment = JobAssignmentRow(
                    job_key=row["key"],
                    job_id=record.job_id,
                    objectid=row["objectid"],
                    role="engineer",
                    person=row["to"] or None,
                    based_on_vendor=record.vendor,
                    based_on_import_id=view.import_id,
                    reason_text=reason,
                    assigned_by=user.id,
                    assigned_at=now,
                )
                s.add(assignment)
                s.flush()
                row["new_assignment"] = assignment.id
            management.append(
                s,
                "transfer",
                batch,
                "apply",
                dict(rows=rows, reason=reason, back=data["back"], reversal=data["reversal"]),
                user.id,
                now,
                batch,
            )
    except store.Conflict as exc:
        raise HTTPException(
            409,
            "At least one selected job changed. No assignments were saved. Review a new preview.",
        ) from exc
    return RedirectResponse(f"/board/transfer/{batch}", status_code=303)


def _batch(view, batch):
    result = event_history(view.records, "transfer", batch)
    if not result:
        raise HTTPException(404)
    return result[-1]


@router.get("/board/transfer/{batch}")
def transfer_history(
    batch: str, request: Request, _: User = Depends(MANAGER), c: AppContext = Depends(ctx)
):
    view = c.view()
    event = _batch(view, batch)
    rows = event.context["rows"]
    if wants_csv(request):
        return light_plan_csv(
            (
                view.effective[r["key"]]
                for r in rows
                if r["key"] in view.effective and view.effective[r["key"]].objectid == r["objectid"]
            ),
            c.clock.now(),
            layout=c.cfg.layout,
        )
    if wants_xlsx(request):
        return xlsx_response(
            "lp-flow-transfer.xlsx",
            ("Job", "Object ID", "Previous owner", "New owner", "Actor", "Reason"),
            (
                (
                    r["key"],
                    r["objectid"],
                    r["owner"],
                    r["next_owner"],
                    event.actor,
                    event.context["reason"],
                )
                for r in rows
            ),
        )
    return _render(request, c, result=event, back=event.context["back"])


@router.post("/board/transfer/{batch}/reverse")
def reverse(
    batch: str,
    request: Request,
    csrf: str = Form(""),
    user: User = Depends(MANAGER),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    view = c.view()
    event = _batch(view, batch)
    rows = event.context["rows"]
    recovered = _preview(view, c.cfg, [r["key"] for r in rows], [r["previous"] for r in rows])
    if any(
        old["new_assignment"] != new["assignment"] or old["decision"] != new["decision"]
        for old, new in zip(rows, recovered, strict=True)
    ):
        raise HTTPException(
            409,
            "A job changed since this transfer. Review its current assignment before reversing it.",
        )
    return _review(request, c, view, user, recovered, event.context["back"], reversal=batch)
