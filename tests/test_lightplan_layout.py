"""The Light Plan export layout (config/lightplan.yaml): one definition of the columns, read by import and
export alike. Synthetic data only."""

import csv
import io
import json
from datetime import date, datetime

import pytest
import yaml
from openpyxl import Workbook

from cadence.core.clock import FixedClock
from cadence.core.models import Record
from cadence.ingest import read_any
from cadence.normalize.normalizer import normalize, to_light_plan_row
from cadence.rules.config import ConfigError, load_config
from cadence.rules.lightplan import DEFAULT_LAYOUT, fold, parse_layout
from cadence.web.reporting import light_plan_csv, light_plan_response
from tests.conftest import NOW, ROOT
from tests.lp_layout import LAYOUT, SOURCE_COLUMNS

CLOCK = FixedClock(NOW)
RAW = {
    "objectid": 5,
    "permitname": "MKTA1.A01.001.0005.A",
    "status": "Engineering Received",
    "permitstatus": "Not Started",
    "market": "MKTA1",
}


def test_the_three_config_copies_and_the_built_in_default_are_identical():
    first = (ROOT / "config" / "lightplan.yaml").read_text()
    for folder in ("seed/config", "pilot/config"):
        assert (ROOT / folder / "lightplan.yaml").read_text() == first, folder
    parsed, problems = parse_layout(yaml.safe_load(first))
    assert not problems and parsed == DEFAULT_LAYOUT
    assert tuple(c.type for c in parsed.columns) == tuple(c.type for c in DEFAULT_LAYOUT.columns)


def test_the_layout_loads_through_the_config_provider():
    cfg = load_config(ROOT / "config")
    assert cfg.layout.count == 45 and cfg.layout.engineer_column == "osp_engineer"
    assert cfg.layout.labels[5] == "OSP Engineer" and cfg.layout.keys[5] == "osp_engineer"


@pytest.mark.parametrize(
    "mutate,fragment",
    [
        (lambda d: d["columns"].pop(0), "required column 'objectid'"),
        (lambda d: d["columns"].append(dict(d["columns"][1])), "listed twice"),
        (lambda d: d["columns"][3].update(type="blob"), "type must be one of"),
        (lambda d: d.update(engineer_column="nope"), "engineer_column 'nope'"),
        (lambda d: d.update(csv_header="both"), "csv_header"),
        (lambda d: d["columns"][2].pop("label"), "needs a key and a label"),
        (lambda d: d.update(surprise=1), "unknown keys"),
    ],
)
def test_a_bad_layout_is_reported_not_guessed(mutate, fragment):
    data = yaml.safe_load((ROOT / "config" / "lightplan.yaml").read_text())
    mutate(data)
    layout, problems = parse_layout(data)
    assert layout is None and any(fragment in p for p in problems), problems


def test_a_config_folder_with_a_bad_layout_fails_the_config_check(tmp_path):
    import shutil

    shutil.copytree(ROOT / "config", tmp_path / "c")
    (tmp_path / "c" / "lightplan.yaml").write_text("columns: []\n")
    with pytest.raises(ConfigError) as e:
        load_config(tmp_path / "c")
    assert any("required column" in p for p in e.value.problems)


def test_a_config_folder_without_the_file_still_works(tmp_path):
    import shutil

    shutil.copytree(ROOT / "config", tmp_path / "c")
    (tmp_path / "c" / "lightplan.yaml").unlink()
    assert load_config(tmp_path / "c").layout == DEFAULT_LAYOUT


@pytest.mark.parametrize(
    "heading,key",
    [
        ("OSP Engineer", "osp_engineer"),
        ("osp_engineer", "osp_engineer"),
        ("  OSP   ENGINEER ", "osp_engineer"),
        ("First Market", "market"),
        ("Permitting Agency", "municipality"),
        ("Width (in)", "width"),
        ("width_in", "width"),  # same letters as the label "Width (in)"
        ("Depth (in)", "depth_in"),
        ("Engineering Status", "status"),
        ("Permit Status", "permitstatus"),
        ("Permit Name", "permitname"),
        ("fifth Route Color", "fifth_route_color"),
        ("Fifth Route Color", "fifth_route_color"),
        ("Related Section (First Tenant)", "related_section"),
        ("Total Distance (ft)", "total_distance_ft"),
        ("Forecasted Engineering Received", "for_engineering_received"),
        ("Engineering Canceled Date", "engineering_cancelled"),
        ("Created User", "creator"),
        ("Last Edited Date", "last_edited_date"),
        ("Something New", None),
    ],
)
def test_headings_match_by_key_or_label_ignoring_case_spaces_and_punctuation(heading, key):
    assert LAYOUT.key_for(heading) == key


def test_every_label_and_key_in_the_layout_resolves_to_its_own_column():
    for column in LAYOUT.columns:
        assert LAYOUT.key_for(column.key) == column.key
        assert LAYOUT.key_for(column.label) == column.key
        assert fold(column.label) == fold(column.label.upper())


def write_json(tmp_path, rows, name="engineering_editor-11-24-2026_09_00_00.json"):
    p = tmp_path / name
    p.write_text(json.dumps(rows))
    return p


def test_json_with_light_plan_labels_imports(tmp_path):
    rows = [
        {
            "Object ID": 5,
            "Permit Name": "MKTA1.A01.001.0005.A",
            "Engineering Status": "Engineering Received",
            "Permit Status": "Not Started",
            "First Market": "MKTA1",
            "OSP Engineer": "Engineer One",
            "Permitting Agency": "Town 3",
            "Width (in)": "6",
            "Engineering Received": "11/20/2026",
        }
    ]
    batch = read_any(write_json(tmp_path, rows))
    (rec,) = normalize(batch, CLOCK).records
    assert (rec.market, rec.osp_engineer, rec.municipality, rec.width) == (
        "MKTA1",
        "Engineer One",
        "Town 3",
        "6",
    )
    assert rec.engineering_received == date(2026, 11, 20) and batch.unknown_columns == ()


def test_csv_and_xlsx_with_labels_give_the_same_records_as_keys(tmp_path):
    keyed = dict(RAW, osp_engineer="Engineer Two", municipality="Town 9", width="4")
    labelled = {
        "Object ID": 5,
        "Permit Name": RAW["permitname"],
        "Engineering Status": RAW["status"],
        "Permit Status": RAW["permitstatus"],
        "First Market": "MKTA1",
        "OSP Engineer": "Engineer Two",
        "Permitting Agency": "Town 9",
        "Width (in)": "4",
    }
    expected = normalize(read_any(write_json(tmp_path, [keyed])), CLOCK).records
    csv_path = tmp_path / "labels-11-24-2026_09_00_00.csv"
    with csv_path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(labelled))
        w.writeheader()
        w.writerow(labelled)
    xlsx_path = tmp_path / "labels-11-24-2026_09_00_01.xlsx"
    book = Workbook()
    book.active.append(list(labelled))
    book.active.append(list(labelled.values()))
    book.save(xlsx_path)
    for path in (csv_path, xlsx_path):
        assert normalize(read_any(path), CLOCK).records == expected, path.name


def test_unknown_columns_are_reported_not_dropped_silently_and_not_fatal(tmp_path):
    rows = [dict(RAW, **{"Surprise Column": "x", "another_one": "y"})]
    batch = read_any(write_json(tmp_path, rows))
    assert batch.unknown_columns == ("Surprise Column", "another_one")
    assert normalize(batch, CLOCK).records  # the row still imports


def test_the_import_message_names_the_ignored_columns(tmp_path, sessions, clock):
    from cadence.store.importer import import_file

    out = import_file(
        write_json(tmp_path, [dict(RAW, **{"Brand New Column": "x"})]), sessions, clock
    )
    assert (
        out.status == "ok"
        and "Ignored 1 column" in out.message
        and "Brand New Column" in out.message
    )


def test_missing_optional_columns_are_fine_and_missing_required_ones_are_not(tmp_path):
    assert normalize(read_any(write_json(tmp_path, [RAW])), CLOCK).records
    from cadence.ingest.base import IngestError

    with pytest.raises(IngestError, match="market"):
        read_any(write_json(tmp_path, [{k: v for k, v in RAW.items() if k != "market"}], "b.json"))


def test_an_old_46_column_file_still_imports(tmp_path):
    old = dict(
        RAW,
        customer_ntp="Yes",
        as_builts_recieved="11/01/2026",
        engineering_approved="10/01/2026",
        permitstatus="Permit Issued",
        status="Engineering Approved",
    )
    batch = read_any(write_json(tmp_path, [old]))
    (rec,) = normalize(batch, CLOCK).records
    assert rec.customer_ntp == "Yes" and rec.as_builts_received == date(2026, 11, 1)
    assert batch.unknown_columns == ()  # the older columns are known, just retired
    corrected = dict(old)
    corrected["as_builts_received"] = corrected.pop("as_builts_recieved")
    (again,) = normalize(read_any(write_json(tmp_path, [corrected], "c.json")), CLOCK).records
    assert again.as_builts_received == date(2026, 11, 1)


def sample_record(**changes) -> Record:
    return Record(
        objectid=7,
        job_id="MKTA1.A01.001.0007.A",
        status="Engineering Approved",
        permit_status="Permit Issued",
        market="MKTA1",
        osp_engineer="Engineer One",
        customer_ntp="Yes",  # an older value: must not be written
        as_builts_received=date(2026, 11, 1),  # likewise
        route_colors=["Red"],
        **changes,
    )


def test_exports_write_exactly_the_configured_columns_in_order():
    rec = sample_record()
    row = to_light_plan_row(rec, LAYOUT)
    assert tuple(row) == SOURCE_COLUMNS and len(row) == 45
    assert "customer_ntp" not in row and "as_builts_recieved" not in row
    assert row["osp_engineer"] == "Engineer One" and row["first_route_color"] == "Red"
    now = datetime(2026, 11, 24, 10)
    (csv_row,) = csv.DictReader(
        io.StringIO(light_plan_csv([rec], now, LAYOUT).body.decode().lstrip("\ufeff"), newline="")
    )
    assert tuple(csv_row) == SOURCE_COLUMNS
    assert list(json.loads(light_plan_response([rec], now, LAYOUT).body)[0]) == list(SOURCE_COLUMNS)


def test_the_csv_header_can_use_light_plan_labels():
    data = yaml.safe_load((ROOT / "config" / "lightplan.yaml").read_text())
    data["csv_header"] = "label"
    layout, problems = parse_layout(data)
    assert not problems
    text = light_plan_csv([sample_record()], datetime(2026, 11, 24, 10), layout).body.decode()
    header = next(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
    assert header == list(layout.labels) and header[5] == "OSP Engineer"
    # and the labelled file reads back as the same record
    path_rows = list(csv.DictReader(io.StringIO(text.lstrip("\ufeff"))))
    assert layout.key_for("OSP Engineer") == "osp_engineer" and path_rows[0]["OSP Engineer"]


def test_changing_the_yaml_changes_the_export_without_code(tmp_path):
    """Reorder, drop a column and rename the engineer column: no code involved."""
    data = yaml.safe_load((ROOT / "config" / "lightplan.yaml").read_text())
    cols = [c for c in data["columns"] if c["key"] not in ("redline_summary", "creator")]
    for c in cols:
        if c["key"] == "osp_engineer":
            c.update(key="assigned_engineer", label="Assigned Engineer")
    cols.insert(1, cols.pop(5))  # the engineer column moves up
    data.update(columns=cols, engineer_column="assigned_engineer")
    layout, problems = parse_layout(data)
    assert not problems and layout.count == 43
    raw = dict(RAW, assigned_engineer="Engineer Three")
    batch = read_any(write_json(tmp_path, [raw]), layout)
    (rec,) = normalize(batch, CLOCK, layout).records
    assert rec.osp_engineer == "Engineer Three"
    row = to_light_plan_row(rec, layout)
    assert tuple(row) == layout.keys and row["assigned_engineer"] == "Engineer Three"
    assert "redline_summary" not in row and list(row)[1] == "assigned_engineer"
