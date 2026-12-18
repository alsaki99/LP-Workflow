"""Shared filtering and download helpers for authorized HTML views."""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterable, Sequence
from datetime import date, datetime

from fastapi import Request, Response

from cadence.core.models import Record
from cadence.normalize.normalizer import to_light_plan_row
from cadence.rules.lightplan import DEFAULT_LAYOUT, LightPlanLayout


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


def wants_xlsx(request: Request) -> bool:
    return request.query_params.get("format") == "xlsx"


def light_plan_response(
    items: Iterable[Record], exported_at: datetime, layout: LightPlanLayout | None = None
) -> Response:
    rows = [
        to_light_plan_row(item, layout) for item in sorted(items, key=lambda item: item.objectid)
    ]
    filename = exported_at.strftime("engineering_editor-%m-%d-%Y_%H_%M_%S.json")
    return Response(
        content=json.dumps(rows, indent=2, allow_nan=False) + "\n",
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


def light_plan_csv(
    items: Iterable[Record], exported_at: datetime, layout: LightPlanLayout | None = None
) -> Response:
    """The Light Plan layout: the layout's columns in order; the header is the keys unless the layout says labels."""
    layout = layout or DEFAULT_LAYOUT
    rows = (to_light_plan_row(item, layout) for item in items)
    filename = exported_at.strftime("engineering_editor-%m-%d-%Y_%H_%M_%S.csv")
    output = io.StringIO(newline="")
    output.write("\ufeff")
    writer = csv.writer(output)
    writer.writerow(layout.header)
    writer.writerows((safe_cell(row[key]) for key in layout.keys) for row in rows)
    return Response(
        output.getvalue(),
        media_type="text/csv",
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


def xlsx_response(filename: str, columns: Sequence[str], rows: Iterable[Iterable]) -> Response:
    return xlsx_sections(filename, ("Report", columns, rows))


def xlsx_sections(
    filename: str, *sections: tuple[str, Sequence[str], Iterable[Iterable]]
) -> Response:
    from openpyxl import Workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    book = Workbook()
    book.remove(book.active)
    for title, columns, rows in sections:
        sheet = book.create_sheet(title)
        sheet.append(columns)
        widths = [len(column) for column in columns]
        for number, values in enumerate(rows, start=2):
            for column, value in enumerate(values, start=1):
                if isinstance(value, date):
                    value = value.isoformat()
                if isinstance(value, str):
                    value = ILLEGAL_CHARACTERS_RE.sub("", value)
                cell = sheet.cell(number, column, value)
                if isinstance(value, str):
                    cell.data_type = "s"
                    if len(value) > 58 or "\n" in value:
                        cell.alignment = Alignment(wrap_text=True, vertical="top")
                widths[column - 1] = max(widths[column - 1], len(str(value or "")))
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="253A50")
        for index, width in enumerate(widths, start=1):
            sheet.column_dimensions[get_column_letter(index)].width = min(max(width + 2, 12), 58)
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
    buffer = io.BytesIO()
    book.save(buffer)
    return Response(
        buffer.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )
