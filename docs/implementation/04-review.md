# 04 | Build the engineer review workspace

**Goal** — Review the next drawing without losing the list.

**Prerequisites** — 02–03. Follow the [shared engineering and UI requirements](../LP_FLOW_IMPLEMENTATION.md) throughout.

## Build in order

1. Keep My actions, Waiting on others and My Completed Work. Put one search and filter bar above compact rows. Show project first, then ID, current holder, received time or date, due date and the next action. Put Priority One first. Show a separate Late label and due date. Display active filters as removable chips, expose saved views and downloads, and retain the all-assigned JSON label so the distinction from a filtered download is clear.

2. On wide screens open a selected job in an adjacent review pane with owner, deadline, latest note, file revision and allowed actions above the history. Keep a real URL for the full job and normal browser Back behavior. At narrow widths use the full job page and a visible Back to results link. Preserve scroll, focus and filters. After a handoff show the new owner and a Review next action. If the list is empty offer a relevant route to waiting or completed work.

3. Reuse Jinja partials for both surfaces. Each action previews its resulting status and owner, preserves an invalid draft, and confirms exactly once. Keep the current keyboard shortcuts and a working no-JavaScript path. Put rare actions behind More actions, with redline and approval immediately discoverable.

4. At desktop width keep the selected job identity pinned while reviewing history. At tablet width collapse the roster or use one pane at a time. Keep ordinary routes and Back navigation working even if scripts fail. Add visible compact/comfortable density controls, saved filters, a sticky header and a consistent download menu. Use a short transition and respect reduced motion. A stale save must not advance to another item.

## Start in the code

- [cadence/web/views/queue.py](../../cadence/web/views/queue.py), [cadence/web/views/items.py](../../cadence/web/views/items.py), [cadence/web/views/completed.py](../../cadence/web/views/completed.py)
- [cadence/web/templates/queue.html](../../cadence/web/templates/queue.html), [cadence/web/templates/item.html](../../cadence/web/templates/item.html), [cadence/web/templates/_stage_actions.html](../../cadence/web/templates/_stage_actions.html)
- [cadence/web/templates/_queue_filters.html](../../cadence/web/templates/_queue_filters.html), [cadence/web/templates/_macros.html](../../cadence/web/templates/_macros.html), [cadence/web/static/app.js](../../cadence/web/static/app.js)

Keep the full job page and the review pane on the same action definitions.

## Acceptance examples

Pass when a keyboard user opens the third filtered job, enters a reason, corrects a validation error, completes the review and returns to the right row without losing filters. Verify a second tab changing the job, the final item on a page, browser Back, and a phone workflow. Completed totals distinguish jobs and reviews.

## Focused verification

```sh
pytest tests/test_user_flows.py tests/test_ui_design.py tests/test_completed_work.py
```

These suites are starting points. Add regression cases for the acceptance examples above. Apply the [completion contract](../LP_FLOW_IMPLEMENTATION.md#completion-contract-for-every-task) before committing.

[Previous task](03-workload.md) · [All tasks](../LP_FLOW_IMPLEMENTATION.md) · [Next task](05-intake.md)
