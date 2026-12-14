# Development guide

This guide maps the code and explains how to make a change without breaking the import, queue,
access-control, or privacy boundaries. For setup and daily operation, see the [runbook](RUNBOOK.md).

## Toolchain

* **Python 3.12** is the supported version (CI, the Dockerfile and all test runs use it). On 3.13 the
  pinned `pydantic-core` has no wheel and `pip install` fails trying to compile it.
* **Ruff is pinned to 0.1.11.** A newer Ruff reports `UP045` on the `Optional[X]` annotations in
  `cadence/cli.py`; Typer 0.9 needs them, so do not change them. `make install` installs the pinned version.
* Dependencies are exact pins. A dependency advisory scan is recorded in [AUDIT.md](AUDIT.md).

## Product boundary

LP-Workflow is a local, read-only work-queue view over exported Light Plan data. Data enters through a
file upload or a file in `data/incoming/`; LP-Workflow does not log in to Light Plan, call its API, or
write changes back. The app can send email only when the SMTP backend is explicitly configured.
There are no AI calls, analytics, telemetry, or remotely hosted assets.

The shipped users, markets, and rules are placeholders. The built-in development login lets anyone
who can reach the app select any configured user, so keep it on loopback until a real authentication
provider is implemented and approved. Production mode refuses to start with development auth.

Exports can contain private project details and notes. Keep real exports, databases, `.env` files,
and email output out of Git and out of AI tools. Use the generated fixtures or the committed small
synthetic fixture for development. The repository hygiene tests enforce these rules for published
files.

## Data flow

```text
JSON / CSV / XLSX export
        |
        v
ingest adapters -> normalize and validate -> deduplicate -> snapshot database
                                                        |-> event history
                                                        |-> rejection candidates
        |
        v
current state -> configurable rules -> work items and queues
        |                    |                 |
        +--------------------+-----------------+-> shared Reader and query functions
                                                    |-> HTML pages
                                                    |-> read-only JSON API
                                                    |-> CLI and reconcile report
                                                    |-> optional digest
```

The latest imported snapshot is the source for current status. Events describe changes between
snapshots; queue ownership, actions, and age thresholds come from `config/rules.yaml`. The same
`Reader` and `cadence/web/queries.py` logic back the user interface, API, digest, and reconcile
report so that totals agree.

## Code map

| Area | Responsibility |
|---|---|
| `cadence/core/` | Typed records, shared vocabulary, job ID parsing, and the injectable clock |
| `cadence/ingest/` | JSON, CSV, and XLSX adapters; raw values only |
| `cadence/normalize/` | Field mapping, date parsing, quality checks, and duplicate handling; no I/O |
| `cadence/store/` | SQLAlchemy schema, Alembic-backed database setup, snapshots, events, import transactions, and current state |
| `cadence/rules/` | YAML validation, first-match classification, assignment, age calculations, and queue membership |
| `cadence/workflow/` | Pure logic for what LP-Workflow records itself: the decision overlay and its sync with Light Plan, the hash chain, coverage, vendor forecasts, re-engineering stages |
| `cadence/workflow/performance.py` | Pure KPI and weekly-trend calculations for the Team performance page |
| `cadence/web/charts.py` | Server-drawn SVG line charts (coordinates only; the template draws them) |
| `cadence/store/workflow.py` | Reading and appending those records (decisions under a lock, with the hash chain) |
| `cadence/services.py` | Cached shared view of database state, workflow records and current config |
| `cadence/web/queries.py` | Shared filtering, access checks, summaries, find, and item detail logic |
| `cadence/web/api/`, `cadence/web/views/`, `cadence/web/rendering.py` | HTTP endpoints, server-rendered pages, and shared templates; authorization is checked on the server |
| `cadence/digest/`, `cadence/reports/` | Digest construction and transport, and reconciliation/profile reports |
| `cadence/lessons/` | Deterministic capture of rejection candidates; no automated text analysis |
| `config/` | Placeholder users and markets, business rules, and lesson tags |
| `migrations/` | Versioned schema changes |
| `tests/` | Synthetic unit, API, security, concurrency, and end-to-end checks |
| `docs/` | Runbook, decisions, open questions, audit, the user-stories workbook (`Cadence_user_stories_review.xlsx`) and the original brief |
| `scripts/` | Synthetic demo, browser journeys, UI audits, load checks, and container checks |

## Change workflow

1. Identify the owning module in the table above and read the related decision and open question.
2. Keep business rules in `config/`; keep parsing and classification functions deterministic and
   free of database or network access.
3. When changing persisted fields, update `cadence/store/tables.py` and add an Alembic migration.
   Do not edit an already-applied migration.
4. Add or update a focused regression test. Use the fixed clock and synthetic fixtures; do not add
   real records to test data.
5. Run `make check` on Bash systems. On Windows, run the equivalent commands from the repository
   root:

   ```powershell
   python -m ruff check cadence tests migrations
   python -m ruff format --check cadence tests migrations
   python -m pytest
   ```

6. For a change to templates, styles, JavaScript, or a user workflow, run the synthetic demo and the
   user journeys plus UI audit (`make demo`, `make journeys`, `make ui-audit`) and inspect the
   generated screenshots. See [UI.md](UI.md) and [WORKFLOWS.md](WORKFLOWS.md).
7. Update the relevant documentation and add a dated note to [DECISIONS.md](DECISIONS.md) when a
   change affects a contract, security boundary, or non-obvious behavior.

## Interfaces and invariants

- Only `cadence/settings.py` reads environment variables. Pass settings into components rather than
  reading process state elsewhere.
- Only `cadence/core/clock.py` reads the system clock. Use `Clock` in business logic and `FixedClock`
  in tests.
- `normalize/`, `rules/`, and `store/differ.py` are pure logic layers. They should not perform I/O.
- Check market and role access on the server for every endpoint and page. Hiding a link is not an
  authorization check.
- Never log notes, redline text, or complete records. CSV output must pass through the existing
  formula-safe cell formatter.
- Preserve unclassified and unassigned rows as visible exceptions; do not silently discard them.
- Keep all static assets local and all page behavior/styles in the static files. The CSP blocks
  inline scripts and styles.
- Workflow records are append-only and enforced by database triggers; decisions also carry a hash chain.
  Never update or delete them; corrections are new rows.
- Imports must remain serialized across workers. Digest sends must claim a recipient/date before
  sending. See `tests/test_concurrency.py` before changing either transaction.

## CI and release checks

`.github/workflows/ci.yml` defines four checks: lint/tests and synthetic demo on SQLite, the suite
on Postgres 16, browser journeys and audits on Chromium/Firefox/WebKit, and a real Docker image
build and runtime smoke check. It runs on pushes to `main` and pull requests, and can be started
manually with `gh workflow run ci.yml --ref main`. A local SQLite test run does not validate managed Postgres settings,
real export formats, real SSO, or the approved hosting environment. Track those separately in
[`NEXT_STEPS.md`](NEXT_STEPS.md) and [`QUESTIONS.md`](QUESTIONS.md).

For a guided codebase tour and the optional local Graphify index, see the [reading map](INDEX.md) and
[Graphify guide](GRAPHIFY.md).
