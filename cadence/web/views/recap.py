"""The exact period and scope linked from each engineer's recap."""

from __future__ import annotations

from datetime import timedelta
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request

from cadence.core.models import User
from cadence.digest.builder import recap_activity
from cadence.digest.runner import recap_window
from cadence.web.deps import AppContext, ctx, require_role
from cadence.web.queries import page_number, paginate
from cadence.web.rendering import render
from cadence.web.reporting import light_plan_csv, report_date, wants_csv, wants_xlsx, xlsx_response

router = APIRouter(include_in_schema=False)


def _hour_label(hour: int) -> str:
    return f"{hour % 12 or 12} {'AM' if hour < 12 else 'PM'}"


def _step_weekday(day, step: int):
    day += timedelta(days=step)
    while day.weekday() > 4:
        day += timedelta(days=step)
    return day


@router.get("/recap")
def recap(
    request: Request,
    day: str = "",
    engineer: str = "",
    user: User = Depends(require_role("engineer", "manager", "admin")),
    c: AppContext = Depends(ctx),
):
    view = c.view()
    if not view.workflow_owned:
        raise HTTPException(409, "The recorded recap requires initial-import mode.")
    cutoff = c.settings.digest_cutoff_hour
    now = c.clock.now()
    today = c.clock.today()
    if day:
        selected = report_date(day)
    else:
        # The window that is open now: today's, or the last weekday's over a weekend.
        selected = today if today.weekday() <= 4 else _step_weekday(today, -1)
    if selected is None or selected > today or selected.weekday() > 4:
        raise HTTPException(400, "Choose a weekday today or earlier.")
    start, end = recap_window(selected, cutoff)
    in_progress = end > now
    if in_progress:
        title = f"So far today (until {_hour_label(cutoff)})"
    elif selected == today:
        title = f"Today (closed at {_hour_label(cutoff)})"
    else:
        title = f"{selected.strftime('%A')} {selected.day} {selected.strftime('%b')} (closed at {_hour_label(cutoff)})"
    previous_day = _step_weekday(selected, -1)
    next_day = _step_weekday(selected, 1)
    team = None
    who = user
    seeing_all = user.sees_everything
    engineers = sorted(c.cfg.users.with_role("engineer"), key=lambda u: (u.name, u.id))
    if seeing_all:
        who = c.cfg.users.get(engineer) if engineer else None
        if engineer and (who is None or not who.has_role("engineer")):
            raise HTTPException(400, "Choose an engineer from the list.")
        if who is None:
            team = [dict(engineer=e, rows=recap_activity(e, view, (start, end))) for e in engineers]
            rows = [dict(r, engineer=t["engineer"]) for t in team for r in t["rows"]]
        else:
            rows = recap_activity(who, view, (start, end))
    else:
        rows = recap_activity(user, view, (start, end))
    if wants_csv(request):
        keys = dict.fromkeys(r["job"].job_key for r in rows)
        return light_plan_csv((view.effective[key] for key in keys), now, layout=c.cfg.layout)
    if wants_xlsx(request):
        return xlsx_response(
            "lp-flow-recap.xlsx",
            ("Engineer", "Job", "Event", "Reference", "Received Eastern", "Recorded Eastern"),
            (
                (
                    (r["engineer"].name if "engineer" in r else (who.name if who else "")),
                    r["job"].job_key,
                    r["label"],
                    r["reference"],
                    r["received_at"],
                    r["recorded_at"],
                )
                for r in rows
            ),
        )
    params = {"day": selected.isoformat() if day else ""}
    if seeing_all and engineer:
        params["engineer"] = engineer
    params = {k: v for k, v in params.items() if v}
    visible, page, pages = paginate(rows, page_number(request.query_params.get("page")))

    def link(target):
        query = {"day": target.isoformat()}
        if seeing_all and engineer:
            query["engineer"] = engineer
        return "/recap?" + urlencode(query)

    return render(
        request,
        "recap.html",
        dict(
            rows=visible,
            start=start,
            end=end,
            title=title,
            in_progress=in_progress,
            total=len(rows),
            params=params,
            page=page,
            pages=pages,
            team=team,
            seeing_all=seeing_all,
            who=who,
            engineers=engineers,
            previous_link=link(previous_day),
            previous_label=f"{previous_day.strftime('%A')} {previous_day.day} {previous_day.strftime('%b')}",
            next_link=link(next_day) if next_day <= today else "",
            next_label=f"{next_day.strftime('%A')} {next_day.day} {next_day.strftime('%b')}",
            team_link=(
                "/recap?" + urlencode({"day": selected.isoformat()})
                if seeing_all and engineer
                else ""
            ),
        ),
    )
