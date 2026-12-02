# The Light Plan update bot: instructions for when it is built

**Status: planned, not built, not approved.** The team decided (December 2026 review, D2, D19, E10) that
Cadence's own decision log is the official engineering record and that a bot will later bring Light Plan in
line with it. This file is the brief for that bot, so it can be built without re-deciding anything.

Until the steps in "Before any code" are done, AGENTS.md rule 1 stands: **nothing in this repository writes
to Light Plan**, and no AI tool should build the bot or any Light Plan login, API client or browser
automation.

## Before any code

1. **IT and the Light Plan owner approve it in writing**: which mechanism (official API, bulk upload, or
   something else the vendor supports), which service account, and which fields it may change.
2. **AGENTS.md rule 1 is changed deliberately** by a person, in its own pull request, naming the bot as the
   only exception. The Cadence web app itself stays read-only.
3. **Real sign-in (SSO) is live in Cadence**, so every decision the bot applies names a real person.
4. The decision log (`docs/PLAN.md` Phase 3) is built, and the Light Plan update file has been used by hand
   for long enough that the team trusts it.

## Shape

* **A separate process**, ideally a separate repository or package. It is not part of the web app, so the
  app never holds Light Plan credentials.
* **Input:** only the Light Plan update file from Cadence (`cadence lp-updates`). It never reads Cadence's
  database directly and never decides anything itself.
* **Output:** changes in Light Plan, plus a result file (applied, skipped, failed, with reasons) that Cadence
  imports so each decision's sync state is recorded.
* **Credentials** come from the host's secret store through environment variables. Never in a file, a
  repository or a log.

## What it changes in Light Plan

Field names are the export's own column names.

| Cadence decision | `status` | Date fields | Other fields |
|---|---|---|---|
| Approve | Engineering Approved | set `engineering_approved` to the decision date | none |
| Send back (redline) | Engineering Redline | set `internal_redline` to the decision date | the reason goes to the internal-redline notes field, if the team approves that |
| Reopen (re-engineering) | Engineering in Progress | clear `engineering_approved`; set `engineering_in_progress` to the decision date | none |

Nothing else is written. Permit fields are never touched.

## Rules the bot must follow

* **Check before writing.** Read the job's current status first. Apply the change only if Light Plan still
  shows the status the decision was based on (the file carries it). Otherwise skip and report a conflict;
  a person resolves it.
* **Idempotent.** Each decision has an ID. Applying the same file twice changes nothing the second time.
* **Dry run by default.** A run prints what it would change; a separate, explicit flag applies it.
* **Small batches and a kill switch.** A setting stops all writes at once. Rate-limit to whatever the Light
  Plan owner agrees.
* **Logs** carry decision IDs, job IDs and outcomes only. Never note or reason text (AGENTS.md rule 8).
* **No silent failure.** Every decision in the input appears in the result file.

## How Cadence uses the result

The next export should show each applied change. Cadence marks the decision "confirmed by export". If the
export disagrees, Cadence raises `DECISION_NOT_IN_EXPORT` and the item appears on the Exceptions page.

## Effect on "data is old" (E10)

Today the banner warns when the last import is older than `CADENCE_STALE_DATA_HOURS`. Once decisions are made
in Cadence and pushed by the bot, Cadence is ahead of Light Plan between exports. The banner should then say
how many decisions are still waiting for Light Plan, not only how old the export is.
