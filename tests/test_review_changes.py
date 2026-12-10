"""Changes from the December 2026 user-stories review (docs/PLAN.md, Phase 1)."""

from tests.conftest import ENGINEER, MANAGER, as_user
from tests.test_user_flows import api, read_csv


def _items(client, uid, qs):
    return api(client, uid, f"/api/queue?{qs}")["items"]


def test_waiting_items_say_who_holds_them(client):
    """E3: the waiting list names the vendor, the permit authority or permitting."""
    items = _items(client, MANAGER, "court=any")
    assert items
    for i in items:
        if i["court"] == "vendor":
            assert i["waiting_on"] == (i["vendor"] or "Vendor (none named in Light Plan)")
        elif i["court"] == "authority":
            assert i["waiting_on"].startswith("Permit authority")
        elif i["court"] == "permitting":
            assert i["waiting_on"] == "Permitting"
        else:
            assert i["waiting_on"] is None
    waiting = _items(client, ENGINEER, "tab=waiting")
    assert waiting and all(i["waiting_on"] for i in waiting)
    html = as_user(client, ENGINEER).get("/?tab=waiting").text
    assert 'class="sub waiting-on"' in html


def test_job_id_parts_are_separate_fields(client):
    for i in _items(client, MANAGER, "court=any"):
        parts = i["job_id"].split(".")
        if len(parts) == 5 and "#" not in i["job_key"]:
            assert [
                i["market"],
                i["project"],
                i["segment"],
                i["section"],
                i["permit_letter"],
            ] == parts


def test_job_id_parts_filter_the_list(client):
    """E5: Project, Segment, Section and Permit letter are filters; padding and case do not matter."""
    every = _items(client, MANAGER, "court=any")
    target = next(i for i in every if i["segment"] and i["section"])
    seg, sec = target["segment"], target["section"]
    for qs, field, want in (
        (f"project={target['project'].lower()}", "project", target["project"]),
        (f"segment={int(seg)}", "segment", seg),
        (f"section={int(sec)}", "section", sec),
        (f"letter={target['permit_letter']}", "permit_letter", target["permit_letter"]),
    ):
        got = _items(client, MANAGER, f"court=any&{qs}")
        assert target["job_key"] in [i["job_key"] for i in got], qs
        assert all(i[field] == want for i in got), qs
        assert len(got) <= len(every)
    both = _items(
        client, MANAGER, f"court=any&segment={seg}&section={sec}&project={target['project']}"
    )
    assert target["job_key"] in [i["job_key"] for i in both]


def test_job_id_filters_reach_the_page_and_the_csv(client):
    html = as_user(client, MANAGER).get("/?court=any&segment=1").text
    for name in ("project", "segment", "section", "letter"):
        assert f'name="{name}"' in html
    assert 'value="001"' in html  # the cleaned value is shown back
    rows = read_csv(as_user(client, MANAGER).get("/export/queue.csv?court=any&segment=1"))
    seg = rows[0].index("segment")
    assert all(r[seg] == "001" for r in rows[1:])
    assert "engineering_notes" in rows[0] and "redline_summary" in rows[0]


def test_engineer_items_show_business_days(client):
    items = _items(client, MANAGER, "court=engineer")
    assert items and all(i["age_unit"] == "business_days" and i["stale_days"] == 2 for i in items)
    html = as_user(client, MANAGER).get(f"/items/{items[0]['job_key'].replace('#', '%23')}").text
    assert "2 business days" in html


def test_ages_say_business_days_where_they_are():
    from cadence.format import fmt_age

    assert fmt_age(1, business=True) == "1 business day"
    assert fmt_age(3, at_least=True, business=True) == "3+ business days"
    assert fmt_age(3) == "3 days"


def test_waited_longest_sorts_by_start_date_across_units():
    """A redline counted in business days must not sort below a younger calendar-day wait."""
    from datetime import date, datetime

    from cadence.rules.workitems import oldest, sort_queue
    from tests.test_rules import RULES, item

    redline = item(1, "MKTA1.A01.001.0001.A", status="Engineering Redline")
    redline = redline.model_copy(update={"internal_redline": date(2026, 11, 2)})
    designing = item(2, "MKTA1.A01.001.0002.A", status="Engineering in Progress")
    designing = designing.model_copy(update={"engineering_in_progress": date(2026, 11, 5)})
    from cadence.core.clock import FixedClock
    from cadence.rules.config import MarketMap
    from cadence.rules.workitems import build_work_items

    clock = FixedClock(datetime(2026, 11, 24, 12))
    ws = build_work_items([designing, redline], RULES, MarketMap(), clock).items
    by = {w.objectid: w for w in ws}
    assert by[1].age_days < by[2].age_days  # 16 business days against 19 calendar days
    assert [w.objectid for w in sort_queue(ws)] == [1, 2]  # but the redline started first
    assert oldest(ws).objectid == 1
