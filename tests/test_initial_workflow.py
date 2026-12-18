"""The opening export and the daily workflow owned by the app."""

import csv
import io
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from cadence.core.clock import BUSINESS_TZ
from cadence.ingest.json_adapter import JsonAdapter
from cadence.ingest.tabular_adapter import TabularAdapter
from cadence.normalize.normalizer import normalize
from cadence.settings import Settings
from cadence.store.importer import import_file
from cadence.web.app import create_app
from tests.conftest import ADMIN, ENGINEER, ENGINEER2, MANAGER, PERMITTING, as_user
from tests.lp_layout import SOURCE_COLUMNS
from tests.test_web import csrf_of

JOB = "MKTA1.A01.001.0001.A"
OTHER = "MKTA1.A01.001.0002.A"
VENDOR = "vendor.one@example.com"


def row(key, objectid, **changes):
    return {
        "objectid": objectid,
        "permitname": key,
        "status": "Engineering Received",
        "permitstatus": "Not Started",
        "market": "MKTA1",
        "engineering_vendor": "Vendor A",
        "engineering_received": "2026-11-23",
    } | changes


@pytest.fixture
def opening(settings, sessions, clock):
    config = settings.model_copy(
        update={"import_mode": Settings.model_fields["import_mode"].default}
    )
    with TestClient(create_app(config, clock)) as client:
        yield client


def upload(client, name, rows):
    as_user(client, ADMIN)
    csrf = csrf_of(client.get("/admin/imports").text)
    return client.post(
        "/admin/imports", data={"csrf": csrf}, files={"file": (name, json.dumps(rows))}
    )


def record(client, user, action, *, seen=None, reason="", key=JOB):
    as_user(client, user)
    page = client.get(f"/items/{key}")
    if seen is None:
        item = client.get(f"/api/items/{key}").json()["work_item"]
        seen = item["decision_id"] or ""
    return client.post(
        f"/items/{key}/decide",
        follow_redirects=False,
        data={
            "action": action,
            "seen_decision": seen,
            "reason_text": reason,
            "csrf": csrf_of(page.text),
        },
    )


def current(client, user=MANAGER):
    return as_user(client, user).get(f"/api/items/{JOB}").json()


def test_waiting_lists_follow_vendor_submissions_and_rejected_permits(opening):
    rejected = "MKTA1.A01.001.0003.A"
    assert upload(
        opening,
        "opening-11-23-2026_09_00_00.json",
        [
            row(JOB, 1),
            row(OTHER, 2, engineering_vendor="Vendor B"),
            row(rejected, 3, status="Engineering Approved", permitstatus="Permit Rejected"),
        ],
    ).is_success

    def waiting(user):
        jobs = as_user(opening, user).get("/api/queue?tab=waiting").json()["items"]
        return {job["job_id"] for job in jobs}

    assert waiting(VENDOR) == {JOB, rejected}
    assert waiting(PERMITTING) == {rejected}
    assert (
        record(opening, ENGINEER, "send_back", key=rejected, reason="Synthetic comment").status_code
        == 303
    )
    assert waiting(VENDOR) == {JOB}
    assert waiting(PERMITTING) == {rejected}
    assert record(opening, VENDOR, "submit_drawings", key=rejected).status_code == 303
    assert rejected in waiting(VENDOR) and rejected in waiting(PERMITTING)
    assert record(opening, ENGINEER, "approve", key=rejected).status_code == 303
    assert rejected not in waiting(PERMITTING)
    assert rejected in {job["job_id"] for job in opening.get("/api/queue").json()["items"]}


def test_invalid_job_forms_keep_the_draft_and_a_way_back(opening):
    assert upload(opening, "opening-11-23-2026_09_00_00.json", [row(JOB, 1)]).is_success
    as_user(opening, ENGINEER)
    job = f"/items/{JOB}"
    back = "/queue?market=MKTA1&tab=actions"
    note = opening.post(
        job + "/note",
        data={
            "reason_code": "unavailable",
            "reason_text": "Synthetic draft & remaining work",
            "csrf": csrf_of(opening.get(job).text),
            "back": back,
        },
    )
    assert note.status_code == 400
    assert "Synthetic draft &amp; remaining work</textarea>" in note.text
    assert "/queue?market=MKTA1&amp;tab=actions" in note.text
    assert f'action="{job}" aria-label="Filter this report"' in note.text

    decision = opening.post(
        job + "/decide",
        data={"action": "send_back", "reason_code": "other", "csrf": csrf_of(note.text)},
    )
    assert decision.status_code == 400
    assert 'data-stage-action="send_back" open' in decision.text
    assert "Write the reason in your own words" in decision.text
    assert record(opening, ENGINEER, "send_back", reason="Synthetic redline").status_code == 303

    as_user(opening, VENDOR)
    forecast = opening.post(
        job + "/forecast",
        data={"forecast_on": "2026-11-20", "csrf": csrf_of(opening.get(job).text)},
    )
    assert forecast.status_code == 400
    assert "The vendor's forecast cannot be in the past." in forecast.text.replace("&#39;", "'")
    assert 'value="2026-11-20" required' in forecast.text


def test_inline_assignment_returns_to_the_filtered_todo(opening):
    key = "MKTZZ.A01.001.0001.A"
    assert upload(
        opening, "opening-11-23-2026_09_00_00.json", [row(key, 1, market="MKTZZ")]
    ).is_success
    as_user(opening, MANAGER)
    path = "/todo?market=MKTZZ&section=unassigned_engineer"
    page = opening.get(path)
    assert (
        'name="back" value="/todo?market=MKTZZ&amp;section=unassigned_engineer#unassigned"'
        in page.text
    )
    assigned = opening.post(
        f"/items/{key}/assign",
        data={
            "role": "engineer",
            "person": ENGINEER,
            "back": path + "#unassigned",
            "csrf": csrf_of(page.text),
        },
        follow_redirects=False,
    )
    assert assigned.headers["location"] == path + "#unassigned"
    assert key not in opening.get(path).text
    queue = as_user(opening, ENGINEER).get("/api/queue").json()["items"]
    assert [job["job_id"] for job in queue] == [key]


def test_job_history_uses_eastern_day_before_utc_midnight_rollover(opening, clock):
    assert upload(opening, "opening-11-23-2026_09_00_00.json", [row(JOB, 1)]).is_success
    clock._now = datetime(2026, 11, 24, 23, 45, tzinfo=BUSINESS_TZ)
    as_user(opening, ENGINEER)
    job = f"/items/{JOB}"
    note = "Synthetic note recorded before local midnight"
    assert opening.post(
        job + "/note",
        data={"reason_code": "other", "reason_text": note, "csrf": csrf_of(opening.get(job).text)},
    ).is_success
    on_the_24th = opening.get(
        job, params={"section": "activity", "start": "2026-11-24", "end": "2026-11-24"}
    )
    on_the_25th = opening.get(
        job, params={"section": "activity", "start": "2026-11-25", "end": "2026-11-25"}
    )
    # the summary above the actions always shows the latest note; the history is what is filtered
    assert note in on_the_24th.text.partition('id="rec-h"')[2]
    assert note not in on_the_25th.text.partition('id="rec-h"')[2]


def test_initial_upload_rejects_bad_inputs_then_locks_after_a_success(
    opening, sessions, clock, tmp_path
):
    valid = [row(JOB, 1)]
    assert upload(opening, "opening-11-23-2026_09_00_00.json", []).status_code == 400
    broken = [row(JOB, 1), row(OTHER, 2, market="")]
    assert upload(opening, "opening-11-23-2026_09_00_00.json", broken).status_code == 400
    assert upload(opening, "opening-12-01-2026_09_00_00.json", valid).status_code == 400
    assert as_user(opening, ADMIN).get("/health").json()["latest_import"] is None

    response = upload(opening, "opening-11-23-2026_09_00_00.json", valid)
    assert response.status_code == 200 and 'name="file"' not in response.text
    assert current(opening)["work_item"]["status"] == "Engineering Received"
    assert as_user(opening, ADMIN).get("/health").json()["data_is_stale"] is False

    replacement = [row(JOB, 1, status="Engineering Approved")]
    assert upload(opening, "later-11-24-2026_09_00_00.json", replacement).status_code == 409
    later = tmp_path / "later-11-24-2026_09_00_00.json"
    later.write_text(json.dumps(replacement), encoding="utf-8")
    assert (
        import_file(later, sessions, clock, force_backfill=True, initial_only=True).status
        == "refused"
    )
    assert current(opening)["work_item"]["status"] == "Engineering Received"


def test_two_different_opening_imports_cannot_both_succeed(sessions, clock, tmp_path):
    paths = [tmp_path / f"opening-11-23-2026_0{n}_00_00.json" for n in (8, 9)]
    for objectid, path in enumerate(paths, start=1):
        path.write_text(json.dumps([row(JOB, objectid)]), encoding="utf-8")
    with ThreadPoolExecutor(2) as pool:
        first, second = (
            pool.submit(import_file, path, sessions, clock, initial_only=True) for path in paths
        )
        assert {first.result().status, second.result().status} == {"ok", "refused"}


def test_manager_light_plan_export_downloads_current_rows_in_source_format(
    opening, clock, tmp_path
):
    original = row(
        JOB,
        1,
        permitnumber="SAMPLE-ROW-20",
        first_route_color="Orange",
        third_route_color="Blue",
        fifth_route_color="Green",
        engineering_notes='Verify curb cuts, restoration limits, and the "no bore" zone.\nConfirm with the inspector.',
        redline_summary="C-04: move HH-06 away from the driveway.",
        section="0001",
    )
    other_market = row("MKTB1.B03.014.0106.A", 2, market="MKTB1")
    assert upload(opening, "opening-11-23-2026_09_00_00.json", [original, other_market]).is_success
    assert record(opening, ENGINEER, "approve").status_code == 303
    path = "/manager/light-plan.json"
    assert as_user(opening, ENGINEER).get(path).status_code == 403
    manager = as_user(opening, MANAGER)
    assert f'href="{path}?market=MKTA1"' in manager.get("/manager?market=MKTA1").text
    assert len(manager.get(path).json()) == 2
    assert manager.get(path, params={"market": "MKTC1"}).json() == []

    download = manager.get(path, params={"market": "MKTA1"})
    assert download.headers["content-type"] == "application/json"
    assert download.headers["cache-control"] == "no-store"
    (row_data,) = download.json()
    assert tuple(row_data) == SOURCE_COLUMNS
    assert row_data["permitname"] == JOB
    assert row_data["status"] == "Engineering Approved"
    assert row_data["permitstatus"] == "Not Started"
    assert row_data["engineering_approved"] == "11/24/2026"
    assert "as_builts_recieved" not in row_data  # Light Plan has no such column
    assert row_data["permitnumber"] == original["permitnumber"]
    assert row_data["engineering_notes"] == original["engineering_notes"]
    assert row_data["second_route_color"] is None
    assert row_data["third_route_color"] == "Blue"
    assert row_data["fourth_route_color"] is None
    assert row_data["fifth_route_color"] == "Green"
    csv_download = manager.get("/manager", params={"market": "MKTA1", "format": "csv"})
    (csv_row,) = csv.DictReader(io.StringIO(csv_download.text.lstrip("\ufeff"), newline=""))
    assert tuple(csv_row) == SOURCE_COLUMNS
    assert csv_row["engineering_approved"] == "11/24/2026"
    assert csv_row["engineering_notes"] == original["engineering_notes"]
    assert csv_row["redline_summary"] == original["redline_summary"]
    assert csv_row["second_route_color"] == ""
    assert csv_row["third_route_color"] == "Blue"
    assert csv_row["fourth_route_color"] == ""
    assert csv_row["fifth_route_color"] == "Green"
    csv_filename = csv_download.headers["content-disposition"].split('"')[1]
    exported_csv = tmp_path / csv_filename
    exported_csv.write_bytes(csv_download.content)
    decoded_csv = normalize(TabularAdapter().read(exported_csv), clock)
    assert not decoded_csv.issues
    assert decoded_csv.records[0].engineering_notes == original["engineering_notes"]
    assert row_data["section"] == "0001"

    filename = download.headers["content-disposition"].split('"')[1]
    assert filename.startswith("engineering_editor-11-24-2026_")
    exported = tmp_path / filename
    exported.write_bytes(download.content)
    decoded = normalize(JsonAdapter().read(exported), clock)
    assert not decoded.issues
    (record_data,) = decoded.records
    assert record_data.route_colors == ["Orange", None, "Blue", None, "Green"]
    assert record_data.engineering_approved == clock.today()


def test_engineer_light_plan_export_includes_current_assignments_across_both_tabs(opening):
    cross_market = "MKTB1.B03.014.0106.A"
    neighboring = "MKTB1.B03.014.0108.A"
    jobs = [
        row(JOB, 1),
        row(OTHER, 2),
        row(cross_market, 3, market="MKTB1"),
        row(neighboring, 4, market="MKTB1"),
    ]
    assert upload(opening, "opening-11-23-2026_09_00_00.json", jobs).is_success

    as_user(opening, MANAGER)
    for key, engineer in ((OTHER, ENGINEER2), (cross_market, ENGINEER)):
        csrf = csrf_of(opening.get(f"/items/{key}").text)
        result = opening.post(
            f"/items/{key}/assign",
            follow_redirects=False,
            data={
                "role": "engineer",
                "person": engineer,
                "reason_text": "Synthetic cross-market review",
                "csrf": csrf,
            },
        )
        assert result.status_code == 303
    assert record(opening, ENGINEER, "approve", key=cross_market).status_code == 303

    path = "/export/assigned-light-plan.json"
    for role in (MANAGER, PERMITTING, VENDOR):
        assert as_user(opening, role).get(path).status_code == 403
    engineer = as_user(opening, ENGINEER)
    for tab in ("actions", "waiting"):
        assert f'href="{path}"' in engineer.get("/queue", params={"tab": tab}).text
    download = engineer.get(path, params={"tab": "waiting", "engineer": ENGINEER2, "page": 3})
    assert download.headers["content-type"] == "application/json"
    assert download.headers["content-disposition"].startswith(
        'attachment; filename="engineering_editor-'
    )
    assert download.headers["cache-control"] == "no-store"
    assert all(tuple(raw) == SOURCE_COLUMNS for raw in download.json())
    assert [
        (raw["permitname"], raw["status"], raw["engineering_approved"]) for raw in download.json()
    ] == [(JOB, "Engineering Received", None), (cross_market, "Engineering Approved", "11/24/2026")]


def test_job_scoped_assignment_and_all_local_handoffs(opening):
    assert upload(
        opening, "opening-11-23-2026_09_00_00.json", [row(JOB, 1), row(OTHER, 2)]
    ).is_success
    as_user(opening, MANAGER)
    csrf = csrf_of(opening.get(f"/items/{JOB}").text)
    response = opening.post(
        f"/items/{JOB}/assign",
        follow_redirects=False,
        data={
            "role": "engineer",
            "person": ENGINEER2,
            "reason_text": "Synthetic specialist review",
            "csrf": csrf,
        },
    )
    assert response.status_code == 303
    queue = as_user(opening, ENGINEER2).get("/api/queue").json()["items"]
    assert [item["job_key"] for item in queue] == [JOB]
    assert opening.get(f"/api/items/{OTHER}").status_code == 403
    assert "Send back with a redline" in opening.get(f"/items/{JOB}").text

    assert record(opening, ENGINEER2, "send_back", reason="Synthetic redline").status_code == 303
    assert current(opening)["work_item"]["court"] == "vendor"
    assert record(opening, ENGINEER, "submit_drawings").status_code == 409
    assert record(opening, VENDOR, "submit_drawings").status_code == 303
    review = current(opening, ENGINEER2)
    assert review["work_item"]["court"] == "engineer"
    assert review["record"]["engineering_received"] == "2026-11-24"
    copied = as_user(opening, MANAGER).get("/admin/lp-updates.csv").text.lstrip("\ufeff")
    assert next(csv.DictReader(io.StringIO(copied)))["status"] == "Engineering Received"
    assert record(opening, ENGINEER2, "approve", seen=0).status_code == 409
    assert record(opening, ENGINEER2, "approve").status_code == 303

    assert record(opening, PERMITTING, "submit_permit").status_code == 303
    assert current(opening)["work_item"]["court"] == "authority"
    assert (
        record(
            opening, PERMITTING, "reject_permit", reason="Synthetic authority comment"
        ).status_code
        == 303
    )
    assert (
        record(opening, ENGINEER2, "send_back", reason="Synthetic second redline").status_code
        == 303
    )
    assert record(opening, VENDOR, "submit_drawings").status_code == 303
    assert record(opening, ENGINEER2, "approve").status_code == 303
    assert current(opening)["work_item"]["court"] == "permitting"
    assert record(opening, PERMITTING, "submit_permit").status_code == 303
    assert record(opening, PERMITTING, "approve_permit").status_code == 303
    assert record(opening, PERMITTING, "issue_permit").status_code == 303
    assert record(opening, VENDOR, "receive_as_builts").status_code == 303
    state = current(opening)["work_item"]
    assert (state["stage"], state["decision_sync"]) == ("complete", "recorded")
    ready = opening.get("/admin/lp-updates.csv").text.lstrip("\ufeff")
    (mirror,) = csv.DictReader(io.StringIO(ready))
    assert mirror["permitname"] == JOB
    assert mirror["status"] == "Engineering Approved"
    assert mirror["permitstatus"] == "Permit Issued"
    assert "as_builts_recieved" not in mirror  # the receipt stays in LP Flow, not in the LP file


@pytest.mark.parametrize(
    "permitstatus,next_court,next_owner",
    [
        ("Not Started", "permitting", "Permitting One"),
        ("Permit Submitted", "authority", "Permit authority"),
    ],
)
def test_engineer_sees_the_actual_next_owner_before_approving(
    opening, permitstatus, next_court, next_owner
):
    payload = row(JOB, 1, permitstatus=permitstatus)
    assert upload(opening, "opening-11-23-2026_09_00_00.json", [payload]).is_success
    html = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
    approve = html.split('data-stage-action="approve"', 1)[1].split("</details>", 1)[0]
    assert f"court-{next_court}" in approve and next_owner in approve
    sendback = html.split('data-stage-action="send_back"', 1)[1].split("</details>", 1)[0]
    assert "court-vendor" in sendback and "Vendor A" in sendback and "Due back by" in sendback


def test_forecast_stays_with_its_vendor_and_redline_round(opening):
    rows = [row(JOB, 1), row(OTHER, 2, engineering_vendor="Vendor B")]
    assert upload(opening, "opening-11-23-2026_09_00_00.json", rows).is_success

    def set_forecast():
        as_user(opening, VENDOR)
        csrf = csrf_of(opening.get(f"/items/{JOB}").text)
        response = opening.post(
            f"/items/{JOB}/forecast",
            follow_redirects=False,
            data={
                "csrf": csrf,
                "forecast_on": "2026-12-15",
            },
        )
        assert response.status_code == 303
        assert current(opening)["work_item"]["vendor_forecast"] == "2026-12-15"

    def assign_vendor(vendor):
        as_user(opening, MANAGER)
        csrf = csrf_of(opening.get(f"/items/{JOB}").text)
        response = opening.post(
            f"/items/{JOB}/assign",
            follow_redirects=False,
            data={
                "csrf": csrf,
                "role": "vendor",
                "person": vendor,
                "reason_text": "Synthetic reassignment",
            },
        )
        assert response.status_code == 303
        assert current(opening)["work_item"]["vendor_forecast"] is None

    assert record(opening, ENGINEER, "send_back", reason="First synthetic round").status_code == 303
    set_forecast()
    assign_vendor("Vendor B")
    assign_vendor("Vendor A")
    set_forecast()
    assert record(opening, VENDOR, "submit_drawings").status_code == 303
    assert (
        record(opening, ENGINEER, "send_back", reason="Second synthetic round").status_code == 303
    )
    assert current(opening)["work_item"]["vendor_forecast"] is None
