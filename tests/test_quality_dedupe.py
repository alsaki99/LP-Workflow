import random
from datetime import date

import pytest

from cadence.core.clock import FixedClock
from cadence.core.models import Record
from cadence.core.vocab import (
    BAD_JOB_ID,
    DUPLICATE_ACTIVE_JOB_ID,
    FUTURE_DATE,
    UNKNOWN_PERMITSTATUS,
    UNKNOWN_STATUS,
)
from cadence.normalize.dedupe import dedupe
from cadence.normalize.quality import check
from tests.conftest import NOW

CLOCK = FixedClock(NOW)  # 24 Nov 2026


def rec(
    oid=1, job="MKTA1.A01.001.0001.A", status="Engineering Received", permit="Not Started", **kw
):
    parts = job.split(".")
    base = dict(
        objectid=oid,
        job_id=job,
        status=status,
        permit_status=permit,
        market=parts[0],
        project=parts[1] if len(parts) > 1 else None,
        segment=parts[2] if len(parts) > 2 else None,
        section=parts[3] if len(parts) > 3 else None,
        permit_letter=parts[4] if len(parts) > 4 else None,
    )
    base.update(kw)
    return Record(**base)


def codes(issues):
    return sorted(i.code for i in issues)


# ---- quality -------------------------------------------------------------------------


def test_clean_record_has_no_issues():
    assert check([rec()], CLOCK) == []


def test_future_date_flagged_but_forecast_is_not():
    assert codes(check([rec(engineering_received=date(2026, 12, 1))], CLOCK)) == [FUTURE_DATE]
    assert check([rec(estimated_issued=date(2027, 3, 1))], CLOCK) == []
    assert check([rec(engineering_received=date(2026, 11, 24))], CLOCK) == []  # today is fine


def test_bad_job_id_unparseable():
    assert codes(check([rec(job="MKTA1.A1.02.0003")], CLOCK)) == [BAD_JOB_ID]


def test_bad_job_id_disagrees_with_fields():
    r = rec(market="OTHER")
    issues = check([r], CLOCK)
    assert codes(issues) == [BAD_JOB_ID] and "market" in issues[0].message
    assert codes(check([rec(permit_letter="B")], CLOCK)) == [BAD_JOB_ID]
    assert codes(check([rec(related_section="MKTA1.A01.001.0009")], CLOCK)) == [BAD_JOB_ID]


def test_unknown_statuses():
    assert codes(check([rec(status="Engineering Weird")], CLOCK)) == [UNKNOWN_STATUS]
    assert codes(check([rec(permit="Nope")], CLOCK)) == [UNKNOWN_PERMITSTATUS]


def test_both_spellings_of_cancelled_are_known():
    assert check([rec(status="Cancelled", permit="Canceled")], CLOCK) == []
    assert codes(check([rec(status="Canceled")], CLOCK)) == [UNKNOWN_STATUS]


def test_pending_sow_is_known():
    assert check([rec(status="Pending Executed SOW")], CLOCK) == []


def test_quality_never_removes_records():
    rows = [rec(1), rec(2, job="bad")]
    before = list(rows)
    check(rows, CLOCK)
    assert rows == before


# ---- dedupe --------------------------------------------------------------------------


def test_single_row_passes_through():
    r = dedupe([rec()])
    assert [k.job_key for k in r.kept] == ["MKTA1.A01.001.0001.A"] and not r.superseded


def test_cancelled_twin_keeps_the_live_row():
    live, dead = rec(2), rec(1, status="Cancelled", permit="Canceled")
    r = dedupe([dead, live])
    assert [k.record.objectid for k in r.kept] == [2]
    assert [x.objectid for x in r.superseded] == [1]
    assert r.kept[0].superseded_ids == (1,) and not r.issues


def test_all_cancelled_keeps_latest_edit_then_highest_objectid():
    a = rec(1, status="Cancelled", last_edited_date=date(2026, 1, 1))
    b = rec(2, status="Cancelled", last_edited_date=date(2026, 3, 1))
    assert dedupe([a, b]).kept[0].record.objectid == 2
    tie1 = rec(5, status="Cancelled", last_edited_date=date(2026, 3, 1))
    tie2 = rec(9, status="Cancelled", last_edited_date=date(2026, 3, 1))
    assert dedupe([tie1, tie2]).kept[0].record.objectid == 9


def test_two_active_rows_keep_both_and_raise():
    a, b = rec(1), rec(2, status="Engineering Approved", permit="Permit Submitted")
    r = dedupe([a, b])
    assert sorted(k.job_key for k in r.kept) == [
        "MKTA1.A01.001.0001.A#1",
        "MKTA1.A01.001.0001.A#2",
    ]
    assert codes(r.issues) == [DUPLICATE_ACTIVE_JOB_ID, DUPLICATE_ACTIVE_JOB_ID]


def test_two_active_plus_cancelled_marks_cancelled_superseded():
    r = dedupe([rec(1), rec(2), rec(3, status="Cancelled", permit="Canceled")])
    assert len(r.kept) == 2 and [x.objectid for x in r.superseded] == [3]
    assert all(k.superseded_ids == (3,) for k in r.kept)


@pytest.mark.parametrize("seed", range(8))
def test_dedupe_is_order_independent(seed):
    rows = [
        rec(1),
        rec(2, status="Cancelled", permit="Canceled", last_edited_date=date(2026, 2, 1)),
        rec(3, job="MKTA1.A01.001.0002.A"),
        rec(4, job="MKTA1.A01.001.0002.A", status="Engineering Approved"),
        rec(5, job="MKTA1.A01.001.0003.A", status="Cancelled", last_edited_date=date(2026, 5, 1)),
        rec(6, job="MKTA1.A01.001.0003.A", status="Cancelled", last_edited_date=date(2026, 5, 1)),
    ]
    base = dedupe(rows)
    shuffled = rows[:]
    random.Random(seed).shuffle(shuffled)
    other = dedupe(shuffled)
    summarize = lambda r: (  # noqa: E731
        [(k.job_key, k.record.objectid, k.superseded_ids) for k in r.kept],
        sorted(x.objectid for x in r.superseded),
        sorted((i.code, i.objectid) for i in r.issues),
    )
    assert summarize(base) == summarize(other)
