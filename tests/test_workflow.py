"""Decisions, vendor forecasts, notes, coverage and re-engineering (docs/PLAN.md, Phases 2 to 4)."""

from __future__ import annotations

import csv
import io
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from threading import Barrier
from urllib.parse import quote

import pytest
from sqlalchemy import select, text

from cadence.core.clock import FixedClock
from cadence.core.vocab import DECISION_NOT_IN_EXPORT, EXCEPTION_CODES, EXCEPTION_HELP
from cadence.rules.config import parse_reasons
from cadence.store.importer import import_file
from cadence.store.tables import CoverageChangeRow
from cadence.store.workflow import chain_problems, end_cover, load_decisions
from cadence.workflow.logic import (
    add_business_days,
    allowed_actions,
    decision_hash,
    detect_reengineering,
    verify_chain,
)
from tests.conftest import ADMIN, DAY3, ENGINEER, ENGINEER2, MANAGER, NOW, PERMITTING, as_user
from tests.test_quality_dedupe import rec


def enc(key: str) -> str:
    return quote(key, safe="")


def items(client, uid=MANAGER, qs="court=any"):
    return as_user(client, uid).get(f"/api/queue?{qs}").json()["items"]


def item(client, key, uid=MANAGER):
    found = [i for i in items(client, uid) if i["job_key"] == key]
    if found:
        return found[0]
    every = [i for i in items(client, uid, "court=done")] + items(client, uid, "court=on_hold")
    return next(i for i in every if i["job_key"] == key)


def token(client, uid, key=None):
    c = as_user(client, uid)
    html = c.get(f"/items/{enc(key)}" if key else "/").text
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def post(client, uid, url, data, key=None):
    tok = token(client, uid, key)
    return as_user(client, uid).post(url, data={"csrf": tok, **data}, follow_redirects=False)


def decide(client, uid, key, action, **data):
    return post(client, uid, f"/items/{enc(key)}/decide", {"action": action, **data}, key=key)


def received(client, uid=ENGINEER):
    rows = [
        i
        for i in items(client, uid, "tab=actions")
        if i["status"] == "Engineering Received" and i["permit_status"] != "On Hold"
    ]
    assert rows, "the synthetic data should give this engineer a submission to review"
    return rows[0]


# ---- pure logic ------------------------------------------------------------------------------


def test_add_business_days_skips_weekends():
    fri = date(2026, 11, 20)
    assert add_business_days(fri, 2) == date(2026, 11, 24)  # Mon, Tue
    assert add_business_days(fri, 2, frozenset({date(2026, 11, 23)})) == date(2026, 11, 25)


def test_allowed_actions_follow_the_status():
    assert allowed_actions(rec(status="Engineering Received")) == ["approve", "send_back"]
    assert allowed_actions(rec(status="Engineering Approved", permit="Permit Submitted")) == [
        "reopen"
    ]
    assert allowed_actions(rec(status="Engineering Approved", permit="Permit Rejected")) == [
        "send_back",
        "reopen",
    ]
    for status in ("Engineering in Progress", "Engineering Redline", "Cancelled"):
        assert allowed_actions(rec(status=status)) == []
    assert allowed_actions(rec(status="Engineering Approved", permit="Closed")) == ["reopen"]
    assert allowed_actions(rec(status="Engineering Received", permit="Closed")) == [
        "approve",
        "send_back",
    ]
    assert allowed_actions(rec(status="Engineering Approved", permit="Canceled")) == []


def test_detect_reengineering_when_the_approved_date_is_cleared():
    before = rec(1, status="Engineering Approved", engineering_approved=date(2026, 11, 1))
    after = rec(1, status="Engineering in Progress")
    assert detect_reengineering({1: before}, [after]) == [after]
    assert detect_reengineering(None, [after]) == []
    assert detect_reengineering({1: after}, [after]) == []


def test_reasons_file_is_checked():
    reasons, problems = parse_reasons({"send_back": ["A", "B"], "on_list": ["C"]})
    assert not problems and reasons["send_back"] == ["A", "B"] and reasons["approve"] == []
    _, problems = parse_reasons({"mystery": ["A"]})
    assert problems
    _, problems = parse_reasons({"reopen": "not a list"})
    assert problems
    assert parse_reasons(None) == (
        {
            k: []
            for k in (
                "on_list",
                "approve",
                "send_back",
                "reopen",
                "reassign",
                "flag",
                "needs_manager",
            )
        },
        [],
    )


def test_new_exception_code_is_in_the_vocabulary():
    assert DECISION_NOT_IN_EXPORT in EXCEPTION_CODES and EXCEPTION_HELP[DECISION_NOT_IN_EXPORT]


# ---- decisions -------------------------------------------------------------------------------


def test_approving_moves_the_job_on_at_once(client):
    job = received(client)
    r = decide(client, ENGINEER, job["job_key"], "approve")
    assert r.status_code == 303 and r.headers["location"].startswith(
        f"/items/{enc(job['job_key'])}"
    )
    now = item(client, job["job_key"])
    assert now["status"] == "Engineering Approved" and now["court"] == "permitting"
    assert now["decision_action"] == "approve" and now["decision_sync"] == "pending"
    assert job["job_key"] not in [i["job_key"] for i in items(client, ENGINEER, "tab=actions")]
    html = as_user(client, ENGINEER).get(f"/items/{enc(job['job_key'])}").text
    assert "Approved in LP Flow by Engineer One" in html and "Recorded in LP Flow" in html


def test_sending_back_needs_a_reason_and_sets_a_two_business_day_clock(client, clock):
    job = received(client)
    key = job["job_key"]
    r = decide(client, ENGINEER, key, "send_back")
    assert r.status_code == 400
    r = decide(client, ENGINEER, key, "send_back", reason_code="other")
    assert r.status_code == 400  # Other needs words
    r = decide(client, ENGINEER, key, "send_back", reason_code="Not on the list")
    assert r.status_code == 400
    r = decide(client, ENGINEER, key, "send_back", reason_code="Missing or incomplete drawings")
    assert r.status_code == 303
    now = item(client, key)
    due = add_business_days(clock.today(), 2)
    assert now["court"] == "vendor" and now["status"] == "Engineering Redline"
    assert now["redline_due"] == due.isoformat() and now["is_stale"] is False
    assert now["age_unit"] == "business_days" and now["stale_days"] == 2


def test_a_custom_reason_is_kept_in_the_persons_words(client):
    job = received(client)
    words = "Pole line crosses the rail spur"
    r = decide(
        client, ENGINEER, job["job_key"], "send_back", reason_code="other", reason_text=words
    )
    assert r.status_code == 303
    html = as_user(client, MANAGER).get("/todo").text
    assert words in html  # managers see custom reasons so common ones can join the list


def test_only_the_markets_engineers_and_managers_decide(client):
    job = received(client)  # an MKTA1 job
    r = decide(client, ENGINEER2, job["job_key"], "approve")
    assert r.status_code == 403
    r = decide(client, PERMITTING, job["job_key"], "approve")
    assert r.status_code == 403
    r = decide(client, MANAGER, job["job_key"], "approve")
    assert r.status_code == 303


def test_a_decision_that_does_not_fit_the_state_is_refused(client):
    job = received(client)
    assert decide(client, ENGINEER, job["job_key"], "reopen").status_code == 409
    assert decide(client, ENGINEER, job["job_key"], "delete-everything").status_code == 409


def test_two_people_cannot_decide_the_same_job_twice(client):
    job = received(client)
    key = job["job_key"]
    tok = token(client, ENGINEER, key)
    first = as_user(client, ENGINEER).post(
        f"/items/{enc(key)}/decide",
        data={"csrf": tok, "action": "approve", "seen_decision": ""},
        follow_redirects=False,
    )
    assert first.status_code == 303
    second = as_user(client, MANAGER).post(
        f"/items/{enc(key)}/decide",
        data={"csrf": tok, "action": "approve", "seen_decision": ""},
        follow_redirects=False,
    )
    assert second.status_code in (403, 409)  # stale page: either the token or the state refuses


def test_forms_need_the_page_token(client):
    job = received(client)
    r = as_user(client, ENGINEER).post(
        f"/items/{enc(job['job_key'])}/decide", data={"action": "approve"}, follow_redirects=False
    )
    assert r.status_code == 400
    assert item(client, job["job_key"])["decision_id"] is None


def test_the_decision_log_cannot_be_changed(client, loaded):
    job = received(client)
    decide(client, ENGINEER, job["job_key"], "approve")
    with loaded() as s:
        for sql in ("UPDATE decisions SET action = 'reopen'", "DELETE FROM decisions"):
            with pytest.raises(Exception, match="append-only"):
                s.execute(text(sql))
            s.rollback()
    post(
        client,
        ENGINEER,
        f"/items/{enc(job['job_key'])}/note",
        {"reason_code": "Waiting on a field visit"},
        job["job_key"],
    )
    post(client, MANAGER, "/coverage/add", {"market": "MKTB1", "engineer": ENGINEER})
    with loaded() as s:  # a row trigger only fires when there is a row, so these tables have one
        for table in ("item_notes", "coverage_changes"):
            with pytest.raises(Exception, match="append-only"):
                s.execute(text(f"DELETE FROM {table}"))
            s.rollback()
    assert chain_problems(loaded) == (1, [])


def test_the_hash_chain_shows_tampering(client, loaded):
    a, b = received(client), received(client, ENGINEER2)
    decide(client, ENGINEER, a["job_key"], "approve")
    decide(client, ENGINEER2, b["job_key"], "approve")
    with loaded() as s:
        chain = load_decisions(s)
    assert len(chain) == 2 and not verify_chain(chain)
    assert chain[1].prev_hash == chain[0].row_hash
    forged = chain[0].__class__(**(chain[0].__dict__ | {"decided_by": "someone.else@example.com"}))
    problems = verify_chain([forged, chain[1]])
    assert any("do not match its hash" in p for p in problems)
    assert decision_hash(chain[0].__dict__) == chain[0].row_hash


# ---- Light Plan catching up ------------------------------------------------------------------


def import_day3(days, sessions, changes: dict[int, dict]):
    """Write day 3 as day 2 plus the given changes, then import it."""
    rows = json.loads(days["d2"].read_text(encoding="utf-8"))
    for r in rows:
        if r["objectid"] in changes:
            r.update(changes[r["objectid"]])
    path = days["d3"].parent / DAY3
    path.write_text(json.dumps(rows), encoding="utf-8")
    out = import_file(path, sessions, FixedClock(datetime(2026, 11, 25, 10)))
    assert out.status == "ok", out.message
    return out


def test_an_export_that_shows_the_decision_confirms_it(client, loaded, days):
    job = received(client)
    decide(client, ENGINEER, job["job_key"], "approve")
    import_day3(
        days,
        loaded,
        {job["objectid"]: {"status": "Engineering Approved", "engineering_approved": "11/24/2026"}},
    )
    now = item(client, job["job_key"])
    assert now["decision_sync"] == "confirmed" and now["status"] == "Engineering Approved"
    csv_rows = list(
        csv.reader(io.StringIO(as_user(client, ADMIN).get("/admin/lp-updates.csv").text.lstrip("﻿")))
    )
    assert str(job["objectid"]) not in [r[0] for r in csv_rows[1:]]


def test_an_export_that_disagrees_raises_an_exception(client, loaded, days):
    job = received(client)
    decide(client, ENGINEER, job["job_key"], "approve")
    import_day3(days, loaded, {job["objectid"]: {"status": "Engineering On Hold"}})
    now = item(client, job["job_key"])
    assert now["decision_sync"] == "contradicted" and now["court"] == "on_hold"
    html = as_user(client, MANAGER).get(f"/exceptions?code={DECISION_NOT_IN_EXPORT}").text
    assert job["job_id"] in html
    page = as_user(client, ENGINEER).get(f"/items/{enc(job['job_key'])}").text
    assert "Light Plan shows something other than the decision made here" in page


def test_the_lp_update_file_lists_pending_decisions(client):
    job = received(client)
    decide(
        client, ENGINEER, job["job_key"], "send_back", reason_code="Missing or incomplete drawings"
    )
    r = as_user(client, ADMIN).get("/admin/lp-updates.csv")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(r.text.lstrip("﻿"))))
    row = next(x for x in rows if x["permitname"] == job["job_id"])
    assert row["status"] == "Engineering Redline" and row["internal_redline"] == "11/24/2026"
    assert row["objectid"] == str(job["objectid"])
    assert as_user(client, ENGINEER).get("/admin/lp-updates.csv").status_code == 403


# ---- vendor forecasts ------------------------------------------------------------------------


def vendor_job(client, uid=ENGINEER):
    rows = [i for i in items(client, uid, "tab=waiting") if i["court"] == "vendor"]
    assert rows
    return rows[0]


def test_a_vendor_forecast_decides_when_the_job_is_late(client):
    job = vendor_job(client)
    key = job["job_key"]
    url = f"/items/{enc(key)}/forecast"
    assert post(client, ENGINEER, url, {"forecast_on": "2026-11-20"}, key).status_code == 400
    assert post(client, ENGINEER, url, {"forecast_on": "soon"}, key).status_code == 400
    assert post(client, ENGINEER, url, {"forecast_on": "2026-12-04"}, key).status_code == 303
    now = item(client, key)
    assert now["vendor_forecast"] == "2026-12-04" and now["is_stale"] is False
    html = as_user(client, ENGINEER).get(f"/items/{enc(key)}").text
    assert "The vendor&#39;s date" in html or "The vendor's date" in html


def test_a_forecast_in_the_past_makes_the_job_late(client, loaded):
    from cadence.store.workflow import add_forecast

    job = vendor_job(client)
    eff = item(client, job["job_key"])
    add_forecast(
        loaded,
        job_key=job["job_key"],
        objectid=job["objectid"],
        job_id=job["job_id"],
        for_status=eff["status"],
        for_permit_status=eff["permit_status"],
        forecast_on=date(2026, 11, 23),
        entered_by=ENGINEER,
        entered_at=datetime(
            2026, 11, 20, 9, tzinfo=FixedClock(datetime(2026, 11, 20)).now().tzinfo
        ),
    )
    assert item(client, job["job_key"])["is_stale"] is True


def test_forecasts_only_for_jobs_the_vendor_holds(client):
    job = received(client)
    r = post(
        client,
        ENGINEER,
        f"/items/{enc(job['job_key'])}/forecast",
        {"forecast_on": "2026-12-04"},
        job["job_key"],
    )
    assert r.status_code == 409


# ---- notes -----------------------------------------------------------------------------------


def test_a_note_shows_on_the_list(client):
    job = received(client)
    key = job["job_key"]
    url = f"/items/{enc(key)}/note"
    assert post(client, ENGINEER, url, {}, key).status_code == 400
    assert (
        post(client, ENGINEER, url, {"reason_code": "Waiting on a field visit"}, key).status_code
        == 303
    )
    assert item(client, key)["note"] == "Waiting on a field visit"
    assert "Note: Waiting on a field visit" in as_user(client, ENGINEER).get("/").text
    r = post(client, ENGINEER, url, {"reason_code": "other", "reason_text": "x\x00" * 900}, key)
    assert r.status_code == 303 and len(item(client, key)["note"]) <= 1000


# ---- coverage --------------------------------------------------------------------------------


def test_a_manager_adds_cover_and_the_engineer_sees_the_market(client):
    mktb1 = [i for i in items(client) if i["market"] == "MKTB1"]
    key = mktb1[0]["job_key"]
    assert as_user(client, ENGINEER).get(f"/items/{enc(key)}").status_code == 403
    assert as_user(client, ENGINEER).get("/coverage").status_code == 403
    r = post(client, MANAGER, "/coverage/add", {"market": "MKTB1", "engineer": ENGINEER})
    assert r.status_code == 303
    assert as_user(client, ENGINEER).get(f"/items/{enc(key)}").status_code == 200
    mine = items(client, ENGINEER, "tab=actions")
    covered = [i for i in mine if i["market"] == "MKTB1"]
    assert covered and all(ENGINEER in i["covered_by"] for i in covered)
    assert "You are covering this market" in as_user(client, ENGINEER).get("/").text
    page = as_user(client, MANAGER).get("/coverage").text
    end = re.search(r'href="(/coverage/\d+/end)"', page).group(1)
    preview = as_user(client, MANAGER).get(end)
    assert preview.is_success and "Loses access" in preview.text
    assert as_user(client, ENGINEER).get(f"/items/{enc(key)}").status_code == 200
    token = re.search(r'name="preview_token" value="([^"]+)"', preview.text).group(1)
    assert post(client, MANAGER, end, {"preview_token": token}).status_code == 303
    assert as_user(client, ENGINEER).get(f"/items/{enc(key)}").status_code == 403


def test_concurrent_cover_end_records_one_end(sessions):
    with sessions.begin() as s:
        cover = CoverageChangeRow(
            action="add", market="MKTB1", engineer=ENGINEER, changed_by=MANAGER, changed_at=NOW
        )
        s.add(cover)
        s.flush()
        cover_id = cover.id

    barrier = Barrier(2)

    def end_cover_at_once():
        barrier.wait(timeout=10)
        return end_cover(sessions, cover_id, MANAGER, NOW)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: end_cover_at_once(), range(2)))

    assert results == [True, True]
    with sessions() as s:
        ends = s.scalars(
            select(CoverageChangeRow).where(
                CoverageChangeRow.action == "end", CoverageChangeRow.ends_change_id == cover_id
            )
        ).all()
    assert len(ends) == 1


def test_cover_with_dates_only_counts_on_those_days(client):
    mktb1 = [i for i in items(client) if i["market"] == "MKTB1"][0]["job_key"]
    r = post(
        client,
        MANAGER,
        "/coverage/add",
        {
            "market": "MKTB1",
            "engineer": ENGINEER,
            "starts_on": "2026-12-01",
            "ends_on": "2026-12-05",
        },
    )
    assert r.status_code == 303
    assert as_user(client, ENGINEER).get(f"/items/{enc(mktb1)}").status_code == 403  # not started
    bad = post(
        client,
        MANAGER,
        "/coverage/add",
        {
            "market": "MKTB1",
            "engineer": ENGINEER,
            "starts_on": "2026-12-05",
            "ends_on": "2026-12-01",
        },
    )
    assert bad.status_code == 400
    assert (
        post(client, MANAGER, "/coverage/add", {"market": "NOPE", "engineer": ENGINEER}).status_code
        == 400
    )
    assert (
        post(client, MANAGER, "/coverage/add", {"market": "MKTB1", "engineer": MANAGER}).status_code
        == 400
    )


# ---- re-engineering --------------------------------------------------------------------------


def approved_job(client, uid=ENGINEER):
    rows = [
        i
        for i in items(client, MANAGER)
        if i["status"] == "Engineering Approved"
        and i["market"] == "MKTA1"
        and i["permit_status"] not in ("Closed", "Canceled")
    ]
    assert rows
    return rows[0]


def test_reopening_starts_re_engineering(client):
    job = approved_job(client)
    key = job["job_key"]
    assert decide(client, ENGINEER, key, "reopen").status_code == 400  # needs a reason
    r = decide(client, ENGINEER, key, "reopen", reason_code="Field conditions changed")
    assert r.status_code == 303
    now = item(client, key)
    assert now["status"] == "Engineering in Progress" and now["court"] == "vendor"
    assert now["escalation_open"] is True and now["escalation_stage"] == "with_vendor"
    page = as_user(client, ENGINEER).get("/reengineering").text
    assert job["job_id"].split(".")[0] in page and "With the vendor" in page
    rows = list(
        csv.DictReader(
            io.StringIO(as_user(client, ADMIN).get("/admin/lp-updates.csv").text.lstrip("﻿"))
        )
    )
    row = next(x for x in rows if x["permitname"] == job["job_id"])
    assert row["engineering_approved"] == "" and row["status"] == "Engineering in Progress"


def test_managers_triage_and_close_re_engineering(client):
    job = approved_job(client)
    key = job["job_key"]
    decide(client, ENGINEER, key, "reopen", reason_code="Field conditions changed")
    esc = item(client, key)["escalation_id"]
    r = post(client, ENGINEER, f"/reengineering/{esc}/triage", {"owner": ENGINEER}, key)
    assert r.status_code == 403
    r = post(client, MANAGER, f"/reengineering/{esc}/triage", {"owner": ENGINEER2}, key)
    assert r.status_code == 400  # not on this market
    r = post(
        client,
        MANAGER,
        f"/reengineering/{esc}/triage",
        {"owner": ENGINEER, "note_text": "Take it"},
        key,
    )
    assert r.status_code == 303
    assert post(client, MANAGER, f"/reengineering/{esc}/close", {}, key).status_code == 400
    assert (
        post(
            client, MANAGER, f"/reengineering/{esc}/close", {"note_text": "Not needed"}, key
        ).status_code
        == 303
    )
    now = item(client, key)
    assert now["escalation_stage"] == "closed" and now["escalation_open"] is False
    assert "No open re-engineering" in as_user(client, MANAGER).get("/reengineering").text
    assert (
        job["job_id"].split(".")[1] in as_user(client, MANAGER).get("/reengineering?show=all").text
    )


def test_an_export_that_clears_the_approved_date_raises_re_engineering(client, loaded, days):
    job = approved_job(client)
    out = import_day3(
        days,
        loaded,
        {job["objectid"]: {"status": "Engineering in Progress", "engineering_approved": None}},
    )
    assert out.counts["reengineering"] >= 1
    now = item(client, job["job_key"])
    assert now["escalation_open"] is True and now["escalation_stage"] == "with_vendor"
    page = as_user(client, MANAGER).get(f"/items/{enc(job['job_key'])}").text
    assert "the engineering approved date was cleared" in page


def test_an_export_confirming_a_reopen_does_not_raise_it_twice(client, loaded, days):
    job = approved_job(client)
    decide(client, ENGINEER, job["job_key"], "reopen", reason_code="Field conditions changed")
    out = import_day3(
        days,
        loaded,
        {job["objectid"]: {"status": "Engineering in Progress", "engineering_approved": None}},
    )
    assert out.counts["reengineering"] == 0
    assert item(client, job["job_key"])["decision_sync"] == "confirmed"


# ---- the command line ------------------------------------------------------------------------


def test_cli_verifies_the_chain_and_writes_the_lp_file(client, settings, tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from cadence import cli
    from cadence.settings import get_settings

    job = received(client)
    decide(client, ENGINEER, job["job_key"], "approve")
    for k in ("database_url", "config_dir"):
        monkeypatch.setenv(f"CADENCE_{k.upper()}", str(getattr(settings, k)))
    get_settings.cache_clear()
    try:
        runner = CliRunner()
        r = runner.invoke(cli.app, ["decisions", "verify"])
        assert r.exit_code == 0 and "OK: 1 decision(s)" in r.output
        out = tmp_path / "lp.csv"
        r = runner.invoke(cli.app, ["lp-updates", "--out", str(out)])
        assert r.exit_code == 0 and job["job_id"] in out.read_text(encoding="utf-8")
    finally:
        get_settings.cache_clear()


def test_a_decision_on_a_job_someone_else_just_decided_is_refused(client, loaded, clock):
    from cadence.store.workflow import Conflict, NewDecision, record_decision

    job = received(client)
    decide(client, ENGINEER, job["job_key"], "approve")
    new = NewDecision(
        job_key=job["job_key"],
        objectid=job["objectid"],
        job_id=job["job_id"],
        market=job["market"],
        action="reopen",
        reason_code=None,
        reason_text="x",
        redline_due_on=None,
        based_on_status="Engineering Approved",
        based_on_permit_status=job["permit_status"],
        based_on_import_id=1,
        decided_by=MANAGER,
        decided_at=clock.now(),
    )
    with pytest.raises(Conflict):
        record_decision(loaded, new, seen_decision_id=None)  # the page did not show the approval
    first = item(client, job["job_key"])["decision_id"]
    assert record_decision(loaded, new, seen_decision_id=first) > first
