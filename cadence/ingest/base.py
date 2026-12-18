"""Source adapter interface (handover 6.1, 9, Chunk 5). Values stay raw here."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

from cadence.core.clock import BUSINESS_TZ, file_mtime
from cadence.rules.lightplan import DEFAULT_LAYOUT, REQUIRED_KEYS, LightPlanLayout

REQUIRED_COLUMNS: tuple[str, ...] = REQUIRED_KEYS

_NAME_RE = re.compile(r"(\d{2})-(\d{2})-(\d{4})_(\d{2})_(\d{2})_(\d{2})")


class IngestError(ValueError):
    """A file cannot be read as an export. The message is safe to show to an admin."""


@dataclass(frozen=True)
class RawBatch:
    rows: list[dict]
    source_name: str
    file_sha256: str
    taken_at: datetime
    unknown_columns: tuple[str, ...] = ()  # headings that match no column of the layout


class SourceAdapter(Protocol):
    def can_read(self, path: Path) -> bool:
        ...

    def read(self, path: Path, layout: LightPlanLayout | None = None) -> RawBatch:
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


def canonical_rows(rows: list[dict], layout: LightPlanLayout) -> tuple[list[dict], tuple[str, ...]]:
    """Rename every heading to its layout key (a heading may be the key or the Light Plan label).

    Headings that match nothing are returned, not dropped silently and not fatal. When a row holds the
    same column twice (say both the key and the label) the first filled value wins."""
    mapping: dict[object, str | None] = {}
    unknown: dict[str, None] = {}
    out: list[dict] = []
    for row in rows:
        new: dict = {}
        for heading, value in row.items():
            if heading not in mapping:
                key = layout.key_for(heading) if isinstance(heading, str) else None
                mapping[heading] = key
                if key is None and str(heading).strip():
                    unknown[str(heading).strip()] = None
            key = mapping[heading]
            if key is None:
                continue
            blank = value is None or (isinstance(value, str) and not value.strip())
            if key not in new or (new[key] is None and not blank):
                new[key] = value
        out.append(new)
    return out, tuple(unknown)


def check_columns(rows: list[dict], source_name: str) -> None:
    if not rows:
        raise IngestError(f"{source_name} has no rows. Check that the export was not cut short.")
    columns: set[str] = set()
    for r in rows:
        columns.update(r.keys())
    missing = [c for c in REQUIRED_COLUMNS if c not in columns]
    if missing:
        raise IngestError(f"{source_name} is missing required columns: {', '.join(missing)}")


def make_batch(path: Path, rows: list[dict], layout: LightPlanLayout | None = None) -> RawBatch:
    rows, unknown = canonical_rows(rows, layout or DEFAULT_LAYOUT)
    check_columns(rows, path.name)
    return RawBatch(
        rows=rows,
        source_name=path.name,
        file_sha256=sha256_of(path),
        taken_at=taken_at_for(path),
        unknown_columns=unknown,
    )
