"""GET /manager (handover Chunk 25)."""

from __future__ import annotations

import json
from dataclasses import replace
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from cadence.core.models import User
from cadence.core.vocab import COURT_LABELS, COURTS
from cadence.normalize.normalizer import to_light_plan_row
from cadence.web.deps import AppContext, ctx, require_role
from cadence.web.queries import list_exceptions, manager_summary
from cadence.web.rendering import render
from cadence.web.reporting import choices, csv_sections, report_params, wants_csv
from cadence.web.views.completed import team_completed_work

router = APIRouter(include_in_schema=False)
GRID_COURTS = ("engineer", "vendor", "permitting", "authority", "on_hold", "needs_look", "done")


@router.get("/manager/light-plan.json")
def manager_light_plan_export(
    request: Request,
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    market = report_params(request, "market").get("market")
    items = sorted(c.view().effective.values(), key=lambda item: item.objectid)
    rows = [to_light_plan_row(item) for item in items if not market or item.market == market]
    name = c.clock.now().strftime("engineering_editor-%m-%d-%Y_%H_%M_%S.json")
    return Response(
        content=json.dumps(rows, indent=2, allow_nan=False) + "\n",
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/manager/completed")
def manager_completed_page(
    request: Request,
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    return team_completed_work(request, user, c)


@router.get("/manager")
def manager_page(
    request: Request,
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    view = c.view()
    params = report_params(request, "market")
    market = params.get("market")
    options = choices(w.market for w in view.work_items)
    if market:
        with c.sessions() as session:
            objectids = {r["objectid"] for r in list_exceptions(session, view, market=market)}
        view = replace(
            view,
            work_items=[w for w in view.work_items if w.market == market],
            stored_issues=[i for i in view.stored_issues if i.objectid in objectids],
            computed_issues=[i for i in view.computed_issues if i.objectid in objectids],
        )
    s = manager_summary(view, c.cfg)
    if wants_csv(request):
        return csv_sections(
            "lp-workflow-team.csv",
            (
                "Needs attention",
                ("Market", "Metric", "Count"),
                ((market, key.replace("_", " "), n) for key, n in s.attention.items()),
            ),
            (
                "Engineering route",
                ("Market", "Stage", "With", "Count", "Late", "Flagged", "Flag"),
                (
                    (
                        market,
                        r["label"],
                        r["owner"],
                        r["count"],
                        r["stale"],
                        r["flag_count"],
                        r["flag_text"],
                    )
                    for r in s.pipeline
                ),
            ),
            (
                "Route ownership",
                ("Market", "Stage", "With", "Count", "Late"),
                (
                    (market, r["label"], COURT_LABELS[x["court"]], x["count"], x["late"])
                    for r in s.pipeline
                    for x in r["by_court"]
                ),
            ),
            (
                "Engineers",
                (
                    "Market",
                    "Engineer",
                    "Actions",
                    "Late",
                    "Oldest days",
                    "Age is a minimum",
                    "Age unit",
                    "Waiting on others",
                ),
                (
                    (
                        market,
                        r.name,
                        r.actions,
                        r.stale,
                        r.oldest_days,
                        r.oldest_at_least,
                        "Business days" if r.oldest_business else "Calendar days",
                        r.waiting,
                    )
                    for r in s.engineers
                ),
            ),
            (
                "Vendors",
                (
                    "Market",
                    "Vendor",
                    "Count",
                    "Late",
                    "Oldest days",
                    "Age is a minimum",
                    "Age unit",
                ),
                (
                    (
                        market,
                        r["vendor"],
                        r["count"],
                        r["stale"],
                        r["oldest_days"],
                        r["oldest_at_least"],
                        "Business days" if r["oldest_business"] else "Calendar days",
                    )
                    for r in s.vendors
                ),
            ),
            (
                "Jobs by market",
                ("Market", "With", "Count"),
                (
                    (m, COURT_LABELS[key], n)
                    for m, courts in s.court_by_market.items()
                    for key, n in courts.items()
                ),
            ),
            (
                "Exceptions",
                ("Market", "Code", "Count"),
                ((market, code, n) for code, n in s.exceptions_by_code.items()),
            ),
        )
    return render(
        request,
        "manager.html",
        {
            "s": s,
            "grid_courts": GRID_COURTS,
            "all_courts": COURTS,
            "report_params": params,
            "report_fields": (("market", "Market", options),),
        },
    )


@router.get("/manager/engineer/{user_id}")
def engineer_page(
    user_id: str,
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    """Old address kept working: one engineer's list is the normal list, filtered."""
    from fastapi import HTTPException
    from fastapi.responses import RedirectResponse

    eng = c.cfg.users.get(user_id)
    if eng is None or "engineer" not in eng.roles:
        raise HTTPException(404)
    return RedirectResponse(f"/?{urlencode({'engineer': user_id})}", status_code=303)
