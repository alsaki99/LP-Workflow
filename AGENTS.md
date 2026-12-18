# Instructions for an AI (or new developer) continuing LP-Workflow

Read this first, then `docs/PLAN.md` (current work), `docs/NEXT_STEPS.md` and the latest `docs/AUDIT.md`. The original brief is `docs/Cadence_MVP_Build_Handover.md`;
sections 2 (rules), 6 (data contract), 7 (rules format) and 9 (interfaces) still govern.

## The non-negotiable rules

1. **No writes to Light Plan.** No API calls, browser automation, scraping or stored LP credentials.
   Data enters only as exported files. A Light Plan update bot is planned (`docs/LP_BOT.md`) but this rule
   stays until IT approves it and a person changes the rule on purpose.
2. **No real data in the repository.** Not a row, name, job ID or email address. `data/`, `outbox/`,
   `*.db` and `.env` are git-ignored; `tests/test_repo_hygiene.py` enforces the rest. Use the synthetic
   generator (`cadence fixtures make`) and the placeholder config. *(Amended 2026-12-18: the business
   authorized real Light Plan data in two places only: the hosted database and local private
   databases, with `CADENCE_DATA_MODE=real`. It never goes into git, issues, PRs, logs, screenshots
   committed to git, or AI prompts. See `docs/REAL_DATA.md`.)*
3. **Never paste real exports, names or job IDs into any AI tool, prompt, issue or PR.** If you are
   an AI model, you will only ever see synthetic data (code, tests and fixtures stay synthetic even
   though the hosted database now holds real data). If you need real data to debug something, say
   what you need and let a person run it locally.
4. **No outbound network calls** except the email backend, and only when configured. No telemetry,
   analytics, CDN assets or fonts. All CSS is local.
5. **No AI or LLM calls in the application code.** (A future lessons-learned feature must use only
   company-approved tools and needs a decision from the team first.)
6. **Secrets only from environment variables.** Never commit `.env`.
7. **Access is checked on the server.** Hiding a link is not access control.
8. **Logs never contain note text** (`engineering_notes`, `redline_summary`) or full records.
9. **Nothing is silently dropped.** Unparseable, unclassified or unassigned rows become exceptions.
10. **Business rules live in `config/`, not in code.** If the team has not decided something, make it
    config and write the question in `docs/QUESTIONS.md`.

If a requirement is unclear or conflicts with another, **stop and write the question down** instead of
inventing a business rule.

## Commands

```bash
make install     # pinned dependencies and the `cadence` command
make check       # ruff check, ruff format --check, pytest. Must pass before every commit.
make fmt         # auto-format and fix lint
make demo        # synthetic demo database; then: CADENCE_DATABASE_URL=sqlite:///data/demo.db make run
```

Python 3.12. All dependencies are pinned exactly in `requirements*.txt`; pick releases at least two
weeks old when changing them, and record why in `docs/DECISIONS.md`.

## Architecture invariants (tests rely on these)

* **Time:** only `cadence/core/clock.py` calls `datetime.now()`. Everything else takes a `Clock`
  (`FixedClock` in tests). Business time zone is `America/New_York`.
* **Environment:** only `cadence/settings.py` reads the environment.
* **Pure functions:** `normalize/`, `rules/` and `store/differ.py` do no I/O and use no globals.
* **One source of numbers:** pages, API, digest, CLI and reconcile all read through
  `cadence/services.py` (`Reader.view()`) and the shared query helpers in `cadence/web/queries.py`.
  Do not compute counts separately in a new place; tests assert the surfaces agree.
* **Interfaces from handover section 9** are fixed: `SourceAdapter`, `normalize()`, `dedupe()`,
  `diff()`, `RuleSet.classify()`, `assignees()`, `build_work_items()`, `EmailBackend`, `AuthProvider`.
  New sources, backends and auth are **new implementations**, not changes to the rule engine or UI.
* **Seams for later features** (not built): mailbox intake adds events with `source="mailbox"`; LP
  write-back reads events and produces a file; SSO is a new `AuthProvider`.
* **Content-Security-Policy forbids inline script and style.** Put styles in `static/app.css` and behaviour in
  `static/app.js`. `tests/test_web.py` fails on inline `<script>`, `<style>`, `style=` or `on*=` attributes.
* **The interface follows `docs/UI.md`.** Colour, type and shape come only from `static/tokens.css`; tests
  check contrast in both themes, no all-caps/gradients/mono labels, no "A · B" strings, labelled fields and
  heading order. After a UI change run `make ui-audit` and look at the screenshots.
* **The route** (`rules/stages.py`) is a read-only view of the two LP statuses, not a business rule.
* **Exception codes are a fixed list** (`cadence/core/vocab.py`). Do not invent new ones without
  updating the vocabulary, the help text, the tests and the UI.

## Where to change things

| To do this | Edit |
|---|---|
| Change who owns a status combination, an action label, a stale threshold | `config/rules.yaml` (then `cadence config check`) |
| Add a market or engineer (files) | `config/markets.yaml`, `config/users.yaml` (placeholders and tests only) |
| Add people for real data | Admin, People (CSV or form). Once the database has people, they replace both files (`ConfigProvider` + `store/people.py`) |
| Back up, clear or restore the database | Admin, Data, or `cadence data backup-and-clear --confirm CLEAR` (`store/backup.py`) |
| Support a new file format or source | New class in `cadence/ingest/` implementing `SourceAdapter`; register it in `ingest/__init__.py` |
| Add an email transport | New class in `cadence/digest/backends.py` implementing `EmailBackend`; wire in `make_backend` |
| Add real sign-in (SSO) | New `AuthProvider` in `cadence/web/auth.py`; allow it in `check_startup` and `create_app` in `web/app.py` |
| Add a rule key (like `when.blank`) | `RuleWhen` in `rules/config.py` and `RuleSet._matches` in `rules/engine.py`, with tests and a `DECISIONS.md` entry |
| Add a page | View in `web/views/`, template in `web/templates/`, query logic in `web/queries.py` (so the API can share it) |
| Add a workflow record type | Append-only table in `store/tables.py` (add it to `APPEND_ONLY_TABLES`), a new migration with the triggers, reads and writes in `store/workflow.py`, pure logic in `workflow/logic.py` |
| Change the database | Edit `store/tables.py`, then `alembic revision --autogenerate`; `tests/test_store.py::test_models_match_the_migration` fails if they drift |

## Pitfalls already hit (do not rediscover them)

* **`CADENCE_DATA_MODE=real` is the one switch for real data.** It never auto-seeds, hides the demo scenarios,
  sample files and practice import, refuses the synthetic generators, and shows "Live data". Use
  `settings.demo_workspace` (not `auth_mode == "demo"`) for anything that is only the synthetic demo.
* **The people directory is versioned in `people`** (append-only; newest row per email wins). While that table
  has any row it replaces `users.yaml` AND `markets.yaml` (the Markets page tables are the only market source).
  Never read `config/users.yaml` directly; go through `ConfigProvider`.
* **Postgres TRUNCATE fires the append-only statement triggers too.** `store/backup.py` disables user triggers
  per table inside the transaction (`ALTER TABLE ... DISABLE TRIGGER USER`), truncates, then enables them.

* **Use Python 3.12.** On 3.13 the pinned `pydantic-core` has no wheel and `make install` fails. Ruff is pinned to
  0.1.11; a newer Ruff flags the `Optional[X]` annotations in `cli.py` (see the Typer note below), so do not "fix" them.
* **Typer 0.9 + Click:** Click must stay at 8.1.7. In `cli.py` use `Optional[X]`, not `X | None`, and do
  not add `from __future__ import annotations`.
* **Email addresses contain dots.** Never use `Path.with_suffix` on a file named after an address; it
  eats the ".com". Append the extension.
* **Job keys contain `#`** for duplicate-active rows (`JOB#objectid`). Percent-encode them in URLs.
* **SQLite drops time zones.** Use the `UTCDateTime` column type (`store/tables.py`); never store a naive
  datetime.
* **`estimated_issued` is a forecast** and is deliberately exempt from the future-date check.
* **Generated demo data is smaller than real data** (about 3,000 rows). Pagination tests build their own
  700-row import.
* **Do not call `pkill -f` with a pattern that appears in your own command line**; it kills your shell.
* **A sticky table header inside an `overflow` wrapper sticks to the wrapper**, not the page. Only the long list
  uses one (`.sticky-head`, desktop widths).
* **CSS: a later rule beats an earlier one of equal weight.** A desktop rule placed after a phone `@media` block
  silently overrides it (this hid the phone Filters button). Put phone overrides in the last phone block, or
  wrap the desktop rule in `@media (min-width: 721px)`. `tests/test_ui_design.py` guards the known cases.
* **Starlette's test client double-encodes a query containing `/`.** Pass `params={...}`, not a hand-built URL.
* **Exports are untrusted input.** Repeated object IDs, huge or odd text, formula-like cells, impossible dates:
  `normalize()` must report, never raise. Anything written to CSV goes through `safe_cell`.
* **A config typo must never take the app down.** `ConfigProvider` keeps the last working settings after the
  first load; do not add code that re-raises on a later bad edit.
* **`from` and `Referer` links** (`web/views/items.py:back_link`) only ever point at a fixed list of
  same-site pages. Do not widen that list without thinking about open redirects.
* **Postgres is stricter than SQLite.** It rejects NUL bytes, text longer than a column, and integers over 32 bits,
  all of which SQLite accepts. Export-derived columns are `Text` and object IDs `BigInteger`; `normalize()` strips
  NUL. Run `make test-postgres` after touching storage code.
* **Imports are serialized** by `_lock_imports` (BEGIN IMMEDIATE on SQLite, an advisory lock on Postgres) and the
  "already imported / out of order" checks run inside that lock. Digests claim a recipient-day row before sending.
  Do not move either check outside its transaction (`tests/test_concurrency.py` will fail).
* **Compression is on, so form tokens are masked per response** (`web/deps.py`). Do not put a fixed secret in a page.
* **Static files are addressed by content hash** (`asset('app.css')`) and cached forever. Reference them only
  through `asset()`.
* **Sessions slide** (`SlidingSession`); a POST after expiry returns to the page the form was on.
* **`sh` has no `time` builtin**; use `bash -c 'time ...'`.
* **Workflow tables are append-only** (triggers). Never write code that updates or deletes their rows; add a
  row. A row trigger does not fire on an empty table, so tests of the triggers must write a row first.
* **psycopg treats `%` in raw SQL as a placeholder**, even in `exec_driver_sql`. The Postgres trigger function
  uses `USING MESSAGE = ... || ...` for that reason. Run `make test-postgres` after touching DDL.
* **POST routes under `/items/<job>/...` are registered before the item page** (`web/app.py`), because the item
  page's `{job_key:path}` would otherwise read `X/decide` as a job ID.
* **`view.items` is what Light Plan exported; `view.effective` adds pending decisions.** Classify and explain
  with the effective item; show Light Plan's own values from `view.items`. Use `markets_of(view, cfg)` (coverage
  included) for access checks, never `cfg.markets` directly.
* **People per market come from `view.base_markets`** (the Markets page, or `markets.yaml` until its first change),
  plus cover in `view.markets`. Never read `cfg.markets` for access or assignment; it is only the seed.
* **The route follows engineering status first**, exactly like the rules; `tests/test_stages.py` checks every
  status pair, so change `stages.py` and `rules.yaml` together. After any rule change run `cadence stages` and
  paste the table into `docs/STAGES.md` (a test fails until you do).
* **Saved views are not append-only** (preferences); every other workflow table is. New Light Plan update file
  columns go at the end.
* **Chart colours** are the `--series-N` tokens, validated with the data-viz palette script in both themes. Add a
  series only in the fixed order, never a new hue.
* **Restart the dev server after changing Python**; templates and CSS reload on their own, Python does not.

## Before you call a UI or workflow change done

Run the three user-level tools against the demo (`bash scripts/demo.sh`, `make run`, then in another terminal):
`make brute-force`, `make journeys`, `make ui-audit`. `make check` alone cannot see a hidden button, a lost
filter or a page that is awkward to use. See `docs/WORKFLOWS.md` for what they have caught.

## How to work

1. Read the relevant handover section and `docs/DECISIONS.md` (it lists every deviation so far).
2. Write or update the test first where practical; keep each change small.
3. Run `make check`. For UI changes, run the demo and look at the page in light and dark mode and at
   about 768 px and 390 px wide.
4. Record any non-obvious choice in `docs/DECISIONS.md` (date and one line of reasoning) and any open
   question in `docs/QUESTIONS.md`.
5. Do not claim something works unless you ran it. If you could not run it, say so in the PR.

## graphify

This repository includes a project-scoped Codex Graphify skill at `.codex/skills/graphify/`. Install the Graphify CLI and build its local code graph using `docs/GRAPHIFY.md`. The generated `graphify-out/` directory is ignored and stays local.

In Codex, the skill is invoked as `$graphify` (not `/graphify`). Always use Graphify in code-only mode with its LLM backend disabled for this repository; do not index real exports or send documents to a semantic extraction backend.

Rules:
- When `graphify-out/graph.json` exists, run `graphify query "<question>"` before your first source search or read for a codebase question. Use `graphify path "<A>" "<B>"` for relationships and `graphify explain "<concept>"` for focused concepts. Read source files to verify details and line numbers before making claims.
- Dirty graphify-out/ files are expected after hooks or incremental updates; dirty graph files are not a reason to skip graphify. Only skip graphify if the task is about stale or incorrect graph output, or the user explicitly says not to use it.
- Read `graphify-out/GRAPH_REPORT.md` for broad architecture review when a local graph is available.
- After modifying code, run `graphify update .` with `GRAPHIFY_BACKEND=none` to keep the local graph current; this does not use an API.
