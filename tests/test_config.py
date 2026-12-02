import re
import shutil
from pathlib import Path

import pytest
import yaml

from cadence.rules.config import ConfigError, check_config, load_config, parse_rules
from cadence.rules.engine import RuleSet
from tests.conftest import ROOT


def copy_config(tmp_path) -> Path:
    d = tmp_path / "cfg"
    shutil.copytree(ROOT / "config", d)
    return d


def edit(d: Path, name: str, fn):
    p = d / name
    data = yaml.safe_load(p.read_text())
    fn(data)
    p.write_text(yaml.safe_dump(data))


def test_shipped_config_is_ok():
    assert check_config(ROOT / "config") == []


def test_shipped_config_is_placeholders_only():
    text = "".join(p.read_text() for p in (ROOT / "config").glob("*.yaml"))
    domains = set(re.findall(r"@([A-Za-z0-9.-]+)", text))
    assert domains == {"example.com"}, f"real email domains in config: {domains}"


def test_unknown_court_names_the_rule(tmp_path):
    d = copy_config(tmp_path)
    edit(d, "rules.yaml", lambda c: c["rules"][3].update(court="nobody"))
    probs = check_config(d)
    assert any("R04" in p and "unknown court" in p for p in probs)


def test_unknown_when_key(tmp_path):
    d = copy_config(tmp_path)
    edit(d, "rules.yaml", lambda c: c["rules"][3]["when"].update(colour=["red"]))
    assert any("R04" in p for p in check_config(d))


@pytest.mark.parametrize("basis", ["whenever", "field:nonsense", "field:", "first_seen"])
def test_malformed_age_basis(tmp_path, basis):
    d = copy_config(tmp_path)
    edit(d, "rules.yaml", lambda c: c["rules"][3].update(age_basis=basis))
    assert any("R04" in p and "age_basis" in p for p in check_config(d))


def test_duplicate_rule_id(tmp_path):
    d = copy_config(tmp_path)
    edit(d, "rules.yaml", lambda c: c["rules"][4].update(id="R04"))
    assert any("R04" in p and "duplicate" in p for p in check_config(d))


def test_every_problem_is_reported_not_just_the_first(tmp_path):
    d = copy_config(tmp_path)

    def bad(c):
        c["rules"][3].update(court="nobody")
        c["rules"][4].update(age_basis="nope")

    edit(d, "rules.yaml", bad)
    edit(d, "markets.yaml", lambda c: c["markets"][0].update(engineers=["ghost@example.com"]))
    probs = check_config(d)
    assert len(probs) >= 3


def test_engineer_missing_from_users(tmp_path):
    d = copy_config(tmp_path)
    edit(d, "markets.yaml", lambda c: c["markets"][0].update(engineers=["ghost@example.com"]))
    assert any("ghost@example.com" in p and "users.yaml" in p for p in check_config(d))


def test_engineer_without_engineer_role(tmp_path):
    d = copy_config(tmp_path)
    edit(d, "markets.yaml", lambda c: c["markets"][0].update(engineers=["manager.one@example.com"]))
    assert any("engineer role" in p for p in check_config(d))


def test_unknown_role_and_duplicate_user(tmp_path):
    d = copy_config(tmp_path)

    def bad(c):
        c["users"][0]["roles"] = ["wizard"]
        c["users"].append(dict(c["users"][1]))

    edit(d, "users.yaml", bad)
    probs = check_config(d)
    assert any("wizard" in p for p in probs) and any("duplicate" in p for p in probs)


def test_missing_and_invalid_files(tmp_path):
    d = copy_config(tmp_path)
    (d / "rules.yaml").unlink()
    (d / "users.yaml").write_text("users: [unclosed")
    probs = check_config(d)
    assert any("rules.yaml" in p and "not found" in p for p in probs)
    assert any("users.yaml" in p and "YAML" in p for p in probs)


def test_load_config_raises_with_all_problems(tmp_path):
    d = copy_config(tmp_path)
    edit(d, "rules.yaml", lambda c: c["rules"][3].update(court="x"))
    with pytest.raises(ConfigError) as e:
        load_config(d)
    assert e.value.problems


def test_business_days_and_holidays_parse():
    h, specs, probs = parse_rules(
        {"version": 1, "age_unit": "business_days", "holidays": ["2026-11-26"], "rules": []}
    )
    assert not probs and h.age_unit == "business_days" and str(h.holidays[0]) == "2026-11-26"
    _, _, probs = parse_rules({"version": 1, "age_unit": "fortnights", "rules": []})
    assert probs


def test_from_yaml_classmethod():
    rs = RuleSet.from_yaml(ROOT / "config" / "rules.yaml")
    assert rs.rule("R05").court == "engineer" and len(rs.rules) >= 14
