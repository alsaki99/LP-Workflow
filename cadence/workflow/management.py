"""Projections used by management pages and reports."""

from __future__ import annotations

from cadence.workflow.model import ManagementEvent, WorkflowRecords


def event_history(
    records: WorkflowRecords, category: str, subject: str | None = None
) -> list[ManagementEvent]:
    return [
        event
        for event in records.management_events
        if event.category == category and (subject is None or subject == event.subject)
    ]


def latest_events(records: WorkflowRecords, category: str) -> dict[str, ManagementEvent]:
    return {event.subject: event for event in event_history(records, category)}


def voided_decisions(records: WorkflowRecords) -> set[int]:
    return {
        event.context["decision"]
        for event in event_history(records, "correction")
        if event.action == "void"
    }
