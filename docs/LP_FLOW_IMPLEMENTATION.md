# LP Flow engineering pilot | Implementation guide

**Target outcome.** An engineer records an emailed drawing, sends a marked-up revision back, reviews the replacement and tracks permits and field changes. A manager can change the order of work, redistribute the queue, chase a missed commitment and prove how each decision affected the handoff and the Light Plan row. The private test instance retains the history through a restart.

This is the build plan for the next release. The starting point is `main` at `c68db25`. Inspect newer commits first. The [earlier plan](PLAN.md) explains the original design. Its progress notes describe an earlier version.

## Start here

Give a coding agent the repository and the commit containing this guide. Use the following instruction.

> Read AGENTS.md and docs/LP_FLOW_IMPLEMENTATION.md. Work from current origin/main, keeping any implementation commits already made. Follow the 15 linked tasks in numerical order. Read one task file at a time and inspect its listed code before editing. Check existing behavior first. Implement the missing work, test it through the UI and backend, then commit the passing slice. Continue until you have verified the complete pilot and pushed the implementation branch with a draft PR. Keep a private checkpoint after every task. Use only synthetic data. Where a pilot assumption is provisional, make it reversible and record the open decision. Report the tested SHA, PR link, evidence and outstanding dependencies.

**For a short context window** read this guide, the current task and the last checkpoint. Use the task number in each commit subject. Recover progress from Git and passing tests if the checkpoint is missing. Do not restart at task 01 or create a new branch on every session. Work already present needs proof before it can count as complete.

## Work order

| Task | Deliverable | Acceptance outcome | Requires |
| --- | --- | --- | --- |
| 01 | [Prepare a persistent synthetic pilot and LP Flow branding](implementation/01-pilot.md) | Reopen the same job after a restart | Start |
| 02 | [Add the Priority One override](implementation/02-priority.md) | Move one urgent job ahead without changing its deadline | 01 |
| 03 | [Compare team workloads and drill into any count](implementation/03-workload.md) | Find who has work and reassign a job in place | 02 |
| 04 | [Build the engineer review workspace](implementation/04-review.md) | Review the next drawing without losing the list | 02–03 |
| 05 | [Record deliveries and permit activity](implementation/05-intake.md) | Enter a vendor revision and move through permitting as an engineer | 01, 04 |
| 06 | [Attach markups to each revision](implementation/06-markups.md) | Retrieve the exact print and redline from any review round | 04–05 |
| 07 | [Add construction and post-issuance rework](implementation/07-construction.md) | Trace a field change through correction and closeout | 05–06 |
| 08 | [Build an end-of-day recap from actual handoffs](implementation/08-recap.md) | See new arrivals and outstanding work without another import | 02, 05, 07 |
| 09 | [Prove each change in Excel and Light Plan exports](implementation/09-changes.md) | Show the original row, decisions and current row together | 02, 05–08 |
| 10 | [Run morning triage and resolve intake exceptions](implementation/10-triage.md) | Give unmatched deliveries, new jobs and data issues an owner | 03, 05, 09 |
| 11 | [Balance assignments, absences and market coverage](implementation/11-coverage.md) | Move selected jobs safely and see what happens when coverage ends | 02–03, 10 |
| 12 | [Manage blockers, commitments and escalation](implementation/12-follow-up.md) | Know who owes a response and when to follow up | 05, 07–08, 10–11 |
| 13 | [Verify manual updates, corrections and closeout](implementation/13-reconcile.md) | Track which revision someone copied and which work still needs review | 07, 09–12 |
| 14 | [Explain team performance and prepare the weekly review](implementation/14-performance.md) | Reconcile backlog, turnaround and rework with individual jobs | 08–13 |
| 15 | [Rehearse the lifecycle and deliver the tested branch](implementation/15-release.md) | Prove the pilot across roles and publish a tested GitHub PR | 01–14 |

**First review milestone.** Demonstrate 01–05 with one job. Show the current export after an approval, even before the full change report exists. **Complete lifecycle milestone.** After 09, repeat with two file revisions, permit rejection, construction rework and a workbook. **Manager acceptance milestone.** After 14, run the five manager scenarios in 15. Task 15 owns release verification and delivery.

## Operating assumptions for the synthetic pilot

These defaults are implementation recommendations. Keep business choices in configuration and record unresolved production choices in [QUESTIONS.md](QUESTIONS.md). Use the repository's existing data contracts and role checks.

| Decision | Pilot behavior | Confirm before company rollout |
| --- | --- | --- |
| Review timing | Two business days from actual receipt, in America/New_York. Due date is inclusive. Reassignment and priority never restart the clock. | Business days versus elapsed hours, holidays and backdating policy |
| Priority | One manager-controlled flag, visible through active handoffs. Clear on completion or cancellation. Reopening starts unflagged. | Whether the flag should expire sooner |
| Engineering pilot | Assigned engineers record supported vendor and permitting events manually. Managers handle exceptions. Existing demo personas stay available. | Delegated permissions, real sign-in and specialist coverage |
| Files | Redline reason required. Markups optional and attached to the exact revision. Email exchange stays manual. | File types, size, retention and approved storage |
| Construction | Track field feedback after issuance. Record an explicit return to construction or a refiling decision. Preserve prior permit history. | GDB timing, required evidence, supplements and closure rules |
| Email | Preview a weekday recap at 4 PM Eastern with weekend carryover. No external sends during demo or test. | Cutoff, relay, scheduler, audience and empty-day policy |
| Light Plan | Open once, then record activity locally. A human copies and confirms a specific version. Keep imported notes intact. | New-job authority, note mapping, correction and sign-off permissions |
| Hosting | Persistent local synthetic test plus isolated, temporary hosted demo. | IT-managed internal infrastructure, identity, backups, recovery and release ownership |

## Shared engineering contract

- Start from current `origin/main` on `codex/lp-flow-engineering-pilot`. Use Python 3.12 and the pinned dependencies. Read [AGENTS.md](../AGENTS.md), [UI](UI.md), [decisions](DECISIONS.md) and [runbook](RUNBOOK.md) as relevant. Use code-only Graphify per repository instructions.
- Keep three test environments distinct. Use the 21-job hosted demo for synthetic role switching, the [600-project seed](../seed/README.md) for historical volumes, and a persistent, isolated `CADENCE_IMPORT_MODE=initial` database for current workflows. Recurring snapshots can mask mistakes in initial mode.
- Keep FastAPI, Jinja and the existing SQLAlchemy/Alembic stack. Put business calculations in pure rules and workflow code. Build page, API, digest and export results from the shared `Reader.view()` and query functions. Reuse established shapes when possible.
- For persistent changes add the next migration in sequence, keep old rows readable and test fresh and upgraded databases. Use append-only actions, record actor, time and source, and update `store/workflow.py` signature and loading paths so every worker sees the change. Preserve decision hashes. Use the injected clock. Distinguish effective event time from time entered.
- Enforce permissions on the server for every change and file download. Protect forms with the existing CSRF mechanism. Check the job version again inside the transaction. Use stable request IDs where retries are possible. A stale request gets a fresh comparison without a duplicate action. Preserve audit history when correcting a mistake.
- Use job key and object ID together. Keep the original export immutable. Preserve duplicate-active IDs, blank values, dates, original note text and the Light Plan layout columns (`config/lightplan.yaml`, 45 today). Use Light Plan CSV for selected job rows and Excel for event history, aggregates and operational metadata. Describe scope before download. Include filtered rows across pages.
- Keep real records, names, unrelated chat content, private screenshots, credentials and uploads outside Git and logs. Use local fakes for mail, files and identity. No Light Plan connections or automated writes. Mailbox ingestion, AI matching, SharePoint automation, live vendor access and map conversion are later projects. Preserve the separate analysis workspace.

## Frontend specification

Use [the existing visual system](UI.md) and local fonts. Make the daily path fast enough for a manager to answer “Who owns this, what changed, and what do I need to do?” from the first screen.

1. **Navigation.** Group Team overview, Workload, To-do and Completed Work. Keep Performance, Markets and Exceptions available without repeating the same links in multiple menus. Preserve existing URLs. Use one active location, a global job search and a stable return to the filtered list.
2. **Manager on a laptop.** Show a compact roster with totals, a selected engineer's worklist, and the selected job's detail when space permits. At smaller sizes show the comparison first, then the selected queue. Every total opens the exact underlying rows. Show zero-work engineers and Unassigned. Keep a column board as a secondary view.
3. **Engineer on a laptop.** Keep the queue visible beside the selected job. Put project, ID, revision, receipt, current owner, explicit due date and allowed actions above history. Show the outcome beside each confirmation. Keep the latest file and note reachable in one click. Offer Review next after a successful save.
4. **Data-heavy screens.** Use sticky headers, stable widths for dates and totals, comfortable and compact density, saved filters, removable chips and consistent exports. Keep the selected item and scroll position when returning. Give each empty state one relevant action. Explain invalid input next to its field.
5. **Color and motion.** Navy navigation, neutral work surfaces, blue primary actions, red flag plus Priority One text, amber clock plus Late text and green completed states. A late priority job shows both. Update shared tokens and contrast tests in light and dark mode. Use short panel transitions, preserve focus and honor reduced motion.
6. **Phone and keyboard.** Use one full-width job detail with Back to results on narrow screens. Offer a visible button for every drag or hover interaction. Maintain the established shortcuts, keyboard navigation, no-script forms, clear errors and usable touch targets. Verify 390, 768, 1024 and 1440 px.

## Completion contract for every task

1. Run the task's focused tests and add missing regression cases. Verify the normal entry point, saved state, the unauthorized role, retry behavior and relevant exports. Check current and historical modes where they share code.
2. Run `make check` before each commit. On Windows the equivalent commands are `ruff check cadence tests migrations`, `ruff format --check cadence tests migrations` and `pytest`. Run the repo's local synthetic demo checks for UI and workflow edits. Inspect affected screens in both themes. Update code-only Graphify after code edits.
3. Review `git diff --check`, stage the intended paths, inspect the staged diff and commit one coherent change. Keep each commit runnable. Document any changed rule or operating procedure without including private background.
4. Save a checkpoint outside Git with task number, SHA, implemented paths, test results, remaining issues and next task. If external infrastructure is unavailable, finish independently testable work and state precisely what remains unverified.

## Management review checklist

| When | Manager question | Evidence |
| --- | --- | --- |
| Morning | What arrived, what is unassigned and what needs my decision? | To-do with accountable owner, age and next action |
| During the day | Who can take urgent work or cover an absence? | Workload, priority, change preview and coverage expiry |
| Before cutoff | Who missed a commitment, and who will follow up? | Dated follow-ups with separate external and internal owners |
| End of day | What changed, what was copied and what still needs verification? | Recap, change ledger, version-specific manual receipts |
| Weekly | Where did backlog grow, which jobs drove it and how many reviews closed? | Traceable metrics, filtered detail and a review workbook |

Deployment to the company environment requires its approved access and services. The implementation deliverable is a tested branch and draft PR. Follow the release instructions in task 15 for verification and handoff.
