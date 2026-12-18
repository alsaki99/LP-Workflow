# Runbook

How to set LP Flow up, feed it real exports, check its numbers and run it day to day.

## 1. Before real users: the sign-in caveat

LP Flow has **no company sign-in yet**. Local development uses a no-password page where anyone picks
a user from `config/users.yaml`; company single sign-on is still a later `AuthProvider`. A separate hosted
director demo is available only with synthetic data:

* `CADENCE_ENV=production` refuses the local `dev` login. Hosted demo mode is a separate opt-in that
  requires an in-memory SQLite database, disabled email, a long secret and an HTTPS base URL.
* The shared demo login opens the Admin, Engineer, Manager, Permitting, and Vendor personas. Admin can
  practice the opening import with a supplied sample file. The first success locks the exercise in that browser. Demo data is temporary, and actions never reach Light Plan.
* Never load real exports or share this public demo link for real work. Use an approved identity provider
  and persistent data store before a company deployment.

* **Decisions name whoever is signed in.** The shared demo login identifies a sample persona. Treat demo decisions as a trial until individual company sign-in is available.

Treat the director preview as a synthetic demonstration, and the rest of the app as a local tool until SSO
exists. IT will also need to approve anything that stores or serves real Light Plan data.

## 2. Setup

Use **Python 3.12**. On 3.13 the dependencies install but the pinned SQLAlchemy (2.0.23) fails at import.

```bash
make install                 # installs pinned dependencies and the cadence command
cp .env.example .env         # then set CADENCE_SECRET_KEY to a long random string
cadence config check         # prints OK, or every problem it finds
make db                      # create or upgrade the database (cadence db upgrade)
```

Try it with synthetic data first:

```bash
make demo                    # builds two synthetic days, imports them, prints next steps
make run                     # http://127.0.0.1:8000 (sign in as Admin One to see everything)
```

`scripts/demo.sh` leaves day three unimported so you can upload it on the **Imports** page and watch
the queues change. Demo data is synthetic and uses fake market codes (`MKTA1`...), vendors and people.
`make run` reads `CADENCE_DATABASE_URL` from `.env` or the environment, so for the demo database run
`CADENCE_DATABASE_URL=sqlite:///data/demo.db make run`.

## 3. Fill in your configuration

Everything the team has not decided yet lives in `config/`, never in code. After any edit run
`cadence config check`; the running app reloads the files on its own.

| File | What to put in it |
|---|---|
| `markets.yaml` | Real market codes, region (East or West), engineers (first is primary) and `permitting:` members. **Only the starting point:** the first change on the Markets page copies it in, and from then on people are linked to markets on that page. |
| `users.yaml` | Real people and roles: `engineer`, `manager`, `permitting`, `admin`. The `id` is the email address used by the digest. |
| `rules.yaml` | Whose move each status combination is. **Provisional.** Rules are checked top to bottom; the first match wins. Change `court`, `action`, `age_basis` and `stale_days` freely. |
| `lesson_tags.yaml` | The reason tags managers can put on permit rejections. |
| `kpis.yaml` | Targets for the Team performance page: `review_days` and `return_days` (2 business days each), `weeks` of trends, and the `periods` offered. Optional file. |
| `reasons.yaml` | Built-in reasons for notes (`on_list`), `approve`, `send_back` and `reopen`. Every form also offers "Other" for the person's own words; the Coverage page lists the custom reasons typed in the last 90 days so common ones can be added. Optional file. |

Courts: `engineer`, `vendor`, `permitting`, `authority`, `on_hold`, `done`, `excluded`, `needs_look`.
Age bases: `field:<date field>`, `first_seen_in_state` or `none`. `age_unit` can be `business_days`
(add a `holidays` list). If the export turns out to be recent edits only, set
`emit_removed_events: false`.

The shipped files are placeholders (`@example.com`). Do not commit real names to a shared repository.

### Settings reference

Every setting is an environment variable (or a line in `.env`) with the `CADENCE_` prefix, read only by
`cadence/settings.py`. `.env.example` lists them all.

| Variable | Default | What it does |
|---|---|---|
| `ENV` | `dev` | `dev`, `test` or `production`. Production refuses `AUTH_MODE=dev` |
| `SECRET_KEY` | none | Signs sessions and form tokens. Required outside `test`; 16 or more characters in production. All workers must share it |
| `DATABASE_URL` | `sqlite:///data/cadence.db` | SQLite file or `postgresql+psycopg://...` (section 11) |
| `CONFIG_DIR`, `DATA_DIR`, `OUTBOX_DIR` | `config`, `data`, `outbox` | Where config files, imports (`data/incoming/`) and digest files live |
| `AUTH_MODE` | `dev` | `dev` login, `demo` for the synthetic hosted preview, `none` for tests, `sso` for an explicitly supplied company provider |
| `BASE_URL` | `http://localhost:8000` | Used for links in digests. An `https://` value also marks session cookies secure |
| `AI_ANALYSIS_URL` | empty | Optional HTTPS URL for the separate AI Analysis app |
| `STALE_DATA_HOURS` | `30` | Age of the latest import after which every page and digest warns |
| `EMAIL_BACKEND` | `file` | `file`, `smtp` or `disabled` |
| `EMAIL_FROM`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_STARTTLS` | `cadence@example.com`, empty, `587`, empty, empty, `true` | SMTP relay details (only with `EMAIL_BACKEND=smtp`) |
| `DIGEST_MAX_ITEMS` | `25` | Items listed per digest |
| `DIGEST_CUTOFF_HOUR` | `16` | Eastern cutoff hour for the initial-import weekday recap |
| `TIMEZONE` | `America/New_York` | Business time zone for "today" and ages |
| `FEATURE_LESSONS` | `true` | Turns lesson capture and the Lessons page on or off |
| `MAX_UPLOAD_MB` | `20` | Largest file the Imports page accepts |
| `SESSION_HOURS` | `12` | Idle time before signing in again (section 11) |

## 4. Opening the workflow from Light Plan

Use the approved Light Plan export for the opening queue. Keep it in approved storage outside the repository and AI tools. On the workflow host, run:

```bash
cadence import "path/to/engineering_editor-MM-DD-YYYY_HH_MM_SS.json"
```

* Initial intake closes after the first successful import. Failed imports are recorded and may be corrected and retried.
* `.csv` and `.xlsx` files with the same column names work too.
* Or sign in as an admin and use the **Imports** page (up to 20 MB).
* After opening the queue, record job progress in LP Flow. **Download Light Plan CSV** exports the selected job records with the same columns and dates as the engineering-editor JSON, including the source engineering notes and redline summaries. On Team, the download follows the selected market. The admin **Light Plan update file** exports changed jobs for manual entry. Summary and history downloads use Excel.

Historical exports can still be replayed against a separate test database with `CADENCE_IMPORT_MODE=recurring`. In that mode, load exports oldest first or use `cadence import-latest`.

## 5. Check the numbers before anyone sees a screen

This is the first go/no-go gate (handover Chunk 18):

```bash
cadence reconcile --out reconcile.csv
```

It prints counts by court, action, market and rule, exception counts, and the totals. Compare it with
the daily Engineering Export Report.

* The "totals reconcile" line means every kept record is in exactly one court.
* The `daily_report` section approximates the report's buckets (approved but permit not started,
  permit rejected, internal redline, forecast past due, GDB outstanding 60+ days, no engineer assigned,
  no in-progress date), split East and West by `region`. **These are my approximations** from export
  fields, not the report's actual logic, so expect differences on the first real run and tune
  `rules.yaml` or the report until they agree.
* Anything in `needs_look` or `exceptions` is a status or data problem to read, not to ignore.

## 6. Daily use

* **Engineers:** `/` shows "My actions" and "Waiting on others", oldest first. Click a job ID for the
  reason it is there, its dates and its history.
* **Managers:** `/manager` shows who has what and where work sits; `/exceptions` shows everything that
  could not be placed cleanly.
* **Everyone:** `/lessons` keeps rejection reasons. Managers can tag them (kept in LP Flow only).
* **Find a job:** the box at the top of every page (press `/`) searches every job you may see, including
  finished and on-hold ones, by ID (any case; dashes or spaces for dots), town, vendor or permit number.
  One match opens the job; several list them.
* **Filters by job ID part:** Project, Segment, Section and Permit letter filter any list (and its CSV and JSON).
  Case and leading zeros do not matter.
* **Waiting on others** says who holds each item: the vendor, the permit authority for the town, or permitting.
* **Ages and due times:** engineer items and vendor redlines count business days. The due time is 5 PM
  (`business_day_ends` in `config/rules.yaml`, New York time) on the 2nd business day after the start date,
  whatever the time of day it arrived: received Monday 12 PM, due Wednesday 5 PM; Friday 12 PM, due Tuesday
  5 PM; a weekend (or holiday) receipt counts from the next business day, so it is due Wednesday 5 PM. A job is **late from the
  due time**, not the day after (Wednesday 4:59 PM is not late, 5:00 PM is). Pages, emails and downloads show
  "Due Wed 17 Dec, 5 PM". Other waits count calendar days and are late the day after their due date. The page
  always says which.
* **Moving through a queue:** open a job from a list, then use Previous and Next (or `j` and `k`). Back returns
  to the same tab, filters and page.
* **Download CSV** on any list gives every row of the current filters, for a spreadsheet or a meeting.
* **A settings problem:** if someone breaks a file in `config/` while LP Flow is running, it keeps using the last
  working settings and admins see a red banner with the first problem. `/health` shows `"config_ok": false`.
  Fix the file; the banner clears on its own.
* **A banner means stale data.** If the latest export is more than `CADENCE_STALE_DATA_HOURS` old
  (default 30), every page and digest says so. Check Light Plan before acting.
* JSON for every list is at `/api/...` (docs at `/api/docs`). The API is read-only.

### Recording decisions and updates (the job page)

* **Approve / Send back with a redline** on a job in Engineering Received; **Reopen for re-engineering** on an
  approved job (and **Send back** when the permit was rejected). Engineers on the job's market (including
  covering engineers) and managers can decide. A reason is needed to send back or reopen: pick one from the
  list or choose Other and write it.
* A decision takes effect in LP Flow at once (the job moves to the next person) and is marked "Waiting for
  Light Plan". The next export that shows it confirms it. If an export shows something else, the job goes on the
  Exceptions page as `DECISION_NOT_IN_EXPORT`.
* **Decisions cannot be edited or deleted.** A mistake is corrected with a new decision. `cadence decisions
  verify` checks nothing was changed behind the app's back.
* **A redline is due back at 5 PM on the 2nd business day** after it is sent, and is late from then.
* **Vendor's forecast:** while the vendor holds a job, record the date the vendor gave. The job is late only
  after that date. Without one, the rule's usual limit applies.
* **Note why it is here:** a reason from the list or your own words. The latest note shows on the list.
* **Re-engineering** (`/reengineering`, in the menu): starts when someone reopens a job, or when an export clears
  a job's engineering approved date. Stages: Raised, Triaged, With the vendor, Engineering review, then
  Re-approved (automatic) or Closed (a manager, with a reason). Managers name an owner on the job page.
* **Coverage** (managers): add an engineer to a market, with optional first and last days, and end it when the
  person is back. Everyone on a market sees all of its jobs, in their list, digest and searches.

### For managers

* **Engineer board** (`/board`, "Board" in the menu): one column per engineer, side by side, with a card for each
  open job (with the engineer, the vendor, permitting or the permit authority), earliest due first. A column
  header shows the engineer's markets and a count by who holds the jobs, plus how many are late; each count opens
  that filtered list. A last "Unassigned" column appears when open jobs have no engineer. Filter by whose move,
  market, or late only. A card's due time is the day the wait started plus the late threshold (business days where
  the rule counts them, due at 5 PM); a vendor's forecast or a send-back's return date replaces it. The same numbers are at
  `/api/manager/board`.
* **Priority One**: a manager (or admin) can set or clear it from a board card or the job page, with an optional
  short reason. Flagged jobs are listed first in the list, the board and the API (inside the flag, the usual order
  stays: longest wait in lists, earliest due on the board). It changes no due date, wait, owner or late status, and
  "oldest wait" ignores it. It ends when the job completes, is cancelled or is reopened. Filter with
  `priority=only|hide` (`priority_only=true` on the board API); who set it and when is in the job's history.
* **To-do** (`/todo`, with a count in the menu): jobs nobody holds (assign them in place), markets in the export
  that nobody is linked to, decisions or vendor changes Light Plan disagrees with, re-engineering with no owner,
  late engineer jobs with no note, cover ending in the next 3 days, vendor changes waiting for Light Plan, and the
  reasons people typed themselves.
* **Markets** (`/markets`): link engineers (the first is primary; "Make primary" to change it) and permitting
  members (several allowed) to each market, add a new market, and add or end cover. Everyone linked to a market
  sees all its jobs. Permitting members see only their markets' permitting and authority jobs.
* **Reassign one job** from its page ("Who has it"): its engineer, its permitting member, or its vendor. A reason
  is needed unless nobody held the job. A vendor change goes into the Light Plan update file and shows "Waiting for
  Light Plan" until an export shows it.
* **More filters** on any list: permitting member, engineering and permit status, town, decided in LP Flow,
  re-engineering, waiting more than N days, received between two dates, and (managers) engineer and assignment.
  **Save view** keeps the current filters under a name, for you only.
* **Performance** (`/performance`): see "Team performance" below.

### Team performance: what each number means

Over the chosen period (7, 30, 90 or 365 days):

* **Decisions**: submissions approved or sent back, in LP Flow or seen in an export (Engineering Received to
  Approved or Redline). Each counts once. It belongs to whoever decided in LP Flow, otherwise to the job's
  engineer now.
* **Median days**: business days from received to the decision. **Within 2 days**: the share decided within the
  target (`kpis.yaml`).
* **Sent back**: send-backs as a share of decisions.
* **Permit rejected later**: of the engineer's approvals that have since had a permit decision (rejected, approved
  or issued), the share rejected. Read it with its "n of m": small numbers swing.
* **Reopened**: of the engineer's approvals, the share later reopened for re-engineering.
* **Open now / Late now**: their list today.
* **Vendors**: decisions on their submissions and the share sent back; median business days to return a redline
  (Redline to Received again) and the share returned within 2; how often a job moved on by the date the vendor gave.
* **Trends** (12 weeks): open jobs by whose move at the last export of each week, decisions per week, and the
  permit rejection rate per week (rejected out of permit decisions that week). Weeks before the first export say
  "No data".

The same numbers are at `/api/manager/performance?days=N`; the to-do is at `/api/manager/todo`.

### Applying decisions to Light Plan

Until the bot in `docs/LP_BOT.md` exists, a person applies decisions by hand:

```bash
cadence lp-updates --out lp-updates.csv     # or Download "Light Plan updates" at /admin/lp-updates.csv
```

Vendor changes made by managers are in the same file as `set_vendor` rows. Each row is one decision Light Plan
does not show yet, with the fields to set or clear and the status Light Plan
should still show (if it does not, do not apply it; ask the person who decided). Rows disappear once an export
shows the change.

## 7. Digests

```bash
cadence digest run --preview            # writes files to outbox/, records nothing, sends nothing
cadence digest run                      # one message per engineer, once per day
cadence digest run --force              # send again
cadence digest run --user someone@example.com --date 2026-11-24
```

* Default backend is `file`: messages are written to `outbox/YYYY-MM-DD/<email>.html` and `.eml`.
* `CADENCE_EMAIL_BACKEND=smtp` plus `CADENCE_SMTP_*` settings sends real email. It is off until you
  configure it. **Read a preview digest before turning on real email.**
* A second run for the same recipient and day does nothing. A failed send is not recorded, so a rerun
  retries it.
* The send time is decided by whatever schedules the command, not by the code (see section 9).

## 8. Backups and repairs

* The database is one file (`data/cadence.db`, or wherever `CADENCE_DATABASE_URL` points). Stop the app
  or use `sqlite3 data/cadence.db ".backup 'backup.db'"`, then copy the result. Keep the original
  export files too.
* **Back the database up daily.** Re-importing the exports rebuilds the snapshots and history, but **not** the
  decisions, forecasts, notes, coverage or re-engineering recorded in LP Flow. Those exist only in the
  database, and the decision log is the official engineering record.
* To rebuild snapshots from scratch: restore the latest backup; only if there is none, delete the database,
  `cadence db upgrade`, then import the files oldest first (the workflow records are then lost).
* After a restore, run `cadence decisions verify`.
* Config files are plain YAML; keep them in version control (without real names if the repo is shared).

## 9. Containers and schedules

```bash
cp .env.example .env              # set CADENCE_ENV=dev and a secret key (see section 1)
docker compose run --rm migrate   # create or upgrade the database; never runs automatically
docker compose up web             # the app, on 127.0.0.1:8000
docker compose run --rm importer  # imports new files from the data volume's incoming/ folder
docker compose run --rm digest    # the daily digest
```

Each job is a separate command that exits when it finishes; there is no scheduler inside the app.
Schedule them from outside:

```cron
# crontab: send a digest once the workflow is running
45 9 * * 1-5  cd /path/to/cadence && docker compose run --rm digest
```

On a company container host, use its scheduled-job feature to run `cadence digest run`. Decide the time with the team based on when people update the workflow.

`scripts/ci_docker.sh` builds the image and runs `config check` and the full test suite inside it.
**The real build has not been run** (no registry access where this was built). `make image-sim` rebuilds what the
image adds on top of its base (only the copied files, only `requirements.txt`, a non-root user, a read-only app
folder) and runs the app, an import and a digest; the CI `image` job does the real build.

## Persistent local pilot (initial import)

For a trial that keeps its history across restarts, use the invented pilot, not the replay demo:
`make pilot` (once, builds `data/pilot.db` in `CADENCE_IMPORT_MODE=initial`), `make pilot-run` (start and every
restart), `make pilot-fresh TARGET=data/pilot-2.db` (a brand new trial; the path must not exist). Nothing is
re-imported on restart. `make seed-demo` is the separate recurring replay with 30 days of history, and the hosted
21-job demo is unchanged. The cast and the exact commands are in the README section "The persistent local pilot".

## Job files (prints and markups)

An engineer can attach PDF, PNG or JPG files to a send-back (outgoing markups) and to a recorded delivery
(incoming prints). The database keeps only metadata (file name for display, size, type, SHA-256, who, when, the
review round and revision) and an opaque storage ID. The bytes live in a `FileStore`
(`cadence/files/store.py`). The default is a private folder, `CADENCE_FILES_DIR` (default `data/files`), outside the
web root and Git; back it up with the database, because a record without its bytes cannot be downloaded.
Limits: `CADENCE_MAX_FILE_MB` per file, `CADENCE_MAX_FILES_PER_SAVE`, and `CADENCE_FILE_TYPES` (pdf, png, jpg;
checked against the file's content, not its extension). Every download checks access to the job.

**IT integration point.** To keep files in approved internal storage or a SharePoint library, add a class that
implements `FileStore.put/get/delete` (the ID it returns is whatever it needs to find the object again, up to 64
characters) and return it from `make_file_store`. Nothing else changes. The app never logs file names or contents.
A file marked as a mistake stays in storage and in the record. The hosted demo accepts no uploads: it offers two
built-in synthetic sample PDFs instead.

## 10. Checks and tests

`make check` runs `ruff check`, `ruff format --check` and the whole test suite (1 to 2 minutes,
no network). The end-to-end test generates three synthetic days, imports them, evolves the data,
uploads through the UI and checks manager totals against the reconcile report.

## 11. Postgres, several workers, sessions and scale

**Postgres.** SQLite is the default and is fine for one team. To use Postgres 16 or later:

```bash
pip install -r requirements-postgres.txt
export CADENCE_DATABASE_URL=postgresql+psycopg://USER:PASSWORD@HOST/cadence
cadence db upgrade          # creates the tables; `alembic downgrade base` removes them
```

The whole test suite runs against Postgres with `CADENCE_TEST_POSTGRES_URL=postgresql+psycopg://USER:PW@HOST/postgres make test-postgres`
(each test gets its own throwaway database). Back up with `pg_dump`.

**Several workers and processes.** Safe. Imports are serialized by a database lock, so two admins uploading at
once, or a scheduled import overlapping an upload, load one file at a time in date order and the loser is told
"already imported" or "not newer". Digests claim each recipient and day before sending, so parallel runs send
each person once. Web workers share nothing but the database; each notices a new import on its next request.
Sessions are signed cookies, so any worker accepts them (all must share `CADENCE_SECRET_KEY`).

**Sessions.** `CADENCE_SESSION_HOURS` (default 12) is the idle time before signing in again; activity extends it.
A form submitted after the session ended returns you to the page you were on after signing in. A file you had
chosen must be chosen again.

**Scale.** About 160 MB per web process at 3,000 jobs and 850 MB at 50,000. Pages stay under a second warm at
50,000 jobs. Imports take a few seconds to about 13 seconds. The first request after a new import rebuilds the
in-memory view (it is built at startup and after an upload, so usually nobody waits). Measure your own data with
`make scale`. For everything as a file, use **Download CSV**; the JSON API accepts `limit` and `offset`.

**Print.** Lists print cleanly (chrome hidden, "data as of" line added). Colour bars do not print; the word
"Stale" does.

## Light Plan export layout

The columns LP Flow reads and writes are defined once, in `config/lightplan.yaml` (copies in `seed/config` and `pilot/config` must be identical; a test checks). It lists the 45 columns in order as `{key, label, type}`:

* `key` is the name used inside LP Flow and in JSON exports; `label` is the heading Light Plan shows.
* An import accepts either (case, spaces and punctuation ignored: "First Market", `market` and "first_market" are one column) for JSON, CSV and XLSX. A heading that matches nothing is reported in the import message and by `cadence profile`, never silently dropped and never fatal; a missing optional column is fine. Required: `objectid`, `permitname`, `status`, `permitstatus`, `market`. Older files with `customer_ntp` and `as_builts_recieved` still import.
* Exports (Light Plan CSV and JSON) write exactly these columns in this order. `csv_header: key` (default) puts the keys in a CSV's first row; `label` puts Light Plan's headings.
* `engineer_column` names the column that holds the OSP Engineer (default `osp_engineer`). LP Flow gives a job to that person (matched by email, full name or "Last, First") unless a manager has assigned it; a name it cannot match, or a person who is not an engineer, is the `UNKNOWN_OSP_ENGINEER` exception and the market's engineer is used.

When Light Plan changes its export: edit the list (rename a `key` or `label`, add, remove or reorder columns), run `cadence config check`, and copy the file to the other config folders. A column LP Flow does not know about (a key without a field in the data) is read as an unknown column and written blank; adding a real new field is a code change (record, snapshot column and migration).

## 12. Checking a real export before importing it

On your own machine, with the export file:

```bash
cadence profile "path/to/engineering_editor-MM-DD-YYYY_HH_MM_SS.json"             # full detail
cadence profile "path/to/export.json" --shareable                                  # no IDs, names or market codes
```

It prints column coverage, blank rates, the status values (flagging any the rules do not know), date formats
seen, text lengths, null bytes, markets, and the exceptions an import would raise, **without touching the
database**. The `--shareable` form is safe to paste into a ticket when asking for help tuning `rules.yaml`.
Then import it and run `cadence reconcile`.

## 13. Known limits

* No real sign-in (section 1). No SSO, no Microsoft Graph email, no mailbox (deferred by the team).
* Decisions are applied to Light Plan by a person from the update file; the bot is planned, not built.
* Read-only toward Light Plan, always. It never logs in to LP, calls an API or drives a browser.
* In initial-import mode, staff record deliveries and field issues in LP Flow once they receive them.
  Mailbox ingestion is deferred. Recurring mode continues to reconcile against later exports.
* The `Engineering in Progress` status spans several steps in the swimlane (due diligence, PO, polygons,
  design). LP Flow cannot split them.
* Ages depend on the dates in the export. Items already in a state when you first import show "14+ days"
  style ages ("at least"), because the true start is unknown.
* `estimated_issued` and other forecast dates are not checked against today.
* Notes and redline text are stored (they are the raw material for lessons learned) but never logged.
  The database file therefore contains that text; protect it like the export.
* Everything was built and tested on synthetic data only. Real data may expose status values, formats
  and duplicate patterns the generator does not produce. That is what the review gates are for.

## 14. Private initial-import pilot release

1. Rehearse with the persistent synthetic pilot. Run `cadence pilot make --target data/pilot-trial.db` once, then start the app with `CADENCE_DATABASE_URL=sqlite:///data/pilot-trial.db`, `CADENCE_CONFIG_DIR=pilot/config`, `CADENCE_IMPORT_MODE=initial` and `CADENCE_EMAIL_BACKEND=disabled`. Use two browser sessions for manager and engineer. Restart against the same file to verify persistence. Use a fresh path for a fresh trial.
2. Give managers the Workload, Intake cases, Follow-ups, Light Plan verification and Weekly review walkthrough. Practice the opening import in a fresh trial. The first successful opening import locks uploads. Staff apply changes in Light Plan by hand using the Light Plan source download (the 45 columns in `config/lightplan.yaml`) and record the exact version they applied. Compare the separate Excel audit with the source rows.
3. Before a private release, arrange IT-managed TLS, database and attachment storage. Have IT implement `cadence.web.auth.AuthProvider.current_user(request)` against the approved identity system and pass it into `create_app(auth_provider=...)` from the deployment entry point with `CADENCE_AUTH_MODE=sso`. The app maps the provider's verified identity to `users.yaml` for permissions. Check each role separately and test an unknown identity. Startup requires an explicitly supplied provider in SSO mode, and the role picker is disabled in that mode. Keep the shared director demo isolated with synthetic data and mail disabled.
4. Take a consistent backup of the database and attachment storage. Record the current code SHA, migration revision and config versions. Restore the backup into an isolated environment and check that a permitted actor can download a known synthetic attachment. Stop the writers and digest schedule, run `cadence db upgrade`, then verify `/health`, sign-in, queue access, import lock and a source-format export before resuming. Set access and retention for the database, attachments and backups together. Keep the prior release and restorable backup until the trial is accepted.
5. Preview the recap with `cadence digest run --preview --user <test-engineer> --date YYYY-MM-DD`. The weekday period starts at the previous cutoff and ends immediately before the selected cutoff. Verify the cutoff, audience and empty-day behavior with the team before IT enables delivery. Schedule delivery once per business weekday after the cutoff using the approved route, and check the run log for failures or missed periods.
6. If verification fails after upgrade, stop the application and scheduler again. Redeploy the previous release and restore the matching database and attachments when the prior schema requires it. Re-run health, access and attachment checks before resuming. Record any pilot activity that occurred after the backup before rolling back.
