# 05 | Record deliveries and permit activity

**Goal** — Enter a vendor revision and move through permitting as an engineer.

**Prerequisites** — 01, 04. Follow the [shared engineering and UI requirements](../LP_FLOW_IMPLEMENTATION.md) throughout.

## Build in order

1. Make a single manual Record delivery action for an assigned engineer. Look up the job, identify the vendor, enter revision or reference and actual received time, optionally add a note, and preview the reviewing engineer. Distinguish arrival time from entry time. Default to now in Eastern time, allow a legitimate earlier receipt, and flag ambiguous matches or dates for review. Unknown IDs belong in an intake exception for a manager. A note alone never moves a job.

2. Reuse `SUBMIT_DRAWINGS` and the existing decision engine. A valid first delivery or resubmission starts a new review period once. Capture source, actor and event ID, and make the receipt visible in the review list, job history and daily recap. Route a missing assignee to To-do with a clear warning. Provide a manual way to record receipt of as-builts during the pilot. Keep incoming files optional.

3. Add a scoped Engineering pilot capability for assigned engineers to record permit submission, authority approval or rejection and issuance, with evidence or reference and date. Show the actor as the engineer recording an outside event. Keep the responsible party visible. Preserve the existing transition rules, including the rejection and refiling loop. Account for shared markets and explicit job overrides. Viewing a job alone does not grant this capability.

4. Store both the effective receipt timestamp and recorded-at timestamp. Use the former for engineering_received and the due date. Some existing decision paths use the decision day, which loses a late-entered receipt. Ensure replay after restart uses the same effective date. For the pilot, limit delegated actions to the job override or designated primary engineer, with manager intervention for ambiguity. Keep unmatched receipts as durable pending cases for task 10.

## Start in the code

- [cadence/web/queries.py](../../cadence/web/queries.py), [cadence/web/views/workflow.py](../../cadence/web/views/workflow.py), [cadence/workflow/model.py](../../cadence/workflow/model.py), [cadence/workflow/logic.py](../../cadence/workflow/logic.py)
- [cadence/store/workflow.py](../../cadence/store/workflow.py), [cadence/rules/aging.py](../../cadence/rules/aging.py), [config/rules.yaml](../../config/rules.yaml)

Check `can_decide`, `can_vendor_update`, `can_permit_update` and `job_actions` for both the form and the write endpoint.

## Acceptance examples

Pass when one engineer can record the entire scenario without impersonating anyone. Check a same-day forward of the same revision, genuine new revision, late-entered Friday arrival, two simultaneous submissions, missing job, wrong assignment, held or cancelled job, and rejection followed by reapproval. Keep the existing two-business-day review rule pending a timing decision.

## Focused verification

```sh
pytest tests/test_initial_workflow.py tests/test_roles_sessions.py tests/test_concurrency.py
```

These suites are starting points. Add regression cases for the acceptance examples above. Apply the [completion contract](../LP_FLOW_IMPLEMENTATION.md#completion-contract-for-every-task) before committing.

[Previous task](04-review.md) · [All tasks](../LP_FLOW_IMPLEMENTATION.md) · [Next task](06-markups.md)
