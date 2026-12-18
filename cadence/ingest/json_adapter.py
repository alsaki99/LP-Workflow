"""JSON exports: a list of row objects. ArcGIS feature JSON is also accepted."""

from __future__ import annotations

import json
from pathlib import Path

from cadence.ingest.base import IngestError, RawBatch, make_batch
from cadence.rules.lightplan import LightPlanLayout


class JsonAdapter:
    def can_read(self, path: Path) -> bool:
        return path.suffix.lower() == ".json"

    def read(self, path: Path, layout: LightPlanLayout | None = None) -> RawBatch:
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            raise IngestError(
                f"{path.name} is not valid JSON: {e.msg if hasattr(e, 'msg') else e}"
            ) from e
        if isinstance(data, dict):
            if isinstance(data.get("features"), list):
                data = [
                    f.get("attributes", f) if isinstance(f, dict) else f for f in data["features"]
                ]
            elif isinstance(data.get("records"), list):
                data = data["records"]
        if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
            raise IngestError(f"{path.name} must contain a list of row objects")
        return make_batch(path, data, layout)
