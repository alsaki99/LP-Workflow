"""Source adapter interface (handover 6.1, 9, Chunk 5). Values stay raw here."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

from cadence.core.clock import BUSINESS_TZ, file_mtime

SOURCE_COLUMNS: tuple[str, ...] = (
    "objectid",
    "permitname",
    "status",
    "permitstatus",
    "engineering_vendor",
    "customer_ntp",
    "cx_pm_name",
    "cx_cm_name",
    "engineering_notes",
    "redline_summary",
    "received_conduit_package",
    "received_conduit_package_details",
    "engineering_in_progress",
    "for_engineering_received",
    "engineering_received",
    "internal_redline",
    "engineering_approved",
    "as_builts_recieved",
    "engineering_on_hold",
    "engineering_cancelled",
    "estimated_issued",
    "design_change_proposed",
    "total_distance_ft",
    "engineering_version",
    "build_type",
    "ug_route_type",
    "conduit_count",
    "depth_in",
    "width",
    "market",
    "project",
    "municipality",
    "segment",
    "section",
    "permitnumber",
    "permit_identifier",
    "related_section",
    "first_route_color",
    "second_route_color",
    "third_route_color",
    "fourth_route_color",
    "fifth_route_color",
    "creator",
    "created_date",
    "editor",
    "last_edited_date",
)
REQUIRED_COLUMNS: tuple[str, ...] = ("objectid", "permitname", "status", "permitstatus", "market")

_NAME_RE = re.compile(r"(\d{2})-(\d{2})-(\d{4})_(\d{2})_(\d{2})_(\d{2})")


class IngestError(ValueError):
    """A file cannot be read as an export. The message is safe to show to an admin."""


@dataclass(frozen=True)
class RawBatch:
    rows: list[dict]
    source_name: str
    file_sha256: str
    taken_at: datetime


class SourceAdapter(Protocol):
    def can_read(self, path: Path) -> bool:
        ...

    def read(self, path: Path) -> RawBatch:
        ...


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def taken_at_for(path: Path) -> datetime:
    """Parse MM-DD-YYYY_HH_MM_SS from the file name, else use the file mtime."""
    m = _NAME_RE.search(path.name)
    if m:
        mo, dd, yyyy, hh, mi, ss = (int(x) for x in m.groups())
        try:
            return datetime(yyyy, mo, dd, hh, mi, ss, tzinfo=BUSINESS_TZ)
        except ValueError:
            pass
    return file_mtime(path.stat().st_mtime)


def check_columns(rows: list[dict], source_name: str) -> None:
    if not rows:
        raise IngestError(f"{source_name} has no rows. Check that the export was not cut short.")
    columns: set[str] = set()
    for r in rows:
        columns.update(r.keys())
    missing = [c for c in REQUIRED_COLUMNS if c not in columns]
    if missing:
        raise IngestError(f"{source_name} is missing required columns: {', '.join(missing)}")


def make_batch(path: Path, rows: list[dict]) -> RawBatch:
    check_columns(rows, path.name)
    return RawBatch(
        rows=rows,
        source_name=path.name,
        file_sha256=sha256_of(path),
        taken_at=taken_at_for(path),
    )
