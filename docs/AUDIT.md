# Repository audit

## Director rehearsal (15 Dec 2026)

The rehearsal used the persistent synthetic pilot for first-import workflows, the seeded recurring-export build for history and volume, and the isolated in-memory demo for role switching. The baseline was `081e7b5` on draft pull request 1. The director uses the manager role for oversight.

| Plan | Evidence from the rehearsal |
| --- | --- |
| 01–04, opening import, priority, workload and review | The opening import locked after success. A priority job moved ahead of older work without changing its deadline. The manager could open a workload count and an engineer could review from the work list. |
| 05–07, intake through closeout | One job kept its original arrival time, two redline markups and the next revision. It moved through permit rejection, refiling, issuance, field change and closeout. A second app instance restored the job and its attachments. |
| 08–09, recap and exports | The recap distinguished arrival from entry time. Light Plan CSV retained the 46 source columns. Excel kept the opening values, current values and operational history together with actor and timestamp. |
| 10–11, triage and workload | A manager claimed an unmatched delivery, chose a job and applied the original receipt through the browser. The overview count, To-do and intake filters agree on the market identified in an unmatched delivery. Tests verified an ambiguous object match, stale batch rejection, reversal, and a transfer from seven and two reviews to four and five with the original deadlines. Roster removal and early end of cover preview open-job assignment and access changes, then recheck the preview at confirmation. Scheduled cover expired without replacing the primary owner. |
| 12–13, follow-up and verification | The director created a follow-up and verified a source revision in the browser. The tests preserved a missed promise after revision, closed the matching return obligation, and retained an unrelated blocker. Verification rejected a superseded value. The follow-up history now uses the same role restriction as its list. |
| 14, weekly review | The opening snapshot now contributes to opening backlog, with subsequent entries reported separately. The individual drill-down credits a transfer exit to the former owner. The report exposes repeat redlines, commitments and rows awaiting Light Plan entry, with the selected measure retained when applying filters. Decision counts and distinct jobs stay separate. |
| 15, role and layout rehearsal | Chromium, Firefox and WebKit exercised permitting, intake, reassignment, coverage, follow-up, verification and the weekly drill-down. Ten screens passed 40 accessibility and overflow checks from 390 to 1440 px across light and dark themes. The in-memory demo exercised both workspace entries, five roles, an invalid practice import, the successful import lock and a source CSV download. One demo job moved from vendor delivery to engineer approval and then permit submission under three separate personas. |

The manager overview places urgent work ahead of downloads on phones and gives direct access to intake, follow-ups and weekly review. The transfer preview puts previous and proposed owners side by side. Weekly review opens the rows behind each count and keeps coverage and review ownership traceable.

The 600-project history replay loaded 30 snapshots and exported all 606 current source rows with 46 columns. The director opened the team, workload, To-do, performance, changes, exceptions, intake, follow-up and import pages against that history. The recurring-export browser suite passed all 57 steps in Chromium, Firefox and WebKit.

The focused PostgreSQL 16 run passed 75 tests. The Docker runtime passed config validation and returned a healthy response after upgrading an empty database.

The browser exercise uses synthetic records. Company sign-in, account offboarding, approved storage, SMTP scheduling and production operating rules still depend on the decisions in [the pilot guide](LP_FLOW_IMPLEMENTATION.md#operating-assumptions-for-the-synthetic-pilot). The hosted recurring-export demo shows historical Team performance. Weekly review and manual verification require the first-import pilot. Workload selection shows the first 100 candidates, with exact job keys available for jobs outside the visible list.

## Follow-up audit (4 Dec 2026)

The worktree is based on `main` commit `eed69fb`. The latest upstream Actions run passed all six jobs
([run 47368322150](https://github.com/alsaki99/LP-Workflow/actions/runs/47368322150)); it covers that commit,
and the follow-up branch commit `b9cd60b` also passed all six jobs ([run 47373137435](https://github.com/alsaki99/LP-Workflow/actions/runs/47373137435)).
The branch run includes the readability changes described below.

* Graphify's code-only scan covered 123 source files (1,740 nodes, 5,255 edges) and found no circular imports.
  Generated files remain local under ignored `graphify-out/`.
* A code review found that two concurrent coverage-end requests could both pass the existence check. The check
  and append now use the store's cross-worker lock, with a concurrent regression test.
* Shared template rendering moved out of the app factory, removing the app/views import cycle and making the
  view dependency direction explicit.

### Local verification after the follow-up changes

* Ruff check and format: passed.
* `pip-audit -r requirements-dev.txt`: no known vulnerabilities.
* Full local test suite: passed after fixing a Windows-incompatible chart date format and preserving the
  app module's existing filter aliases. The focused regressions and repository hygiene test also passed.
* CI reported a non-blocking Node.js 20 deprecation notice for `actions/checkout@v4` and
  `actions/setup-python@v5`; the runner forced Node.js 24 and all jobs passed.

---

## Historical audit (2 Dec 2026)

A whole-repository check of the code, tooling, dependencies and documentation, done on synthetic data
only. Use it as the starting list for the next hardening round. Fixed items are marked; everything else
is a finding for a person to decide.

## What was checked, and the result

| Check | How | Result |
|---|---|---|
| Lint, format, tests | `make check` on Python 3.12 with the pinned tools | Pass: 453 passed, 2 skipped (the Postgres-only tests) |
| Repository hygiene | `tests/test_repo_hygiene.py` plus a search of tracked files for names, e-mail domains and secrets | Pass. Only `example.com` addresses; no secrets |
| Architecture invariants | Searched for clock reads outside `core/clock.py`, environment reads outside `settings.py`, and network libraries | Pass. `smtplib` is imported only by the e-mail backend; `time.time()` appears once in `web/app.py` (session slide, not business time) |
| Documentation against code | Compared every command, option, route, setting and `make` target named in the docs with the code | Fixed: the drift listed below |
| Links and file references | Resolved every backticked path and Markdown link in the docs | Pass after the fixes; no dead references |
| Dependency advisories | `pip-audit` on the pinned runtime and development requirements | **Findings** (next section) |
| Real data, Docker image, Postgres, SSO | Not possible here | Still open; see `docs/NEXT_STEPS.md` |

## Findings that need a decision

> **Update, 2 Dec 2026 (later the same day):** finding 1 is **resolved**: the web stack was upgraded and
> `pip-audit` reports nothing (see `docs/DECISIONS.md`). Finding 2 changed: Python 3.13 now installs the
> dependencies, but the pinned SQLAlchemy fails at import on it, so 3.12 is still the supported version.
> Finding 5 is resolved: the review's answers are recorded in `docs/QUESTIONS.md` and built (`docs/PLAN.md`).

1. **Pinned runtime packages have known advisories.** `pip-audit` reports 41 advisories in four of the
   fifteen runtime pins:

   | Package | Pinned | Newest fix reported |
   |---|---|---|
   | `starlette` | 0.27.0 | 1.3.1 |
   | `python-multipart` | 0.0.6 | 0.0.31 |
   | `jinja2` | 3.1.2 | 3.1.6 |
   | `fastapi` | 0.104.1 | 0.109.1 (one advisory) |

   `python-multipart` parses the admin file upload (`/admin/imports`) and `jinja2` renders every page, so
   these are on live code paths. Local development remains local-only. The hosted director demo is public,
   but exposes only four fixed roles over synthetic, in-memory data and has no admin login. Never load real
   exports into it. `pytest` 7.4.3
   (development only) has two advisories. **Not changed in this audit**: moving `starlette` and `fastapi`
   past their pinned versions is a framework upgrade, and the Typer 0.9 and Click 8.1.7 constraint
   (`docs/DECISIONS.md`) must be re-checked with it. Upgrade in one dedicated change, pick releases at
   least two weeks old, run `make check`, `make journeys`, `make brute-force` and `make ui-audit`, and
   record it in `docs/DECISIONS.md`. Tracked in `docs/NEXT_STEPS.md` section 2.
2. **Python 3.13 cannot install the pinned dependencies.** `pip install -r requirements-dev.txt` on
   Python 3.13 tries to compile `pydantic-core` (via `maturin`) and fails. `pyproject.toml` says
   `requires-python = ">=3.12"`, which suggests 3.13 should work. CI, the Dockerfile and every test run
   use 3.12. The docs now say "Python 3.12". Either keep it that way or move the pins forward together with
   item 1.
3. **A newer Ruff than the pin fails `make check`.** `requirements-dev.txt` pins `ruff==0.1.11`. Ruff 0.16
   reports `UP045` on the `Optional[X]` annotations in `cadence/cli.py`, which Typer 0.9 requires (see
   `docs/DECISIONS.md`). Use the pinned version (it is installed by `make install`); do not "fix" those
   three findings by switching to `X | None`.
4. **`docs/QUESTIONS.md` mentions the real export.** Question 3 describes the date range of "the one real
   file". It is an aggregate, not a row, name or ID, so it does not break the data rule, but keep new notes
   to this level or use `cadence profile --shareable` output.
5. **The new user-stories workbook overlaps `docs/QUESTIONS.md`.** `docs/Cadence_user_stories_review.xlsx`
   lists 27 decisions (D1 to D27) for the team review, several of which restate questions 1 to 16 there.
   Names in it are replaced with roles. After the review, copy the answers into `QUESTIONS.md` and `config/`
   so there is one list.

## Documentation changes made in this audit

* `README.md`: Python 3.12 requirement, realistic `make check` time, the layout now lists `format.py`,
  `fixtures_gen.py`, `scripts/`, `.github/` and the container files, and the documentation table lists this
  file and the workbook.
* `docs/RUNBOOK.md`: Python requirement, a settings reference for every `CADENCE_*` variable, the
  `make check` time.
* `docs/DEVELOPMENT.md`: toolchain section (Python and Ruff versions), the audit and workbook in the doc map.
* `docs/NEXT_STEPS.md`: dependency upgrade item, the workbook, and the audit.
* `docs/PROGRESS.md`: this audit and the Linux verification run.
* `docs/QUESTIONS.md`: pointer to the workbook decisions.
* `docs/DECISIONS.md`: record of the workbook and a reordered header.
* `AGENTS.md`: Python 3.12 and Ruff pitfalls.

## What this audit did not cover

* Any real Light Plan export, real sign-in, managed Postgres, the real Docker image build, or the CI
  `browsers` and `image` jobs (none has been run).
* The scripted tools `make brute-force`, `make journeys` and `make ui-audit`. They need a running demo and
  a browser; their last recorded results are in `docs/WORKFLOWS.md`.
* A line-by-line code review. The checks above are structural; the test suite remains the main guard.
