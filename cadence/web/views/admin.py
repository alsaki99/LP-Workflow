"""GET and POST /admin/imports (handover Chunk 26)."""

from __future__ import annotations

import re
import secrets
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from cadence.core.clock import BUSINESS_TZ
from cadence.core.models import User
from cadence.ingest import SUPPORTED_SUFFIXES
from cadence.store.importer import ImportOutcome, import_file
from cadence.store.tables import ImportRow
from cadence.web import demo_import
from cadence.web.deps import AppContext, check_csrf, ctx, require_role
from cadence.web.queries import page_number, paginate
from cadence.web.rendering import render
from cadence.web.reporting import (
    matches,
    report_date,
    report_params,
    wants_csv,
    wants_xlsx,
    xlsx_response,
)

router = APIRouter(include_in_schema=False)
_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def _history(c: AppContext) -> list[ImportRow]:
    with c.sessions() as s:
        return list(
            s.scalars(select(ImportRow).order_by(ImportRow.imported_at.desc(), ImportRow.id.desc()))
        )


def _practice_receipt(request: Request, c: AppContext):
    if c.settings.auth_mode == "demo" and c.settings.secret_key:
        return demo_import.load_receipt(
            request.cookies.get(demo_import.RECEIPT_COOKIE), c.settings.secret_key
        )
    return None


def _imports(request: Request, c: AppContext, outcome: ImportOutcome | None = None, status=200):
    params = report_params(request, "q", "result", "start", "end")
    after, before = report_date(params.get("start")), report_date(params.get("end"))
    rows = []
    for record in _history(c):
        imported = record.imported_at.astimezone(BUSINESS_TZ).date()
        if (
            (not after or imported >= after)
            and (not before or imported <= before)
            and (not params.get("result") or record.status == params["result"])
            and matches(params.get("q"), record.source_name, record.imported_by)
        ):
            rows.append(record)
    if request.method == "GET" and (wants_csv(request) or wants_xlsx(request)):
        return xlsx_response(
            "lp-workflow-import-history.xlsx",
            (
                "File",
                "Export taken",
                "Imported",
                "Imported by",
                "Records",
                "Issues",
                "Changes",
                "First import",
                "Result",
                "Error",
            ),
            (
                (
                    r.source_name,
                    r.taken_at,
                    r.imported_at,
                    r.imported_by,
                    r.record_count,
                    r.issue_count,
                    r.event_count,
                    "Yes" if r.is_baseline else "No",
                    r.status,
                    (r.error or "")[:120],
                )
                for r in rows
            ),
        )
    history, page, pages = paginate(rows, page_number(request.query_params.get("page")))
    return render(
        request,
        "imports.html",
        {
            "history": history,
            "page": page,
            "pages": pages,
            "report_params": params,
            "report_fields": (
                ("q", "File or importer", None),
                ("result", "Result", [("ok", "OK"), ("failed", "Failed")]),
                ("start", "Imported from", "date"),
                ("end", "Imported through", "date"),
            ),
            "outcome": outcome,
            "max_mb": c.settings.max_upload_mb,
            "practice_receipt": _practice_receipt(request, c),
        },
        status,
    )


@router.get("/admin/imports")
def imports_page(
    request: Request, user: User = Depends(require_role("admin")), c: AppContext = Depends(ctx)
):
    return _imports(request, c)


@router.get("/admin/imports/sample/{kind}")
def practice_sample(
    kind: Literal["valid", "invalid"],
    user: User = Depends(require_role("admin")),
    c: AppContext = Depends(ctx),
):
    if c.settings.auth_mode != "demo":
        raise HTTPException(404)
    filename, body = demo_import.SAMPLES[kind]
    return Response(
        body,
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )


async def _practice_import(request: Request, contents: bytes, user: User, c: AppContext):
    if _practice_receipt(request, c) is not None:
        return _imports(
            request, c, ImportOutcome("refused", "The practice import is already locked."), 409
        )
    outcome = await run_in_threadpool(demo_import.import_sample, contents, c.clock, user.id)
    if outcome.status != "ok":
        return _imports(request, c, outcome, 400)
    assert c.settings.secret_key is not None  # required for the hosted demo
    response = RedirectResponse("/admin/imports", status_code=303)
    response.set_cookie(
        demo_import.RECEIPT_COOKIE,
        demo_import.receipt_signer(c.settings.secret_key).dumps(outcome.counts),
        max_age=demo_import.RECEIPT_AGE,
        path="/admin/imports",
        httponly=True,
        secure=c.settings.base_url.startswith("https://"),
        samesite="lax",
    )
    return response


@router.post("/admin/imports/sample/{kind}")
async def run_practice_sample(
    request: Request,
    kind: Literal["valid", "invalid"],
    csrf: str = Form(""),
    user: User = Depends(require_role("admin")),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    if c.settings.auth_mode != "demo":
        raise HTTPException(404)
    return await _practice_import(request, demo_import.SAMPLES[kind][1], user, c)


@router.post("/admin/imports")
async def upload(
    request: Request,
    file: UploadFile = File(...),
    csrf: str = Form(""),
    user: User = Depends(require_role("admin")),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    if c.settings.auth_mode == "demo":
        return await _practice_import(
            request, await file.read(demo_import.SAMPLE_LIMIT + 1), user, c
        )
    initial_only = c.settings.import_mode == "initial"
    if initial_only and c.view().import_id:
        return _imports(
            request,
            c,
            ImportOutcome(
                "refused",
                "The initial export is already loaded. Record further changes in LP Flow.",
            ),
            409,
        )
    original = Path(file.filename or "upload").name
    suffix = Path(original).suffix.lower()
    limit = c.settings.max_upload_mb * 1024 * 1024
    outcome: ImportOutcome
    status = 200
    if suffix not in SUPPORTED_SUFFIXES:
        outcome = ImportOutcome(
            "failed",
            f"'{suffix or 'no extension'}' files are not accepted. " "Use .json, .csv or .xlsx.",
            source_name=original,
        )
        status = 400
    else:
        incoming = Path(c.settings.data_dir) / "incoming"
        incoming.mkdir(parents=True, exist_ok=True)
        stamp = c.clock.now().strftime("%Y%m%dT%H%M%S")
        dest = incoming / f"{stamp}-{secrets.token_hex(4)}-{_SAFE.sub('_', original)[-120:]}"
        size = 0
        too_big = False
        with dest.open("wb") as out:
            while chunk := await file.read(1 << 20):
                size += len(chunk)
                if size > limit:
                    too_big = True
                    break
                out.write(chunk)
        if too_big:
            dest.unlink(missing_ok=True)
            outcome = ImportOutcome(
                "failed",
                f"File is over the {c.settings.max_upload_mb} MB limit.",
                source_name=original,
            )
            status = 413
        else:
            outcome = import_file(
                dest,
                c.sessions,
                c.clock,
                emit_removed=c.cfg.rules.emit_removed_events,
                capture_lessons=c.settings.feature_lessons,
                imported_by=user.id,
                initial_only=initial_only,
                layout=c.cfg.layout,
            )
            c.reader.invalidate()
            c.reader.view()  # build it now, so the admin waits rather than the next engineer
            if outcome.status in ("failed", "refused"):
                status = 400
    return _imports(request, c, outcome, status)
