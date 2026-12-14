# Project reading map

LP-Workflow is a local work queue over exported Light Plan data. It imports snapshots, normalizes rows,
classifies work with YAML rules, and serves the same view through pages, an API, reports and optional
digests. It never writes to Light Plan.

## Start here

1. [README](../README.md) — what the tool does, quick start and supported commands.
2. [Runbook](RUNBOOK.md) — configure a local instance and load the synthetic fixture.
3. [Development guide](DEVELOPMENT.md) — module responsibilities, invariants and change workflow.
4. [Current plan](PLAN.md) and [next steps](NEXT_STEPS.md) — what has been built and what still needs a person.

## Follow the main code paths

| Question | Start at | Then follow |
|---|---|---|
| How does an export become work items? | `cadence/ingest/` | `normalize/` → `store/importer.py` → `store/state.py` → `rules/` → `services.py` |
| Where does a queue page get its data? | `cadence/web/views/queue.py` | `web/queries.py` → `services.py` → `store/` |
| How are pages and API access protected? | `cadence/web/app.py` and `web/deps.py` | `web/auth.py`, then the page or API handler |
| How are managers' decisions and assignments recorded? | `cadence/web/views/workflow.py` | `workflow/logic.py` → `store/workflow.py` → `store/tables.py` and `migrations/` |
| How are stages and counts kept consistent? | `cadence/rules/stages.py` and `rules/workitems.py` | `web/queries.py`, `reports/`, `digest/`, `tests/test_stages.py` |
| How do I find the owner of a business rule? | `config/rules.yaml` | `rules/config.py`, `rules/engine.py`, `docs/DECISIONS.md` |

`cadence/web/rendering.py` owns shared Jinja filters, static asset URLs and the page context. Views use it
without importing the app factory. `cadence/services.py` builds the shared data view; query and presentation
layers consume that view instead of calculating their own totals.

## Read by task

- **Change a rule or stage:** `docs/SWIMLANE_MAPPING.md`, `docs/STAGES.md`, `docs/DECISIONS.md`, then
  `config/rules.yaml` and `cadence/rules/`.
- **Change persistence:** `cadence/store/tables.py`, the newest migration, `cadence/store/workflow.py`,
  and the corresponding store tests. Never edit an applied migration.
- **Change a page:** its module in `cadence/web/views/`, matching template in `cadence/web/templates/`,
  shared query in `cadence/web/queries.py`, and styles in `cadence/web/static/`.
- **Review privacy and operating limits:** `AGENTS.md`, `docs/RUNBOOK.md` section 1, and
  `docs/NEXT_STEPS.md`.
- **Explore code relationships:** use the optional local [Graphify index](GRAPHIFY.md).
- **Share a safe director preview:** follow the [Vercel demo guide](VERCEL_DEMO.md); it uses synthetic,
  temporary data and is not company sign-in.

## Verification map

- `tests/` uses synthetic fixtures. `tests/test_repo_hygiene.py` protects the no-real-data rule.
- `scripts/` contains the demo, browser journeys, UI audit, load check and Docker smoke test.
- `.github/workflows/ci.yml` runs the SQLite, Postgres, browser and container checks on `main`.

Real export review, verified sign-in and company hosting remain separate human gates. See
[`docs/PROGRESS.md`](PROGRESS.md) and [`docs/NEXT_STEPS.md`](NEXT_STEPS.md).
