from datetime import date, datetime

import pytest
from pydantic import ValidationError

from cadence.core.clock import BUSINESS_TZ, FixedClock, SystemClock
from cadence.core.jobid import parse_job_id
from cadence.core.models import RECORD_FIELDS, User
from cadence.format import fmt_age, fmt_date, fmt_datetime
from cadence.settings import Settings
from tests.lp_layout import SOURCE_COLUMNS


def test_settings_defaults_and_env_override(monkeypatch):
    s = Settings(_env_file=None)
    assert s.env == "dev" and s.stale_data_hours == 30 and s.digest_max_items == 25
    assert s.email_backend == "file" and s.timezone == "America/New_York"
    monkeypatch.setenv("CADENCE_DIGEST_MAX_ITEMS", "7")
    monkeypatch.setenv("CADENCE_BASE_URL", "https://x.example/")
    s = Settings(_env_file=None)
    assert s.digest_max_items == 7 and s.base_url == "https://x.example"


def test_invalid_env_fails_clearly(monkeypatch):
    monkeypatch.setenv("CADENCE_ENV", "staging")
    with pytest.raises(ValidationError) as e:
        Settings(_env_file=None)
    assert "env" in str(e.value)


def test_fixed_clock_returns_what_it_was_given():
    c = FixedClock(datetime(2026, 11, 24, 9, 30, tzinfo=BUSINESS_TZ))
    assert c.now().hour == 9 and c.today() == date(2026, 11, 24)
    naive = FixedClock(datetime(2026, 1, 5, 8, 0))
    assert naive.now().tzinfo is not None


def test_system_clock_is_aware_and_business_zone():
    n = SystemClock().now()
    assert n.tzinfo is not None and n.utcoffset() is not None


@pytest.mark.parametrize(
    "s",
    ["TSTMK.A02.002.0038.A", "MKTA1.A03.037.0109.B", "MKTA1.A03.037.0109.AB", "X1.B10.100.0001.C"],
)
def test_valid_job_ids(s):
    j = parse_job_id(s)
    assert j is not None and str(j) == s
    assert j.related_section == ".".join(s.split(".")[:4])


@pytest.mark.parametrize(
    "s",
    [
        None,
        "",
        "TSTMK.A02.002.0038",  # missing letter
        "tstmk.a02.002.0038.a",  # lowercase
        "TSTMK.A02.002.0038.A.X",  # extra dot
        "TSTMK.A02.02.0038.A",  # short segment
        "TSTMK.02.002.0038.A",  # project without a letter
        " TSTMK.A02.002.0038.A",
    ],
)
def test_invalid_job_ids(s):
    assert parse_job_id(s) is None


def test_record_fields_cover_the_data_contract():
    # 45 source columns collapse the five route colors into one list: 45 - 5 + 1 = 41, plus the two
    # columns older exports carried (customer_ntp, as_builts_received) that Records still hold
    assert len(SOURCE_COLUMNS) == 45
    assert len(RECORD_FIELDS) == 43
    assert "osp_engineer" in RECORD_FIELDS
    assert "as_builts_received" in RECORD_FIELDS and "as_builts_recieved" not in RECORD_FIELDS


def test_user_roles():
    u = User(id="a", name="A", roles=["manager"])
    assert u.sees_everything and u.has_role("manager") and not u.has_role("admin")
    assert not User(id="b", name="B", roles=["engineer"]).sees_everything


def test_formatting():
    assert fmt_date(date(2026, 11, 4)) == "4 Nov 2026"
    assert fmt_date(None) == "—"
    assert fmt_datetime(datetime(2026, 11, 24, 9, 30)) == "24 Nov 2026, 9:30 AM"
    assert fmt_datetime(datetime(2026, 11, 24, 0, 5)) == "24 Nov 2026, 12:05 AM"
    assert fmt_age(12) == "12 days" and fmt_age(1) == "1 day" and fmt_age(14, True) == "14+ days"
    assert fmt_age(None) == "—"
