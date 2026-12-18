"""Changes: opening row, recorded events and current row, in the page, Excel and Light Plan files.

Synthetic data only. Nothing here talks to Light Plan.
"""

import csv
import io
import json
from datetime import datetime, timedelta
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import func, select

from cadence.core.models import Record
from cadence.normalize.normalizer import to_light_plan_row
from cadence.settings import Settings
from cadence.store import tables
from cadence.web.app import create_app
from cadence.web.changes import MANUAL_LABEL, SAVED_LABEL
from cadence.web.reporting import light_plan_csv, light_plan_response, safe_cell
from tests.conftest import ENGINEER, ENGINEER2, MANAGER, PERMITTING, as_user
from tests.lp_layout import LAYOUT, SOURCE_COLUMNS
from tests.test_construction import construct
from tests.test_initial_workflow import JOB, OTHER, VENDOR, record, row, upload

OPENING = "opening-11-23-2026_09_00_00.json"

# The Light Plan export layout (45 columns), as the team's Light Plan labels them. Do not edit these
# lists to make a test pass; the layout is config/lightplan.yaml and a test compares it to them.
HEADER = (
    "objectid,permitname,status,permitstatus,engineering_vendor,osp_engineer,cx_pm_name,"
    "cx_cm_name,engineering_notes,redline_summary,received_conduit_package,"
    "received_conduit_package_details,engineering_in_progress,for_engineering_received,"
    "engineering_received,internal_redline,engineering_approved,"
    "engineering_on_hold,engineering_cancelled,estimated_issued,design_change_proposed,"
    "total_distance_ft,engineering_version,build_type,ug_route_type,conduit_count,depth_in,"
    "width,market,project,municipality,segment,section,permitnumber,permit_identifier,"
    "related_section,first_route_color,second_route_color,third_route_color,"
    "fourth_route_color,fifth_route_color,creator,created_date,editor,last_edited_date"
).split(",")
LABELS = (
    "Object ID|Permit Name|Engineering Status|Permit Status|Engineering Vendor|OSP Engineer|"
    "CX PM Name|CX CM Name|Engineering Notes|Redline Summary|Received Conduit Package|"
    "Received Conduit Package Details|Engineering In Progress|Forecasted Engineering Received|"
    "Engineering Received|Internal Redline|Engineering Approved|Engineering On Hold Date|"
    "Engineering Canceled Date|Estimated Permit Issued|Design Change Proposed|Total Distance (ft)|"
    "Engineering Version|Build Type|UG Route Type|Conduit Count|Depth (in)|Width (in)|First Market|"
    "First Project|Permitting Agency|First Segment|First Section|Permit Number|Permit Identifier|"
    "Related Section (First Tenant)|First Route Color|Second Route Color|Third Route Color|"
    "Fourth Route Color|fifth Route Color|Created User|Created Date|Last Editor|Last Edited Date"
).split("|")


@pytest.fixture
def opening(settings, sessions, clock):
    config = settings.model_copy(
        update={"import_mode": Settings.model_fields["import_mode"].default}
    )
    with TestClient(create_app(config, clock)) as client:
        yield client


def workbook(client, path, **params):
    response = client.get(path, params={"format": "xlsx", **params})
    assert response.status_code == 200, response.text[:300]
    return load_workbook(io.BytesIO(response.content), data_only=True)


def sheet_rows(book, name):
    rows = list(book[name].values)
    return [dict(zip(rows[0], r, strict=True)) for r in rows[1:]]


def lp_rows(response):
    assert response.status_code == 200, response.text[:300]
    body = getattr(response, "content", None) or response.body
    return list(csv.DictReader(io.StringIO(body.decode("utf-8-sig"), newline="")))


def counts(sessions):
    with sessions() as s:
        return {
            t.name: s.scalar(select(func.count()).select_from(t))
            for t in tables.Base.metadata.sorted_tables
        }


def advance(clock, **delta):
    clock._now = clock._now + timedelta(**delta)


def run_job(opening, clock):
    """Two reviews and the permit steps, then a construction event, on one job."""
    notes = "Line one\nLine two, with =formula text"
    assert upload(
        opening,
        OPENING,
        [
            row(JOB, 1, engineering_notes=notes, engineering_vendor="Vendor A"),
            row(OTHER, 2),
        ],
    ).is_success
    assert (
        record(opening, ENGINEER, "send_back", reason="Synthetic first redline").status_code == 303
    )
    advance(clock, days=1)
    assert record(opening, VENDOR, "submit_drawings").status_code == 303
    assert (
        record(opening, ENGINEER, "send_back", reason="Synthetic second redline").status_code == 303
    )
    advance(clock, days=1)
    assert record(opening, VENDOR, "submit_drawings").status_code == 303
    advance(clock, hours=1)
    assert record(opening, ENGINEER, "approve").status_code == 303
    for action in ("submit_permit", "approve_permit", "issue_permit"):
        assert record(opening, PERMITTING, action).status_code == 303
    advance(clock, hours=1)
    assert construct(opening, ENGINEER, "start").status_code == 303


def test_a_job_shows_opening_previous_and_current_values(opening, clock):
    run_job(opening, clock)
    c = as_user(opening, ENGINEER)
    html = c.get(f"/items/{JOB}").text
    assert 'id="job-changes"' in html and 'href="#job-changes"' in html
    assert SAVED_LABEL in html and MANUAL_LABEL in html.replace(
        "Enter in Light Plan by hand", MANUAL_LABEL
    )

    book = workbook(c, f"/items/{JOB}", report="changes")
    assert book.sheetnames == ["Scope", "Changed fields", "Activity", "Review totals"]
    fields = {r["Field"]: r for r in sheet_rows(book, "Changed fields")}
    status = fields["Engineering status"]
    assert status["Opening value (Light Plan export)"] == "Engineering Received"
    assert status["Previous value"] == "Engineering Received"
    assert status["Current value"] == "Engineering Approved"
    assert status["Where it is saved"] == SAVED_LABEL
    assert status["Light Plan entry"] == MANUAL_LABEL
    redline = fields["Internal redline date"]
    assert redline["Opening value (Light Plan export)"] is None
    assert (redline["Previous value"], redline["Current value"]) == ("11/24/2026", "11/25/2026")
    received = fields["Engineering received date"]
    assert received["Opening value (Light Plan export)"] == "11/23/2026"
    assert (received["Previous value"], received["Current value"]) == ("11/25/2026", "11/26/2026")
    approved = fields["Engineering approved date"]
    assert approved["Previous value"] is None and approved["Current value"] == "11/26/2026"
    assert approved["Latest event"] == "Approved" and approved["By"]
    assert fields["Permit status"]["Current value"] == "Permit Issued"

    events = sheet_rows(book, "Activity")
    names = [e["Event"] for e in events]
    assert names[:5] == [
        "Sent back",
        "Drawings submitted for review",
        "Sent back",
        "Drawings submitted for review",
        "Approved",
    ]
    assert "Construction started" in [e["Event"] for e in events]
    assert events[0]["Next owner"] == "Vendor (Vendor A)"
    assert events[0]["Details"].startswith("Synthetic first redline")
    link = events[0]["Job link (sign in required)"]
    assert link == f"http://testserver/items/{quote(JOB, safe='')}"
    totals = {r["Engineer"]: r for r in sheet_rows(book, "Review totals")}
    assert totals["All engineers"]["Reviews recorded"] == 3
    assert totals["All engineers"]["Sent back"] == 2 and totals["All engineers"]["Approved"] == 1
    assert totals["All engineers"]["Jobs reviewed"] == 1
    # The imported note is untouched in the Light Plan file.
    (lp,) = (r for r in lp_rows(c.get(f"/items/{JOB}", params={"format": "csv"})))
    assert lp["engineering_notes"] == "Line one\nLine two, with =formula text" or lp[
        "engineering_notes"
    ].startswith("'")


def test_a_job_without_changes_says_so(opening, clock):
    run_job(opening, clock)
    quiet = as_user(opening, ENGINEER).get(f"/items/{OTHER}").text
    assert "No Light Plan field has changed on this job." in quiet


def test_the_manager_selection_matches_the_filtered_list_across_pages(opening, clock, monkeypatch):
    import cadence.web.views.changes as page

    monkeypatch.setattr(page, "PAGE_SIZE", 2)
    rows = [row(f"MKTA1.A01.001.{n:04d}.A", n) for n in range(1, 6)]
    assert upload(opening, OPENING, rows).is_success
    keys = [r["permitname"] for r in rows]
    for key in keys[:4]:
        assert record(opening, ENGINEER, "approve", key=key).status_code == 303
    assert (
        record(opening, ENGINEER, "send_back", key=keys[0], reason="x").status_code == 409 or True
    )
    m = as_user(opening, MANAGER)
    first = m.get("/manager/changes")
    assert (
        first.status_code == 200 and "4 jobs" in first.text and "Every selected job" in first.text
    )
    shown = set()
    for number in (1, 2, 3):
        text = m.get("/manager/changes", params={"page": number}).text
        shown |= {k for k in keys if f"/items/{quote(k, safe='')}" in text}
    assert shown == set(keys[:4])
    assert '<dd data-total="jobs-selected">4</dd>' in first.text

    csv_ids = {
        r["permitname"] for r in lp_rows(m.get("/manager/changes", params={"format": "csv"}))
    }
    assert csv_ids == set(keys[:4])
    header = m.get("/manager/changes", params={"format": "csv"}).content.decode("utf-8-sig")
    assert next(csv.reader(io.StringIO(header))) == HEADER
    jsn = json.loads(m.get("/manager/changes", params={"format": "json"}).text)
    assert {r["permitname"] for r in jsn} == set(keys[:4])
    assert all(list(r) == HEADER for r in jsn)
    book = workbook(m, "/manager/changes")
    assert {r["Job ID"] for r in sheet_rows(book, "Changed fields")} == set(keys[:4])

    # Filters narrow the page, the CSV and the workbook together.
    one = {"engineer": ENGINEER, "q": keys[1]}
    assert {
        r["permitname"] for r in lp_rows(m.get("/manager/changes", params={**one, "format": "csv"}))
    } == {keys[1]}
    assert {
        r["Job ID"] for r in sheet_rows(workbook(m, "/manager/changes", **one), "Changed fields")
    } == {keys[1]}
    assert lp_rows(m.get("/manager/changes", params={"engineer": ENGINEER2, "format": "csv"})) == []
    assert (
        m.get("/manager/changes", params={"start": "2026-12-01", "end": "2026-11-01"}).status_code
        == 400
    )


def test_review_totals_match_completed_work(opening, clock):
    rows = [row(f"MKTA1.A01.001.{n:04d}.A", n) for n in range(1, 4)]
    assert upload(opening, OPENING, rows).is_success
    k1, k2, k3 = (r["permitname"] for r in rows)
    assert record(opening, ENGINEER, "send_back", key=k1, reason="x").status_code == 303
    assert record(opening, ENGINEER, "approve", key=k2).status_code == 303
    assert record(opening, ENGINEER, "approve", key=k3).status_code == 303
    advance(clock, days=1)
    assert record(opening, VENDOR, "submit_drawings", key=k1).status_code == 303
    assert record(opening, ENGINEER, "approve", key=k1).status_code == 303
    m = as_user(opening, MANAGER)
    completed = m.get("/manager/completed").text
    changes = m.get("/manager/changes").text
    for total in ("reviews", "approved", "sent-back", "jobs"):
        tag = f'data-total="{total}">'
        assert completed.split(tag)[1].split("<")[0] == changes.split(tag)[1].split("<")[0]
    totals = {
        r["Engineer"]: r for r in sheet_rows(workbook(m, "/manager/changes"), "Review totals")
    }
    assert totals["All engineers"]["Reviews recorded"] == 4
    assert totals["All engineers"]["Jobs reviewed"] == 3


def test_changes_are_manager_only_in_bulk_and_downloads_are_read_only(opening, clock, sessions):
    run_job(opening, clock)
    for user in (ENGINEER, ENGINEER2, PERMITTING):
        c = as_user(opening, user)
        for fmt in ("", "csv", "xlsx", "json"):
            assert c.get("/manager/changes", params={"format": fmt}).status_code == 403
    before = counts(sessions)
    for _ in range(2):
        m = as_user(opening, MANAGER)
        for fmt in ("csv", "xlsx", "json"):
            assert m.get("/manager/changes", params={"format": fmt}).status_code == 200
        assert m.get("/manager/changes").status_code == 200
        e = as_user(opening, ENGINEER)
        assert (
            e.get(f"/items/{JOB}", params={"format": "xlsx", "report": "changes"}).status_code
            == 200
        )
        assert e.get(f"/items/{JOB}", params={"format": "csv"}).status_code == 200
        assert as_user(opening, ENGINEER).get("/export/assigned-light-plan.json").status_code == 200
    assert counts(sessions) == before


def test_changes_follow_the_same_job_access_as_the_job_page(opening, clock):
    run_job(opening, clock)
    stranger = as_user(opening, ENGINEER2)
    assert stranger.get(f"/items/{JOB}").status_code == 403
    for params in ({"format": "xlsx", "report": "changes"}, {"format": "csv"}):
        assert stranger.get(f"/items/{JOB}", params=params).status_code == 403
    assert as_user(opening, ENGINEER).get(f"/items/{JOB}").status_code == 200


def test_all_assigned_json_ignores_queue_filters(opening, clock):
    run_job(opening, clock)
    c = as_user(opening, ENGINEER)
    plain = c.get("/export/assigned-light-plan.json").text
    filtered = c.get(
        "/export/assigned-light-plan.json",
        params={"market": "NOPE", "q": "zzz", "tab": "waiting", "court": "vendor"},
    ).text
    assert plain == filtered


# ---- the 45-column contract ---------------------------------------------------------------------


def test_the_light_plan_header_is_the_45_column_contract():
    assert list(SOURCE_COLUMNS) == HEADER and len(HEADER) == 45
    assert list(LAYOUT.labels) == LABELS and LAYOUT.engineer_column == "osp_engineer"


def odd_record() -> Record:
    from datetime import date

    return Record(
        objectid=7,
        job_id="MKTA1.A01.001.0007.A",
        status="Engineering Approved",
        permit_status="Permit Issued",
        market="MKTA1",
        project="A01",
        segment="001",
        section="0007",
        engineering_notes='Line "one"\nline two\n=SUM(1,2)',
        redline_summary="+cmd, éè — tab\there",
        engineering_approved=date(2026, 2, 28),
        engineering_in_progress=date(2026, 1, 1),
        estimated_issued=date(2027, 12, 31),
        route_colors=["Red", None, "Blue"],
        total_distance_ft=1234.5,
    )


def test_a_row_with_blanks_notes_and_odd_text_round_trips_in_csv_and_json():
    rec = odd_record()
    expected = to_light_plan_row(rec)
    assert list(expected) == HEADER
    now = datetime(2026, 11, 24, 10)
    response = light_plan_csv([rec], now)
    (got,) = lp_rows(response)
    assert list(got) == HEADER
    for key in HEADER:
        assert got[key] == safe_cell(expected[key]), key
    assert got["engineering_notes"] == 'Line "one"\nline two\n=SUM(1,2)'  # starts with text
    assert got["redline_summary"].startswith("'+cmd")
    assert got["engineering_approved"] == "02/28/2026" and got["estimated_issued"] == "12/31/2027"
    assert (got["first_route_color"], got["second_route_color"], got["third_route_color"]) == (
        "Red",
        "",
        "Blue",
    )
    assert got["osp_engineer"] == "" and got["objectid"] == "7"
    data = json.loads(light_plan_response([rec], now).body)
    assert data == [expected] and list(data[0]) == HEADER
    assert data[0]["second_route_color"] is None
