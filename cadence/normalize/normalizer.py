"""Raw rows become typed Records (handover 6.2, Chunk 6). Never raises for bad data."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from cadence.core.clock import Clock
from cadence.core.models import DATE_FIELDS, DQIssue, Record
from cadence.core.vocab import BAD_DATE, DUPLICATE_OBJECTID, MISSING_REQUIRED_FIELD
from cadence.ingest.base import RawBatch
from cadence.rules.lightplan import DEFAULT_LAYOUT, LightPlanLayout

_NY = ZoneInfo("America/New_York")

# Source name -> Record field. Anything not listed maps to itself.
FIELD_MAP: dict[str, str] = {
    "permitname": "job_id",
    "permitstatus": "permit_status",
    "engineering_vendor": "vendor",
    "as_builts_recieved": "as_builts_received",
    "permitnumber": "permit_number",
    "permit_identifier": "permit_letter",
}
ROUTE_COLOR_COLUMNS = (
    "first_route_color",
    "second_route_color",
    "third_route_color",
    "fourth_route_color",
    "fifth_route_color",
)
REQUIRED = ("objectid", "job_id", "status", "permit_status", "market")
_SOURCE_NAME = {v: k for k, v in FIELD_MAP.items()}

_MDY = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})(?:[ T]\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AP]M)?)?$")
_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[ T].*)?$")


@dataclass
class NormalizeResult:
    records: list[Record] = field(default_factory=list)
    issues: list[DQIssue] = field(default_factory=list)


def blank_to_none(v: object) -> object:
    if v is None:
        return None
    if isinstance(v, str):
        s = v.replace("\x00", "").strip()  # Postgres cannot store NUL; it is never meaningful here
        return s or None
    return v


def parse_date(v: object) -> date | None:
    """MM/DD/YYYY or YYYY-MM-DD (an optional time part is ignored).

    Integer epoch milliseconds (ArcGIS JSON) are also accepted. Raises ValueError otherwise.
    """
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, int | float) and not isinstance(v, bool):
        if v > 10**11:  # epoch milliseconds
            return datetime.fromtimestamp(v / 1000, tz=UTC).astimezone(_NY).date()
        raise ValueError(f"number {v!r} is not a date")
    s = str(v).strip()
    if not s:
        return None
    m = _MDY.match(s)
    if m:
        mo, dd, yyyy = (int(x) for x in m.groups())
        return date(yyyy, mo, dd)
    m = _ISO.match(s)
    if m:
        yyyy, mo, dd = (int(x) for x in m.groups())
        return date(yyyy, mo, dd)
    raise ValueError(f"{s!r} is not MM/DD/YYYY or YYYY-MM-DD")


def _to_int(v: object) -> int | None:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    try:
        f = float(str(v).strip())
    except ValueError:
        return None
    return int(f) if f.is_integer() else None


def _to_float(v: object) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        return float(str(v).replace(",", "").strip())
    except ValueError:
        return None


def to_light_plan_row(record: Record, layout: LightPlanLayout | None = None) -> dict:
    """Serialize the normalized fields in the engineering editor's JSON format: exactly the layout's
    columns (config/lightplan.yaml), in order, under their keys."""
    layout = layout or DEFAULT_LAYOUT
    colors = dict(zip(ROUTE_COLOR_COLUMNS, record.route_colors, strict=False))
    row = {}
    for source in layout.keys:
        if source in ROUTE_COLOR_COLUMNS:
            row[source] = colors.get(source)
            continue
        if source == layout.engineer_column:
            row[source] = record.osp_engineer
            continue
        value = getattr(record, FIELD_MAP.get(source, source), None)
        if isinstance(value, date):
            value = value.strftime("%m/%d/%Y")
        elif isinstance(value, float) and not math.isfinite(value):
            value = None
        row[source] = value
    return row


def normalize(
    batch: RawBatch, clock: Clock, layout: LightPlanLayout | None = None
) -> NormalizeResult:
    """Map, clean and type every row. Bad rows and fields become issues, never exceptions."""
    del clock  # date-relative checks live in quality.check
    engineer_key = (layout or DEFAULT_LAYOUT).engineer_column
    result = NormalizeResult()
    for raw in batch.rows:
        row = {k.strip() if isinstance(k, str) else k: blank_to_none(v) for k, v in raw.items()}
        data: dict[str, object] = {}
        for src, value in row.items():
            if src in ROUTE_COLOR_COLUMNS:
                continue
            dst = FIELD_MAP.get(src, src)
            if dst == "as_builts_recieved":
                dst = "as_builts_received"
            if dst in Record.model_fields:
                data[dst] = value
        if engineer_key in row:
            data["osp_engineer"] = row[engineer_key]
        colors = [
            str(value) if (value := row.get(c)) is not None else None for c in ROUTE_COLOR_COLUMNS
        ]
        # Keep empty slots before any populated color so exports can restore the original columns.
        while colors and colors[-1] is None:
            colors.pop()
        data["route_colors"] = colors

        objectid = _to_int(data.get("objectid"))
        job_id = data.get("job_id")
        missing = [f for f in REQUIRED if data.get(f) is None]
        if data.get("objectid") is not None and objectid is None:
            missing.append("objectid")
        if missing:
            result.issues.append(
                DQIssue(
                    code=MISSING_REQUIRED_FIELD,
                    objectid=objectid,
                    job_id=str(job_id) if job_id is not None else None,
                    field=missing[0],
                    message=f"Missing required value: {', '.join(sorted(set(missing)))}",
                )
            )
            continue
        data["objectid"] = objectid

        for f in DATE_FIELDS:
            try:
                data[f] = parse_date(data.get(f))
            except ValueError as e:
                result.issues.append(
                    DQIssue(
                        code=BAD_DATE,
                        objectid=objectid,
                        job_id=str(job_id),
                        field=_SOURCE_NAME.get(f, f),
                        message=str(e),
                    )
                )
                data[f] = None
        data["total_distance_ft"] = _to_float(data.get("total_distance_ft"))

        for k, v in list(data.items()):
            if k in DATE_FIELDS or k in ("objectid", "total_distance_ft", "route_colors"):
                continue
            if v is not None and not isinstance(v, str):
                data[k] = str(v)
        result.records.append(Record(**data))
    _drop_repeated_objectids(result)
    return result


def _drop_repeated_objectids(result: NormalizeResult) -> None:
    """One export must not hold the same objectid twice (it is the key). Keep the newest row."""
    groups: dict[int, list[int]] = {}
    for i, r in enumerate(result.records):
        groups.setdefault(r.objectid, []).append(i)
    drop: set[int] = set()
    for oid, idxs in groups.items():
        if len(idxs) < 2:
            continue
        keep = max(idxs, key=lambda i: (result.records[i].last_edited_date or date.min, i))
        for i in idxs:
            if i != keep:
                drop.add(i)
                result.issues.append(
                    DQIssue(
                        code=DUPLICATE_OBJECTID,
                        objectid=oid,
                        job_id=result.records[i].job_id,
                        field="objectid",
                        message=f"objectid {oid} appears {len(idxs)} times; kept the most recently edited row",
                    )
                )
    if drop:
        result.records = [r for i, r in enumerate(result.records) if i not in drop]
