from datetime import date

from cadence.core.models import Record
from cadence.store.differ import diff
from tests.test_quality_dedupe import rec

ON = date(2026, 11, 24)


def kinds(events):
    return [(e.kind, e.field) for e in events]


def run(prev, curr, **kw):
    return diff(prev, curr, 7, occurred_on=ON, **kw)


def test_identical_snapshots_make_no_events():
    rows = [rec(1), rec(2, job="MKTA1.A01.001.0002.A")]
    assert run(rows, [r.model_copy() for r in rows]) == []


def test_added_and_removed():
    ev = run([rec(1)], [rec(2, job="MKTA1.A01.001.0002.A")])
    assert sorted(e.kind for e in ev) == ["ADDED", "REMOVED"]
    assert all(e.import_id == 7 and e.occurred_on == ON and e.source == "export" for e in ev)


def test_removed_can_be_switched_off():
    assert run([rec(1)], [], emit_removed=False) == []


def test_status_changes():
    ev = run([rec(1)], [rec(1, status="Engineering Approved", permit="Permit Submitted")])
    assert kinds(ev) == [("STATUS_CHANGED", "status"), ("STATUS_CHANGED", "permit_status")]
    assert ev[0].old_value == "Engineering Received" and ev[0].new_value == "Engineering Approved"


def test_tracked_field_changes_with_iso_dates():
    ev = run([rec(1)], [rec(1, internal_redline=date(2026, 11, 20), vendor="Vendor A")])
    assert sorted(kinds(ev)) == [("FIELD_CHANGED", "internal_redline"), ("FIELD_CHANGED", "vendor")]
    assert next(e for e in ev if e.field == "internal_redline").new_value == "2026-11-20"


def test_untracked_field_changes_are_ignored():
    assert run([rec(1)], [rec(1, municipality="Elsewhere", engineering_notes="x")]) == []


def test_several_changes_to_one_record():
    new = rec(
        1,
        status="Engineering Redline",
        internal_redline=date(2026, 11, 24),
        vendor="Vendor B",
        permit_number="P-1",
    )
    assert len(run([rec(1)], [new])) == 4


def test_matches_by_objectid_not_job_id():
    a = rec(1, job="MKTA1.A01.001.0001.A")
    b = a.model_copy(update={"objectid": 2})
    assert sorted(e.kind for e in run([a], [b])) == ["ADDED", "REMOVED"]


def test_blank_to_value_and_back():
    ev = run([rec(1, permit_number="P-1")], [rec(1)])
    assert kinds(ev) == [("FIELD_CHANGED", "permit_number")] and ev[0].new_value is None


def test_returns_event_models():
    from cadence.core.models import Event

    assert isinstance(run([], [rec(1)])[0], Event) and isinstance(rec(1), Record)
