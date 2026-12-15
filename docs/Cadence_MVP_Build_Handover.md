# Cadence MVP: build handover (30 chunks)

Version 0.1, 24 November 2026. Internal working document.

This document is written for an AI coding assistant to build the Cadence MVP one chunk at a time, with a person checking each chunk before the next starts. Everything the builder needs is here. If something is not here, the builder must stop and ask rather than guess.

---

## 0. How to use this document

**For the person running the build**

1. Work one chunk per session. Give the AI sections 1 to 10 (the global rules) plus the one chunk you want built. Section 13 has a ready-made prompt.
2. After each chunk, run `make check` yourself. Do not move on until it passes and the chunk's "Done when" list is true.
3. Tick the chunk in `docs/PROGRESS.md`.
4. Use only company-approved AI tools (enterprise Claude or Copilot). Never paste the real Light Plan export, real names or real job IDs into any AI tool. The builder works only with the synthetic data from Chunk 3.

**For the AI builder**

- Build only the chunk you were given. Do not start later chunks, add features, or "improve" earlier chunks unless the chunk says so.
- Keep the interfaces in section 9 exactly as written. Other chunks depend on them.
- If a requirement is unclear or conflicts with another, write `TODO(question): ...` in `docs/QUESTIONS.md`, stop, and say so. Do not invent business rules.
- Every chunk ends with: code, tests, `make check` passing, and a short note in `docs/PROGRESS.md`.

---

## 1. What Cadence is

Cadence is an internal work-queue tool for OSP engineering. It reads a daily export of the engineering layer from Light Plan (LP), works out what each item is waiting on and who owns the next step, and shows:

- each engineer their own list of items needing action, oldest first;
- managers a rollup of who has what and where work is stuck;
- each engineer a daily email digest of their list.

It also keeps every daily snapshot and records changes as events, which LP does not do. That history is the base for future features (cycle times, redline clocks, lessons learned from rejections).

**The MVP is read-only toward LP.** It never writes to LP, never logs into LP, and never automates a browser against LP.

---

## 2. Non-negotiable rules

1. **No writes to Light Plan.** No API calls, no browser automation, no scraping, no stored LP credentials. Data comes in only as exported files.
2. **No real data in the repository.** `data/`, `outbox/` and `*.db` are git-ignored. Tests and demos use synthetic data only (Chunk 3).
3. **No outbound network calls** except the email backend, and only when explicitly configured. No telemetry, analytics or CDN assets. All CSS is local.
4. **No AI or LLM calls anywhere in the MVP code.**
5. **Secrets only from environment variables.** Never commit `.env`. Ship `.env.example` with placeholder values.
6. **Access is checked on the server.** Hiding a link is not access control.
7. **Dev login is refused when `CADENCE_ENV=production`.** The app must fail to start in that combination.
8. **Logs must not contain note text** (`engineering_notes`, `redline_summary`) or full records. Log job IDs and counts only.
9. **Nothing is silently dropped.** Every row that cannot be parsed, classified or assigned becomes an exception record that a person can see.

---

## 3. Out of scope for the MVP

Do not build these. Leave the seams described in section 9.

- Writing back to LP, including bulk-upload files.
- Reading the shared mailbox or vendor emails.
- Approve or reject buttons, or any app-owned review decisions.
- Redline due dates and vendor return clocks.
- AI extraction or summarizing of notes.
- Single sign-on. Build the auth seam and a dev login only (Chunk 19).
- SharePoint links and folder creation.
- Manager email digest.
- Permitting workflows beyond showing permitting-owned items.

---

## 4. Tech stack

Use these and nothing else without writing the reason in `docs/DECISIONS.md`. Pin exact versions in `requirements.txt` and `requirements-dev.txt`. Pick stable releases that are at least two weeks old.

| Purpose | Choice |
|---|---|
| Language | Python 3.12 |
| Web framework | FastAPI, served by Uvicorn |
| Templates | Jinja2, server-rendered HTML, plain forms and links. No JavaScript framework, no build step. |
| Data models | Pydantic v2, pydantic-settings |
| Database | SQLAlchemy 2.x with Alembic migrations. SQLite for development and demo. Code must stay Postgres-compatible: no SQLite-only SQL. |
| Config files | YAML via PyYAML, validated with Pydantic |
| CLI | Typer |
| Spreadsheet input | openpyxl |
| File uploads | python-multipart |
| Tests | pytest, httpx (FastAPI TestClient) |
| Lint and format | ruff |
| Packaging | Docker, docker compose |

**Time.** All code that needs "now" or "today" takes a `Clock` object (section 9). Never call `datetime.now()` or `date.today()` directly outside `cadence/core/clock.py`. The business time zone is `America/New_York`.

---

## 5. Repository layout

```
cadence/
  pyproject.toml
  requirements.txt
  requirements-dev.txt
  Makefile
  .env.example
  .gitignore
  README.md
  Dockerfile
  docker-compose.yml
  alembic.ini
  migrations/
  config/
    rules.yaml          provisional status rules (section 7)
    markets.yaml        market to engineer map (placeholders)
    users.yaml          users and roles (placeholders)
  cadence/
    __init__.py
    settings.py         environment settings
    core/
      clock.py
      models.py         Record, Event, WorkItem and other shared types
      jobid.py          job ID parsing
    ingest/
      base.py           SourceAdapter interface
      json_adapter.py
      tabular_adapter.py  CSV and XLSX
    normalize/
      normalizer.py
      quality.py        data quality checks
      dedupe.py
    store/
      db.py
      tables.py         SQLAlchemy tables
      importer.py       full import pipeline
      differ.py
      state.py          current state with first-seen-in-state
    rules/
      config.py         YAML loading and validation
      engine.py
      assignment.py
      aging.py
      workitems.py
    reports/
      reconcile.py
    lessons/
      capture.py
    digest/
      builder.py
      backends.py
    web/
      app.py
      auth.py
      deps.py
      api/              JSON endpoints
      views/            HTML pages
      templates/
      static/
    cli.py
  tests/
    fixtures/           synthetic data only
  docs/
    PROGRESS.md
    DECISIONS.md
    QUESTIONS.md
    RUNBOOK.md
```

---

## 6. Data contract: the Light Plan engineering export

### 6.1 File

- The current source is a JSON file: a list of objects, one per row. File names look like `engineering_editor-MM-DD-YYYY_HH_MM_SS.json`.
- Later sources may be CSV or XLSX exports with the same column names, or a database view. The adapter layer (Chunk 5) hides the difference.
- A real file has about 3,000 rows. Size is not a concern.

### 6.2 Fields (46 in the source)

Keep source names in the raw layer. The `Record` model uses the names below, with types after normalization. Missing values arrive as `null`, `""` or `" "`, and all three become `None`.

| Source field | Record field | Type | Notes |
|---|---|---|---|
| objectid | objectid | int | Unique per row. The only guaranteed-unique key. |
| permitname | job_id | str | The job ID, format in 6.3. Not unique on its own (see 6.5). |
| status | status | str | Engineering status, values in 6.4 |
| permitstatus | permit_status | str | Permit status, values in 6.4 |
| engineering_vendor | vendor | str | |
| customer_ntp | customer_ntp | str | |
| cx_pm_name | cx_pm_name | str | |
| cx_cm_name | cx_cm_name | str | |
| engineering_notes | engineering_notes | str | Free text. Never log it. |
| redline_summary | redline_summary | str | Free text, rarely filled. Never log it. |
| received_conduit_package | received_conduit_package | str | |
| received_conduit_package_details | received_conduit_package_details | str | |
| engineering_in_progress | engineering_in_progress | date | |
| for_engineering_received | for_engineering_received | date | |
| engineering_received | engineering_received | date | |
| internal_redline | internal_redline | date | Milestone date. Stays filled after the redline is resolved, so it does not mean "currently in redline". |
| engineering_approved | engineering_approved | date | |
| as_builts_recieved | as_builts_received | date | Source name is misspelled. Map it. |
| engineering_on_hold | engineering_on_hold | date | |
| engineering_cancelled | engineering_cancelled | date | |
| estimated_issued | estimated_issued | date | |
| design_change_proposed | design_change_proposed | str | |
| total_distance_ft | total_distance_ft | float | 0 is a valid value |
| engineering_version | engineering_version | str | |
| build_type | build_type | str | |
| ug_route_type | ug_route_type | str | |
| conduit_count | conduit_count | str | Keep as text |
| depth_in | depth_in | str | Keep as text |
| width | width | str | Keep as text |
| market | market | str | Market code |
| project | project | str | |
| municipality | municipality | str | |
| segment | segment | str | |
| section | section | str | |
| permitnumber | permit_number | str | Often blank, even on issued permits. Never use it as a key. |
| permit_identifier | permit_letter | str | |
| related_section | related_section | str | |
| first_route_color to fifth_route_color | route_colors | list[str or None] | Preserve empty leading and interior slots. Omit trailing blanks in storage. |
| creator | creator | str | |
| created_date | created_date | date | |
| editor | editor | str | Last editor, not the owner |
| last_edited_date | last_edited_date | date | |

**Dates** arrive as `MM/DD/YYYY` strings. Accept `YYYY-MM-DD` too. Anything else is a `BAD_DATE` exception, with the field set to `None`.

**Required fields.** If `objectid`, `permitname`, `status`, `permitstatus` or `market` is missing from a row, the row becomes a `MISSING_REQUIRED_FIELD` exception and is not imported. If any of them is missing from the file's column set entirely, the import fails with a clear message.

### 6.3 Job ID format

`MARKET.PROJECT.SEGMENT.SECTION.LETTER`, for example `TSTMK.A02.002.0038.A` (synthetic).

- `market` is letters, usually five.
- `project` is a letter followed by digits.
- `segment` is three digits.
- `section` is four digits.
- `letter` is one or more letters.
- `related_section` should equal the first four parts.

If the job ID does not parse, or its parts disagree with the `market`, `project`, `segment`, `section` or `permit_identifier` fields, raise a `BAD_JOB_ID` exception but still import the row.

### 6.4 Status vocabulary

Engineering `status`: `Engineering in Progress`, `Engineering Received`, `Engineering Redline`, `Engineering Approved`, `Engineering On Hold`, `Cancelled`, `Pending Executed SOW`.

`permit_status`: `Not Started`, `Permit Submitted`, `Permit Rejected`, `Permit Approved`, `Permit Issued`, `On Hold`, `Closed`, `Canceled`.

Note the source spells engineering "Cancelled" and permit "Canceled". Keep both exactly as they arrive. Any value not in these lists is an `UNKNOWN_STATUS` or `UNKNOWN_PERMITSTATUS` exception, and the row is still imported.

### 6.5 Duplicates

About 4% of job IDs appear on more than one row. The dedupe rule (Chunk 8):

1. Group rows by `job_id`.
2. If exactly one row is not cancelled (`status != "Cancelled"`), keep it. The others are marked `superseded`.
3. If every row is cancelled, keep the one with the latest `last_edited_date`, breaking ties by the highest `objectid`.
4. If more than one row is not cancelled, keep all of them, raise a `DUPLICATE_ACTIVE_JOB_ID` exception, and identify each by `job_id#objectid` in work items.

---

## 7. Rules: who owns the next step

### 7.1 Courts

Every item is placed in exactly one "court", meaning whose move it is:

| Court | Meaning |
|---|---|
| `engineer` | An OSP engineer must act |
| `vendor` | Waiting on the engineering vendor |
| `permitting` | Waiting on the permitting team |
| `authority` | Waiting on the permit authority |
| `on_hold` | Paused |
| `done` | No further action in this tool |
| `excluded` | Cancelled; hidden everywhere except exceptions and search |
| `needs_look` | No rule matched; shown on the exceptions page |

### 7.2 Provisional rules

These rules are a first draft. They have not yet been confirmed by the team, so they live in `config/rules.yaml`, never in code. Rules are checked top to bottom and the first match wins.

| # | Engineering status | Permit status | Court | Action label | Age from | Stale after (days) |
|---|---|---|---|---|---|---|
| R01 | Cancelled | any | excluded | Cancelled | none | none |
| R02 | any | Canceled | excluded | Cancelled | none | none |
| R03 | Engineering On Hold | any | on_hold | On hold | engineering_on_hold | 60 |
| R04 | Engineering Received | any except On Hold | engineer | Review submission | engineering_received | 14 |
| R05 | Engineering Approved | Permit Rejected | engineer | Respond to permit rejection | first_seen_in_state | 14 |
| R06 | Engineering Redline | Permit Rejected | vendor | Vendor revising after permit rejection | first_seen_in_state | 14 |
| R07 | Engineering Redline | any | vendor | Vendor revising redline | internal_redline | 7 |
| R08 | Engineering in Progress | any | vendor | Vendor designing | engineering_in_progress | 45 |
| R09 | Engineering Approved | Not Started | permitting | Submit permit | engineering_approved | 7 |
| R10 | Engineering Approved | Permit Submitted | authority | Awaiting authority decision | first_seen_in_state | 45 |
| R11 | Engineering Approved | Permit Approved | permitting | Permit approved, awaiting issue | first_seen_in_state | 14 |
| R12 | any | On Hold | on_hold | Permit on hold | first_seen_in_state | 60 |
| R13 | any | Permit Issued | done | Permit issued | none | none |
| R14 | any | Closed | done | Closed | none | none |

Anything unmatched goes to `needs_look` with a `NO_RULE_MATCHED` exception. That includes `Pending Executed SOW`.

**Age basis values:**
- `field:<record_field>` means age is measured from that date field.
- `first_seen_in_state` means age is measured from the snapshot date when the item first entered its current (status, permit_status) pair, from the event history (Chunk 12). If the pair was already present in the first-ever snapshot, use that snapshot's date and mark the age `at_least` (shown as "14+ days").
- `none` means no age.

If the age date is missing, raise `MISSING_AGE_DATE` and fall back to `first_seen_in_state`. If the age date is in the future, raise `FUTURE_DATE` and set the age to 0.

### 7.3 `config/rules.yaml` format

```yaml
version: 1
default_stale_days: 30
age_unit: calendar_days        # or business_days
holidays: []                   # ISO dates; only used with business_days
rules:
  - id: R04
    when:
      status: ["Engineering Received"]
      permit_status_not: ["On Hold"]
    court: engineer
    action: Review submission
    age_basis: field:engineering_received
    stale_days: 14
  - id: R05
    when:
      status: ["Engineering Approved"]
      permit_status: ["Permit Rejected"]
    court: engineer
    action: Respond to permit rejection
    age_basis: first_seen_in_state
    stale_days: 14
```

Supported keys under `when` are `status`, `status_not`, `permit_status` and `permit_status_not`, each a list. A missing key matches anything. Validation must reject unknown keys, unknown courts, a malformed `age_basis` and duplicate rule IDs, with an error that names the rule ID.

### 7.4 Markets and users

`config/markets.yaml`:

```yaml
markets:
  - code: MKTA1
    name: Market A1
    region: East
    engineers: [engineer.one@example.com]   # first listed is primary
  - code: MKTB1
    name: Market B1
    region: West
    engineers: [engineer.two@example.com, engineer.three@example.com]
```

`config/users.yaml`:

```yaml
users:
  - id: engineer.one@example.com
    name: Engineer One
    roles: [engineer]
  - id: manager.one@example.com
    name: Manager One
    roles: [manager]
  - id: permit.one@example.com
    name: Permitting One
    roles: [permitting]
  - id: admin.one@example.com
    name: Admin One
    roles: [admin, manager]
```

The team fills in the real values after the build. Ship only placeholders.

- Every engineer in `markets.yaml` must exist in `users.yaml` with the `engineer` role, or validation fails.
- An item in the `engineer` court is assigned to every engineer listed for its market. The first listed is shown as primary.
- An `engineer`-court item whose market has no entry raises `NO_ENGINEER_FOR_MARKET` and appears as "Unassigned" in the manager view.

### 7.5 What each role sees

| Role | Sees |
|---|---|
| engineer | "My actions": engineer-court items in their markets. "Waiting on others": vendor, permitting and authority items in their markets. |
| permitting | Permitting-court items in all markets |
| manager | Everything, including the rollups and exceptions |
| admin | Everything, plus the imports page |

A user with no matching role gets a 403 page.

---

## 8. Glossary

- **Snapshot**: one imported file, stored in full.
- **Record**: one normalized row in a snapshot.
- **Item**: the current state of one job, from the latest snapshot after dedupe.
- **Event**: a recorded change between two consecutive snapshots.
- **Court**: whose move it is (section 7.1).
- **Work item**: an item plus its court, action, age, stale flag and assignees.
- **Exception**: anything the pipeline could not place cleanly. Always visible to managers.
- **Stale data**: the latest snapshot is older than `CADENCE_STALE_DATA_HOURS`.
- **Stale item**: an item older than its rule's `stale_days`.

---

## 9. Interfaces that must not change

These signatures connect the modules. Implement them exactly. Add private helpers freely.

```python
# cadence/core/clock.py
class Clock(Protocol):
    def now(self) -> datetime: ...          # timezone-aware, America/New_York
    def today(self) -> date: ...
class SystemClock: ...
class FixedClock:                           # for tests
    def __init__(self, now: datetime): ...

# cadence/ingest/base.py
@dataclass(frozen=True)
class RawBatch:
    rows: list[dict]
    source_name: str            # file name
    file_sha256: str
    taken_at: datetime          # parsed from file name if possible, else file mtime
class SourceAdapter(Protocol):
    def can_read(self, path: Path) -> bool: ...
    def read(self, path: Path) -> RawBatch: ...

# cadence/normalize/normalizer.py
def normalize(batch: RawBatch, clock: Clock) -> NormalizeResult  # records + issues

# cadence/normalize/dedupe.py
def dedupe(records: list[Record]) -> DedupeResult                # kept + superseded + issues

# cadence/store/differ.py
def diff(prev: list[Record], curr: list[Record], snapshot_id: int) -> list[Event]

# cadence/rules/engine.py
class RuleSet:
    @classmethod
    def from_yaml(cls, path: Path) -> "RuleSet": ...
    def classify(self, item: ItemState) -> Classification          # never raises for data
# Classification: rule_id | None, court, action, age_basis, stale_days

# cadence/rules/assignment.py
def assignees(item: ItemState, markets: MarketMap) -> list[str]

# cadence/rules/workitems.py
def build_work_items(items: list[ItemState], rules: RuleSet,
                     markets: MarketMap, clock: Clock) -> WorkItemResult

# cadence/digest/backends.py
class EmailBackend(Protocol):
    def send(self, message: DigestMessage) -> SendResult: ...

# cadence/web/auth.py
class AuthProvider(Protocol):
    def current_user(self, request: Request) -> User | None: ...
```

**Seams for later features** (do not implement):
- Mailbox intake will add events with `source="mailbox"`.
- LP write-back will read events and produce a file.
- SSO will be a new `AuthProvider`.
- A new data source will be a new `SourceAdapter`.

None of these may require changes to the rule engine or the UI.

**Exception codes** (use exactly these): `MISSING_REQUIRED_FIELD`, `BAD_DATE`, `FUTURE_DATE`, `BAD_JOB_ID`, `UNKNOWN_STATUS`, `UNKNOWN_PERMITSTATUS`, `DUPLICATE_ACTIVE_JOB_ID`, `NO_RULE_MATCHED`, `NO_ENGINEER_FOR_MARKET`, `MISSING_AGE_DATE`.

---

## 10. Conventions

- `make check` runs `ruff check`, `ruff format --check` and `pytest`. It must pass at the end of every chunk.
- Every module has tests in `tests/` that mirror the package path. Core logic (normalize, dedupe, differ, rules, aging, workitems) aims for 90% line coverage.
- Use type hints everywhere. Use Pydantic models or dataclasses for data, not bare dicts, past the adapter layer.
- Functions in `normalize/`, `rules/` and `store/differ.py` are pure: no I/O and no globals.
- UI text is plain English and sentence case. Dates show as `24 Nov 2026`. Ages show as `12 days` or `14+ days`.
- The UI works in light and dark mode through CSS variables in `static/app.css`.
- Record each non-obvious choice in `docs/DECISIONS.md` with a date and one line of reasoning.

---

## 11. The 30 chunks

Each chunk lists its goal, what it depends on, the files it creates, its requirements, its tests, and when it is done. "Done when" always includes `make check` passing and `docs/PROGRESS.md` updated.

### Phase A: foundation

#### Chunk 1: Repository skeleton
- **Goal:** an empty project that installs, lints and tests.
- **Depends on:** nothing.
- **Create:** the layout in section 5 with empty modules, `pyproject.toml`, `requirements*.txt`, `Makefile` (targets `install`, `check`, `test`, `run`, `fmt`), `.gitignore` (must include `data/`, `outbox/`, `*.db`, `.env`), `.env.example`, `README.md` stub, and `docs/PROGRESS.md` listing chunks 1 to 30 as unchecked.
- **Tests:** one smoke test that imports `cadence`.
- **Done when:** `make install && make check` passes on a clean machine.

#### Chunk 2: Settings and clock
- **Goal:** one place for configuration and time.
- **Depends on:** 1.
- **Create:** `cadence/settings.py` and `cadence/core/clock.py`.
- **Requirements:**
  - Settings, read from the environment with the `CADENCE_` prefix: `ENV` (`dev`, `test` or `production`), `DATABASE_URL` (default `sqlite:///data/cadence.db`), `CONFIG_DIR` (default `config/`), `DATA_DIR` (default `data/`), `OUTBOX_DIR` (default `outbox/`), `AUTH_MODE` (`dev` or `none`; `sso` is reserved), `BASE_URL`, `STALE_DATA_HOURS` (default 30), `EMAIL_BACKEND` (`file`, `smtp` or `disabled`; default `file`), `DIGEST_MAX_ITEMS` (default 25), `TIMEZONE` (default `America/New_York`).
  - `SystemClock` and `FixedClock` as in section 9.
- **Tests:** defaults load; env overrides work; an invalid `ENV` fails with a clear message; `FixedClock` returns what it was given.
- **Done when:** nothing else in the codebase reads `os.environ` directly.

#### Chunk 3: Synthetic data generator
- **Goal:** realistic fake exports so nothing real is ever needed for building or testing.
- **Depends on:** 2.
- **Create:** `cadence/fixtures_gen.py`, CLI command `cadence fixtures make --rows N --seed S --out PATH --as-of YYYY-MM-DD`, and a small committed file `tests/fixtures/small_export.json` (about 60 rows).
- **Requirements:**
  - Output matches section 6 exactly: all 46 source field names, `MM/DD/YYYY` dates, and `null`, `""` and `" "` blanks.
  - Use fake market codes (`MKTA1`, `MKTB1`, `MKTC1`, `MKTZZ`), fake vendors (`Vendor A` to `Vendor F`) and fake people (`Person 1` and so on). No real names.
  - Deterministic for a given seed.
  - Include edge cases on purpose: cancelled twins; one duplicate with two active rows; one future date; one unparseable date; one unknown status; one bad job ID; one market with no engineer mapping; Permit Rejected items under both Engineering Approved and Engineering Redline; one row with the misspelled `as_builts_recieved` filled.
  - A second command, `cadence fixtures evolve --in PATH --out PATH --days 1 --seed S`, makes the next day's file by moving some items forward one status, adding a few rows and removing one. This is what tests the diff.
- **Tests:** same seed gives the same output; every listed edge case is present in `small_export.json`.
- **Done when:** `make fixtures` writes two consecutive days of synthetic exports into `data/demo/`.

#### Chunk 4: Core models and job ID parser
- **Goal:** shared types used by every other module.
- **Depends on:** 2.
- **Create:** `cadence/core/models.py` and `cadence/core/jobid.py`.
- **Requirements:**
  - Models: `Record` (section 6.2 fields), `DQIssue` (code, objectid, job_id, field, message), `Event`, `ItemState` (a `Record` plus `first_seen_in_state: date`, `first_seen_is_baseline: bool` and `superseded_ids: list[int]`), `Classification`, `WorkItem` (job key, record fields needed for display, court, action, rule_id, age_days, age_is_at_least, is_stale, assignees, primary_assignee), and `User`.
  - `parse_job_id(s) -> JobId | None` following section 6.3.
- **Tests:** valid and invalid job IDs, including extra dots, lowercase and a missing letter; model round-trip to dict.
- **Done when:** the models import cleanly and are documented with docstrings.

### Phase B: ingest and clean

#### Chunk 5: Source adapters
- **Goal:** read JSON, CSV and XLSX into the same `RawBatch`.
- **Depends on:** 4.
- **Create:** `ingest/base.py`, `ingest/json_adapter.py`, `ingest/tabular_adapter.py`, and `ingest/__init__.py` with `read_any(path) -> RawBatch`, which picks an adapter by file type.
- **Requirements:**
  - Compute the SHA-256 of the file bytes.
  - Parse `taken_at` from the file-name pattern in 6.1, falling back to file mtime, and always make it timezone-aware.
  - Reject a file that is missing any required column (6.2), naming the missing columns.
  - Leave values raw: no type conversion here.
- **Tests:** JSON fixture; the same data saved as CSV and XLSX by the test gives identical rows; a missing column fails with a clear error; an unknown file type fails.
- **Done when:** `read_any` works on all three formats.

#### Chunk 6: Normalizer
- **Goal:** raw rows become typed `Record`s.
- **Depends on:** 5.
- **Create:** `normalize/normalizer.py`.
- **Requirements:**
  - Apply the field mapping, blank handling, date parsing and `as_builts_recieved` mapping from 6.2. Strip whitespace on all strings.
  - Rows missing a required value become `MISSING_REQUIRED_FIELD` issues and are left out of `records`.
  - Bad dates become `BAD_DATE` issues and the field is set to `None`.
  - Never raise because of bad data. Only raise for programming errors.
- **Tests:** each blank form; both date formats; a bad date; a missing required field; route colors collapsed to a list.
- **Done when:** normalizing `small_export.json` returns the expected record and issue counts, written as constants in the test.

#### Chunk 7: Data quality checks
- **Goal:** catch the remaining problems after normalizing.
- **Depends on:** 6.
- **Create:** `normalize/quality.py` with `check(records, clock) -> list[DQIssue]`.
- **Requirements:** emit `FUTURE_DATE` for any date after today; `BAD_JOB_ID` per 6.3; `UNKNOWN_STATUS` and `UNKNOWN_PERMITSTATUS` per 6.4. Records are never removed here.
- **Tests:** one test per code, using `FixedClock`.
- **Done when:** issues for `small_export.json` match the planted edge cases.

#### Chunk 8: Dedupe
- **Goal:** apply the duplicate rule in 6.5.
- **Depends on:** 6.
- **Create:** `normalize/dedupe.py`.
- **Requirements:** implement 6.5 exactly. The work-item key is `job_id`, or `job_id#objectid` when duplicates are active. Superseded rows stay attached to the kept row as `superseded_ids`.
- **Tests:** a cancelled twin, all cancelled, two active (with the exception raised), a single row, and a tie on `last_edited_date`.
- **Done when:** the result is order-independent. Shuffling the input gives the same output, and a test proves it.

### Phase C: storage and history

#### Chunk 9: Database schema
- **Goal:** tables and the first migration.
- **Depends on:** 4.
- **Create:** `store/db.py` (engine and session factory from settings), `store/tables.py`, and an Alembic setup with migration `0001_initial`.
- **Tables:**
  - `imports`: id, source_name, file_sha256 (unique), taken_at, imported_at, row_count, record_count, issue_count, status (`ok` or `failed`), error.
  - `snapshot_records`: import_id, objectid, job_id, and every `Record` field. Primary key (import_id, objectid).
  - `events`: id, import_id, objectid, job_id, kind, field, old_value, new_value, occurred_on (date), source (default `export`).
  - `dq_issues`: id, import_id, code, objectid, job_id, field, message.
  - `digest_runs`: id, recipient, digest_date, sent_at, backend, status, item_count. Unique (recipient, digest_date).
  - `lessons_candidates`: reserved for Chunk 27. Create the table now with id, job_id, objectid, import_id, market, vendor, permit_status, notes_text, redline_text, captured_on, reason_tag (nullable), tagged_by (nullable), tagged_at (nullable).
- **Requirements:** indexes on `snapshot_records(job_id)`, `events(job_id)` and `events(import_id)`. Use only types that work on both SQLite and Postgres.
- **Tests:** `alembic upgrade head` on a fresh SQLite file; tables exist; the unique constraints hold.
- **Done when:** `make db` creates the database.

#### Chunk 10: Import pipeline
- **Goal:** one command runs a file end to end into the database.
- **Depends on:** 5 to 9.
- **Create:** `store/importer.py` and CLI `cadence import PATH`.
- **Requirements:**
  - The steps run in order: read, normalize, quality checks, dedupe, store all records and issues, diff against the previous successful import (Chunk 11), then store events.
  - Everything happens in one transaction. On failure, roll back and record an `imports` row with `status=failed` and the error.
  - The same file (same SHA-256) imported twice is skipped with a message and is not an error.
  - Files must be imported in `taken_at` order. Refuse a file older than the latest successful import unless `--force-backfill` is given.
- **Tests:** import a fixture, re-import it (skipped), import an evolved file, and simulate a mid-import failure (rolled back, failure recorded).
- **Done when:** importing two consecutive demo days leaves two `ok` imports.

#### Chunk 11: Diff engine
- **Goal:** record what changed between snapshots.
- **Depends on:** 4.
- **Create:** `store/differ.py`.
- **Requirements:**
  - Match records by `objectid`.
  - Event kinds:
    - `ADDED` for a new objectid.
    - `REMOVED` for an objectid no longer present.
    - `STATUS_CHANGED` with `field=status` or `field=permit_status`, old and new values.
    - `FIELD_CHANGED` only for these tracked fields: `engineering_received`, `internal_redline`, `engineering_approved`, `engineering_in_progress`, `engineering_on_hold`, `engineering_cancelled`, `estimated_issued`, `permit_number`, `market`, `vendor`.
  - `occurred_on` is the new snapshot's `taken_at` date.
  - There is no diff for the very first import. The importer records that import as the baseline instead.
- **Tests:** each event kind, no events for identical snapshots, and several changes to one record.
- **Done when:** the evolved demo file produces the expected event counts, written as constants.

#### Chunk 12: Current state
- **Goal:** the latest item per job, with how long it has been in its current state.
- **Depends on:** 10, 11.
- **Create:** `store/state.py` with `load_current_items(session) -> list[ItemState]` and `latest_import(session)`.
- **Requirements:**
  - Items come from the latest successful import, after dedupe.
  - `first_seen_in_state` is the `occurred_on` of the most recent `STATUS_CHANGED` event that put the record into its current (status, permit_status) pair. If there is none, use the baseline import's date with `first_seen_is_baseline=True`.
  - Also provide `history(session, job_id) -> list[Event]`, newest first.
- **Tests:** an item that changed status yesterday shows yesterday's date; one that never changed shows the baseline with the flag set.
- **Done when:** loading demo state takes under one second for 3,000 rows on a laptop.

### Phase D: rules

#### Chunk 13: Rules config loader
- **Goal:** load and validate `rules.yaml`, `markets.yaml` and `users.yaml`.
- **Depends on:** 4.
- **Create:** `rules/config.py` and the three config files with the section 7 content (placeholders only).
- **Requirements:** implement all validation in 7.3 and 7.4. Provide `cadence config check`, which prints "OK" or every problem found, not just the first.
- **Tests:** a valid config; every rejection case named in 7.3 and 7.4; an engineer missing from `users.yaml`.
- **Done when:** the shipped config passes `cadence config check`.

#### Chunk 14: Rule engine
- **Goal:** classify every item into a court.
- **Depends on:** 13.
- **Create:** `rules/engine.py`.
- **Requirements:** first match wins. No match returns court `needs_look` with `rule_id=None`. Classification must be deterministic and must not depend on dict ordering.
- **Tests:** one test per provisional rule R01 to R14; an unmatched combination; and that rule order matters (swapping two overlapping rules changes the result).
- **Done when:** every item in the demo data is classified, with unmatched ones counted.

#### Chunk 15: Assignment
- **Goal:** work out who an item belongs to.
- **Depends on:** 13.
- **Create:** `rules/assignment.py`.
- **Requirements:** follow 7.4. Only `engineer`-court items get assignees from the engineer list. Vendor, permitting and authority items record the market's engineers as watchers for the "Waiting on others" tab. An unmapped market raises `NO_ENGINEER_FOR_MARKET`.
- **Tests:** a single engineer; several engineers (primary first); an unmapped market; a non-engineer court.
- **Done when:** the function is pure and fully tested.

#### Chunk 16: Aging and stale flags
- **Goal:** compute ages and stale flags.
- **Depends on:** 12, 14.
- **Create:** `rules/aging.py`.
- **Requirements:**
  - Implement the age bases in 7.2, including the `MISSING_AGE_DATE` fallback and the `FUTURE_DATE` floor at 0.
  - `age_unit` is calendar days by default. `business_days` skips weekends and the configured holidays.
  - An item is stale when its age is greater than its rule's `stale_days`, falling back to `default_stale_days`.
- **Tests:** calendar and business-day ages across a weekend and a holiday; baseline items marked `at_least`; a missing date; a future date.
- **Done when:** all cases pass with `FixedClock`.

#### Chunk 17: Work items and queue CLI
- **Goal:** put the pieces together, with a command-line check before any UI exists.
- **Depends on:** 14 to 16.
- **Create:** `rules/workitems.py` and CLI `cadence queue --user ID [--tab actions|waiting] [--json]`.
- **Requirements:**
  - `build_work_items` returns work items plus any new issues.
  - Queue order is oldest first (age descending). Ties break by `job_id` ascending. Excluded and done items never appear in a queue.
- **Tests:** ordering, tie-breaks, tab membership per role, and that excluded items are absent.
- **Done when:** `cadence queue --user engineer.one@example.com` prints a readable table of the demo data.

#### Chunk 18: Reconciliation report
- **Goal:** prove the numbers before anyone sees a screen.
- **Depends on:** 17.
- **Create:** `reports/reconcile.py` and CLI `cadence reconcile [--out PATH.csv]`.
- **Requirements:**
  - Output counts by court, by action, by market and by rule ID, plus exception counts by code and totals (rows, records, superseded, excluded).
  - Print it as a table and optionally write CSV.
  - This report is what the team compares against the existing daily engineering export report. It is the first go/no-go check on real data, which the team runs locally, never the AI.
- **Tests:** totals add up (every record lands in exactly one court); the CSV has a stable column order.
- **Done when:** the report runs on demo data and its totals reconcile.

### Phase E: API

#### Chunk 19: App skeleton and auth seam
- **Goal:** a running web app with safe login handling.
- **Depends on:** 2, 13.
- **Create:** `web/app.py`, `web/auth.py`, `web/deps.py`, and `GET /health` (returns status, latest import time and stale-data flag).
- **Requirements:**
  - `AuthProvider` implementations:
    - `DevAuthProvider` shows a login page listing users from `users.yaml` and sets a signed session cookie. The signing key comes from `CADENCE_SECRET_KEY`.
    - `NoAuthProvider` is for tests only.
  - The app refuses to start if `ENV=production` and `AUTH_MODE=dev`, or if `SECRET_KEY` is missing outside test.
  - Provide a `require_role(*roles)` dependency that returns 403 if the user lacks the role.
  - Security headers: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: same-origin`, and a strict `Content-Security-Policy` allowing only same-origin assets.
- **Tests:** the production plus dev-auth combination refuses to start; login and logout; a role check returns 403; `/health` works without login.
- **Done when:** `make run` serves the login page locally.

#### Chunk 20: Queue endpoints
- **Goal:** JSON for an engineer's lists.
- **Depends on:** 17, 19.
- **Create:** `web/api/queue.py` with `GET /api/me` and `GET /api/queue`.
- **Requirements:**
  - `/api/queue` takes query params `tab` (`actions` or `waiting`), `market`, `vendor`, `action`, `stale` (`only`, `hide` or `all`), and `q` (job ID substring, case-insensitive).
  - Engineers only ever get their own markets, even if they pass another market in the query.
  - The response includes `data_as_of`, `data_is_stale`, `counts_by_action` and items.
- **Tests:** each filter; an engineer cannot see another market's items even by asking for it; empty results.
- **Done when:** the endpoints are documented in the auto-generated OpenAPI page.

#### Chunk 21: Item and exception endpoints
- **Goal:** detail and the "why is this here" explanation.
- **Depends on:** 20.
- **Create:** `GET /api/items/{job_key}` and `GET /api/exceptions`.
- **Requirements:**
  - Item detail includes the display fields, court, action, rule ID with a plain-English sentence ("Engineering Received, so rule R04 places it with the engineer"), age and its basis, assignees, superseded rows, and event history.
  - Engineers may open items in their markets only (403 otherwise).
  - `/api/exceptions` requires the manager or admin role. Filters: code, market, import_id.
- **Tests:** detail content; access denied across markets; exception filters.
- **Done when:** every exception code in the demo data is reachable through the endpoint.

#### Chunk 22: Manager endpoints
- **Goal:** rollups for managers.
- **Depends on:** 20.
- **Create:** `GET /api/manager/summary` and `GET /api/manager/engineer/{user_id}`.
- **Requirements:** the summary returns per engineer (action count, stale count, oldest age), per court by market, an unassigned count (`NO_ENGINEER_FOR_MARKET`), and exceptions by code. The engineer drill-down returns that engineer's queue. Requires the manager role.
- **Tests:** the per-engineer totals equal the sum of those engineers' `/api/queue` totals. This must be an actual test.
- **Done when:** the summary numbers match `cadence reconcile`.

### Phase F: screens

#### Chunk 23: Layout and "My list" page
- **Goal:** the first screen an engineer uses.
- **Depends on:** 20.
- **Create:** `templates/base.html`, `static/app.css`, and `views/queue.py` with page `GET /`.
- **Requirements:**
  - A header with app name, user name and logout.
  - A data freshness line on every page ("Data as of 24 Nov 2026, 9:30 AM"), plus a visible warning banner when data is stale.
  - Tabs for "My actions" and "Waiting on others", with counts.
  - A filter form (plain GET form) and a table with columns job ID (linked to detail), action, vendor, market, age, and a stale badge.
  - Oldest first. Use server-side pagination at 50 rows per page.
  - Light and dark mode through CSS variables. Keyboard accessible. Works at 1280px and 768px widths.
- **Tests:** the page renders for an engineer; the stale banner appears with an old `FixedClock`; filters round-trip in the URL.
- **Done when:** a person can find the oldest item in under 10 seconds.

#### Chunk 24: Item detail and exceptions pages
- **Goal:** explain an item, and show managers what the pipeline could not place.
- **Depends on:** 21, 23.
- **Create:** `GET /items/{job_key}` and `GET /exceptions`.
- **Requirements:**
  - Detail shows the "why" sentence, key dates, assignees and the event timeline, with notes text in a collapsed `<details>` block.
  - The exceptions page groups by code with counts and is filterable by code and market.
- **Tests:** both pages render; an engineer gets a 403 on the exceptions page and on items outside their markets.
- **Done when:** every exception in the demo data can be viewed.

#### Chunk 25: Manager page
- **Goal:** "who has what, and where is it stuck."
- **Depends on:** 22, 23.
- **Create:** `GET /manager`.
- **Requirements:**
  - A per-engineer table (actions, stale, oldest) with each row linking to that engineer's list.
  - A court-by-market grid with counts that link to filtered lists.
  - An unassigned callout and an exceptions summary.
- **Tests:** renders for a manager; 403 for an engineer; links carry the correct filters.
- **Done when:** the totals on the page match `cadence reconcile`.

#### Chunk 26: Imports page
- **Goal:** let an admin load a new export without a terminal.
- **Depends on:** 10, 23.
- **Create:** `GET /admin/imports` and `POST /admin/imports`.
- **Requirements:**
  - The upload form accepts `.json`, `.csv` and `.xlsx` up to 20 MB. The file is saved under `DATA_DIR/incoming/` with a safe generated name, and the import pipeline runs.
  - Show the result: ok, skipped as a duplicate, or failed with the error.
  - A history table of past imports with counts.
  - Admin only. Requires a CSRF token on the form.
- **Tests:** upload success, a duplicate, a wrong file type, an oversize file, a non-admin (403), and a missing CSRF token (rejected).
- **Done when:** an admin can import the next demo day from the browser and see the queues change.

### Phase G: lessons learned, digest and delivery

#### Chunk 27: Lessons-learned capture (version 0)
- **Goal:** start keeping rejection reasons from day one, without AI.
- **Depends on:** 10, 23.
- **Create:** `lessons/capture.py`, an importer hook, and page `GET /lessons`.
- **Requirements:**
  - During import, for every item whose `permit_status` is `Permit Rejected`, write a `lessons_candidates` row when the item first enters that state, or when its `engineering_notes` or `redline_summary` text changes while it is rejected.
  - The page lists candidates with filters for market, vendor and date range, and a search over the stored text.
  - Managers can set a `reason_tag` from a fixed list in `config/lesson_tags.yaml` (ship placeholder tags such as "Dimensions or offsets", "Construction method", "Restoration callout", "Authority requirement", "Other"). This is app-owned data, never sent to LP.
  - Behind a feature flag, `CADENCE_FEATURE_LESSONS`, default on.
- **Tests:** a candidate is created on entering rejected; no duplicate when nothing changed; a new candidate when the notes change; tagging requires the manager role.
- **Done when:** rejected demo items appear on the page and can be tagged.

#### Chunk 28: Daily digest
- **Goal:** each engineer gets one email per day, safely.
- **Depends on:** 17, 23.
- **Create:** `digest/builder.py`, `digest/backends.py`, and CLI `cadence digest run [--date YYYY-MM-DD] [--user ID] [--preview]`.
- **Requirements:**
  - One message per engineer, HTML plus a plain-text alternative. It contains:
    - counts by action;
    - up to `DIGEST_MAX_ITEMS` oldest action items (job ID linked to `BASE_URL`, action, age, stale badge);
    - "New since last import", built from `ADDED` and `STATUS_CHANGED` events that put items into the engineer's actions;
    - the data freshness line;
    - a clear warning at the top if data is stale.
  - Engineers with zero items get a short "nothing waiting" message.
  - Backends:
    - `FileBackend` (default) writes `.html` and `.eml` files to `OUTBOX_DIR/YYYY-MM-DD/`.
    - `SmtpBackend` reads its settings from the environment but is disabled unless `EMAIL_BACKEND=smtp`.
    - `DisabledBackend` logs only.
  - Idempotent: a second run for the same recipient and date does nothing, unless `--force`.
  - `--preview` writes files only and never records a run.
  - Send time is decided by the scheduler, not by code. The team is still deciding between 7 AM and after the daily data load.
- **Tests:** content for a normal user, a zero-item user and stale data; the idempotency guard; preview records nothing; HTML escaping of all fields.
- **Done when:** `cadence digest run --preview` writes a readable email for every engineer in the demo config.

#### Chunk 29: Containers and scheduled jobs
- **Goal:** run anywhere the company provides a container host.
- **Depends on:** 26, 28.
- **Create:** `Dockerfile` (slim Python base, non-root user, no build tools left in the final image), `docker-compose.yml` with three services sharing one volume: `web` (Uvicorn), `importer` (imports the newest file in `DATA_DIR/incoming/`, run by a scheduler) and `digest` (runs the digest, run by a scheduler). Add `.env.example` with every setting from Chunk 2.
- **Requirements:**
  - Each job is a separate command that exits when done. No long-running in-process scheduler.
  - The container healthcheck uses `/health`.
  - Migrations run with an explicit `cadence db upgrade` command, never automatically on web start.
  - Document in `docs/RUNBOOK.md` how to schedule the importer and digest with cron locally and with the host's scheduled-job feature later.
- **Tests:** a CI-style script builds the image and runs `cadence config check` and `pytest` inside it.
- **Done when:** `docker compose up web` serves the app with demo data mounted.

#### Chunk 30: End-to-end test, demo script and runbook
- **Goal:** prove the whole thing works and hand it over.
- **Depends on:** all.
- **Create:**
  - `tests/test_e2e.py`: generate day 1, import, check queues, evolve to day 2, import, check events and the "new since" digest content, upload day 3 through the UI, check manager totals against reconcile.
  - `scripts/demo.sh` resets a demo database and loads three synthetic days.
  - `docs/RUNBOOK.md`: setup, config filling (markets, users, rules), importing real files locally, running reconcile against the daily report, digests, backups (copy the database file), and known limits.
  - The final `README.md`.
- **Requirements:** the e2e test must run in under 60 seconds and must not touch the network.
- **Done when:**
  - `make check` passes, including the e2e test.
  - `scripts/demo.sh` then `make run` gives a working demo.
  - `docs/PROGRESS.md` shows 30 of 30.
  - `docs/QUESTIONS.md` lists every open question raised during the build.

---

## 12. Open decisions (do not guess; leave in config)

The team will settle these. The build must work with placeholders.

1. The rules in 7.2 are provisional. In particular, the team has not yet confirmed who owns "Permit Rejected while Engineering Approved" (R05).
2. The real market codes and the market-to-engineer list.
3. Whether the export is the full table or only recently edited rows. If partial, `REMOVED` events will be noisy, so make `REMOVED` easy to switch off in config: `diff.emit_removed: true`.
4. The digest send time and the real email path (SMTP relay or Microsoft Graph).
5. Hosting (company Azure container) and single sign-on.
6. Calendar days or business days for ages.
7. The lesson tag list.

---

## 13. Prompt template for each chunk

Copy this, replacing the chunk number, and paste it together with sections 1 to 10 and the chunk text:

```
You are building the Cadence MVP from the attached handover.
Build Chunk N only. Follow sections 1 to 10 strictly: the non-negotiable
rules, the tech stack, the repository layout, the data contract, the rules
format, and the interfaces in section 9.

Before writing code, list the files you will create or change and any
question you have. If a requirement is unclear, write it to
docs/QUESTIONS.md and stop instead of guessing.

When finished:
1) show the full contents of every new or changed file,
2) show the tests you added,
3) confirm `make check` passes and paste its summary,
4) add a one-line entry for Chunk N to docs/PROGRESS.md.
Do not start Chunk N+1.
```

---

## 14. Progress checklist

Copy into `docs/PROGRESS.md` in Chunk 1.

- [ ] 1 Repository skeleton
- [ ] 2 Settings and clock
- [ ] 3 Synthetic data generator
- [ ] 4 Core models and job ID parser
- [ ] 5 Source adapters
- [ ] 6 Normalizer
- [ ] 7 Data quality checks
- [ ] 8 Dedupe
- [ ] 9 Database schema
- [ ] 10 Import pipeline
- [ ] 11 Diff engine
- [ ] 12 Current state
- [ ] 13 Rules config loader
- [ ] 14 Rule engine
- [ ] 15 Assignment
- [ ] 16 Aging and stale flags
- [ ] 17 Work items and queue CLI
- [ ] 18 Reconciliation report
- [ ] 19 App skeleton and auth seam
- [ ] 20 Queue endpoints
- [ ] 21 Item and exception endpoints
- [ ] 22 Manager endpoints
- [ ] 23 Layout and "My list" page
- [ ] 24 Item detail and exceptions pages
- [ ] 25 Manager page
- [ ] 26 Imports page
- [ ] 27 Lessons-learned capture (version 0)
- [ ] 28 Daily digest
- [ ] 29 Containers and scheduled jobs
- [ ] 30 End-to-end test, demo script and runbook

**Review gates for the person running the build:**
- After Chunk 8, check the dedupe rule on a real file locally.
- After Chunk 18, run `cadence reconcile` on a real export and compare it with the daily engineering export report before building any screens.
- After Chunk 23, show the "My list" page to an engineer.
- After Chunk 28, read a preview digest before turning on any real email.
