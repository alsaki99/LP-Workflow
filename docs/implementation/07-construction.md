# 07 | Add construction and post-issuance rework

**Goal** — Trace a field change through correction and closeout.

**Prerequisites** — 05–06. Follow the [shared engineering and UI requirements](../LP_FLOW_IMPLEMENTATION.md) throughout.

## Build in order

1. Extend the existing reopen and escalation flow. Give issued jobs an explicit construction state and a Record field change action. Capture a reason category, detail, revision, source, owner and associated files. Support redesign, supplement and addendum. Preserve the original issuance, project identity and permit history. Expose each cycle in the job timeline, manager workload and re-engineering report.

2. Use an LP Flow construction record alongside the source statuses. Keep the existing Light Plan vocabulary. Avoid silently treating a construction event as a new permit status. Support configurable, tested paths for returning to construction after engineering approval and routing a required supplement back for permitting. Require a recorded routing decision when the route is ambiguous. Provide a manager exception when nobody owns it. Keep construction responsibility visible even while only Engineering users have access to the pilot.

3. Proposed test sequence — issuance, construction, field revision, review, resume construction or refile, GDB/as-built receipt, closeout. Confirm whether GDBs run in parallel and which evidence permits closeout before enabling the final policy. Prevent an old as-built receipt from auto-closing a new cycle. Preserve existing completed jobs during migration. Keep rework history on reopen.

4. Keep existing long-lived completed records readable. For the pilot require an explicit construction event on eligible issued jobs and default older records to their existing interpretation. Ensure open construction work has a primary engineer, a next action and visibility on the board. Test direct resume and refiling separately. Update any six-stop labels, exports, filters, generated route documentation and matching seed configuration.

## Start in the code

- [config/rules.yaml](../../config/rules.yaml), [seed/config/](../../seed/config/), [cadence/rules/stages.py](../../cadence/rules/stages.py), [cadence/rules/workitems.py](../../cadence/rules/workitems.py)
- [cadence/workflow/logic.py](../../cadence/workflow/logic.py), [cadence/web/queries.py](../../cadence/web/queries.py), [cadence/reports/stages_table.py](../../cadence/reports/stages_table.py), [docs/STAGES.md](../../docs/STAGES.md)

Use `cadence stages` to refresh the generated table. Keep the surrounding guide and run the stage matrix tests.

## Acceptance examples

Pass with a direct closeout, repeated field changes, a supplement requiring refiling, a rejected supplement, an issued job with prior as-builts, and jobs on hold or cancelled. Test the existing status matrix and the new cycle states.

## Focused verification

```sh
pytest tests/test_stages.py tests/test_workflow.py tests/test_initial_workflow.py
```

These suites are starting points. Add regression cases for the acceptance examples above. Apply the [completion contract](../LP_FLOW_IMPLEMENTATION.md#completion-contract-for-every-task) before committing.

[Previous task](06-markups.md) · [All tasks](../LP_FLOW_IMPLEMENTATION.md) · [Next task](08-recap.md)
