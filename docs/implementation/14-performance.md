# 14 | Explain team performance and prepare the weekly review

**Goal** — Reconcile backlog, turnaround and rework with individual jobs.

**Prerequisites** — 08–13. Follow the [shared engineering and UI requirements](../LP_FLOW_IMPLEMENTATION.md) throughout.

**User story.** A manager can explain the week's workload to leadership and open the evidence for any count. A change in assignments must not transfer past review credit.

## Build in order

1. Audit the initial-mode performance path first. In the current code, owned decisions are marked RECORDED, while the historical review builder adds pending decisions and export changes. Weekly snapshots alone cannot describe later movement after one opening import. Write a failing parity test for one local send-back and one local approval before changing calculations.
2. Build initial-mode facts from dated local events, linked to the relevant receipt, revision, engineer, vendor and assignment at the time. Retain recurring-mode reconciliation so imported and locally confirmed actions count once. Use Eastern business dates, stable event order and the configured calendar. Preserve historical attribution for reassigned and inactive users.
3. On Performance add a weekly view with date, market, engineer, vendor, priority and stage filters. Separate current backlog from activity during the chosen period. Use a period-end snapshot reconstructed from local history for prior weeks. Label a partial week, missing receipt or unavailable pre-cutover history. Display denominator and exclusions beside each rate.
4. Provide drill-downs for opening and closing backlog, new receipts, reviews completed, approved, returned, overdue, typical review time, vendor commitments, repeat redlines, permit rejections, construction returns, unresolved escalations and changes awaiting manual entry. Break down rejection and rework reasons using existing Lessons tags where available. Keep an unclassified category. Include zero-work staff.
5. Reconcile the review queue using opening active reviews plus entries and returns, less exits. Count a job each time it enters a new review cycle. Treat transfers as one exit and entry for individual owners and zero net change for the team. Show holds, resumptions, cancellations and corrections explicitly. Keep all-stage open projects separate from the engineering review queue.
6. Provide a weekly meeting view and an Excel workbook with summary, underlying reviews, backlog movements, vendor commitments, exceptions and assigned actions. A chart opens the same filtered detail as its table. Keep accessible tables and the existing report pages. Preserve source CSV layout for job lists. Link any unresolved action to the owner and due date from task 12.

## Measurement rules

- Count approvals plus returns as review decisions. Count distinct jobs separately. Attribute decisions to the actual reviewer and workload to the accountable owner at the selected time.
- On-time percentage equals reviews completed by the inclusive due date divided by reviews with a valid timing basis. Show unknown timing separately. A zero denominator displays “No timed reviews”.
- Use the actual vendor and promise on the relevant revision. Measure the original and revised promises separately. Keep overdue unanswered items visible. Avoid crediting an unrelated status movement as a returned drawing.
- Compare permit rejections with permit decisions in their own cycles. One rejection must not be attributed to every earlier approval of that job.

## Start in the code

- `cadence/web/queries.py` — `performance`. Inspect `cadence/workflow/performance.py` — `reviews`, `engineer_kpis`, `vendor_kpis`, `weekly_flow`.
- `cadence/web/views/completed.py`, `cadence/web/views/workflow.py`, `cadence/web/api/manager.py`, `cadence/web/charts.py`, `cadence/web/views/lessons.py` and `config/kpis.yaml`.

## Acceptance examples

- Begin with 12 active reviews. Five enter, including one resubmission. Four are approved, two sent back and one put on hold. End with 10. Two internal transfers leave the team total at 10.
- One job is returned by A and later approved by B. Count two reviews, one distinct job and one review for each engineer. A later transfer to C contributes no review credit.
- Four of five timed reviews are on time and two more have unknown receipt dates. Display 80%, five timed and two unknown. Verify midnight Eastern, month boundaries and a week with no new import.
- Compare the dashboard, Completed Work, drill-down, API and workbook for identical filters. Verify the 600-project replay separately and inspect query volume for per-job database reads.

## Focused verification

```sh
pytest tests/test_performance.py tests/test_completed_work.py tests/test_report_exports.py
```

These suites are starting points. Add regression cases for the acceptance examples above. Apply the [completion contract](../LP_FLOW_IMPLEMENTATION.md#completion-contract-for-every-task) before committing.

[Previous task](13-reconcile.md) · [All tasks](../LP_FLOW_IMPLEMENTATION.md) · [Next task](15-release.md)
