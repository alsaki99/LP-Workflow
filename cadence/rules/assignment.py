"""Who an item belongs to (handover 7.4, Chunk 15; the OSP Engineer column, December 2026)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from cadence.core.models import Record, User
from cadence.rules.config import MarketMap, UserDirectory

LIGHTPLAN, MARKET = "lightplan", "market"  # a manager's choice ("manager") is laid on later


def assignees(item: Record, markets: MarketMap) -> list[str]:
    """Engineers for the item's market, primary first. Empty if the market is unmapped.

    The caller decides whether these are assignees (engineer court) or watchers
    (vendor, permitting and authority courts).
    """
    return markets.engineers_for(item.market)


def _words(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def match_person(value: str | None, users: UserDirectory) -> User | None:
    """The person a Light Plan name stands for: exact email, then full name ignoring case and
    spacing, then 'Last, First'. None when nobody matches (or the name fits two people)."""
    if not value or not value.strip():
        return None
    text = _words(value)
    by_id = [u for u in users.users.values() if _words(u.id) == text]
    if len(by_id) == 1:
        return by_id[0]
    candidates = [text]
    if "," in text:
        last, _, first = text.partition(",")
        candidates.append(_words(f"{first} {last}"))
    for candidate in candidates:
        found = [u for u in users.users.values() if _words(u.name) == candidate]
        if len(found) == 1:
            return found[0]
    return None


@dataclass(frozen=True)
class OspMatch:
    person: str | None  # the engineer's id when the OSP Engineer column names a known engineer
    problem: str | None  # why it did not match, in words an admin can act on


def osp_engineer_for(item: Record, users: UserDirectory | None) -> OspMatch | None:
    """None when Light Plan names nobody (the market rule applies, no exception)."""
    name = (item.osp_engineer or "").strip()
    if not name or users is None:
        return None
    user = match_person(name, users)
    if user is None:
        return OspMatch(None, f"OSP Engineer '{name}' matches nobody in LP Flow")
    if not user.has_role("engineer"):
        return OspMatch(None, f"OSP Engineer '{name}' ({user.name}) is not an engineer in LP Flow")
    return OspMatch(user.id, None)
