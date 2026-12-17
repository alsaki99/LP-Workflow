"""Engine and session factory (handover Chunk 9)."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from cadence.store.tables import Base, append_only_ddl


def make_engine(url: str) -> Engine:
    if url.startswith("sqlite:///") and not url.startswith("sqlite:///:memory:"):
        Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    kwargs: dict = {"future": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        if url in {"sqlite://", "sqlite:///:memory:"}:
            kwargs["poolclass"] = StaticPool
    engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):
        memory = url.startswith("sqlite:///:memory:")

        @event.listens_for(engine, "connect")
        def _sqlite_setup(dbapi_conn, _):  # pragma: no cover - driver hook
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA busy_timeout=30000")  # wait for a lock instead of erroring
            if not memory:
                cur.execute("PRAGMA journal_mode=WAL")  # readers never block the importer
            cur.close()

    return engine


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


def create_all(engine: Engine) -> None:
    """Tests and throwaway demos only. Real databases use `cadence db upgrade`."""
    Base.metadata.create_all(engine)
    with engine.begin() as c:
        for sql in append_only_ddl(engine.dialect.name):
            c.exec_driver_sql(sql)


def _project_root() -> Path:
    """The folder holding alembic.ini and migrations/: the source tree, or /app in the image."""
    here = Path(__file__).resolve().parents[2]
    for candidate in (here, Path.cwd()):
        if (candidate / "alembic.ini").exists() and (candidate / "migrations").is_dir():
            return candidate
    raise RuntimeError(
        "Cannot find alembic.ini and migrations/. Run from the project folder or the image's /app."
    )


def upgrade(url: str, revision: str = "head") -> None:
    """Run Alembic migrations to `revision` (head unless a test wants an older database)."""
    from alembic import command
    from alembic.config import Config

    root = _project_root()
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    make_engine(url).dispose()  # creates the sqlite directory if needed
    command.upgrade(cfg, revision)


def schema_is_behind(engine: Engine) -> bool:
    """True when the database was built by migrations but is not at the newest one, so code that
    reads newer tables would fail. A database with no migration record (built directly for a
    test or demo) is never reported behind. Never raises."""
    try:
        from alembic.runtime.migration import MigrationContext
        from alembic.script import ScriptDirectory

        root = _project_root()
        script = ScriptDirectory(str(root / "migrations"))
        with engine.connect() as conn:
            current = set(MigrationContext.configure(conn).get_current_heads())
        return bool(current) and current != set(script.get_heads())
    except Exception:  # noqa: BLE001 - a failed check must never break the page
        return False
