"""App factory (handover Chunk 19)."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from urllib.parse import urlencode, urlparse

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import DBAPIError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.sessions import SessionMiddleware

from cadence import __version__
from cadence.core.clock import Clock, SystemClock
from cadence.files import make_file_store
from cadence.services import ConfigProvider, Reader
from cadence.settings import Settings, get_settings
from cadence.store.db import create_all, make_engine, make_session_factory, schema_is_behind
from cadence.store.people import DbPeople
from cadence.web import rendering as _rendering
from cadence.web.auth import (
    AuthProvider,
    DemoAuthProvider,
    DevAuthProvider,
    DirectoryAuthProvider,
    NoAuthProvider,
)
from cadence.web.demo_access import protect_demo
from cadence.web.deps import (
    AccessDenied,
    AppContext,
    CsrfFailed,
    LoginRequired,
    RoleRequired,
)
from cadence.web.reporting import (
    choices,
    light_plan_csv,
    matches,
    report_params,
    wants_csv,
    wants_xlsx,
    xlsx_response,
)

HERE = Path(__file__).resolve().parent
log = logging.getLogger("cadence.web")

# Preserve the app module's existing helper names for callers and tests.
STATIC_HASHES = _rendering.STATIC_HASHES
_heat = _rendering._heat
_jid = _rendering._job_id_parts
_lower = _rendering._lower
_meter = _rendering._meter
_permit = _rendering._permit
_sentence = _rendering._sentence
_static_hashes = _rendering._static_hashes
asset = _rendering.asset
render = _rendering.render
templates = _rendering.templates

CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
    "form-action 'self'; frame-ancestors 'none'; base-uri 'self'; object-src 'none'"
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


UPGRADE_MESSAGE = "The database needs an upgrade: run `cadence db upgrade`."


def check_startup(settings: Settings, *, auth_provider: AuthProvider | None = None) -> None:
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
    if (settings.auth_mode == "sso") != (auth_provider is not None):
        raise StartupError("CADENCE_AUTH_MODE=sso requires a company identity provider.")
    if settings.real_data and settings.memory_database:
        raise StartupError(
            "Refusing to start: CADENCE_DATA_MODE=real needs a database that keeps its data "
            "(Postgres or a SQLite file), not an in-memory one."
        )
    if settings.auth_mode == "demo":
        if (
            not settings.memory_database
            and not settings.hosted_seed_demo
            and not settings.real_data
        ):
            raise StartupError("Demo mode requires in-memory SQLite or a hosted Postgres database.")
        if settings.email_backend != "disabled":
            raise StartupError("Demo mode requires CADENCE_EMAIL_BACKEND=disabled.")
        if settings.env == "production" and not settings.base_url.startswith("https://"):
            raise StartupError("Hosted demo mode requires an https CADENCE_BASE_URL.")
        if settings.env == "production" and not settings.demo_username.strip():
            raise StartupError("Hosted demo mode requires CADENCE_DEMO_USERNAME.")
        if settings.env == "production" and (
            settings.demo_password is None or not settings.demo_password.get_secret_value().strip()
        ):
            raise StartupError("Hosted demo mode requires CADENCE_DEMO_PASSWORD.")


def create_app(
    settings: Settings | None = None,
    clock: Clock | None = None,
    *,
    auth_provider: AuthProvider | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    check_startup(settings, auth_provider=auth_provider)
    clock = clock or SystemClock(settings.timezone)
    engine = make_engine(settings.database_url)
    sessions = make_session_factory(engine)
    if schema_is_behind(engine):
        log.error("database schema is behind the migrations; run `cadence db upgrade`")
    if settings.real_data:
        from cadence.demo import migrate_only

        migrate_only(settings.database_url)  # real data is never seeded, only migrated
    config = ConfigProvider(settings.config_dir, DbPeople(sessions))
    config.get()  # fail fast on bad config
    project_titles = None
    if settings.real_data:
        pass  # nothing is ever loaded for the person; people and the export come in through the app
    elif settings.hosted_seed_demo:
        from cadence.demo import prepare_hosted_seed

        prepare_hosted_seed(sessions, settings, clock)
    elif settings.auth_mode == "demo":
        from cadence.demo import seed_demo_state
        from cadence.demo_scenarios import scenario_titles

        create_all(engine)
        seed_demo_state(sessions, settings, clock)
        project_titles = scenario_titles()
    reader = Reader(
        sessions,
        config,
        clock,
        settings.stale_data_hours,
        workflow_owned=settings.import_mode == "initial",
        project_titles=project_titles,
    )
    users_fn = lambda: config.get().users  # noqa: E731
    if auth_provider is not None:
        auth = DirectoryAuthProvider(auth_provider, users_fn)
    elif settings.auth_mode == "none":
        auth = NoAuthProvider(users_fn)
    elif settings.auth_mode == "demo":
        auth = DemoAuthProvider(users_fn)
    else:
        auth = DevAuthProvider(users_fn)

    app = FastAPI(
        title="LP Flow",
        version=__version__,
        description="Read-only work queues for OSP engineering. Light Plan is the source of truth.",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.ctx = AppContext(
        settings, clock, sessions, config, reader, auth, files=make_file_store(settings)
    )
    try:  # build the in-memory view at startup so the first person does not wait for it
        reader.view()
    except Exception as e:  # an empty or not-yet-migrated database must not stop the app starting
        log.warning("could not warm the view at startup: %s", type(e).__name__)
    session_seconds = max(1, int(settings.session_hours * 3600))
    if settings.auth_mode == "demo" and settings.demo_password:
        protect_demo(app, settings, session_seconds)
    app.add_middleware(SecurityHeaders)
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
        board,
        changes,
        export,
        find,
        followups,
        intake_cases,
        items,
        lessons,
        manager,
        people_admin,
        queue,
        recap,
        reconciliation,
        transfers,
        weekly,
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
        reconciliation.router,
        recap.router,
        intake_cases.router,
        followups.router,
        items.router,
        manager.router,
        changes.router,
        board.router,
        transfers.router,
        weekly.router,
        admin.router,
        people_admin.router,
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

    if settings.demo_workspace and not settings.hosted_seed_demo:
        from cadence.demo_scenarios import SCENARIOS

        @app.get("/demo-scenarios", include_in_schema=False)
        def demo_scenarios(request: Request):
            params = report_params(request, "q", "group", "persona")
            groups = {
                group: [
                    case
                    for case in cases
                    if params.get("persona", case.persona) == case.persona
                    and matches(params.get("q"), case.title, case.job_id, case.task, case.persona)
                ]
                for group, cases in SCENARIOS.items()
                if params.get("group", group) == group
            }
            if wants_csv(request):
                codes = {case.job_id for cases in groups.values() for case in cases}
                records = (item for item in reader.view().items.values() if item.job_id in codes)
                return light_plan_csv(records, clock.now(), layout=reader.config.get().layout)
            if wants_xlsx(request):
                return xlsx_response(
                    "lp-workflow-test-scenarios.xlsx",
                    ("Category", "Project", "Job ID", "Start as", "What to try"),
                    (
                        (group, case.title, case.job_id, case.persona, case.task)
                        for group, cases in groups.items()
                        for case in cases
                    ),
                )
            return render(
                request,
                "demo_scenarios.html",
                {
                    "scenario_groups": {group: cases for group, cases in groups.items() if cases},
                    "report_params": params,
                    "report_fields": (
                        ("q", "Search test scenarios", None),
                        ("group", "Category", choices(SCENARIOS)),
                        (
                            "persona",
                            "Start as",
                            choices(case.persona for cases in SCENARIOS.values() for case in cases),
                        ),
                    ),
                },
            )

    @app.get("/ai-analysis", include_in_schema=False)
    def ai_analysis(request: Request):
        projects = (
            ("Cedar Ridge", "MKTA1", "Permit review", "ROW response is the next milestone"),
            ("Pine Creek", "MKTB1", "Engineering review", "A vendor redline is in progress"),
            ("Harbor Point", "MKTC1", "Vendor design", "Design package is being prepared"),
            (
                "Juniper Heights",
                "MKTA1",
                "GDBs and as-builts",
                "Closeout documents are outstanding",
            ),
        )
        params = report_params(request, "q", "market", "stage")
        selected = [
            r
            for r in projects
            if params.get("market", r[1]) == r[1]
            and params.get("stage", r[2]) == r[2]
            and matches(params.get("q"), *r)
        ]
        if wants_csv(request) or wants_xlsx(request):
            return xlsx_response(
                "lp-workflow-analysis-samples.xlsx",
                ("Project", "Market", "Stage", "Finding"),
                selected,
            )
        return render(
            request,
            "analysis.html",
            {
                "analysis_url": settings.ai_analysis_url,
                "projects": selected,
                "report_params": params,
                "report_fields": (
                    ("q", "Search sample projects", None),
                    ("market", "Market", choices(r[1] for r in projects)),
                    ("stage", "Stage", choices(r[2] for r in projects)),
                ),
            },
        )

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
                "title": "That link has a value LP Flow cannot use",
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
        if isinstance(exc, DBAPIError) and schema_is_behind(engine):
            log.error("database schema is behind the migrations; run `cadence db upgrade`")
            if wants_json(request):
                return JSONResponse({"detail": UPGRADE_MESSAGE}, status_code=503)
            return HTMLResponse(
                "<!doctype html><html lang=en><meta charset=utf-8><title>Database upgrade needed"
                "</title><body><h1>The database needs an upgrade</h1>"
                "<p>Run <code>cadence db upgrade</code>, then reload this page.</p></body></html>",
                status_code=503,
            )
        return HTMLResponse("Something went wrong. The error was logged.", status_code=500)

    return app
