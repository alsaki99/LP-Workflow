# 06 | Attach markups to each revision

**Goal** — Retrieve the exact print and redline from any review round.

**Prerequisites** — 04–05. Follow the [shared engineering and UI requirements](../LP_FLOW_IMPLEMENTATION.md) throughout.

## Build in order

1. Place Add markups beside the required send-back reason. Support multiple files, display filename and size, remove an unsaved selection, and show clear retry and completion states. On the job, group incoming prints and outgoing markups under their exact revision, with an accessible download, author and time. Retain earlier versions even if a newer file has the same name. Preserve the current email exchange by labeling what was recorded and what was actually sent.

2. Use a storage interface with a private local implementation for synthetic tests. Keep file bytes outside the web root and Git. Save durable storage IDs and file metadata against the job plus decision or receipt. Require job access on every download. Use approved size and type settings. Give IT a clear integration point for internal file storage or approved SharePoint. Public demo data must stay synthetic, with built-in samples in place of arbitrary persistent file uploads.

3. Stage files first. Finalize the decision and references together after successful storage. On failure keep the draft, avoid moving the job, and clean up unlinked objects. Make retries safe. A redline reason remains required. Treat file attachment as optional until the team explicitly makes it mandatory.

4. Use two same-named sample PDFs with different content and confirm the correct bytes download from each historical revision. A network or storage failure must never produce an orphaned decision. Show a clear Reselect files message if the browser loses file selection. Use a private fake storage adapter for tests, and preserve the current one-time Admin import lock.

## Start in the code

- [cadence/web/templates/_stage_actions.html](../../cadence/web/templates/_stage_actions.html), [cadence/web/templates/item.html](../../cadence/web/templates/item.html), [cadence/web/views/items.py](../../cadence/web/views/items.py), [cadence/web/views/workflow.py](../../cadence/web/views/workflow.py)
- [cadence/store/tables.py](../../cadence/store/tables.py), [cadence/store/workflow.py](../../cadence/store/workflow.py), [migrations/versions/](../../migrations/versions/)

Create a job attachment handler separate from the Admin import path.

## Acceptance examples

Pass with two review cycles, multiple markups, a replacement filename, a failed second upload, retry, refresh, download by an authorized user, and a different job's viewer. The original file and each later revision must remain retrievable.

## Focused verification

```sh
pytest tests/test_initial_workflow.py tests/test_store.py tests/test_roles_sessions.py
```

These suites are starting points. Add regression cases for the acceptance examples above. Apply the [completion contract](../LP_FLOW_IMPLEMENTATION.md#completion-contract-for-every-task) before committing.

[Previous task](05-intake.md) · [All tasks](../LP_FLOW_IMPLEMENTATION.md) · [Next task](07-construction.md)
