"""The user directory kept in the database (pure functions, no I/O).

People are versions: the newest row per email is the person. `people.csv` columns:
email,name,title,roles,markets,vendor. `roles` and `markets` hold several values separated by `;`
(or `|`). A market is a code, optionally followed by `:primary` or `:backup` (engineers only):
`MKTA:primary;MKTB:backup;MKTC`. Uploading never removes a market link; use the Markets page."""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field, replace

from cadence.core.models import User
from cadence.core.vocab import ROLES
from cadence.rules.config import MarketMap, UserDirectory

MAX_ROWS = 2000
MAX_BYTES = 512 * 1024
MARKET_CODE = re.compile(r"[A-Z][A-Z0-9]{0,19}")
EMAIL = re.compile(r"[^@\s,;<>\"']+@[^@\s,;<>\"']+\.[^@\s,;<>\"']+")
REQUIRED = ("email", "name", "roles")
OPTIONAL = ("title", "markets", "vendor")
SEPARATORS = re.compile(r"[;|]")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


@dataclass(frozen=True)
class Person:
    email: str
    name: str
    roles: tuple[str, ...]
    title: str | None = None
    vendor: str | None = None
    active: bool = True

    def same_as(self, other: Person) -> bool:
        return (self.name, self.title, set(self.roles), self.vendor, self.active) == (
            other.name,
            other.title,
            set(other.roles),
            other.vendor,
            other.active,
        )


def mask(value: str) -> str:
    """For logs: enough to tell people apart, not enough to identify one."""
    local, _, domain = value.partition("@")
    return f"{local[:1]}***@{domain[:1]}***" if domain else f"{value[:1]}***"


def clean(value: object, limit: int = 200) -> str:
    return _CONTROL.sub("", str(value or "")).strip()[:limit]


def validate_person(person: Person) -> list[str]:
    """Problems with one person, in plain words (the same rules as users.yaml)."""
    problems = []
    if not EMAIL.fullmatch(person.email) or len(person.email) > 255:
        problems.append("email: needs a valid email address")
    if not person.name:
        problems.append("name: needed")
    if not person.roles:
        problems.append("roles: choose at least one")
    bad = [r for r in person.roles if r not in ROLES]
    if bad:
        problems.append(f"roles: unknown {', '.join(sorted(bad))} (use {', '.join(ROLES)})")
    if "vendor" in person.roles and not person.vendor:
        problems.append("vendor: the vendor role needs a vendor name")
    if person.vendor and "vendor" not in person.roles:
        problems.append("vendor: a vendor name needs the vendor role")
    return problems


def split_values(text: str) -> list[str]:
    return [p.strip() for p in SEPARATORS.split(text or "") if p.strip()]


def latest_people(versions) -> dict[str, Person]:
    """The newest version per email (`versions` are rows with id, email, name, ...)."""
    out: dict[str, Person] = {}
    for row in sorted(versions, key=lambda r: r.id):
        out[row.email] = Person(
            email=row.email,
            name=row.name,
            roles=tuple(r for r in (row.roles or "").split(",") if r),
            title=row.title or None,
            vendor=row.vendor or None,
            active=bool(row.active),
        )
    return out


def to_directory(people: dict[str, Person]) -> UserDirectory:
    return UserDirectory(
        users={
            p.email: User(
                id=p.email, name=p.name, roles=list(p.roles), vendor=p.vendor, title=p.title
            )
            for p in people.values()
            if p.active
        }
    )


def has_active_admin(people: dict[str, Person]) -> bool:
    return any(p.active and "admin" in p.roles for p in people.values())


@dataclass
class CsvRow:
    number: int  # the line in the file, counting the header as 1
    person: Person
    status: str  # new | update | unchanged
    markets: tuple[tuple[str, str], ...] = ()  # (code, "primary" | "backup" | "")


@dataclass
class CsvPreview:
    rows: list[CsvRow] = field(default_factory=list)
    errors: list[tuple[int, str]] = field(default_factory=list)  # (line, message)

    def count(self, status: str) -> int:
        return sum(1 for r in self.rows if r.status == status)

    @property
    def ok(self) -> bool:
        return not self.errors and bool(self.rows)

    def digest(self) -> str:
        """What confirming would do, so a changed database is noticed between preview and confirm."""
        return (
            "|".join(f"{r.number}:{r.status}:{len(r.markets)}" for r in self.rows)
            + f"#{len(self.errors)}"
        )


def parse_people_csv(text: str, existing: dict[str, Person]) -> CsvPreview:
    out = CsvPreview()
    if len(text.encode("utf-8", "ignore")) > MAX_BYTES:
        out.errors.append((1, "the file is too large (over 512 KB)"))
        return out
    text = text.lstrip("\ufeff")
    try:
        reader = csv.reader(io.StringIO(text))
        header = next(reader, None)
    except csv.Error as e:
        out.errors.append((1, f"not a readable CSV file ({e})"))
        return out
    if not header:
        out.errors.append((1, "the file is empty"))
        return out
    cols = [clean(h).lower() for h in header]
    unknown = [c for c in cols if c and c not in REQUIRED + OPTIONAL]
    missing = [c for c in REQUIRED if c not in cols]
    if missing or unknown or len(set(cols)) != len(cols):
        if missing:
            out.errors.append((1, f"missing column(s): {', '.join(missing)}"))
        if unknown:
            out.errors.append((1, f"unknown column(s): {', '.join(unknown)}"))
        if len(set(cols)) != len(cols):
            out.errors.append((1, "a column appears twice"))
        return out
    seen: dict[str, int] = {}
    try:
        for line, values in enumerate(reader, start=2):
            if not any(v.strip() for v in values):
                continue
            if len(out.rows) + len(out.errors) >= MAX_ROWS:
                out.errors.append((line, f"too many rows (the limit is {MAX_ROWS})"))
                break
            raw = dict(zip(cols, values, strict=False))
            if len(values) > len(cols):
                out.errors.append((line, "more values than columns (quote text containing commas)"))
                continue
            row, problems = _row(line, raw, existing)
            email = row.person.email if row else clean(raw.get("email")).lower()
            if email and email in seen:
                problems.append(f"email: already on line {seen[email]}")
            seen.setdefault(email, line)
            if problems:
                out.errors.extend((line, p) for p in problems)
            elif row:
                out.rows.append(row)
    except csv.Error as e:
        out.errors.append((reader.line_num, f"not a readable CSV file ({e})"))
    if not out.rows and not out.errors:
        out.errors.append((1, "the file has no people"))
    return out


def _row(line: int, raw: dict, existing: dict[str, Person]) -> tuple[CsvRow | None, list[str]]:
    person = Person(
        email=clean(raw.get("email"), 255).lower(),
        name=clean(raw.get("name")),
        roles=tuple(dict.fromkeys(r.lower() for r in split_values(clean(raw.get("roles"), 200)))),
        title=clean(raw.get("title")) or None,
        vendor=clean(raw.get("vendor")) or None,
    )
    problems = validate_person(person)
    markets: list[tuple[str, str]] = []
    for item in split_values(clean(raw.get("markets"), 1000)):
        code, _, tag = item.partition(":")
        code, tag = code.strip().upper(), tag.strip().lower()
        if not MARKET_CODE.fullmatch(code):
            problems.append(f"markets: '{code[:20]}' is not a market code (letters and digits)")
        elif tag not in ("", "primary", "backup"):
            problems.append(f"markets: {code} can be :primary or :backup, not :{tag[:20]}")
        elif tag == "primary" and "engineer" not in person.roles:
            problems.append(f"markets: only engineers can be primary ({code})")
        elif code in (c for c, _ in markets):
            problems.append(f"markets: {code} is listed twice")
        else:
            markets.append((code, tag))
    if markets and not {"engineer", "permitting"} & set(person.roles):
        problems.append("markets: only engineers and permitting members are linked to markets")
    if problems:
        return None, problems
    current = existing.get(person.email)
    if current is None:
        status = "new"
    elif current.same_as(person):
        status = "unchanged"
    else:
        status = "update"
    return CsvRow(line, person, status, tuple(markets)), []


def market_changes_for(base: MarketMap, rows: list[CsvRow]) -> list[dict]:
    """The Markets-page changes that give each person their markets. Adds markets that do not exist
    yet and links that are not there yet; never removes anything."""
    known = {code: (set(m.engineers), set(m.permitting)) for code, m in base.markets.items()}
    changes: list[dict] = []
    for row in rows:
        p = row.person
        for code, tag in row.markets:
            if code not in known:
                known[code] = (set(), set())
                changes.append({"kind": "market", "market": code, "name": code})
            engineers, permitting = known[code]
            for role, group in (("engineer", engineers), ("permitting", permitting)):
                if role not in p.roles:
                    continue
                if p.email not in group:
                    group.add(p.email)
                    changes.append(
                        {"kind": "link", "market": code, "person": p.email, "role": role}
                    )
                if role == "engineer" and tag == "primary":
                    changes.append(
                        {"kind": "primary", "market": code, "person": p.email, "role": role}
                    )
    return changes


def apply_rows(existing: dict[str, Person], rows: list[CsvRow]) -> dict[str, Person]:
    after = dict(existing)
    for row in rows:
        after[row.person.email] = replace(row.person, active=True)
    return after
