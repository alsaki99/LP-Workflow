"""Several operating-system processes at once: two admins importing, parallel digests, and a web
server with several workers. These run against whichever database the suite uses (SQLite or
Postgres), because locking behaves differently on each."""

import os
import re
import socket
import subprocess
import sys
import time
from collections import Counter

import httpx
import pytest
from sqlalchemy import select

from cadence.store.state import latest_import
from cadence.store.tables import DigestRun, EventRow, ImportRow
from tests.conftest import ADMIN, ENGINEER2, ROOT


@pytest.fixture
def procenv(settings, sessions, tmp_path):
    """Environment for child processes that share this test's database."""
    return {
        **os.environ,
        "CADENCE_ENV": "test",
        "CADENCE_AUTH_MODE": "none",
        "CADENCE_IMPORT_MODE": settings.import_mode,
        "CADENCE_SECRET_KEY": "x" * 32,
        "CADENCE_DATABASE_URL": settings.database_url,
        "CADENCE_CONFIG_DIR": str(ROOT / "config"),
        "CADENCE_DATA_DIR": str(tmp_path / "data"),
        "CADENCE_OUTBOX_DIR": str(tmp_path / "outbox"),
        "PYTHONPATH": str(ROOT),
    }


def cli(env, *args):
    return subprocess.Popen(
        [sys.executable, "-m", "cadence.cli", *args],
        cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )  # fmt: skip


def finish(procs):
    outs = []
    for p in procs:
        out, _ = p.communicate(timeout=120)
        outs.append(out)
    return outs


def first_word(out):
    m = re.search(r"^(OK|SKIPPED|REFUSED|FAILED):", out, re.M)
    return m.group(1) if m else f"UNPARSED({out[-200:]!r})"


@pytest.mark.parametrize("trial", range(3))
def test_the_same_file_imported_by_four_processes_at_once_loads_once(
    procenv, sessions, days, trial
):
    procs = [cli(procenv, "import", str(days["d1"])) for _ in range(4)]
    words = Counter(first_word(o) for o in finish(procs))
    assert words == Counter({"OK": 1, "SKIPPED": 3}), words
    with sessions() as s:
        rows = s.scalars(select(ImportRow)).all()
    assert len(rows) == 1 and rows[0].status == "ok"


def test_different_files_imported_at_once_never_corrupt_the_history(procenv, sessions, days):
    procs = [cli(procenv, "import", str(days[k])) for k in ("d3", "d1", "d2", "d2")]
    words = [first_word(o) for o in finish(procs)]
    assert "FAILED" not in words and not any(w.startswith("UNPARSED") for w in words), words
    with sessions() as s:
        imports = s.scalars(select(ImportRow).order_by(ImportRow.id)).all()
        assert imports and all(i.status == "ok" for i in imports)
        # whatever order they ran in, an older file is never loaded after a newer one
        taken = [i.taken_at for i in imports]
        assert taken == sorted(taken), taken
        assert len({i.file_sha256 for i in imports}) == len(imports)
        # only the first import is the baseline, and every later one has changes recorded against it
        assert [i.is_baseline for i in imports].count(True) == 1 and imports[0].is_baseline
        latest = latest_import(s)
        assert latest.id == imports[-1].id
        for i in imports[1:]:
            assert s.scalars(select(EventRow).where(EventRow.import_id == i.id)).first() is not None


def test_digests_run_in_parallel_send_each_person_exactly_once(procenv, sessions, days, tmp_path):
    assert finish([cli(procenv, "import", str(days["d1"]))])
    procs = [cli(procenv, "digest", "run", "--date", "2026-11-24") for _ in range(4)]
    outs = finish(procs)
    sent = sum(int(re.search(r"Sent (\d+)", o).group(1)) for o in outs)
    assert sent == 3, outs  # three engineers in the placeholder config, one message each
    assert not any("Traceback" in o for o in outs), outs
    with sessions() as s:
        runs = s.scalars(select(DigestRun)).all()
    assert len(runs) == 3 and {r.status for r in runs} == {"sent"}
    assert len(list((tmp_path / "outbox" / "2026-11-24").glob("*.eml"))) == 3


def free_port():
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        return sk.getsockname()[1]


@pytest.fixture
def workers(procenv, sessions, days):
    assert first_word(finish([cli(procenv, "import", str(days["d1"]))])[0]) == "OK"
    port = free_port()
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "cadence.web.app:create_app", "--factory", "--workers", "3", "--port", str(port)],
        cwd=ROOT, env=procenv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    base = f"http://127.0.0.1:{port}"
    for _ in range(80):
        try:
            if httpx.get(base + "/health", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.25)
    else:
        server.kill()
        pytest.fail("the three-worker server did not start")
    yield base
    server.terminate()
    server.wait(timeout=20)


def seen_by_every_worker(base):
    """Ask many times over fresh connections so all three workers answer."""
    return Counter(
        httpx.get(
            base + "/api/queue", headers={"x-cadence-test-user": ENGINEER2}, timeout=10
        ).json()["data_as_of"]
        for _ in range(45)
    )


def test_every_web_worker_notices_an_import_made_by_another_process(workers, procenv, days):
    before = seen_by_every_worker(workers)
    assert len(before) == 1
    assert first_word(finish([cli(procenv, "import", str(days["d2"]))])[0]) == "OK"
    after = seen_by_every_worker(workers)
    assert len(after) == 1 and set(after) != set(before), (
        f"some worker still serves old data: {after}"
    )


def test_an_upload_to_one_worker_is_seen_by_all_of_them(workers, days):
    admin = {"x-cadence-test-user": ADMIN}
    with httpx.Client(base_url=workers, headers=admin, timeout=30) as c:
        tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/admin/imports").text).group(1)
        with open(days["d2"], "rb") as f:
            r = c.post("/admin/imports", data={"csrf": tok}, files={"file": (days["d2"].name, f)})
        assert r.status_code == 200 and "Imported" in r.text
    after = seen_by_every_worker(workers)
    assert len(after) == 1 and next(iter(after)).startswith("2026-11-24")


def test_many_people_reading_while_an_import_runs(workers, procenv, days):
    """Readers must not be blocked or see a half-loaded database while an import is writing."""
    imp = cli(procenv, "import", str(days["d2"]))
    seen, errors = set(), 0
    deadline = time.time() + 20
    while imp.poll() is None and time.time() < deadline:
        r = httpx.get(
            workers + "/api/queue", headers={"x-cadence-test-user": ENGINEER2}, timeout=10
        )
        if r.status_code != 200:
            errors += 1
            continue
        seen.add(r.json()["data_as_of"])
    finish([imp])
    assert errors == 0
    assert len(seen) <= 2 and all(s.startswith(("2026-11-23", "2026-11-24")) for s in seen), seen
