"""Who an item belongs to (handover 7.4, Chunk 15)."""

from __future__ import annotations

from cadence.core.models import Record
from cadence.rules.config import MarketMap


def assignees(item: Record, markets: MarketMap) -> list[str]:
    """Engineers for the item's market, primary first. Empty if the market is unmapped.

    The caller decides whether these are assignees (engineer court) or watchers
    (vendor, permitting and authority courts).
    """
    return markets.engineers_for(item.market)
