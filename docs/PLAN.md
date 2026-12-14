# Plan: changes from the user-stories review (December 2026)

This plan turns the team's answers in `docs/Cadence_user_stories_review.xlsx` (Engineer tab and decisions
D2, D15, D17, D18, D19, D22) into code. Answers are recorded in `docs/QUESTIONS.md` ("Answered in the
December 2026 review") and the resulting choices in `docs/DECISIONS.md`. Item numbers (E1, D2...) refer to
the workbook.

The big change in direction: **LP-Workflow will keep its own immutable decision log, and an approval made in
LP-Workflow is the official engineering record (D2, D19).** Light Plan will later be brought in line by a
separate bot (`docs/LP_BOT.md`). Until that bot is approved and built, AGENTS.md rule 1 (no writes to Light
Plan) still holds for this application.

## Status (4 Dec 2026): Phases 0 to 4 and the manager round are built, except real sign-in

The manager walk-through and current route mapping are recorded in `docs/DECISIONS.md` and
`docs/STAGES.md`. Remaining work that does not require a person or the real export is listed in
`docs/NEXT_STEPS.md`.

| Phase | Item | State | Where |
|---|---|---|---|
| 0 | Dependency advisories | **Done.** `pip-audit` clean | `requirements*.txt`, `docs/DECISIONS.md` |
| 0 | Real sign-in (SSO) | **Not built.** Needs IT to name the identity provider | `docs/NEXT_STEPS.md` |
| 1 | Late after 2 business days (engineer items, redlines), the word "Late" | Done | `config/rules.yaml`, `rules/aging.py` |
| 1 | Waiting on whom; job ID part filters | Done | `rules/workitems.py`, `web/queries.py` |
| 1 | Holidays | Weekends only, as decided; `holidays` in `rules.yaml` stays empty | |
| 1 | Route and rules agree for every status pair | Done: cancelled and held jobs are off route; active work follows rule order | `rules/stages.py`, `tests/test_stages.py` |
| 2 | Coverage page | Done | `/coverage`, `store/workflow.py` |
| 3 | Immutable decision log, overlay, confirmation, `DECISION_NOT_IN_EXPORT`, Light Plan update file | Done | `workflow/`, `store/workflow.py`, `web/views/workflow.py`, migration `0002_workflow` |
| 4 | Reasons list with custom words; notes; re-engineering with stages and detection | Done | `config/reasons.yaml`, `/reengineering` |
| new | Vendor forecasts entered in LP-Workflow (answer to the forecast question) | Done | job page |
| new | Product renamed LP-Workflow | Done (visible names; package and settings keep `cadence`) | |
| 5 | Light Plan bot | Planned only | `docs/LP_BOT.md` |
| | Mail and notifications | Deferred by the team | |

## Stages a project can be in

The complete, always-current list is `docs/STAGES.md` (generated from the rules). The summary below is from
when this plan was written.

### Light Plan values (from the export)

* Engineering status: Engineering in Progress, Engineering Received, Engineering Redline, Engineering
  Approved, Engineering On Hold, Cancelled, Pending Executed SOW.
* Permit status: Not Started, Permit Submitted, Permit Rejected, Permit Approved, Permit Issued, On Hold,
  Closed, Canceled.

### The route (`cadence/rules/stages.py`)

| # | Stop | Usually worked by | Signal |
|---|---|---|---|
| 1 | Vendor design | Vendor | Engineering in Progress |
| 2 | Engineering review | Engineering | Engineering Received; Engineering Redline shows the flag "Redline with the vendor" |
| 3 | Ready to permit | Permitting | Engineering Approved and permit Not Started |
| 4 | Authority review | Permit authority | Permit Submitted; Permit Rejected shows the flag "Rejected by the authority" |
| 5 | Permit issued | Permitting | Permit Approved, flag "Approved, awaiting issue" |
| 6 | GDBs and as-builts | Vendor | Permit Issued and as-builts not received |
| | Complete | | Permit Closed, or Permit Issued with as-builts received |
| | Off the route | | On hold (either status), cancelled (either status), anything no rule covers |

### Whose move it is (`config/rules.yaml`, first match wins)

| Rule | With | What is needed |
|---|---|---|
| R01, R02 | excluded | Cancelled |
| R03 | on hold | On hold (engineering) |
| R04 | engineer | Review submission |
| R05 | engineer | Respond to permit rejection |
| R06 | vendor | Vendor revising after permit rejection |
| R07 | vendor | Vendor revising redline |
| R08 | vendor | Vendor designing |
| R09 | permitting | Submit permit |
| R10 | authority | Awaiting authority decision |
| R11 | permitting | Permit approved, awaiting issue |
| R12 | on hold | Permit on hold |
| R13A | vendor | GDBs and as-builts outstanding |
| R13 | done | Permit issued |
| R14 | done | Closed |
| none | needs a look | Needs a look (for example Pending Executed SOW) |

Loops: the **redline loop** (Received, Redline, back to Received when the vendor resubmits) and the
**permit-rejection loop** (Approved with Permit Rejected, Redline, Received, Approved, Submitted).

### New states this plan adds (LP-Workflow only, not Light Plan statuses)

* **Decided in LP-Workflow, waiting for Light Plan** (Phase 3): approved or sent back in LP-Workflow; the next export
  has not shown it yet.
* **Decision contradicted by Light Plan** (Phase 3): the export shows something different from the decision.
  Becomes an exception.
* **Re-engineering** (Phase 4): an approved job sent back for more engineering. LP-Workflow tracks it with its
  own stages: Raised, Triaged, With the vendor, Engineering review, Re-approved or Closed. In Light Plan the
  engineering approved date is cleared and Engineering in Progress is populated (D17, answer 8).
* **Late**: an engineer item not resolved within 2 business days, and a redline not returned within 2
  business days.

### Route and rule consistency (resolved 4 Dec 2026)

The route now follows the same order as the rules: cancelled and held jobs are off route, then active work
follows engineering status before permit status. The full status-pair test in `tests/test_stages.py` checks
the route, court and available decision together.

## Phase 0: prerequisites

1. ~~Upgrade the web dependencies with advisories.~~ **Done 2 Dec 2026:** `pip-audit` was clean after the
   upgrade; see `docs/DECISIONS.md`. Re-run it before a release.
2. **Real sign-in (SSO).** An approval can be the official record only if it is known who made it. Build an
   OpenID Connect `AuthProvider` once IT names the identity provider. Until then, decision forms are
   available only with `CADENCE_ENV=dev` and are labelled as a trial.

## Phase 1: read-only changes (no new tables)

**Status (4 Dec 2026): 1.1 to 1.7 built and tested; 1.5 moved to Phase 4 (it belongs with the reason list).
Business days skip weekends; the team chose not to add a holiday calendar.** Lists now sort by the date a wait started, so
business-day and calendar-day ages compare fairly, and every business-day age says "business days".

| # | Feedback | Change | Where |
|---|---|---|---|
| 1.1 | E2 | Engineer items are stale ("late") after **2 business days**. Other courts keep their thresholds; vendors will later set their own forecast | `rules.yaml` R04, R05; new optional per-rule `age_unit` key in `RuleSpec`, used by `compute_age` |
| 1.2 | D18, answer 4 | A redline the vendor has not returned within **2 business days** is late. Fixed, not editable | `rules.yaml` R07 |
| 1.3 | E3 | Waiting items say **who** they wait on: the vendor's name, the permit authority (with the town) or permitting | `WorkItem.waiting_on`, list "With" column, CSV, API |
| 1.4 | E5, answer 10 | Job ID parts are separate fields and filters: **Market, Project, Segment, Section, Permit letter** | `WorkItem.segment/section/permit_letter`, `QueueFilters`, list form, API, CSV |
| 1.5 | E4 (built-in part) | Each rule can carry a plain `reason` sentence shown under the action | `RuleSpec.reason`, `WorkItem.reason`, list and job page |
| 1.6 | | Route and rules agree | Done: `rules/stages.py`, `tests/test_stages.py` |
| 1.7 | | Holidays for business-day ages | Done: weekends only, per team decision; `rules.yaml` `holidays` stays empty |

## Phase 2: coverage (E13, D15, answer 6)

* Every engineer listed on a market sees all of that market's items (how it works today).
* A **Coverage** page for managers: add or remove an engineer on a market, optionally with start and end
  dates for time away. Stored in a new `coverage` table that is applied on top of `markets.yaml`, with a full
  history (who changed it and when). The YAML file stays the permanent assignment.
* Covered items show "Covering for <name>"; access checks, digests and counts use the combined assignment.
* Mailbox and notification work (E8, E11, D22) is **deferred** (answer 9). The digest stays in preview mode.

## Phase 3: the decision log (E12, D2, D19, answers 2 and 7)

* New table `decisions`, **append-only**: no update or delete path in the code, a database trigger that
  rejects `UPDATE` and `DELETE` (SQLite and Postgres), and a hash chain (each row stores the hash of the
  previous row) so tampering is detectable. A correction is a new row that supersedes an earlier one.
* Columns: job key, object ID, job ID, action (`approve`, `send_back`, `reopen`), reason code, custom
  reason text, decided by, decided at, the Light Plan statuses it was based on, the import it was based on,
  and its sync state (`pending`, `confirmed by export`, `contradicted`).
* **Who may decide:** any engineer on the job's market (including covering engineers) and any manager
  (answer 7). Checked on the server for every request.
* **Allowed moves:** approve or send back only from Engineering Received; reopen (re-engineering) only from
  Engineering Approved. Anything else is refused with a plain message.
* Sending back sets the redline due date to 2 business days ahead (fixed); after that the item is late.
* Queues show the decision at once (an overlay on the latest export). When an export agrees, the decision
  is confirmed. When it disagrees, a new exception code `DECISION_NOT_IN_EXPORT` is raised (vocabulary,
  help text, tests and UI updated together).
* **Light Plan update file:** `cadence lp-updates --out FILE.csv` and a download for admins, listing
  pending decisions with the exact field changes in `docs/LP_BOT.md`. This is the bot's input and also lets a
  person apply the changes by hand. Every cell goes through `safe_cell`.
* Note text is stored but never logged (AGENTS.md rule 8).

## Phase 4: reasons and re-engineering

* **Reasons (E4, both parts, answer 5):** one reason list in `config/reasons.yaml` with groups for
  "why it is on my list", "why sent back" and "why reopened". Every form offers the list plus "Other",
  which takes custom text. Managers see how often each custom reason is used and can add the common ones to
  the file. `lesson_tags.yaml` is folded into the same list.
* **Re-engineering (E14, D17, answer 8):** an engineer or manager reopens an approved job with a reason. LP-Workflow
  tracks it through its own stages (above), shows it on a "Re-engineering" tab and in the Team page counts.
  The Light Plan update is: clear `engineering_approved`, set `status` to Engineering in Progress and
  populate `engineering_in_progress`. LP-Workflow also **detects** it when an export clears the approved date on
  its own and raises the escalation automatically.

## Phase 5: the Light Plan bot (later, separate project)

See `docs/LP_BOT.md`. Needs IT approval, a deliberate change to AGENTS.md rule 1, and real sign-in.

## Every phase

* A new Alembic revision for any table change (do not edit `0001_initial`); `make test-postgres`.
* Tests first where practical; `make check`; for UI changes the demo, `make brute-force`, `make journeys`
  and `make ui-audit`, and a look in light and dark at 768 and 390 px.
* `docs/DECISIONS.md` for each choice, `docs/QUESTIONS.md` for anything not yet decided.
* Synthetic data only. Feedback copied into the repository has names replaced with roles.

## Still open

* Real sign-in, so a decision names a real person (needs IT).
* Mail: sender mailbox, which events send email, and how often (deferred by the team).
* `lesson_tags.yaml` was kept separate from `reasons.yaml` rather than folded in, so existing lesson tags keep
  working. Fold them together if the team wants one list.

---

# Manager round (December 2026 review, Manager tab)

**Status (3 Dec 2026): built.** Everything in the table below except M7 and M8, which the team deferred.

Answers recorded in `docs/QUESTIONS.md` ("Manager tab"). Items M1 to M12 and D4, D7, D12, D16 refer to the
workbook.

| Item | Team said | Built as |
|---|---|---|
| M1, M5, M6 | Works | Unchanged |
| M2 | More filters, very searchable | More filters (permitting member, Light Plan status, permit status, town, decision state, re-engineering, older than N days, received between) in a "More filters" fold, and saved views per person |
| M3 | Auto-assign by market; link markets to engineers and permitting members in the app | **Markets & people** page. Several engineers (first is primary) and several permitting members per market. `markets.yaml` seeds it once, then the page is the only place |
| M4 | Permit rejected goes to the engineering redline stage | The job sits at Engineering review with a "permit rejected" flag; the engineer sends it back with a redline (answer 1: b); the vendor then has 2 business days |
| M7 | Daily audit | Not built: the team will plan a bot (answer 5) |
| M8 | Everyone gets their own list | Already true for engineers; manager e-mail not now (answer 7) |
| M9 | KPI and rejection-rate dashboard | **Team performance** page: engineer and vendor KPIs, both rejection rates (answer 6) |
| M10, D12 | No region limit | Nothing to build |
| M11 | Reassign engineer, vendor, permitting member | Per-job reassignment by managers; a vendor change goes to Light Plan through the update file (answer 4) |
| M12 | Our own analysis | Weekly trends on the Team performance page, not a copy of the daily report (answer 8) |
| D7 | No coordinator role | Managers assign; nothing to build |
| D16 | Unassigned goes on the manager's to-do | **Manager to-do** page |

## Who a job belongs to

Newest first wins: a manager's reassignment of that job, then active market cover, then the market's linked
people. Nobody left means **Unassigned** on the manager to-do. A market in the export that is not on the Markets
page is listed there too. Every change is an append-only row with who, when and why.

