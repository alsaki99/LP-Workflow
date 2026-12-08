import csv
import io
from urllib.parse import quote

import pytest

from tests.conftest import ADMIN, ENGINEER, MANAGER, as_user


def download(client, path, **filters):
    response = client.get(path, params={"format": "csv", **filters}, follow_redirects=False)
    assert response.status_code == 200, response.text[:300]
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["content-disposition"].endswith('.csv"')
    assert response.content.startswith(b"\xef\xbb\xbf")
    return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))


@pytest.mark.parametrize(
    "path,user",
    [
        ("/find", ENGINEER),
        ("/manager", MANAGER),
        ("/todo", MANAGER),
        ("/markets", MANAGER),
        ("/reengineering", ENGINEER),
        ("/exceptions", MANAGER),
        ("/lessons", ENGINEER),
        ("/admin/imports", ADMIN),
        ("/performance", MANAGER),
        ("/ai-analysis", ENGINEER),
    ],
)
def test_data_views_offer_a_csv_download(client, path, user):
    client = as_user(client, user)
    response = client.get(path)
    assert response.status_code == 200 and "format=csv" in response.text
    download(client, path)


@pytest.mark.parametrize(
    "path", ["/manager", "/todo", "/markets", "/exceptions", "/performance", "/admin/imports"]
)
def test_csv_respects_report_permissions(client, path):
    assert as_user(client, ENGINEER).get(path, params={"format": "csv"}).status_code == 403


def test_find_filters_all_matches_regardless_of_page_and_respects_roles(client):
    manager = as_user(client, MANAGER)
    full = download(manager, "/find", court="done", market="MKTA1")
    assert full and {r["Market"] for r in full} == {"MKTA1"}
    assert download(manager, "/find", court="done", market="MKTA1", page=2) == full
    assert download(as_user(client, ENGINEER), "/find", market="MKTB1") == []


def test_find_applies_the_same_advanced_filters_to_html_and_csv(client):
    manager = as_user(client, MANAGER)
    filters = {"market": "MKTA1", "permit": "Not Started", "court": "engineer", "stale": "only"}
    response = manager.get("/find", params=filters)
    rows = download(manager, "/find", **filters)
    assert rows and f"{len(rows)} job" in response.text
    assert all(
        r["Market"] == "MKTA1" and r["Permit status"] == "Not Started" and r["Late"] == "Yes"
        for r in rows
    )


def test_report_filters_are_applied_to_sections_and_import_history(client):
    manager = as_user(client, MANAGER)
    team = download(manager, "/manager", market="MKTA1")
    assert team and {r["Market"] for r in team} == {"MKTA1"}
    performance = download(manager, "/performance", section="engineers", q="Engineer One")
    assert performance and {r["Section"] for r in performance} == {"Engineers"}
    assert {r["Engineer"] for r in performance} == {"Engineer One"}
    markets = download(manager, "/markets", q="MKTA1")
    assert markets and {r["Market"] for r in markets} == {"MKTA1"}
    assert download(manager, "/exceptions", q="no such imported exception here") == []
    admin = as_user(client, ADMIN)
    history = download(admin, "/admin/imports", result="ok")
    assert len(history) == 2 and {r["Result"] for r in history} == {"ok"}
    assert download(admin, "/admin/imports", result="failed") == []


def test_job_export_and_history_filters_follow_job_visibility(client):
    manager = as_user(client, MANAGER)
    row = next(r for r in download(manager, "/find", market="MKTB1") if "#" not in r["Job ID"])
    path = "/items/" + quote(row["Job ID"], safe="")
    data = download(manager, path, section="activity", q="no such workflow activity here")
    assert any(
        r["Section"] == "Job overview" and r["Field"] == "Job ID" and r["Value"] == row["Job ID"]
        for r in data
    )
    assert not {"Revisions", "Workflow activity", "Related Light Plan rows"} & {
        r["Section"] for r in data
    }
    assert as_user(client, ENGINEER).get(path, params={"format": "csv"}).status_code == 403
