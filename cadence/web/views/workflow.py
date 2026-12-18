"""Forms that record things in LP Flow: decisions, vendor forecasts, notes, coverage and
re-engineering. Every one checks the form token and the person's access on the server, and every
record is appended (nothing is changed or removed)."""

from __future__ import annotations

import csv
import io
import re
import uuid
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from urllib.parse import parse_qsl, quote, urlencode

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse, Response
from itsdangerous import BadData, URLSafeTimedSerializer

from cadence.core.clock import BUSINESS_TZ
from cadence.core.models import User
from cadence.files import StorageError
from cadence.format import fmt_due_at
from cadence.store import job_files
from cadence.store import workflow as store
from cadence.web import attachments
from cadence.web.deps import AccessDenied, AppContext, check_csrf, ctx, current_user, require_role
from cadence.web.queries import (
    TODO_ACTIONABLE,
    QueueFilters,
    base_markets_of,
    can_act,
    can_record_construction,
    can_record_outside,
    can_view_item,
    clean_job_query,
    construction_engineer,
    construction_rows,
    coverage_timeline,
    find_job_matches,
    job_actions,
    known_vendors,
    lp_update_rows,
    manager_todo,
    market_rows,
    markets_of,
    natural_recorder,
    performance,
    record_block_reason,
    redline_due,
    reengineering_rows,
    responsible_engineer,
    stamp,
    unlinked_markets,
)
from cadence.web.rendering import render
from cadence.web.reporting import (
    choices,
    light_plan_csv,
    matches,
    report_params,
    safe_cell,
    wants_csv,
    wants_xlsx,
    xlsx_response,
    xlsx_sections,
)
from cadence.web.views.items import JobFormError, back_link, list_steps, render_job_page
from cadence.workflow import construction as wc
from cadence.workflow.logic import (
    ReceiptError,
    custom_reason_counts,
    latest_assignments,
    parse_received,
    receipt_flags,
)
from cadence.workflow.management import intake_market
from cadence.workflow.model import (
    ACTION_PAST,
    AS_BUILTS,
    C_FIELD_CHANGE,
    C_REVIEW,
    C_START,
    C_SUPP_ISSUED,
    C_SUPP_REJECTED,
    C_SUPP_SUBMITTED,
    CONSTRUCTION_KINDS,
    DELIVERY_ACTIONS,
    DRAWINGS,
    FLAG_LABELS,
    OTHER,
    PERMIT_EVENTS,
    RECEIVE_AS_BUILTS,
    RECORD_ACTIONS,
    REFILE_PERMIT,
    SEND_BACK,
    SUBMIT_DRAWINGS,
    UPDATES_WITH_REASON,
    VIA_OUTSIDE,
    as_builts_note,
)

router = APIRouter(include_in_schema=False)

NO_ACCESS = "This job is in a market you are not assigned to. Ask a manager if you need access."


def _job(c: AppContext, user: User, job_key: str, *, permit_event: bool = False):
    view = c.view()
    w = view.by_key.get(job_key)
    eff = view.effective.get(job_key)
    if w is None or eff is None:
        raise HTTPException(404)
    markets = markets_of(view, c.cfg)
    if not can_view_item(user, w, markets):
        raise AccessDenied(NO_ACCESS)
    if not (
        can_act(user, w, markets)
        or (permit_event and can_record_outside(user, w, c.cfg.rules.intake, markets, permit=True))
    ):
        raise AccessDenied(
            "Only the people responsible for this job and managers can record this update. "
            "Ask a manager about a job assignment if you need access."
        )
    return view, w, eff


def _back_to_job(
    job_key: str,
    back: str,
    *,
    pane: bool = False,
    done: str = "",
    after: str | None = None,
    flag: str = "",
) -> RedirectResponse:
    url = f"/items/{quote(job_key, safe='')}"
    query = []
    if back.startswith("/") and not back.startswith("//"):
        query.append(f"from={quote(back, safe='')}")
    if done:
        query.append(f"done={quote(done, safe='')}")
        if after:
            query.append(f"after={quote(after, safe='')}")
        if flag:
            query.append(f"flag={quote(flag, safe=',')}")
    if pane:
        query.append("pane=1")
    return RedirectResponse(url + (f"?{'&'.join(query)}" if query else ""), status_code=303)


def _reason(
    cfg, purpose: str, code: str, text: str, required: bool
) -> tuple[str | None, str | None]:
    """A reason from config/reasons.yaml, or "Other" with the person's own words."""
    code = (code or "").strip()
    words = store.clean_text(text)
    if code == OTHER or (not code and words):
        if not words:
            raise HTTPException(
                400, "Write the reason in your own words, or pick one from the list."
            )
        return None, words
    if not code:
        if required and purpose == REFILE_PERMIT:
            raise HTTPException(
                400, "Write the correction note: what was fixed before the permit is refiled."
            )
        if required:
            raise HTTPException(400, "Pick a reason, or choose Other and write your own.")
        return None, words
    if code not in cfg.reasons.get(purpose, []):
        raise HTTPException(400, "That reason is not on the list. Choose Other and write your own.")
    return code, words


# ---- decisions -------------------------------------------------------------------------------


@router.post("/items/{job_key:path}/decide")
def decide(
    request: Request,
    job_key: str,
    action: str = Form(""),
    reason_code: str = Form(""),
    reason_text: str = Form(""),
    seen_decision: str = Form(""),
    back: str = Form(""),
    pane: str = Form(""),
    request_id: str = Form(""),
    emailed: str = Form(""),
    markup_notes: str = Form(""),
    sample: list[str] = Form(default=[]),
    files: list[UploadFile | str] = File(default=[]),  # an empty picker arrives as ""
    csrf: str = Form(""),
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    in_pane = pane == "1"
    view, w, eff = _job(c, user, job_key)
    sending_files = action == SEND_BACK
    if sending_files and _request_key(request_id):
        if store.decision_for_request(c.sessions, _request_key(request_id), job_key) is not None:
            return _back_to_job(
                job_key, back, pane=in_pane, done=action
            )  # saved already: once only
    typed_files = (
        {"files": attachments.names_of(files), "markup_notes": markup_notes[:2000]}
        if sending_files
        else {}
    )
    # Pages and comments in words, for a send-back with no marked-up PDF (or beside one). Optional.
    notes_text = store.clean_text(markup_notes, 2000) if sending_files else None
    allowed = job_actions(
        user, w, markets_of(view, c.cfg), eff, view.workflow_owned, c.cfg.rules.intake
    )
    if action not in allowed or (
        action in RECORD_ACTIONS
        and not user.has_role("manager", "admin")
        and not natural_recorder(user, w, action)
    ):  # an engineer records outside events with the delivery and permit forms, never here
        return render_job_page(
            request,
            job_key,
            user,
            c,
            return_to=back,
            pane=in_pane,
            form_error=JobFormError(
                "", "The job changed before this update could be saved. Review the current handoff."
            ),
            status=409,
        )
    try:
        code, words = _reason(
            c.cfg, action, reason_code, reason_text, required=action in UPDATES_WITH_REASON
        )
    except HTTPException as exc:
        return render_job_page(
            request,
            job_key,
            user,
            c,
            return_to=back,
            pane=in_pane,
            form_error=JobFormError(
                action, str(exc.detail), reason_code, reason_text[:1000], values=typed_files
            ),
            status=exc.status_code,
        )
    staged = attachments.Staged()
    if sending_files:
        try:
            staged = attachments.stage(c, files, sample, emailed == "1")
        except attachments.AttachmentError as exc:
            return render_job_page(
                request,
                job_key,
                user,
                c,
                return_to=back,
                pane=in_pane,
                form_error=JobFormError(
                    action,
                    exc.message + (" " + attachments.RESELECT if typed_files["files"] else ""),
                    reason_code,
                    reason_text[:1000],
                    values=typed_files,
                ),
                status=400,
            )
    today = c.clock.today()
    # Where "Review next" goes: the job after this one in the list the person came from, found
    # before the decision moves this job out of it. A stale save returned above, so it never gets here.
    steps = list_steps(user, view, c.cfg, job_key, back_link(request, "/", return_to=back))
    after = steps["next"] if steps else None
    try:
        seen = int(seen_decision) if seen_decision.strip() else None
    except ValueError:
        seen = None
    new = store.NewDecision(
        job_key=w.job_key,
        objectid=w.objectid,
        job_id=w.job_id,
        market=w.market,
        action=action,
        reason_code=code,
        reason_text=words,
        redline_due_on=redline_due(c.cfg, eff, today) if action == SEND_BACK else None,
        based_on_status=eff.status,
        based_on_permit_status=eff.permit_status,
        based_on_import_id=view.import_id,
        decided_by=user.id,
        decided_at=c.clock.now(),
        request_id=_request_key(request_id) if sending_files else None,
        reference=notes_text,
    )
    try:
        assigned = max((a.id for a in view.records.assignments if a.job_key == job_key), default=0)
        store.record_decision(c.sessions, new, seen, assignment_id=assigned, files=staged.files)
    except store.Conflict:
        attachments.release(c, staged)
        return render_job_page(
            request,
            job_key,
            user,
            c,
            return_to=back,
            pane=in_pane,
            form_error=JobFormError(
                "",
                "This job's status or assignment just changed. Review the current handoff before trying again.",
            ),
            status=409,
        )
    except Exception:
        attachments.release(c, staged)
        raise
    attachments.release(c, staged)  # a repeated request saved nothing new: drop its bytes
    return _back_to_job(job_key, back, pane=in_pane, done=action, after=after)


# ---- files attached to a job ---------------------------------------------------------------------


def _viewable_file(c: AppContext, user: User, job_key: str, file_id: int):
    view = c.view()
    w = view.by_key.get(job_key)
    if w is None:
        raise HTTPException(404)
    if not can_view_item(user, w, markets_of(view, c.cfg)):
        raise AccessDenied(NO_ACCESS)
    row = job_files.get_file(c.sessions, file_id)
    if row is None or row.job_key != job_key:
        raise HTTPException(404)
    return row


@router.get("/items/{job_key:path}/files/{file_id:int}")
def download_file(
    job_key: str,
    file_id: int,
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    """Send one attached file. Access to the job is checked on every request; the storage id and
    path are never shown, and the browser is told to save the file, not to display it."""
    row = _viewable_file(c, user, job_key, file_id)
    try:
        data = c.files.read(row.storage_id)
    except StorageError:
        raise HTTPException(404, "This file is not available from storage.") from None
    fallback = row.original_name.encode("ascii", "replace").decode().replace("?", "_")
    return Response(
        data,
        media_type=row.content_type,
        headers={
            "Content-Disposition": f'attachment; filename="{fallback}"; '
            f"filename*=UTF-8''{quote(row.original_name, safe='')}",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@router.post("/items/{job_key:path}/files/{file_id:int}/remove")
def remove_file(
    request: Request,
    job_key: str,
    file_id: int,
    reason_text: str = Form(""),
    back: str = Form(""),
    pane: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    """Mark a file as a mistake. The file stays in the record; this adds an event beside it."""
    check_csrf(request, csrf)
    _job(c, user, job_key)
    row = _viewable_file(c, user, job_key, file_id)
    if row.uploaded_by != user.id and not user.has_role("manager", "admin"):
        raise AccessDenied(
            "Only the person who added a file, or a manager, can mark it as a mistake."
        )
    job_files.mark_mistaken(c.sessions, row, user.id, c.clock.now(), store.clean_text(reason_text))
    return _back_to_job(job_key, back, pane=pane == "1")


# ---- deliveries and outside events -----------------------------------------------------------


def _refuse(request, c, user, job_key, back, pane, panel, message, status=409, **values):
    """Show the job again with the problem next to the form, keeping what the person typed."""
    return render_job_page(
        request,
        job_key,
        user,
        c,
        return_to=back,
        pane=pane,
        form_error=JobFormError(panel, message, values=values),
        status=status,
    )


def _recording_gate(request, c, user, view, w, eff, action, back, pane, *, permit):
    """Shared checks for the delivery and outside-event forms. Returns an error page, or None.
    Held and cancelled jobs get their plain message first; then who you are (403) before the
    job's state (409)."""
    intake = c.cfg.rules.intake
    # Anyone who may act on the job is told plainly when it is held or cancelled.
    blocked = record_block_reason(w, eff)
    if blocked:
        return _refuse(request, c, user, w.job_key, back, pane, "", blocked)
    if not (
        natural_recorder(user, w, action)
        or can_record_outside(user, w, intake, markets_of(view, c.cfg), permit=permit)
    ):
        who = (
            "the engineer assigned to this job"
            if user.has_role("engineer")
            else "the people responsible"
        )
        raise AccessDenied(
            f"Only {who} and managers can record this. Ask a manager about a job assignment."
        )
    if action not in job_actions(
        user, w, markets_of(view, c.cfg), eff, view.workflow_owned, intake
    ):
        return _refuse(
            request,
            c,
            user,
            w.job_key,
            back,
            pane,
            "",
            "The job changed before this could be saved. Review the current handoff.",
        )
    return None


def _request_key(value: str) -> str | None:
    return "".join(ch for ch in value if ch.isalnum())[:64] or None


def _seen(value: str) -> int | None:
    try:
        return int(value) if value.strip() else None
    except ValueError:
        return None


@router.post("/items/{job_key:path}/delivery")
def record_delivery(
    request: Request,
    job_key: str,
    action: str = Form(SUBMIT_DRAWINGS),
    vendor: str = Form(""),
    reference: str = Form(""),
    received_at: str = Form(""),
    note: str = Form(""),
    request_id: str = Form(""),
    seen_decision: str = Form(""),
    back: str = Form(""),
    pane: str = Form(""),
    contents: str = Form(""),
    sample: list[str] = Form(default=[]),
    files: list[UploadFile | str] = File(default=[]),  # an empty picker arrives as ""
    csrf: str = Form(""),
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    """Record that a vendor delivered drawings (or as-builts), entered by hand. The delivery's own
    time is what dates the review; the time it was entered is kept beside it."""
    check_csrf(request, csrf)
    in_pane = pane == "1"
    if action not in DELIVERY_ACTIONS:
        raise HTTPException(400, "Unknown delivery type.")
    view, w, eff = _job(c, user, job_key)
    refused = _recording_gate(request, c, user, view, w, eff, action, back, in_pane, permit=False)
    if refused is not None:
        return refused
    now = c.clock.now()
    typed = {
        "vendor": vendor[:200],
        "reference": reference[:200],
        "received_at": received_at[:40],
        "note": note[:1000],
        "contents": contents[:60],
        "files": attachments.names_of(files),
    }
    reference = " ".join((store.clean_text(reference, 120) or "").split())
    vendor_name = store.clean_text(vendor, 120)
    arrived = None
    if action == RECEIVE_AS_BUILTS:
        # the as-builts form: what arrived is required, the reference is optional
        arrived = contents.strip()
        if arrived not in c.cfg.rules.intake.as_builts_contents:
            return _refuse(
                request, c, user, job_key, back, in_pane, action,
                "Choose what arrived: " + ", ".join(c.cfg.rules.intake.as_builts_contents) + ".",
                400, **typed,
            )  # fmt: skip
        reference = reference or arrived
    elif not reference:
        return _refuse(
            request, c, user, job_key, back, in_pane, action,
            "Enter the revision or reference that came with the delivery.", 400, **typed,
        )  # fmt: skip
    if not vendor_name:
        return _refuse(
            request,
            c,
            user,
            job_key,
            back,
            in_pane,
            action,
            "Enter the vendor that sent it.",
            400,
            **typed,
        )
    try:
        received = parse_received(received_at, now)
    except ReceiptError as exc:
        return _refuse(request, c, user, job_key, back, in_pane, action, str(exc), 400, **typed)
    request_key = "".join(ch for ch in request_id if ch.isalnum())[:64] or uuid.uuid4().hex
    reviewer = responsible_engineer(w)
    period_started = (
        eff.engineering_received
        if action == SUBMIT_DRAWINGS and eff.status == "Engineering Received"
        else None
    )
    flags = receipt_flags(
        received, now, c.cfg.rules.intake, period_started=period_started, reviewer=reviewer
    )
    staged = attachments.Staged()
    try:
        staged = attachments.stage(c, files, sample)
    except attachments.AttachmentError as exc:
        return _refuse(
            request, c, user, job_key, back, in_pane, action,
            exc.message + (" " + attachments.RESELECT if typed["files"] else ""), 400, **typed,
        )  # fmt: skip
    steps = list_steps(user, view, c.cfg, job_key, back_link(request, "/", return_to=back))
    after = steps["next"] if steps else None
    outside = VIA_OUTSIDE if not natural_recorder(user, w, action) else None
    decision = store.NewDecision(
        job_key=w.job_key,
        objectid=w.objectid,
        job_id=w.job_id,
        market=w.market,
        action=action,
        reason_code=None,
        reason_text=store.clean_text(note),
        redline_due_on=None,
        based_on_status=eff.status,
        based_on_permit_status=eff.permit_status,
        based_on_import_id=view.import_id,
        decided_by=user.id,
        decided_at=now,
        effective_at=received,
        reference=reference,
        via=outside,
    )
    delivery_note = store.clean_text(note)
    if arrived:
        delivery_note = as_builts_note(arrived, delivery_note)
    delivery = store.NewDelivery(
        job_key=w.job_key,
        objectid=w.objectid,
        job_id=w.job_id,
        kind=DRAWINGS if action == SUBMIT_DRAWINGS else AS_BUILTS,
        vendor=vendor_name,
        reference=reference,
        received_at=received.replace(microsecond=0),
        recorded_at=now.replace(microsecond=0),
        recorded_by=user.id,
        note=delivery_note,
        request_id=request_key,
        flags=flags,
    )
    try:
        assigned = max((a.id for a in view.records.assignments if a.job_key == job_key), default=0)
        result = store.record_delivery(
            c.sessions, delivery, decision, _seen(seen_decision), assignment_id=assigned,
            files=staged.files,
        )  # fmt: skip
    except store.Conflict:
        attachments.release(c, staged)
        return _refuse(
            request, c, user, job_key, back, in_pane, "",
            "This job's status or assignment just changed, or someone recorded a delivery a moment "
            "ago. Review the current handoff before trying again.",
        )  # fmt: skip
    except Exception:
        attachments.release(c, staged)
        raise
    attachments.release(c, staged)
    done = "duplicate" if result.outcome == "duplicate" else action
    return _back_to_job(
        job_key,
        back,
        pane=in_pane,
        done=done,
        after=after,
        flag=",".join(flags) if not result.repeated else "",
    )


@router.post("/items/{job_key:path}/outside")
def record_outside_event(
    request: Request,
    job_key: str,
    action: str = Form(""),
    reference: str = Form(""),
    effective_on: str = Form(""),
    reason_code: str = Form(""),
    reason_text: str = Form(""),
    request_id: str = Form(""),
    seen_decision: str = Form(""),
    back: str = Form(""),
    pane: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    """Record a permit event that happened outside LP Flow (submitted, approved, rejected, issued),
    with its reference and the date it really happened. The transition rules are the existing ones."""
    check_csrf(request, csrf)
    in_pane = pane == "1"
    if action not in PERMIT_EVENTS:
        raise HTTPException(400, "Unknown permit event.")
    view, w, eff = _job(c, user, job_key, permit_event=True)
    refused = _recording_gate(request, c, user, view, w, eff, action, back, in_pane, permit=True)
    if refused is not None:
        return refused
    now = c.clock.now()
    typed = {"reference": reference[:200], "effective_on": effective_on[:20]}
    ref = " ".join((store.clean_text(reference, 120) or "").split())
    if not ref:
        return _refuse(
            request, c, user, job_key, back, in_pane, action,
            "Enter the permit or authority reference that shows this happened.", 400, **typed,
        )  # fmt: skip
    try:
        day = date.fromisoformat(effective_on.strip()) if effective_on.strip() else now.date()
    except ValueError:
        return _refuse(
            request,
            c,
            user,
            job_key,
            back,
            in_pane,
            action,
            "Enter the date this happened.",
            400,
            **typed,
        )
    if day > now.date():
        return _refuse(
            request, c, user, job_key, back, in_pane, action,
            "That date is in the future. Enter the day it actually happened.", 400, **typed,
        )  # fmt: skip
    if day < now.date() - timedelta(days=730):
        return _refuse(
            request, c, user, job_key, back, in_pane, action,
            "That date is more than two years ago. Check the year.", 400, **typed,
        )  # fmt: skip
    try:
        code, words = _reason(
            c.cfg, action, reason_code, reason_text, required=action in UPDATES_WITH_REASON
        )
    except HTTPException as exc:
        return _refuse(
            request, c, user, job_key, back, in_pane, action, str(exc.detail), exc.status_code,
            reason_text=reason_text[:1000], **typed,
        )  # fmt: skip
    # A date alone has no time of day: today counts from now, an earlier day from noon Eastern.
    effective = now if day == now.date() else datetime.combine(day, time(12), tzinfo=BUSINESS_TZ)
    steps = list_steps(user, view, c.cfg, job_key, back_link(request, "/", return_to=back))
    after = steps["next"] if steps else None
    new = store.NewDecision(
        job_key=w.job_key,
        objectid=w.objectid,
        job_id=w.job_id,
        market=w.market,
        action=action,
        reason_code=code,
        reason_text=words,
        redline_due_on=None,
        based_on_status=eff.status,
        based_on_permit_status=eff.permit_status,
        based_on_import_id=view.import_id,
        decided_by=user.id,
        decided_at=now,
        effective_at=effective,
        reference=ref,
        via=VIA_OUTSIDE if not natural_recorder(user, w, action) else None,
        request_id="".join(ch for ch in request_id if ch.isalnum())[:64] or uuid.uuid4().hex,
    )
    try:
        assigned = max((a.id for a in view.records.assignments if a.job_key == job_key), default=0)
        store.record_decision(c.sessions, new, _seen(seen_decision), assignment_id=assigned)
    except store.Conflict:
        return _refuse(
            request, c, user, job_key, back, in_pane, "",
            "This job's status or assignment just changed. Review the current handoff before trying again.",
        )  # fmt: skip
    return _back_to_job(job_key, back, pane=in_pane, done=action, after=after)


# ---- a delivery for a job that cannot be found -----------------------------------------------

INTAKE_ROLES = ("engineer", "manager", "admin")


def _intake_user(user: User = Depends(current_user)) -> User:
    if not user.has_role(*INTAKE_ROLES):
        raise AccessDenied("Only engineers and managers can record deliveries.")
    return user


@router.get("/intake")
def intake_page(
    request: Request,
    job_id: str = "",
    kept: str = "",
    user: User = Depends(_intake_user),
    c: AppContext = Depends(ctx),
):
    """Look a job up by its ID to record a delivery. One match opens the job's own form; no match
    (or several) offers to keep the delivery for a manager."""
    view = c.view()
    typed = clean_job_query(job_id)[:200]
    matches_ = find_job_matches(user, view, c.cfg, typed) if typed else []
    if len(matches_) == 1:
        key = quote(matches_[0].job_key, safe="")
        return RedirectResponse(f"/items/{key}?from=%2F#act-h", status_code=303)
    return _render_intake(request, c, user, typed, matches_, kept=kept == "1")


def _render_intake(
    request, c, user, typed, matches_, *, error="", values=None, status=200, kept=False
):
    now = c.clock.now()
    return render(
        request,
        "intake.html",
        {
            "job_id": typed,
            "matches": matches_,
            "searched": bool(typed),
            "kept": kept,
            "error": error,
            "values": values or {},
            "now_local": now.strftime("%Y-%m-%dT%H:%M"),
            "request_id": uuid.uuid4().hex,
        },
        status,
    )


@router.post("/intake/unmatched")
def keep_unmatched(
    request: Request,
    job_id: str = Form(""),
    vendor: str = Form(""),
    reference: str = Form(""),
    received_at: str = Form(""),
    note: str = Form(""),
    request_id: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(_intake_user),
    c: AppContext = Depends(ctx),
):
    """Keep a delivery that matched no job (or several) as a durable case for a manager."""
    check_csrf(request, csrf)
    view = c.view()
    now = c.clock.now()
    typed_id = (clean_job_query(job_id) or "")[:200]
    values = {
        "vendor": vendor[:200],
        "reference": reference[:200],
        "received_at": received_at[:40],
        "note": note[:1000],
    }
    ref = " ".join((store.clean_text(reference, 120) or "").split())
    problem = ""
    received = None
    if not typed_id:
        problem = "Enter the job ID that came with the delivery."
    elif not ref:
        problem = "Enter the revision or reference that came with the delivery."
    else:
        try:
            received = parse_received(received_at, now)
        except ReceiptError as exc:
            problem = str(exc)
    if problem:
        return _render_intake(
            request, c, user, typed_id, [], error=problem, values=values, status=400
        )
    found = find_job_matches(user, view, c.cfg, typed_id)
    if len(found) == 1:  # it exists after all: use the job's own form so the job moves
        key = quote(found[0].job_key, safe="")
        return RedirectResponse(f"/items/{key}?from=%2F#act-h", status_code=303)
    store.add_intake_case(
        c.sessions,
        job_text=typed_id,
        reason="ambiguous" if found else "not_found",
        vendor=store.clean_text(vendor, 120),
        reference=ref,
        received_at=received.replace(microsecond=0),
        recorded_at=now.replace(microsecond=0),
        recorded_by=user.id,
        source="manual",
        note=store.clean_text(note),
        request_id="".join(ch for ch in request_id if ch.isalnum())[:64] or uuid.uuid4().hex,
    )
    return RedirectResponse("/intake?kept=1", status_code=303)


# ---- vendor forecasts and notes --------------------------------------------------------------


@router.post("/items/{job_key:path}/forecast")
def forecast(
    request: Request,
    job_key: str,
    forecast_on: str = Form(""),
    back: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    view, w, eff = _job(c, user, job_key)
    if w.court != "vendor":
        return render_job_page(
            request,
            job_key,
            user,
            c,
            return_to=back,
            form_error=JobFormError(
                "", "A vendor forecast can only be recorded while the vendor holds the job."
            ),
            status=409,
        )
    today = c.clock.today()
    error = None
    try:
        day = date.fromisoformat(forecast_on.strip())
    except ValueError:
        day = None
        error = "Enter a date for the vendor's forecast."
    if day is not None and day < today:
        error = "The vendor's forecast cannot be in the past."
    elif day is not None and day > today + timedelta(days=730):
        error = "That date is more than two years away. Check the year."
    if error:
        return render_job_page(
            request,
            job_key,
            user,
            c,
            return_to=back,
            form_error=JobFormError("forecast", error, forecast_on=day.isoformat() if day else ""),
            status=400,
        )
    assignment = latest_assignments(view.records.assignments).get((w.job_key, "vendor"))
    store.add_forecast(
        c.sessions,
        job_key=w.job_key,
        objectid=w.objectid,
        job_id=w.job_id,
        for_status=eff.status,
        for_permit_status=eff.permit_status,
        forecast_on=day,
        entered_by=user.id,
        entered_at=c.clock.now(),
        decision_id=w.decision_id,
        vendor_assignment_id=assignment.id if assignment else None,
    )
    return _back_to_job(job_key, back)


@router.post("/items/{job_key:path}/note")
def note(
    request: Request,
    job_key: str,
    reason_code: str = Form(""),
    reason_text: str = Form(""),
    back: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    _view, w, _eff = _job(c, user, job_key)
    try:
        code, words = _reason(c.cfg, "on_list", reason_code, reason_text, required=True)
    except HTTPException as exc:
        return render_job_page(
            request,
            job_key,
            user,
            c,
            return_to=back,
            form_error=JobFormError("note", str(exc.detail), reason_code, reason_text[:1000]),
            status=exc.status_code,
        )
    store.add_note(
        c.sessions,
        job_key=w.job_key,
        objectid=w.objectid,
        job_id=w.job_id,
        reason_code=code,
        reason_text=words,
        written_by=user.id,
        written_at=c.clock.now(),
    )
    return _back_to_job(job_key, back)


# ---- construction and post-issuance rework --------------------------------------------------

CONSTRUCTION_NEEDS_REFERENCE = (C_SUPP_SUBMITTED, C_SUPP_ISSUED, C_SUPP_REJECTED)


@router.post("/items/{job_key:path}/construction")
def record_construction(
    request: Request,
    job_key: str,
    action: str = Form(""),
    reason_category: str = Form(""),
    detail: str = Form(""),
    revision: str = Form(""),
    source: str = Form(""),
    owner: str = Form(""),
    reference: str = Form(""),
    routing: str = Form(""),
    effective_on: str = Form(""),
    request_id: str = Form(""),
    seen_construction: str = Form(""),
    back: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    """Record one step of an issued job's construction record: start, field change, engineering review
    and routing, supplement filing, or closeout. The step must fit the record as it stands, and the
    check runs again inside the transaction."""
    check_csrf(request, csrf)
    if action not in CONSTRUCTION_KINDS:
        raise HTTPException(400, "Unknown construction step.")
    view, w, eff = _job(c, user, job_key)
    rules = c.cfg.rules.construction
    if not can_record_construction(user, view, c.cfg, w):
        raise AccessDenied(
            "Only the engineer assigned to this job and managers can record construction. "
            "Ask a manager about a job assignment."
        )
    panel = f"construction_{action}"
    typed = {
        "reason_category": reason_category[:40],
        "detail": detail[:1000],
        "revision": revision[:200],
        "source": source[:200],
        "owner": owner[:80],
        "reference": reference[:200],
        "routing": routing[:20],
        "effective_on": effective_on[:20],
    }

    def refuse(message: str, status: int = 400):
        return _refuse(request, c, user, job_key, back, False, panel, message, status, **typed)

    blocked = record_block_reason(w, eff)
    if blocked is None and w.construction_paused:
        blocked = "Light Plan no longer shows this job as issued, so construction is paused."
    if blocked:
        return _refuse(request, c, user, job_key, back, False, "", blocked)
    if action in (C_START, C_FIELD_CHANGE) and not wc.eligible_for_construction(eff):
        return refuse("Construction can only be recorded once the permit is issued.", 409)
    now = c.clock.now()
    try:
        day = date.fromisoformat(effective_on.strip()) if effective_on.strip() else now.date()
    except ValueError:
        return refuse("Enter the date this happened.")
    if day > now.date():
        return refuse("That date is in the future. Enter the day it actually happened.")
    if day < now.date() - timedelta(days=730):
        return refuse("That date is more than two years ago. Check the year.")
    effective = now if day == now.date() else datetime.combine(day, time(12), tzinfo=BUSINESS_TZ)

    def one_line(value: str, limit: int = 200) -> str | None:
        return " ".join((store.clean_text(value, limit) or "").split()) or None

    words, ref = store.clean_text(detail), one_line(reference, 120)
    rev, src = one_line(revision, 120), one_line(source, 120)
    owner = owner.strip()
    if action == C_FIELD_CHANGE:
        if rules.reason(reason_category) is None:
            return refuse("Choose a reason category from the list.")
        if not words:
            return refuse("Describe the field change.")
        if not rev:
            return refuse("Enter the revision this change applies to.")
        if not src:
            return refuse("Say where the change came from (the field crew, an inspector...).")
        if owner and owner not in markets_of(view, c.cfg).engineers_for(w.market):
            return refuse("Pick an engineer on this job's market as the owner.")
    elif action == C_REVIEW and routing not in wc.ROUTES:
        return refuse("Record where this goes next: resume construction, or route it for refiling.")
    elif action in CONSTRUCTION_NEEDS_REFERENCE and not ref:
        return refuse("Enter the permit or authority reference that shows this happened.")
    elif action == C_SUPP_REJECTED and not words:
        return refuse("Say why the authority rejected the supplement.")
    new = store.NewConstruction(
        job_key=w.job_key,
        objectid=w.objectid,
        job_id=w.job_id,
        market=w.market,
        kind=action,
        recorded_at=now,
        actor=user.id,
        request_id="".join(ch for ch in request_id if ch.isalnum())[:64] or uuid.uuid4().hex,
        reason_category=reason_category if action == C_FIELD_CHANGE else None,
        detail=words,
        revision=rev if action in (C_FIELD_CHANGE, C_START) else None,
        source=src if action in (C_FIELD_CHANGE, C_START) else None,
        owner=(owner or construction_engineer(view, c.cfg, w))
        if action in (C_FIELD_CHANGE, C_START)
        else None,
        reference=ref,
        routing=routing if action == C_REVIEW else None,
        effective_at=effective,
        based_on_import_id=view.import_id,
        via=VIA_OUTSIDE
        if action in CONSTRUCTION_NEEDS_REFERENCE and not user.has_role("manager", "admin")
        else None,
    )
    try:
        store.record_construction(c.sessions, new, _seen(seen_construction), rules)
    except store.Conflict:
        return _refuse(
            request, c, user, job_key, back, False, "",
            "This job's construction record just changed. Review the current state before trying again.",
        )  # fmt: skip
    except wc.ConstructionError as exc:
        return refuse(str(exc), 409)
    return _back_to_job(job_key, back, done=panel)


# ---- re-engineering --------------------------------------------------------------------------


@router.get("/reengineering")
def reengineering_page(
    request: Request,
    show: str = "open",
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    show = show if show in ("open", "all") else "open"
    view = c.view()
    all_rows = reengineering_rows(user, view, c.cfg, show)
    names = {u.id: u.name for u in c.cfg.users.users.values()}
    params = report_params(request, "q", "market", "stage", "owner")
    rows = []
    for r in all_rows:
        w, e = r["w"], r["e"]
        owner = names.get(e.owner, e.owner) if e.owner else "Unassigned"
        if (
            params.get("market", w.market) == w.market
            and params.get("stage", r["stage"]) == r["stage"]
            and params.get("owner", owner) == owner
            and matches(
                params.get("q"),
                w.job_key,
                w.project_title,
                w.vendor,
                w.municipality,
                owner,
                r["label"],
                e.reason_text,
                e.reason_code,
                e.raised_at,
            )
        ):
            rows.append(r)
    every_fc = construction_rows(user, view, c.cfg, show)
    field_changes = _filter_field_changes(every_fc, params, names)
    if wants_csv(request):
        keys = dict.fromkeys(
            [r["w"].job_key for r in rows] + [r["w"].job_key for r in field_changes]
        )
        return light_plan_csv((view.effective[k] for k in keys), c.clock.now(), layout=c.cfg.layout)
    if wants_xlsx(request):
        return xlsx_sections(
            "lp-workflow-reengineering.xlsx",
            (
                "Re-engineering",
                (
                    "Job ID",
                    "Project",
                    "Market",
                    "Town",
                    "Stage",
                    "Needed",
                    "Owner",
                    "Raised",
                    "Raised by",
                    "Reason",
                    "Details",
                ),
                (
                    (
                        r["w"].job_key,
                        r["w"].project_title,
                        r["w"].market,
                        r["w"].municipality,
                        r["label"],
                        r["w"].action,
                        names.get(r["e"].owner, r["e"].owner),
                        r["e"].raised_at,
                        names.get(r["e"].raised_by, r["e"].raised_by),
                        r["e"].reason_code,
                        r["e"].reason_text,
                    )
                    for r in rows
                ),
            ),
            (
                "Field changes",
                (
                    "Job ID",
                    "Project",
                    "Market",
                    "Town",
                    "Field change",
                    "State",
                    "Needed",
                    "Owner",
                    "Started",
                    "Reason category",
                    "Details",
                    "Revision",
                    "Source",
                    "Routing",
                    "Closed out",
                ),
                (
                    (
                        r["w"].job_key,
                        r["w"].project_title,
                        r["w"].market,
                        r["w"].municipality,
                        r["cycle"].number,
                        r["label"],
                        r["w"].action,
                        r["owner"],
                        r["cycle"].started_on,
                        r["reason"],
                        r["cycle"].detail,
                        r["cycle"].revision,
                        r["cycle"].source,
                        r["route"],
                        r["cycle"].ended_on,
                    )
                    for r in field_changes
                ),
            ),
        )
    return render(
        request,
        "reengineering.html",
        {
            "rows": rows,
            "field_changes": field_changes,
            "show": show,
            "names": names,
            "report_params": params,
            "report_fields": (
                ("q", "Search escalations", None),
                (
                    "market",
                    "Market",
                    choices([r["w"].market for r in all_rows] + [r["w"].market for r in every_fc]),
                ),
                (
                    "stage",
                    "Stage",
                    sorted(
                        {(r["stage"], r["label"]) for r in all_rows}
                        | {(r["stage"], r["label"]) for r in every_fc}
                    ),
                ),
                (
                    "owner",
                    "Owner",
                    choices(
                        [names.get(r["e"].owner, r["e"].owner) or "Unassigned" for r in all_rows]
                        + [r["owner"] for r in every_fc]
                    ),
                ),
            ),
        },
    )


def _filter_field_changes(rows: list, params: dict, names: dict) -> list:
    """The report's filters, applied to field-change cycles the same way as to escalations."""
    out = []
    for r in rows:
        w = r["w"]
        if (
            params.get("market", w.market) == w.market
            and params.get("stage", r["stage"]) == r["stage"]
            and params.get("owner", r["owner"]) == r["owner"]
            and matches(
                params.get("q"),
                w.job_key,
                w.project_title,
                w.vendor,
                w.municipality,
                r["owner"],
                r["label"],
                r["reason"],
                r["cycle"].detail,
                r["cycle"].revision,
                r["cycle"].source,
            )
        ):
            out.append(r)
    return out


def _escalation(c: AppContext, user: User, escalation_id: int):
    view = c.view()
    e = next((x for x in view.records.escalations if x.id == escalation_id), None)
    if e is None:
        raise HTTPException(404)
    w = view.by_key.get(e.job_key)
    if w is None or not can_view_item(user, w, markets_of(view, c.cfg)):
        raise AccessDenied(NO_ACCESS)
    return view, e, w


@router.post("/reengineering/{escalation_id}/triage")
def triage(
    request: Request,
    escalation_id: int,
    owner: str = Form(""),
    note_text: str = Form(""),
    back: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    view, e, w = _escalation(c, user, escalation_id)
    engineers = markets_of(view, c.cfg).engineers_for(e.market)
    owner = owner.strip()
    if owner and owner not in engineers:
        raise HTTPException(400, "Pick an engineer on this job's market as the owner.")
    store.add_step(
        c.sessions,
        escalation_id=e.id,
        step="triaged",
        owner=owner or None,
        note=store.clean_text(note_text),
        taken_by=user.id,
        taken_at=c.clock.now(),
    )
    return _back_to_job(e.job_key, back)


@router.post("/reengineering/{escalation_id}/close")
def close(
    request: Request,
    escalation_id: int,
    note_text: str = Form(""),
    back: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    _view, e, _w = _escalation(c, user, escalation_id)
    words = store.clean_text(note_text)
    if not words:
        raise HTTPException(400, "Say why the re-engineering is closed.")
    store.add_step(
        c.sessions,
        escalation_id=e.id,
        step="closed",
        owner=None,
        note=words,
        taken_by=user.id,
        taken_at=c.clock.now(),
    )
    return _back_to_job(e.job_key, back)


# ---- coverage --------------------------------------------------------------------------------


@router.get("/coverage")
def coverage_page(request: Request, user: User = Depends(require_role("manager", "admin"))):
    """Cover moved to the Markets & people page."""
    params = report_params(request, "q", "region", "assignment", "format")
    path = "/markets" + (f"?{urlencode(params)}" if params else "")
    return RedirectResponse(
        path if wants_csv(request) or wants_xlsx(request) else path + "#cover", status_code=303
    )


@router.get("/markets")
def markets_page(
    request: Request,
    add: str = "",
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    today = c.clock.today()
    view = c.view()
    seed = next((ch for ch in view.records.market_changes if ch.source == "seed"), None)
    all_rows = market_rows(view, c.cfg, today)
    unlinked = unlinked_markets(view, c.cfg)
    names = {u.id: u.name for u in c.cfg.users.users.values()}
    params = report_params(request, "q", "region", "assignment")
    assignment = params.get("assignment")
    rows = [
        r
        for r in all_rows
        if (not params.get("region") or r["region"] == params["region"])
        and assignment != "unlinked"
        and (assignment != "no_engineer" or not r["engineers"])
        and (assignment != "no_permitting" or not r["permitting"])
        and matches(
            params.get("q"),
            r["code"],
            r["name"],
            r["region"],
            *(names.get(person, person) for person in r["engineers"] + r["permitting"]),
            *(names.get(x["c"].engineer, x["c"].engineer) for x in r["covers"]),
        )
    ]
    unlinked = (
        [r for r in unlinked if matches(params.get("q"), r["code"])]
        if (not params.get("region") and assignment in (None, "unlinked"))
        else []
    )
    timeline = coverage_timeline(view, today, {r["code"] for r in rows})
    if wants_csv(request) or wants_xlsx(request):
        return xlsx_sections(
            "lp-workflow-markets.xlsx",
            (
                "Markets",
                (
                    "Market",
                    "Name",
                    "Region",
                    "Engineers",
                    "Permitting",
                    "Open jobs",
                    "Unassigned jobs",
                ),
                (
                    (
                        r["code"],
                        r["name"],
                        r["region"],
                        "; ".join(names.get(e, e) for e in r["engineers"]),
                        "; ".join(names.get(e, e) for e in r["permitting"]),
                        r["open"],
                        r["unassigned"],
                    )
                    for r in rows
                ),
            ),
            (
                "Cover",
                ("Market", "Engineer", "Starts", "Ends", "Active"),
                (
                    (
                        r["code"],
                        names.get(x["c"].engineer, x["c"].engineer),
                        x["c"].starts_on,
                        x["c"].ends_on,
                        "Yes" if x["active"] else "No",
                    )
                    for r in rows
                    for x in r["covers"]
                ),
            ),
            (
                "Unlinked markets",
                ("Market", "Open jobs"),
                ((r["code"], r["jobs"]) for r in unlinked),
            ),
            (
                "Coverage history",
                ("Market", "Engineer", "First day", "Last day (inclusive)", "Status", "Overlap"),
                (
                    (
                        r["cover"].market,
                        names.get(r["cover"].engineer, r["cover"].engineer),
                        r["cover"].starts_on,
                        r["cover"].ends_on,
                        r["status"],
                        r["overlap"],
                    )
                    for r in timeline
                ),
            ),
        )
    return render(
        request,
        "markets.html",
        {
            "rows": rows,
            "all_rows": all_rows,
            "coverage_timeline": timeline,
            "unlinked": unlinked,
            "engineers": sorted(c.cfg.users.with_role("engineer"), key=lambda u: u.name),
            "permitting": sorted(c.cfg.users.with_role("permitting"), key=lambda u: u.name),
            "names": names,
            "report_params": params,
            "report_fields": (
                ("q", "Market or person", None),
                ("region", "Region", choices(r["region"] for r in all_rows)),
                (
                    "assignment",
                    "Assignment",
                    [
                        ("no_engineer", "No engineer"),
                        ("no_permitting", "No permitting member"),
                        ("unlinked", "Unlinked markets"),
                    ],
                ),
            ),
            "today": today,
            "seeded_at": seed.changed_at if seed else None,
            "add_code": add.strip().upper()[:20]
            if MARKET_CODE.fullmatch(add.strip().upper())
            else "",
        },
    )


MARKET_CODE = re.compile(r"[A-Z][A-Z0-9]{0,19}")


def _person(cfg, person: str, role: str):
    u = cfg.users.get(person)
    if u is None or not u.has_role(role):
        raise HTTPException(400, f"Pick a person with the {role} role from the list.")
    return u


@router.post("/markets/add")
def markets_add(
    request: Request,
    code: str = Form(""),
    name: str = Form(""),
    region: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    code = code.strip().upper()
    if not MARKET_CODE.fullmatch(code):
        raise HTTPException(
            400, "A market code is letters and digits, starting with a letter, like MKTA1."
        )
    base = base_markets_of(c.view(), c.cfg)
    if code in base.markets:
        raise HTTPException(400, "That market is already on the list.")
    store.change_markets(
        c.sessions,
        base,
        [
            {
                "kind": "market",
                "market": code,
                "name": store.clean_text(name, 80) or code,
                "region": store.clean_text(region, 40),
            }
        ],
        user.id,
        c.clock.now(),
    )
    return RedirectResponse(f"/markets#m-{code}", status_code=303)


def _staffing_impact(before, after, code, role, person):
    next_jobs = after.by_key

    def members(job):
        return (job.assignees or job.watchers) if role == "engineer" else job.permitting_assignees

    rows = []
    for job in sorted(before.work_items, key=lambda w: w.job_key):
        if job.market != code or job.court in ("done", "excluded"):
            continue
        next_job = next_jobs[job.job_key]
        prior, following = members(job), members(next_job)
        lost_access = bool(
            person
            and can_view_item(person, job, before.markets)
            and not can_view_item(person, next_job, after.markets)
        )
        if prior != following or job.court != next_job.court or lost_access:
            rows.append(
                {
                    "key": job.job_key,
                    "before": prior,
                    "after": following,
                    "before_court": job.court,
                    "after_court": next_job.court,
                    "lost_access": lost_access,
                }
            )
    return rows


def _roster_removal(c, session, code, role, person, actor):
    before = c.reader.transaction_view(session)
    base = base_markets_of(before, c.cfg)
    market = base.markets.get(code)
    if market is None:
        raise HTTPException(404)
    if role not in ("engineer", "permitting"):
        raise HTTPException(400, "Choose an engineer or a permitting member.")
    roster = market.engineers if role == "engineer" else market.permitting
    if person not in roster:
        raise HTTPException(409, "This person is no longer on the market roster.")
    after = c.reader.transaction_view(session, roster_removal=(code, role, person))
    return base, {
        "market": code,
        "role": role,
        "person": person,
        "actor": actor,
        "roster": list(roster),
        "rows": _staffing_impact(before, after, code, role, c.cfg.users.get(person)),
    }


def _roster_token(c):
    return URLSafeTimedSerializer(c.settings.secret_key, salt="lp-flow-roster-removal")


@router.get("/markets/{code}/removal")
def preview_roster_removal(
    request: Request,
    code: str,
    role: str,
    person: str,
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    with c.sessions() as session:
        _, preview = _roster_removal(c, session, code, role, person, user.id)
    return render(
        request,
        "staffing_preview.html",
        {
            "preview": preview,
            "token": _roster_token(c).dumps(preview),
            "title": "Review roster removal",
            "confirm": "Confirm removal",
            "names": {u.id: u.name for u in c.cfg.users.users.values()},
        },
    )


@router.post("/markets/{code}/people")
def markets_people(
    request: Request,
    code: str,
    action: str = Form(""),
    person: str = Form(""),
    role: str = Form(""),
    preview_token: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    """Link or unlink an engineer or permitting member, or make an engineer the primary."""
    check_csrf(request, csrf)
    if preview_token:
        try:
            preview = _roster_token(c).loads(preview_token, max_age=3600)
        except BadData as exc:
            raise HTTPException(400, "Open a fresh roster removal preview.") from exc
        if action != "unlink" or (
            preview["market"],
            preview["role"],
            preview["person"],
            preview["actor"],
        ) != (code, role, person, user.id):
            raise HTTPException(400, "Confirm your own roster removal preview.")
        with c.sessions.begin() as session:
            store._lock(session)
            base, current = _roster_removal(c, session, code, role, person, user.id)
            if current != preview:
                raise HTTPException(
                    409,
                    "Roster or assignment details changed. Open a new preview before removing this person.",
                )
            store.append_market_changes(
                session,
                base,
                [{"kind": action, "market": code, "person": person, "role": role}],
                user.id,
                c.clock.now(),
            )
        return RedirectResponse(f"/markets#m-{code}", status_code=303)
    base = base_markets_of(c.view(), c.cfg)
    m = base.markets.get(code)
    if m is None:
        raise HTTPException(404)
    if role not in ("engineer", "permitting") or action not in ("link", "unlink", "primary"):
        raise HTTPException(400, "That change is not possible.")
    if action != "unlink":
        _person(c.cfg, person, role)
    linked = m.engineers if role == "engineer" else m.permitting
    if action == "link" and person in linked:
        raise HTTPException(400, "That person is already linked to this market.")
    if action in ("unlink", "primary") and person not in linked:
        raise HTTPException(400, "That person is not linked to this market.")
    if action == "primary" and role != "engineer":
        raise HTTPException(400, "Only engineers have a primary.")
    store.change_markets(
        c.sessions,
        base,
        [{"kind": action, "market": code, "person": person, "role": role}],
        user.id,
        c.clock.now(),
    )
    return RedirectResponse(f"/markets#m-{code}", status_code=303)


# ---- per-job reassignment (M11) --------------------------------------------------------------


@router.post("/items/{job_key:path}/assign")
def assign(
    request: Request,
    job_key: str,
    role: str = Form(""),
    person: str = Form(""),
    reason_code: str = Form(""),
    reason_text: str = Form(""),
    back: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    view = c.view()
    w = view.by_key.get(job_key)
    lp = view.items.get(job_key)
    if w is None or lp is None:
        raise HTTPException(404)
    if role not in ("engineer", "permitting", "vendor"):
        raise HTTPException(400, "Choose engineer, permitting member or vendor.")
    person = person.strip()
    if role == "vendor":
        if person and person not in known_vendors(view):
            raise HTTPException(400, "Pick a vendor from the list.")
        if person == (lp.vendor or ""):
            person = ""  # choosing Light Plan's own vendor withdraws a change
    elif person:
        _person(c.cfg, person, role)
    # Giving a job that nobody holds to someone needs no reason; taking it from someone does.
    held = {
        "engineer": bool(w.assignees or w.watchers),
        "permitting": bool(w.permitting_assignees),
        "vendor": True,
    }[role]
    code, words = _reason(
        c.cfg, "reassign", reason_code, reason_text, required=bool(person) and held
    )
    store.add_assignment(
        c.sessions,
        job_key=w.job_key,
        objectid=w.objectid,
        job_id=w.job_id,
        role=role,
        person=person or None,
        based_on_vendor=lp.vendor,
        based_on_import_id=view.import_id,
        reason_code=code,
        reason_text=words,
        assigned_by=user.id,
        assigned_at=c.clock.now(),
    )
    destination, _, anchor = back.rpartition("#")
    if anchor in ("unassigned", "permitting") and (
        destination == "/todo" or destination.startswith("/todo?")
    ):
        params = {
            name: value
            for name, value in parse_qsl(destination.partition("?")[2])
            if name in ("q", "market", "section")
        }
        target = "/todo" + (f"?{urlencode(params)}" if params else "")
        return RedirectResponse(f"{target}#{anchor}", status_code=303)
    return _back_to_job(job_key, back)


# ---- Priority One ----------------------------------------------------------------------------

PRIORITY_BACK = re.compile(r"^/(board|queue)?(\?[A-Za-z0-9_=&%.+~-]*)?$")


@router.post("/items/{job_key:path}/priority")
def priority(
    request: Request,
    job_key: str,
    state: str = Form(""),
    reason: str = Form(""),
    back: str = Form(""),
    anchor: str = Form(""),
    to_board: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    """Set or clear Priority One. Managers and admins only, checked here on the server. The state
    is re-read inside the transaction, so a repeated click records nothing the second time."""
    check_csrf(request, csrf)
    view = c.view()
    w = view.by_key.get(job_key)
    if w is None:
        raise HTTPException(404)
    if state not in ("on", "off"):
        raise HTTPException(400, "Choose whether to set or clear Priority One.")
    if state == "on" and w.court in ("done", "excluded"):
        raise HTTPException(400, "A finished or cancelled job cannot be given Priority One.")
    store.set_priority(
        c.sessions,
        job_key=w.job_key,
        objectid=w.objectid,
        job_id=w.job_id,
        on=state == "on",
        reason=reason,
        by=user.id,
        at=c.clock.now(),
    )
    target = back if PRIORITY_BACK.fullmatch(back) else ""
    if not target.startswith("/board") and to_board:
        target = "/board"  # from the job page: show the board with a confirmation
    if target.startswith("/board"):
        words = (reason or "").strip()
        text = (
            f"Priority One set on {w.job_key}." + (f" Reason: {words[:200]}" if words else "")
            if state == "on"
            else f"Priority One cleared on {w.job_key}."
        )
        request.session["board_flash"] = {"kind": "ok", "text": text}
        if re.fullmatch(r"lane-\d+", anchor or ""):
            target += f"#{anchor}"
    if target:  # the board or list the click came from
        return RedirectResponse(target, status_code=303)
    return _back_to_job(job_key, back)


@router.post("/coverage/add")
def coverage_add(
    request: Request,
    market: str = Form(""),
    engineer: str = Form(""),
    starts_on: str = Form(""),
    ends_on: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    cfg = c.cfg
    base = base_markets_of(c.view(), cfg)
    if market not in base.markets:
        raise HTTPException(400, "Pick a market from the list.")
    person = cfg.users.get(engineer)
    if person is None or not person.has_role("engineer"):
        raise HTTPException(400, "Pick an engineer from the list.")
    if engineer in base.markets[market].engineers:
        raise HTTPException(400, "That engineer is already linked to this market.")
    try:
        start = date.fromisoformat(starts_on) if starts_on.strip() else None
        end = date.fromisoformat(ends_on) if ends_on.strip() else None
    except ValueError:
        raise HTTPException(400, "Enter dates as dates, for example 2026-12-15.") from None
    if start and end and end < start:
        raise HTTPException(400, "The last day is before the first day.")
    if end and end < c.clock.today():
        raise HTTPException(400, "The last day has already passed.")
    store.add_cover(
        c.sessions,
        market=market,
        engineer=engineer,
        starts_on=start,
        ends_on=end,
        changed_by=user.id,
        changed_at=c.clock.now(),
    )
    return RedirectResponse("/markets#cover", status_code=303)


@router.post("/coverage/{cover_id}/end")
def coverage_end(
    request: Request,
    cover_id: int,
    csrf: str = Form(""),
    preview_token: str = Form(""),
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    if preview_token:
        serializer = URLSafeTimedSerializer(c.settings.secret_key, salt="lp-flow-coverage-end")
        try:
            preview = serializer.loads(preview_token, max_age=3600)
        except BadData as exc:
            raise HTTPException(400, "Open a fresh coverage preview.") from exc
        if (preview["cover_id"], preview["actor"]) != (cover_id, user.id):
            raise HTTPException(400, "Confirm your own coverage preview.")
        with c.sessions.begin() as session:
            store._lock(session)
            current = _cover_end_preview(c, session, cover_id, user.id)
            if current != preview:
                raise HTTPException(
                    409,
                    "Coverage or assignment details changed. Open a new preview before ending cover.",
                )
            store.append_cover_end(session, cover_id, user.id, c.clock.now())
        return RedirectResponse(f"/markets#m-{current['market']}", status_code=303)
    if not store.end_cover(c.sessions, cover_id, user.id, c.clock.now()):
        raise HTTPException(404)
    return RedirectResponse("/markets#cover", status_code=303)


def _cover_end_preview(c, session, cover_id, actor):
    before = c.reader.transaction_view(session)
    cover = next((item for item in before.records.covers if item.id == cover_id), None)
    if cover is None:
        raise HTTPException(404)
    if cover.ended_at or (cover.ends_on and cover.ends_on < c.clock.today()):
        raise HTTPException(409, "This coverage has already ended.")
    after = c.reader.transaction_view(session, ending_cover=cover_id)
    return {
        "cover_id": cover_id,
        "actor": actor,
        "market": cover.market,
        "role": "engineer",
        "person": cover.engineer,
        "active": cover.active_on(c.clock.today()),
        "rows": _staffing_impact(
            before, after, cover.market, "engineer", c.cfg.users.get(cover.engineer)
        ),
    }


@router.get("/coverage/{cover_id}/end")
def preview_coverage_end(
    request: Request,
    cover_id: int,
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    with c.sessions() as session:
        preview = _cover_end_preview(c, session, cover_id, user.id)
    serializer = URLSafeTimedSerializer(c.settings.secret_key, salt="lp-flow-coverage-end")
    return render(
        request,
        "staffing_preview.html",
        {
            "preview": preview,
            "token": serializer.dumps(preview),
            "title": "Review end of cover",
            "confirm": "Confirm end of cover",
            "names": {u.id: u.name for u in c.cfg.users.users.values()},
        },
    )


# ---- the Light Plan update file --------------------------------------------------------------

# New columns go at the end so a reader of the older file keeps working.
LP_COLUMNS = (
    "decision_id", "job_id", "objectid", "action", "set_status", "set_engineering_approved",
    "clear_engineering_approved", "set_internal_redline", "set_engineering_in_progress",
    "expect_status", "expect_permit_status", "reason", "decided_by", "decided_at", "row_hash",
    "assignment_id", "set_vendor", "expect_vendor",
    "set_permit_status", "set_engineering_received", "clear_vendor",
)  # fmt: skip


def lp_updates_csv(rows: list[dict]) -> str:
    buf = io.StringIO()
    out = csv.writer(buf)
    out.writerow(LP_COLUMNS)
    for r in rows:
        out.writerow([safe_cell(r.get(k)) for k in LP_COLUMNS])
    return buf.getvalue()


@router.get("/admin/lp-updates.csv")
def lp_updates(
    request: Request,
    user: User = Depends(require_role("admin", "manager")),
    c: AppContext = Depends(ctx),
):
    view = c.view()
    params = report_params(request, "market", "q")
    items = {w.objectid: w for w in view.work_items}
    objectids = set()
    for row in lp_update_rows(view):
        w = items.get(row["objectid"])
        if params.get("market") and (not w or w.market != params["market"]):
            continue
        if matches(
            params.get("q"), row["job_id"], w.project_title if w else None, w.vendor if w else None
        ):
            objectids.add(row["objectid"])
    return light_plan_csv(
        (item for item in view.effective.values() if item.objectid in objectids),
        c.clock.now(),
        layout=c.cfg.layout,
    )


# ---- manager to-do (D16) ---------------------------------------------------------------------


TODO_SECTIONS = {
    "needs_decision": "Waiting on you",
    "unassigned_engineer": "Unassigned engineering",
    "unassigned_permitting": "Unassigned permitting",
    "unlinked": "Unlinked markets",
    "contradicted": "Light Plan disagreements",
    "no_owner": "Re-engineering without an owner",
    "late_no_note": "Late jobs without a note",
    "cover_ending": "Coverage ending",
    "vendor_waiting": "Vendor changes waiting for Light Plan",
    "custom_reasons": "Custom reasons",
    "intake_unmatched": "Deliveries without a matching job",
    "intake_check": "Deliveries to check",
    "flagged_issues": "Issues flagged by engineers",
    "gdb_late": "GDBs late from vendors",
}


# Sections in the order a manager should look at them. "Waiting on you" is the engineers' own
# asks (a note whose reason is configured under needs_manager, and flagged issues).
TODO_ORDER = (
    "needs_decision",
    "flagged_issues",
    "contradicted",
    "no_owner",
    "gdb_late",
    "unassigned_engineer",
    "unassigned_permitting",
    "intake_unmatched",
    "intake_check",
    "unlinked",
    "late_no_note",
    "vendor_waiting",
    "cover_ending",
    "custom_reasons",
)


def todo_layout(groups: dict, selected: str | None) -> tuple[list[str], list[str]]:
    """The sections to draw (those with something in them, most urgent first) and the names of the
    empty ones. Flagged issues are drawn inside "Waiting on you", so they share its slot."""
    if selected:
        shown = "needs_decision" if selected == "flagged_issues" else selected
        return [shown], []
    full = [k for k in TODO_ORDER if groups.get(k)]
    order = [k for k in full if k != "flagged_issues"]
    if "flagged_issues" in full and "needs_decision" not in order:
        order.insert(0, "needs_decision")
    empty = [TODO_SECTIONS[k] for k in TODO_ORDER if k not in full and k != "flagged_issues"]
    return order, empty


def _todo_entries(data, market_by_object, names):
    for r in data["needs_decision"]:
        n = r["note"]
        yield (
            "needs_decision",
            r,
            (
                r["w"].market,
                r["w"].job_key,
                r["w"].project_title,
                names.get(n.written_by, n.written_by),
                r["w"].vendor,
                n.text,
                r["w"].age_days,
                n.written_at,
                None,
            ),
        )
    for key in ("unassigned_engineer", "unassigned_permitting", "late_no_note", "vendor_waiting"):
        for w in data[key]:
            yield (
                key,
                w,
                (
                    w.market,
                    w.job_key,
                    w.project_title,
                    names.get(w.primary_assignee, w.primary_assignee),
                    w.vendor,
                    w.action,
                    w.age_days,
                    None,
                    None,
                ),
            )
    for r in data["unlinked"]:
        yield "unlinked", r, (r["code"], None, None, None, None, None, None, None, r["jobs"])
    for r in data["contradicted"]:
        yield (
            "contradicted",
            r,
            (
                market_by_object.get(r["objectid"]),
                r["job_key"] or r["job_id"],
                None,
                None,
                None,
                r["message"],
                None,
                None,
                None,
            ),
        )
    for r in data["no_owner"]:
        w = r["w"]
        yield (
            "no_owner",
            r,
            (
                w.market,
                w.job_key,
                w.project_title,
                None,
                w.vendor,
                r["e"].reason_code or r["e"].reason_text,
                None,
                r["e"].raised_at,
                None,
            ),
        )
    for cover in data["cover_ending"]:
        yield (
            "cover_ending",
            cover,
            (
                cover.market,
                None,
                None,
                names.get(cover.engineer, cover.engineer),
                None,
                None,
                None,
                cover.ends_on,
                None,
            ),
        )
    for case in data["intake_unmatched"]:
        yield (
            "intake_unmatched",
            case,
            (
                intake_market(case.job_text),
                case.job_text,
                None,
                names.get(case.recorded_by, case.recorded_by),
                case.vendor,
                f"{case.reference}. Arrived {stamp(case.received_at)}. "
                + (
                    "Several jobs match this ID."
                    if case.reason == "ambiguous"
                    else "No job has this ID."
                ),
                None,
                case.recorded_at,
                None,
            ),
        )
    for r in data["intake_check"]:
        yield (
            "intake_check",
            r,
            (
                r["w"].market,
                r["w"].job_key,
                r["w"].project_title,
                names.get(r["d"].recorded_by, r["d"].recorded_by),
                r["d"].vendor,
                f"{r['d'].reference}: " + "; ".join(FLAG_LABELS[f] for f in r["d"].flags),
                None,
                r["d"].recorded_at,
                None,
            ),
        )
    for r in data["flagged_issues"]:
        e = r["e"]
        yield (
            "flagged_issues",
            r,
            (
                r["w"].market,
                r["w"].job_key,
                r["w"].project_title,
                names.get(e.actor, e.actor),
                r["w"].vendor,
                e.context["outcome"],
                None,
                e.recorded_at,
                None,
            ),
        )
    for r in data["gdb_late"]:
        w, g = r["w"], r["g"]
        yield (
            "gdb_late",
            r,
            (
                w.market,
                w.job_key,
                w.project_title,
                names.get(w.primary_assignee or (w.watchers[0] if w.watchers else None)),
                g.vendor,
                f"GDBs due {fmt_due_at(g.due_at)}, {g.days_late} day{'s' if g.days_late != 1 else ''} late",
                g.days_late,
                g.due_at,
                None,
            ),
        )
    for r in data["custom_reasons"]:
        yield (
            "custom_reasons",
            r,
            (
                None,
                None,
                None,
                None,
                None,
                f"{ACTION_PAST.get(r['purpose'], 'Note on a job')}: {r['text']}",
                None,
                None,
                r["count"],
            ),
        )


@router.get("/todo")
def todo_page(
    request: Request,
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    view = c.view()
    today = c.clock.today()
    params = report_params(request, "q", "market", "section")
    market = params.get("market")
    records = view.records
    if market:
        keys = {w.job_key for w in view.work_items if w.market == market}
        records = replace(
            records,
            decisions=[r for r in records.decisions if r.job_key in keys],
            notes=[r for r in records.notes if r.job_key in keys],
        )
    names = {u.id: u.name for u in c.cfg.users.users.values()}
    data = manager_todo(view, c.cfg, today, market=market) | {
        "custom_reasons": custom_reason_counts(records, c.clock.now() - timedelta(days=90))
    }
    market_by_object = {i.objectid: i.market for i in view.items.values()}
    groups: dict[str, list] = {k: [] for k in TODO_SECTIONS}
    exported = []
    for key, row, columns in _todo_entries(data, market_by_object, names):
        if (
            params.get("section", key) == key
            and (not market or key == "custom_reasons" or columns[0] == market)
            and matches(params.get("q"), TODO_SECTIONS[key], *columns)
        ):
            groups[key].append(row)
            exported.append((TODO_SECTIONS[key], *columns))
    if wants_csv(request):
        objectids = {
            w.objectid
            for key in (
                "unassigned_engineer",
                "unassigned_permitting",
                "late_no_note",
                "vendor_waiting",
            )
            for w in groups[key]
        }
        objectids.update(row["w"].objectid for row in groups["no_owner"])
        objectids.update(row["w"].objectid for row in groups["needs_decision"])
        objectids.update(row["w"].objectid for row in groups["intake_check"])
        objectids.update(row["objectid"] for row in groups["contradicted"])
        return light_plan_csv(
            (item for item in view.effective.values() if item.objectid in objectids),
            c.clock.now(),
            layout=c.cfg.layout,
        )
    if wants_xlsx(request):
        return xlsx_response(
            "lp-workflow-todo.xlsx",
            (
                "Section",
                "Market",
                "Job ID",
                "Project",
                "Person",
                "Vendor",
                "Details",
                "Waiting days",
                "Date",
                "Count",
            ),
            exported,
        )
    order, empty = todo_layout(groups, params.get("section"))
    return render(
        request,
        "todo.html",
        groups
        | {
            "todo_order": order,
            "todo_empty": empty,
            "limit": data["limit"],
            "actionable": sum(len(groups[key]) for key in TODO_ACTIONABLE),
            "selected_section": params.get("section"),
            "report_params": params,
            "report_fields": (
                ("q", "Search to-do", None),
                ("market", "Market", choices(w.market for w in view.work_items)),
                ("section", "To-do section", TODO_SECTIONS.items()),
            ),
            "engineers": sorted(c.cfg.users.with_role("engineer"), key=lambda u: u.name),
            "permitting": sorted(c.cfg.users.with_role("permitting"), key=lambda u: u.name),
            "names": names,
            "action_past": ACTION_PAST,
            "delivery_flags": FLAG_LABELS,
        },
    )


# ---- saved views (M2) ------------------------------------------------------------------------


@router.post("/views/save")
def save_view(
    request: Request,
    name: str = Form(""),
    query: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    label = store.clean_text(name, 60)
    if not label:
        raise HTTPException(400, 'Give the view a name, for example "My late redlines".')
    f = QueueFilters.from_query(dict(parse_qsl(query[:2000])))  # only known filters survive
    clean = urlencode(f.as_query())
    if not store.save_view(c.sessions, user.id, label, clean, c.clock.now()):
        raise HTTPException(400, f"You can keep {store.MAX_VIEWS} saved views. Delete one first.")
    return RedirectResponse(f"/?{clean}", status_code=303)


@router.post("/views/{view_id}/delete")
def delete_view(
    request: Request,
    view_id: int,
    csrf: str = Form(""),
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    if not store.delete_view(c.sessions, user.id, view_id):
        raise HTTPException(404)
    return RedirectResponse("/queue" if c.settings.auth_mode == "demo" else "/", status_code=303)


# ---- team performance (M9, M12) --------------------------------------------------------------


def _performance_charts(d: dict) -> list:
    from cadence.web.charts import Series, line_chart

    labels = [r["week"].strftime("%d %b").lstrip("0") for r in d["open_work"]]
    open_rows = d["open_work"]

    def col(rows, key, when="has_data"):
        return [r[key] if r.get(when, True) else None for r in rows]

    flow = d["flow"]
    return [
        line_chart(
            "Open jobs by whose move, end of each week",
            labels,
            [
                Series("Engineer", 1, col(open_rows, "engineer")),
                Series("Vendor", 2, col(open_rows, "vendor")),
                Series("Permitting", 3, col(open_rows, "permitting")),
                Series("Authority", 4, col(open_rows, "authority")),
            ],
        ),
        line_chart(
            "Submissions decided each week",
            labels,
            [
                Series("Approved", 1, col(flow, "approved")),
                Series("Sent back", 2, col(flow, "sent_back")),
            ],
        ),
        line_chart(
            "Permit rejection rate each week",
            labels,
            [Series("Rejected", 1, [r["rejection_rate"] for r in flow])],
            percent=True,
        ),
    ]


PERFORMANCE_SECTIONS = (
    ("engineers", "Engineers"),
    ("vendors", "Vendors"),
    ("trends", "Weekly trends"),
)


def _performance_export(d: dict):
    engineer_keys = (
        "name",
        "reviews",
        "approved",
        "sent_back",
        "median_days",
        "within_rate",
        "send_back_rate",
        "permit_rejection_rate",
        "reengineering_rate",
        "open",
        "late",
    )
    vendor_keys = (
        "vendor",
        "holding",
        "reviews",
        "sent_back",
        "send_back_rate",
        "median_return_days",
        "on_time_rate",
        "forecast_rate",
    )
    return xlsx_sections(
        "lp-workflow-performance.xlsx",
        (
            "Engineers",
            (
                "Engineer",
                "Decisions",
                "Approved",
                "Sent back",
                "Median days",
                "Within target (rate)",
                "Sent back (rate)",
                "Permit rejected (rate)",
                "Reopened (rate)",
                "Open now",
                "Late now",
            ),
            ((r.get(k) for k in engineer_keys) for r in d["engineers"]),
        ),
        (
            "Vendors",
            (
                "Vendor",
                "Holding now",
                "Decisions",
                "Sent back",
                "Sent back (rate)",
                "Median return days",
                "On time (rate)",
                "Met forecast (rate)",
            ),
            ((r.get(k) for k in vendor_keys) for r in d["vendors"]),
        ),
        (
            "Weekly open work",
            ("Week", "Engineer jobs", "Vendor jobs", "Permitting jobs", "Authority jobs"),
            (
                (
                    r["week"],
                    *(
                        r[key] if r["has_data"] else None
                        for key in ("engineer", "vendor", "permitting", "authority")
                    ),
                )
                for r in d["open_work"]
            ),
        ),
        (
            "Weekly outcomes",
            ("Week", "Approved", "Sent back", "Permit rejected (rate)"),
            (
                (
                    r["week"],
                    r["approved"] if r["has_data"] else None,
                    r["sent_back"] if r["has_data"] else None,
                    r["rejection_rate"],
                )
                for r in d["flow"]
            ),
        ),
    )


@router.get("/performance")
def performance_page(
    request: Request,
    days: int | None = None,
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    view = c.view()
    with c.sessions() as s:
        d = performance(s, view, c.cfg, c.clock.today(), days)
    params = report_params(request, "q", "section")
    section = params.get("section", "")
    show_trends = section == "trends" or (not section and not params.get("q"))
    d["engineers"] = (
        [r for r in d["engineers"] if matches(params.get("q"), r["name"])]
        if section in ("", "engineers")
        else []
    )
    d["vendors"] = (
        [r for r in d["vendors"] if matches(params.get("q"), r["vendor"])]
        if section in ("", "vendors")
        else []
    )
    for key in ("open_work", "flow"):
        d[key] = (
            [r for r in d[key] if r["week"] >= d["start"] - timedelta(days=6)]
            if show_trends
            else []
        )
    if wants_csv(request) or wants_xlsx(request):
        return _performance_export(d)
    return render(
        request,
        "performance.html",
        d
        | {
            "charts": _performance_charts(d) if show_trends else [],
            "review_weeks": [
                {
                    "start": r["week"].isoformat(),
                    "end": min(r["week"] + timedelta(days=6), d["end"]).isoformat(),
                }
                for r in d["open_work"]
            ]
            if view.workflow_owned
            else [],
            "show_trends": show_trends,
            "report_params": params,
            "performance_section": section,
            "report_fields": (
                ("q", "Engineer or vendor name", None),
                ("section", "Report section", PERFORMANCE_SECTIONS),
            ),
        },
    )
