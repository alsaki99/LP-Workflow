"""Build one digest message per engineer (handover Chunk 28)."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from urllib.parse import quote

from jinja2 import Environment, FileSystemLoader, select_autoescape

from cadence.core.models import Event, User, WorkItem
from cadence.format import fmt_age, fmt_date, fmt_datetime
from cadence.rules.workitems import queue_for
from cadence.services import DataView

_TEMPLATES = Path(__file__).resolve().parent.parent / "web" / "templates" / "email"
_env = Environment(
    loader=FileSystemLoader(str(_TEMPLATES)),
    autoescape=select_autoescape(enabled_extensions=("html",), default_for_string=False),
    trim_blocks=True,
    lstrip_blocks=True,
)
_env.filters.update(
    date=fmt_date, datetime=fmt_datetime, age=fmt_age, urlq=lambda s: quote(s, safe="")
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
    }
    if actions:
        subject = (
            f"LP-Workflow: {len(actions)} item{'s' if len(actions) != 1 else ''} waiting on you"
        )
        if ctx["stale_count"]:
            subject += f" ({ctx['stale_count']} late)"
    else:
        subject = "LP-Workflow: nothing waiting on you today"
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
