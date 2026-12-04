"""Shared sign-in for the synthetic demo, independent of the selected role."""

import hmac

from fastapi import FastAPI, Form, Request
from fastapi.responses import JSONResponse, RedirectResponse
from itsdangerous import BadData, URLSafeTimedSerializer

from cadence.settings import Settings
from cadence.web.auth import SESSION_USER
from cadence.web.deps import check_csrf
from cadence.web.rendering import render

ACCESS_PATH = "/demo-access"
ACCESS_COOKIE = "cadence_demo_access"


def protect_demo(app: FastAPI, settings: Settings, session_seconds: int) -> None:
    if not settings.demo_username or settings.demo_password is None or settings.secret_key is None:
        raise ValueError("Demo access requires a username, a password and a session signing key.")

    secret = settings.secret_key.encode()
    username_digest = hmac.digest(secret, settings.demo_username.encode(), "sha256")
    password_digest = hmac.digest(
        secret, settings.demo_password.get_secret_value().encode(), "sha256"
    )
    # Changing either credential invalidates previously issued access cookies.
    signer = URLSafeTimedSerializer(
        hmac.digest(password_digest, username_digest, "sha256"), salt="cadence-demo-access-v1"
    )

    def unlocked(request: Request) -> bool:
        cookie = request.cookies.get(ACCESS_COOKIE)
        if not cookie:
            return False
        try:
            return signer.loads(cookie, max_age=session_seconds) == "unlocked"
        except BadData:
            return False

    @app.middleware("http")
    async def require_demo_access(request: Request, call_next):
        path = request.url.path
        if path.startswith("/static/") or unlocked(request):
            return await call_next(request)
        if path == ACCESS_PATH:
            # An old role cookie should not sign a viewer in after they unlock the demo again.
            request.session.pop(SESSION_USER, None)
            return await call_next(request)
        if path.startswith("/api/"):
            return JSONResponse({"detail": "Demo sign-in required"}, status_code=401)
        return RedirectResponse(ACCESS_PATH, status_code=303)

    @app.get(ACCESS_PATH, include_in_schema=False)
    def demo_access_page(request: Request):
        if unlocked(request):
            return RedirectResponse("/", status_code=303)
        return render(request, "demo_access.html")

    @app.post(ACCESS_PATH, include_in_schema=False)
    def unlock_demo(
        request: Request,
        username: str = Form(""),
        password: str = Form(""),
        csrf: str = Form(""),
    ):
        check_csrf(request, csrf)
        valid_username = hmac.compare_digest(
            hmac.digest(secret, username.encode(), "sha256"), username_digest
        )
        valid_password = hmac.compare_digest(
            hmac.digest(secret, password.encode(), "sha256"), password_digest
        )
        if not (valid_username and valid_password):
            return render(request, "demo_access.html", {"invalid_credentials": True}, 401)

        response = RedirectResponse("/", status_code=303)
        response.set_cookie(
            ACCESS_COOKIE,
            signer.dumps("unlocked"),
            max_age=session_seconds,
            httponly=True,
            secure=settings.base_url.startswith("https://"),
            samesite="lax",
        )
        return response
