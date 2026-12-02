#!/usr/bin/env python3
"""How does Cadence behave with a lot more data than the one real export had (about 3,000 rows)?

Generates a synthetic export of N rows, imports it twice (a baseline and a changed day), then times
every kind of page, cold and warm, and reports memory. Uses a temporary database unless
CADENCE_DATABASE_URL points at a Postgres you do not mind filling (it creates and drops its own tables).

    python3 scripts/scale_check.py --rows 20000
"""

from __future__ import annotations

import argparse
import os
import resource
import shutil
import tempfile
import time
from datetime import date, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from cadence import fixtures_gen
from cadence.core.clock import BUSINESS_TZ, FixedClock
from cadence.settings import Settings
from cadence.store.db import create_all, make_engine, make_session_factory
from cadence.store.importer import import_file
from cadence.web.app import create_app

ROOT = Path(__file__).resolve().parents[1]
H = {"x-cadence-test-user": "manager.one@example.com"}
ENG = {"x-cadence-test-user": "engineer.two@example.com"}


def mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def timed(client, url, headers=H, repeat=1):
    t = time.perf_counter()
    for _ in range(repeat):
        r = client.get(url, headers=headers)
    return (time.perf_counter() - t) / repeat, r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, default=20000)
    ap.add_argument("--budget", type=float, default=2.0, help="seconds a warm page may take")
    a = ap.parse_args()
    tmp = Path(tempfile.mkdtemp())
    url = os.environ.get("CADENCE_DATABASE_URL") or f"sqlite:///{tmp / 'scale.db'}"
    d1, d2 = (
        tmp / "engineering_editor-11-23-2026_09_00_00.json",
        tmp / "engineering_editor-11-24-2026_09_00_00.json",
    )
    t = time.perf_counter()
    fixtures_gen.write(fixtures_gen.make(a.rows, 5, date(2026, 11, 23)), d1)
    fixtures_gen.evolve_file(d1, d2, 1, 6)
    print(
        f"{a.rows} rows generated in {time.perf_counter() - t:.1f}s; file {d1.stat().st_size / 1e6:.1f} MB"
    )
    settings = Settings(_env_file=None, env="test", auth_mode="none", secret_key="x" * 32, database_url=url,
                        config_dir=ROOT / "config", data_dir=tmp / "d", outbox_dir=tmp / "o")  # fmt: skip
    engine = make_engine(url)
    create_all(engine)
    sessions = make_session_factory(engine)
    clock = FixedClock(datetime(2026, 11, 24, 10, tzinfo=BUSINESS_TZ))
    for f in (d1, d2):
        t = time.perf_counter()
        out = import_file(f, sessions, clock)
        print(f"import {f.name[19:29]}: {time.perf_counter() - t:5.1f}s  {out.status}  {out.counts.get('records')} records, "
              f"{out.counts.get('events')} events, peak memory {mb():.0f} MB")  # fmt: skip
    over = []
    with TestClient(create_app(settings, clock)) as c:
        cold, _ = timed(c, "/api/queue")
        print(f"first request (builds the in-memory view): {cold:.2f}s, peak memory {mb():.0f} MB")
        first = c.get("/api/queue?court=any", headers=H).json()["items"]
        key = first[len(first) // 2]["job_key"].replace("#", "%23")
        pages = [
            ("engineer list", "/", ENG), ("engineer list, waiting", "/?tab=waiting", ENG),
            ("manager list, stage filter", "/?stage=authority", H), ("manager list, page 5", "/?court=any&page=5", H),
            ("team page", "/manager", H), ("exceptions", "/exceptions", H), ("exceptions, one code", "/exceptions?code=FUTURE_DATE", H),
            ("lessons", "/lessons", H), ("find by town", "/find?q=Town%205", H), ("find by ID prefix", "/find?q=MKTA1.A0", H),
            ("job page (with next/previous)", f"/items/{key}", H), ("API: every active job (JSON)", "/api/queue?court=any", H),
            ("CSV: every active job", "/export/queue.csv?court=any", H), ("API: manager summary", "/api/manager/summary", H),
        ]  # fmt: skip
        print(f"\n{'page':<34}{'warm':>8}   size")
        for name, url_, hdr in pages:
            dt, r = timed(c, url_, hdr, repeat=3)
            flag = "  <-- SLOW" if dt > a.budget else ""
            if dt > a.budget:
                over.append(name)
            print(f"{name:<34}{dt:7.2f}s   {len(r.content) / 1e6:5.2f} MB{flag}")
        print(f"\npeak memory {mb():.0f} MB")
    shutil.rmtree(tmp, ignore_errors=True)
    print("\nOVER BUDGET: " + ", ".join(over) if over else f"\nall pages under {a.budget}s warm")
    raise SystemExit(1 if over else 0)


if __name__ == "__main__":
    main()
