"""Initial-import release rehearsal using a persistent synthetic test database."""

import csv
import io
import re
from datetime import date, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from cadence.core.clock import BUSINESS_TZ
from cadence.core.models import User
from cadence.digest.builder import build_digest
from cadence.digest.runner import completed_period, recap_window
from cadence.ingest.base import SOURCE_COLUMNS
from cadence.store.workflow import chain_problems, load_records
from cadence.web.app import StartupError, create_app
from tests.conftest import ENGINEER, ENGINEER2, ENGINEER3, MANAGER, PERMITTING, as_user
from tests.test_construction import as_builts, construct
from tests.test_initial_workflow import JOB, OTHER, record, row, upload
from tests.test_intake import deliver, in_progress, outside
from tests.test_markups import pdf, send_back
from tests.test_markups import post as file_post
from tests.test_priority import board_cards, engineer_jobs, set_flag
from tests.test_web import csrf_of

OPENING = "opening-11-23-2026_09_00_00.json"
THIRD = "MKTA1.A01.001.0003.A"


@pytest.fixture
def opening(settings, sessions, clock):
    config = settings.model_copy(update={"import_mode": "initial"})
    with TestClient(create_app(config, clock)) as client:
        yield client


def post(client, actor, page, path, **data):
    as_user(client, actor)
    token = csrf_of(client.get(page).text)
    return client.post(path, data={"csrf": token, **data}, follow_redirects=False)


def test_recap_uses_recording_time_and_keeps_actual_arrival(opening, clock):
    assert upload(opening, OPENING, [in_progress()]).is_success
    assert deliver(opening, ENGINEER, at="2026-11-20T17:30").status_code == 303
    assert record(opening, ENGINEER, "approve").status_code == 303
    ctx = opening.app.state.ctx
    span = recap_window(date(2026, 11, 24), 16)
    actor = ctx.cfg.users.get(ENGINEER)
    digest = build_digest(
        actor,
        ctx.view(),
        [],
        digest_date=span[1].date(),
        base_url="http://testserver",
        max_items=25,
        sender="sample@example.com",
        window=span,
    )
    assert "Drawings received" in digest.text and "Approved" in digest.text
    assert "20 Nov 2026, 5:30 PM" in digest.text and "24 Nov 2026, 10:00 AM" in digest.text
    assert "Nothing is waiting" in digest.text
    next_span = recap_window(date(2026, 11, 25), 16)
    from cadence.digest.builder import recap_activity

    assert not recap_activity(actor, ctx.view(), next_span)
    start, end = recap_window(date(2026, 3, 9), 16)
    assert start.hour == end.hour == 16 and start.utcoffset() != end.utcoffset()
    assert completed_period(datetime(2026, 3, 9, 15, 59, tzinfo=BUSINESS_TZ), 16) == start.date()
    assert completed_period(end, 16) == end.date()


def test_manager_links_ambiguous_delivery_to_exact_object_and_creates_new_job(opening, sessions):
    assert upload(opening, OPENING, [in_progress(), in_progress(JOB, 2)]).is_success
    params = dict(
        job_id=JOB,
        reference="Rev A",
        vendor="Vendor A",
        received_at="2026-11-20T15:30",
        request_id=uuid4().hex,
    )
    assert post(opening, ENGINEER, "/intake", "/intake/unmatched", **params).status_code == 303
    as_user(opening, MANAGER)
    scoped = opening.get("/manager", params={"market": "MKTA1"})
    todo = opening.get("/todo", params={"market": "MKTA1", "section": "intake_unmatched"})
    assert re.search(r'On your to-do</span><span class="attn-n">1</span>', scoped.text)
    assert "1 thing</strong> needs a manager" in todo.text and "Rev A" in todo.text
    other_market = opening.get("/manager", params={"market": "MKTC1"})
    assert re.search(r'On your to-do</span><span class="attn-n">0</span>', other_market.text)
    case_id = None
    with sessions() as s:
        case_id = load_records(s).intake_cases[0].id
    case_page = f"/intake/cases/{case_id}"
    kwargs = dict(
        action="match",
        version=0,
        request_id=uuid4().hex,
        reason="Confirmed second print",
        job=f"{JOB}#2",
    )
    assert post(opening, MANAGER, case_page, case_page, **kwargs).status_code == 303
    assert post(opening, MANAGER, case_page, case_page, **kwargs).status_code == 303
    assert (
        post(
            opening, MANAGER, case_page, case_page, **(kwargs | {"request_id": uuid4().hex})
        ).status_code
        == 409
    )
    projected = opening.app.state.ctx.view()
    assert projected.by_key[f"{JOB}#1"].status == "Engineering in Progress"
    assert projected.by_key[f"{JOB}#2"].status == "Engineering Received"
    assert projected.effective[f"{JOB}#2"].engineering_received == date(2026, 11, 20)
    assert len(projected.records.deliveries) == 1
    assert (
        post(
            opening,
            ENGINEER,
            "/intake",
            "/intake/unmatched",
            **(params | {"job_id": OTHER, "request_id": uuid4().hex}),
        ).status_code
        == 303
    )
    case_id = opening.app.state.ctx.view().records.intake_cases[-1].id
    page = f"/intake/cases/{case_id}"
    assert (
        post(
            opening,
            MANAGER,
            page,
            page,
            action="create",
            version=0,
            request_id=uuid4().hex,
            reason="Verified new synthetic job",
            job_id=OTHER,
            objectid=3,
        ).status_code
        == 303
    )
    opening.app.state.ctx.reader.invalidate()
    assert opening.app.state.ctx.view().by_key[OTHER].status == "Engineering Received"
    assert (
        upload(opening, "next-11-24-2026_09_00_00.json", [in_progress(THIRD, 4)]).status_code == 409
    )


def transfer_preview(client, keys, target):
    page = post(
        client,
        MANAGER,
        "/board/transfer",
        "/board/transfer/preview",
        keys="\n".join(keys),
        to=target,
        back="/board?engineer=all",
    )
    assert page.is_success, page.text
    return re.search(r'name="token" value="([^"]+)"', page.text).group(1)


def test_batch_transfer_stale_is_all_or_nothing_and_reversal_preserves_dates(opening):
    assert upload(opening, OPENING, [row(JOB, 1), row(OTHER, 2), row(THIRD, 3)]).is_success
    c = opening.app.state.ctx
    deadlines = {w.job_key: w.due_on for w in c.view().work_items}
    stale = transfer_preview(opening, [JOB, OTHER, THIRD], ENGINEER2)
    assert record(opening, ENGINEER, "approve", key=THIRD).status_code == 303
    assert (
        post(
            opening,
            MANAGER,
            "/board/transfer",
            "/board/transfer",
            token=stale,
            reason="Cover workload",
        ).status_code
        == 409
    )
    assert not c.view().records.assignments
    token = transfer_preview(opening, [JOB, OTHER], ENGINEER2)
    result = post(
        opening, MANAGER, "/board/transfer", "/board/transfer", token=token, reason="Cover workload"
    )
    assert result.status_code == 303
    location = result.headers["location"]
    assert (
        post(
            opening,
            MANAGER,
            "/board/transfer",
            "/board/transfer",
            token=token,
            reason="Cover workload",
        ).headers["location"]
        == location
    )
    assert all(
        c.view().by_key[k].assignees == [ENGINEER2] and c.view().by_key[k].due_on == deadlines[k]
        for k in (JOB, OTHER)
    )
    reversal = post(opening, MANAGER, location, location + "/reverse")
    assert reversal.is_success
    reverse = re.search(r'name="token" value="([^"]+)"', reversal.text).group(1)
    assert (
        post(
            opening, MANAGER, location, "/board/transfer", token=reverse, reason="Coverage ended"
        ).status_code
        == 303
    )
    assert all(c.view().by_key[k].assignees[0] == ENGINEER for k in (JOB, OTHER))


def test_roster_removal_previews_projected_jobs_and_rejects_a_stale_confirmation(opening):
    assert upload(opening, OPENING, [row(JOB, 1), row(OTHER, 2)]).is_success
    page = f"/markets/MKTA1/removal?role=engineer&person={ENGINEER}"
    path = "/markets/MKTA1/people"
    view = opening.app.state.ctx.view
    assert as_user(opening, ENGINEER).get(page).status_code == 403

    def preview(count):
        response = as_user(opening, MANAGER).get(page)
        assert response.is_success, response.text
        assert f"{count} open job{'s' if count != 1 else ''} affected" in response.text
        assert "Unassigned" in response.text
        return re.search(r'name="preview_token" value="([^"]+)"', response.text).group(1)

    def confirm(token):
        return post(
            opening,
            MANAGER,
            "/markets",
            path,
            action="unlink",
            role="engineer",
            person=ENGINEER,
            preview_token=token,
        )

    stale = preview(2)
    assert view().by_key[JOB].assignees == [ENGINEER]
    assert not view().records.market_changes
    token = transfer_preview(opening, [OTHER], ENGINEER2)
    assert (
        post(
            opening,
            MANAGER,
            "/board/transfer",
            "/board/transfer",
            token=token,
            reason="Balance workload",
        ).status_code
        == 303
    )
    assert confirm(stale).status_code == 409
    assert not view().records.market_changes
    assert confirm(preview(2)).status_code == 303
    assert view().by_key[JOB].assignees == []
    assert view().by_key[OTHER].assignees == [ENGINEER2]


def test_nine_job_capacity_rebalances_without_changing_deadlines_or_counting_cover(opening, clock):
    rows = [row(f"MKTA1.A01.001.{n:04}.A", n) for n in range(1, 8)]
    rows += [row(f"MKTB1.B01.001.{n:04}.A", n, market="MKTB1") for n in (8, 9)]
    assert upload(opening, OPENING, rows).is_success
    c = opening.app.state.ctx
    deadlines = {w.job_key: w.due_on for w in c.view().work_items}

    def counts():
        cards = board_cards(opening)
        return len(cards[ENGINEER]), len(cards[ENGINEER2]), sum(map(len, cards.values()))

    assert counts() == (7, 2, 9)
    preview = post(
        opening,
        MANAGER,
        "/board/transfer",
        "/board/transfer/preview",
        selected=[JOB, OTHER, THIRD],
        to=ENGINEER2,
        back="/board?engineer=all",
    )
    assert preview.is_success
    assert re.search(
        r'Engineer One</th><td[^>]+data-reviews-before="7"[^>]*>7</td>'
        r'<td[^>]+data-reviews-after="4"',
        preview.text,
    )
    token = re.search(r'name="token" value="([^\"]+)"', preview.text).group(1)
    assert (
        post(
            opening,
            MANAGER,
            "/board/transfer",
            "/board/transfer",
            token=token,
            reason="Absence coverage",
        ).status_code
        == 303
    )
    assert counts() == (4, 5, 9)
    assert (
        post(
            opening,
            MANAGER,
            "/markets",
            "/coverage/add",
            market="MKTA1",
            engineer=ENGINEER3,
            starts_on="2026-11-24",
            ends_on="2026-11-24",
        ).status_code
        == 303
    )
    covered = "MKTA1.A01.001.0004.A"
    assert as_user(opening, ENGINEER3).get(f"/items/{covered}").is_success
    assert counts() == (4, 5, 9)
    clock._now += timedelta(days=1)
    assert as_user(opening, ENGINEER3).get(f"/items/{covered}").status_code == 403
    assert as_user(opening, ENGINEER2).get(f"/items/{JOB}").is_success
    assert counts() == (4, 5, 9)
    assert {w.job_key: w.due_on for w in c.view().work_items} == deadlines


def test_matching_revision_closes_its_followup_and_preserves_missed_promise(opening, sessions):
    assert upload(opening, OPENING, [in_progress()]).is_success
    page = f"/follow-ups?job={JOB}"
    for kind, outcome in (("return", "Return revised print"), ("field", "Verify crossing")):
        reply = post(
            opening,
            MANAGER,
            page,
            "/follow-ups",
            job_key=JOB,
            action="create",
            kind=kind,
            owner=ENGINEER,
            party="Vendor A",
            outcome=outcome,
            revision="Rev B",
            next_check="2026-11-24",
            promise="2026-11-23",
            request_id=uuid4().hex,
        )
        assert reply.status_code == 303
    from cadence.workflow.management import latest_events

    with sessions() as session:
        chasing = next(
            e
            for e in latest_events(load_records(session), "followup").values()
            if e.context["kind"] == "return"
        )
    assert (
        post(
            opening,
            MANAGER,
            page,
            "/follow-ups",
            job_key=JOB,
            action="promise",
            subject=chasing.subject,
            version=chasing.id,
            promise="2026-11-25",
            note="Vendor offered Wednesday for the same revision",
            request_id=uuid4().hex,
        ).status_code
        == 303
    )
    assert deliver(opening, ENGINEER, reference="Rev B").status_code == 303
    with sessions() as session:
        state = {
            e.context["kind"]: e for e in latest_events(load_records(session), "followup").values()
        }
    assert state["field"].context["state"] == "open"
    assert state["return"].context["state"] == "closed"
    assert state["return"].context["misses"] == ["2026-11-23"]
    assert state["return"].context["promise"] == "2026-11-25"
    assert as_user(opening, ENGINEER).get(f"/follow-ups/{chasing.subject}").is_success
    as_user(opening, PERMITTING)
    assert opening.get(f"/items/{JOB}").is_success
    assert opening.get(f"/follow-ups/{chasing.subject}").status_code == 403
    assert "Verify crossing" not in opening.get(f"/reconciliation?job={JOB}").text


def test_changes_report_stale_confirmation_and_safe_compensation(opening, sessions):
    assert upload(opening, OPENING, [row(JOB, 1), row(OTHER, 2)]).is_success
    assert record(opening, ENGINEER, "approve").status_code == 303
    page = f"/reconciliation?job={JOB}"
    as_user(opening, MANAGER)
    response = opening.get(page)
    first = re.search(r'name="selections" value="([^"]+)"', response.text).group(1)
    assert "Awaiting manual entry" in response.text
    workbook = load_workbook(io.BytesIO(opening.get(page + "&format=xlsx").content))
    assert "Engineering Approved" in str(list(workbook["Changed fields"].values))
    confirm = dict(action="confirm", selections=first, request_id=uuid4().hex)
    assert (
        post(opening, MANAGER, page, "/reconciliation/verification", **confirm).status_code == 303
    )
    assert "Reported applied" in opening.get(page).text
    assert outside(opening, ENGINEER, "submit_permit").status_code == 303
    assert (
        post(
            opening,
            MANAGER,
            page,
            "/reconciliation/verification",
            **(confirm | {"request_id": uuid4().hex}),
        ).status_code
        == 409
    )
    assert "Awaiting manual entry" in opening.get(page).text
    assert record(opening, ENGINEER, "approve", key=OTHER).status_code == 303
    ctx = opening.app.state.ctx
    decision = ctx.view().by_key[OTHER].decision_id
    assert (
        post(
            opening,
            MANAGER,
            f"/reconciliation?job={OTHER}",
            "/reconciliation/correction",
            job_key=OTHER,
            decision_id=decision,
            reason="Recorded against a different print",
            request_id=uuid4().hex,
        ).status_code
        == 303
    )
    assert ctx.view().by_key[OTHER].status == "Engineering Received"
    assert len(ctx.view().decisions[OTHER]) == 1
    assert chain_problems(sessions)[1] == []


def test_private_identity_seam_requires_known_identity_and_uses_local_roles(
    settings, sessions, clock
):
    config = settings.model_copy(update={"auth_mode": "sso"})
    with pytest.raises(StartupError, match="requires a company identity provider"):
        create_app(config, clock)

    class TestProvider:
        def current_user(self, request):
            uid = request.headers.get("example-verified-identity")
            return User(id=uid, name="Synthetic actor", roles=["admin"]) if uid else None

    with TestClient(create_app(config, clock, auth_provider=TestProvider())) as client:
        assert client.get("/login").status_code == 401
        assert client.post("/login", data={"user_id": MANAGER}).status_code == 403
        assert (
            client.get(
                "/api/queue", headers={"example-verified-identity": "unknown@example.com"}
            ).status_code
            == 401
        )
        assert client.get("/api/queue", headers={"example-verified-identity": ENGINEER}).is_success
        assert (
            client.get("/board", headers={"example-verified-identity": ENGINEER}).status_code == 403
        )
        assert client.get("/board", headers={"example-verified-identity": MANAGER}).is_success


def test_weekly_counts_reviewers_separately_and_matches_workbook(opening):
    assert upload(opening, OPENING, [in_progress()]).is_success
    assert deliver(opening, ENGINEER).status_code == 303
    assert (
        record(opening, ENGINEER, "send_back", reason="Update the crossing detail").status_code
        == 303
    )
    token = transfer_preview(opening, [JOB], ENGINEER2)
    assert (
        post(
            opening,
            MANAGER,
            "/board/transfer",
            "/board/transfer",
            token=token,
            reason="Reassigned the revision",
        ).status_code
        == 303
    )
    assert deliver(opening, ENGINEER2, reference="Rev B").status_code == 303
    assert record(opening, ENGINEER2, "approve").status_code == 303
    as_user(opening, MANAGER)
    api = opening.get("/api/manager/weekly").json()
    assert api["totals"]["reviews"] == 2 and api["totals"]["jobs_reviewed"] == 1
    assert api["totals"]["entries"] == 2 and api["totals"]["exits"] == 2
    assert {r[3] for r in api["reviews"]} == {"Engineer One", "Engineer Two"}
    wb = load_workbook(io.BytesIO(opening.get("/performance/weekly?format=xlsx").content))
    assert len(list(wb["Reviews"].values)) == 3
    assert opening.get("/performance/weekly").is_success


def test_weekly_cutover_is_the_opening_backlog_and_transfer_exits_credit_prior_owner(opening):
    assert upload(opening, OPENING, [row(JOB, 1)]).is_success
    before = opening.get(
        "/api/manager/weekly", params={"start": "2026-11-22", "end": "2026-11-24"}
    ).json()
    assert tuple(before["totals"][key] for key in ("opening", "entries", "exits", "closing")) == (
        1,
        0,
        0,
        1,
    )
    assert before["pre_cutover"] and not before["detail_counts"]["manual_entry"]
    token = transfer_preview(opening, [JOB], ENGINEER2)
    assert (
        post(
            opening,
            MANAGER,
            "/board/transfer",
            "/board/transfer",
            token=token,
            reason="Cover the review queue",
        ).status_code
        == 303
    )
    filtered = opening.get(
        "/api/manager/weekly", params={"engineer": ENGINEER, "metric": "movement"}
    ).json()
    assert filtered["detail"][0][3:] == ["Engineer One", None, None, "Exited"]
    assert filtered["totals"]["exits"] == 1
    assert opening.get("/api/manager/weekly").json()["totals"]["exits"] == 0
    assert record(opening, ENGINEER2, "approve").status_code == 303
    as_user(opening, MANAGER)
    changes = opening.get("/api/manager/weekly?metric=manual_entry").json()
    assert changes["keys"] == [JOB]
    assert changes["detail"][0][2] == "Awaiting manual entry"


def test_same_job_lifecycle_keeps_files_and_reports_after_restart(opening, sessions, clock):
    older = row(OTHER, 2, engineering_received="2026-11-18")
    assert upload(opening, OPENING, [in_progress(), older]).is_success
    assert deliver(opening, ENGINEER, "Rev A").status_code == 303
    ctx = opening.app.state.ctx
    first = ctx.view().by_key[JOB]
    assert first.assignees[0] == ENGINEER and first.due_on == date(2026, 11, 26)
    assert set_flag(opening, MANAGER, JOB, reason="Synthetic priority").status_code == 303
    assert engineer_jobs(opening)[0]["job_key"] == JOB
    assert board_cards(opening)[ENGINEER][0] == JOB

    markups = [("files", (f"markup-{n}.pdf", pdf(str(n)))) for n in (1, 2)]
    assert send_back(opening, ENGINEER, markups).status_code == 303
    waiting = ctx.view().by_key[JOB]
    assert waiting.court == "vendor" and waiting.due_on
    revision = file_post(
        opening,
        ENGINEER,
        JOB,
        "delivery",
        dict(
            action="submit_drawings",
            vendor="Vendor A",
            reference="Rev B",
            received_at="2026-11-24T09:00",
        ),
        [("files", ("revision-b.pdf", pdf("Rev B")))],
    )
    assert revision.status_code == 303 and record(opening, ENGINEER, "approve").status_code == 303
    as_user(opening, MANAGER)
    two = opening.get("/api/manager/weekly").json()["totals"]
    assert (two["reviews"], two["approved"], two["returned"], two["jobs_reviewed"]) == (2, 1, 1, 1)

    assert outside(opening, ENGINEER, "submit_permit", "PILOT-FILING").status_code == 303
    assert (
        outside(
            opening, ENGINEER, "reject_permit", "PILOT-COMMENT", reason_text="Confirm bore depth"
        ).status_code
        == 303
    )
    assert (
        record(opening, ENGINEER, "send_back", reason="Show the revised depth").status_code == 303
    )
    assert deliver(opening, ENGINEER, "Rev C", at="2026-11-24T09:30").status_code == 303
    assert record(opening, ENGINEER, "approve").status_code == 303
    for action in ("submit_permit", "approve_permit", "issue_permit"):
        assert outside(opening, ENGINEER, action, "PILOT-ISSUING").status_code == 303
    assert construct(opening, ENGINEER, "field_change", revision="Rev D").status_code == 303
    assert construct(opening, ENGINEER, "review", routing="resume").status_code == 303
    clock._now += timedelta(hours=1)
    assert as_builts(opening, ENGINEER, at="2026-11-24T10:30").status_code == 303
    assert construct(opening, ENGINEER, "closeout").status_code == 303
    before_restart = ctx.view()

    with TestClient(create_app(ctx.settings, clock)) as second:
        assert second.app.state.ctx.view().by_key[JOB] == before_restart.by_key[JOB]
        assert second.app.state.ctx.view().construction[JOB].state == "closed"
        response = as_user(second, ENGINEER).get(f"/items/{JOB}")
        assert "Review round 1, revision Rev A" in response.text
        assert "Rev B" in response.text and "Rev D" in response.text
        files = re.findall(rf'href="(/items/{re.escape(JOB)}/files/\d+)"', response.text)
        assert {second.get(path).content for path in files} == {pdf("1"), pdf("2"), pdf("Rev B")}
        as_user(second, MANAGER)
        repeat = second.get("/api/manager/weekly?metric=repeat_returns").json()
        assert repeat["detail_counts"]["repeat_returns"] == 1 and repeat["keys"] == [JOB]
        report = f"/reconciliation?job={JOB}"
        response = second.get(report + "&format=csv")
        exported = csv.DictReader(io.StringIO(response.content.decode("utf-8-sig")))
        assert tuple(exported.fieldnames) == SOURCE_COLUMNS
        assert next(exported)["permitstatus"] == "Permit Issued"
        workbook = load_workbook(io.BytesIO(second.get(report + "&format=xlsx").content))
        assert "Activity" in workbook.sheetnames
        digest = build_digest(
            ctx.cfg.users.get(ENGINEER),
            before_restart,
            [],
            digest_date=clock.today(),
            base_url="http://testserver",
            max_items=25,
            sender="sample@example.com",
            window=recap_window(clock.today(), 16),
        )
        assert JOB in digest.text and "Rev C" in digest.text
    assert chain_problems(sessions)[1] == []


def test_confirmation_becomes_superseded_and_audit_workbook_lists_every_event(opening, sessions):
    assert upload(opening, OPENING, [row(JOB, 1), row(OTHER, 2)]).is_success
    assert record(opening, ENGINEER, "approve").status_code == 303
    assert record(opening, ENGINEER, "approve", key=OTHER).status_code == 303
    page = f"/reconciliation?job={JOB}"
    as_user(opening, MANAGER)
    first = re.search(r'name="selections" value="([^"]+)"', opening.get(page).text).group(1)
    confirm = dict(action="confirm", selections=first, request_id=uuid4().hex)
    assert (
        post(opening, MANAGER, page, "/reconciliation/verification", **confirm).status_code == 303
    )
    assert "Reported applied" in opening.get(page).text
    assert "Superseded:" not in opening.get(page).text
    assert outside(opening, ENGINEER, "submit_permit").status_code == 303  # the job changed again

    as_user(opening, MANAGER)
    text = opening.get(page).text
    assert "Awaiting manual entry" in text and "Superseded:" in text
    assert "then the job changed again" in text
    overview = opening.get("/reconciliation").text
    assert "<strong>1</strong> Superseded" in overview
    only = opening.get("/reconciliation", params={"status": "Superseded"}).text
    assert JOB in only and OTHER not in only
    assert OTHER in opening.get("/reconciliation", params={"status": "Awaiting manual entry"}).text
    states = load_workbook(
        io.BytesIO(opening.get("/reconciliation?status=Superseded&format=xlsx").content)
    )["Verification states"]
    assert [list(r)[:3] for r in states.values][1:] == [[JOB, "Awaiting manual entry", "Yes"]]

    audit = opening.get("/reconciliation?format=xlsx&report=audit")
    assert audit.status_code == 200
    book = load_workbook(io.BytesIO(audit.content))
    assert book.sheetnames == ["Audit history"]
    values = list(book["Audit history"].values)
    assert values[0] == (
        "Job",
        "Event",
        "Actor",
        "Time (Eastern)",
        "Field",
        "Prior value",
        "New value",
        "Reason",
        "Version",
        "Reference",
    )
    events = {(r[0], r[1]) for r in values[1:]}
    assert (JOB, "Verification: confirm") in events and (
        OTHER,
        "Engineering Approved",
    ) not in events
    assert any(r[0] == JOB and r[4] == "status" for r in values[1:]) or any(
        r[0] == JOB and r[5] for r in values[1:]
    )
    assert any(r[1] == "Verification: confirm" and r[6] == "Reported applied" for r in values[1:])
    assert not any("storage" in str(cell).lower() for r in values for cell in r)
    filtered = load_workbook(
        io.BytesIO(
            opening.get("/reconciliation?status=Superseded&format=xlsx&report=audit").content
        )
    )["Audit history"]
    assert {r[0] for r in list(filtered.values)[1:]} == {JOB}

    # Read-only: the download does not write, and only the GET exists.
    def event_count():
        with sessions() as s:
            return len(load_records(s).management_events)

    before = event_count()
    opening.get("/reconciliation?format=xlsx&report=audit")
    assert event_count() == before
    assert opening.post("/reconciliation?format=xlsx&report=audit").status_code in (403, 405)
    as_user(opening, ENGINEER)
    assert opening.get("/reconciliation?format=xlsx&report=audit").status_code == 403
    assert opening.get(f"/reconciliation?job={JOB}&format=xlsx&report=audit").status_code == 200
