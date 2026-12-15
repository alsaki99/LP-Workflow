# 09 | Prove each change in Excel and Light Plan exports

**Goal** — Show the original row, decisions and current row together.

**Prerequisites** — 02, 05–08. Follow the [shared engineering and UI requirements](../LP_FLOW_IMPLEMENTATION.md) throughout.

## Build in order

1. Add a Changes view for one job and for a manager's filtered selection. Show the opening snapshot value, each recorded transition, the current effective value, actor, event time and next owner. Label the result Saved in LP Flow and identify fields for manual entry in Light Plan. Exporting a file is a download. Only a separate human confirmation can record that someone applied an update. Use task 13 for confirmation and keep live permissions configurable.

2. Offer a review workbook with clearly labeled sheets for changed fields, activity and review totals. Link files via authenticated job references. Keep all job CSV exports and Light Plan JSON in the exact engineering-editor source order with the existing 46-column contract, date handling, source spellings, blank values, notes, redline summaries and route colors. Put LP Flow-only details in Excel. Preserve imported note text. Agree on how new review notes map to the source fields. Until then show them separately in history and the workbook.

3. Compare the original and effective records from the shared projection. A job can have several review events and one latest source row. Preserve the current Completed Work event totals and distinct-job counts. Verify exported IDs across pagination and all filters. Keep all-assigned JSON independent of queue filters.

4. Put Changes next to History on the job. Show field, opening value, previous value and current value, plus the review event, actor and time. Keep the operational workbook separate from the 46-column file. The first release supports manual copying. Task 13 adds an explicit version-specific acknowledgement in synthetic mode. Treat repeated downloads as read-only operations.

## Start in the code

- [cadence/web/reporting.py](../../cadence/web/reporting.py), [cadence/normalize/normalizer.py](../../cadence/normalize/normalizer.py), [cadence/web/queries.py](../../cadence/web/queries.py)
- [cadence/web/views/workflow.py](../../cadence/web/views/workflow.py), [cadence/web/views/items.py](../../cadence/web/views/items.py), [cadence/web/views/export.py](../../cadence/web/views/export.py), [cadence/web/views/manager.py](../../cadence/web/views/manager.py), [cadence/web/views/completed.py](../../cadence/web/views/completed.py)

Trace `lp_update_rows`, `current_lp_updates`, `light_plan_csv` and `to_light_plan_row`.

## Acceptance examples

Pass by reading back real generated files in tests. For one staged job compare the source row before receipt, after send-back, after approval and after permit issuance. Check repeated reviews, multiline notes, leading zeros, special characters, empty results, date boundaries and a filtered export of two pages. Confirm the opening snapshot is intact. No request goes to Light Plan.

## Focused verification

```sh
pytest tests/test_report_exports.py tests/test_completed_work.py tests/test_review_changes.py
```

These suites are starting points. Add regression cases for the acceptance examples above. Apply the [completion contract](../LP_FLOW_IMPLEMENTATION.md#completion-contract-for-every-task) before committing.

[Previous task](08-recap.md) · [All tasks](../LP_FLOW_IMPLEMENTATION.md) · [Next task](10-triage.md)
