# 02 | Add the Priority One override

**Goal** — Move one urgent job ahead without changing its deadline.

**Prerequisites** — 01. Follow the [shared engineering and UI requirements](../LP_FLOW_IMPLEMENTATION.md) throughout.

## Build in order

1. Implement a single on/off Priority One flag. A manager can set or clear it from a board card or job, optionally adding a short reason. Show who changed it and when in the job history. Preserve the original wait, due date, owner and late status. A new urgent job can precede an older overdue one. Late and Priority One are independent and can both be true.

2. Store priority history as append-only events. Derive the active flag once for the job. Reuse the current manager permission convention and explicitly test the admin policy. Engineers see it. Enforce writes on the server. Use a single sorting helper that puts flagged jobs first in each relevant worklist, keeps existing time ordering within each group and has a stable job-key tie breaker. Support priority filters in the queue, board, API and related filtered reports.

3. Proposed default pending confirmation — keep the flag through active handoffs and reassignment. Resolve it on completion or cancellation, and start a reopened cycle unflagged. Record the resolution. Never reset a deadline by reprioritizing.

4. Keep the board's earliest-due ordering and the engineer queue's longest-wait ordering within each priority group. Refactor `oldest()` so a flagged recent job cannot become the reported oldest. Recompute the late count from deadlines. Verify that marking a one-day-old job ahead of a five-day-old job leaves “oldest wait” at five. Keep a visible toggle and state label even if drag-and-drop is added later.

## Start in the code

- [cadence/core/models.py](../../cadence/core/models.py), [cadence/workflow/model.py](../../cadence/workflow/model.py), [cadence/workflow/logic.py](../../cadence/workflow/logic.py), [cadence/services.py](../../cadence/services.py)
- [cadence/store/tables.py](../../cadence/store/tables.py), [cadence/store/workflow.py](../../cadence/store/workflow.py), [migrations/versions/](../../migrations/versions/)
- [cadence/rules/workitems.py](../../cadence/rules/workitems.py), [cadence/web/queries.py](../../cadence/web/queries.py), [cadence/web/views/workflow.py](../../cadence/web/views/workflow.py), [cadence/web/api/](../../cadence/web/api/)

Keep `oldest()` independent of priority sorting.

## Acceptance examples

Pass when toggling a newer job moves it immediately on both screens, clearing restores its ordinary place, and a refresh preserves the result. Test equal due dates, missing dates, duplicate job IDs, shared-market assignments, repeated clicks, concurrent edits and a read-only engineer. Cover migration of old rows.

## Focused verification

```sh
pytest tests/test_rules.py tests/test_board.py tests/test_concurrency.py
```

These suites are starting points. Add regression cases for the acceptance examples above. Apply the [completion contract](../LP_FLOW_IMPLEMENTATION.md#completion-contract-for-every-task) before committing.

[Previous task](01-pilot.md) · [All tasks](../LP_FLOW_IMPLEMENTATION.md) · [Next task](03-workload.md)
