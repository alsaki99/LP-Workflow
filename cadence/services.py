"""One place that turns the database plus config into what every screen shows.

The CLI, API, HTML pages, digest and reconcile report all read from DataView, so their
numbers always agree. Results are cached per (latest import, config files, today).
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from cadence.core.clock import Clock
from cadence.core.models import DQIssue, ItemState, WorkItem
from cadence.core.vocab import NO_ENGINEER_FOR_MARKET
from cadence.rules.config import AppConfig, ConfigError, MarketMap, load_config
from cadence.rules.workitems import build_work_items
from cadence.store import workflow as wf_store
from cadence.store.state import latest_import, load_current_items
from cadence.store.tables import DQIssueRow, ImportRow
from cadence.workflow import construction as wc
from cadence.workflow import gdb as wg
from cadence.workflow import logic as wf
from cadence.workflow.management import event_history, voided_decisions
from cadence.workflow.model import (
    ConstructionRecord,
    Decision,
    PriorityState,
    WorkflowRecords,
)

log = logging.getLogger("cadence.config")


@dataclass
class DataView:
    import_id: int | None
    source_name: str | None
    data_as_of: datetime | None
    data_is_stale: bool
    row_count: int = 0
    record_count: int = 0
    items: dict[str, ItemState] = field(default_factory=dict)
    work_items: list[WorkItem] = field(default_factory=list)
    stored_issues: list[DQIssue] = field(default_factory=list)
    computed_issues: list[DQIssue] = field(default_factory=list)
    # Workflow records (docs/PLAN.md). `items` is what Light Plan exported; `effective` adds the
    # decisions Light Plan does not show yet. `markets` is markets.yaml plus coverage.
    effective: dict[str, ItemState] = field(default_factory=dict)
    markets: MarketMap | None = None
    records: WorkflowRecords = field(default_factory=WorkflowRecords)
    decisions: dict[str, list[Decision]] = field(default_factory=dict)
    coverers: dict[str, set[str]] = field(default_factory=dict)
    base_markets: MarketMap | None = (
        None  # the Markets & people page (or markets.yaml), without cover
    )
    workflow_owned: bool = False
    priority: dict[str, PriorityState] = field(default_factory=dict)  # Priority One, per job
    # flagged jobs that have finished and still need a "resolved" event written
    priority_unresolved: list[tuple[str, int, str, str]] = field(default_factory=list)
    # LP Flow's construction record for each issued job that has one (docs/implementation/07)
    construction: dict[str, ConstructionRecord] = field(default_factory=dict)
    # The GDB clock of each job that has one: a vendor obligation beside the main route
    gdb: dict[str, wg.GdbClock] = field(default_factory=dict)

    @property
    def by_key(self) -> dict[str, WorkItem]:
        return {w.job_key: w for w in self.work_items}

    @property
    def all_issues(self) -> list[DQIssue]:
        return self.stored_issues + self.computed_issues

    @property
    def superseded_count(self) -> int:
        return sum(len(i.superseded_ids) for i in self.items.values() if "#" not in i.job_key)


class ConfigProvider:
    """Reloads config when any file in the directory changes."""

    def __init__(self, config_dir: Path, people=None):
        """`people` (cadence.store.people.DbPeople) supplies the user directory kept in the
        database; while it has people they replace users.yaml and markets.yaml entirely."""
        self.dir = Path(config_dir)
        self.people = people
        self._sig: tuple | None = None
        self._cfg: AppConfig | None = None
        self._lock = threading.Lock()
        self.error: list[str] | None = None  # problems found the last time the files changed

    def signature(self) -> tuple:
        out = []
        for p in sorted(self.dir.glob("*.yaml")):
            try:
                out.append((p.name, p.stat().st_mtime_ns))
            except OSError:  # removed between listing and reading
                out.append((p.name, 0))
        if self.people is not None:
            out.append(("people", *self.people.signature()))
        return tuple(out)

    def invalidate(self) -> None:
        """Read the files and the people again on the next call (after a clear or a restore)."""
        with self._lock:
            self._sig = None

    def get(self) -> AppConfig:
        """The first load must succeed (fail fast at startup). After that, a bad edit keeps the last
        working settings and records the problems instead of taking every page down."""
        with self._lock:
            sig = self.signature()
            if self._cfg is None or sig != self._sig:
                try:
                    cfg = load_config(self.dir)
                except ConfigError as e:
                    if self._cfg is None:
                        raise
                    self.error, self._sig = e.problems, sig
                    log.warning(
                        "config problem; using the last working settings (%d problems)",
                        len(e.problems),
                    )
                    return self._cfg
                directory = self.people.directory() if self.people is not None else None
                if directory is not None:
                    cfg = replace(cfg, users=directory, markets=MarketMap())
                self._cfg, self._sig, self.error = cfg, sig, None
            return self._cfg


class Reader:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        config: ConfigProvider,
        clock: Clock,
        stale_data_hours: int = 30,
        *,
        workflow_owned: bool = False,
        project_titles: dict[str, str] | None = None,
    ):
        self.sessions = sessions
        self.config = config
        self.clock = clock
        self.stale_hours = stale_data_hours
        self.workflow_owned = workflow_owned
        self.project_titles = project_titles or {}
        self._key: tuple | None = None
        self._view: DataView | None = None
        self._lock = threading.Lock()

    def invalidate(self) -> None:
        with self._lock:
            self._key = None

    def transaction_view(
        self,
        session: Session,
        *,
        roster_removal: tuple[str, str, str] | None = None,
        ending_cover: int | None = None,
    ) -> DataView:
        """Read a fresh projection, optionally previewing a market staffing change."""
        return self._build(
            session,
            latest_import(session),
            self.config.get(),
            roster_removal=roster_removal,
            ending_cover=ending_cover,
        )

    def view(self) -> DataView:
        cfg = self.config.get()
        with self.sessions() as s:
            latest = latest_import(s)
            key = (
                latest.id if latest else None,
                self.config.signature(),
                # business-day and GDB clocks turn late at the end of the business day, so a view built
                # before that moment is not reused after it
                (self.clock.today(), self.clock.now().time() >= cfg.rules.business_day_ends),
                wf_store.signature(s),
            )
            with self._lock:
                if self._view is not None and key == self._key:
                    self._view.data_is_stale = self._is_stale(latest)
                    return self._view
            view = self._build(s, latest, cfg)
            if view.priority_unresolved:
                # a flagged job finished: record the resolution, then read it back once
                wf_store.resolve_priority(self.sessions, view.priority_unresolved, self.clock.now())
                key = key[:3] + (wf_store.signature(s),)
                s.expire_all()
                view = self._build(s, latest, cfg)
        with self._lock:
            self._key, self._view = key, view
        return view

    def _is_stale(self, latest: ImportRow | None) -> bool:
        if latest is None:
            return True
        return not self.workflow_owned and (
            self.clock.now() - latest.taken_at > timedelta(hours=self.stale_hours)
        )

    def _build(
        self,
        s: Session,
        latest: ImportRow | None,
        cfg: AppConfig,
        *,
        roster_removal: tuple[str, str, str] | None = None,
        ending_cover: int | None = None,
    ) -> DataView:
        if latest is None:
            # Before the opening import the Markets page and people already exist (real data setup).
            records = wf_store.load_records(s)
            base = wf.market_state(cfg.markets, records.market_changes)
            return DataView(
                None,
                None,
                None,
                True,
                workflow_owned=self.workflow_owned,
                markets=base,
                base_markets=base,
                records=records,
            )
        items = load_current_items(s)
        records = wf_store.load_records(s)
        if self.workflow_owned:
            items.extend(
                ItemState.model_validate(event.context["record"])
                for event in event_history(records, "local_job")
            )
        today = self.clock.today()
        base_markets = wf.market_state(cfg.markets, records.market_changes)
        if roster_removal:
            code, role, person = roster_removal
            market = base_markets.markets[code]
            attr = "engineers" if role == "engineer" else "permitting"
            remaining = tuple(uid for uid in getattr(market, attr) if uid != person)
            base_markets = MarketMap(
                base_markets.markets | {code: replace(market, **{attr: remaining})}
            )
        covers = [cover for cover in records.covers if cover.id != ending_cover]
        markets, coverers = wf.effective_markets(base_markets, covers, today)
        eligible = {
            role: {u.id for u in cfg.users.with_role(role)} for role in ("engineer", "permitting")
        }
        markets = MarketMap(
            {
                code: replace(
                    market,
                    engineers=tuple(uid for uid in market.engineers if uid in eligible["engineer"]),
                    permitting=tuple(
                        uid for uid in market.permitting if uid in eligible["permitting"]
                    ),
                )
                for code, market in markets.markets.items()
            }
        )
        if self.workflow_owned:
            ov = wf.owned_overlay(
                items,
                records.decisions,
                latest.id,
                records.status_changes,
                voided_decisions(records),
            )
        else:
            ov = wf.overlay(items, records.decisions, latest.id, records.status_changes)
        vo = wf.vendor_overlay(
            ov.items, records.assignments, latest.id, workflow_owned=self.workflow_owned
        )
        built = build_work_items(vo.items, cfg.rules, markets, self.clock, cfg.users)
        for work_item in built.items:
            if work_item.job_id in self.project_titles:
                work_item.project_title = self.project_titles[work_item.job_id]
        effective = {i.job_key: i for i in vo.items}
        priority = wf.priority_states(records.priority_events)
        construction = wc.derive_all(records, cfg.rules.construction)
        work_items = wf.finish(
            built.items,
            effective,
            records,
            ov.latest,
            coverers,
            today,
            markets,
            vo.states,
            eligible=eligible,
            priority=priority,
            construction=construction,
            construction_rules=cfg.rules.construction,
            holidays=cfg.rules.holidays,
            now=self.clock.now(),
            business_day_ends=cfg.rules.business_day_ends,
        )
        gdb = wg.derive_all(
            records,
            effective,
            work_items,
            cfg.rules.gdb,
            now=self.clock.now(),
            holidays=cfg.rules.holidays,
            ends=cfg.rules.business_day_ends,
            voided=voided_decisions(records),
        )
        if gdb:
            work_items = [
                w.model_copy(
                    update={
                        "gdb_due_at": g.due_at,
                        "gdb_late": g.late,
                        "gdb_received_on": g.received_on,
                    }
                )
                if (g := gdb.get(w.job_key))
                else w
                for w in work_items
            ]
        # a job a manager has given to someone is no longer "no engineer for this market"
        placed = {w.objectid for w in work_items if w.court == "engineer" and w.assignees}
        computed = [
            i
            for i in built.issues
            if not (i.code == NO_ENGINEER_FOR_MARKET and i.objectid in placed)
        ]
        stored = [
            DQIssue(
                code=r.code, objectid=r.objectid, job_id=r.job_id, field=r.field, message=r.message
            )
            for r in s.scalars(select(DQIssueRow).where(DQIssueRow.import_id == latest.id))
        ]
        return DataView(
            import_id=latest.id,
            source_name=latest.source_name,
            data_as_of=latest.taken_at,
            data_is_stale=self._is_stale(latest),
            workflow_owned=self.workflow_owned,
            row_count=latest.row_count,
            record_count=latest.record_count,
            items={i.job_key: i for i in items},
            work_items=work_items,
            stored_issues=stored,
            computed_issues=computed + ov.issues + vo.issues,
            effective=effective,
            markets=markets,
            records=records,
            decisions=ov.history,
            coverers=coverers,
            base_markets=base_markets,
            priority=priority,
            construction=construction,
            gdb=gdb,
            priority_unresolved=[
                (key, w.objectid, w.job_id, why)
                for key, (w, why) in wf.priority_to_resolve(priority, work_items).items()
            ],
        )
