"""CSV and XLSX exports with the same column names. Every cell becomes text or None."""

from __future__ import annotations

import csv
from datetime import date, datetime
from pathlib import Path

from cadence.ingest.base import IngestError, RawBatch, make_batch
from cadence.rules.lightplan import LightPlanLayout


def _cell_text(v: object) -> str | None:
    if v is None:
        return None
    if isinstance(v, datetime | date):
        return v.strftime("%m/%d/%Y")
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


class TabularAdapter:
    def can_read(self, path: Path) -> bool:
        return path.suffix.lower() in (".csv", ".xlsx")

    def read(self, path: Path, layout: LightPlanLayout | None = None) -> RawBatch:
        if path.suffix.lower() == ".csv":
            rows = self._read_csv(path)
        else:
            rows = self._read_xlsx(path)
        return make_batch(path, rows, layout)

    @staticmethod
    def _read_csv(path: Path) -> list[dict]:
        try:
            with path.open(newline="", encoding="utf-8-sig") as f:
                return [{k.strip(): v for k, v in row.items() if k} for row in csv.DictReader(f)]
        except UnicodeDecodeError as e:
            raise IngestError(f"{path.name} is not UTF-8 text: {e}") from e

    @staticmethod
    def _read_xlsx(path: Path) -> list[dict]:
        from openpyxl import load_workbook

        try:
            wb = load_workbook(path, read_only=True, data_only=True)
        except Exception as e:  # openpyxl raises many types for bad files
            raise IngestError(f"{path.name} is not a readable XLSX file: {e}") from e
        try:
            ws = wb.worksheets[0]
            it = ws.iter_rows(values_only=True)
            header = next(it, None)
            if not header:
                return []
            names = [str(h).strip() if h is not None else "" for h in header]
            rows = []
            for values in it:
                if values is None or all(v is None for v in values):
                    continue
                rows.append({n: _cell_text(v) for n, v in zip(names, values, strict=False) if n})
            return rows
        finally:
            wb.close()
