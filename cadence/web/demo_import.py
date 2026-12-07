"""Practice opening an import without replacing the hosted demo's sample projects."""

import json
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from itsdangerous import BadData, URLSafeSerializer

from cadence.core.clock import Clock
from cadence.demo_scenarios import scenario_rows
from cadence.store.db import create_all, make_engine, make_session_factory
from cadence.store.importer import ImportOutcome, import_file

RECEIPT_COOKIE = "cadence_practice_import"
RECEIPT_AGE = 365 * 24 * 60 * 60


def _samples() -> dict[str, tuple[str, bytes]]:
    day = date(2024, 7, 8)
    valid = scenario_rows(day)
    invalid = [valid[0] | {"permitname": ""}, *valid[1:]]
    return {
        kind: (
            f"light-plan-sample-{kind}-{day:%m-%d-%Y}_09_00_00.json",
            (
                json.dumps({"features": [{"attributes": row} for row in rows]}, indent=2) + "\n"
            ).encode("utf-8"),
        )
        for kind, rows in (("valid", valid), ("invalid", invalid))
    }


SAMPLES = _samples()
SAMPLE_LIMIT = max(len(body) for _, body in SAMPLES.values())


def receipt_signer(secret_key: str) -> URLSafeSerializer:
    return URLSafeSerializer(secret_key, salt="cadence-practice-import-v1")


def load_receipt(cookie: str | None, secret_key: str) -> dict[str, int] | None:
    if cookie:
        try:
            return receipt_signer(secret_key).loads(cookie)
        except BadData:
            pass
    return None


def import_sample(contents: bytes, clock: Clock, imported_by: str) -> ImportOutcome:
    sample = next((entry for entry in SAMPLES.values() if entry[1] == contents), None)
    if sample is None:
        return ImportOutcome(
            "failed", "Download one of the demo sample exports and upload it as-is."
        )
    filename, body = sample
    with TemporaryDirectory(prefix="lp-practice-import-") as folder:
        source = Path(folder) / filename
        source.write_bytes(body)
        engine = make_engine("sqlite:///:memory:")
        try:
            create_all(engine)
            return import_file(
                source,
                make_session_factory(engine),
                clock,
                initial_only=True,
                capture_lessons=False,
                imported_by=imported_by,
            )
        finally:
            engine.dispose()
