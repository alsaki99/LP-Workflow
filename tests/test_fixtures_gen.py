import json
import re
from datetime import date

from typer.testing import CliRunner

from cadence import fixtures_gen as fg
from cadence.cli import app
from cadence.core.clock import FixedClock
from cadence.core.vocab import (
    BAD_DATE,
    BAD_JOB_ID,
    DUPLICATE_ACTIVE_JOB_ID,
    FUTURE_DATE,
    MISSING_REQUIRED_FIELD,
    UNKNOWN_STATUS,
)
from cadence.ingest import read_any
from cadence.normalize.dedupe import dedupe
from cadence.normalize.normalizer import normalize
from cadence.normalize.quality import check
from tests.conftest import NOW, SMALL
from tests.lp_layout import SOURCE_COLUMNS


def test_deterministic_for_a_seed():
    a = fg.make(100, 3, date(2026, 11, 23))
    assert a == fg.make(100, 3, date(2026, 11, 23))
    assert a != fg.make(100, 4, date(2026, 11, 23))


def test_matches_the_data_contract():
    rows = fg.make(80, 1, date(2026, 11, 23))
    assert all(set(r) == set(SOURCE_COLUMNS) for r in rows) and len(SOURCE_COLUMNS) == 45
    dates = [r["engineering_received"] for r in rows if r["engineering_received"]]
    assert dates and all(len(d) == 10 and d[2] == "/" for d in dates)  # MM/DD/YYYY
    blanks = {r["engineering_notes"] for r in rows if not (r["engineering_notes"] or "").strip()}
    assert blanks <= {None, "", " "} and len(blanks) >= 1


def test_only_fake_vocabulary_is_generated():
    """Positive check: every name-like value must come from the fake vocabulary."""
    rows = fg.make(300, 9, date(2026, 11, 23))
    for r in rows:
        assert not r["engineering_vendor"] or re.fullmatch(r"Vendor [A-F]", r["engineering_vendor"])
        for f in ("cx_pm_name", "cx_cm_name", "creator", "editor"):
            assert re.fullmatch(r"Person \d+", r[f] or "Person 0"), r[f]
        assert re.fullmatch(r"Town \d+", r["municipality"] or "Town 0")
        assert (
            re.fullmatch(r"MKT[A-Z]\d|MKTZZ", r["market"].strip() or "MKTZZ") or r["market"] == " "
        )
        assert (
            re.fullmatch(r"P-\d{5}", r["permitnumber"] or "P-00000")
            or not r["permitnumber"].strip()
        )


def test_all_planted_edge_cases_present_in_small_export():
    rows = json.loads(SMALL.read_text())
    res = normalize(read_any(SMALL), FixedClock(NOW))
    issues = res.issues + check(res.records, FixedClock(NOW))
    dd = dedupe(res.records)
    codes = {i.code for i in issues + dd.issues}
    assert {
        BAD_DATE,
        FUTURE_DATE,
        UNKNOWN_STATUS,
        BAD_JOB_ID,
        MISSING_REQUIRED_FIELD,
        DUPLICATE_ACTIVE_JOB_ID,
    } <= codes
    assert any(
        r.permit_status == "Permit Rejected" and r.status == "Engineering Approved"
        for r in res.records
    )
    assert any(
        r.permit_status == "Permit Rejected" and r.status == "Engineering Redline"
        for r in res.records
    )
    assert any(r.market == "MKTZZ" for r in res.records)  # unmapped market
    assert any(r["osp_engineer"] == fg.UNKNOWN_ENGINEER for r in rows)  # a stranger in OSP Engineer
    assert any(not r["osp_engineer"] for r in rows)  # and a blank one
    assert dd.superseded  # the cancelled twin
    assert any(r.status == "Pending Executed SOW" for r in res.records)
    assert len(rows) == 60


def test_evolve_moves_items_adds_rows_and_removes_one():
    day1 = fg.make(150, 2, date(2026, 11, 23))
    day2 = fg.evolve(day1, 1, 5, date(2026, 11, 23))
    ids1, ids2 = {r["objectid"] for r in day1}, {r["objectid"] for r in day2}
    assert len(ids2 - ids1) == 3 and len(ids1 - ids2) == 1
    moved = [
        (a, b)
        for a in day1
        for b in day2
        if a["objectid"] == b["objectid"]
        and (a["status"], a["permitstatus"]) != (b["status"], b["permitstatus"])
    ]
    assert moved
    assert fg.evolve(day1, 1, 5, date(2026, 11, 23)) == day2  # deterministic


def test_cli_fixtures_commands(tmp_path):
    r = CliRunner()
    p1, p2 = tmp_path / "engineering_editor-11-23-2026_09_00_00.json", tmp_path / "n.json"
    res = r.invoke(
        app,
        [
            "fixtures",
            "make",
            "--rows",
            "70",
            "--seed",
            "1",
            "--as-of",
            "2026-11-23",
            "--out",
            str(p1),
        ],
    )
    assert res.exit_code == 0 and "Wrote 70" in res.output
    res = r.invoke(
        app, ["fixtures", "evolve", "--in", str(p1), "--out", str(p2), "--days", "1", "--seed", "2"]
    )
    assert res.exit_code == 0 and p2.exists()
