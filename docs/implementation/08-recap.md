# 08 | Build an end-of-day recap from actual handoffs

**Goal** — See new arrivals and outstanding work without another import.

**Prerequisites** — 02, 05, 07. Follow the [shared engineering and UI requirements](../LP_FLOW_IMPLEMENTATION.md) throughout.

## Build in order

1. Reuse the digest builder, runner, templates, scheduler entry point and preview. The current new-items list reads only the latest import. In initial mode build the recap from timestamped receipts and handoffs, including work received and processed in the same period. Derive outstanding items from current authorized queues. Distinguish today's arrivals from work already outstanding, and show Priority One and overdue indicators without double-counting the totals.

2. Give each entry a job link, project, required action, actual received time, due date and current holder. Show overflow counts linking to the matching list. Preview as the selected test engineer using `cadence digest run --preview`. Label the recap window and zone. Use the pilot window below. Confirm the cutoff, audience and treatment of empty days before enabling internal delivery.

3. Keep one successful recap per recipient and reporting period. A failed send must be retryable. A disabled backend or a preview must not count as delivered. Operate with no outbound mail in the demo. IT supplies the approved mail route and scheduler for the private pilot. Keep mailbox ingestion a later extension.

4. Use a configurable 16:00 America/New_York cutoff on weekdays for synthetic acceptance. Use a half-open window from the previous cutoff inclusive to the current cutoff exclusive. Monday includes weekend activity. A receipt entered late appears once on the next recap with both dates visible. Do not silently omit backlog when no receipts arrive. Test the exact cutoff and a resend after failure.

## Start in the code

- [cadence/digest/builder.py](../../cadence/digest/builder.py), [cadence/digest/runner.py](../../cadence/digest/runner.py), [cadence/digest/backends.py](../../cadence/digest/backends.py), [cadence/web/templates/email/](../../cadence/web/templates/email/)
- [cadence/cli.py](../../cadence/cli.py), [cadence/store/tables.py](../../cadence/store/tables.py), [docker-compose.yml](../../docker-compose.yml)

Check the runner's preview and disabled delivery paths independently.

## Acceptance examples

Pass with no new export for a week, a reassignment, completed-on-arrival work, an empty queue, an after-hours Friday delivery, daylight-saving boundaries, two runners, a failed delivery and a replay. Verify recipient scope and links.

## Focused verification

```sh
pytest tests/test_digest_reports.py tests/test_transport.py
```

These suites are starting points. Add regression cases for the acceptance examples above. Apply the [completion contract](../LP_FLOW_IMPLEMENTATION.md#completion-contract-for-every-task) before committing.

[Previous task](07-construction.md) · [All tasks](../LP_FLOW_IMPLEMENTATION.md) · [Next task](09-changes.md)
