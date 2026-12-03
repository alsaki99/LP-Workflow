"""App factory (handover Chunk 19)."""

from __future__ import annotations

import hashlib
import logging
import time
from pathlib import Path
from urllib.parse import quote, urlencode, urlparse

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.sessions import SessionMiddleware

from cadence import __version__
from cadence.core.clock import Clock, SystemClock
from cadence.core.vocab import COURT_LABELS, EXCEPTION_HELP
from cadence.format import fmt_age, fmt_date, fmt_datetime
from cadence.services import ConfigProvider, Reader
from cadence.settings import Settings, get_settings
from cadence.store.db import make_engine, make_session_factory
from cadence.web.auth import DevAuthProvider, NoAuthProvider
from cadence.web.deps import (
    AccessDenied,
    AppContext,
    CsrfFailed,
    LoginRequired,
    RoleRequired,
    csrf_token,
)

HERE = Path(__file__).resolve().parent
log = logging.getLogger("cadence.web")

CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
    "form-action 'self'; frame-ancestors 'none'; base-uri 'self'; object-src 'none'"
)

templates = Jinja2Templates(directory=str(HERE / "templates"))
templates.env.filters.update(
    date=fmt_date,
    datetime=fmt_datetime,
    age=fmt_age,
    urlq=lambda s: quote(str(s), safe=""),
    court=lambda c: COURT_LABELS.get(c, c),
    dict_merge=lambda a, b: {**a, **b},
    dict_clean=lambda d: {k: v for k, v in d.items() if v},
)


def _sentence(v) -> str:
    t = str(v or "")
    return t[:1].upper() + t[1:].lower()


def _lower(v) -> str:
    return str(v or "").lower()


def _permit(v) -> str:
    """'Permit Rejected' -> 'permit rejected'; 'Not Started' -> 'permit not started'."""
    t = str(v or "").lower()
    return t if t.startswith("permit") else f"permit {t}"


def _jid(key: str) -> dict:
    base, _, dup = str(key).partition("#")
    head, _, rest = base.partition(".")
    return {
        "market": head,
        "rest": ("." + rest) if rest else "",
        "parts": rest.split(".") if rest else [],
        "dup": dup,
    }


def _heat(n: int, biggest: int) -> str:
    if not n:
        return "zero"
    ratio = n / max(biggest, 1)
    return "h4" if ratio > 0.75 else "h3" if ratio > 0.5 else "h2" if ratio > 0.25 else "h1"


def _meter(age, stale_days) -> float:
    if age is None or not stale_days:
        return 0.0
    return round(min(age / stale_days, 1.0) * 100, 1)


templates.env.filters.update(
    sentence=_sentence, lower=_lower, jid=_jid, heat=_heat, meter=_meter, permit=_permit
)


def _static_hashes() -> dict[str, str]:
    root = HERE / "static"
    return {
        p.relative_to(root).as_posix(): hashlib.sha1(p.read_bytes()).hexdigest()[:10]  # noqa: S324 - cache key only
        for p in root.rglob("*")
        if p.is_file()
    }


STATIC_HASHES = _static_hashes()


def asset(name: str) -> str:
    """A static file's address with its content hash, so it can be cached forever and still update."""
    return f"/static/{name}?v={STATIC_HASHES.get(name, '0')}"


templates.env.globals.update(
    asset=asset, urlencode=urlencode, EXCEPTION_HELP=EXCEPTION_HELP, version=__version__
)


class SecurityHeaders(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        response = await call_next(request)
        h = response.headers
        h["X-Content-Type-Options"] = "nosniff"
        h["X-Frame-Options"] = "DENY"
        h["Referrer-Policy"] = "same-origin"
        h["Content-Security-Policy"] = CSP
        h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if request.url.path.startswith("/static"):
            # files whose address carries a content hash never change under that address
            immutable = "v" in request.query_params
            h["Cache-Control"] = (
                "public, max-age=31536000, immutable" if immutable else "public, max-age=86400"
            )
        else:
            h["Cache-Control"] = "no-store"
        return response


class SlidingSession(BaseHTTPMiddleware):
    """Keep an active person signed in. The session cookie is re-issued (with a fresh lifetime) when
    it has used up a tenth of its life, so only someone idle for the full period is signed out."""

    def __init__(self, app, max_age: int):
        super().__init__(app)
        self.max_age = max_age

    async def dispatch(self, request, call_next):
        if "uid" in request.session:
            now = int(time.time())
            if now - int(request.session.get("t", 0)) > max(1, self.max_age // 10):
                request.session["t"] = now  # changing the session makes the cookie be re-sent
        return await call_next(request)


class StartupError(RuntimeError):
    pass


def check_startup(settings: Settings) -> None:
    """Refuse unsafe combinations before serving anything."""
    if settings.env == "production" and settings.auth_mode == "dev":
        raise StartupError(
            "Refusing to start: dev login is not allowed when CADENCE_ENV=production."
        )
    if settings.auth_mode == "none" and settings.env != "test":
        raise StartupError("Refusing to start: CADENCE_AUTH_MODE=none is for tests only.")
    if not settings.secret_key and settings.env != "test":
        raise StartupError("Refusing to start: CADENCE_SECRET_KEY is not set.")
    if settings.env == "production" and len(settings.secret_key or "") < 16:
        raise StartupError("Refusing to start: CADENCE_SECRET_KEY must be 16+ characters.")
    if settings.auth_mode == "sso":
        raise StartupError("CADENCE_AUTH_MODE=sso is reserved and not built yet.")


def _todo_count(c, user, view) -> int | None:
    """The number next to To-do in the menu (managers only)."""
    if not user or not view or not user.has_role("manager", "admin"):
        return None
    from cadence.web.queries import todo_count  # imported here: queries imports nothing from app

    return todo_count(view, c.cfg)


def render(request: Request, name: str, context: dict | None = None, status: int = 200):
    c: AppContext = request.app.state.ctx
    user = c.auth.current_user(request)
    view = c.view() if user else None
    base = {
        "request": request,
        "user": user,
        "csrf": csrf_token(request),
        "data_as_of": view.data_as_of if view else None,
        "data_is_stale": view.data_is_stale if view else False,
        "has_data": bool(view and view.import_id),
        "feature_lessons": c.settings.feature_lessons,
        "stale_hours": c.settings.stale_data_hours,
        "config_problem": (c.config.error if user and user.has_role("admin") else None),
        "nav": request.url.path,
        "todo_count": _todo_count(c, user, view),
    }
    return templates.TemplateResponse(request, name, base | (context or {}), status_code=status)


def create_app(settings: Settings | None = None, clock: Clock | None = None) -> FastAPI:
    settings = settings or get_settings()
    check_startup(settings)
    clock = clock or SystemClock(settings.timezone)
    engine = make_engine(settings.database_url)
    sessions = make_session_factory(engine)
    config = ConfigProvider(settings.config_dir)
    config.get()  # fail fast on bad config
    reader = Reader(sessions, config, clock, settings.stale_data_hours)
    users_fn = lambda: config.get().users  # noqa: E731
    auth = NoAuthProvider(users_fn) if settings.auth_mode == "none" else DevAuthProvider(users_fn)

    app = FastAPI(
        title="LP-Workflow",
        version=__version__,
        description="Read-only work queues for OSP engineering. Light Plan is the source of truth.",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.ctx = AppContext(settings, clock, sessions, config, reader, auth)
    try:  # build the in-memory view at startup so the first person does not wait for it
        reader.view()
    except Exception as e:  # an empty or not-yet-migrated database must not stop the app starting
        log.warning("could not warm the view at startup: %s", type(e).__name__)
    app.add_middleware(SecurityHeaders)
    session_seconds = max(1, int(settings.session_hours * 3600))
    app.add_middleware(SlidingSession, max_age=session_seconds)
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key or "test-only-secret",
        session_cookie="cadence_session",
        max_age=session_seconds,
        same_site="lax",
        https_only=settings.base_url.startswith("https://"),
    )
    app.add_middleware(
        GZipMiddleware, minimum_size=500
    )  # outermost: compresses pages, JSON, CSV and CSS
    app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")

    from cadence.web.api import items as api_items
    from cadence.web.api import manager as api_manager
    from cadence.web.api import queue as api_queue
    from cadence.web.views import (
        admin,
        auth_views,
        export,
        find,
        items,
        lessons,
        manager,
        queue,
        workflow,
    )

    for r in (
        api_queue.router,
        api_items.router,
        api_manager.router,
        auth_views.router,
        queue.router,
        find.router,
        export.router,
        workflow.router,  # before items: /items/<job>/decide must not be read as a job ID
        items.router,
        manager.router,
        admin.router,
        lessons.router,
    ):
        app.include_router(r)

    @app.get("/health", tags=["ops"])
    def health():
        view = reader.view()
        return {
            "status": "ok",
            "version": __version__,
            "latest_import": view.data_as_of.isoformat() if view.data_as_of else None,
            "data_is_stale": view.data_is_stale,
            "config_ok": reader.config.error is None,
        }

    def wants_json(request: Request) -> bool:
        return request.url.path.startswith("/api/")

    @app.exception_handler(LoginRequired)
    async def _login(request: Request, exc: LoginRequired):
        if wants_json(request):
            return JSONResponse({"detail": "Sign in required"}, status_code=401)
        nxt = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        if request.method != "GET":  # a form post cannot be replayed as a GET; return to its page
            ref = urlparse(request.headers.get("referer", ""))
            nxt = (
                (ref.path + (f"?{ref.query}" if ref.query else ""))
                if ref.path.startswith("/")
                else "/"
            )
        return RedirectResponse(f"/login?{urlencode({'next': nxt})}", status_code=303)

    @app.exception_handler(RoleRequired)
    async def _role(request: Request, exc: RoleRequired):
        if wants_json(request):
            return JSONResponse({"detail": "You do not have access to this"}, status_code=403)
        return render(
            request,
            "error.html",
            {"title": "No access", "message": "Your role does not include this page."},
            403,
        )

    @app.exception_handler(CsrfFailed)
    async def _csrf(request: Request, exc: CsrfFailed):
        return render(
            request,
            "error.html",
            {
                "title": "That page timed out",
                "message": "It was open too long to be submitted safely. Nothing was changed. "
                "Reload the page and try again; a file you chose will need choosing again.",
            },
            400,
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        if wants_json(request):
            return await http_exception_handler(request, exc)
        messages = {
            404: (
                "Not found",
                "That page or item does not exist. Check the address, or use Find a job.",
            ),
            403: ("No access", "You do not have access to this page."),
            413: ("File too large", str(exc.detail)),
        }
        title, message = messages.get(exc.status_code, ("That did not work", str(exc.detail)))
        if exc.status_code == 400 and not message:
            message = "Check the value and try again."
        return render(request, "error.html", {"title": title, "message": message}, exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def _invalid(request: Request, exc: RequestValidationError):
        if wants_json(request):
            return await request_validation_exception_handler(request, exc)
        return render(
            request,
            "error.html",
            {
                "title": "That link has a value LP-Workflow cannot use",
                "message": "Go back and use the filters on the page, or start again from your list.",
            },
            400,
        )

    @app.exception_handler(AccessDenied)
    async def _denied(request: Request, exc: AccessDenied):
        if wants_json(request):
            return JSONResponse({"detail": exc.message}, status_code=403)
        return render(request, "error.html", {"title": "No access", "message": exc.message}, 403)

    @app.exception_handler(500)
    async def _500(request: Request, exc):  # pragma: no cover - safety net
        log.error("unhandled error path=%s error=%s", request.url.path, type(exc).__name__)
        return HTMLResponse("Something went wrong. The error was logged.", status_code=500)

    return app
