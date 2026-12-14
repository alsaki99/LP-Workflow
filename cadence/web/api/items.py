"""GET /api/items/{job_key} and GET /api/exceptions (handover Chunk 21)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from cadence.core.models import User
from cadence.web.deps import AppContext, ctx, current_user, require_role
from cadence.web.queries import Forbidden, NotFound, item_detail, list_exceptions

router = APIRouter(prefix="/api", tags=["items"])


@router.get("/items/{job_key:path}", summary="One item with the reason it is where it is")
def item(job_key: str, user: User = Depends(current_user), c: AppContext = Depends(ctx)):
    view = c.view()
    with c.sessions() as s:
        try:
            d = item_detail(s, user, view, c.cfg, job_key)
        except NotFound:
            raise HTTPException(404, "No such item") from None
        except Forbidden:
            raise HTTPException(403, "This item is outside your markets") from None
    it = d["effective"] if view.workflow_owned else d["item"]
    return {
        "job_key": d["work_item"].job_key,
        "work_item": d["work_item"].model_dump(mode="json"),
        "why": d["why"],
        "age_basis": d["age_basis_text"],
        "assignees": [{"id": i, "name": n} for i, n in d["assignees"]],
        "watchers": [{"id": i, "name": n} for i, n in d["watchers"]],
        "record": it.model_dump(mode="json", exclude={"engineering_notes", "redline_summary"}),
        "notes": {"engineering_notes": it.engineering_notes, "redline_summary": it.redline_summary},
        "superseded": [
            s
            | {
                "last_edited_date": s["last_edited_date"].isoformat()
                if s["last_edited_date"]
                else None
            }
            for s in d["superseded"]
        ],
        "events": [e.model_dump(mode="json") for e in d["events"]],
        "issues": [i.model_dump() for i in d["issues"]],
    }


@router.get("/exceptions", summary="Everything the pipeline could not place cleanly")
def exceptions(
    code: str | None = None,
    market: str | None = None,
    import_id: int | None = None,
    user: User = Depends(require_role("manager", "admin")),
    c: AppContext = Depends(ctx),
):
    view = c.view()
    with c.sessions() as s:
        rows = list_exceptions(s, view, code=code, market=market, import_id=import_id)
    return {"import_id": import_id or view.import_id, "total": len(rows), "items": rows}
