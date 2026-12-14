# Using LP-Workflow like an engineer and a manager: what broke and what changed

## Role workflow audit, 10 December 2026

| Role | Workflow exercised | Improvement |
|---|---|---|
| Engineer | Review, send a redline, reopen a job, add notes, and find completed reviews | Correct a rejected update on the job page with the draft intact. Dated job history follows Eastern time. |
| Vendor | Set a forecast, submit drawings and record as-builts | Follow assigned jobs in **Waiting on others** after they pass to Engineering, Permitting, or the authority. Invalid forecasts return to the same form. |
| Permitting | Submit, record rejection or approval, refile, and record issuance | Track an assigned rejection while Engineering or the vendor works through the corrections. |
| Manager | Prioritize work, assign unowned jobs, review team activity and export | The To-do page shows project names and keeps the selected market and section after an inline assignment. |
| Admin | Reject an incomplete sample, import a valid sample, review the receipt and export | Run either staged sample directly from Imports or practice a manual upload. The first successful practice import locks both paths. |

**Switch role** in the demo returns to the open job when the chosen role can view it. The audit uses synthetic data and the existing workflow rules.

This round treated the app as a hostile, impatient user would: sign in as each role, follow every link, feed
every page odd input, import a hostile file, break the settings while it ran, then do the real jobs (work
through a queue, find a job from an email, chase a vendor, take a list to a meeting) in a real browser and
note every place it was slow, confusing or wrong.

## The tools (all in the repo, none ships with the app)

| Tool | What it does | Run |
|---|---|---|
| `scripts/brute_force.py` | Signs in as five roles, crawls every link (about 1,200 pages), tries odd values on every page and parameter (about 25,000 requests), posts odd files and forms, checks who can see what. Reports server errors, broken links, raw JSON or stack traces on a web page, missing headings, slow pages | `make brute-force` |
| `scripts/user_journeys.py` | Real browser (Playwright). Scripted engineer, manager and phone journeys with assertions about what the person sees; downloads and checks the CSV | `make journeys` |
| `scripts/ui_audit.py` | Screenshots in light and dark at three widths plus an axe accessibility scan | `make ui-audit` |
| `tests/test_user_flows.py` | A regression test for every problem below | `make check` |

Setup and the demo data are in `docs/RUNBOOK.md` and `docs/UI.md`. Run all three scripts against the demo
(`bash scripts/demo.sh`, then `make run`) before finishing any change to pages or workflows.

## Problems found and fixed

| # | Who | What a person hit | What changed |
|---|---|---|---|
| 1 | Anyone | A bad address (`/?page=abc`), an unknown tag or a blank sign-in showed **raw JSON** | Friendly pages with a sentence and a way back; page numbers fall back to 1; the API still returns JSON |
| 2 | Admin | An export that repeats one object ID **failed to import** with "IntegrityError" | The newest row is kept, the rest are listed as a new exception, `DUPLICATE_OBJECTID`; the import succeeds |
| 3 | Admin | An empty export said "missing required columns" | Says the file "has no rows" and to check it was not cut short |
| 4 | Admin | A **typo in `rules.yaml` while the app ran turned every page into a 500**, including the health check | The last working settings keep serving; admins see a banner naming the problem; `/health` reports `config_ok` |
| 5 | Engineer | **Back lost** the tab, filters and page | Back returns to the exact list, exception filter or search you came from |
| 6 | Engineer | No way to find a job from an email: finished and on-hold jobs are in no list; the plain ID of a duplicated job gave a 404; pasted IDs with dashes, spaces or stray punctuation found nothing | **Find a job** in every page's header (press `/`): any court, any pasted format, opens the job when exactly one matches |
| 7 | Engineer | The list filter only searched the job ID | Searches ID, town, vendor and permit number |
| 8 | Engineer | Reviewing a queue meant returning to the list after every job | **Previous / Next** on a job page, following the same filters and order (`j` / `k`); shows "Job 3 of 14" |
| 9 | Engineer | The rejection notes, the thing needed to act, were collapsed | Open by default for rejected and redlined jobs |
| 10 | Engineer | A job in another market said "Your role does not include this page" | Says the job is in a market you are not assigned to |
| 11 | Engineer | An engineer with no market saw an empty list with no explanation | A notice says why and what to do |
| 12 | Manager | Stale counts were not clickable; the engineer page had no filters | Every number on the Team page opens the exact jobs; one engineer's list is the normal list with all its filters |
| 13 | Manager | No view of which vendors are holding work | **Vendors holding work**: jobs, stale count and longest wait, most overdue first |
| 14 | Manager | No way to take a list into a meeting | **Download CSV** of the current list (all pages, same filters). Excel-safe, and formula-injection-safe |
| 15 | Manager | `court=any` ("all active work") included finished jobs | Fixed |
| 16 | Phone | The **Filters button was hidden**, so the filters could not be opened (a later CSS rule overrode the phone rule) | Fixed, with a test that fails if a desktop rule overrides a phone rule again |
| 17 | Phone | The Find box was not full width (same cause) | Fixed |
| 18 | Demo | 73 `FUTURE_DATE` exceptions on first look, because the demo stamped dates in UTC and the app judges "today" in New York | The demo uses the app's time zone |
| 19 | Everyone | Job IDs broke in the middle of a part ("dupli / cate") | They break only at the dots |
| 20 | Admin | After an import there was no next step; failures did not say nothing changed | Links and plain wording |
| 21 | Anyone | Searching lessons for `%` or `_` matched everything | Treated as plain text |

Hostile-file and abuse cases that now pass: empty database; a file with repeated object IDs, 30,000-character
notes, formula and HTML text in fields, Unicode and null bytes, impossible dates and numbers; a settings typo
while running; blank, huge and malformed uploads; path-traversal file names.

## Results of the last run (3 Dec 2026, manager round)

* `user_journeys.py`: 37 of 37 steps, adding: assigning a job from the manager to-do, opening Team performance,
  narrowing a list with More filters and saving the view.
* `brute_force.py`: 0 problems, with odd input on the Markets page, reassignment, saved views and the performance
  period.
* `ui_audit.py`: 0 axe findings and no sideways scrolling across To-do, Markets and Performance in light, dark,
  768 and 390 px. Found and fixed: a long saved-view name scrolling the phone list sideways, a button whose spoken
  name lacked its visible words, and chart text too small at three charts per row.
* `make check`: 527 passed on SQLite; 528 passed on Postgres 16.

## Results of the run before (2 Dec 2026, after the decision log, coverage and re-engineering)

* `brute_force.py`: 0 problems, including odd input on every new form (decisions, forecasts, notes, coverage,
  re-engineering) and a check that note text is escaped.
* `user_journeys.py`: 32 of 32 steps, including sending a job back with a redline, seeing it leave the list at
  once, and a manager adding and ending cover.
* `ui_audit.py`: 0 axe findings; screenshots of the Coverage and Re-engineering pages added. Found and fixed:
  the top navigation overflowed once the new links were added.
* `make check`: 495 passed on SQLite; 496 passed on Postgres 16.

## Results of the run before

* `brute_force.py`: 0 problems (about 1,200 pages, five roles).
* `user_journeys.py`: 25 of 25 steps pass (engineer, manager, phone).
* `ui_audit.py`: 0 accessibility findings, no sideways scrolling, no console or CSP errors.
* `make check`: 453 passed on SQLite; 454 passed on Postgres 16.

## Second pass: the gaps the first pass listed, closed one by one

Everything the first pass said it had not covered was then covered, or the limit of what can be done here was
stated. Results first, details after.

| Gap | What was done | Result |
|---|---|---|
| Two admins importing at once, several web workers | Real separate processes against one database: 4 importing the same file, parallel different files, parallel digests, a 3-worker server | **Found real races** (a duplicate import crashed, digests could be sent twice). Fixed with an import lock and a claim-before-send digest. The old code fails 5 of the 8 tests; the new code passes all 8 on SQLite and Postgres |
| Session expiring mid-upload | Sliding sessions, replay-safe sign-in redirect, clearer timeout page | An active person is never signed out; an idle one is after `CADENCE_SESSION_HOURS`. A file chosen before a timeout must still be chosen again |
| Real data volumes | `scripts/scale_check.py` at 3,000, 20,000 and 50,000 rows, SQLite and Postgres | Every page under 1 s warm at 50,000 rows. Only "every job as one JSON response" was slow (4 s, 24 MB), so the API takes `limit` and `offset`. Imports take 4 to 13 s on SQLite, 9 to 11 s on Postgres at 20,000 rows. About 160 MB memory at 3,000 rows, 850 MB at 50,000 |
| Postgres never run | Installed Postgres 16; the whole suite runs on it (`CADENCE_TEST_POSTGRES_URL`) | **Found real bugs SQLite hides**: null bytes, 500-character IDs and object IDs over 32 bits make an import fail. Fixed. Migration and downgrade tested. 454 tests pass |
| Slow networks | Chromium network and CPU throttling | Slow 3G with a 4x slower CPU: first paint 1.6 s, loaded 1.9 s, 46 KB transferred, repeat visit fetches 0 of 5 files. Added compression, content-hashed immutable caching, and a per-response masked CSRF token (so compression cannot leak it) |
| Print layout | Print emulation and a PDF | Chrome hidden, no overflow. **Found:** the data-as-of banner was missing from printouts; added a print-only line |
| People with several roles or markets | Config variants in tests | **Found:** an engineer-manager saw everyone's work as "My list". Fixed. Access changes (market removed, user deleted, no role) take effect on the next click |
| Firefox and Safari | Could not download them locally. Checked every CSS feature against browser-support data (`doiuse`) for Firefox, Safari 15+ and iOS; reviewed the script | Added fallbacks (focus ring before Safari 15.4, colour mixing, form submit, dialog). As of 4 Dec, the CI journeys and audit passed in Chromium, Firefox and WebKit; see [run 47368322150](https://github.com/alsaki99/LP-Workflow/actions/runs/47368322150) |
| Screen readers | Cannot run NVDA or VoiceOver. Read the accessibility tree and walked the pages keyboard-only | Skip link, focus rings on all 34 stops, dialog focus handling all work. **Found and fixed:** route stops did not say done or not reached, the job details had no label-to-value structure, the Find box was announced twice |
| Docker image | The base image could not be pulled locally. Linted with hadolint (three findings fixed). Rebuilt the runtime by hand: only the COPY'd files, only `requirements.txt`, a non-root user, a read-only app folder | Production-mode refusal, migrate, import, digest, web server and static files work (`scripts/simulate_image.sh`). The CI image build, test image suite and runtime smoke check passed on 4 Dec; see [run 47368322150](https://github.com/alsaki99/LP-Workflow/actions/runs/47368322150) |
| Real data | Cannot be done from here | Built `cadence profile FILE --shareable`: an export's formats, statuses, blank rates and the exceptions an import would raise, with no names, IDs or market codes |

Round-two tools: `make test-postgres`, `make scale`, `make image-sim`, `cadence profile`, and the `--browser`
option on `user_journeys.py` and `ui_audit.py`.

## Still not covered

* **Real Light Plan data.** Run `cadence profile` and `cadence reconcile` on a real export first.
* **NVDA and VoiceOver** screen-reader review.
* **Company hosting** for the CI-tested Docker image, including persistent storage, secrets and scheduled jobs.
* **Different markets than the placeholders**, and a data feed larger than 50,000 rows.
* **A shared network.** There is still no real sign-in; the dev login has no passwords.
