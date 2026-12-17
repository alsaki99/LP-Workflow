"""The realistic invented backlog (cadence/seed.py, seed/config). Synthetic data, generated per run."""

from __future__ import annotations

import collections
import filecmp
import json
from datetime import date, datetime

import pytest

from cadence import seed
from cadence.core.clock import BUSINESS_TZ, FixedClock
from cadence.core.jobid import parse_job_id
from cadence.ingest.base import SOURCE_COLUMNS
from cadence.rules.config import check_config, load_config
from cadence.rules.stages import COMPLETE, STAGE_IDS
from cadence.services import ConfigProvider, Reader
from cadence.store.db import create_all, make_engine, make_session_factory
from cadence.store.importer import import_file
from tests.conftest import ROOT

AS_OF = date(2026, 12, 14)
PROJECTS = 600  # the size the demo script loads; the default of 120 is too few for busy queues
CONFIG = ROOT / "seed" / "config"
DATE_COLUMNS = (
    "engineering_in_progress",
    "for_engineering_received",
    "engineering_received",
    "internal_redline",
    "engineering_approved",
    "as_builts_recieved",
    "engineering_on_hold",
    "engineering_cancelled",
    "created_date",
    "last_edited_date",
)


def d(text: str | None) -> date | None:
    return datetime.strptime(text, "%m/%d/%Y").date() if text else None


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("seed")
    sim, by_day = seed.make_days(AS_OF, PROJECTS, 30, 7)
    paths = seed.write_exports(by_day, out)
    sessions = make_session_factory(make_engine(f"sqlite:///{out / 'seed.db'}"))
    create_all(sessions.kw["bind"])
    cfg = load_config(CONFIG)
    outcomes = []
    clock = None
    for day, path in zip(by_day, paths, strict=True):
        clock = FixedClock(datetime(day.year, day.month, day.day, 7, 0, tzinfo=BUSINESS_TZ))
        outcomes.append(
            import_file(path, sessions, clock, emit_removed=cfg.rules.emit_removed_events)
        )
    view = Reader(sessions, ConfigProvider(CONFIG), clock, 30).view()
    return {
        "sim": sim,
        "by_day": by_day,
        "paths": paths,
        "outcomes": outcomes,
        "view": view,
        "cfg": cfg,
        "dir": out,
    }


def test_seed_config_copies_stay_identical_to_the_originals():
    for name in ("rules.yaml", "reasons.yaml", "kpis.yaml", "lesson_tags.yaml"):
        assert filecmp.cmp(ROOT / "config" / name, CONFIG / name, shallow=False), name


def test_seed_config_loads_without_problems_and_has_the_agreed_people():
    assert check_config(CONFIG) == []
    cfg = load_config(CONFIG)
    users = cfg.users.users
    assert len([u for u in users.values() if "engineer" in u.roles]) == 8
    assert len([u for u in users.values() if "permitting" in u.roles]) == 3
    assert len([u for u in users.values() if u.roles == ["manager"]]) == 1
    director = users["dana.whitfield@example.com"]
    assert director.roles == ["manager", "admin"]
    assert all(uid.endswith("@example.com") for uid in users)
    markets = cfg.markets.markets
    assert len(markets) == 8 and all(c.startswith("MK") and len(c) == 5 for c in markets)
    primaries = [m.engineers[0] for m in markets.values()]
    assert len(set(primaries)) == 8  # each engineer is primary on exactly one market
    for m in markets.values():
        assert len(m.engineers) >= 2 and m.engineers[1] != m.engineers[0]
        assert 1 <= len(m.permitting) <= 2


def test_generator_is_deterministic_and_seed_sensitive():
    _, a = seed.make_days(AS_OF, 120, 5, 7)
    _, b = seed.make_days(AS_OF, 120, 5, 7)
    _, c = seed.make_days(AS_OF, 120, 5, 8)
    assert a == b
    assert a != c


def test_committed_snapshot_matches_the_generator(tmp_path):
    sim = seed.simulate(AS_OF, PROJECTS, 7)
    seed.write_projects_csv(sim, AS_OF, tmp_path / "projects.csv")
    assert filecmp.cmp(tmp_path / "projects.csv", ROOT / "seed" / "projects.csv", shallow=False)


def test_one_file_per_business_day_ending_on_as_of(built):
    days = list(built["by_day"])
    assert len(days) == 30 and days[-1] == AS_OF
    assert all(x.weekday() < 5 for x in days)
    assert [p.name for p in built["paths"]][-1] == "engineering_editor-12-14-2026_06_00_00.json"
    assert all(o.status == "ok" for o in built["outcomes"])
    assert len(built["sim"]) >= 100


def test_rows_use_the_export_columns_and_job_id_format(built):
    rows = built["by_day"][AS_OF]
    assert len(rows) >= 100
    for r in rows:
        assert tuple(r) == SOURCE_COLUMNS
        jid = parse_job_id(r["permitname"])
        assert jid is not None and jid.market == r["market"]
    data = json.loads(built["paths"][-1].read_text())
    assert len(data) == len(rows)


def test_later_days_only_add_projects(built):
    counts = [len(rows) for rows in built["by_day"].values()]
    assert counts == sorted(counts) and counts[0] < counts[-1]
    first = {r["objectid"] for r in next(iter(built["by_day"].values()))}
    assert first <= {r["objectid"] for r in built["by_day"][AS_OF]}


def test_dates_are_consistent_and_never_after_the_day(built):
    for day, rows in built["by_day"].items():
        for r in rows:
            dates = {c: d(r[c]) for c in DATE_COLUMNS}
            for c, v in dates.items():
                assert v is None or v <= day, (c, r["permitname"], day)
            ip, fr, rcv = (
                dates["engineering_in_progress"],
                dates["for_engineering_received"],
                dates["engineering_received"],
            )
            appr, red, ab = (
                dates["engineering_approved"],
                dates["internal_redline"],
                dates["as_builts_recieved"],
            )
            back_in_design = r["status"] == "Engineering in Progress" and fr  # re-engineered
            if ip and fr and not back_in_design:
                assert ip <= fr
            if fr and rcv:
                assert fr <= rcv
            if r["status"] == "Engineering Approved":
                assert appr is not None and fr <= appr
                if rcv:
                    assert rcv <= appr
                if red and r["permitstatus"] != "Permit Rejected":
                    assert red <= appr
            if appr and ab:
                assert appr <= ab
            if ab:
                assert r["permitstatus"] in ("Permit Issued", "Closed", "Canceled", "On Hold")
            if r["status"] == "Engineering Redline":
                assert red is not None and red >= fr
            if r["status"] == "Cancelled":
                assert dates["engineering_cancelled"] is not None
            # work happens on weekdays
            for c in ("engineering_received", "internal_redline", "engineering_approved"):
                if dates[c]:
                    assert dates[c].weekday() < 5


def test_notes_show_dated_work_and_redline_instructions(built):
    rows = built["by_day"][AS_OF]
    notes = [r["engineering_notes"] for r in rows if r["engineering_notes"]]
    redlines = [r for r in rows if r["redline_summary"]]
    assert sum("\n" in note for note in notes) >= 50
    assert len(set(notes)) >= 50
    assert any(
        "QC approved" in note and "received" in note and "Sent Rev" in note for note in notes
    )
    assert any(r["engineering_notes"] and not r["internal_redline"] for r in rows)
    for row in redlines:
        assert row["internal_redline"]
        assert "\n" in row["redline_summary"]
        assert row["engineering_notes"] != row["redline_summary"]
    assert any(
        "\n" in item.engineering_notes
        for item in built["view"].effective.values()
        if item.engineering_notes
    )


def test_issued_permits_include_missing_and_recorded_numbers(built):
    issued = [r for r in built["by_day"][AS_OF] if r["permitstatus"] == "Permit Issued"]
    missing = [r for r in issued if r["permitnumber"] is None]
    assert issued and 0.25 <= len(missing) / len(issued) <= 0.55
    assert {r["objectid"] for r in missing} <= {w.objectid for w in built["view"].work_items}
    numbers_by_object = collections.defaultdict(set)
    for rows in built["by_day"].values():
        for r in rows:
            if r["permitstatus"] in ("Permit Approved", "Permit Issued", "Closed"):
                numbers_by_object[r["objectid"]].add(r["permitnumber"])
    assert all(len(numbers) == 1 for numbers in numbers_by_object.values())


def test_duplicate_rows_keep_unique_object_ids_and_follow_workflow_dedupe(built):
    rows = built["by_day"][AS_OF]
    groups = collections.defaultdict(list)
    for row in rows:
        groups[row["permitname"]].append(row)
    assert len(groups) == PROJECTS
    assert len({r["objectid"] for r in rows}) == len(rows)
    duplicates = [group for group in groups.values() if len(group) > 1]
    assert len(duplicates) == 24
    assert all(len(group) == 2 for group in duplicates)
    replacements = [g for g in duplicates if any(r["status"] == "Cancelled" for r in g)]
    assert len(replacements) == 18
    current = built["view"].by_key
    for first, second in duplicates:
        job_id = first["permitname"]
        live = [r for r in (first, second) if r["status"] != "Cancelled"]
        if len(live) == 1:
            assert current[job_id].objectid == live[0]["objectid"]
        else:
            assert job_id not in current
            for row in live:
                assert current[f"{job_id}#{row['objectid']}"].objectid == row["objectid"]


def test_every_import_succeeds_and_the_history_has_movement(built):
    assert all(o.status == "ok" for o in built["outcomes"])
    changes = [o.counts["events"] for o in built["outcomes"][1:]]
    assert all(n > 0 for n in changes)


def test_exceptions_are_only_the_planted_ones(built):
    issues = built["view"].all_issues
    codes = collections.Counter(i.code for i in issues)
    assert codes == {
        "NO_RULE_MATCHED": 2,
        "MISSING_AGE_DATE": 1,
        "BAD_JOB_ID": 1,
        "DUPLICATE_ACTIVE_JOB_ID": 12,
    }
    sow = {r["permitname"] for r in built["by_day"][AS_OF] if r["status"] == "Pending Executed SOW"}
    unmatched = {i.job_id for i in issues if i.code == "NO_RULE_MATCHED"}
    assert unmatched == sow  # nothing else falls through the rules


def test_every_engineer_is_primary_on_a_market_with_open_jobs(built):
    view, cfg = built["view"], built["cfg"]
    open_by_market = collections.Counter(
        w.market for w in view.work_items if w.court not in ("done", "excluded")
    )
    for m in cfg.markets.markets.values():
        assert open_by_market[m.code] >= 5, m.code
    assert not [i for i in view.all_issues if i.code == "NO_ENGINEER_FOR_MARKET"]


def test_every_route_stop_is_represented(built):
    stages = {w.stage for w in built["view"].work_items}
    # Construction is reached only through an LP Flow construction record, which an export never has
    assert (set(STAGE_IDS) - {"construction"}) | {COMPLETE} <= stages


def test_most_engineer_items_are_on_time_but_some_are_late(built):
    mine = [w for w in built["view"].work_items if w.court == "engineer"]
    assert len(mine) >= 8
    share = sum(w.is_stale for w in mine) / len(mine)
    assert 0.05 <= share <= 0.35, share


def test_waits_are_days_to_weeks_except_a_few_held_jobs(built):
    ws = built["view"].work_items
    live = [w for w in ws if w.court in ("engineer", "vendor", "permitting", "authority")]
    assert max(w.age_days for w in live if w.age_days is not None) <= 100
    late = [w for w in ws if w.is_stale and w.court not in ("done", "excluded")]
    open_items = [w for w in ws if w.court not in ("done", "excluded")]
    assert 0 < len(late) <= 0.15 * len(open_items)  # a minority is late
    held = [w for w in ws if w.court == "on_hold"]
    assert held and sum(w.is_stale for w in held) < len(held)


def test_side_states_are_present_in_small_numbers(built):
    c = collections.Counter((r["status"], r["permitstatus"]) for r in built["by_day"][AS_OF])
    n = len(built["by_day"][AS_OF])
    assert 0.02 * n <= c[("Cancelled", "Canceled")] <= 0.07 * n
    assert c[("Engineering On Hold", "Not Started")] >= 2
    assert c[("Engineering Approved", "On Hold")] >= 2
    assert c[("Pending Executed SOW", "Not Started")] == 2
    assert c[("Engineering Approved", "Closed")] > 0
    assert c[("Engineering Approved", "Permit Issued")] > 0


def test_a_few_jobs_were_reengineered(built):
    # the cleared approval date is seen by the importer as re-engineering
    total = sum(o.counts.get("reengineering", 0) for o in built["outcomes"])
    assert 1 <= total <= 0.1 * len(built["sim"])


def test_workflow_records_can_be_added(built):
    view, cfg = built["view"], built["cfg"]
    sessions = make_session_factory(make_engine(f"sqlite:///{built['dir'] / 'seed.db'}"))
    clock = FixedClock(datetime(2026, 12, 14, 8, 0, tzinfo=BUSINESS_TZ))
    n_f, n_n = seed.add_workflow_records(sessions, view, cfg, clock, 7)
    assert 1 <= n_f <= 8 and 1 <= n_n <= 6
