"""GET /items/{job_key} and GET /exceptions (handover Chunk 24)."""

from __future__ import annotations

from collections import Counter
from urllib.parse import parse_qsl, urlencode, urlparse

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse

from cadence.core.models import User
from cadence.core.vocab import EXCEPTION_CODES
from cadence.web.deps import AccessDenied, AppContext, ctx, current_user, require_role
from cadence.web.queries import (
    Forbidden,
    NotFound,
    item_detail,
    list_exceptions,
    neighbours,
    page_number,
    paginate,
    redline_due,
)
from cadence.web.rendering import render

router = APIRouter(include_in_schema=False)

BACK_LABELS = {
    "/": "the list",
    "/queue": "the list",
    "/manager": "the team page",
    "/exceptions": "exceptions",
    "/lessons": "lessons",
    "/find": "search results",
    "/reengineering": "re-engineering",
}


def back_link(request: Request, list_path: str = "/") -> dict:
    """Where the person came from, so Back returns to the same tab, filters and page.
    Only same-site pages from a fixed list are honoured; anything else falls back to the list."""
    default = {"url": list_path, "label": "the list", "path": list_path, "query": {}}
    ref = request.query_params.get("from") or request.headers.get("referer", "")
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
    return {"url": url, "label": BACK_LABELS[u.path], "path": u.path, "query": query}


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


@router.get("/items/{job_key:path}")
def item_page(
    request: Request, job_key: str, user: User = Depends(current_user), c: AppContext = Depends(ctx)
):
    view = c.view()
    with c.sessions() as s:
        try:
            d = item_detail(s, user, view, c.cfg, job_key)
        except NotFound:
            return RedirectResponse(f"/find?{urlencode({'q': job_key})}", status_code=303)
        except Forbidden:
            raise AccessDenied(
                "This job is in a market you are not assigned to. Ask a manager if you need access."
            ) from None
    back = back_link(request, "/queue" if c.settings.auth_mode == "demo" else "/")
    steps = (
        neighbours(user, view, c.cfg, job_key, back["query"])
        if back["path"] in ("/", "/queue")
        else None
    )
    today = c.clock.today()
    extra = {
        "key_dates": KEY_DATES,
        "back": back,
        "steps": steps,
        "redline_due_preview": redline_due(c.cfg, d["effective"], today),
        "today": today,
    }
    return render(request, "item.html", d | extra)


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
            "markets": sorted({r["market"] for r in everything if r["market"]}),
        },
    )
