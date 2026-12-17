"""Files attached to each revision (task 06): storage, staging, retry, access. Synthetic data only."""

import hashlib
import re

import pytest
from fastapi.testclient import TestClient

from cadence.files import MemoryFileStore, safe_display_name, sniff
from cadence.files.samples import sample_bytes
from cadence.settings import Settings
from cadence.store import job_files
from cadence.store.tables import JobFileRow
from cadence.web.app import create_app
from tests.conftest import ENGINEER, ENGINEER2, ENGINEER3, MANAGER, as_user
from tests.test_initial_workflow import JOB, upload
from tests.test_intake import OPENING, deliver, in_progress, work
from tests.test_web import csrf_of


def pdf(tag: str) -> bytes:
    return b"%PDF-1.4\n% synthetic " + tag.encode() + b"\n%%EOF\n"


PNG = b"\x89PNG\r\n\x1a\n" + b"synthetic"


@pytest.fixture
def opening(settings, sessions, clock):
    config = settings.model_copy(
        update={"import_mode": Settings.model_fields["import_mode"].default}
    )
    with TestClient(create_app(config, clock)) as client:
        yield client


@pytest.fixture
def store(opening):
    fake = MemoryFileStore()
    opening.app.state.ctx.files = fake
    return fake


def post(client, user, key, path, data, files=None, request_id=None):
    as_user(client, user)
    token = csrf_of(client.get(f"/items/{key}").text)
    seen = (work(client, user, key).get("work_item") or {}).get("decision_id") or ""
    form = {"csrf": token, "seen_decision": seen} | data
    if request_id:
        form["request_id"] = request_id
    return client.post(f"/items/{key}/{path}", data=form, files=files, follow_redirects=False)


def send_back(client, user, files=None, request_id=None, **extra):
    data = {"action": "send_back", "reason_text": "Synthetic redline"} | extra
    return post(client, user, JOB, "decide", data, files, request_id)


def attached(sessions):
    with sessions() as s:
        return list(s.query(JobFileRow).order_by(JobFileRow.id))


def decision_count(sessions):
    from tests.test_intake import records

    return len(records(sessions).decisions)


def start(opening):
    assert upload(opening, OPENING, [in_progress()]).is_success
    assert deliver(opening, ENGINEER, "Rev A", at="2026-11-24T08:30").status_code == 303


def test_two_review_cycles_keep_every_version_even_with_the_same_name(opening, sessions, store):
    start(opening)
    first = send_back(
        opening, ENGINEER, [("files", ("markup.pdf", pdf("one"))), ("files", ("notes.png", PNG))]
    )
    assert first.status_code == 303
    assert deliver(opening, ENGINEER, "Rev B", at="2026-11-24T09:00").status_code == 303
    form = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
    assert "Add markups" in form and 'type="file"' in form and 'name="files"' in form
    second = send_back(opening, ENGINEER, [("files", ("markup.pdf", pdf("two")))])
    assert second.status_code == 303

    rows = attached(sessions)
    assert [(r.review_round, r.revision, r.original_name) for r in rows] == [
        (1, "Rev A", "markup.pdf"),
        (1, "Rev A", "notes.png"),
        (2, "Rev B", "markup.pdf"),
    ]
    assert {r.direction for r in rows} == {"markup"}
    assert rows[0].sha256 == hashlib.sha256(pdf("one")).hexdigest()
    assert rows[2].sha256 == hashlib.sha256(pdf("two")).hexdigest()
    page = as_user(opening, ENGINEER).get(f"/items/{JOB}")
    assert "Review round 1, revision Rev A" in page.text
    assert "Review round 2, revision Rev B" in page.text
    for row, body in zip(rows, (pdf("one"), PNG, pdf("two")), strict=True):
        got = opening.get(f"/items/{JOB}/files/{row.id}")
        assert got.status_code == 200 and got.content == body
        assert got.headers["content-disposition"].startswith("attachment;")
        assert got.headers["x-content-type-options"] == "nosniff"
        assert row.storage_id not in page.text
    assert len(store.objects) == 3


def test_incoming_prints_attach_to_the_delivery(opening, sessions, store):
    assert upload(opening, OPENING, [in_progress()]).is_success
    r = post(
        opening,
        ENGINEER,
        JOB,
        "delivery",
        {"action": "submit_drawings", "vendor": "Vendor A", "reference": "Rev A",
         "received_at": "2026-11-24T08:30"},
        [("files", ("print.pdf", pdf("print")))],
    )  # fmt: skip
    assert r.status_code == 303
    (row,) = attached(sessions)
    assert (row.direction, row.revision, row.review_round) == ("incoming", "Rev A", 1)
    assert row.delivery_id and row.decision_id
    assert "Incoming prints" in as_user(opening, ENGINEER).get(f"/items/{JOB}").text


def test_failed_second_upload_writes_nothing_and_retry_succeeds_once(opening, sessions, store):
    start(opening)
    before = decision_count(sessions)
    store.fail_puts_after = 1  # the first file is stored, the second fails
    files = [("files", ("a.pdf", pdf("a"))), ("files", ("b.pdf", pdf("b")))]
    bad = send_back(opening, ENGINEER, files, request_id="req1")
    assert bad.status_code == 400 or bad.status_code == 200
    assert "could not be saved" in bad.text
    assert "Reselect files" in bad.text and "Synthetic redline" in bad.text  # the draft is kept
    assert decision_count(sessions) == before and attached(sessions) == []
    assert store.objects == {}  # no orphan bytes
    assert work(opening, ENGINEER)["work_item"]["court"] == "engineer"  # the job did not move

    store.fail_puts_after = None
    ok = send_back(opening, ENGINEER, files, request_id="req1")
    assert ok.status_code == 303
    again = send_back(opening, ENGINEER, files, request_id="req1")  # a refresh or double submit
    assert again.status_code == 303
    assert decision_count(sessions) == before + 1
    assert len(attached(sessions)) == 2 and len(store.objects) == 2


def test_database_failure_removes_the_stored_bytes(opening, sessions, store, monkeypatch):
    start(opening)
    from cadence.store import workflow as wf

    def boom(*a, **k):
        raise RuntimeError("database down")

    monkeypatch.setattr(wf, "record_decision", boom)
    as_user(opening, ENGINEER)
    token = csrf_of(opening.get(f"/items/{JOB}").text)
    with pytest.raises(RuntimeError):
        opening.post(
            f"/items/{JOB}/decide",
            data={"csrf": token, "action": "send_back", "reason_text": "x"},
            files=[("files", ("a.pdf", pdf("a")))],
        )
    assert store.objects == {}


def test_wrong_type_and_oversize_and_empty_are_rejected(opening, sessions, store):
    start(opening)
    before = decision_count(sessions)
    fake_pdf = send_back(opening, ENGINEER, [("files", ("plan.pdf", b"<html>not a pdf</html>"))])
    assert fake_pdf.status_code == 400 and "not an accepted file type" in fake_pdf.text
    exe = send_back(opening, ENGINEER, [("files", ("run.exe", b"MZ\x90\x00"))])
    assert exe.status_code == 400
    empty = send_back(opening, ENGINEER, [("files", ("a.pdf", b""))])
    assert "is empty" in empty.text
    cap = opening.app.state.ctx.settings
    cap.max_file_mb = 0  # anything is oversize
    big = send_back(opening, ENGINEER, [("files", ("a.pdf", pdf("a")))])
    assert big.status_code == 400 and "MB limit" in big.text
    cap.max_file_mb = 20
    assert decision_count(sessions) == before and store.objects == {}


def test_a_png_named_pdf_is_stored_as_png(opening, sessions, store):
    start(opening)
    assert send_back(opening, ENGINEER, [("files", ("drawing.pdf", PNG))]).status_code == 303
    (row,) = attached(sessions)
    assert row.content_type == "image/png" and row.original_name == "drawing.png"


def test_send_back_without_files_still_works_and_reason_stays_required(opening, sessions, store):
    start(opening)
    missing = post(opening, ENGINEER, JOB, "decide", {"action": "send_back"})
    assert missing.status_code in (400, 422) or "reason" in missing.text.lower()
    assert decision_count(sessions) == 1  # only the delivery's decision
    assert send_back(opening, ENGINEER).status_code == 303
    assert attached(sessions) == []


def test_download_needs_job_access_every_time(opening, sessions, store):
    start(opening)
    send_back(opening, ENGINEER, [("files", ("a.pdf", pdf("a")))])
    (row,) = attached(sessions)
    url = f"/items/{JOB}/files/{row.id}"
    assert as_user(opening, ENGINEER).get(url).status_code == 200
    assert as_user(opening, MANAGER).get(url).status_code == 200
    # someone who is not a user at all
    denied = as_user(opening, "someone.else@example.com").get(url, follow_redirects=False)
    assert denied.status_code in (401, 403, 404, 303)
    assert denied.content != pdf("a")
    assert as_user(opening, ENGINEER).get(f"/items/NO.SUCH.JOB/files/{row.id}").status_code == 404
    assert as_user(opening, ENGINEER).get(f"/items/{JOB}/files/99999").status_code == 404


def test_viewer_in_another_market_gets_403(opening, sessions, store):
    start(opening)
    send_back(opening, ENGINEER, [("files", ("a.pdf", pdf("a")))])
    (row,) = attached(sessions)
    mine = set(as_user(opening, ENGINEER).get("/api/me").json()["markets"])
    stranger = next(
        u
        for u in (ENGINEER2, ENGINEER3)
        if not mine & set(as_user(opening, u).get("/api/me").json()["markets"])
    )
    r = as_user(opening, stranger).get(f"/items/{JOB}/files/{row.id}")
    assert r.status_code == 403 and r.content != pdf("a")


def test_marking_a_mistake_adds_an_event_and_keeps_the_file(opening, sessions, store):
    start(opening)
    send_back(opening, ENGINEER, [("files", ("a.pdf", pdf("a")))])
    (row,) = attached(sessions)
    r = post(opening, ENGINEER, JOB, f"files/{row.id}/remove", {"reason_text": "wrong sheet"})
    assert r.status_code == 303
    assert len(attached(sessions)) == 1 and len(store.objects) == 1
    page = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
    assert "Marked as a mistake" in page and "wrong sheet" in page
    assert opening.get(f"/items/{JOB}/files/{row.id}").content == pdf("a")


def test_file_rows_are_append_only(opening, sessions, store):
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    start(opening)
    send_back(opening, ENGINEER, [("files", ("a.pdf", pdf("a")))])
    with pytest.raises(DBAPIError):
        with sessions.begin() as s:
            s.execute(text("UPDATE job_files SET original_name = 'x'"))
    with pytest.raises(DBAPIError):
        with sessions.begin() as s:
            s.execute(text("DELETE FROM job_files"))


def test_emailed_label_is_recorded(opening, sessions, store):
    start(opening)
    send_back(opening, ENGINEER, [("files", ("a.pdf", pdf("a")))], emailed="1")
    (row,) = attached(sessions)
    assert row.sent_label == "emailed"
    assert "also emailed to the vendor" in as_user(opening, ENGINEER).get(f"/items/{JOB}").text


def test_hosted_demo_attaches_built_in_samples_and_refuses_uploads(opening, sessions, store):
    start(opening)
    ctx = opening.app.state.ctx
    ctx.settings.auth_mode = "demo"
    try:
        page = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
        assert 'name="sample"' in page and 'type="file"' not in page
        refused = send_back(opening, ENGINEER, [("files", ("a.pdf", pdf("a")))])
        assert refused.status_code == 400 and "does not keep uploaded files" in refused.text
        assert send_back(opening, ENGINEER, sample=["a"]).status_code == 303
        assert deliver(opening, ENGINEER, "Rev B", at="2026-11-24T09:00").status_code == 303
        assert send_back(opening, ENGINEER, sample=["b"]).status_code == 303
        a, b = attached(sessions)
        assert a.original_name == b.original_name == "sample-markup.pdf"
        assert a.sha256 != b.sha256
        assert opening.get(f"/items/{JOB}/files/{a.id}").content == sample_bytes("sample-a-x")
        assert opening.get(f"/items/{JOB}/files/{b.id}").content == sample_bytes("sample-b-x")
        assert store.objects == {}  # nothing arbitrary was persisted
    finally:
        ctx.settings.auth_mode = "none"


def test_local_store_round_trip_and_guards(tmp_path):
    from cadence.files import LocalFileStore, StorageError

    local = LocalFileStore(tmp_path / "files")
    sid = local.put(b"abc")
    assert local.get(sid) == b"abc"
    local.delete(sid)
    with pytest.raises(StorageError):
        local.get(sid)
    for bad in ("../etc/passwd", "x", sid.upper()):
        with pytest.raises(StorageError):
            local.get(bad)


def test_sniffing_and_names():
    assert sniff(pdf("x")) == "pdf" and sniff(PNG) == "png" and sniff(b"\xff\xd8\xff\xe0") == "jpg"
    assert sniff(b"GIF89a") is None and sniff(b"") is None
    assert safe_display_name("../../etc/passwd") == "passwd.pdf"
    assert safe_display_name('a"b\r\n<script>.pdf') == "a_b_script_.pdf"
    assert safe_display_name("C:\\x\\plan.PDF") == "plan.pdf"
    assert safe_display_name("", "png") == "file.png"


def test_unlinked_bytes_helper(sessions):
    assert job_files.linked_storage_ids(sessions, []) == set()
    assert job_files.linked_storage_ids(sessions, ["nope"]) == set()


def test_the_job_page_lists_no_files_section_when_empty(opening, store):
    start(opening)
    page = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
    assert 'id="files-h"' not in page
    assert re.search(r'name="request_id" value="[0-9a-f]{32}"', page)


def test_an_empty_file_input_from_a_browser_is_not_an_error(opening, sessions, store):
    start(opening)
    empty = [("files", ("", b"", "application/octet-stream"))]
    assert send_back(opening, ENGINEER, empty).status_code == 303
    assert attached(sessions) == []


def test_a_0007_database_upgrades_to_markups_and_files_are_append_only(tmp_path):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect, text

    from cadence.store.db import _project_root

    url = f"sqlite:///{tmp_path / 'old.db'}"
    root = _project_root()
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "0007_intake")
    assert "job_files" not in inspect(create_engine(url)).get_table_names()
    command.upgrade(cfg, "0008_markups")
    engine = create_engine(url)
    assert {"job_files", "job_file_removals"} <= set(inspect(engine).get_table_names())
    insert = (
        "INSERT INTO job_files (job_key, objectid, job_id, review_round, direction, original_name,"
        " size_bytes, content_type, sha256, storage_id, uploaded_by, uploaded_at, sent_label)"
        " VALUES ('J', 1, 'J', 1, 'markup', 'a.pdf', 1, 'application/pdf', 'x', 's1', 'u',"
        " '2026-01-01', 'recorded')"
    )
    with engine.begin() as c:
        c.execute(text(insert))
    for sql in ("UPDATE job_files SET sha256 = 'y'", "DELETE FROM job_files"):
        with pytest.raises(Exception, match="append-only"), engine.begin() as c:
            c.execute(text(sql))
    command.downgrade(cfg, "0007_intake")


NOTES = "p.3 move pole to east side; p.7 add guy wire"


def test_send_back_markup_notes_text_only_files_only_both_or_neither(opening, sessions, store):
    from tests.test_intake import records

    start(opening)
    assert send_back(opening, ENGINEER, markup_notes=NOTES).status_code == 303  # text only
    assert attached(sessions) == []
    page = as_user(opening, ENGINEER).get(f"/items/{JOB}")
    assert f"Markup notes:</strong> {NOTES}" in page.text  # Files section, under its round
    assert NOTES in page.text and "Review round 1" in page.text
    pane = as_user(opening, ENGINEER).get(f"/items/{JOB}?pane=1")
    assert pane.status_code == 200 and NOTES in pane.text  # review summary (latest send-back)
    first = records(sessions).decisions[-1]
    assert first.reference == NOTES  # part of the append-only, hashed record

    # Files only, both, neither: each saves; neither is mandatory, the reason still is.
    assert deliver(opening, ENGINEER, "Rev B", at="2026-11-24T09:00").status_code == 303
    assert send_back(opening, ENGINEER, [("files", ("a.pdf", pdf("a")))]).status_code == 303
    assert len(attached(sessions)) == 1
    assert deliver(opening, ENGINEER, "Rev C", at="2026-11-24T09:15").status_code == 303
    both = send_back(opening, ENGINEER, [("files", ("b.pdf", pdf("b")))], markup_notes="p.1 ok")
    assert both.status_code == 303 and len(attached(sessions)) == 2
    assert deliver(opening, ENGINEER, "Rev D", at="2026-11-24T09:30").status_code == 303
    no_reason = post(
        opening, ENGINEER, JOB, "decide", {"action": "send_back", "markup_notes": NOTES}
    )
    assert no_reason.status_code == 400
    assert send_back(opening, ENGINEER).status_code == 303  # neither
    refs = [d.reference for d in records(sessions).decisions if d.action == "send_back"]
    assert refs == [NOTES, None, "p.1 ok", None]
    # History names the notes; the Light Plan export does not carry them.
    history = as_user(opening, ENGINEER).get(f"/items/{JOB}").text
    assert f"Markup notes: {NOTES}" in history
    csv = as_user(opening, ENGINEER).get(f"/items/{JOB}?format=csv")
    assert NOTES not in csv.text
