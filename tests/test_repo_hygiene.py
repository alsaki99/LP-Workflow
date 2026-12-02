"""Guards for publishing this repository: no data, secrets or real contact details."""

import os
import re
import subprocess
from pathlib import Path

import pytest

from tests.conftest import ROOT

PRUNE = {
    ".git",
    "data",
    "outbox",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    "cadence.egg-info",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "build",
    "dist",
    ".tox",
    ".mypy_cache",
}
TEXT_SUFFIXES = {
    ".py",
    ".md",
    ".yaml",
    ".yml",
    ".json",
    ".txt",
    ".html",
    ".css",
    ".toml",
    ".ini",
    ".sh",
    ".svg",
    ".mako",
    "",
}


def candidate_files() -> list[Path]:
    """Files that would be published. In a git checkout, ask git (it honours .gitignore, so a local
    .venv is never scanned). Before `git init`, walk the folder and prune virtual environments."""
    if (ROOT / ".git").exists():
        out = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        paths = [ROOT / line for line in out.splitlines() if line]
    else:
        paths = []
        for dirpath, dirnames, filenames in os.walk(ROOT):
            dirnames[:] = [d for d in dirnames if d not in PRUNE]
            paths += [Path(dirpath) / f for f in filenames]
    return sorted(p for p in paths if p.is_file() and p.name != ".env")


def tracked_text_files():
    for p in candidate_files():
        if p.suffix in TEXT_SUFFIXES:
            yield p


def test_no_database_or_env_files_would_be_committed():
    ignore = (ROOT / ".gitignore").read_text()
    for needle in (".env", "data/", "outbox/", "*.db"):
        assert needle in ignore.split(), f".gitignore must list {needle}"


def test_only_example_email_domains_anywhere():
    allowed = {"example.com", "example.org", "relay.example"}
    bad = {}
    for p in tracked_text_files():
        if p.suffix == ".json" and p.parent.name == "fixtures":
            continue
        text = p.read_text(errors="ignore")
        domains = set()
        for d in re.findall(
            r"[\w.+-]+@([A-Za-z][A-Za-z0-9-]*(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})", text
        ):
            domains.add(re.sub(r"\.(html|eml|json|md|py|yaml|yml)$", "", d))
        found = domains - allowed
        if found:
            bad[str(p.relative_to(ROOT))] = found
    assert not bad, f"non-example email domains found: {bad}"


def test_no_secrets_that_look_real():
    pattern = re.compile(
        r"(AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{30,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|"
        r"password\s*[:=]\s*['\"][^'\"]{6,}['\"])",
        re.I,
    )
    for p in tracked_text_files():
        assert not pattern.search(p.read_text(errors="ignore")), p


def test_the_only_committed_data_file_is_the_synthetic_fixture():
    big = [p for p in candidate_files() if p.suffix == ".json"]
    assert {p.name for p in big} == {"small_export.json"}
    assert big[0].stat().st_size < 400_000


def test_env_example_has_a_placeholder_secret_only():
    text = (ROOT / ".env.example").read_text()
    assert "CADENCE_SECRET_KEY=change-me" in text


@pytest.mark.skipif(not (ROOT / ".git").exists(), reason="not a git checkout")
def test_git_does_not_track_ignored_paths():
    out = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True
    ).stdout.split()
    assert not [
        f for f in out if f.startswith(("data/", "outbox/")) or f.endswith(".db") or f == ".env"
    ]
