"""Command line (handover chunks 3, 10, 13, 17, 18, 28, 29)."""


import json
import logging
from datetime import date
from pathlib import Path
from typing import Optional  # noqa: UP035 - Typer 0.9 needs Optional, not X | None

import typer

from cadence.core.clock import SystemClock
from cadence.settings import get_settings

app = typer.Typer(
    help="LP Flow: work queues and decisions for OSP engineering.", no_args_is_help=True
)
fixtures_app = typer.Typer(help="Synthetic test data.", no_args_is_help=True)
config_app = typer.Typer(help="Configuration.", no_args_is_help=True)
db_app = typer.Typer(help="Database.", no_args_is_help=True)
digest_app = typer.Typer(help="Daily email digest.", no_args_is_help=True)
decisions_app = typer.Typer(help="The decision log.", no_args_is_help=True)
app.add_typer(fixtures_app, name="fixtures")
app.add_typer(config_app, name="config")
app.add_typer(db_app, name="db")
app.add_typer(digest_app, name="digest")
app.add_typer(decisions_app, name="decisions")

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")


def _sessions():
    from cadence.store.db import make_engine, make_session_factory

    return make_session_factory(make_engine(get_settings().database_url))


def _reader():
    from cadence.services import ConfigProvider, Reader
    from cadence.store.people import DbPeople

    s = get_settings()
    sessions = _sessions()
    cfg = ConfigProvider(s.config_dir, DbPeople(sessions))
    return Reader(
        sessions,
        cfg,
        SystemClock(s.timezone),
        s.stale_data_hours,
        workflow_owned=s.import_mode == "initial",
    ), cfg


@fixtures_app.command("make")
def fixtures_make(
    rows: int = typer.Option(400, help="Number of rows"),
    seed: int = typer.Option(1),
    out: Path = typer.Option(..., help="Output .json path"),
    as_of: str = typer.Option(..., "--as-of", help="YYYY-MM-DD"),
):
    """Write a synthetic export."""
    from cadence import fixtures_gen

    data = fixtures_gen.make(rows, seed, date.fromisoformat(as_of))
    fixtures_gen.write(data, out)
    typer.echo(f"Wrote {len(data)} rows to {out}")


@fixtures_app.command("evolve")
def fixtures_evolve(
    src: Path = typer.Option(..., "--in", exists=True),
    out: Path = typer.Option(...),
    days: int = typer.Option(1),
    seed: int = typer.Option(2),
):
    """Make the next day's export from an existing one."""
    from cadence import fixtures_gen

    data = fixtures_gen.evolve_file(src, out, days, seed)
    typer.echo(f"Wrote {len(data)} rows to {out}")


@config_app.command("check")
def config_check():
    """Validate config/*.yaml and print every problem."""
    from cadence.rules.config import check_config

    problems = check_config(get_settings().config_dir)
    if problems:
        for p in problems:
            typer.echo(f"- {p}")
        raise typer.Exit(1)
    typer.echo("OK")


@db_app.command("upgrade")
def db_upgrade():
    """Create or migrate the database to the latest schema."""
    from cadence.store.db import upgrade

    upgrade(get_settings().database_url)
    typer.echo("Database is up to date.")


def _do_import(path: Path, force_backfill: bool) -> int:
    from cadence.rules.config import load_config
    from cadence.store.importer import import_file

    s = get_settings()
    cfg = load_config(s.config_dir)
    out = import_file(
        path,
        _sessions(),
        SystemClock(s.timezone),
        force_backfill=force_backfill,
        emit_removed=cfg.rules.emit_removed_events,
        capture_lessons=s.feature_lessons,
        imported_by="cli",
        initial_only=s.import_mode == "initial",
        layout=cfg.layout,
    )
    typer.echo(f"{out.status.upper()}: {out.message}")
    return 0 if out.status in ("ok", "skipped") else 1


@app.command("import")
def import_cmd(
    path: Path = typer.Argument(..., exists=True, dir_okay=False),
    force_backfill: bool = typer.Option(False, "--force-backfill"),
):
    """Import one export file."""
    raise typer.Exit(_do_import(path, force_backfill))


@app.command("import-latest")
def import_latest():
    """Import every not-yet-imported file in DATA_DIR/incoming, oldest first (for schedulers)."""
    from cadence.ingest import SUPPORTED_SUFFIXES
    from cadence.ingest.base import taken_at_for

    settings = get_settings()
    if settings.import_mode == "initial":
        typer.echo("Use 'cadence import <file>' to choose the one initial export.")
        raise typer.Exit(1)
    folder = Path(settings.data_dir) / "incoming"
    files = sorted(
        (p for p in folder.glob("*") if p.suffix.lower() in SUPPORTED_SUFFIXES),
        key=taken_at_for,
    )
    if not files:
        typer.echo(f"No files in {folder}")
        return
    rc = 0
    for p in files:
        rc = max(rc, _do_import(p, False))
    raise typer.Exit(rc)


@app.command("profile")
def profile_cmd(
    path: Path = typer.Argument(..., exists=True, dir_okay=False),
    shareable: bool = typer.Option(
        False, "--shareable", help="No job IDs, names, file name or market codes"
    ),
):
    """Describe an export's shape (formats, statuses, blanks, expected exceptions) without importing it."""
    from cadence.reports.profile import profile
    from cadence.rules.config import load_config

    s = get_settings()
    typer.echo(profile(path, SystemClock(s.timezone), shareable, load_config(s.config_dir).layout))


@app.command("queue")
def queue_cmd(
    user: str = typer.Option(..., help="User id from users.yaml"),
    tab: str = typer.Option("actions", help="actions | waiting"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Print a user's queue."""
    from cadence.format import fmt_age
    from cadence.rules.workitems import queue_for

    reader, cfg = _reader()
    u = cfg.get().users.get(user)
    if u is None:
        typer.echo(f"No user {user} in users.yaml")
        raise typer.Exit(1)
    view = reader.view()
    items = queue_for(u, view.work_items, tab)
    if as_json:
        typer.echo(json.dumps([w.model_dump(mode="json") for w in items], indent=1))
        return
    typer.echo(f"{u.name}, {tab}, {len(items)} items, data as of {view.data_as_of}")
    typer.echo(f"{'JOB':<28} {'ACTION':<38} {'MARKET':<8} {'AGE':>10}")
    for w in items:
        flag = " LATE" if w.is_stale else ""
        typer.echo(
            f"{w.job_key:<28} {w.action[:38]:<38} {w.market:<8} "
            f"{fmt_age(w.age_days, w.age_is_at_least, w.age_unit == "business_days"):>10}{flag}"
        )


@app.command("reconcile")
def reconcile_cmd(out: Optional[Path] = typer.Option(None, help="Also write CSV here")):
    """Counts by court, action, market, rule and exception, for checking against the daily report."""
    from cadence.reports.reconcile import build_report

    reader, cfg = _reader()
    view = reader.view()
    if view.import_id is None:
        typer.echo("No imports yet.")
        raise typer.Exit(1)
    report = build_report(view, view.markets or cfg.get().markets, reader.clock.today())
    typer.echo(f"Import {view.import_id}: {view.source_name} (as of {view.data_as_of})\n")
    typer.echo(report.as_text())
    if out:
        report.write_csv(out)
        typer.echo(f"\nWrote {out}")
    raise typer.Exit(1 if report.problems else 0)


@digest_app.command("run")
def digest_run(
    on: Optional[str] = typer.Option(None, "--date", help="YYYY-MM-DD, default today"),
    user: Optional[str] = typer.Option(None, "--user"),
    preview: bool = typer.Option(False, "--preview", help="Write files only; record nothing"),
    force: bool = typer.Option(False, "--force", help="Send again even if already sent today"),
):
    """Send (or preview) the daily digest."""
    from cadence.digest.backends import make_backend
    from cadence.digest.runner import completed_period, run_digests

    s = get_settings()
    reader, cfg = _reader()
    out = run_digests(
        reader.sessions,
        reader.view(),
        cfg.get(),
        make_backend(s),
        reader.clock,
        digest_date=(
            date.fromisoformat(on)
            if on
            else (
                completed_period(reader.clock.now(), s.digest_cutoff_hour)
                if reader.workflow_owned and not preview
                else reader.clock.today()
            )
        ),
        base_url=s.base_url,
        max_items=s.digest_max_items,
        sender=s.email_from,
        only_user=user,
        preview=preview,
        force=force,
        outbox_dir=s.outbox_dir,
        cutoff_hour=s.digest_cutoff_hour,
    )
    typer.echo(f"Sent {len(out.sent)}, skipped {len(out.skipped)}, failed {len(out.failed)}.")
    for f in out.files:
        typer.echo(f"  {f}")
    raise typer.Exit(1 if out.failed else 0)


if __name__ == "__main__":
    app()


@decisions_app.command("verify")
def decisions_verify():
    """Check that no decision has been changed or removed (the hash chain is intact)."""
    from cadence.store.workflow import chain_problems

    n, problems = chain_problems(_sessions())
    if problems:
        typer.echo(f"PROBLEM: the decision log has {len(problems)} problem(s):")
        for p in problems:
            typer.echo(f"  {p}")
        raise typer.Exit(1)
    typer.echo(f"OK: {n} decision(s); the chain is intact.")


@app.command("lp-updates")
def lp_updates_cmd(
    out: Optional[Path] = typer.Option(None, help="Write the CSV here instead of printing it"),
):
    """Decisions Light Plan does not show yet, with the exact field changes (docs/LP_BOT.md)."""
    from cadence.web.queries import lp_update_rows
    from cadence.web.views.workflow import lp_updates_csv

    reader, _ = _reader()
    rows = lp_update_rows(reader.view())
    body = lp_updates_csv(rows)
    if out:
        Path(out).write_text("\ufeff" + body, encoding="utf-8")
        typer.echo(f"OK: wrote {len(rows)} pending decision(s) to {out}")
    else:
        typer.echo(body, nl=False)


@app.command("stages")
def stages_cmd():
    """Every stage a job can be in, from the live rules (the table in docs/STAGES.md)."""
    from cadence.reports.stages_table import construction_markdown, stages_markdown
    from cadence.services import ConfigProvider

    cfg = ConfigProvider(get_settings().config_dir).get()
    typer.echo(stages_markdown(cfg.rules), nl=False)
    typer.echo("\nConstruction states (an issued job with an LP Flow construction record):\n")
    typer.echo(construction_markdown(cfg.rules), nl=False)


def _refuse_real_data(what: str) -> None:
    if get_settings().real_data:
        typer.echo(f"Refusing `{what}`: CADENCE_DATA_MODE=real, and this adds invented data.")
        raise typer.Exit(1)


data_app = typer.Typer(help="Back up, clear and restore the database.", no_args_is_help=True)
app.add_typer(data_app, name="data")


@data_app.command("backup-and-clear")
def data_backup_and_clear(
    confirm: str = typer.Option("", help="Type CLEAR to go ahead"),
):
    """Copy every table into a backup inside the database, then empty them (migrations are kept)."""
    from cadence.store import backup
    from cadence.store.db import make_engine, make_session_factory

    if confirm != "CLEAR":
        typer.echo("Nothing done. Add --confirm CLEAR to back up and clear the database.")
        raise typer.Exit(1)
    s = get_settings()
    engine = make_engine(s.database_url)
    sessions = make_session_factory(engine)
    done = backup.backup_and_clear(
        engine,
        sessions,
        actor="cli",
        now=SystemClock(s.timezone).now(),
        backup_dir=s.data_dir / "backups",
    )
    typer.echo(f"Backed up {done.total} rows as {done.name}; the database is now empty.")


@data_app.command("backups")
def data_backups():
    """List the backups that can be restored."""
    from cadence.store import backup

    for b in backup.list_backups(_sessions()):
        typer.echo(f"{b.name}  {b.created_at:%Y-%m-%d %H:%M}  {b.kind}  {b.total} rows")


seed_app = typer.Typer(help="A realistic invented backlog for demos.", no_args_is_help=True)
app.add_typer(seed_app, name="seed")


@seed_app.command("make")
def seed_make(
    as_of: str = typer.Option(..., "--as-of", help="YYYY-MM-DD, the last day"),
    out: Path = typer.Option(..., help="Folder for the daily exports and projects.csv"),
    projects: int = typer.Option(120, help="Number of projects"),
    days: int = typer.Option(30, help="Business days of history"),
    seed: int = typer.Option(7),
):
    """Simulate every project step by step and write one export per business day."""
    from cadence import seed as seeder

    last = date.fromisoformat(as_of)
    sim, by_day = seeder.make_days(last, projects, days, seed)
    paths = seeder.write_exports(by_day, out)
    final = max(by_day)
    n = seeder.write_projects_csv(sim, final, out / "projects.csv")
    typer.echo(
        f"Wrote {len(paths)} daily files ({min(by_day)} to {final}) and projects.csv ({n} rows)"
    )


@seed_app.command("records")
def seed_records(seed: int = typer.Option(7)):
    """Add a few LP Flow records (vendor forecasts, notes) to the loaded database."""
    from cadence import seed as seeder

    _refuse_real_data("seed records")
    reader, cfg = _reader()
    n_f, n_n = seeder.add_workflow_records(
        _sessions(), reader.view(), cfg.get(), SystemClock(get_settings().timezone), seed
    )
    typer.echo(f"Added {n_f} vendor forecasts and {n_n} notes.")


pilot_app = typer.Typer(help="A persistent local pilot on invented data.", no_args_is_help=True)
app.add_typer(pilot_app, name="pilot")


@pilot_app.command("make")
def pilot_make(
    target: Path = typer.Option(..., help="New SQLite file, for example data/pilot.db"),
    config: Path = typer.Option(Path("pilot/config"), help="Team and markets for the pilot"),
):
    """Build a NEW pilot database: migrate, then import the invented opening export once.

    Refuses a target that already exists, so a running trial is never reset by mistake."""
    from cadence import pilot

    s = get_settings()
    try:
        result = pilot.build_pilot(target, config, SystemClock(s.timezone))
    except pilot.PilotTargetExists as e:
        typer.echo(str(e))
        raise typer.Exit(1) from None
    typer.echo(f"Pilot database ready: {result.target} ({result.jobs} invented jobs).")
    typer.echo(f"  {result.import_message}")
    typer.echo("Start it (and restart it the same way; nothing is imported again):")
    typer.echo(
        f"  CADENCE_DATABASE_URL=sqlite:///{result.target} CADENCE_CONFIG_DIR={config} "
        "CADENCE_IMPORT_MODE=initial make run"
    )
