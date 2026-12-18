"""Load and validate config/*.yaml (handover 7.3, 7.4, Chunk 13).

Validation collects every problem instead of stopping at the first one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, time
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from cadence.core.models import DATE_FIELDS, User
from cadence.core.vocab import COURTS, ROLES
from cadence.rules.lightplan import DEFAULT_LAYOUT, LightPlanLayout, parse_layout

_AGE_BASIS_RE = re.compile(r"^(none|first_seen_in_state|field:([a-z_]+))$")


class ConfigError(ValueError):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("; ".join(problems))


class RuleWhen(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: list[str] | None = None
    status_not: list[str] | None = None
    permit_status: list[str] | None = None
    permit_status_not: list[str] | None = None
    blank: list[str] | None = None  # extension: record date fields that must be empty


class RuleSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    when: RuleWhen = RuleWhen()
    court: str
    action: str
    age_basis: str = "none"
    stale_days: int | None = None
    age_unit: Literal["calendar_days", "business_days"] | None = None  # overrides the file default
    note: str | None = None

    @field_validator("court")
    @classmethod
    def _court(cls, v: str) -> str:
        if v not in COURTS:
            raise ValueError(f"unknown court '{v}'")
        return v

    @field_validator("age_basis")
    @classmethod
    def _basis(cls, v: str) -> str:
        m = _AGE_BASIS_RE.match(v)
        if not m or (m.group(2) and m.group(2) not in DATE_FIELDS):
            raise ValueError(f"malformed age_basis '{v}'")
        return v


class IntakeRules(BaseModel):
    """Who may record outside events and when a receipt date needs a manager's eye. Business
    choices, so they live here and not in code (docs/QUESTIONS.md lists what is still open)."""

    model_config = ConfigDict(extra="forbid")
    engineer_records_deliveries: bool = True  # the job's responsible engineer may record receipts
    # Who may record permit events that happen outside LP Flow, besides managers, permitting and
    # the authority: any engineer who can see the job, and/or the job's own vendor.
    permit_events_recorded_by: list[str] = ["engineer", "vendor"]
    flag_receipt_older_than_days: int = 5  # an older receipt is recorded but flagged for a manager
    # After an authority rejection the engineer may record "refiled, fixed in house" (a required
    # correction note) instead of a send-back, new revision and re-approval (docs/QUESTIONS.md).
    allow_inhouse_refile: bool = False
    # What an as-builts receipt can contain (the "what arrived" choices on the as-builts form).
    as_builts_contents: list[str] = ["As-builts", "GDB", "As-builts and GDB"]

    @field_validator("as_builts_contents")
    @classmethod
    def _contents(cls, v: list[str]) -> list[str]:
        v = [x.strip() for x in v if x and x.strip()]
        if not v or len(set(v)) != len(v) or any(". " in x for x in v):
            raise ValueError("give at least one distinct choice, without '. ' inside it")
        return v

    @field_validator("permit_events_recorded_by")
    @classmethod
    def _recorders(cls, v: list[str]) -> list[str]:
        bad = sorted(set(v) - {"engineer", "vendor"})
        if bad:
            raise ValueError(f"unknown roles {bad}; use engineer and/or vendor")
        return v

    @field_validator("flag_receipt_older_than_days")
    @classmethod
    def _days(cls, v: int) -> int:
        if not 1 <= v <= 365:
            raise ValueError("must be between 1 and 365")
        return v


CONSTRUCTION_STATES = (
    "in_construction",
    "closeout_ready",
    "field_review",
    "refile_ready",
    "refile_submitted",
)
CONSTRUCTION_ROUTES = ("resume", "refile", "ask")


class ConstructionReason(BaseModel):
    """A reason category for a field change, and how its engineering review may be routed: `resume`
    (straight back to construction), `refile` (a supplement goes back to permitting) or `ask` (the
    engineer must choose, because the category does not settle it)."""

    model_config = ConfigDict(extra="forbid")
    id: str
    label: str
    route: Literal["resume", "refile", "ask"] = "ask"

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", v):
            raise ValueError("a reason id is lower-case letters, digits and underscores")
        return v


class ConstructionState(BaseModel):
    """Who holds a construction state and what is needed next (shown on lists, board and workload)."""

    model_config = ConfigDict(extra="forbid")
    court: str
    action: str
    stale_days: int | None = None  # None: no clock, the job is never late in this state
    age_unit: Literal["calendar_days", "business_days"] = "calendar_days"

    @field_validator("court")
    @classmethod
    def _court(cls, v: str) -> str:
        if v not in COURTS:
            raise ValueError(f"unknown court '{v}'")
        return v


def _default_reasons() -> list[ConstructionReason]:
    return [
        ConstructionReason(id="redesign", label="Redesign", route="ask"),
        ConstructionReason(id="supplement", label="Supplement", route="refile"),
        ConstructionReason(id="addendum", label="Addendum", route="resume"),
        ConstructionReason(id="other", label="Other", route="ask"),
    ]


def _default_states() -> dict[str, ConstructionState]:
    return {
        "in_construction": ConstructionState(
            court="engineer",
            action="Construction in progress: record a field change or the as-built receipt",
            stale_days=180,
        ),
        "closeout_ready": ConstructionState(
            court="engineer",
            action="As-builts received: confirm closeout",
            stale_days=5,
            age_unit="business_days",
        ),
        "field_review": ConstructionState(
            court="engineer",
            action="Review the field change",
            stale_days=2,
            age_unit="business_days",
        ),
        "refile_ready": ConstructionState(
            court="permitting", action="Submit the supplement for permitting", stale_days=7
        ),
        "refile_submitted": ConstructionState(
            court="authority", action="Awaiting authority decision on the supplement", stale_days=45
        ),
    }


class ConstructionRules(BaseModel):
    """Construction and post-issuance rework (docs/implementation/07-construction.md). Business
    choices that are still open live here, never in code (docs/QUESTIONS.md)."""

    model_config = ConfigDict(extra="forbid")
    enabled: bool = True
    engineer_records: bool = True  # the job's responsible engineer may record construction events
    reasons: list[ConstructionReason] = _default_reasons()
    states: dict[str, ConstructionState] = _default_states()
    # What counts as evidence to close out a cycle: `receipt_in_cycle` needs an as-built receipt
    # entered and dated after the cycle began (an older receipt never closes a new cycle);
    # `explicit` needs nothing more than the explicit closeout action.
    closeout_evidence: Literal["receipt_in_cycle", "explicit"] = "receipt_in_cycle"
    # Where a rejected supplement goes: back to engineering review, or straight back to construction.
    supplement_rejected_goes_to: Literal["field_review", "resume"] = "field_review"

    @field_validator("reasons")
    @classmethod
    def _reasons(cls, v: list[ConstructionReason]) -> list[ConstructionReason]:
        ids = [r.id for r in v]
        if not ids:
            raise ValueError("list at least one reason category")
        if len(set(ids)) != len(ids):
            raise ValueError("a reason category is listed twice")
        return v

    @field_validator("states")
    @classmethod
    def _states(cls, v: dict[str, ConstructionState]) -> dict[str, ConstructionState]:
        unknown = sorted(set(v) - set(CONSTRUCTION_STATES))
        if unknown:
            raise ValueError(f"unknown construction state(s) {unknown}")
        return _default_states() | v

    def reason(self, reason_id: str | None) -> ConstructionReason | None:
        return next((r for r in self.reasons if r.id == reason_id), None)

    def route_for(self, reason_id: str | None) -> str:
        r = self.reason(reason_id)
        return r.route if r else "ask"


class GdbRules(BaseModel):
    """The GDB clock: a vendor obligation that runs beside permitting and construction. It starts when
    the permit is approved and never changes who holds the job on the main route."""

    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    due_after_permit_approval: int = 7
    unit: Literal["calendar_days", "business_days"] = "calendar_days"
    owner: Literal["vendor"] = "vendor"
    # Which "what arrived" choices on the as-builts form clear it.
    receipt_contents: list[str] = ["GDB", "As-builts and GDB"]
    # Permits approved before this day start no clock (so history does not arrive as "late").
    start_from: date | None = None

    @field_validator("due_after_permit_approval")
    @classmethod
    def _days(cls, v: int) -> int:
        if v < 1 or v > 365:
            raise ValueError("give the number of days GDBs are due after approval, 1 to 365")
        return v

    @field_validator("receipt_contents")
    @classmethod
    def _contents(cls, v: list[str]) -> list[str]:
        v = [x.strip() for x in v if x and x.strip()]
        if not v:
            raise ValueError("name at least one as-builts choice that counts as a GDB receipt")
        return v


class RulesHeader(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int
    default_stale_days: int = 30
    age_unit: Literal["calendar_days", "business_days"] = "calendar_days"
    holidays: list[date] = []
    # When a business day ends (America/New_York, "HH:MM"). A business-day clock is due at this time on
    # its last day and late from then on (docs/DECISIONS.md, 2026-12-17).
    business_day_ends: str = "17:00"
    emit_removed_events: bool = True
    intake: IntakeRules = IntakeRules()
    construction: ConstructionRules = ConstructionRules()
    gdb: GdbRules = GdbRules()
    rules: list[dict]

    @field_validator("business_day_ends")
    @classmethod
    def _ends(cls, v: str) -> str:
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(v)):
            raise ValueError('write the end of the business day as "HH:MM", for example "17:00"')
        return str(v)

    @property
    def business_day_ends_time(self) -> time:
        h, m = self.business_day_ends.split(":")
        return time(int(h), int(m))


def parse_rules(data: object) -> tuple[RulesHeader | None, list[RuleSpec], list[str]]:
    problems: list[str] = []
    if not isinstance(data, dict):
        return None, [], ["rules.yaml must be a mapping"]
    try:
        header = RulesHeader(**data)
    except ValidationError as e:
        return None, [], [f"rules.yaml: {_fmt(e)}"]
    specs: list[RuleSpec] = []
    seen: set[str] = set()
    for i, raw in enumerate(header.rules):
        rid = raw.get("id", f"#{i + 1}") if isinstance(raw, dict) else f"#{i + 1}"
        if not isinstance(raw, dict):
            problems.append(f"rule {rid}: must be a mapping")
            continue
        if rid in seen:
            problems.append(f"rule {rid}: duplicate rule id")
        seen.add(rid)
        try:
            specs.append(RuleSpec(**raw))
        except ValidationError as e:
            problems.append(f"rule {rid}: {_fmt(e)}")
    for spec in specs:
        for f in spec.when.blank or []:
            if f not in DATE_FIELDS:
                problems.append(f"rule {spec.id}: 'blank' names unknown date field '{f}'")
    return header, specs, problems


def _fmt(e: ValidationError) -> str:
    parts = []
    for err in e.errors():
        loc = ".".join(str(x) for x in err["loc"])
        msg = err["msg"].removeprefix("Value error, ")
        parts.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(parts)


@dataclass(frozen=True)
class Market:
    code: str
    name: str
    region: str | None
    engineers: tuple[str, ...]  # first is primary
    permitting: tuple[str, ...] = ()  # permitting members for the market (several allowed)


@dataclass
class MarketMap:
    markets: dict[str, Market] = field(default_factory=dict)

    def engineers_for(self, code: str) -> list[str]:
        m = self.markets.get(code)
        return list(m.engineers) if m else []

    def markets_for(self, user_id: str) -> set[str]:
        return {c for c, m in self.markets.items() if user_id in m.engineers}

    def permitting_for(self, code: str) -> list[str]:
        m = self.markets.get(code)
        return list(m.permitting) if m else []

    def markets_for_permitting(self, user_id: str) -> set[str]:
        return {c for c, m in self.markets.items() if user_id in m.permitting}

    def region_of(self, code: str) -> str | None:
        m = self.markets.get(code)
        return m.region if m else None


@dataclass
class UserDirectory:
    users: dict[str, User] = field(default_factory=dict)

    def get(self, user_id: str) -> User | None:
        return self.users.get(user_id)

    def with_role(self, role: str) -> list[User]:
        return [u for u in self.users.values() if role in u.roles]


def parse_markets(data: object) -> tuple[MarketMap, list[str]]:
    problems: list[str] = []
    mm = MarketMap()
    if not isinstance(data, dict) or not isinstance(data.get("markets"), list):
        return mm, ["markets.yaml must have a 'markets' list"]
    for i, m in enumerate(data["markets"]):
        if not isinstance(m, dict) or not m.get("code"):
            problems.append(f"market #{i + 1}: needs a code")
            continue
        code = str(m["code"])
        extra = set(m) - {"code", "name", "region", "engineers", "permitting"}
        if extra:
            problems.append(f"market {code}: unknown keys {sorted(extra)}")
        if code in mm.markets:
            problems.append(f"market {code}: duplicate code")
        engineers = m.get("engineers") or []
        if not isinstance(engineers, list):
            problems.append(f"market {code}: engineers must be a list")
            engineers = []
        permitting = m.get("permitting") or []
        if not isinstance(permitting, list):
            problems.append(f"market {code}: permitting must be a list")
            permitting = []
        mm.markets[code] = Market(
            code=code,
            name=str(m.get("name") or code),
            region=m.get("region"),
            engineers=tuple(str(e) for e in engineers),
            permitting=tuple(str(p) for p in permitting),
        )
    return mm, problems


def parse_users(data: object) -> tuple[UserDirectory, list[str]]:
    problems: list[str] = []
    ud = UserDirectory()
    if not isinstance(data, dict) or not isinstance(data.get("users"), list):
        return ud, ["users.yaml must have a 'users' list"]
    for i, u in enumerate(data["users"]):
        if not isinstance(u, dict) or not u.get("id"):
            problems.append(f"user #{i + 1}: needs an id")
            continue
        uid = str(u["id"])
        roles = u.get("roles") or []
        bad = [r for r in roles if r not in ROLES]
        if bad:
            problems.append(f"user {uid}: unknown roles {bad}")
        if uid in ud.users:
            problems.append(f"user {uid}: duplicate id")
        vendor = str(u.get("vendor") or "").strip() or None
        if "vendor" in roles and not vendor:
            problems.append(f"user {uid}: vendor role needs a vendor name")
        if vendor and "vendor" not in roles:
            problems.append(f"user {uid}: vendor name requires the vendor role")
        title = str(u.get("title") or "").strip() or None
        ud.users[uid] = User(
            id=uid, name=str(u.get("name") or uid), roles=list(roles), vendor=vendor, title=title
        )
    return ud, problems


def cross_check(markets: MarketMap, users: UserDirectory) -> list[str]:
    problems = []
    for m in markets.markets.values():
        for e in m.engineers:
            u = users.get(e)
            if u is None:
                problems.append(f"market {m.code}: engineer {e} is not in users.yaml")
            elif "engineer" not in u.roles:
                problems.append(f"market {m.code}: {e} does not have the engineer role")
        for p in m.permitting:
            u = users.get(p)
            if u is None:
                problems.append(f"market {m.code}: permitting member {p} is not in users.yaml")
            elif "permitting" not in u.roles:
                problems.append(f"market {m.code}: {p} does not have the permitting role")
    return problems


def _load_yaml(path: Path, problems: list[str]) -> object:
    if not path.exists():
        problems.append(f"{path.name}: file not found in {path.parent}")
        return None
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        problems.append(f"{path.name}: not valid YAML ({e})")
        return None


@dataclass
class AppConfig:
    rules: object  # RuleSet; typed loosely to avoid an import cycle
    markets: MarketMap
    users: UserDirectory
    lesson_tags: list[str]
    reasons: dict[str, list[str]] = field(default_factory=dict)  # config/reasons.yaml
    kpis: dict = field(default_factory=dict)  # config/kpis.yaml, checked by parse_kpis
    layout: LightPlanLayout = DEFAULT_LAYOUT  # config/lightplan.yaml: the Light Plan columns


KPI_DEFAULTS = {"review_days": 2, "return_days": 2, "weeks": 12, "periods": [7, 30, 90, 365]}


def parse_kpis(data: object) -> tuple[dict, list[str]]:
    """config/kpis.yaml: targets for the Team performance page. Optional; defaults above."""
    out = dict(KPI_DEFAULTS)
    if data is None:
        return out, []
    if not isinstance(data, dict):
        return out, ["kpis.yaml must be a mapping"]
    problems = []
    for key, value in data.items():
        if key not in KPI_DEFAULTS:
            problems.append(f"kpis.yaml: unknown key '{key}'")
        elif key == "periods":
            if not (
                isinstance(value, list)
                and value
                and all(isinstance(v, int) and 1 <= v <= 3650 for v in value)
            ):
                problems.append("kpis.yaml: periods must be a list of days between 1 and 3650")
            else:
                out[key] = sorted(set(value))
        elif not isinstance(value, int) or not 1 <= value <= (104 if key == "weeks" else 60):
            problems.append(f"kpis.yaml: {key} must be a whole number in range")
        else:
            out[key] = value
    return out, problems


# `needs_manager` is not a form: it lists which `on_list` reasons put a job on the manager's To-do.
REASON_PURPOSES = ("on_list", "approve", "send_back", "reopen", "reassign", "flag", "needs_manager")


def parse_reasons(data: object) -> tuple[dict[str, list[str]], list[str]]:
    """config/reasons.yaml: a list of built-in reasons per purpose. The file is optional."""
    out: dict[str, list[str]] = {p: [] for p in REASON_PURPOSES}
    if data is None:
        return out, []
    if not isinstance(data, dict):
        return out, ["reasons.yaml must be a mapping of purpose to a list of reasons"]
    problems = []
    for key, value in data.items():
        if key not in REASON_PURPOSES:
            problems.append(
                f"reasons.yaml: unknown purpose '{key}' (use {', '.join(REASON_PURPOSES)})"
            )
            continue
        if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
            problems.append(f"reasons.yaml: '{key}' must be a list of non-empty text")
            continue
        if len(set(value)) != len(value):
            problems.append(f"reasons.yaml: '{key}' lists a reason twice")
        out[key] = [v.strip() for v in value]
    return out, problems


def check_config(config_dir: Path) -> list[str]:
    """Return every problem found. Empty means OK."""
    try:
        load_config(config_dir)
    except ConfigError as e:
        return e.problems
    return []


def load_config(config_dir: Path) -> AppConfig:
    from cadence.rules.engine import RuleSet

    config_dir = Path(config_dir)
    problems: list[str] = []
    rules_data = _load_yaml(config_dir / "rules.yaml", problems)
    markets_data = _load_yaml(config_dir / "markets.yaml", problems)
    users_data = _load_yaml(config_dir / "users.yaml", problems)
    tags_data = _load_yaml(config_dir / "lesson_tags.yaml", problems)
    reasons_path = config_dir / "reasons.yaml"
    reasons_data = _load_yaml(reasons_path, problems) if reasons_path.exists() else None
    kpis_path = config_dir / "kpis.yaml"
    kpis_data = _load_yaml(kpis_path, problems) if kpis_path.exists() else None

    header, specs, p = parse_rules(rules_data) if rules_data is not None else (None, [], [])
    problems += p
    markets, p = parse_markets(markets_data) if markets_data is not None else (MarketMap(), [])
    problems += p
    users, p = parse_users(users_data) if users_data is not None else (UserDirectory(), [])
    problems += p
    problems += cross_check(markets, users)
    tags: list[str] = []
    if isinstance(tags_data, dict) and isinstance(tags_data.get("tags"), list):
        tags = [str(t) for t in tags_data["tags"]]
    elif tags_data is not None:
        problems.append("lesson_tags.yaml must have a 'tags' list")
    reasons, p = parse_reasons(reasons_data)
    problems += p
    kpis, p = parse_kpis(kpis_data)
    problems += p
    layout = DEFAULT_LAYOUT  # a config folder written before lightplan.yaml existed keeps working
    layout_path = config_dir / "lightplan.yaml"
    if layout_path.exists():
        parsed, p = parse_layout(_load_yaml(layout_path, problems))
        problems += p
        layout = parsed or layout
    if problems:
        raise ConfigError(problems)
    assert header is not None
    return AppConfig(RuleSet(header, specs), markets, users, tags, reasons, kpis, layout)
