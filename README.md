# LP Flow

Start with the [LP Flow engineering pilot implementation guide](docs/LP_FLOW_IMPLEMENTATION.md) for the 15 development tasks, UI requirements and release checks.

For a hosted, synthetic director preview, see [the Vercel demo guide](docs/VERCEL_DEMO.md).
For a realistic invented team (600 projects, 8 engineers, 30 days of history), run `make seed-demo`; see
[seed/README.md](seed/README.md). Free places to host a test copy: [docs/HOSTING.md](docs/HOSTING.md).

(The repository is still named `LP-Workflow` and the product was formerly called Cadence. The Python package, the `cadence` command and the `CADENCE_*` settings keep that
name so existing setups keep working; `lp-workflow` is the same command.)

An internal work-queue and decision tool for OSP (outside plant) engineering. It reads a daily export of the
engineering layer from Light Plan (LP), works out **what each item is waiting on and whose move it
is**, and shows:

* each engineer their own list of items needing action, **oldest first**;
* managers a rollup of who has what and where work is stuck;
* each engineer a daily email digest of their list;
* a **Find a job** box on every page (any job you may see, by ID, town, vendor or permit number), filters by
  job ID part (project, segment, section, permit letter), previous/next through a list, and a CSV download;
* who each waiting item is waiting on, and **Late** flags: engineer items after 2 business days, redlines
  2 business days after they go back, vendor work after the vendor's own forecast date.

It also keeps records Light Plan does not:

* **an immutable decision log.** Engineers on a market and managers **approve**, **send back with a
  redline** or **reopen for re-engineering** on the job page. That decision is the official engineering record
  (team decision, December 2026). It cannot be edited or deleted (database triggers and a hash chain), the job
  moves on at once, and later exports confirm it or raise an exception if Light Plan disagrees;
* **vendor forecasts**, **notes** on why a job is on a list, **market coverage** that managers add with dates,
  and **re-engineering** tracking with its own stages;
* for managers: a **to-do** of everything only they can sort out, a **Markets** page linking engineers and
  permitting members to markets, **reassignment** of a job's engineer, permitting member or vendor, **saved
  views** and many more filters, **Team performance** (engineer and vendor KPIs, weekly trends) and the
  **Engineer board**: one column per engineer, a card for each open job, earliest due first;
* every daily snapshot, with **changes as events**.

**It never writes to Light Plan.** It does not log in to LP, call an API or drive a browser. Data comes in only
as exported files (`.json`, `.csv` or `.xlsx`). Decisions go out as a **Light Plan update file**
(`cadence lp-updates`) for a person, or a future bot (`docs/LP_BOT.md`), to apply.

> **Status: built and tested on synthetic data only.** Not yet run against a real export, and has no company
> sign-in (local dev and hosted demo role selection only), so a decision does not yet prove who made it. Read `docs/RUNBOOK.md` section 1
> before letting anyone use it, `docs/PLAN.md` for what was built from the review, and `docs/NEXT_STEPS.md`.

New to the project? Use the [reading map](docs/INDEX.md) for a guided tour of the application, code paths,
operational limits and developer tools.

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

## The persistent local pilot (initial import)

Three synthetic environments exist and they are different. Pick by what you want to test:

| Environment | Mode | Data | Use it to |
|---|---|---|---|
| **Persistent pilot** (this section) | `CADENCE_IMPORT_MODE=initial` | 15 invented jobs, 8 engineers, imported **once** | Work the process for days: every change is recorded in the app and survives a restart |
| `make seed-demo` | `recurring` replay | 600 invented projects, 30 daily files | Historical volumes, trends and the performance page |
| Hosted demo (Vercel) | password gate, five personas | 21 jobs, temporary | A shared preview with role switching and an isolated Admin practice import |

```bash
make pilot                              # build data/pilot.db: migrate, import the opening export once
make pilot-run                          # start the app at http://127.0.0.1:8000 (same command to restart)
make pilot-fresh TARGET=data/pilot-2.db # a NEW trial in a NEW file; never overwrites anything
```

The same without `make`: `bash scripts/pilot.sh make`, `bash scripts/pilot.sh run`,
`bash scripts/pilot.sh fresh data/pilot-2.db` (add a path after `make` or `run` to use another file).
Each run is `cadence pilot make --target FILE` or `uvicorn` with `CADENCE_DATABASE_URL=sqlite:///FILE
CADENCE_CONFIG_DIR=pilot/config CADENCE_IMPORT_MODE=initial`. Sign in with the role picker: Marta Lindqvist
(manager and admin), Ava Brightwell or Chloe Dunmore (engineers), Noel Pryce (permitting) or Vera Stanhope (vendor).

* **Restarting** reads the saved database. Nothing is imported or reset on start; `pilot-run` only applies a newer
  schema (`cadence db upgrade`) and keeps every row.
* **Build refuses an existing file**, so a running trial cannot be wiped by mistake. To start over, give a new
  path, or delete the old file yourself on purpose.
* The opening import locks: a failed file leaves the Imports page open, a good one closes it, and a second load is refused.
* The cast (`pilot/config`, `cadence/pilot.py`): eight engineers, one shared market (Chloe and Dev), a specialist
  (Gwen), an engineer with an empty queue (Farid), an unassigned job, an overdue review, a job at each key stage, a
  vendor-held job for the full walkthrough, a job that can go through two revisions and a vendor commitment that has
  already passed. Dates are relative to the day you build it. All names and `@example.com` addresses are invented.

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
| `cadence lp-updates [--out FILE.csv]` | Decisions Light Plan does not show yet, with the exact field changes |
| `cadence decisions verify` | Check that no decision was changed or removed (hash chain) |
| `cadence fixtures make / evolve` | Synthetic exports for testing |
| `cadence pilot make --target FILE` | Build a new persistent pilot database (refuses an existing file) |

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

## Light Plan export layout

The columns LP Flow reads and writes (the 45 Light Plan exports, in order, with their Light Plan labels)
are defined once in `config/lightplan.yaml`. Imports accept a column's key or its Light Plan label
(`OSP Engineer` or `osp_engineer`, `First Market` or `market`), report any column they do not know, and
exports write exactly the configured columns. The **OSP Engineer** column assigns the job: a manager's
choice, then the OSP Engineer, then the market's engineer. To follow a change in Light Plan, edit the list
(see "Light Plan export layout" in `docs/RUNBOOK.md`); no code change is needed for a rename or reorder.

## Layout

```
cadence/
  core/        clock, models, job-ID parser, vocabularies
  ingest/      one adapter per file type (JSON, CSV/XLSX) -> RawBatch
  normalize/   normalizer, quality checks, dedupe      (pure functions)
  store/       tables, importer, differ, current state
  rules/       config loader, engine, assignment, aging, work items   (pure functions)
  workflow/    decisions, forecasts, notes, coverage, re-engineering   (pure functions)
  lessons/     picks rejection records worth keeping
  reports/     reconcile report, export profile
  digest/      builder, backends (file, SMTP, disabled), runner
  web/         FastAPI app, auth seam, JSON API, HTML views, templates, CSS
  services.py  the one place that turns database + config into what every screen shows
  format.py    date and age formatting shared by pages, CLI and email
  fixtures_gen.py  the synthetic export generator
  cli.py       the command line
config/        rules.yaml, markets.yaml, users.yaml, lesson_tags.yaml, reasons.yaml, kpis.yaml, lightplan.yaml (placeholders only)
migrations/    Alembic
tests/         pytest; synthetic data only
scripts/       demo, browser journeys, UI audit, brute-force crawler, scale and image checks
docs/          runbook, decisions, open questions, swimlane mapping, audit, original handover
.github/       CI workflow and pull request template
Dockerfile, docker-compose.yml   the container image and its scheduled jobs
```

## Security model

* The hosted director demo uses a shared username and password with temporary synthetic data. Local development keeps its role picker, and production refuses development sign-in.
  Run locally only. See `docs/RUNBOOK.md`.
* Access is checked on the server for every page and endpoint; engineers only ever get their own markets.
* CSRF tokens on every form, a strict same-origin Content-Security-Policy (no inline script or style),
  security headers, no external assets (fonts and icons are vendored), no telemetry.
* Logs contain job IDs and counts only, never note or reason text. Secrets come only from environment variables.
* Workflow history (decisions, forecasts, notes, coverage, re-engineering and assignments) is append-only:
  the database refuses changes and deletions. Saved views are editable personal preferences. The command
  `cadence decisions verify` checks the decision chain.

## Documentation

| File | Contents |
|---|---|
| `docs/HOSTING.md` | Free places to host a test copy with the invented dataset |
| `seed/README.md` | The realistic invented dataset: what it is, how to regenerate and load it |
| `docs/INDEX.md` | Guided reading order and map of the main code paths |
| `AGENTS.md` | Instructions for an AI (or new developer) continuing this work |
| `docs/DEVELOPMENT.md` | Architecture, code map, development workflow and safety boundaries |
| `docs/GRAPHIFY.md` | Local code graph setup and privacy-safe commands |
| `docs/NEXT_STEPS.md` | Prioritized roadmap and what is known to be unfinished |
| `docs/PROGRESS.md` | The 30 chunks of the original brief and where each lives |
| `docs/RUNBOOK.md` | Setup, config, importing, reconcile, digests, backups, scheduling, limits |
| `docs/DECISIONS.md` | Every deviation from the brief, with reasons |
| `docs/QUESTIONS.md` | Open decisions for the team |
| `docs/SWIMLANE_MAPPING.md` | How the engineering swimlanes map to the rules |
| `docs/STAGES.md` | Every stage a job can be in: all 63 status combinations (generated from the rules), the loops, and the states LP-Workflow adds |
| `docs/PLAN.md` | Current plan: changes from the user-stories review, and every stage a project can be in |
| `docs/LP_BOT.md` | Brief for the planned Light Plan update bot (not built, not approved) |
| `docs/AUDIT.md` | The latest whole-repository audit: what was checked, what needs a decision |
| `docs/WORKFLOWS.md` | What was found by using the app as an engineer and a manager, and what changed |
| `docs/UI.md` | Design system, rules for the interface, how to audit it and how to rebrand it |
| `docs/Cadence_MVP_Build_Handover.md` | The original build brief |
| `docs/Cadence_user_stories_review.xlsx` | Who uses LP-Workflow and what they need, with 27 open decisions, for the team review (names replaced with roles) |

## Licence

Internal project; no licence is granted. Confirm with the owning organization before making any
repository public or adding collaborators.
