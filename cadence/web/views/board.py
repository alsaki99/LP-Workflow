"""GET /board: one column per engineer, for managers (Planner-style)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from cadence.core.models import User
from cadence.web.deps import AppContext, ctx, require_role
from cadence.web.queries import BOARD_CARD_LIMIT, BOARD_COURTS, engineer_board
from cadence.web.rendering import render

router = APIRouter(include_in_schema=False)


def board_params(request: Request) -> tuple[str | None, str | None, bool]:
    """The filters from the address, cleaned: an unknown court is ignored."""
    q = request.query_params
    court = q.get("court", "").strip()
    market = q.get("market", "").strip()[:200]
    late = q.get("late", "").strip().lower() in ("1", "on", "true", "yes")
    return (court if court in BOARD_COURTS else None), (market or None), late


@router.get("/board")
def board_page(
    request: Request,
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    court, market, late = board_params(request)
    board = engineer_board(c.view(), c.cfg, court, market, late)
    return render(
        request,
        "board.html",
        {
            "board": board,
            "card_limit": BOARD_CARD_LIMIT,
            "courts": BOARD_COURTS,
            "court_labels": {
                "engineer": "With the engineer",
                "vendor": "With the vendor",
                "permitting": "With permitting",
                "authority": "With the authority",
            },
            "sel_court": court or "",
            "sel_market": market or "",
            "sel_late": late,
            "today": c.clock.today(),
        },
    )
