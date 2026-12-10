import csv
import io
from urllib.parse import quote

import pytest
from openpyxl import load_workbook

from cadence.ingest.base import SOURCE_COLUMNS
from cadence.web.reporting import xlsx_response
from tests.conftest import ADMIN, ENGINEER, MANAGER, as_user


def download(client, path, **filters):
    response = client.get(path, params={"format": "csv", **filters}, follow_redirects=False)
    assert response.status_code == 200, response.text[:300]
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["content-disposition"].endswith('.csv"')
    assert response.content.startswith(b"\xef\xbb\xbf")
    reader = csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"), newline=""))
    assert tuple(reader.fieldnames) == SOURCE_COLUMNS
    return list(reader)


def download_workbook(client, path, sheet=None, **filters):
    response = client.get(path, params={"format": "xlsx", **filters}, follow_redirects=False)
    assert response.status_code == 200, response.text[:300]
    assert response.headers["content-disposition"].endswith('.xlsx"')
    book = load_workbook(io.BytesIO(response.content), read_only=True, data_only=True)
    try:
        rows = (book[sheet] if sheet else book.active).values
        headers = next(rows)
        return [dict(zip(headers, row, strict=True)) for row in rows]
    finally:
        book.close()


def test_report_workbook_keeps_untrusted_note_text_literal():
    response = xlsx_response("report.xlsx", ("Note",), [('=HYPERLINK("https://example.com","x")',)])
    book = load_workbook(io.BytesIO(response.body))
    cell = book.active["A2"]
    assert cell.data_type == "s" and cell.value.startswith("=HYPERLINK")
    book.close()


@pytest.mark.parametrize(
    "path,user",
    [
        ("/find", ENGINEER),
        ("/manager", MANAGER),
        ("/todo", MANAGER),
        ("/reengineering", ENGINEER),
        ("/exceptions", MANAGER),
        ("/lessons", ENGINEER),
        ("/admin/lp-updates.csv", ADMIN),
        ("/export/queue.csv", ENGINEER),
    ],
)
def test_data_views_offer_a_csv_download(client, path, user):
    client = as_user(client, user)
    response = client.get(path)
    if not path.endswith(".csv"):
        assert response.status_code == 200 and "format=csv" in response.text
    download(client, path)


@pytest.mark.parametrize(
    "path,user",
    [
        ("/markets", MANAGER),
        ("/performance", MANAGER),
        ("/admin/imports", ADMIN),
        ("/ai-analysis", ENGINEER),
    ],
)
def test_report_only_views_export_a_workbook_even_from_old_links(client, path, user):
    client = as_user(client, user)
    assert "format=xlsx" in client.get(path).text
    download_workbook(client, path)
    assert (
        client.get(path, params={"format": "csv"}).headers["content-disposition"].endswith('.xlsx"')
    )


@pytest.mark.parametrize(
    "path", ["/manager", "/todo", "/markets", "/exceptions", "/performance", "/admin/imports"]
)
def test_csv_respects_report_permissions(client, path):
    assert as_user(client, ENGINEER).get(path, params={"format": "csv"}).status_code == 403


def test_find_filters_all_matches_regardless_of_page_and_respects_roles(client):
    manager = as_user(client, MANAGER)
    full = download(manager, "/find", court="done", market="MKTA1")
    assert full and {r["market"] for r in full} == {"MKTA1"}
    assert download(manager, "/find", court="done", market="MKTA1", page=2) == full
    assert download(as_user(client, ENGINEER), "/find", market="MKTB1") == []


def test_find_applies_the_same_advanced_filters_to_html_and_csv(client):
    manager = as_user(client, MANAGER)
    filters = {"market": "MKTA1", "permit": "Not Started", "court": "engineer", "stale": "only"}
    response = manager.get("/find", params=filters)
    rows = download(manager, "/find", **filters)
    assert rows and f"{len(rows)} job" in response.text
    assert all(r["market"] == "MKTA1" and r["permitstatus"] == "Not Started" for r in rows)


def test_report_filters_are_applied_to_sections_and_import_history(client):
    manager = as_user(client, MANAGER)
    team = download(manager, "/manager", market="MKTA1")
    assert team and {r["market"] for r in team} == {"MKTA1"}
    performance = download_workbook(
        manager, "/performance", sheet="Engineers", section="engineers", q="Engineer One"
    )
    assert performance
    assert {r["Engineer"] for r in performance} == {"Engineer One"}
    markets = download_workbook(manager, "/markets", sheet="Markets", q="MKTA1")
    assert markets and {r["Market"] for r in markets} == {"MKTA1"}
    assert download(manager, "/exceptions", q="no such imported exception here") == []
    admin = as_user(client, ADMIN)
    history = download_workbook(admin, "/admin/imports", result="ok")
    assert len(history) == 2 and {r["Result"] for r in history} == {"ok"}
    assert download_workbook(admin, "/admin/imports", result="failed") == []


def test_job_export_and_history_filters_follow_job_visibility(client):
    manager = as_user(client, MANAGER)
    row = download(manager, "/find", market="MKTB1")[0]
    path = "/items/" + quote(row["permitname"], safe="")
    filters = {"section": "activity", "q": "no such workflow activity here"}
    assert download(manager, path, **filters) == [row]
    overview = download_workbook(manager, path, sheet="Job overview", **filters)
    assert {"Field": "Job ID", "Value": row["permitname"]} in overview
    for sheet in ("Revisions", "Workflow activity", "Related Light Plan rows"):
        assert download_workbook(manager, path, sheet=sheet, **filters) == []
    assert as_user(client, ENGINEER).get(path, params={"format": "csv"}).status_code == 403
