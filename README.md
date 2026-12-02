# Cadence

An internal work-queue tool for OSP (outside plant) engineering. It reads a daily export of the
engineering layer from Light Plan (LP), works out **what each item is waiting on and whose move it
is**, and shows:

* each engineer their own list of items needing action, **oldest first**;
* managers a rollup of who has what and where work is stuck;
* each engineer a daily email digest of their list;
* a **Find a job** box on every page (any job you may see, by ID, town, vendor or permit number), previous/next
  through a list, and a CSV download of any list.

It also keeps every daily snapshot and records **changes as events**, which LP does not do. That history
is the base for later features (cycle times, redline clocks, lessons learned from permit rejections).

**It is read-only toward Light Plan.** It never writes to LP, logs in to it, calls an API or drives a
browser. Data comes in only as exported files (`.json`, `.csv` or `.xlsx`). LP stays the source of truth.

> **Status: working MVP, built and tested on synthetic data only.** Not yet run against a real export,
> and has no real sign-in (dev login only). Read `docs/RUNBOOK.md` section 1 before letting anyone use
> it, and `docs/NEXT_STEPS.md` for what to do next.

## Quick start

```bash
python3.12 -m venv .venv && source .venv/bin/activate   # use Python 3.12; 3.13 cannot build the pinned dependencies
make install                 # pinned dependencies + the `cadence` command
make check                   # lint, format check and all tests (1 to 2 minutes, no network)
make demo                    # synthetic data: builds a demo database
CADENCE_DATABASE_URL=sqlite:///data/demo.db make run     # http://127.0.0.1:8000
```

### Windows PowerShell

The `make` targets and demo shell script expect Bash. On Windows, these commands install the same
pinned dependencies, load the included synthetic fixture, and start the local app directly:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python -m pip install -e . --no-deps
$env:CADENCE_DATABASE_URL = "sqlite:///data/cadence.db"
$env:CADENCE_SECRET_KEY = "local-only-change-this-secret"
cadence config check
cadence db upgrade
cadence import tests/fixtures/small_export.json
python -m uvicorn cadence.web.app:create_app --factory --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000` and sign in as **Admin One** (`admin.one@example.com`). The sample
fixture is synthetic. Stop the server with Ctrl+C. For a complete synthetic three-day demo and
browser journeys, use WSL or Git Bash and follow the `make demo` instructions above.

Sign in as **Admin One** (sees everything) or **Engineer Two** (a market's queue). `make demo` leaves
day three unimported so you can upload it on the **Imports** page and watch the queues change.

Runs on SQLite (default) or Postgres 16 (`requirements-postgres.txt`, see `docs/RUNBOOK.md` section 11).

## Commands

| Command | What it does |
|---|---|
| `cadence config check` | Validate `config/*.yaml`; prints every problem, not just the first |
| `cadence db upgrade` | Create or migrate the database (Alembic) |
| `cadence import FILE [--force-backfill]` | Import one export; same file twice is skipped; oldest first |
| `cadence import-latest` | Import every unseen file in `data/incoming/` (for schedulers) |
| `cadence queue --user ID [--tab actions\|waiting] [--json]` | Print a user's queue |
| `cadence reconcile [--out FILE.csv]` | Counts by court, action, market, rule, exceptions; compare with the daily report |
| `cadence digest run [--preview] [--date D] [--user ID] [--force]` | Build and send (or preview) digests |
| `cadence profile FILE [--shareable]` | Describe an export (formats, statuses, expected exceptions) without importing it |
| `cadence fixtures make / evolve` | Synthetic exports for testing |

`make` targets: `install`, `check`, `test`, `fmt`, `run`, `db`, `fixtures`, `demo`, `ui-audit`, `brute-force`,
`journeys`, `test-postgres`, `scale`, `image-sim`, `clean`.

## How it works

```
export file -> ingest -> normalize -> quality checks -> dedupe -> store (snapshots, issues)
                                                                    |-> diff -> events -> lessons
store -> current items (with time in state) -> rules -> work items -> queues
                                                                    |-> JSON API  (read-only)
                                                                    |-> HTML pages
                                                                    |-> daily digest
```

Each stage reads and writes plain data, so any piece can be swapped or rerun alone.

* **Courts.** Every item sits in exactly one court: `engineer`, `vendor`, `permitting`, `authority`,
  `on_hold`, `done`, `excluded` or `needs_look`.
* **Rules are config, not code** (`config/rules.yaml`). First match wins. They are **provisional**: drafted
  from the handover and the engineering process swimlanes, not yet confirmed by the team.
* **Nothing is silently dropped.** Anything that cannot be parsed, classified or assigned becomes an
  *exception* a manager can see.
* **One source of numbers.** The API, pages, digest, CLI and reconcile report all read through
  `cadence/services.py`, so their totals always agree (tests enforce it).

## Layout

```
cadence/
  core/        clock, models, job-ID parser, vocabularies
  ingest/      one adapter per file type (JSON, CSV/XLSX) -> RawBatch
  normalize/   normalizer, quality checks, dedupe      (pure functions)
  store/       tables, importer, differ, current state
  rules/       config loader, engine, assignment, aging, work items   (pure functions)
  lessons/     picks rejection records worth keeping
  reports/     reconcile report, export profile
  digest/      builder, backends (file, SMTP, disabled), runner
  web/         FastAPI app, auth seam, JSON API, HTML views, templates, CSS
  services.py  the one place that turns database + config into what every screen shows
  format.py    date and age formatting shared by pages, CLI and email
  fixtures_gen.py  the synthetic export generator
  cli.py       the command line
config/        rules.yaml, markets.yaml, users.yaml, lesson_tags.yaml (placeholders only)
migrations/    Alembic
tests/         pytest; synthetic data only
scripts/       demo, browser journeys, UI audit, brute-force crawler, scale and image checks
docs/          runbook, decisions, open questions, swimlane mapping, audit, original handover
.github/       CI workflow and pull request template
Dockerfile, docker-compose.yml   the container image and its scheduled jobs
```

## Security model

* No real sign-in yet. The dev login has no passwords, and `CADENCE_ENV=production` refuses to start.
  Run locally only. See `docs/RUNBOOK.md`.
* Access is checked on the server for every page and endpoint; engineers only ever get their own markets.
* CSRF tokens on every form, a strict same-origin Content-Security-Policy (no inline script or style),
  security headers, no external assets (fonts and icons are vendored), no telemetry.
* Logs contain job IDs and counts only, never note text. Secrets come only from environment variables.

## Documentation

| File | Contents |
|---|---|
| `AGENTS.md` | Instructions for an AI (or new developer) continuing this work |
| `docs/DEVELOPMENT.md` | Architecture, code map, development workflow and safety boundaries |
| `docs/NEXT_STEPS.md` | Prioritized roadmap and what is known to be unfinished |
| `docs/PROGRESS.md` | The 30 chunks of the original brief and where each lives |
| `docs/RUNBOOK.md` | Setup, config, importing, reconcile, digests, backups, scheduling, limits |
| `docs/DECISIONS.md` | Every deviation from the brief, with reasons |
| `docs/QUESTIONS.md` | Open decisions for the team |
| `docs/SWIMLANE_MAPPING.md` | How the engineering swimlanes map to the rules |
| `docs/PLAN.md` | Current plan: changes from the user-stories review, and every stage a project can be in |
| `docs/LP_BOT.md` | Brief for the planned Light Plan update bot (not built, not approved) |
| `docs/AUDIT.md` | The latest whole-repository audit: what was checked, what needs a decision |
| `docs/WORKFLOWS.md` | What was found by using the app as an engineer and a manager, and what changed |
| `docs/UI.md` | Design system, rules for the interface, how to audit it and how to rebrand it |
| `docs/Cadence_MVP_Build_Handover.md` | The original build brief |
| `docs/Cadence_user_stories_review.xlsx` | Who uses Cadence and what they need, with 27 open decisions, for the team review (names replaced with roles) |

## Licence

Internal project; no licence is granted. Confirm with the owning organization before making any
repository public or adding collaborators.
