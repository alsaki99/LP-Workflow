# 10 | Run morning triage and resolve intake exceptions

**Goal** — Give unmatched deliveries, new jobs and data issues an owner.

**Prerequisites** — 03, 05, 09. Follow the [shared engineering and UI requirements](../LP_FLOW_IMPLEMENTATION.md) throughout.

**User story.** At the start of the day a manager can account for a new print, an ambiguous job number, an ownerless return and a duplicate email without inventing a Light Plan ID.

## Build in order

1. Extend the existing To-do and Exceptions views. Preserve unassigned engineering, unassigned permitting, unlinked markets, contradictory records, ownerless rework, stale notes and expiring coverage. Add unmatched deliveries, duplicate candidates and incomplete new jobs. Replace the positional “first five sections” count with named categories and an explicit actionable flag used by page, badge and API.
2. Create an intake case for a receipt without a reliable job match. Store the original reference, source, actual arrival, revision, responsible person, status and resolution history. Let managers claim it, request clarification with a next-check date, link to a specific existing record, or resolve as duplicate with a reason. Show possible matches with market, vendor, revision, suffix and object ID. An ambiguous match always needs a deliberate choice.
3. Allow a genuine post-cutover project to enter as a proposed job without reopening file import. Assign a private internal case ID. A manager enters verified source identifiers and required fields, previews the match and confirms creation once. Represent it as a local job added alongside the baseline. Require uniqueness checks, validate using existing vocabulary, and keep incomplete cases out of source-format exports. If creating jobs has not been authorized for live use, restrict this path to the synthetic pilot and expose a pending queue.
4. Link or create the job and apply the original delivery through task 05 in one operation. Keep the original receipt time. A duplicate resolution leaves the review clock, workload and decision totals intact. Closing and reopening a case records the actor and reason. If the job is held, cancelled or already completed, route to an explicit disposition before moving any stage.
5. Show Open, Assigned to me, Waiting for information and Resolved. Filter by cause, market, owner, age and reference. Separate case count from distinct jobs. Provide Excel for all selected cases and source CSV only for linked eligible jobs. Replace truncation at the current display limit with pagination or complete filtered drill-downs.

## Start in the code

- `cadence/web/queries.py` — `manager_todo`, `todo_count`, `list_exceptions`.
- `cadence/web/views/workflow.py` — `TODO_SECTIONS`, `_todo_entries`, `todo_page`. Also inspect `cadence/web/api/manager.py`, `templates/todo.html` and `templates/exceptions.html` under the web package.
- `cadence/services.py` and `cadence/workflow/logic.py` — `owned_overlay` currently starts from baseline rows. Ensure approved new local jobs reach lookup, queues, exports and saved history.
- Reuse the receipt, permission and transaction paths introduced in task 05.

## Acceptance examples

- Two records share a display ID. Selecting the second updates only the chosen object. Two managers resolving the same case produce one receipt.
- A Friday delivery is matched on Monday. The saved arrival stays Friday. A forwarded copy creates no extra review or workload entry.
- Confirm a previously unknown project, restart, and find it in its owner's queue. The opening import count stays one. Incomplete cases have zero Light Plan rows.
- Filter 105 cases by market. The badge, displayed total, pagination and workbook reconcile. Advisory cases are clearly distinguished from actionable cases.

## Focused verification

```sh
pytest tests/test_manager.py tests/test_quality_dedupe.py tests/test_initial_workflow.py
```

These suites are starting points. Add regression cases for the acceptance examples above. Apply the [completion contract](../LP_FLOW_IMPLEMENTATION.md#completion-contract-for-every-task) before committing.

[Previous task](09-changes.md) · [All tasks](../LP_FLOW_IMPLEMENTATION.md) · [Next task](11-coverage.md)
