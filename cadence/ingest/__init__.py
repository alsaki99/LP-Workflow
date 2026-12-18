"""Pick an adapter by file type."""

from __future__ import annotations

from pathlib import Path

from cadence.ingest.base import IngestError, RawBatch, SourceAdapter
from cadence.ingest.json_adapter import JsonAdapter
from cadence.ingest.tabular_adapter import TabularAdapter
from cadence.rules.lightplan import LightPlanLayout

ADAPTERS: tuple[SourceAdapter, ...] = (JsonAdapter(), TabularAdapter())
SUPPORTED_SUFFIXES = (".json", ".csv", ".xlsx")


def read_any(path: Path, layout: LightPlanLayout | None = None) -> RawBatch:
    path = Path(path)
    for adapter in ADAPTERS:
        if adapter.can_read(path):
            return adapter.read(path, layout)
    raise IngestError(f"Unsupported file type '{path.suffix}'. Use .json, .csv or .xlsx.")


__all__ = ["IngestError", "RawBatch", "read_any", "SUPPORTED_SUFFIXES"]
