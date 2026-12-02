"""Query logic shared by the JSON API and the HTML pages, so their numbers always match."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from cadence.core.models import DQIssue, User, WorkItem
from cadence.core.vocab import COURTS, NO_ENGINEER_FOR_MARKET
from cadence.rules.config import AppConfig
from cadence.rules.stages import FLAG_TEXT, STAGE_IDS, STAGES, StageInfo, route_for
from cadence.rules.workitems import (
    can_view_item,
    oldest,
    queue_for,
    sort_queue,
    visible_markets,
)
from cadence.services import DataView
from cadence.store.state import history
from cadence.store.tables import DQIssueRow, SnapshotRecord

PAGE_SIZE = 50


@dataclass
class QueueFilters:
    tab: str = "actions"
    market: str | None = None
    vendor: str | None = None
    action: str | None = None
    stale: str = "all"  # only | hide | all
    q: str | None = None
    court: str | None = None
    stage: str | None = None
    engineer: str | None = None
    project: str | None = None  # job ID parts (MARKET.PROJECT.SEGMENT.SECTION.LETTER)
    segment: str | None = None
    section: str | None = None
    letter: str | None = None

    @classmethod
    def clean(
        cls,
        tab=None,
        market=None,
        vendor=None,
        action=None,
        stale=None,
        q=None,
        court=None,
        stage=None,
        engineer=None,
        project=None,
        segment=None,
        section=None,
        letter=None,
    ):
        def blank(v):
            return v.strip() if isinstance(v, str) and v.strip() else None

        def part(v, width=0):
            """A job ID part as typed: case and padding do not matter ("4" finds segment 004)."""
            v = blank(v)
            if v is None:
                return None
            v = v.upper()
            return v.zfill(width) if width and v.isdigit() else v

        return cls(
            tab=tab if tab in ("actions", "waiting") else "actions",
            market=blank(market),
            vendor=blank(vendor),
            action=blank(action),
            stale=stale if stale in ("only", "hide", "all") else "all",
            q=blank(q),
            court=court if court in COURTS or court == "any" else None,
            stage=stage if stage in STAGE_IDS else None,
            engineer=blank(engineer),
            project=part(project),
            segment=part(segment, 3),
            section=part(section, 4),
            letter=part(letter),
        )

    def as_query(self) -> dict[str, str]:
        d = {"tab": self.tab, "stale": self.stale}
        for k in PARAM_NAMES[2:]:
            v = getattr(self, k)
            if v:
                d[k] = v
        return d


# Every list query parameter. tab and stale are always present; the rest only when set.
PARAM_NAMES = (
    "tab", "stale", "market", "vendor", "action", "q", "court", "stage", "engineer",
    "project", "segment", "section", "letter",
)  # fmt: skip


@dataclass
class QueueResult:
    items: list[WorkItem]
    tab_items: list[WorkItem]
    counts_by_action: dict[str, int]
    tab_counts: dict[str, int]
    markets: list[str]
    vendors: list[str]
    actions: list[str]
    projects: list[str] = field(default_factory=list)
    letters: list[str] = field(default_factory=list)


def user_queue(user: User, view: DataView, cfg: AppConfig, f: QueueFilters) -> QueueResult:
    allowed = visible_markets(user, cfg.markets)
    tabs = {t: queue_for(user, view.work_items, t) for t in ("actions", "waiting")}
    if allowed is not None:  # engineers only ever get their own markets
        tabs = {t: [w for w in items if w.market in allowed] for t, items in tabs.items()}
    base = tabs[f.tab]
    if (f.court or f.stage) and user.sees_everything:
        # managers can open any court or stage, including hold and done
        pool = [w for w in view.work_items if w.court not in ("excluded",) or f.court == "excluded"]
        if f.court == "any":  # all active work: everything except finished and excluded jobs
            pool = [w for w in pool if w.court != "done"]
        elif f.court:
            pool = [w for w in pool if w.court == f.court]
        if f.stage:
            pool = [w for w in pool if w.stage == f.stage]
        base = sort_queue(pool)
    else:
        if f.court and f.court != "any":
            base = [w for w in base if w.court == f.court]
        if f.stage:
            base = [w for w in base if w.stage == f.stage]
    if f.engineer and user.sees_everything:  # a manager looking at one engineer
        base = [w for w in base if f.engineer in w.assignees or f.engineer in w.watchers]
    out = base
    if f.market:
        out = [w for w in out if w.market == f.market]
    if f.vendor:
        out = [w for w in out if (w.vendor or "") == f.vendor]
    if f.action:
        out = [w for w in out if w.action == f.action]
    for attr, want in (
        ("project", f.project),
        ("segment", f.segment),
        ("section", f.section),
        ("permit_letter", f.letter),
    ):
        if want:
            out = [w for w in out if (getattr(w, attr) or "").upper() == want]
    if f.stale == "only":
        out = [w for w in out if w.is_stale]
    elif f.stale == "hide":
        out = [w for w in out if not w.is_stale]
    if f.q:
        out = [w for w in out if matches_text(w, f.q)]
    return QueueResult(
        items=out,
        tab_items=base,
        counts_by_action=dict(Counter(w.action for w in out).most_common()),
        tab_counts={t: len(v) for t, v in tabs.items()},
        markets=sorted({w.market for w in base}),
        vendors=sorted({w.vendor for w in base if w.vendor}),
        actions=sorted({w.action for w in base}),
        projects=sorted({w.project for w in base if w.project}),
        letters=sorted({w.permit_letter for w in base if w.permit_letter}),
    )


def matches_text(w: WorkItem, needle: str) -> bool:
    """Job ID, town, vendor, permit number or who it waits on contains the text, ignoring case."""
    n = needle.strip().lower()
    return bool(n) and any(
        n in (v or "").lower()
        for v in (w.job_key, w.job_id, w.municipality, w.vendor, w.permit_number, w.waiting_on)
    )


def work_item_json(w: WorkItem, cfg: AppConfig) -> dict:
    d = w.model_dump(mode="json")
    d["primary_assignee_name"] = _name(cfg, w.primary_assignee)
    return d


def _name(cfg: AppConfig, uid: str | None) -> str | None:
    if uid is None:
        return None
    u = cfg.users.get(uid)
    return u.name if u else uid


@dataclass
class EngineerRow:
    user_id: str
    name: str
    actions: int = 0
    stale: int = 0
    oldest_days: int | None = None
    oldest_at_least: bool = False
    waiting: int = 0
    oldest_business: bool = False


@dataclass
class ManagerSummary:
    engineers: list[EngineerRow]
    court_by_market: dict[str, dict[str, int]]
    markets: list[str]
    unassigned: int
    exceptions_by_code: dict[str, int]
    totals: dict[str, int] = field(default_factory=dict)
    pipeline: list[dict] = field(default_factory=list)
    vendors: list[dict] = field(default_factory=list)


def manager_summary(view: DataView, cfg: AppConfig) -> ManagerSummary:
    rows = []
    for u in sorted(cfg.users.with_role("engineer"), key=lambda u: u.name):
        acts = queue_for(u, view.work_items, "actions")
        first = oldest(acts)
        rows.append(
            EngineerRow(
                user_id=u.id,
                name=u.name,
                actions=len(acts),
                stale=sum(1 for w in acts if w.is_stale),
                oldest_days=first.age_days if first else None,
                oldest_at_least=first.age_is_at_least if first else False,
                oldest_business=bool(first and first.age_unit == "business_days"),
                waiting=len(queue_for(u, view.work_items, "waiting")),
            )
        )
    grid: dict[str, dict[str, int]] = defaultdict(lambda: {c: 0 for c in COURTS})
    for w in view.work_items:
        grid[w.market][w.court] += 1
    unassigned = sum(1 for i in view.computed_issues if i.code == NO_ENGINEER_FOR_MARKET)
    courts = Counter(w.court for w in view.work_items)
    pipeline = []
    for st in STAGES:
        here = [w for w in view.work_items if w.stage == st.id]
        flags = Counter(w.stage_flag for w in here if w.stage_flag)
        flag_key = {"review": "redline", "authority": "rejected", "issued": "awaiting_issue"}.get(
            st.id
        )
        pipeline.append(
            {
                "id": st.id,
                "label": st.label,
                "owner": st.owner,
                "count": len(here),
                "stale": sum(1 for w in here if w.is_stale),
                "flag_count": flags.get(flag_key, 0) if flag_key else 0,
                "flag_text": FLAG_TEXT.get(flag_key, "") if flag_key else "",
            }
        )
    return ManagerSummary(
        engineers=rows,
        court_by_market={m: dict(grid[m]) for m in sorted(grid)},
        markets=sorted(grid),
        unassigned=unassigned,
        exceptions_by_code=dict(sorted(Counter(i.code for i in view.all_issues).items())),
        totals={c: courts.get(c, 0) for c in COURTS} | {"items": len(view.work_items)},
        pipeline=pipeline,
        vendors=vendor_rows(view.work_items),
    )


class NotFound(Exception):
    pass


class Forbidden(Exception):
    pass


def item_detail(s: Session, user: User, view: DataView, cfg: AppConfig, job_key: str) -> dict:
    w = view.by_key.get(job_key)
    it = view.items.get(job_key)
    if w is None or it is None:
        raise NotFound(job_key)
    if not can_view_item(user, w, cfg.markets):
        raise Forbidden(job_key)
    cls = cfg.rules.classify(it)
    superseded = []
    if it.superseded_ids and view.import_id is not None:
        for r in s.scalars(
            select(SnapshotRecord).where(
                SnapshotRecord.import_id == view.import_id,
                SnapshotRecord.objectid.in_(it.superseded_ids),
            )
        ):
            superseded.append(
                {
                    "objectid": r.objectid,
                    "status": r.status,
                    "permit_status": r.permit_status,
                    "last_edited_date": r.last_edited_date,
                }
            )
    events = [e for e in history(s, it.job_id) if e.objectid == it.objectid or "#" not in job_key]
    basis_text = {
        "none": "No age for this state",
        "first_seen_in_state": "Time in current state",
    }.get(w.age_basis, f"Since {w.age_basis.removeprefix('field:').replace('_', ' ')}")
    issues = [i for i in view.all_issues if i.objectid == it.objectid]
    return {
        "work_item": w,
        "item": it,
        "why": cfg.rules.explain(it, cls),
        "age_basis_text": basis_text,
        "assignees": [(uid, _name(cfg, uid)) for uid in w.assignees],
        "watchers": [(uid, _name(cfg, uid)) for uid in w.watchers],
        "superseded": superseded,
        "events": events,
        "issues": issues,
        "route": route_for(StageInfo(w.stage, w.stage_flag)),
    }


def list_exceptions(
    s: Session,
    view: DataView,
    *,
    code: str | None = None,
    market: str | None = None,
    import_id: int | None = None,
) -> list[dict]:
    if import_id is None or import_id == view.import_id:
        issues = view.all_issues
        market_of = {i.objectid: i.market for i in view.items.values()}
        src_import = view.import_id
    else:
        issues = [
            DQIssue(
                code=r.code, objectid=r.objectid, job_id=r.job_id, field=r.field, message=r.message
            )
            for r in s.scalars(select(DQIssueRow).where(DQIssueRow.import_id == import_id))
        ]
        market_of = {}
        src_import = import_id
    if src_import is not None:
        missing = {i.objectid for i in issues if i.objectid is not None} - set(market_of)
        if missing:
            q = select(SnapshotRecord.objectid, SnapshotRecord.market).where(
                SnapshotRecord.import_id == src_import, SnapshotRecord.objectid.in_(missing)
            )
            market_of.update(dict(s.execute(q).all()))
    keys = {i.objectid: k for k, i in view.items.items()}
    out = []
    for i in issues:
        m = market_of.get(i.objectid)
        if code and i.code != code:
            continue
        if market and m != market:
            continue
        out.append(i.model_dump() | {"market": m, "job_key": keys.get(i.objectid)})
    out.sort(key=lambda d: (d["code"], d["job_id"] or "", d["objectid"] or 0))
    return out


def page_number(value) -> int:
    """A page number from a URL: anything unusable means page 1."""
    try:
        return max(1, int(str(value).strip()))
    except (TypeError, ValueError):
        return 1


def paginate(items: list, page: int, size: int = PAGE_SIZE) -> tuple[list, int, int]:
    pages = max(1, (len(items) + size - 1) // size)
    page = min(max(1, page), pages)
    return items[(page - 1) * size : page * size], page, pages


def queue_summary(items: list[WorkItem]) -> dict:
    """Numbers behind the one-sentence summary at the top of a list."""
    first = oldest(items)
    return {
        "n": len(items),
        "stale": sum(1 for w in items if w.is_stale),
        "oldest_days": first.age_days if first else None,
        "oldest_at_least": first.age_is_at_least if first else False,
        "oldest_key": first.job_key if first else None,
        "oldest_business": bool(first and first.age_unit == "business_days"),
    }


def vendor_rows(items: list[WorkItem], limit: int = 12) -> list[dict]:
    """Vendors holding work: how many jobs are with them, how many are stale, the longest wait."""
    by: dict[str, list[WorkItem]] = defaultdict(list)
    for w in items:
        if w.court == "vendor":
            by[w.vendor or "No vendor"].append(w)
    rows = []
    for name, ws in by.items():
        first = oldest(ws)
        rows.append(
            {
                "vendor": name,
                "count": len(ws),
                "stale": sum(1 for w in ws if w.is_stale),
                "oldest_days": first.age_days if first else None,
                "oldest_at_least": first.age_is_at_least if first else False,
                "oldest_business": bool(first and first.age_unit == "business_days"),
            }
        )
    rows.sort(key=lambda r: (-r["stale"], -r["count"], r["vendor"]))
    return rows[:limit]


_ID_WITH_SEPARATORS = re.compile(r"[A-Za-z0-9]+(?:[\s_/\-]+[A-Za-z0-9]+){4}")


def clean_job_query(q: str) -> str:
    """What a person pastes from an email: stray punctuation, spaces or dashes instead of dots."""
    s = (q or "").strip().strip(" \t\r\n.,;:()[]<>\"'")
    if _ID_WITH_SEPARATORS.fullmatch(s):
        s = re.sub(r"[\s_/\-]+", ".", s)
    return s


def find_jobs(user: User, view: DataView, cfg: AppConfig, q: str) -> list[WorkItem]:
    """Every job the person may see, in any court (done and on hold included), best match first.
    An exact job ID wins; otherwise anything containing the text (ID, town, vendor, permit number)."""
    s = clean_job_query(q)
    if not s:
        return []
    mine = [w for w in view.work_items if can_view_item(user, w, cfg.markets)]
    exact = [w for w in mine if w.job_id.lower() == s.lower() or w.job_key.lower() == s.lower()]
    return sort_queue(exact or [w for w in mine if matches_text(w, s)])


def neighbours(
    user: User, view: DataView, cfg: AppConfig, job_key: str, list_query: dict
) -> dict | None:
    """Previous and next job in the list the person came from (same filters, same order)."""
    f = QueueFilters.clean(
        **{k: v for k, v in list_query.items() if k in QueueFilters.__dataclass_fields__}
    )
    items = user_queue(user, view, cfg, f).items
    keys = [w.job_key for w in items]
    if job_key not in keys:
        return None
    i = keys.index(job_key)
    return {
        "pos": i + 1,
        "n": len(items),
        "prev": items[i - 1].job_key if i > 0 else None,
        "next": items[i + 1].job_key if i + 1 < len(items) else None,
    }
