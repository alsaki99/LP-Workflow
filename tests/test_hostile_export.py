"""Real exports contain things a tidy generator never makes. These must import and render on
every database (SQLite and Postgres are stricter about different things)."""

import json
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from cadence.store.importer import import_file
from cadence.web.app import create_app
from tests.conftest import MANAGER, SMALL, as_user


def hostile_rows():
    rows = json.loads(SMALL.read_text())
    nasty = {
        1: {"engineering_notes": "x" * 30000, "redline_summary": "y" * 30000},
        2: {
            "engineering_vendor": '=HYPERLINK("http://evil.example","click")',
            "municipality": "+cmd|calc",
        },
        3: {
            "permitname": "MKTA1.<img src=x onerror=alert(1)>.001.0001.A",
            "municipality": "<script>alert(1)</script>",
        },
        4: {"total_distance_ft": "1e308"},
        5: {"total_distance_ft": "-5"},
        6: {"total_distance_ft": "NaN"},
        7: {"status": "Engineering Received ", "permitstatus": " Not Started"},
        8: {"market": "mkta1"},
        11: {"engineering_vendor": "Ünïcödé 😀 \u202e rtl", "municipality": "\u0000null\u0000byte"},
        12: {
            "created_date": "0001-01-01",
            "last_edited_date": "9999-12-31",
            "engineering_received": "02/30/2026",
        },
        13: {"permitname": "A" * 500, "related_section": "B" * 500, "permit_identifier": "C" * 300},
        14: {"objectid": 99999999999999},  # larger than a 32-bit integer
        15: {"permitnumber": "P" * 400, "cx_pm_name": "N" * 1000, "build_type": "T" * 600},
        16: {"engineering_vendor": "V" * 5000},
    }
    for i, patch in nasty.items():
        rows[i].update(patch)
    rows.append({**rows[20], "objectid": rows[20]["objectid"]})  # a repeated object ID
    return rows


@pytest.fixture
def hostile_app(settings, clock, sessions, tmp_path):
    p = tmp_path / "engineering_editor-11-24-2026_09_00_00.json"
    p.write_text(json.dumps(hostile_rows()))
    out = import_file(p, sessions, clock)
    assert out.status == "ok", out.message
    with TestClient(create_app(settings, clock)) as c:
        yield c, out


def test_a_hostile_export_imports_and_reports_what_it_could_not_place(hostile_app):
    c, out = hostile_app
    assert out.counts["records"] >= 55 and out.counts["issues"] >= 8


def test_every_page_still_renders_after_a_hostile_import(hostile_app):
    c, _ = hostile_app
    for url in (
        "/",
        "/?tab=waiting",
        "/?court=any",
        "/manager",
        "/exceptions",
        "/lessons",
        "/find?q=A",
        "/api/queue?court=any",
    ):
        r = as_user(c, MANAGER).get(url)
        assert r.status_code == 200, url
        if "text/html" in r.headers["content-type"]:  # JSON is data, not markup
            assert "<script>alert(1)" not in r.text and "<img src=x" not in r.text, url


def test_hostile_text_is_escaped_everywhere_it_can_appear(hostile_app):
    c, _ = hostile_app
    items = as_user(c, MANAGER).get("/api/queue?court=any").json()["items"]
    for it in items:
        html = as_user(c, MANAGER).get(f"/items/{quote(it['job_key'], safe='')}").text
        assert "<script>alert(1)" not in html and "<img src=x onerror" not in html, it["job_key"]
    assert "'=HYPERLINK" in as_user(c, MANAGER).get("/export/queue.csv?court=any").content.decode()


def test_null_bytes_never_reach_the_database(hostile_app):
    c, _ = hostile_app
    text = json.dumps(as_user(c, MANAGER).get("/api/queue?court=any").json())
    assert "\\u0000" not in text


def test_huge_and_odd_numbers_survive(hostile_app):
    c, _ = hostile_app
    items = as_user(c, MANAGER).get("/api/queue?court=any").json()["items"]
    assert any(i["objectid"] == 99999999999999 for i in items)
