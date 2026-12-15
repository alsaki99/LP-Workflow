# 01 | Prepare a persistent synthetic pilot and LP Flow branding

**Goal** — Reopen the same job after a restart.

**Prerequisites** — Start here after reading the guide. Follow the [shared engineering and UI requirements](../LP_FLOW_IMPLEMENTATION.md) throughout.

## Build in order

1. Inspect `git status` and recent commits, verify the remote and run `git fetch origin`. Start `codex/lp-flow-engineering-pilot` from `origin/main` in a clean checkout, or resume the existing implementation branch. Preserve others' work. Follow the host's worktree instructions when a new checkout is needed. Record the baseline test results and existing issues before editing.

2. Build a repeatable local pilot with a disposable, persistent synthetic DB and `CADENCE_IMPORT_MODE=initial`. Run `cadence db upgrade` once per schema release. Import a stable fake Light Plan opening export once, with multiple engineers, one shared market, a specialist, an unassigned job and a job at each key stage. Include one vendor-held job for the complete walkthrough. Reopening a process must read the saved state. Provide a separate command for a fresh trial DB.

3. Rename product-facing titles, navigation, messages, printed views, email subjects and walkthrough copy to LP Flow. Preserve public paths, commands, `CADENCE_` settings, package names, file contracts and the workspace portal. Update instructions for the initial import and the simulated replay distinctly.

4. Keep the hosted role picker and password gate beside the existing analysis tile. For the isolated initial-mode fixture include eight synthetic engineers, an empty queue, one overdue review, a job that can go through two revisions, and a late vendor commitment. Use a fixed clock in tests. Document the exact startup and restart commands once verified. A fresh fixture must require an explicit new target, so nobody resets a running trial by mistake.

## Start in the code

- [app.py](../../app.py), [cadence/settings.py](../../cadence/settings.py), [cadence/web/app.py](../../cadence/web/app.py), [cadence/demo.py](../../cadence/demo.py)
- [cadence/web/templates/base.html](../../cadence/web/templates/base.html), [cadence/web/templates/portal.html](../../cadence/web/templates/portal.html), [cadence/web/templates/login.html](../../cadence/web/templates/login.html), [cadence/web/templates/email/](../../cadence/web/templates/email/), [cadence/digest/builder.py](../../cadence/digest/builder.py)
- [scripts/demo.sh](../../scripts/demo.sh), [scripts/seed_demo.sh](../../scripts/seed_demo.sh), [seed/README.md](../../seed/README.md)

## Acceptance examples

Pass when a failed opening file leaves intake open, a successful one locks it, a second successful load is refused, and a saved note survives restarting the local app. Verify that the hosted synthetic entry point retains the existing password gate, five personas, role switch, and isolated Admin exercise.

## Focused verification

```sh
pytest tests/test_initial_workflow.py tests/test_demo_access.py tests/test_seed.py
```

These suites are starting points. Add regression cases for the acceptance examples above. Apply the [completion contract](../LP_FLOW_IMPLEMENTATION.md#completion-contract-for-every-task) before committing.

[All tasks](../LP_FLOW_IMPLEMENTATION.md) · [Next task](02-priority.md)
