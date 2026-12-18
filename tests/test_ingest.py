import csv
import json
import os

import pytest
from openpyxl import Workbook

from cadence.ingest import IngestError, read_any
from cadence.ingest.base import REQUIRED_COLUMNS, taken_at_for
from tests.lp_layout import SOURCE_COLUMNS


def _write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=SOURCE_COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if v is None else v) for k, v in r.items()})


def _write_xlsx(path, rows):
    wb = Workbook()
    ws = wb.active
    ws.append(list(SOURCE_COLUMNS))
    for r in rows:
        ws.append([r.get(c) for c in SOURCE_COLUMNS])
    wb.save(path)


def test_json_reads_and_hashes(small_file):
    b = read_any(small_file)
    assert len(b.rows) == 60 and len(b.file_sha256) == 64
    assert b.source_name == small_file.name
    assert b.taken_at.year == 2026 and b.taken_at.month == 11 and b.taken_at.day == 23
    assert b.taken_at.tzinfo is not None


def test_same_hash_for_same_bytes(small_file, tmp_path):
    copy = tmp_path / "other_name.json"
    copy.write_bytes(small_file.read_bytes())
    assert read_any(copy).file_sha256 == read_any(small_file).file_sha256


def test_csv_and_xlsx_give_the_same_rows_as_json(small_file, tmp_path):
    from cadence.core.clock import FixedClock
    from cadence.normalize.normalizer import normalize
    from tests.conftest import NOW

    rows = json.loads(small_file.read_text())
    csv_p, xlsx_p = tmp_path / "a.csv", tmp_path / "a.xlsx"
    _write_csv(csv_p, rows)
    _write_xlsx(xlsx_p, rows)
    clock = FixedClock(NOW)
    j = normalize(read_any(small_file), clock)
    c = normalize(read_any(csv_p), clock)
    x = normalize(read_any(xlsx_p), clock)
    key = lambda r: r.objectid  # noqa: E731
    assert [r.model_dump() for r in sorted(j.records, key=key)] == [
        r.model_dump() for r in sorted(c.records, key=key)
    ]
    assert [r.model_dump() for r in sorted(j.records, key=key)] == [
        r.model_dump() for r in sorted(x.records, key=key)
    ]
    assert [i.code for i in j.issues] == [i.code for i in c.issues] == [i.code for i in x.issues]


def test_missing_required_column_is_named(tmp_path):
    p = tmp_path / "x.json"
    rows = [{c: "1" for c in SOURCE_COLUMNS if c not in ("market", "permitstatus")}]
    p.write_text(json.dumps(rows))
    with pytest.raises(IngestError) as e:
        read_any(p)
    assert "market" in str(e.value) and "permitstatus" in str(e.value)


def test_required_columns_constant():
    assert set(REQUIRED_COLUMNS) == {"objectid", "permitname", "status", "permitstatus", "market"}


def test_unknown_type_and_bad_json(tmp_path):
    p = tmp_path / "x.txt"
    p.write_text("hi")
    with pytest.raises(IngestError, match="Unsupported"):
        read_any(p)
    bad = tmp_path / "bad.json"
    bad.write_text("{nope")
    with pytest.raises(IngestError, match="not valid JSON"):
        read_any(bad)
    notlist = tmp_path / "n.json"
    notlist.write_text('{"a": 1}')
    with pytest.raises(IngestError, match="list of row objects"):
        read_any(notlist)


def test_arcgis_feature_json_is_accepted(tmp_path, small_file):
    rows = json.loads(small_file.read_text())[:3]
    p = tmp_path / "f.json"
    p.write_text(json.dumps({"features": [{"attributes": r} for r in rows]}))
    assert len(read_any(p).rows) == 3


def test_taken_at_falls_back_to_mtime(tmp_path):
    p = tmp_path / "plain.json"
    p.write_text("[]")
    os.utime(p, (1_700_000_000, 1_700_000_000))
    t = taken_at_for(p)
    assert t.tzinfo is not None and t.year == 2023


def test_bad_file_name_date_falls_back(tmp_path):
    p = tmp_path / "engineering_editor-13-45-2026_99_99_99.json"
    p.write_text("[]")
    assert taken_at_for(p).tzinfo is not None


def test_corrupt_xlsx_and_non_utf8_csv_are_clear_errors(tmp_path):
    bad_x = tmp_path / "bad.xlsx"
    bad_x.write_bytes(b"this is not a zip file")
    with pytest.raises(IngestError, match="not a readable XLSX"):
        read_any(bad_x)
    bad_c = tmp_path / "bad.csv"
    bad_c.write_bytes(b"objectid,permitname\n\xff\xfe\x00bad,x\n")
    with pytest.raises(IngestError, match="UTF-8"):
        read_any(bad_c)


def test_empty_xlsx_and_blank_xlsx_rows(tmp_path):
    empty = tmp_path / "empty.xlsx"
    Workbook().save(empty)
    with pytest.raises(IngestError, match="has no rows"):
        read_any(empty)
    nothing = tmp_path / "nothing.json"
    nothing.write_text("[]")
    with pytest.raises(IngestError, match="has no rows"):
        read_any(nothing)
    wb = Workbook()
    ws = wb.active
    ws.append(list(SOURCE_COLUMNS))
    ws.append([None] * len(SOURCE_COLUMNS))  # fully blank row is skipped
    ws.append([1, "MKTA1.A01.001.0001.A", "Engineering Received", "Not Started"] + [None] * 41 + [])
    p = tmp_path / "blank.xlsx"
    wb.save(p)
    assert len(read_any(p).rows) == 1


def test_xlsx_dates_and_whole_numbers_become_text(tmp_path):
    from datetime import datetime

    wb = Workbook()
    ws = wb.active
    ws.append(
        ["objectid", "permitname", "status", "permitstatus", "market", "engineering_received"]
    )
    ws.append(
        [
            7.0,
            "MKTA1.A01.001.0001.A",
            "Engineering Received",
            "Not Started",
            "MKTA1",
            datetime(2026, 11, 3),
        ]
    )
    p = tmp_path / "d.xlsx"
    wb.save(p)
    row = read_any(p).rows[0]
    assert row["objectid"] == "7" and row["engineering_received"] == "11/03/2026"
