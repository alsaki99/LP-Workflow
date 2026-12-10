"""Shared filter and CSV helpers for authorized HTML views."""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterable, Sequence
from datetime import date, datetime

from fastapi import Request, Response

from cadence.core.models import Record
from cadence.normalize.normalizer import to_light_plan_row


def report_params(request: Request, *names: str) -> dict[str, str]:
    return {
        name: value for name in names if (value := request.query_params.get(name, "").strip()[:200])
    }


def matches(query: str | None, *values) -> bool:
    return not query or any(
        value is not None and query.casefold() in str(value).casefold() for value in values
    )


def report_date(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def choices(values: Iterable[str | None]) -> list[tuple[str, str]]:
    return [(value, value) for value in sorted({value for value in values if value})]


def wants_csv(request: Request) -> bool:
    return request.query_params.get("format") == "csv"


def light_plan_response(items: Iterable[Record], exported_at: datetime) -> Response:
    rows = [to_light_plan_row(item) for item in sorted(items, key=lambda item: item.objectid)]
    filename = exported_at.strftime("engineering_editor-%m-%d-%Y_%H_%M_%S.json")
    return Response(
        content=json.dumps(rows, indent=2, allow_nan=False) + "\n",
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


def safe_cell(value) -> str:
    """Keep spreadsheet programs from interpreting imported text as a formula."""
    text = "" if value is None else str(value)
    if text[:1] in ("\t", "\r", "\n") or text.lstrip()[:1] in ("=", "+", "-", "@"):
        return "'" + text
    return text


def csv_response(filename: str, columns: Sequence[str], rows: Iterable[Iterable]) -> Response:
    buf = io.StringIO(newline="")
    buf.write("\ufeff")  # Excel reads the rest of the file as UTF-8.
    writer = csv.writer(buf)
    writer.writerow(columns)
    for row in rows:
        writer.writerow(safe_cell(value) for value in row)
    return Response(
        buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def csv_sections(
    filename: str, *sections: tuple[str, Sequence[str], Iterable[Iterable]]
) -> Response:
    columns = list(dict.fromkeys(key for _, keys, _ in sections for key in keys))

    def records():
        for section, keys, rows in sections:
            for row in rows:
                values = dict(zip(keys, row, strict=True))
                yield [section, *(values.get(key) for key in columns)]

    return csv_response(filename, ["Section", *columns], records())
