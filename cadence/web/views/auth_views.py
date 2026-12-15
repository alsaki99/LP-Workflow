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
    users = sorted(
        c.auth.users().users.values(), key=lambda u: (u.roles[0] if u.roles else "", u.name)
    )
    return render(
        request,
        "login.html",
        {
            "users": users,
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
