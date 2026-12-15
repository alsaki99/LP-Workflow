# 11 | Balance assignments, absences and market coverage

**Goal** — Move selected jobs safely and see what happens when coverage ends.

**Prerequisites** — 02–03, 10. Follow the [shared engineering and UI requirements](../LP_FLOW_IMPLEMENTATION.md) throughout.

**User story.** An engineer calls out while holding urgent work. A manager can compare capacity, cover the market temporarily and reassign three particular jobs without changing the rest of the roster.

## Build in order

1. Reuse the Workload selection and Markets roster. Show primary responsibility, secondary coverage and direct job overrides separately. For each engineer show review count, due today, late, Priority One and current coverage dates. Show work still with vendors or authorities separately from actionable reviews. Use counts as workload indicators. Estimate hours only if the team supplies an effort model.
2. Provide four explicit commands. Assign an unowned job, transfer selected jobs, add temporary market cover, and change a market's primary engineer. Include a clear action to return a single override to its market rule. Explain which current and future jobs each affects. Putting a person on cover must not silently replace the primary owner.
3. For a transfer let the manager select exact jobs across pages and review a stable list of IDs, source and destination, current and projected totals, urgent jobs, deadlines, existing overrides and ineligible rows. Require a reason when replacing someone. Changing the filter must not silently extend selection. Preserve the single-job action from task 03.
4. Apply a confirmed eligible batch in one transaction. Check each job and its assignment version inside the lock. If any row is stale, apply none and let the manager refresh the preview. Store the batch identifier and individual assignment history. A repeated confirmation produces one batch. Implement reversal as a new reviewed transfer and flag intervening changes.
5. Add a coverage timeline with start, inclusive end, active, ending soon and expired states. Warn on overlaps, gaps and removal of the final eligible owner. Expiry recomputes access and reveals stranded work. Preview roster removal, offboarding and return from absence. Carry deadlines, priority and original reviewer credit through the changes.
6. Keep the manager on the same filtered list after saving. Show the new owner, number of moved jobs and an accessible history link. Export job rows in Light Plan format and assignment evidence in Excel.

## Start in the code

- `cadence/web/views/workflow.py` — `assign`, `coverage_add`, `coverage_end`, `markets_people`.
- `cadence/store/workflow.py` — `add_assignment`, `change_markets`, `end_cover`, record loading and change signature. Refactor the existing single-record write to share validation and transaction logic.
- `cadence/workflow/logic.py` — `latest_assignments`, `finish` and effective market coverage. Inspect `cadence/web/templates/markets.html` and `board.html`.

## Acceptance examples

- A has seven review jobs and B has two. Move three A jobs to B. The new counts are four and five. The team still has nine. Existing due dates and priority flags survive.
- Adding a watcher leaves the unique team total at nine. Ending cover removes temporary access while a valid direct job override survives.
- Another manager changes one selected assignment. The stale batch changes zero jobs. Refresh and resubmit once. The audit lists a reason and actor for each changed row.
- Exercise overlapping cover, early termination, a removed engineer, cross-market specialist work, a closed job in a selection and reversal after one case has moved on.

## Focused verification

```sh
pytest tests/test_manager.py tests/test_roles_sessions.py tests/test_concurrency.py
```

These suites are starting points. Add regression cases for the acceptance examples above. Apply the [completion contract](../LP_FLOW_IMPLEMENTATION.md#completion-contract-for-every-task) before committing.

[Previous task](10-triage.md) · [All tasks](../LP_FLOW_IMPLEMENTATION.md) · [Next task](12-follow-up.md)
