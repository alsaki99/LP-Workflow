"""GET /lessons and POST /lessons/{id}/tag (handover Chunk 27)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import or_, select

from cadence.core.models import User
from cadence.rules.workitems import visible_markets
from cadence.store.convert import row_to_record
from cadence.store.tables import LessonCandidate, SnapshotRecord
from cadence.web.deps import AppContext, check_csrf, ctx, current_user, require_role
from cadence.web.queries import markets_of, page_number, paginate
from cadence.web.rendering import render
from cadence.web.reporting import light_plan_csv, report_date, wants_csv, wants_xlsx, xlsx_response

router = APIRouter(include_in_schema=False)


def _enabled(c: AppContext) -> None:
    if not c.settings.feature_lessons:
        raise HTTPException(404)


@router.get("/lessons")
def lessons_page(
    request: Request,
    market: str | None = None,
    vendor: str | None = None,
    tag: str | None = None,
    start: str | None = None,
    end: str | None = None,
    q: str | None = None,
    page: str | None = None,
    user: User = Depends(current_user),
    c: AppContext = Depends(ctx),
):
    _enabled(c)
    stmt = select(LessonCandidate).order_by(
        LessonCandidate.captured_on.desc(), LessonCandidate.id.desc()
    )
    allowed = visible_markets(user, markets_of(c.view(), c.cfg))
    if allowed is not None:
        stmt = stmt.where(LessonCandidate.market.in_(allowed))
    scoped = stmt
    if market:
        stmt = stmt.where(LessonCandidate.market == market)
    if vendor:
        stmt = stmt.where(LessonCandidate.vendor == vendor)
    if tag == "untagged":
        stmt = stmt.where(LessonCandidate.reason_tag.is_(None))
    elif tag:
        stmt = stmt.where(LessonCandidate.reason_tag == tag)
    if d := report_date(start):
        stmt = stmt.where(LessonCandidate.captured_on >= d)
    if d := report_date(end):
        stmt = stmt.where(LessonCandidate.captured_on <= d)
    if q and q.strip():
        escaped = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{escaped}%"
        stmt = stmt.where(
            or_(
                LessonCandidate.notes_text.ilike(like, escape="\\"),
                LessonCandidate.redline_text.ilike(like, escape="\\"),
                LessonCandidate.job_id.ilike(like, escape="\\"),
            )
        )
    with c.sessions() as s:
        if wants_csv(request):
            selected = stmt.order_by(None).subquery()
            snapshots = s.scalars(
                select(SnapshotRecord).join(
                    selected,
                    (SnapshotRecord.import_id == selected.c.import_id)
                    & (SnapshotRecord.objectid == selected.c.objectid),
                )
            ).unique()
            return light_plan_csv(
                (row_to_record(row) for row in snapshots), c.clock.now(), layout=c.cfg.layout
            )
        rows = list(s.scalars(stmt))
        if wants_xlsx(request):
            return xlsx_response(
                "lp-workflow-lessons.xlsx",
                (
                    "Job ID",
                    "Captured on",
                    "Market",
                    "Vendor",
                    "Reason tag",
                    "Engineering notes",
                    "Redline summary",
                ),
                (
                    (
                        r.job_id,
                        r.captured_on,
                        r.market,
                        r.vendor,
                        r.reason_tag,
                        r.notes_text,
                        r.redline_text,
                    )
                    for r in rows
                ),
            )
        all_rows = list(s.scalars(scoped))
    shown, page, pages = paginate(rows, page_number(page))
    tag_counts: dict[str, int] = {}
    for r in all_rows:
        tag_counts[r.reason_tag or "Untagged"] = tag_counts.get(r.reason_tag or "Untagged", 0) + 1
    return render(
        request,
        "lessons.html",
        {
            "rows": shown,
            "total": len(rows),
            "page": page,
            "pages": pages,
            "tags": c.cfg.lesson_tags,
            "tag_counts": sorted(tag_counts.items(), key=lambda kv: -kv[1]),
            "markets": sorted({r.market for r in all_rows if r.market}),
            "vendors": sorted({r.vendor for r in all_rows if r.vendor}),
            "f": {
                "market": market,
                "vendor": vendor,
                "tag": tag,
                "start": start,
                "end": end,
                "q": q,
            },
            "can_tag": user.has_role("manager", "admin"),
        },
    )


@router.post("/lessons/{lesson_id}/tag")
def tag_lesson(
    request: Request,
    lesson_id: int,
    reason_tag: str = Form(""),
    csrf: str = Form(""),
    back: str = Form("/lessons"),
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    _enabled(c)
    check_csrf(request, csrf)
    if reason_tag and reason_tag not in c.cfg.lesson_tags:
        raise HTTPException(400, "Unknown tag")
    with c.sessions.begin() as s:
        row = s.get(LessonCandidate, lesson_id)
        if row is None:
            raise HTTPException(404)
        row.reason_tag = reason_tag or None
        row.tagged_by = user.id if reason_tag else None
        row.tagged_at = c.clock.now() if reason_tag else None
    dest = back if back.startswith("/lessons") else "/lessons"
    return RedirectResponse(dest, status_code=303)
