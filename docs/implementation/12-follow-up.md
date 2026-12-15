# 12 | Manage blockers, commitments and escalation

**Goal** — Know who owes a response and when to follow up.

**Prerequisites** — 05, 07–08, 10–11. Follow the [shared engineering and UI requirements](../LP_FLOW_IMPLEMENTATION.md) throughout.

**User story.** When an engineer, vendor, authority or construction contact owes a response, a manager can identify the next person to act and the person responsible for chasing it.

## Build in order

1. Extend To-do with Due today, Overdue, Waiting for reply and Escalated. Include engineering items with no recent substantive update, missed vendor forecasts, redline returns, permit decisions, stalled construction changes and missing GDBs or as-builts. Distinguish an explicitly promised date from a workflow deadline and a manager's next check. Keep existing configurable thresholds.
2. Let a manager create a follow-up from the job or queue with reason, accountable internal owner, outside party, requested outcome, due or next-check date and an optional note. Show the latest relevant file, last update, current holder and elapsed wait. Record contact manually. Offer copyable reminder text for the user's own mail client. The pilot sends no external messages.
3. Support record response, revise promise, remind later with reason, escalate, transfer ownership, resolve and reopen. Append history for each action. Keep original and revised promises. Snoozing affects the reminder only. A note, follow-up or revised forecast must never erase an earlier missed commitment from historical reporting.
4. Tie follow-ups to a specific job, revision and obligation. Resolve an outstanding return when the matching revision arrives, with an explicit resolution event. Preserve unrelated blockers. An authority rejection creates a new corrective obligation. A hold pauses applicable workflow clocks only according to existing rules. Surface held work for a dated review. Route cancellation or supersession to a documented closure outcome.
5. Provide a separate path for an ad hoc issue outside the normal stages. Let the engineer flag it for their manager without inventing a new external status. Use existing re-engineering triage for design rework. Keep a missed callback separate from an engineering reopen.
6. Show pending follow-ups and ownership in the job, To-do, the engineer recap and a manager end-of-day preview. Link each line back to the exact filtered set. Include unresolved, newly escalated and closed counts. Handle failed previews and retries without claiming mail was sent.

## Start in the code

- `cadence/web/queries.py` — `manager_todo`, `workflow_detail`, `reengineering_rows`.
- `cadence/web/views/workflow.py` — `forecast`, `note`, `triage`, `close`. Reuse the existing reason and forecast context.
- `cadence/workflow/logic.py`, `cadence/rules/aging.py`, `cadence/digest/` and task 08's event window. Existing late-without-note logic looks at whether a note exists. An old note may predate the current revision.

## Acceptance examples

- A vendor promises Monday, misses it, promises Wednesday and delivers Tuesday. Show the Monday miss, the later promise and actual return. Close only that return's follow-up.
- A Friday postponement to Monday keeps the actual overdue age visible. A staff transfer preserves the dates and moves the next reminder to the intended owner.
- A held project remains in the held review list. An unrelated note cannot resolve it. One field issue and one vendor chase on the same job close independently.
- Two managers escalating the same obligation produce one current escalation. Verify the manager preview, engineer visibility and a zero-item day.

## Focused verification

```sh
pytest tests/test_workflow.py tests/test_manager.py tests/test_digest_reports.py
```

These suites are starting points. Add regression cases for the acceptance examples above. Apply the [completion contract](../LP_FLOW_IMPLEMENTATION.md#completion-contract-for-every-task) before committing.

[Previous task](11-coverage.md) · [All tasks](../LP_FLOW_IMPLEMENTATION.md) · [Next task](13-reconcile.md)
