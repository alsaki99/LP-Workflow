# 15 | Rehearse the lifecycle and deliver the tested branch

**Goal** — Prove the pilot across roles and publish a tested GitHub PR.

**Prerequisites** — 01–14. Follow the [shared engineering and UI requirements](../LP_FLOW_IMPLEMENTATION.md) throughout.

## Engineering acceptance rehearsal

Run one witnessed synthetic scenario in initial mode using the same job key
throughout. Capture private evidence of the following checkpoints.

- **A.** Record drawing revision A from email. Verify the owner and receipt clock.
- **B.** Flag it Priority One above an older job. Verify order in both roles.
- **C.** Return a redline with two markups. Check the vendor wait and due date.
- **D.** Record revision B. Approve it. Show one send-back and one approval for
  one distinct job. Open the original markup and the new revision.
- **E.** Record submission, rejection, correction, reapproval, refiling and issuance.
- **F.** Record construction feedback, demonstrate the selected return path and
  close out the cycle. Inspect the activity workbook and source-format row.
- **G.** Restart the service. Reopen the job, compare saved data and preview the
  recap. A second browser should see the same authorized work.

## Release checks

Run make check, git diff --check, migration checks on an old DB and an empty
DB, the repository UI checks including make journeys and make ui-audit, and the
required local synthetic demo checks in AGENTS.md. Exercise the initial-mode
walkthrough separately. Existing CI browser jobs run the recurring fixture.
Add an initial-mode browser path to CI so permit actions are exercised there.
Inspect 1440, 1024, 768 and 390 px, light and dark, keyboard, reduced motion,
long identifiers and busy queues. Check SQLite, Postgres 16, Docker and the
Chromium, Firefox and WebKit runs. Fix failures and rerun affected checks.

Prepare a short generic deployment runbook covering database upgrade and backup,
file retention, restore test, health checks, sign-in mapping, permissions,
mail scheduling, the one-time import and rollback. Use local synthetic tests
for work pending IT. Keep the public Vercel demo isolated in memory. For a
live pilot arrange IT-managed internal hosting, company identity, managed
storage and a release path. SSO is currently unimplemented. Provide a tested
identity-provider seam and fail closed until IT supplies the approved provider.
Never expose a development role picker or a shared demo login to live data.

## Manager acceptance rehearsal

Run these cases on the persistent pilot and record the expected and observed result for each one. The walkthrough must work for a manager and an engineer using separate sessions.

| Case | Do this | Required evidence |
| --- | --- | --- |
| Triage | Submit one ambiguous delivery, claim it, match the correct object and retry | One receipt, original arrival time, no duplicate review, opening import locked |
| Capacity | Reassign three of seven jobs to an engineer holding two, then add temporary coverage | Counts become four and five, team stays at nine, no deadline changes, expiry behaves correctly |
| Follow-up | Record a missed promise, revised date and a return | Original miss retained, relevant chase closed, unrelated blocker open |
| Reconciliation | Export B, confirm it manually, save C, then attempt to confirm B again | C remains outstanding and the original acknowledgement is visible |
| Weekly review | Compare a return and an approval of one job by two reviewers after reassignment | Two decisions, one distinct job, accurate attribution and identical filtered evidence across screens |

## Delivery procedure

1. Read the current remote and branch status. Fetch `origin/main` again and reconcile concurrent changes on the implementation branch. Run all checks against the final code, including `git diff --check origin/main...HEAD`. Ensure the graph is current per repository instructions.
2. Inspect the changed file list and stage only intended code, tests and technical documentation. Exclude real data, environment files, personal context, generated databases, test reports and private notes. Commit the final verified changes.
3. Push with `git push -u origin codex/lp-flow-engineering-pilot`. Open a draft PR with `gh pr create --draft --base main --head codex/lp-flow-engineering-pilot --title "Implement the LP Flow engineering pilot" --body-file <reviewed-summary-file>`. Use a reviewed temporary summary outside the repo. Reuse an existing PR for this branch on resume.
4. Monitor `gh pr checks <number> --watch`. Confirm all expected jobs actually ran. Fix regressions on the branch, push and verify the new head. Compare local HEAD with the remote branch. Report the PR URL, tested SHA, walkthrough outcomes, pending business decisions and any unavailable infrastructure.
5. Keep the release branch and the director demo distinct. Merge and promote only when the owner requests release. Confirm which deployment branch owns the intended project, preserve the prior deploy for rollback, and verify the live sign-in, workspace selection and synthetic flows after any authorized promotion.

## Focused verification

```sh
pytest tests/test_e2e.py tests/test_demo_access.py tests/test_repo_hygiene.py
```

These suites are starting points. Add regression cases for the acceptance examples above. Apply the [completion contract](../LP_FLOW_IMPLEMENTATION.md#completion-contract-for-every-task) before committing.

[Previous task](14-performance.md) · [All tasks](../LP_FLOW_IMPLEMENTATION.md)
