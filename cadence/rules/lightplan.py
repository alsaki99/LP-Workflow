"""The Light Plan export layout (config/lightplan.yaml): which columns, in which order, with which names.

Pure: parsing and header matching do no I/O. The layout is the one definition of the file LP Flow reads
and writes; nothing else in the code lists the columns."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

COLUMN_TYPES = ("text", "number", "date")
REQUIRED_KEYS: tuple[str, ...] = ("objectid", "permitname", "status", "permitstatus", "market")
# Columns older exports carried that today's Light Plan layout does not. They are still read (never
# required, never reported as unknown) so an old file imports; exports no longer write them.
LEGACY_KEYS: tuple[str, ...] = ("customer_ntp", "as_builts_recieved")
DEFAULT_ENGINEER_KEY = "osp_engineer"


def fold(name: object) -> str:
    """Case, spaces and punctuation are ignored when matching a heading: 'Width (in)' == 'width_in'."""
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


@dataclass(frozen=True)
class Column:
    key: str
    label: str
    type: str = "text"


@dataclass(frozen=True)
class LightPlanLayout:
    columns: tuple[Column, ...]
    engineer_column: str = DEFAULT_ENGINEER_KEY
    csv_header: str = (
        "key"  # what the CSV export's first row holds: the key or the Light Plan label
    )
    _lookup: dict = field(default_factory=dict, compare=False, repr=False)

    def __post_init__(self) -> None:
        lookup: dict[str, str] = {}
        for c in self.columns:  # a label never steals another column's key
            lookup.setdefault(fold(c.label), c.key)
        for c in self.columns:
            lookup[fold(c.key)] = c.key
        for key in LEGACY_KEYS:
            lookup.setdefault(fold(key), key)
        lookup.setdefault(fold("as_builts_received"), "as_builts_recieved")  # the spelling LP lacks
        object.__setattr__(self, "_lookup", lookup)

    @property
    def keys(self) -> tuple[str, ...]:
        return tuple(c.key for c in self.columns)

    @property
    def header(self) -> tuple[str, ...]:
        return self.labels if self.csv_header == "label" else self.keys

    @property
    def labels(self) -> tuple[str, ...]:
        return tuple(c.label for c in self.columns)

    def label_of(self, key: str) -> str:
        return next((c.label for c in self.columns if c.key == key), key)

    def key_for(self, heading: object) -> str | None:
        """The key a file heading stands for (key or label), or None when it is not a known column."""
        return self._lookup.get(fold(heading))

    def is_legacy(self, key: str) -> bool:
        return key in LEGACY_KEYS and key not in self.keys

    @property
    def count(self) -> int:
        return len(self.columns)


def parse_layout(data: object) -> tuple[LightPlanLayout | None, list[str]]:
    problems: list[str] = []
    if not isinstance(data, dict) or not isinstance(data.get("columns"), list):
        return None, ["lightplan.yaml must have a 'columns' list"]
    extra = set(data) - {"columns", "engineer_column", "csv_header"}
    if extra:
        problems.append(f"lightplan.yaml: unknown keys {sorted(extra)}")
    columns: list[Column] = []
    seen_keys: set[str] = set()
    seen_labels: set[str] = set()
    for i, c in enumerate(data["columns"], start=1):
        if not isinstance(c, dict) or not c.get("key") or not c.get("label"):
            problems.append(f"lightplan.yaml column #{i}: needs a key and a label")
            continue
        key, label = str(c["key"]).strip(), str(c["label"]).strip()
        kind = str(c.get("type") or "text")
        if set(c) - {"key", "label", "type"}:
            problems.append(
                f"lightplan.yaml column {key}: unknown keys {sorted(set(c) - {'key', 'label', 'type'})}"
            )
        if kind not in COLUMN_TYPES:
            problems.append(
                f"lightplan.yaml column {key}: type must be one of {', '.join(COLUMN_TYPES)}"
            )
        if key in seen_keys:
            problems.append(f"lightplan.yaml column {key}: listed twice")
        if fold(label) in seen_labels:
            problems.append(f"lightplan.yaml column {key}: label '{label}' is used twice")
        seen_keys.add(key)
        seen_labels.add(fold(label))
        columns.append(Column(key, label, kind))
    for key in REQUIRED_KEYS:
        if key not in seen_keys:
            problems.append(f"lightplan.yaml: the required column '{key}' is missing")
    engineer = str(data.get("engineer_column") or DEFAULT_ENGINEER_KEY)
    if engineer not in seen_keys:
        problems.append(f"lightplan.yaml: engineer_column '{engineer}' is not one of the columns")
    header = str(data.get("csv_header") or "key")
    if header not in ("key", "label"):
        problems.append("lightplan.yaml: csv_header must be 'key' or 'label'")
    if problems:
        return None, problems
    return LightPlanLayout(tuple(columns), engineer, header), []


def _default() -> LightPlanLayout:
    """The built-in copy of config/lightplan.yaml, used only when a caller has no configuration (tests,
    the synthetic generators). tests/test_lightplan_layout.py keeps it identical to the file."""
    rows = (
        ("objectid", "Object ID", "number"),
        ("permitname", "Permit Name", "text"),
        ("status", "Engineering Status", "text"),
        ("permitstatus", "Permit Status", "text"),
        ("engineering_vendor", "Engineering Vendor", "text"),
        ("osp_engineer", "OSP Engineer", "text"),
        ("cx_pm_name", "CX PM Name", "text"),
        ("cx_cm_name", "CX CM Name", "text"),
        ("engineering_notes", "Engineering Notes", "text"),
        ("redline_summary", "Redline Summary", "text"),
        ("received_conduit_package", "Received Conduit Package", "text"),
        ("received_conduit_package_details", "Received Conduit Package Details", "text"),
        ("engineering_in_progress", "Engineering In Progress", "date"),
        ("for_engineering_received", "Forecasted Engineering Received", "date"),
        ("engineering_received", "Engineering Received", "date"),
        ("internal_redline", "Internal Redline", "date"),
        ("engineering_approved", "Engineering Approved", "date"),
        ("engineering_on_hold", "Engineering On Hold Date", "date"),
        ("engineering_cancelled", "Engineering Canceled Date", "date"),
        ("estimated_issued", "Estimated Permit Issued", "date"),
        ("design_change_proposed", "Design Change Proposed", "date"),
        ("total_distance_ft", "Total Distance (ft)", "number"),
        ("engineering_version", "Engineering Version", "text"),
        ("build_type", "Build Type", "text"),
        ("ug_route_type", "UG Route Type", "text"),
        ("conduit_count", "Conduit Count", "number"),
        ("depth_in", "Depth (in)", "number"),
        ("width", "Width (in)", "number"),
        ("market", "First Market", "text"),
        ("project", "First Project", "text"),
        ("municipality", "Permitting Agency", "text"),
        ("segment", "First Segment", "text"),
        ("section", "First Section", "text"),
        ("permitnumber", "Permit Number", "text"),
        ("permit_identifier", "Permit Identifier", "text"),
        ("related_section", "Related Section (First Tenant)", "text"),
        ("first_route_color", "First Route Color", "text"),
        ("second_route_color", "Second Route Color", "text"),
        ("third_route_color", "Third Route Color", "text"),
        ("fourth_route_color", "Fourth Route Color", "text"),
        ("fifth_route_color", "fifth Route Color", "text"),
        ("creator", "Created User", "text"),
        ("created_date", "Created Date", "date"),
        ("editor", "Last Editor", "text"),
        ("last_edited_date", "Last Edited Date", "date"),
    )
    return LightPlanLayout(tuple(Column(*r) for r in rows), DEFAULT_ENGINEER_KEY)


DEFAULT_LAYOUT: LightPlanLayout = _default()
