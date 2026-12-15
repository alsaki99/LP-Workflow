# 03 | Compare team workloads and drill into any count

**Goal** — Find who has work and reassign a job in place.

**Prerequisites** — 02. Follow the [shared engineering and UI requirements](../LP_FLOW_IMPLEMENTATION.md) throughout.

## Build in order

1. Extend /board and its API. In Team, group Overview, Workload, To-do and Completed Work with stable URLs and one selected destination. Keep existing links working. Default to an all-engineer comparison on a laptop with one row per engineer, followed by Unassigned. Show counts for Needs review, Priority One, Late and Waiting, plus the oldest outstanding review. Count each job once in the open total. A selected row opens that engineer's jobs in place. Retain the existing column board as a secondary view.

2. Use the existing primary-owner grouping for totals. Today board columns take the first assignee or watcher while linked queues can match every watcher. Create a board-scoped drill-down that shares exactly the board's primary-owner and open-job criteria. Preserve existing broader access and coverage elsewhere. Carry selected engineer, market, holder, late, priority and search through every count link, more-results link, job and return. Add /board to safe back links. Show all matching jobs across pages in an export. Keep priority metadata in the workbook and source-format rows in CSV. Retain access to zero-work engineers.

3. Put Assign or Transfer on each selected job. Use the existing assignment pathway, show the current and proposed owner, require a replacement reason and preserve the board return URL. Task 11 adds multi-job transfer. Keep dashboard values distinct for all open jobs, reviews due now and waiting with other parties. A job may be both late and Priority One. The category counts overlap. Never add them together as a team total.

## Start in the code

- [cadence/web/queries.py](../../cadence/web/queries.py), [cadence/web/views/board.py](../../cadence/web/views/board.py), [cadence/web/views/items.py](../../cadence/web/views/items.py), [cadence/web/api/manager.py](../../cadence/web/api/manager.py)
- [cadence/web/templates/board.html](../../cadence/web/templates/board.html), [cadence/web/templates/base.html](../../cadence/web/templates/base.html), [cadence/web/templates/_macros.html](../../cadence/web/templates/_macros.html)
- [cadence/web/static/app.css](../../cadence/web/static/app.css), [cadence/web/static/app.js](../../cadence/web/static/app.js)

Trace `engineer_board`, `_board_order`, `user_queue` and `BACK_LABELS`.

## Acceptance examples

Pass when every clicked count matches the exact job IDs shown and downloaded, including a shared market, unassigned permitting, a direct assignment and more jobs than the board display cap. Use the 600-project replay to examine density. At 390 px let the manager select one engineer without sideways page scrolling.

## Focused verification

```sh
pytest tests/test_board.py tests/test_manager.py tests/test_api.py
```

These suites are starting points. Add regression cases for the acceptance examples above. Apply the [completion contract](../LP_FLOW_IMPLEMENTATION.md#completion-contract-for-every-task) before committing.

[Previous task](02-priority.md) · [All tasks](../LP_FLOW_IMPLEMENTATION.md) · [Next task](04-review.md)
