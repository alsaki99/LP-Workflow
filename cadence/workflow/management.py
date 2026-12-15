"""Projections used by management pages and reports."""

from __future__ import annotations

import hashlib
import json

from cadence.core.jobid import parse_job_id
from cadence.normalize.normalizer import to_light_plan_row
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


def intake_market(job_text: str) -> str | None:
    job = parse_job_id(job_text.strip().upper())
    return job.market if job else None


def voided_decisions(records: WorkflowRecords) -> set[int]:
    return {
        event.context["decision"]
        for event in event_history(records, "correction")
        if event.action == "void"
    }


def source_version(view, record) -> str:
    encoded = json.dumps(
        [view.import_id, to_light_plan_row(record)], ensure_ascii=False, sort_keys=True
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def verification_status(view, job, latest, *, has_changes, is_local):
    version = source_version(view, view.effective[job.job_key])
    if latest and latest.context["objectid"] != job.objectid:
        latest = None
    if latest and latest.action in ("review", "revoke"):
        return version, "Needs review"
    if latest and latest.context["version"] == version:
        return version, "Reported applied"
    if latest or has_changes or is_local:
        return version, "Awaiting manual entry"
    return version, "Matches opening export"


def pending_corrections(events):
    latest = {e.context["decision"]: e for e in events}
    return [e for e in latest.values() if e.action == "review"]
