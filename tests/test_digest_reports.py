import csv
import email
from datetime import date

import pytest
from sqlalchemy import select

from cadence.core.models import Event, User, WorkItem
from cadence.digest.backends import (
    DisabledBackend,
    FileBackend,
    SmtpBackend,
    make_backend,
)
from cadence.digest.builder import build_digest
from cadence.digest.runner import run_digests
from cadence.lessons.capture import capture_candidates
from cadence.reports.reconcile import COLUMNS, build_report
from cadence.rules.config import load_config
from cadence.services import ConfigProvider, DataView, Reader
from cadence.store.tables import DigestRun
from tests.conftest import ENGINEER, ENGINEER2, ENGINEER3, ROOT
from tests.test_quality_dedupe import rec

D = date(2026, 11, 24)


@pytest.fixture
def reader(loaded, clock):
    return Reader(loaded, ConfigProvider(ROOT / "config"), clock)


def run(reader, sessions, clock, backend, **kw):
    cfg = reader.config.get()
    return run_digests(
        sessions,
        reader.view(),
        cfg,
        backend,
        clock,
        digest_date=D,
        base_url="http://testserver",
        max_items=25,
        sender="cadence@example.com",
        **kw,
    )


# ---- digest content ------------------------------------------------------------------


def test_digest_for_a_normal_user(reader, cfg):
    u = cfg.users.get(ENGINEER)
    view = reader.view()
    msg = build_digest(
        u, view, [], digest_date=D, base_url="http://testserver", max_items=25, sender="c@x"
    )
    assert msg.item_count > 0 and f"{msg.item_count} item" in msg.subject
    assert (
        "Engineer One" in msg.html
        and "Oldest first" in msg.html
        and "Data as of 24 Nov 2026" in msg.html
    )
    assert "Review submission" in msg.text and "http://testserver/items/" in msg.html
    assert "Data may be out of date" not in msg.html
    first = next(iter(reader.view().work_items))
    assert first is not None


def test_digest_lists_oldest_first_and_caps_items(reader, cfg):
    u = cfg.users.get(ENGINEER2)
    msg = build_digest(
        u, reader.view(), [], digest_date=D, base_url="http://t", max_items=3, sender="c@x"
    )
    assert msg.html.count("/items/") == 3 and "And " in msg.html and "more" in msg.html
    assert "...and" in msg.text


def test_zero_item_user_gets_a_short_message(reader, cfg):
    quiet = User(id="quiet@example.com", name="Quiet Person", roles=["engineer"])
    msg = build_digest(
        quiet, reader.view(), [], digest_date=D, base_url="http://t", max_items=25, sender="c@x"
    )
    assert msg.item_count == 0 and "nothing waiting" in msg.subject.lower()
    assert "Nothing is waiting on you today" in msg.html and "/items/" not in msg.html


def test_stale_data_adds_a_warning_everywhere(loaded, cfg):
    from datetime import datetime

    from cadence.core.clock import BUSINESS_TZ, FixedClock

    later = Reader(
        loaded,
        ConfigProvider(ROOT / "config"),
        FixedClock(datetime(2026, 11, 28, 9, 0, tzinfo=BUSINESS_TZ)),
    )
    msg = build_digest(
        cfg.users.get(ENGINEER),
        later.view(),
        [],
        digest_date=D,
        base_url="http://t",
        max_items=25,
        sender="c@x",
    )
    assert msg.subject.startswith("[Data may be out of date]")
    assert "Data may be out of date" in msg.html and "WARNING" in msg.text


def test_new_since_last_import_uses_added_and_status_changed(reader, cfg, loaded):
    from cadence.digest.runner import _events_for

    with loaded() as s:
        events = _events_for(s, reader.view().import_id)
    assert any(e.kind == "STATUS_CHANGED" for e in events)
    msg = build_digest(
        cfg.users.get(ENGINEER2),
        reader.view(),
        events,
        digest_date=D,
        base_url="http://t",
        max_items=25,
        sender="c@x",
    )
    view = reader.view()
    mine = {w.objectid for w in view.work_items if ENGINEER2 in w.assignees}
    expected = {
        e.objectid for e in events if e.kind in ("ADDED", "STATUS_CHANGED") and e.objectid in mine
    }
    assert ("New since last import" in msg.html) == bool(expected)
    only_field = [
        Event(
            import_id=1, objectid=next(iter(mine)), job_id="x", kind="FIELD_CHANGED", occurred_on=D
        )
    ]
    msg2 = build_digest(
        cfg.users.get(ENGINEER2),
        view,
        only_field,
        digest_date=D,
        base_url="http://t",
        max_items=25,
        sender="c@x",
    )
    assert "New since last import" not in msg2.html


def test_digest_html_escapes_every_field(cfg):
    evil = WorkItem(
        job_key='A"><script>alert(1)</script>#1',
        job_id="x",
        objectid=1,
        market="MKTA1",
        vendor=None,
        project=None,
        municipality=None,
        status="s",
        permit_status="p",
        permit_number=None,
        court="engineer",
        action="<img src=x onerror=alert(1)>",
        rule_id="R04",
        age_days=3,
        age_is_at_least=False,
        age_basis="none",
        age_from=None,
        is_stale=True,
        stale_days=1,
        assignees=[ENGINEER],
        primary_assignee=ENGINEER,
    )
    view = DataView(1, "f", None, False, work_items=[evil])
    from datetime import datetime

    from cadence.core.clock import BUSINESS_TZ

    view.data_as_of = datetime(2026, 11, 24, 9, tzinfo=BUSINESS_TZ)
    u = User(id=ENGINEER, name="<b>Eve</b>", roles=["engineer"])
    msg = build_digest(u, view, [], digest_date=D, base_url="http://t", max_items=25, sender="c@x")
    assert "<script>" not in msg.html and "<img" not in msg.html and "<b>Eve</b>" not in msg.html
    assert "&lt;script&gt;" in msg.html and "&lt;img" in msg.html and "%3Cscript%3E" in msg.html


# ---- backends ------------------------------------------------------------------------


def test_file_backend_writes_html_and_eml(reader, loaded, clock, tmp_path):
    out = run(reader, loaded, clock, FileBackend(tmp_path / "ob"))
    assert set(out.sent) == {ENGINEER, ENGINEER2, ENGINEER3} and not out.failed
    folder = tmp_path / "ob" / "2026-11-24"
    assert {p.suffix for p in folder.iterdir()} == {".html", ".eml"}
    assert (folder / f"{ENGINEER}.html").exists()  # full address kept, ".com" not eaten
    eml = email.message_from_bytes((folder / f"{ENGINEER}.eml").read_bytes())
    assert eml["To"] == ENGINEER and eml.is_multipart()
    assert {p.get_content_type() for p in eml.walk()} >= {"text/plain", "text/html"}


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("a.b@example.com", "a.b@example.com"),
        ("../../etc/passwd", "_.._etc_passwd"),
        ("..", "recipient"),
        ("..\\evil", "_evil"),
        ("a b/c", "a_b_c"),
    ],
)
def test_file_names_are_sanitized(raw, expected, tmp_path):
    from cadence.digest.backends import _safe

    assert _safe(raw) == expected
    assert "/" not in _safe(raw) and not _safe(raw).startswith(".")


def test_idempotent_second_run_does_nothing_unless_forced(reader, loaded, clock, tmp_path):
    be = FileBackend(tmp_path / "ob")
    first = run(reader, loaded, clock, be)
    second = run(reader, loaded, clock, be)
    assert len(first.sent) == 3 and second.sent == [] and len(second.skipped) == 3
    forced = run(reader, loaded, clock, be, force=True)
    assert len(forced.sent) == 3
    with loaded() as s:
        assert len(s.scalars(select(DigestRun)).all()) == 3  # still one row per recipient per day


def test_preview_writes_files_and_records_nothing(reader, loaded, clock, tmp_path):
    out = run(reader, loaded, clock, DisabledBackend(), preview=True, outbox_dir=tmp_path / "pv")
    assert len(out.sent) == 3 and (tmp_path / "pv" / "2026-11-24").exists()
    with loaded() as s:
        assert s.scalars(select(DigestRun)).all() == []
    again = run(reader, loaded, clock, DisabledBackend(), preview=True, outbox_dir=tmp_path / "pv")
    assert len(again.sent) == 3  # previews can be repeated


def test_recipients_differing_only_by_domain_do_not_overwrite_each_other(tmp_path):
    from cadence.digest.builder import DigestMessage

    be = FileBackend(tmp_path)
    for dom in ("com", "org"):
        be.send(DigestMessage(f"a@example.{dom}", "A", "s", f"<p>{dom}</p>", dom, D, 0))
    assert (tmp_path / "2026-11-24" / "a@example.com.html").read_text() == "<p>com</p>"
    assert (tmp_path / "2026-11-24" / "a@example.org.html").read_text() == "<p>org</p>"


def test_single_user(reader, loaded, clock, tmp_path):
    out = run(reader, loaded, clock, FileBackend(tmp_path / "ob"), only_user=ENGINEER)
    assert out.sent == [ENGINEER]


def test_disabled_backend_logs_only(reader, loaded, clock, tmp_path):
    out = run(reader, loaded, clock, DisabledBackend())
    assert len(out.skipped) == 3 and not out.sent and not list(tmp_path.glob("**/*.eml"))
    with loaded() as session:
        assert not session.scalars(select(DigestRun)).all()


def test_failed_send_is_not_recorded_so_it_can_retry(reader, loaded, clock):
    class Broken:
        def send(self, m):
            from cadence.digest.backends import SendResult

            return SendResult(False, "smtp", "boom")

    out = run(reader, loaded, clock, Broken())
    assert len(out.failed) == 3 and not out.sent
    with loaded() as s:
        assert s.scalars(select(DigestRun)).all() == []


def test_smtp_is_off_unless_configured(settings):
    assert isinstance(make_backend(settings), FileBackend)
    assert isinstance(
        make_backend(settings.model_copy(update={"email_backend": "disabled"})), DisabledBackend
    )
    with pytest.raises(ValueError, match="SMTP_HOST"):
        make_backend(settings.model_copy(update={"email_backend": "smtp"}))
    assert isinstance(
        make_backend(
            settings.model_copy(update={"email_backend": "smtp", "smtp_host": "relay.example"})
        ),
        SmtpBackend,
    )


def test_smtp_send_uses_starttls_and_login(monkeypatch, reader, cfg):
    calls = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            calls.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self):
            calls.append(("starttls",))

        def login(self, u, p):
            calls.append(("login", u))

        def send_message(self, m):
            calls.append(("send", m["To"]))

    monkeypatch.setattr("cadence.digest.backends.smtplib.SMTP", FakeSMTP)
    msg = build_digest(
        cfg.users.get(ENGINEER),
        reader.view(),
        [],
        digest_date=D,
        base_url="http://t",
        max_items=5,
        sender="c@x",
    )
    res = SmtpBackend("relay", 587, "u", "p", True).send(msg)
    assert res.ok and [c[0] for c in calls] == ["connect", "starttls", "login", "send"]

    def refuse(*a, **k):
        raise OSError("down")

    monkeypatch.setattr("cadence.digest.backends.smtplib.SMTP", refuse)
    assert not SmtpBackend("relay", 587, "", "", False).send(msg).ok


def test_digest_makes_no_network_calls_by_default(monkeypatch, reader, loaded, clock, tmp_path):
    import socket

    def no(*a, **k):
        raise AssertionError("network used")

    monkeypatch.setattr(socket, "create_connection", no)
    run(reader, loaded, clock, FileBackend(tmp_path / "ob"))


# ---- reconcile -----------------------------------------------------------------------


def test_reconcile_totals_add_up_and_every_record_is_in_one_court(reader):
    view = reader.view()
    rep = build_report(view, reader.config.get().markets, date(2026, 11, 24))
    assert rep.problems == []
    courts = {k: c for s, k, c in rep.rows if s == "court"}
    assert sum(courts.values()) == len(view.items) == rep.get("totals", "kept_items")
    assert rep.get("totals", "records") == view.record_count
    assert rep.get("totals", "rows_not_imported") == view.row_count - view.record_count >= 1
    assert sum(c for s, k, c in rep.rows if s == "rule") == len(view.items)
    assert sum(c for s, k, c in rep.rows if s == "action") == len(view.items)
    assert sum(c for s, k, c in rep.rows if s == "market") == len(view.items)
    assert rep.get("totals", "excluded") == courts["excluded"]


def test_reconcile_daily_report_buckets_are_split_by_region(reader):
    rep = build_report(reader.view(), reader.config.get().markets, date(2026, 11, 24))
    names = {k for s, k, c in rep.rows if s == "daily_report"}
    assert any(n.startswith("East / ") for n in names) and any(
        n.startswith("West / ") for n in names
    )
    assert any(n.startswith("Unmapped / ") for n in names)  # MKTZZ
    assert rep.get("daily_report", "East / permit_rejected") > 0


def test_reconcile_csv_has_a_stable_column_order(reader, tmp_path):
    rep = build_report(reader.view(), reader.config.get().markets, date(2026, 11, 24))
    p = tmp_path / "r.csv"
    rep.write_csv(p)
    rows = list(csv.reader(p.open()))
    assert tuple(rows[0]) == COLUMNS == ("section", "key", "count")
    assert len(rows) == len(rep.rows) + 1
    rep.write_csv(tmp_path / "r2.csv")
    assert p.read_text() == (tmp_path / "r2.csv").read_text()  # deterministic


def test_reconcile_text_output(reader):
    text = build_report(reader.view(), reader.config.get().markets, date(2026, 11, 24)).as_text()
    assert "totals" in text and "Totals reconcile" in text


# ---- lessons capture -----------------------------------------------------------------


def test_lesson_candidate_when_entering_rejected():
    prev = {1: rec(1, permit="Permit Submitted")}
    cur = [rec(1, permit="Permit Rejected", engineering_notes="a")]
    assert [c.reason for c in capture_candidates(prev, cur)] == ["entered_rejected"]


def test_no_duplicate_when_nothing_changed():
    prev = {1: rec(1, permit="Permit Rejected", engineering_notes="a")}
    cur = [rec(1, permit="Permit Rejected", engineering_notes="a")]
    assert capture_candidates(prev, cur) == []


def test_new_candidate_when_notes_or_redline_change_while_rejected():
    prev = {1: rec(1, permit="Permit Rejected", engineering_notes="a")}
    assert [
        c.reason
        for c in capture_candidates(prev, [rec(1, permit="Permit Rejected", engineering_notes="b")])
    ] == ["notes_changed"]
    assert [
        c.reason
        for c in capture_candidates(
            prev, [rec(1, permit="Permit Rejected", engineering_notes="a", redline_summary="r")]
        )
    ] == ["notes_changed"]


def test_baseline_import_captures_existing_rejections_and_new_rows():
    cur = [rec(1, permit="Permit Rejected"), rec(2, permit="Permit Submitted")]
    assert [c.reason for c in capture_candidates(None, cur)] == ["baseline"]
    assert [c.reason for c in capture_candidates({}, [rec(3, permit="Permit Rejected")])] == [
        "entered_rejected"
    ]


def test_importer_records_candidates_and_does_not_repeat_them(sessions, clock, days):
    from cadence.store.importer import import_file
    from cadence.store.tables import LessonCandidate

    import_file(days["d1"], sessions, clock)
    with sessions() as s:
        n1 = len(s.scalars(select(LessonCandidate)).all())
    assert n1 > 0
    import_file(days["d2"], sessions, clock)
    with sessions() as s:
        rows = s.scalars(select(LessonCandidate)).all()
    seen = [(r.objectid, r.notes_text, r.redline_text) for r in rows]
    assert len(seen) == len(set(seen)) and len(rows) >= n1
    assert all(r.captured_on in (date(2026, 11, 23), date(2026, 11, 24)) for r in rows)


def test_lessons_can_be_switched_off(sessions, clock, days):
    from cadence.store.importer import import_file
    from cadence.store.tables import LessonCandidate

    import_file(days["d1"], sessions, clock, capture_lessons=False)
    with sessions() as s:
        assert s.scalars(select(LessonCandidate)).all() == []


def test_config_provider_reloads_when_files_change(tmp_path):
    import shutil
    import time

    d = tmp_path / "c"
    shutil.copytree(ROOT / "config", d)
    p = ConfigProvider(d)
    first = p.get()
    assert p.get() is first  # cached
    time.sleep(0.01)
    (d / "lesson_tags.yaml").write_text("tags: [Only one]\n")
    assert p.get().lesson_tags == ["Only one"]
    assert load_config(d).lesson_tags == ["Only one"]
