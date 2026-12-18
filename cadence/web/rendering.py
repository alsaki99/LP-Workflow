"""Shared HTML rendering setup, filters, and request context."""

from __future__ import annotations

import hashlib
from pathlib import Path
from urllib.parse import quote, urlencode

from fastapi import Request
from fastapi.templating import Jinja2Templates

from cadence import __version__
from cadence.core.vocab import COURT_LABELS, EXCEPTION_HELP
from cadence.format import (
    fmt_age,
    fmt_date,
    fmt_datetime,
    fmt_due,
    fmt_due_at,
    lp_field_label,
    pluralise,
)
from cadence.web.deps import AppContext, csrf_token

HERE = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(HERE / "templates"))
templates.env.filters.update(
    date=fmt_date,
    short_date=lambda d: f"{d.day} {d:%b}",
    datetime=fmt_datetime,
    age=fmt_age,
    due=fmt_due,
    due_at=fmt_due_at,
    urlq=lambda s: quote(str(s), safe=""),
    court=lambda c: COURT_LABELS.get(c, c),
    dict_merge=lambda a, b: {**a, **b},
    dict_clean=lambda d: {k: v for k, v in d.items() if v},
    count_of=pluralise,
    lp_field=lp_field_label,
)


def _sentence(value) -> str:
    text = str(value or "")
    return text[:1].upper() + text[1:].lower()


def _lower(value) -> str:
    return str(value or "").lower()


def _permit(value) -> str:
    """'Permit Rejected' -> 'permit rejected'; 'Not Started' -> 'permit not started'."""
    text = str(value or "").lower()
    return text if text.startswith("permit") else f"permit {text}"


def _job_id_parts(key: str) -> dict:
    base, _, duplicate = str(key).partition("#")
    head, _, rest = base.partition(".")
    return {
        "market": head,
        "rest": ("." + rest) if rest else "",
        "parts": rest.split(".") if rest else [],
        "dup": duplicate,
    }


def _heat(count: int, biggest: int) -> str:
    if not count:
        return "zero"
    ratio = count / max(biggest, 1)
    return "h4" if ratio > 0.75 else "h3" if ratio > 0.5 else "h2" if ratio > 0.25 else "h1"


def _meter(age, stale_days) -> float:
    if age is None or not stale_days:
        return 0.0
    return round(min(age / stale_days, 1.0) * 100, 1)


def _filesize(n) -> str:
    n = int(n or 0)
    return f"{n / 1048576:.1f} MB" if n >= 1048576 else f"{max(1, round(n / 1024))} KB"


templates.env.filters.update(
    filesize=_filesize,
    sentence=_sentence,
    lower=_lower,
    jid=_job_id_parts,
    heat=_heat,
    meter=_meter,
    permit=_permit,
)


def _static_hashes() -> dict[str, str]:
    root = HERE / "static"
    return {
        path.relative_to(root).as_posix(): hashlib.sha1(path.read_bytes()).hexdigest()[:10]
        for path in root.rglob("*")
        if path.is_file()
    }


STATIC_HASHES = _static_hashes()


def asset(name: str) -> str:
    """Address a static file with its content hash for immutable caching."""
    return f"/static/{name}?v={STATIC_HASHES.get(name, '0')}"


templates.env.globals.update(
    asset=asset, urlencode=urlencode, EXCEPTION_HELP=EXCEPTION_HELP, version=__version__
)


def _todo_count(context: AppContext, user, view) -> int | None:
    """The number next to To-do in the menu (managers only)."""
    if not user or not view or not user.has_role("manager", "admin"):
        return None
    from cadence.web.queries import todo_count

    return todo_count(view, context.cfg, context.clock.today())


def render(request: Request, name: str, context: dict | None = None, status: int = 200):
    app_context: AppContext = request.app.state.ctx
    user = app_context.auth.current_user(request)
    view = app_context.view() if user else None
    base = {
        "request": request,
        "user": user,
        "csrf": csrf_token(request),
        "data_as_of": view.data_as_of if view else None,
        "data_is_stale": view.data_is_stale if view else False,
        "has_data": bool(view and view.import_id),
        "feature_lessons": app_context.settings.feature_lessons,
        "demo_mode": app_context.settings.demo_workspace,
        "demo_scenarios": app_context.settings.demo_workspace
        and not app_context.settings.hosted_seed_demo,
        "real_data": app_context.settings.real_data,
        "workflow_owned": app_context.settings.import_mode == "initial",
        "analysis_url": app_context.settings.ai_analysis_url,
        "stale_hours": app_context.settings.stale_data_hours,
        "config_problem": (app_context.config.error if user and user.has_role("admin") else None),
        "nav": request.url.path,
        "density": "compact" if request.cookies.get("lpf_density") == "compact" else "comfortable",
        "todo_count": _todo_count(app_context, user, view),
    }
    return templates.TemplateResponse(request, name, base | (context or {}), status_code=status)
