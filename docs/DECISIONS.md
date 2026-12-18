# Decisions

One line of reasoning each. Dates are 25 Nov 2026 unless noted. "Deviation" means the build differs from
`docs/Cadence_MVP_Build_Handover.md`.

## Deviations from the handover (read these first)

* **Rules file extension: `when.blank`, and rule R13A.** The swimlane shows work after Permit Issued
  (GDBs), which the handover's R13 treated as done. R13A needs "as-builts date is blank", which the
  handover's `when` keys cannot say, so `blank: [field]` was added. Unknown keys are still rejected.
  Remove R13A (and the key is then unused) if the team disagrees. See `docs/SWIMLANE_MAPPING.md`.
* **`estimated_issued` is exempt from FUTURE_DATE.** It is a forecast, so a future value is normal;
  flagging it would bury real problems. Every other date after today is still flagged.
* **`diff()` takes optional keyword arguments** `occurred_on` and `emit_removed`. The section 9
  signature has no date, but events need the new snapshot's date. Calling it as in section 9 still works
  (the date then defaults to `date.min`, so the importer always passes it).
* **Items first seen after the baseline count as "entered" on the day they appeared.** The handover only
  mentions STATUS_CHANGED events; a row added on day 2 would otherwise be dated to the baseline, which is
  before it existed. ADDED events set `first_seen_in_state` too.
* **Lesson candidates from the baseline import.** The handover captures a rejection when it "first enters
  that state". The first import has no history, so every already-rejected item is captured once as
  `baseline`; otherwise the Lessons page would be empty until the next rejection.
* **Permitting role also gets a "Waiting on others" tab** (authority-court items), and managers can open
  any court via `/?court=...`. The handover only says permitting sees permitting-court items.
* **Settings read `.env` through pydantic-settings.** The handover says nothing reads `os.environ`
  directly; this still holds (only `settings.py` reads it).
* **`cadence import-latest`** (imports every unseen file in `data/incoming/`, oldest first) was added so
  the scheduled `importer` container has something to run.

## Hardening decisions (second pass)

* **Export-derived columns are unbounded `Text`; object IDs are `BigInteger`.** Postgres rejects values SQLite stores
  silently. The initial migration was edited in place because no database exists yet; add a new revision once one does.
* **`normalize()` strips NUL bytes** from every string.
* **SQLite runs in WAL mode with a 30 s busy timeout**, so readers do not block the importer and writers wait.
* **One import at a time**, across processes: `BEGIN IMMEDIATE` (SQLite) or `pg_advisory_xact_lock` (Postgres), with the
  duplicate and out-of-order checks inside the lock. A failed import is recorded in a second transaction that tolerates
  a concurrent record of the same file.
* **A digest claims its recipient-day (status `sending`) before sending**, releases the claim on failure, and treats a
  `sending` row older than 15 minutes as abandoned.
* **Sessions slide** (cookie re-issued after a tenth of its lifetime) and last `CADENCE_SESSION_HOURS` idle.
* **CSRF tokens are masked per response** so gzip cannot expose them (BREACH), and **responses over 500 bytes are
  compressed.** Static files use content-hash addresses with `immutable` caching; fonts and icons cache for a day.
* **An engineer who is also a manager keeps "My list" as their own queue**; manager views are reached through the Team
  page and filters. Manager-only people keep the everyone view.
* **The view is built at startup and after an upload**, so no person waits for the first request.
* **`/api/queue` accepts `limit` and `offset`**; the default is unchanged (everything).
* **Printing adds a "data as of" line**, because the freshness banner is hidden in print.
* **Fallbacks for older Safari:** `:focus` ring, a plain colour before `color-mix`, `form.submit()` where
  `requestSubmit` is missing, and `dialog:not([open])` hidden.

## Workflow decisions (see docs/WORKFLOWS.md)

* **Repeated `objectid` in one file keeps the most recently edited row** (ties: the later row) and adds the
  exception `DUPLICATE_OBJECTID`. It is a new code in the fixed list; vocabulary, help text and tests updated.
* **A bad settings edit after startup keeps the last working settings.** The first load still fails fast.
* **Back and Previous/Next use the list you came from** (`from` query, else `Referer`), restricted to a fixed list
  of same-site pages. Next follows that list's filters and order.
* **Find searches every job the person may see in any court**, an exact ID wins and a single match opens the
  job. Pasted IDs are cleaned (case, spaces, dashes, surrounding punctuation).
* **`court=any` means all active work** (not finished, not excluded). Managers only; ignored for others.
* **The old `/manager/engineer/<id>` page is now the normal list filtered by `engineer`** and the old address
  redirects there. One list, one set of filters.
* **CSV export** uses the list's own filters and access rules, has a UTF-8 BOM for Excel, prefixes cells that
  start with `= + - @`, and never includes notes or redline text.
* **An unknown job address redirects to Find** instead of a dead-end 404.
* **`WorkItem` is unchanged this round**; `queue` accepts `engineer`, `court=any`; manager summary gained `vendors`.

## Interface decisions (see docs/UI.md)

* **8 Dec 2026 · Engineer review history.** My Completed Work uses approvals and send-backs recorded by the signed-in engineer. Date filters include both endpoints in Eastern time. Repeated reviews count separately, and the distinct-job total groups by source object ID. A link to the current job still requires current job access.
* **8 Dec 2026 · Manager review history.** Team Completed Work attributes reviews to their recorded author using the current engineer directory. The team and personal reports share date, counting, and job-link behavior. Managers and admins can export both the review log and the per-engineer totals.
* **8 Dec 2026 · Filtered downloads.** Data pages apply filters before pagination or CSV output. Downloads use the same role checks as their pages. Composite reports label each row with its section, and job exports include the job overview for context.
* **8 Dec 2026 · Queue and job usability.** Keep list search and filters independent so choosing several filters
  takes one submission. Show removable filters on the results page and keep the manager's broad work scope when
  clearing them. Put the active handoff and the update shortcut above the job's technical details.
* **7 Dec 2026 · Workflow redesign.** A role-aware navigation rail and concise page headings keep queues,
  handoffs and oversight easy to find. IBM Plex Sans sets the interface, with Atkinson retained for job IDs.
  The demo entry uses an original corridor photograph. Amber marks the current stage, and reduced-motion
  preferences disable transitions.
* **Atkinson Hyperlegible Next, vendored**, instead of a CDN font: the brief forbids external assets, and the
  face's distinct characters suit job IDs. OFL 1.1 licence is shipped beside it.
* **One small script file** (`static/app.js`) was added, which the old "no script" CSP test forbade. The CSP is
  unchanged (`script-src 'self'`); the test now bans inline code and off-site scripts instead of all scripts.
* **`WorkItem` gained `stage` and `stage_flag`**, and the manager summary a `pipeline`, so the route is the same
  number everywhere. `/api/queue` accepts `?stage=`. Additive only; no existing field changed.
* **The stage mapping reads statuses, not rule IDs**, so editing `rules.yaml` cannot silently change the route.
* **Sticky headers only on the long list.** Elsewhere a sticky header floated over rows (found by screenshot).
* **Demo data timestamps** are now yesterday 06:00, today 06:00 and today 18:00 so the first view is never
  flagged stale.
* **Mobile list = stacked entries** (CSS only, `data-label` attributes), not a sideways-scrolling table.

## Choices the handover left open

* Click is pinned to 8.1.7: Typer 0.9 breaks with Click 8.2 and later.
* Typer commands use `Optional[X]` and no `from __future__ import annotations`; Typer 0.9 cannot read
  `X | None` or postponed annotations. (`UP007` is ignored in ruff for that reason.)
* SQLite stores datetimes without a time zone, so a `UTCDateTime` type stores UTC and always returns
  aware America/New_York values. Without it, comparing imports raised "naive vs aware" errors.
* Job ID market part is `[A-Z][A-Z0-9]*`, not letters only: the handover says "letters, usually five" but
  its own placeholder codes (`MKTA1`) contain a digit.
* One `services.Reader` builds items and work items once per (latest import, config files, today) and
  caches them, so the API, pages, digest, CLI and reconcile report always show the same numbers.
* Duplicate-active items are addressed as `job_id#objectid`; links percent-encode the `#`.
* CSRF tokens live in the signed session cookie and are checked on every POST. The dev login rotates
  the session on sign-in.
* Content-Security-Policy allows only same-origin assets, so templates contain no inline script or style
  (a test enforces it).
* Digest files are named `<recipient>.html` / `.eml` by appending, not `with_suffix`, which would have
  eaten the ".com" of an email address and let two recipients overwrite each other.
* The daily-report "buckets" in `cadence reconcile` are approximations; see `docs/RUNBOOK.md`.
* Docker: the image runs from `/app` source (not a wheel) because `alembic.ini` and `migrations/` live
  beside the package. `CADENCE_ENV=production` is the image default, so it will not start until SSO
  exists; the compose file overrides nothing, so set `CADENCE_ENV=dev` in `.env` for a local trial.

## Verification and portability updates

* **2026-12-02 — Pin `tzdata==2026.6`.** The first clean Python 3.12 run on Windows could not load
  `America/New_York` because Windows does not provide the IANA database that `zoneinfo` expects.
  This package supplies it on Windows and remains a fallback on other platforms; the version was
  released more than two weeks before this change.
* **2026-12-02 — Include nested static assets in built wheels.** A wheel inspection showed the package
  data patterns omitted the vendored font and its license files. Added explicit patterns for both
  directories so installed distributions keep the same local assets as source checkouts.
* **2026-12-02 — Add the user-stories workbook with names replaced by roles.** `docs/Cadence_user_stories_review.xlsx`
  came from a team review draft that named real people and a vendor. The repository rule is no real names, so each
  was replaced by a role ("the engineering manager", "a vendor") before committing; formulas and layout are unchanged.
* **2026-12-02 — The web dependency advisories were fixed in a dedicated upgrade.** `pip-audit` was clean after
  upgrading FastAPI, Starlette, multipart parsing and Jinja; Typer and Click stayed pinned. Re-run the audit
  before release (`docs/AUDIT.md`).

## December 2026 review (see docs/PLAN.md)

* **2026-12-02 — LP-Workflow will keep an immutable decision log that is the official engineering record.** Team
  answer to D2 and D19. Built as an append-only table with database triggers and a hash chain; real sign-in is
  still required to attribute a decision to a verified person.
* **2026-12-02 — The Light Plan bot is planned, not built.** Its brief is `docs/LP_BOT.md`. AGENTS.md rule 1
  stays as written until IT approves the bot and a person changes the rule in its own pull request.
* **2026-12-02 — Rules may set their own `age_unit`.** Engineer items go late after 2 business days while vendor
  and authority waits keep calendar-day thresholds, so one global unit could not express it.
* **2026-12-02 — Lists sort by the date a wait started, not the day count.** With two units in one list, 10
  business days would sort below 12 calendar days although it started earlier. Within one unit the order is
  unchanged. Business-day ages say "business days" everywhere (pages, digest, CLI).
* **2026-12-02 — Job ID parts on a work item come from the job ID itself**, falling back to the export's own
  columns only when the ID does not parse. The team treats the job ID as the key (E5). Filters ignore case and
  padding ("4" finds segment 004).
* **2026-12-02 — "Waiting on" is derived, not configured:** the vendor's name, "Permit authority for <town>", or
  "Permitting". No new data; a better authority name needs a field the export does not have.
* **2026-12-02 — The job ID's fourth part is called "Section".** The team confirmed it is the export's `section`
  field.
* **2026-12-02 — Web stack upgraded to clear every advisory.** `fastapi` 0.141.1, `starlette` 1.10.0, `uvicorn`
  0.54.0, `pydantic` 2.14.3, `pydantic-settings` 2.16.3, `python-multipart` 0.0.34, `jinja2` 3.1.6; dev: `pytest`
  9.2.0, `httpx` 0.28.1. All released at least two weeks ago. `pip-audit` now reports nothing, transitive packages
  included. **fastapi is held at 0.141.1** because every later release depends on `opentelemetry-api`, a telemetry
  library; it sends nothing by itself, but AGENTS.md rule 4 says no telemetry, so it is kept out. Starlette 1.x
  needs `TemplateResponse(request, name, context)`; the one call was updated. Typer 0.9 and Click 8.1.7 unchanged.

## Decision log, forecasts, coverage and re-engineering (2 Dec 2026, see docs/PLAN.md)

* **Workflow records live in six append-only tables** (`decisions`, `vendor_forecasts`, `item_notes`,
  `coverage_changes`, `escalations`, `escalation_steps`). Triggers refuse UPDATE and DELETE on SQLite and
  Postgres (TRUNCATE too on Postgres); `create_all` and migration `0002_workflow` install the same triggers.
  Corrections are new rows: ending cover is an `end` row, triage and closing are steps.
* **Decisions are hash-chained.** Each row stores the SHA-256 of its own fields plus the previous row's hash;
  `cadence decisions verify` recomputes the chain. Writes take a lock (BEGIN IMMEDIATE / advisory lock) so the
  chain stays linear across workers, and a form carries the latest decision the person saw so two people
  cannot decide the same job twice.
* **Sync with Light Plan is worked out, never stored**, so decision rows stay immutable: confirmed when an
  export after the decision shows the target status; contradicted (exception `DECISION_NOT_IN_EXPORT`) when a
  newer export shows neither the target nor the state the decision was based on; otherwise pending.
* **A pending decision is applied on top of the export** (the "overlay") before the rules run, with the date
  fields the bot would set, so queues, digests and counts move at once and the redline clock starts on the
  decision day. The Light Plan status block on the job page still shows what Light Plan says.
* **Allowed decisions:** approve or send back from Engineering Received; reopen from Engineering Approved; send
  back also when the permit was rejected. Never from cancelled, on-hold, closed or cancelled-permit jobs.
* **A vendor forecast belongs to the state it was entered in** (status and permit status). When the job moves
  on, the old forecast stops counting. Late means today is after the forecast date.
* **Coverage is added to `markets.yaml`, not stored in it.** The file stays the permanent assignment; cover rows
  add engineers for their dates. Access checks, queues and digests use the combined map (`DataView.markets`).
* **Re-engineering is raised by a reopen decision, or by an import** when an export clears a job's engineering
  approved date (team answer 8), unless a reopen decided since the previous export already explains it. Its
  stage is derived from the job's state; "re-approved" when Light Plan or a later decision approves it again.
* **Who may record:** engineers on the job's market (including cover) and managers for decisions, forecasts and
  notes (team answer 7); managers and admins for coverage, triage and closing.
* **Reasons:** `config/reasons.yaml` is optional so existing installs keep starting. The reason text is
  stored as chosen; "Other" stores the person's words (trimmed, NUL removed, 1,000 characters at most).
* **The navigation gets its own row below 1440 px.** With Re-engineering and Coverage added, an admin's bar
  needs about 1,450 px; the links used to scroll out of sight. Found by screenshot.
* **Python 3.13 still unsupported:** with the new pins it installs, but SQLAlchemy 2.0.23 fails at import on
  3.13. Moving SQLAlchemy is a separate change.

## Manager round (3 Dec 2026, see docs/PLAN.md)

* **The route reads engineering status first**, like the rules: a job in design, review or redline is at that
  stop whatever its permit says. This settled the open "route or rules?" question, and a test now checks every
  status pair. Approved with Permit Rejected sits at Engineering review with the flag "Permit rejected, back with
  engineering" (team answer: the engineer sends it back). R05's action reads "Permit rejected: send back with a
  redline"; R06 (vendor revising after a permit rejection) has the same 2-business-day clock as R07.
* **Markets and people live in `market_changes`** (append-only). The first change on the Markets page copies
  `markets.yaml` in as `seed` rows inside the same locked transaction; after that the file is not read for people.
  `markets.yaml` and `config check` still validate the file, which now accepts `permitting:`.
* **Several permitting members per market.** Permitting people now see only their markets' jobs ("My actions" for
  permitting items, "Waiting on others" for authority items), instead of every permitting job. A permitting member
  linked to no market sees an empty list, and those jobs go on the manager to-do.
* **Who holds a job:** a manager's reassignment of that job, then active cover, then the market's people. A
  reassignment survives stage changes. `NO_ENGINEER_FOR_MARKET` is not raised for a job a manager has assigned.
* **A vendor change is handled like a decision:** shown at once, written to the Light Plan update file
  (`set_vendor`), confirmed by the next export that shows it, and flagged as `DECISION_NOT_IN_EXPORT` if an export
  shows another vendor. No new exception code: the meaning is the same, a change made here that Light Plan does not
  show. The update file gained three columns at the end (`assignment_id`, `set_vendor`, `expect_vendor`).
* **No reason is needed to give an unheld job to someone** (the to-do's assign-in-place); taking a job from someone,
  or changing the vendor, needs one (`reasons.yaml` purpose `reassign`).
* **Saved views are preferences, not records,** so that table is not append-only: people may delete their own.
  Saved queries are re-cleaned through `QueueFilters`, so a view can only hold known filters.
* **List pages read their filters from the query string** (`QueueFilters.from_query`), so the page, the CSV and
  previous/next can never disagree about which filters exist; the API keeps explicit, documented parameters.
* **Performance numbers are worked out on request** from status-change events, decisions, escalations and snapshot
  counts (one grouped query), not stored, so they always match the data. A decision belongs to whoever made it in
  LP-Workflow; one seen only in Light Plan belongs to the job's engineer now. Definitions are in the runbook.
* **Charts are drawn as SVG on the server** (`web/charts.py`): no chart library and no inline script or style.
  Series colours are four `--series-N` tokens checked with the data-viz palette validator in both themes (adjacent
  pairs pass; orange and red are kept out because they mean "current stage" and "late"). Each chart has a legend,
  end labels, a hover title per point and a table of the numbers, which also answers the light-mode contrast
  warning for the lighter two colours. Weeks before the first export show "No data", not zero.
* **Found by the browser checks and fixed:** a saved-view name with no spaces made the phone list scroll sideways;
  the Markets page's "Make primary" button had a spoken name without its visible words; three charts per row made
  their text unreadably small.

## Manager walk-through (4 Dec 2026)

* **The Team page leads with what needs a manager**: to-do, late with engineering, late with vendors, waiting for
  Light Plan, Light Plan disagrees, in re-engineering (`attention` in `/api/manager/summary`, one source of
  numbers). Each tile opens the jobs behind it.
* **Each route stop says who holds its jobs.** "Engineering review: 110" hid 45 redlines that were with the vendor;
  stops holding more than one court now show each court's count and late count, each a link.
* **The list names the job's engineer for every job** ("waiting on others" when the job is with someone else),
  instead of "Not applicable", and no longer repeats the vendor's name in the With column.
* **The job page reads why, where, then what to do:** the route and data problems come before the forms, and
  reassignment is folded under "Change who has it" (open when a job was reassigned).
* **The route now follows the rules in every combination.** Generating `docs/STAGES.md` found four pairs where they
  disagreed (design or redline work on a held permit; Pending Executed SOW with an issued permit). The route was
  changed, not the rules; the test now asserts "off the route" exactly when nobody has a move.
* **Decisions follow the engineering status only.** Engineering Received with a closed permit was on the engineer's
  list with no way to decide it. Now only a cancelled job offers no decision; a held or closed permit does not stop
  engineering, and a finished job can be reopened when the field finds a problem.
* **`docs/STAGES.md` is generated** (`cadence stages`) and a test fails when it falls behind `rules.yaml`.
* **2026-12-04 — A held permit holds the whole job.** Team answer: R07 (vendor revising redline) and R08 (vendor
  designing) now exclude permit On Hold, like R04, so R12 puts the job on hold and its vendor clock stops. The route
  checks the held permit before engineering status to match. Cancelled and engineering On Hold still come first.
* **2026-12-04 — Hosted director demo uses ephemeral synthetic data.** It has four fixed role choices, an
  in-memory SQLite database seeded from randomized fake exports, and disabled email. This lets a director click
  through the current workflow without exposing real exports or adding a managed database.
* **2026-12-04 — The hosted demo requires a shared username and password.** A separate signed browser
  cookie keeps the demo unlocked when the viewer switches roles. It expires after a credential change or
  when its lifetime ends.

## 7 December 2026 · Opening export and specialist assignment

- LP-Workflow uses one successful Light Plan export to open the queue. The default initial-intake mode validates required fields and refuses a replacement snapshot even when `--force-backfill` is supplied.
- The local decision log now drives supported status transitions. Vendor drawings return a job to engineering. Permitting records submission, the authority's decision, and issuance. After engineering reapproves a rejected permit, it is ready for a new submission. A manager can download the current state of changed jobs for manual entry into Light Plan.
- Managers can assign a specific review across markets. The active assignee can act on that job through the existing engineering permissions. The assignment does not add that person to the market roster. Offboarded overrides fall back to current roster eligibility.
- `CADENCE_IMPORT_MODE=recurring` is retained for historical replay and tests of the former import and reconciliation model. It is not the default for operating a new workflow.

## 9 December 2026 · Demo data and manager export

- The shared demo uses 21 named synthetic jobs. Its opening snapshot and practice download follow the Light Plan engineering export contract. Friendly labels stay in the demo UI while the source `project` field holds the project code.
- The Team page downloads the current effective job records in the documented 46-field engineering-editor JSON format, scoped to the selected market. The Team report CSV and the admin change list remain available for their existing uses.

## 10 December 2026 · Engineer Light Plan export

- The engineer download uses the same format as the Team export. It combines the signed-in engineer's current My actions and Waiting on others tabs across markets, independent of the visible tab and its filters.
- Every web CSV uses the engineering-editor columns in source order and includes the retained Light Plan notes and redline summary. Job-backed reports export the selected source rows. Totals, decision histories, and other workflow details remain available as Excel workbooks.

## 10 December 2026 · Handoffs and demo role switching

- Waiting lists follow responsibility through a handoff. Vendors keep their own jobs in view downstream, and Permitting keeps assigned rejections in view during corrections. Stage rules still determine who can act.
- The demo role picker resumes a job only after checking the incoming role's job access. The role's queue or Imports page is the fallback.

## 14 December 2026 · Engineer board

- The board has one column per engineer and puts each job in its primary engineer's column (the first of the assignees, or of the watchers for jobs held by someone else), so a job in a shared market appears once and column totals add up to the open jobs. Jobs with no engineer, or whose first person is not a listed engineer, go in a final Unassigned column rather than being dropped.
- Every work item has a due date: the day its wait started plus its late threshold, in business days when its rule counts them (weekends and the rules' holidays skipped), else calendar days. It is empty when the rule has no clock. A job is late when today is after its due date, which is the same test as age above the threshold. A vendor forecast or a send-back's return date replaces the due date. `add_business_days` moved to `rules/aging.py` so the rules stay free of the workflow package.

## 14 December 2026 · Simulated seed dataset

- `cadence/seed.py` builds a demo backlog by walking each invented project through the real process with realistic durations (a dated change list per project, replayed to any morning), instead of random dates per status. It writes 30 business days of daily exports so the trend pages have history. It lives beside, not in place of, `fixtures_gen.py`; the existing demo and tests are unchanged.
- Its people, markets and copies of the rules are in `seed/config/` (`config/` is untouched; a test keeps the four copied files byte-identical).
- The command defaults to 120 projects, but the demo script and the committed `seed/projects.csv` use 600: with the stage durations above, 120 projects leave only 2 to 5 jobs in the engineers' court at any time. A few vendor designs overrun 45 days (about 15%) so some vendor items are late. Authority and as-builts waits can only show as late with a history longer than the 41 days the default 30 business days cover (the age counts from first seen).
- The two planted problems are a missing `engineering_received` and a job ID that disagrees with `related_section`; a duplicate active job ID would add two exceptions and push the total past the four the demo allows alongside the two Pending Executed SOW rows.
- 2026-12-15: The hosted demo may run on Postgres (Neon through Vercel). It reads Vercel's `DATABASE_URL_UNPOOLED`/`DATABASE_URL` when `CADENCE_DATABASE_URL` is unset, migrates under an advisory lock, and loads the invented seed backlog once, resumably (imports tagged `synthetic-seed:<as-of>`). Any other import in the database means it is left alone. psycopg moved into the base dependencies because Vercel installs only those.
- 2026-12-15: The product's visible name is now "LP Flow" (page titles, navigation, portal, email subjects and templates, printed views, help text). The repository, the `cadence` package, the `cadence` and `lp-workflow` commands, `CADENCE_*` settings, URLs, cookie names, download file names and file contracts keep their names.
- 2026-12-15: The persistent pilot is `cadence pilot make --target FILE` (also `scripts/pilot.sh`, `make pilot`, `make pilot-run`, `make pilot-fresh TARGET=...`). It builds a new SQLite file, imports one invented opening export with `initial_only` and adds one already-missed vendor forecast through the store. It refuses an existing target so a running trial is never reset; a fresh trial needs a new explicit path. People and markets live in `pilot/config/` (rules, reasons, kpis and lesson tags are byte-identical copies of `seed/config/`, checked by `tests/test_pilot.py`); `config/` is untouched. The pilot has no "specialist" role: the specialist is an engineer who alone owns market MKPX1, which carries the specialist-knowledge job.
- 2026-12-15: Priority One (task 02) is an append-only `priority_events` table (set, clear, resolved; actor, optional reason of at most 200 characters, time, source) added by migration `0006_priority`. The flag is derived once per job in `workflow/logic.py:priority_states`, wired through `Reader.view()`, and exposed as `WorkItem.priority_one` (always present, False by default) with `priority_by`, `priority_at` and `priority_reason`.
- Priority One lifecycle (pilot default, reversible): it survives handoffs and reassignment; it is resolved, with a `resolved` event from `system`, when the job is complete (court `done`) or cancelled; a REOPEN decision resolves it in the same transaction, so a reopened cycle starts unflagged. The resolution for completion and cancellation is written by `Reader.view()` the first time it sees a flagged job that has finished (imports build the view), under the same lock as every other write; the flag is hidden from that moment. A finished job cannot be newly flagged (400).
- Priority One never changes `due_on`, the wait start, owner or late status. One helper, `rules/workitems.py:priority_first`, puts flagged jobs first and keeps each list's own order inside a group (queue: longest wait; board: earliest due; both end in the job key). `oldest()` uses the wait order only, so a flagged recent job cannot be the reported oldest. Late counts still come from deadlines.
- Priority One follows the existing manager convention (`require_role("manager", "admin")`): admins can set and clear it exactly like managers (tested). Engineers and permitting members see it but a POST returns 403. The state is re-read inside the lock, so a repeated click or a concurrent edit appends nothing.
- `priority` (only | hide) joined the shared list filters (`QueueFilters`), so the list, `/api/queue`, saved views, `export/queue.csv` and the Light Plan update CSV scope all accept it; the board has `priority` / `priority_only`.
- The Late tag is now an amber clock (`--hold` tokens, already contrast-tested) so it reads differently from the red flag of Priority One; a job can show both.
- 2026-12-15 (task 04): The review pane is progressive enhancement over one set of Jinja partials (`_review_summary`, `_stage_actions`, `_job_history`, `_review_done`). `GET /items/<job>?pane=1` returns the partial with the same access checks as the job page (403 for a market the person cannot see, 404 for an unknown job, no redirect); `app.js` loads it beside the list at 1024 px and wider and pushes the job's real URL. Below that, and with scripts off, a row link is the full job page with Back to results.
- 2026-12-15 (task 04): "Review next" is decided on the server before the handoff moves the job out of the filtered list (`list_steps`) and carried in the redirect as `done=<action>&after=<job>`. A stale or invalid save returns before that point, so it never advances. The query values only choose a link; the target job page does its own access check. The back link still goes through `back_link`, so the open-redirect list is unchanged.
- 2026-12-15 (task 04): Row density is a `lpf_density` cookie (set by `POST /preferences/density`, or by `app.js` to skip the reload) that the server reads to render `class="compact-rows"`. It replaces the earlier localStorage-only toggle. No database change.
- 2026-12-15 (task 04): Only Reopen sits behind More actions, and only when another action is available; approval and redline stay in view. Priority One is read from `work_item.priority_one` defensively (task 02 adds it); the list does not sort on it here. The file revision line is a placeholder until task 06.
- 2026-12-15 (task 04): The default back label is now "results" (was "the list") so the link reads "Back to results"; a list back link also carries `#row-<objectid>` so the browser returns to the same row.
- 2026-12-15 (task 03): `/board` now defaults to the workload comparison (one row per engineer, then Unassigned); the column board is `/board?view=columns`. No path was renamed. Old query strings (`court`, `market`, `late`, `priority`) still work and now filter the comparison. Selection is `engineer=<id|unassigned|all>&metric=<open|review|priority|late|waiting>`, server-rendered in place under the roster, so it works without scripts.
- 2026-12-15 (task 03): One helper set in `web/queries.py` (`board_pool`, `board_owner`, `_METRIC_TESTS`, `board_jobs`) decides the open jobs, the primary owner (`(assignees or watchers)[0]`, else Unassigned) and each category. The roster counts, the drill-down list, CSV, workbook, columns view and API all call it, so they cannot drift. The broader queue (`/?engineer=`, which matches every watcher) is unchanged. "Needs review" means held by the engineer; "Waiting" means vendor, permitting or authority; categories overlap and only Open is a total.
- 2026-12-15 (task 03): Downloads reuse `/board?...&format=csv|xlsx` and hold every matching job, not the page on screen (50 per page). CSV is Light Plan format; the workbook adds owner, late and Priority One details and a Scope sheet.
- 2026-12-15 (task 03): Assign or Transfer is two no-script steps (choose proposed owner, then review current and proposed owner and give a reason). `POST /board/assign` calls the existing per-job `assign` function (reason rule, role check, CSRF) and only adds the way back to the same filtered board; an invalid or off-site `back` falls back to `/board`. Multi-job transfer stays with task 11.
- 2026-12-15 (task 03): Team menu group (Overview, Workload, To-do, Completed Work) replaces the Team/Board links and the in-page Team tabs, so no link appears in two menus. `/board` is a safe back-link path; the item page steps previous/next through the board list.
- 2026-12-15 (task 05): Migration `0007_intake` adds `effective_at`, `reference`, `via` and `request_id` to `decisions` and two append-only tables, `deliveries` (every hand-entered receipt, including a same-revision repeat, with both the arrival time and the time it was entered) and `intake_cases` (a delivery whose job ID matched nothing). The new decision fields join the hash only when set, so every older decision keeps its hash (tested against a pre-0007 database).
- 2026-12-15 (task 05): A decision dates the job by `Decision.effective_day` (the arrival day when given, otherwise the day it was entered). `apply_decision`, so the overlay and replay after a restart, and the non-owned Light Plan update file all use it; a Friday receipt entered on Monday is due from Friday. `decided_at` still orders history and the chain. The decision preview and the redline due date keep using today because they describe a decision made now.
- 2026-12-15 (task 05): Record delivery reuses `SUBMIT_DRAWINGS` and the decision engine. It is offered from Engineering in Progress, Engineering Redline and Engineering Received (so a genuinely new revision restarts the review once). A repeat of the revision that started the current period (compared ignoring case, spaces and punctuation) while the job is already under review appends a `deliveries` row with `outcome=duplicate` and no decision, so the clock keeps running. The check, the conflict check and the append share one transaction under the decision lock, so two simultaneous submissions produce one review period and one 409.
- 2026-12-15 (task 05): Who may record. The responsible engineer is the first of `assignees or watchers` (the manager's job override, otherwise the market's primary engineer), not any engineer in the market and not cover unless cover is the market's only engineer. Managers and admins always can; vendors and permitting keep their existing routes. `config/rules.yaml` `intake:` switches engineer deliveries and engineer permit events on or off and sets the old-receipt threshold. A person who is not the party the event belongs to is stored with `via=outside_event`; the history says "Recorded by the engineer for an outside event. Responsible: <party>". `/decide` refuses the record actions for anyone who is not manager/admin or that party, so it is not a way round the forms. Capability is checked (403) before job state (409), except that held and cancelled jobs get their plain message first.
- 2026-12-15 (task 05): A receipt is only refused when it is in the future (a minute of slack for the form's minute precision) or implausible (before 2000, unparseable). Older than `flag_receipt_older_than_days`, before the current review period, or with no reviewer are recorded and flagged; the To-do page lists them under "Deliveries to check" until the job moves on. A permit event takes a date, not a time: today counts from now, an earlier day from noon Eastern. Permit events need a reference.
- 2026-12-15 (task 05): An unknown or ambiguous job ID is kept in `intake_cases` and listed on the manager To-do page and in its count. Task 10 adds the matching UI and a resolution record (cases have none yet, so they stay listed). Form request IDs are generated per render, unique in the database, and a repeat returns the first result.
- 2026-12-15: Preserve the original route-color columns in new imports by keeping internal blanks in the stored list. Older compact lists still load. Recovering positions from those rows requires the original export because the previous importer discarded the gaps.
- 2026-12-15: The 600-job simulated seed includes 24 duplicate job ID groups, blank permit numbers and multiline review notes. Resuming a hosted seed load skips daily export filenames already loaded even if a generator update changes their contents.
- 2026-12-15 (task 06): Attachments use a `FileStore` interface (`put/get/delete` by opaque storage ID) in `cadence/files/`, a private local implementation under `CADENCE_FILES_DIR` (default `data/files`, git-ignored, outside the static dir), and an in-memory fake for tests. IT's internal storage or SharePoint is a new implementation returned from `make_file_store`. Type, size and count limits are settings (`file_types`, `max_file_mb`, `max_files_per_save`), not `config/`, because they are technical limits and not a team rule; types are PDF, PNG and JPG, checked by content signature. File names are shown after sanitising and never used as paths; the stored extension follows the real content.
- 2026-12-15 (task 06): `job_files` and `job_file_removals` (migration `0008_markups`) are append-only. A file row carries job key, decision (send-back) or delivery (incoming print), the revision (the print's reference) and review round (count of review-starting deliveries, 1 before any), direction, SHA-256 and a `sent_label` (`recorded` or `emailed`) that keeps what LP Flow recorded apart from what the engineer says was also emailed. A later file with the same name is another row. Marking a file as a mistake appends a removal event; bytes stay and remain downloadable, shown struck through.
- 2026-12-15 (task 06): Staging order is validate all files, store bytes, then write the decision (or delivery) and its file rows in one transaction. Whatever happens, bytes that no row points at are deleted afterwards (also after a repeated request). The send-back form now carries a `request_id`; a repeat of a saved one redirects as done and adds nothing. A failed save re-renders the form with the reason and details kept and a "Reselect files" notice, because browsers cannot keep a file selection. Attachments are optional until the team decides otherwise. Files are accepted on send-back and on delivery forms only, in separate handlers from the Admin import.
- 2026-12-15 (task 06): The hosted demo (`auth_mode=demo`) accepts no uploads. The forms offer two built-in synthetic sample PDFs (same name, different bytes) whose storage IDs (`sample-a-<token>`) are answered from code, so nothing arbitrary is persisted and no writable disk is needed. The Admin one-time practice import lock is untouched.

## Task 07: construction and post-issuance rework

* 2026-12-15: Construction is an LP Flow record (append-only `construction_events`), not a Light Plan status. Light Plan keeps saying Permit Issued; the construction state, whose move it is, and the route stop come from the record and overlay the work item (`workflow/construction.py`, `finish()`). No new Light Plan permit or engineering status was invented.
* 2026-12-15: Only an explicit construction event gives an issued job a construction state. Migration `0009_construction` adds the table and nothing else, so every older issued or completed job keeps its Light Plan reading. (Task 06 adds `0008_markups` in parallel; the merge re-points this migration's `down_revision`.)
* 2026-12-15: The route has a seventh stop, Construction, between Permit issued and GDBs and as-builts. Only a job with an open construction record reaches it; the generated table in `docs/STAGES.md` (section 3b) lists the construction states.
* 2026-12-15: Field change routing is config (`construction.reasons[].route` in `rules.yaml`): `resume`, `refile` or `ask`. A category that is not `ask` offers only its route; `ask` makes the engineer choose and the choice is recorded. Supplement defaults to refile, addendum to resume, redesign and other to ask.
* 2026-12-15: Refiling a supplement does not touch Light Plan's permit status or the decision log, so the original issuance and permit history are preserved. The supplement's own submission, issue and rejection are construction events with a reference, recorded by the engineer on the authority's behalf (`via=outside_event`). A rejected supplement returns to engineering review (config `supplement_rejected_goes_to`).
* 2026-12-15: Closeout is never automatic. It needs the explicit action and, by default (`closeout_evidence: receipt_in_cycle`), an as-built receipt entered after the cycle began and dated on or after the day it happened. An older receipt therefore cannot close a new cycle, even if re-entered with its old date.
* 2026-12-15: A construction record pauses (kept, shown as paused, nothing recordable) while Light Plan shows the job as anything but Engineering Approved with Permit Issued: held, cancelled or reopened through the existing re-engineering flow. The existing Reopen action is unchanged and remains the way to send an issued job back to the vendor.
* 2026-12-15: Open construction work always has an engineer: the cycle's owner if still eligible, else the market's engineers. With nobody, the item stays in the engineer court with no assignee, which the existing rule puts on the manager's To-do.
* 2026-12-15: The "associated files" of a field change are a free reference string for now (`reference`). Task 06's attachments should link to a construction event id; the column and the event id are the hook.

* 2026-12-15: Changes (task 09) read `view.items` (the Light Plan export, the opening row in initial mode) and replay each recorded decision, vendor change and construction event on it in the order entered. "Previous" is the value just before the latest change to that field, so a status that returned to its opening value shows the same text in both columns. "Current" is always `view.effective`. No migration and no writes: every Changes page and download is a read.
* 2026-12-15: The Light Plan CSV and JSON stay exactly the 46 source columns (a test pins the list). LP Flow-only details (opening/previous/current, actor, event and entry time, next owner, review totals, absolute job links) exist only in the Excel workbook (`/manager/changes?format=xlsx`, or a job's `?report=changes&format=xlsx`). The manager selection is jobs with a recorded decision inside the filters; the totals reuse the Completed Work counting (approvals and send-backs, distinct jobs by object ID).
* 2026-12-15: Event time in Changes is the effective time (`effective_at`, else the entered time); the entered time is a separate column. New review notes are shown in Activity beside the imported notes and never written into `engineering_notes` or `redline_summary`.

## Tasks 08 and 10–15: pilot operations and reporting

* 2026-12-15: The initial-import recap uses an Eastern weekday cutoff, default 16:00. It selects by recorded time and shows actual receipt time. Completed work can appear when the responsible engineer recorded an event and can still open the job. Disabled mail leaves no successful delivery claim.
* 2026-12-15: `0010_management` adds an append-only management ledger. Intake dispositions, batch transfers, manual verification, corrections, follow-ups and pilot-created jobs each keep independent history. The normal import lock stays in force. Managers can match an unmatched receipt to an exact object. Job creation from an intake case is limited to synthetic pilot contexts.
* 2026-12-15: A batch transfer validates the exact selection again in the same transaction as the writes. A stale row rejects the entire batch. Coverage remains a market membership and job overrides remain separate. Existing deadlines and reviewer attribution carry over.
* 2026-12-15: A workflow deadline, an outside promise and a reminder are separate dates. Revision-specific follow-ups resolve on the matching receipt, with prior missed promises retained. A permit rejection opens a corrective follow-up.
* 2026-12-15: Light Plan verification records a human report for the exact source row and opening import. A newer version stays outstanding. Safe compensation excludes a corrected decision from effective state and review counts while keeping its original hash. A dependent correction requires manager review and a recorded resolution.
* 2026-12-15: The initial-import performance path reconstructs local review and backlog activity. Review counts follow the recorded reviewer and backlog follows the owner at the time. Unknown receipt timing is counted separately. Recurring mode keeps its historical import calculations.
* 2026-12-15: The SSO entry point takes a deployment-supplied provider and resolves its verified identity through the configured role directory. There is no shipped company provider. The synthetic pilot is the acceptance environment until IT supplies identity, hosting, mail and storage.
* 2026-12-17: Business-day clocks (engineer review, redline return, every rule with `age_unit: business_days`, and the construction review states) are due at the end of the business day, 17:00 America/New_York (`business_day_ends` in `rules.yaml`, validated as "HH:MM", identical in `config/`, `seed/config/` and `pilot/config/`). Due = `add_business_days(start date, threshold)` at that time; the receipt's time of day does not matter (Mon 12:00 and Mon 18:30 are both due Wed 17:00; Fri 12:00 is due Tue 17:00). A start that is not a business day (Saturday, Sunday, a listed holiday) rolls forward to the next business day before counting, so weekend receipts and early-Monday receipts are all due Wednesday 17:00 (Friday evening stays Fri to Tue 17:00); ages roll the same way, so a weekend receipt has waited 0 business days on Monday (user decision, 2026-12-17; supersedes Saturday to Tuesday). A job is late once now is at or after the due time (Wed 16:59 not late, 17:00 late), from the injected Clock; calendar-day clocks, vendor forecasts and the construction calendar states keep date-based lateness. `WorkItem.due_at` carries the moment, `due_on` stays the date for sorting and exports. A send-back's stored `redline_due_on` stays a date; its due time and lateness are derived from it with the same end-of-day time. Light Plan 46-column exports are unchanged.
* 2026-12-17: Permit events recorded outside LP Flow may be entered by any engineer who can see the job and by the job's own vendor (config `intake.permit_events_recorded_by`, replacing `engineer_records_permit_events`), plus managers, admins and permitting as before. Server checks are on the form and the POST; history still records the recorder and `via=outside_event`. Deliveries keep the responsible-engineer rule.
* 2026-12-17: Written markup notes (pages and comments, for a send-back with no marked-up PDF or beside one) are stored in the send-back decision's existing `reference` column, so they are part of the hashed append-only record and need no migration. They show as "Markup notes" in job history, under their review round in Files, in the review summary while that send-back is the latest decision, and in the changes workbook Activity sheet. They are not mapped to Light Plan's `redline_summary` or the update file: the 46-column export stays as it was. Neither files nor notes are required; the reason still is.
* 2026-12-17: Superseded is a verification state of an older confirmation: when the newest ledger entry for a job is a confirmation for a version that is no longer current, /reconciliation marks the job Superseded (filter, count, workbook "Verification states" sheet) while its current version stays Awaiting manual entry. Revoked or review-requested confirmations are not Superseded. The audit history workbook (`/reconciliation?format=xlsx&report=audit`, same filters and access as the page) has one row per decision per changed Light Plan field, verification entry and correction, with prior and new values, reason and version; it is GET-only and carries no file paths.
* 2026-12-17: An engineer who can see a job can "Flag an issue for my manager" (job page and review pane). It is a follow-up of kind `flag` (existing follow-up records, so append-only and versioned) owned by the manager the engineer picks (any manager or admin; there is no per-market manager yet), with a category from `config/reasons.yaml` (`flag`, plus Other), detail and an optional next-check date. It shows in the manager To-do ("Issues flagged by engineers", counted as actionable) and on `/follow-ups`, and a manager resolves it there. It writes no decision and changes no Light Plan status; re-engineering reopen and vendor-return follow-ups are separate. Vendors, permitting and engineers without access get 403; the generic `/follow-ups` create refuses kind `flag`.
- 2026-12-17: Users may have an optional `title` (e.g. Director); the sign-in page and header show it, else the highest role (admin, manager, engineer, permitting, vendor).

- 2026-12-17: The Workload page opens on a board of engineer lanes ("Reviewing now" cards, "Waiting on others" folded). Lane counts come from `workload()` so they match the Comparison table, API and downloads. `?view=comparison` is the table; `?view=columns` is the old name and now shows the board; choosing a count opens the table with that drill-down list. Cards open the job page with `?from=` back to the board (the review pane belongs to the queue's split layout). On a phone one lane shows at a time, chosen with an Engineer picker (`?lane=`).
- 2026-12-17: Board v2. A lane card carries its own transfer form (person, reason, Transfer) that posts to `/board/assign` with `inline=1` and returns to the same board URL plus a `#lane-N` anchor; errors and confirmations are one-shot lines in the signed session (`board_flash`) shown at the top of the board, so no new tables or query-string text. Priority One from a card or the job page also returns to the board with a banner. Drag and drop only opens that same form with the engineer chosen (reason and confirm still required). The late chip splits into "reviewing" and "waiting" using counts computed from the lane's own lists; if they ever disagree with the lane's late count the chip falls back to "(incl. waiting on others)". No gradients in CSS (a test forbids them), so the scroll-edge hint is a thin faded bar plus a text hint.

- 2026-12-17: One meaning of "Late" per engineer: every open job of theirs past due (the board's number), split into "reviewing" (with them) and "waiting on others". The Overview table, Team performance, board lanes and API all read `workload()`; `EngineerRow.late_reviewing/late_waiting` and the workload row carry the split.
- 2026-12-17: Which notes go to the manager's To-do is config: `needs_manager` in `config/reasons.yaml` lists the `on_list` reasons (default "Needs a manager's decision"). The To-do's "Waiting on you" section also holds flagged issues, and both count in the To-do badge.
- 2026-12-17: Work items carry `latest_note_reason` (reason picked on the latest note) and `waited_business_days` (business days since the current wait started, weekend start counts from Monday) for the board.
- 2026-12-17: A database whose migration record is behind the newest revision is reported at startup and, on a database error, answered with a 503 "run `cadence db upgrade`" page instead of the generic error. A database with no migration record is never reported behind.
- 2026-12-17: The job page shows the plain sentence for why a job is where it is; the rule code is a tooltip (and small text for admins). The API `why` keeps the code.
* 2026-12-17: Demo rehearsal fixes. The recap opens on the window that is open now ("So far today (until 4 PM)") and managers and admins get a team summary or any one engineer's recap, while engineers see only their own. The route's Construction stop is done only once the construction record is closed out ("upcoming" before it starts, "current" while open; a complete job with no record at all shows it done); `route_for` takes the construction state. A permitting person who cannot update a job is told who records permit events for now, from `intake.permit_events_recorded_by`. A small `pluralise` helper (`count_of` filter) replaces hand-written plurals. The verification page uses plain field names, keeps its action bar at the bottom of the list and confirms what was saved. Weekly review rows say "Later: permit rejected" for an approval whose permit was rejected afterwards; "Unclassified" is only for a send-back with no reason category; follow-ups on done or cancelled jobs are hidden.
* 2026-12-17: `refile_permit` ("Refile the permit (fixed in house)") is a hashed, append-only engineer decision offered after an authority rejection while `intake.allow_inhouse_refile` is true (all three config dirs). It needs a correction note and returns the permit status to Not Started (ready to submit again), exactly like a re-approval does, without a send-back, new revision or second review. The permit submission after it is recorded as usual with a new reference. It does not close the "Respond to permit rejection" follow-up; that stays a manual resolve.
* 2026-12-18: The "Respond to permit rejection" follow-up now closes automatically (user decision). A refile, or an approve decision after a send-back and resubmission, appends an explicit "resolve" follow-up event in the same transaction as the decision (actor = the deciding engineer; note "Refiled in house: <correction note>" or a re-approval line), so it leaves To-do, follow-ups and the weekly "Assigned actions" while history keeps both the obligation and its resolution. Retries append nothing (the decision request id guards it; the event has its own request id).
* 2026-12-18: The route display reads in order after Permit issued: Construction is the current stop ("Ready to start" with no construction record, "In construction" while open), GDBs and as-builts is upcoming until construction closes out, and shows done when as-builts were already received in the open cycle. Only `route_for` changed; `stage_for` and the work item stop (and docs/STAGES.md) are unchanged, so rules and court checks are unaffected. The old test that expected GDBs as the current stop right after issue was updated.
* 2026-12-18: "Record as-builts / GDBs received" has its own form (`_asbuilts.html`): what arrived (config `intake.as_builts_contents`, default As-builts / GDB / As-builts and GDB; required), received date-time (Eastern, default now), from (vendor, defaults to the job vendor), optional reference, optional note, optional files. It still posts to `/items/<job>/delivery` with action `receive_as_builts` and stores the same delivery (kind `as_builts`), so the closeout check is unchanged and no migration is needed; what arrived is kept as a "Contents: X." prefix of the delivery note (helpers in `workflow/model.py`), the reference defaults to it, and history reads "GDB received" or "As-builts received". The button sits in the construction panel beside "Waiting for as-builts" and in the outside-events group (ids differ per slot).
* 2026-12-18: GDBs due from the vendor 7 days after permit approval (user rule, so construction can use them too). `gdb:` in rules.yaml (all three config dirs; `enabled`, `due_after_permit_approval: 7`, `unit: calendar_days` by default, `owner: vendor`, `receipt_contents: [GDB, As-builts and GDB]`, optional `start_from`) is validated by `GdbRules`. `workflow/gdb.py` derives a clock per job into `DataView.gdb`: approval day = earliest of an LP Flow `approve_permit` effective day, the day an export first showed Permit Approved (events), or first seen in Permit Approved; due at `business_day_ends` (5 PM Eastern) N days later; late from then until an as-builts receipt whose contents are in `receipt_contents` is recorded ("As-builts" alone does not clear it; a receipt tied to a voided decision does not count). No approval date known (first seen already issued) means no clock; cancelled, held, done and non-approved jobs have none. It is a parallel obligation: court, owner, route and late status of the main item are untouched; the work item only carries `gdb_due_at`, `gdb_late`, `gdb_received_on`. Shown on the job page and review pane, the vendor's list ("Send GDBs"), the To-do ("GDBs late from vendors", counted as actionable), the board (a `gdb` workload metric and lane chip "GDBs late N", from the same `_METRIC_TESTS`), the recap and the vendor KPI table ("GDBs on time", jobs still open). The as-builts form is open on a Permit Approved job while a GDB is owed (vendor, responsible engineer, managers); such a receipt before issuance changes nothing in the effective item (it must not restart the awaiting-issue clock or pre-complete the job). The cached view is now also keyed on whether the business day has ended, so a clock that turns late at 5 PM is not hidden by a view built earlier that day. Not done: a late GDB as a follow-up, and the weekly/xlsx vendor export column.
* 2026-12-18: The Light Plan layout is one definition in config: `config/lightplan.yaml` (identical copies in `seed/config` and `pilot/config`, checked by a test), an ordered list of `{key, label, type}` for the 45 columns Light Plan now exports, plus `engineer_column` (default `osp_engineer`) and `csv_header` (`key` or `label`, default `key`: what a CSV export's first row holds). It is validated by `rules/lightplan.py` and loaded through `ConfigProvider` (`AppConfig.layout`); a config folder without the file uses a built-in copy (`DEFAULT_LAYOUT`, kept equal to the file by a test). `SOURCE_COLUMNS` and every 46-column assumption are gone: ingest, `normalize`, `to_light_plan_row`, the CSV and JSON exports, profile and the generators read the layout. Compared with the 46-column file: new `OSP Engineer`; `customer_ntp` and `as_builts_recieved` removed (still read from an older file, never required, never written; `Permitting Agency` is `municipality`, `First Market` is `market`).
* 2026-12-18: Import matches a heading to a column by its key or its Light Plan label, ignoring case, spaces and punctuation ("Width (in)" is `width`, as is `width_in`), for JSON, CSV and XLSX. Headings that match nothing are reported (the import message names them, the profile lists them), never fatal and not an exception code; a missing optional column is fine. Required stays objectid, permitname, status, permitstatus, market. The correct spelling `as_builts_received` is accepted as the retired `as_builts_recieved`.
* 2026-12-18: Who an engineer-court job belongs to: a manager's per-job choice, then the job's OSP Engineer, then the market's engineers (the old rule). The OSP Engineer is matched to a person by exact email (the user id), then full name ignoring case and spacing, then "Last, First"; a name two people share matches nobody. If it is set but matches nobody, or someone without the engineer role, the new exception `UNKNOWN_OSP_ENGINEER` is raised and the market rule applies. A blank column raises nothing. The result is a single `WorkItem.assignees` (the named engineer only, not the whole market), so the To-do, board, workload, queues, digests and access checks all agree; `assignment_source` (`manager`, `lightplan`, `market`) feeds the "Who has it" card. Coverage and backup rules still apply on top. Construction owner defaults to the OSP engineer ahead of the market. The people come from `cfg.users` (the `UserDirectory`), so a database-backed directory plugs in underneath.
* 2026-12-18: Snapshot records gain `osp_engineer` (`Text`, migration `0011_lightplan_layout`); `customer_ntp` and `as_builts_received` stay as nullable columns so old data keeps its values. Differences are not tracked for it yet (it is not in the differ's tracked fields).
* 2026-12-18: With no as-builts column, a job's as-builts/GDB knowledge comes only from LP Flow receipts (the as-builts form). Nothing needed changing in route, completion or closeout: they already read the receipt, and a receipt sets `as_builts_received` on the effective item. Consequences: a Permit Issued job in a new export is "GDBs and as-builts outstanding" (R13A) until someone records the receipt; the as-builts date is no longer in the Light Plan file, the Changes report or the update file (`set_as_builts_received` is gone from the update CSV); the weekly "who holds it" trend, which counts snapshots, shows issued jobs with the vendor until a receipt exists in the data it reads. An older file that still has the date completes the job as before.
* 2026-12-18: Synthetic data now follows the 45-column layout with an invented `osp_engineer`: mostly the market's engineer, some another engineer, some blank, one planted stranger ("Nobody Listed"; the demo scenarios and seed do the same). `make(..., osp=False)` leaves the column blank (except the planted rows) so the committed `tests/fixtures/small_export.json` and the shared test fixtures keep their market-only assignment; its other values are unchanged from before.
* 2026-12-18: Real Light Plan data is authorized, in the hosted database and local private databases only. `CADENCE_DATA_MODE=real` (default `synthetic`) is read in `settings.py`; in real mode nothing is ever seeded (`prepare_hosted_seed` and `seed_demo_state` raise), `hosted_seed_demo` is false (so config stays `config/` and imports are `initial`), the demo scenarios, practice import, sample files and the `/demo-scenarios` page are hidden (`settings.demo_workspace` replaces `auth_mode == "demo"` for those), `cadence seed records` is refused, the header shows "Live data", and startup refuses an in-memory SQLite database. The shared demo password gate stays. AGENTS.md rules 2 and 3 were amended on purpose and dated.
* 2026-12-18: People live in the database as versions: table `people` (append-only, triggers, newest row per email; deactivating is a new row with `active` false). Markets and market membership were NOT duplicated: people CSV links go through the existing `market_changes` (the Markets page). While `people` has any row it replaces users.yaml and markets.yaml completely (`ConfigProvider(people=DbPeople)`, cache key includes the table's count and max id); otherwise the files are used so tests and the synthetic demo are unchanged. Every write refuses to leave no active admin. The people CSV is all-or-nothing: any row error blocks the confirm (nothing silently dropped), the confirm re-reads the same text and refuses if the preview digest changed. Names and emails are never logged; logs carry counts and masked actors only. Before the opening import the view now carries the Markets page state (`DataView` for no import reads `market_changes`), so people and markets can be set up first.
* 2026-12-18: Back up and clear copies every application table inside the same database (Postgres schema `backup_<YYYYMMDD_HHMM>` with `CREATE TABLE AS`, SQLite file `data/backups/<name>.db` through the sqlite backup API) and records it in `data_backups`, which is never cleared. Clearing is `TRUNCATE ... RESTART IDENTITY CASCADE` after `DISABLE TRIGGER USER` per append-only table (the append-only statement trigger also blocks TRUNCATE; verified on Postgres 16), or DELETE with the append-only triggers dropped and recreated inside one transaction on SQLite. `alembic_version` stays. Restore refuses a backup from another schema revision, first saves the current data as a `pre-restore` backup when it is not empty, and resets id sequences. Typed words `CLEAR` / `RESTORE`; admin only; hidden in the synthetic demo workspace. Not covered: attached job files on disk (only their rows).
