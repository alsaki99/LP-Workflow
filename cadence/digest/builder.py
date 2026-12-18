"""Build one digest message per engineer (handover Chunk 28)."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote

from jinja2 import Environment, FileSystemLoader, select_autoescape

from cadence.core.clock import BUSINESS_TZ
from cadence.core.models import Event, User, WorkItem
from cadence.format import fmt_age, fmt_date, fmt_datetime, fmt_due, fmt_due_at
from cadence.rules.workitems import can_view_item, queue_for
from cadence.services import DataView
from cadence.workflow.management import latest_events, voided_decisions
from cadence.workflow.model import ACTION_PAST, CONSTRUCTION_PAST

_TEMPLATES = Path(__file__).resolve().parent.parent / "web" / "templates" / "email"
_env = Environment(
    loader=FileSystemLoader(str(_TEMPLATES)),
    autoescape=select_autoescape(enabled_extensions=("html",), default_for_string=False),
    trim_blocks=True,
    lstrip_blocks=True,
)
_env.filters.update(
    date=fmt_date,
    datetime=fmt_datetime,
    age=fmt_age,
    due=fmt_due,
    due_at=fmt_due_at,
    urlq=lambda s: quote(s, safe=""),
)


@dataclass
class DigestMessage:
    recipient: str
    recipient_name: str
    subject: str
    html: str
    text: str
    digest_date: date
    item_count: int
    sender: str = "cadence@example.com"
    meta: dict = field(default_factory=dict)


def build_digest(
    user: User,
    view: DataView,
    new_events: list[Event],
    *,
    digest_date: date,
    base_url: str,
    max_items: int,
    sender: str,
    window: tuple[datetime, datetime] | None = None,
) -> DigestMessage:
    actions = queue_for(user, view.work_items, "actions")
    waiting = queue_for(user, view.work_items, "waiting")
    by_oid = {w.objectid: w for w in actions}
    new_items: list[WorkItem] = []
    seen: set[str] = set()
    for e in new_events:
        w = by_oid.get(e.objectid)
        if w and e.kind in ("ADDED", "STATUS_CHANGED") and w.job_key not in seen:
            seen.add(w.job_key)
            new_items.append(w)
    activity = recap_activity(user, view, window) if window else []
    followups = []
    if window:
        actions.sort(key=lambda w: not w.priority_one)
        followups = recap_followups(user, view)
    ctx = {
        "user": user,
        "actions": actions[:max_items],
        "more": max(0, len(actions) - max_items),
        "total": len(actions),
        "stale_count": sum(1 for w in actions if w.is_stale),
        "waiting_count": len(waiting),
        "counts": Counter(w.action for w in actions).most_common(),
        "new_items": new_items[:max_items],
        "data_as_of": view.data_as_of,
        "data_is_stale": view.data_is_stale,
        "base_url": base_url,
        "digest_date": digest_date,
        "window": window,
        "activity": activity[:max_items],
        "activity_more": max(0, len(activity) - max_items),
        "followups": followups[:max_items],
        "followups_more": max(0, len(followups) - max_items),
    }
    if actions:
        subject = f"LP Flow: {len(actions)} item{'s' if len(actions) != 1 else ''} waiting on you"
        if ctx["stale_count"]:
            subject += f" ({ctx['stale_count']} late)"
    else:
        subject = "LP Flow: nothing waiting on you today"
    if view.data_is_stale:
        subject = "[Data may be out of date] " + subject
    return DigestMessage(
        recipient=user.id,
        recipient_name=user.name,
        subject=subject,
        html=_env.get_template("digest.html").render(**ctx),
        text=_env.get_template("digest.txt").render(**ctx),
        digest_date=digest_date,
        item_count=len(actions),
        sender=sender,
    )


def recap_activity(user: User, view: DataView, window: tuple[datetime, datetime]) -> list[dict]:
    """Report by entry time, retaining the actual arrival time of a late-entered delivery."""
    start, end = window
    jobs = {(w.job_key, w.objectid): w for w in view.work_items}

    def scoped(job_key, objectid, actor):
        job = jobs.get((job_key, objectid))
        if job and (
            user.id in (*job.assignees, *job.watchers)
            or user.id == actor
            and view.markets
            and can_view_item(user, job, view.markets)
        ):
            return job
        return None

    rows = []
    delivery_decisions = set()
    for delivery in view.records.deliveries:
        if delivery.decision_id:
            delivery_decisions.add(delivery.decision_id)
        job = scoped(delivery.job_key, delivery.objectid, delivery.recorded_by)
        if job and delivery.decision_id and start <= delivery.recorded_at < end:
            rows.append(
                dict(
                    job=job,
                    label="Drawings received"
                    if delivery.kind == "drawings"
                    else "As-builts received",
                    reference=delivery.reference,
                    received_at=delivery.received_at.astimezone(BUSINESS_TZ),
                    recorded_at=delivery.recorded_at.astimezone(BUSINESS_TZ),
                )
            )
    voided = voided_decisions(view.records)
    for decision in view.records.decisions:
        job = scoped(decision.job_key, decision.objectid, decision.decided_by)
        if job and decision.id not in delivery_decisions and start <= decision.decided_at < end:
            rows.append(
                dict(
                    job=job,
                    label=ACTION_PAST[decision.action]
                    + (" (corrected)" if decision.id in voided else ""),
                    reference=decision.reference,
                    received_at=None,
                    recorded_at=decision.decided_at.astimezone(BUSINESS_TZ),
                )
            )
    for event in view.records.construction_events:
        job = scoped(event.job_key, event.objectid, event.actor)
        if job and start <= event.recorded_at < end:
            rows.append(
                dict(
                    job=job,
                    label=CONSTRUCTION_PAST[event.kind],
                    reference=event.reference or event.revision,
                    received_at=None,
                    recorded_at=event.recorded_at.astimezone(BUSINESS_TZ),
                )
            )
    for g in view.gdb.values():  # GDBs that became late in the window (still not received)
        job = scoped(g.job_key, g.objectid, None)
        if job and g.late and start <= g.due_at < end:
            rows.append(
                dict(
                    job=job,
                    label="GDBs late from the vendor",
                    reference=g.vendor,
                    received_at=None,
                    recorded_at=g.due_at.astimezone(BUSINESS_TZ),
                )
            )
    return sorted(rows, key=lambda row: (row["recorded_at"], row["job"].job_key), reverse=True)


def recap_followups(user: User, view: DataView) -> list[dict]:
    if not view.markets:
        return []
    jobs = view.by_key
    rows = []
    for event in latest_events(view.records, "followup").values():
        data = event.context
        job = jobs.get(data["job"])
        if (
            job
            and job.objectid == data["objectid"]
            and data["owner"] == user.id
            and data["state"] != "closed"
            and can_view_item(user, job, view.markets)
        ):
            rows.append(
                dict(
                    data,
                    key=event.subject,
                    next_date=date.fromisoformat(data["next_check"])
                    if data.get("next_check")
                    else None,
                )
            )
    return sorted(rows, key=lambda row: (row["next_date"] or date.max, row["job"]))
