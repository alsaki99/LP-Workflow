# Progress: the 30 chunks of the original brief

**30 of 30 chunks are built and covered by tests.** "Built" means implemented and passing `make check`
on synthetic data. It does **not** mean validated against real Light Plan data; the four review gates at
the bottom are still open and need a person with the real export.

A whole-repository audit is recorded in `docs/AUDIT.md`. The imported MVP's historical checks and user-level walkthroughs are recorded below. A fresh Python
3.12 verification for the repository import is recorded at the end.

## Latest upstream verification (4 Dec 2026)

The current `main` base, commit `eed69fb`, passed all six GitHub Actions jobs: SQLite, Postgres 16, Docker,
and the Chromium, Firefox and WebKit journeys and audits ([run 47368322150](https://github.com/alsaki99/LP-Workflow/actions/runs/47368322150)).
This confirms the hosted checks for that commit. The follow-up readability and audit changes are tracked in
`docs/AUDIT.md`; they pass the local full test suite, lint, formatting and dependency audit, with hosted CI
verification to follow on their task branch.

- [x] 1 Repository skeleton: `pyproject.toml`, `Makefile`, `.gitignore`, `.env.example`, `requirements*.txt`
- [x] 2 Settings and clock: `settings.py`, `core/clock.py`; `tests/test_core.py`
- [x] 3 Synthetic data generator: `fixtures_gen.py`, `tests/fixtures/small_export.json` (60 rows, every planted edge case); `tests/test_fixtures_gen.py`
- [x] 4 Core models and job ID parser: `core/models.py`, `core/jobid.py`; `tests/test_core.py`
- [x] 5 Source adapters: `ingest/` (JSON incl. ArcGIS feature JSON, CSV, XLSX); `tests/test_ingest.py`
- [x] 6 Normalizer: `normalize/normalizer.py`; `tests/test_normalizer.py`
- [x] 7 Data quality checks: `normalize/quality.py`; `tests/test_quality_dedupe.py`
- [x] 8 Dedupe: `normalize/dedupe.py` (order-independence tested with shuffles); `tests/test_quality_dedupe.py`
- [x] 9 Database schema: `store/tables.py`, Alembic `0001_initial`; `tests/test_store.py` (also checks models match the migration)
- [x] 10 Import pipeline: `store/importer.py`, `cadence import`; `tests/test_store.py` (skip, refuse out of order, rollback on failure)
- [x] 11 Diff engine: `store/differ.py`; `tests/test_differ.py`
- [x] 12 Current state: `store/state.py`; `tests/test_store.py` (3,000 rows load in under 1.5 s)
- [x] 13 Rules config loader: `rules/config.py`, `cadence config check`; `tests/test_config.py`
- [x] 14 Rule engine: `rules/engine.py`; `tests/test_rules.py` (one test per rule R01 to R14, plus R13A)
- [x] 15 Assignment: `rules/assignment.py`, `rules/workitems.py`; `tests/test_rules.py`
- [x] 16 Aging and stale flags: `rules/aging.py` (calendar and business days); `tests/test_rules.py`
- [x] 17 Work items and queue CLI: `rules/workitems.py`, `cadence queue`; `tests/test_rules.py`, `tests/test_cli.py`
- [x] 18 Reconciliation report: `reports/reconcile.py`, `cadence reconcile`; `tests/test_digest_reports.py`
- [x] 19 App skeleton and auth seam: `web/app.py`, `web/auth.py`, `web/deps.py`, `/health`; `tests/test_web.py`
- [x] 20 Queue endpoints: `web/api/queue.py`; `tests/test_api.py`
- [x] 21 Item and exception endpoints: `web/api/items.py`; `tests/test_api.py`
- [x] 22 Manager endpoints: `web/api/manager.py` (per-engineer totals test required by the brief); `tests/test_api.py`
- [x] 23 Layout and "My list" page: `web/templates/`, `web/static/app.css`, `web/views/queue.py`; `tests/test_web.py`
- [x] 24 Item detail and exceptions pages: `web/views/items.py`; `tests/test_web.py`
- [x] 25 Manager page: `web/views/manager.py`; `tests/test_web.py`
- [x] 26 Imports page: `web/views/admin.py` (CSRF, size limit, safe names); `tests/test_web.py`
- [x] 27 Lessons-learned capture v0: `lessons/capture.py`, `web/views/lessons.py`; `tests/test_digest_reports.py`, `tests/test_web.py`
- [x] 28 Daily digest: `digest/`, `cadence digest run`; `tests/test_digest_reports.py`
- [x] 29 Containers and scheduled jobs: `Dockerfile`, `docker-compose.yml`, `scripts/ci_docker.sh`, `import-latest`. GitHub Actions builds both image targets, runs the test image, and smoke-tests the runtime image.
- [x] 30 End-to-end test, demo script, runbook: `tests/test_e2e.py`, `scripts/demo.sh`, `docs/RUNBOOK.md`, this file

## Beyond the brief

* Rule **R13A** and the `when.blank` rules key (from the swimlanes); see `docs/SWIMLANE_MAPPING.md`.
* `cadence import-latest`; `tests/test_repo_hygiene.py`; GitHub Actions CI; `AGENTS.md`.
* **Interface redesign** (`docs/UI.md`): design tokens, vendored font and icons, the six-stop route
  (`rules/stages.py`), title-block job page, stacked phone layout, keyboard shortcuts, `scripts/ui_audit.py`,
  and tests that enforce the design rules (`tests/test_ui_design.py`, `tests/test_stages.py`).
* Every deviation from the brief is listed in `docs/DECISIONS.md`.

* **User-level hardening** (`docs/WORKFLOWS.md`): brute-force crawler and fuzzer, scripted browser journeys,
  21 problems fixed, Find a job, previous/next, CSV export, manager drill-down and vendor view,
  config-typo resilience, duplicate-object-ID handling, and regression tests for all of it.

* **Second hardening pass** (`docs/WORKFLOWS.md`): Postgres 16 support and a Postgres CI job; multi-process
  concurrency (import lock, digest claims); sliding sessions; scale tests to 50,000 rows; gzip, hashed caching and
  masked CSRF; print layout; screen-reader and keyboard fixes; cross-browser CSS fallbacks and a three-browser
  CI job; image simulation and hadolint; `cadence profile`.

## Review gates still open (need a person and the real export)

- [ ] **After Chunk 8:** import a real file locally and check the dedupe rule against the real duplicates.
- [ ] **After Chunk 18:** run `cadence reconcile` on a real export and compare with the daily engineering
      export report **before** anyone relies on a screen. The `daily_report` buckets are approximations.
- [ ] **After Chunk 23:** show the "My list" page to an engineer and ask if the oldest item is obvious.
- [ ] **After Chunk 28:** read a preview digest (`cadence digest run --preview`) before turning on real email.

## Repository import verification (2026-12-02)

* Added the pinned `tzdata` fallback after a clean Windows install showed that `zoneinfo` could not
  load `America/New_York` without an IANA database package.
* The Python test suite exposed that the end-to-end test blocked Starlette's loopback socketpair on
  Windows. Its network guard now permits numeric loopback only and still rejects external sockets.
* Windows Python 3.12: Ruff check and format passed; pytest passed (453 passed, 2 skipped).
* Synthetic CLI smoke check: config validation, SQLite migration, import (59 records), and reconcile
  all passed; the report confirmed every kept record belongs to exactly one court.
* The local Docker daemon was unavailable; the hosted Docker build and runtime smoke check are
  verified in the GitHub Actions run below.

## GitHub Actions verification (2026-12-02)

* [Run 46943079610](https://github.com/alsaki99/LP-Workflow/actions/runs/46943079610) on commit
  `f306489` completed successfully across all six jobs: SQLite, Postgres 16, Docker, and the
  Chromium, Firefox, and WebKit journeys and audits.
* The Docker job builds the runtime and test targets, runs the test suite in the test image, and
  checks the runtime image with the same named data volume used by Compose.
* The cross-browser audit checks axe findings, layout, font loading, and console errors. Its WebKit
  screenshot pass filters only the exact CSP warning produced by Playwright's injected screenshot
  stylesheet; page-load console errors remain failures.

## Repository audit (2026-12-02)

* Linux, Python 3.12, pinned tools: Ruff check and format passed; pytest passed (453 passed, 2 skipped).
* Python 3.13 cannot install the pinned dependencies, and a newer Ruff fails the lint step on `cadence/cli.py`;
  both are now stated in the docs.
* `pip-audit` found advisories in `starlette`, `fastapi`, `python-multipart` and `jinja2` (and `pytest`, development
  only). Not upgraded; tracked in `docs/NEXT_STEPS.md`.
* Docs brought in line with the code (layout, settings reference, timings) and the user-stories workbook added.
  Full list in `docs/AUDIT.md`.

## Review changes built (2026-12-02)

Everything in `docs/PLAN.md` Phases 0 to 4 except real sign-in: dependency upgrade, "Late" wording, the
LP-Workflow name, 2-business-day clocks, waiting-on and job ID filters, the immutable decision log with the Light
Plan update file, vendor forecasts, notes and reasons, market coverage and re-engineering. Python 3.12: 495 tests
passed on SQLite and 496 on Postgres 16; brute force 0 problems; journeys 32 of 32; UI audit 0 findings.

## Manager round built (2026-12-03)

M2 to M4, M9, M11, M12 and D16 from the review (`docs/PLAN.md`, "Manager round"): permit rejections back to
engineering, Markets & people with permitting members, per-job reassignment including vendor changes, the manager
to-do, more filters and saved views, and Team performance with engineer and vendor KPIs and weekly trends. 527 tests
on SQLite, 528 on Postgres 16; journeys 37 of 37; brute force 0 problems; UI audit 0 findings.
