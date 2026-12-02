"""Record <-> row conversion."""

from __future__ import annotations

import json

from cadence.core.models import RECORD_FIELDS, Record
from cadence.store.tables import SnapshotRecord


def record_to_row(r: Record, import_id: int) -> dict:
    d = r.model_dump()
    d["route_colors"] = json.dumps(d["route_colors"])
    d["import_id"] = import_id
    return d


def row_to_record(row: SnapshotRecord) -> Record:
    d = {f: getattr(row, f) for f in RECORD_FIELDS}
    d["route_colors"] = json.loads(row.route_colors) if row.route_colors else []
    return Record(**d)
