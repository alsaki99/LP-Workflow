# 13 | Verify manual updates, corrections and closeout

**Goal** — Track which revision someone copied and which work still needs review.

**Prerequisites** — 07, 09–12. Follow the [shared engineering and UI requirements](../LP_FLOW_IMPLEMENTATION.md) throughout.

**User story.** A manager can answer which changes someone has applied in Light Plan, which ones changed again, and why a job was reopened or corrected.

## Build in order

1. Start from task 09's current-state change report. Add a manual verification ledger keyed by job identity and the exact exported field values plus source revision. Show Awaiting manual entry, Reported applied, Needs review and Superseded. Label confirmations as human reports. The app cannot independently observe the external system in initial mode.
2. Keep downloads read-only. A separate manager action records the reviewed values, version, actor and timestamp. Support an optional reference and mismatch reason. In the pilot use synthetic confirmation. Gate live confirmation by the approved role policy. An amended job becomes outstanding again even if someone downloaded an older file.
3. Compare the current state with the last confirmed version as well as the opening row. A status that goes from A to B to A still needs manual attention if B was copied. A priority-only change has no effect on the external row. Check every job again before batch confirmation. Leave newer versions outstanding and report precise stale rows.
4. Provide a correction path for a mistaken receipt, wrong job match, incorrect handoff or verification mistake. Preserve all original records and decision hashes. Require a reason and a link to the original event. Support a compensating correction for a safe latest event. If dependent decisions, attachments or later acknowledgements exist, open a review case with the affected steps and require an explicit resolution. Prevent silent history rewrites.
5. Before closing a job show permit, construction and revision evidence, outstanding return files, open rework, blockers and manual-entry status. Keep operational completion and external verification separate. Gate closure only on confirmed business rules. Route any required exception to a manager with reason. Keep completed, held and cancelled work searchable. Reopening starts a fresh cycle and preserves prior closeout.
6. Add a filterable audit view and Excel history with job, event, actor, timestamp, prior and new values, reason and version. A source-format CSV contains only eligible job rows. Reuse existing access checks for files and omit private storage paths.

## Start in the code

- `cadence/web/queries.py` — `lp_update_rows`, `current_lp_updates`, `workflow_detail`.
- `cadence/web/views/workflow.py` — `lp_updates`. Reuse `cadence/web/reporting.py`, `cadence/store/workflow.py` and `cadence/workflow/logic.py`.
- Keep acknowledgement state separate from the existing recurring-snapshot confirmed or contradicted state. Retain the recurring behavior for historical tests.

## Acceptance examples

- Download a change twice. It remains outstanding. Confirm version B, then record C. Version B is historical and C is pending. A delayed confirmation of B cannot clear C.
- A is the baseline. Confirm B and then return the job to A. A appears as an outstanding update. Reprioritizing it does not generate a separate Light Plan change.
- Revoke a mistaken manual confirmation with a reason. The audit shows both entries. An engineer without that authority can request review without signing off.
- A completed job with missing required closeout evidence appears for review. Reopen twice, verify each cycle and attachment independently, and confirm the decision chain remains valid.

## Focused verification

```sh
pytest tests/test_review_changes.py tests/test_report_exports.py tests/test_concurrency.py
```

These suites are starting points. Add regression cases for the acceptance examples above. Apply the [completion contract](../LP_FLOW_IMPLEMENTATION.md#completion-contract-for-every-task) before committing.

[Previous task](12-follow-up.md) · [All tasks](../LP_FLOW_IMPLEMENTATION.md) · [Next task](14-performance.md)
