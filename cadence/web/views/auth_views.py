"""Dev login page, login and logout."""

from __future__ import annotations

from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse

from cadence.rules.workitems import can_view_item
from cadence.web.auth import SESSION_USER
from cadence.web.deps import AppContext, check_csrf, ctx
from cadence.web.queries import markets_of
from cadence.web.rendering import render

router = APIRouter(include_in_schema=False)


def _safe_next(nxt: str | None, fallback: str = "/") -> str:
    if nxt and nxt.startswith("/") and not nxt.startswith("//") and "\\" not in nxt:
        return nxt
    return fallback


GROUPS = (
    ("manager", "Director and managers", "users"),
    ("engineer", "Engineers", "pencil-ruler"),
    ("permitting", "Permitting", "stamp"),
    ("vendor", "Vendors", "hammer"),
    ("admin", "Admin", "upload"),
)
_GLYPH = {role: glyph for role, _, glyph in GROUPS}


def _words(codes: list[str]) -> str:
    codes = sorted(codes)
    return codes[0] if len(codes) == 1 else ", ".join(codes[:-1]) + " and " + codes[-1]


def _about(user) -> str:
    """One line on what this person can do here, and which markets they hold."""
    if user.title == "Director":
        return "See the whole team, workload and performance, and manage imports and markets."
    if user.has_role("admin") and user.has_role("manager"):
        return "Manage imports, markets and the team's queue."
    if user.has_role("admin"):
        return "Practice an import and review its history."
    if user.has_role("manager"):
        return "Assign work, follow the team's queue and cover markets."
    if user.has_role("engineer"):
        return "Review submissions in your markets and return redlines."
    if user.has_role("permitting"):
        return "Track permit submissions, decisions and issuance."
    if user.has_role("vendor"):
        return "Set forecasts and return drawings for your jobs."
    return ""


def _market_line(primary: list[str], backup: list[str], permit: list[str]) -> str:
    parts = []
    if primary:
        parts.append(f"Primary engineer for {_words(primary)}")
    if backup:
        parts.append(f"{'backup' if parts else 'Backup engineer'} for {_words(backup)}")
    if permit:
        parts.append(f"{'permitting' if parts else 'Permitting'} for {_words(permit)}")
    return ", ".join(parts)


def _people_groups(c: AppContext) -> list[dict]:
    """People for the sign-in page, grouped by role with the markets each holds."""
    view = c.view()
    base = view.base_markets or c.cfg.markets
    effective = markets_of(view, c.cfg)
    groups: dict[str, list[dict]] = {}
    for u in c.auth.users().users.values():
        primary = [code for code, m in base.markets.items() if m.engineers[:1] == (u.id,)]
        backup = sorted(
            {code for code, m in effective.markets.items() if u.id in m.engineers} - set(primary)
        )
        permit = sorted(code for code, m in effective.markets.items() if u.id in m.permitting)
        key = u.top_role or "admin"
        groups.setdefault(key, []).append(
            {
                "user": u,
                "glyph": _GLYPH[key],
                "about": _about(u),
                "markets": _market_line(primary, backup, permit),
            }
        )
    return [
        {"id": role, "label": label, "people": sorted(groups[role], key=lambda p: p["user"].name)}
        for role, label, _ in GROUPS
        if role in groups
    ]


@router.get("/login")
def login_page(
    request: Request, next: str | None = None, job: str = "", c: AppContext = Depends(ctx)
):
    if c.settings.auth_mode == "sso":
        if c.auth.current_user(request):
            return RedirectResponse(_safe_next(next), status_code=303)
        raise HTTPException(401, "Sign in through your company identity provider.")
    if not getattr(c.auth, "login_page", False):
        return RedirectResponse("/", status_code=303)
    demo = c.settings.auth_mode == "demo"
    if c.auth.current_user(request) and not demo:
        return RedirectResponse(_safe_next(next), status_code=303)
    groups = _people_groups(c)
    return render(
        request,
        "login.html",
        {
            "groups": groups,
            "next": _safe_next(next, "" if demo else "/"),
            "job": job if demo else "",
        },
    )


@router.post("/login")
def login(
    request: Request,
    user_id: str = Form(""),
    csrf: str = Form(""),
    next: str = Form(""),
    job: str = Form(""),
    c: AppContext = Depends(ctx),
):
    if c.settings.auth_mode == "sso":
        raise HTTPException(403, "Sign in through your company identity provider.")
    check_csrf(request, csrf)
    user = c.auth.users().get(user_id)
    if user is None or not getattr(c.auth, "login_page", False):
        return RedirectResponse("/login", status_code=303)
    token = request.session.get("csrf")
    request.session.clear()  # new session on login
    request.session[SESSION_USER] = user.id
    request.session["csrf"] = token
    fallback = "/"
    if c.settings.auth_mode == "demo":
        fallback = "/queue"
        if user.has_role("admin"):
            fallback = "/admin/imports"
        if job:
            view = c.view()
            item = view.by_key.get(job)
            if item and can_view_item(user, item, markets_of(view, c.cfg)):
                return RedirectResponse(f"/items/{quote(item.job_key, safe='')}", status_code=303)
            return RedirectResponse(fallback, status_code=303)
    return RedirectResponse(_safe_next(next, fallback), status_code=303)


@router.post("/logout")
def logout(
    request: Request, csrf: str = Form(""), job: str = Form(""), c: AppContext = Depends(ctx)
):
    check_csrf(request, csrf)
    request.session.clear()
    target = "/login"
    if c.settings.auth_mode == "demo" and job:
        target += "?" + urlencode({"job": job})
    return RedirectResponse(target, status_code=303)
