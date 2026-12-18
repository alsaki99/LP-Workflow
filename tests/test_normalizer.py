from datetime import date

import pytest

from cadence.core.clock import FixedClock
from cadence.core.vocab import BAD_DATE, MISSING_REQUIRED_FIELD
from cadence.ingest.base import RawBatch
from cadence.normalize.normalizer import (
    ROUTE_COLOR_COLUMNS,
    normalize,
    parse_date,
    to_light_plan_row,
)
from tests.conftest import NOW
from tests.lp_layout import SOURCE_COLUMNS


def _row(**kw):
    base = {c: None for c in SOURCE_COLUMNS}
    base.update(
        objectid=1,
        permitname="MKTA1.A01.001.0001.A",
        status="Engineering Received",
        permitstatus="Not Started",
        market="MKTA1",
    )
    base.update(kw)
    return base


def _norm(*rows):
    return normalize(RawBatch(list(rows), "f.json", "x" * 64, NOW), FixedClock(NOW))


@pytest.mark.parametrize("blank", [None, "", " ", "   "])
def test_every_blank_form_becomes_none(blank):
    r = _norm(_row(vendor_x=blank, engineering_vendor=blank, engineering_notes=blank)).records[0]
    assert r.vendor is None and r.engineering_notes is None


def test_both_date_formats_and_blank():
    assert parse_date("11/24/2026") == date(2026, 11, 24)
    assert parse_date("2026-11-24") == date(2026, 11, 24)
    assert parse_date("1/5/2026") == date(2026, 1, 5)
    assert parse_date(" ") is None and parse_date("") is None and parse_date(None) is None
    r = _norm(_row(engineering_received="11/03/2026", internal_redline="2026-11-04")).records[0]
    assert r.engineering_received == date(2026, 11, 3) and r.internal_redline == date(2026, 11, 4)


def test_epoch_milliseconds_are_accepted():
    assert parse_date(1_763_990_400_000) == date(2025, 11, 24)


@pytest.mark.parametrize("bad", ["13/45/2026", "yesterday", "24-11-2026", "2026/11/24"])
def test_bad_date_becomes_issue_and_none(bad):
    res = _norm(_row(internal_redline=bad))
    assert res.records[0].internal_redline is None
    assert [i.code for i in res.issues] == [BAD_DATE]
    assert res.issues[0].field == "internal_redline" and res.issues[0].objectid == 1


@pytest.mark.parametrize("field", ["objectid", "permitname", "status", "permitstatus", "market"])
def test_missing_required_value_is_an_issue_and_row_is_left_out(field):
    res = _norm(_row(**{field: " "}))
    assert res.records == []
    assert [i.code for i in res.issues] == [MISSING_REQUIRED_FIELD]


def test_non_numeric_objectid_is_an_issue_not_a_crash():
    res = _norm(_row(objectid="abc"))
    assert res.records == [] and res.issues[0].code == MISSING_REQUIRED_FIELD


def test_misspelled_as_builts_is_mapped():
    r = _norm(_row(as_builts_recieved="11/01/2026")).records[0]
    assert r.as_builts_received == date(2026, 11, 1)


@pytest.mark.parametrize(
    ("source", "stored"),
    [
        ([None, "Blue", " ", "Green", ""], [None, "Blue", None, "Green"]),
        (["Orange", " ", "Blue", None, None], ["Orange", None, "Blue"]),
        ([None, None, None, None, "Red"], [None, None, None, None, "Red"]),
        (["Orange", "Blue", None, None, None], ["Orange", "Blue"]),
        ([" ", None, None, "", None], []),
    ],
)
def test_route_colors_keep_their_export_columns(source, stored):
    record = _norm(_row(**dict(zip(ROUTE_COLOR_COLUMNS, source, strict=True)))).records[0]
    assert record.route_colors == stored
    exported = to_light_plan_row(record)
    assert [exported[column] for column in ROUTE_COLOR_COLUMNS] == [
        value if value and value.strip() else None for value in source
    ]


def test_types_and_whitespace():
    r = _norm(
        _row(objectid="42", total_distance_ft="0", engineering_vendor="  Vendor A  ", depth_in=36)
    ).records[0]
    assert r.objectid == 42 and r.total_distance_ft == 0.0  # zero is a valid value
    assert r.vendor == "Vendor A" and r.depth_in == "36"
    assert r.job_id == "MKTA1.A01.001.0001.A"


def test_conduit_count_stays_text():
    assert _norm(_row(conduit_count="3")).records[0].conduit_count == "3"


def test_never_raises_on_garbage():
    res = _norm({"objectid": object(), "permitname": 5}, _row(total_distance_ft="n/a"))
    assert len(res.records) == 1 and res.records[0].total_distance_ft is None
    assert res.issues


def test_small_export_counts(small_file):
    from cadence.ingest import read_any

    res = normalize(read_any(small_file), FixedClock(NOW))
    assert len(res.records) == 59  # one planted row misses a required value
    codes = sorted(i.code for i in res.issues)
    assert codes == [BAD_DATE, MISSING_REQUIRED_FIELD]
