"""Admin: the people directory kept in the database, and the data back up / clear / restore page."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from cadence.core.models import User
from cadence.core.vocab import ROLES
from cadence.store import backup as bk
from cadence.store import people as people_store
from cadence.web.deps import AppContext, check_csrf, ctx, require_role
from cadence.web.rendering import render
from cadence.workflow import people as pp

router = APIRouter(include_in_schema=False)
log = logging.getLogger("cadence.people")
ADMIN = require_role("admin")


def _guard(c: AppContext) -> None:
    """These pages change the real directory and data; the synthetic demo workspace has neither."""
    if c.settings.demo_workspace:
        raise HTTPException(404)


def _people_context(c: AppContext, **extra) -> dict:
    with c.sessions() as s:
        stored = people_store.load_people(s)
    view = c.view()
    markets = view.base_markets or c.cfg.markets
    rows = []
    for p in sorted(stored.values(), key=lambda p: (not p.active, p.name.lower())):
        codes = sorted(
            code
            for code, m in markets.markets.items()
            if p.email in m.engineers or p.email in m.permitting
        )
        rows.append({"p": p, "markets": codes})
    return {
        "rows": rows,
        "from_config": not stored,
        "config_people": len(c.config.get().users.users) if not stored else 0,
        "roles": ROLES,
        "preview": None,
        "form_error": None,
        "edit": None,
        **extra,
    }


def _text(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")  # a CSV saved by Excel


@router.get("/admin/people")
def people_page(request: Request, user: User = Depends(ADMIN), c: AppContext = Depends(ctx)):
    _guard(c)
    return render(
        request, "people.html", _people_context(c, saved=request.query_params.get("saved"))
    )


@router.post("/admin/people/upload")
async def people_upload(
    request: Request,
    file: UploadFile = File(...),
    csrf: str = Form(""),
    user: User = Depends(ADMIN),
    c: AppContext = Depends(ctx),
):
    """Step one: read the file and show what would happen. Nothing is saved."""
    check_csrf(request, csrf)
    _guard(c)
    raw = await file.read(pp.MAX_BYTES + 1)
    text = _text(raw)
    return _preview(request, c, text, user)


def _preview(request, c: AppContext, text: str, user: User, status: int = 200):
    with c.sessions() as s:
        existing = people_store.load_people(s)
    preview = pp.parse_people_csv(text, existing)
    blocked = None
    if preview.ok and not pp.has_active_admin(pp.apply_rows(existing, preview.rows)):
        blocked = "The file would leave nobody who can sign in as an admin. Include an admin."
    log.info(
        "people csv checked rows=%d errors=%d",
        len(preview.rows),
        len(preview.errors),
    )
    return render(
        request,
        "people.html",
        _people_context(
            c,
            preview=preview,
            blocked=blocked,
            payload=text if preview.ok and not blocked else "",
            digest=preview.digest(),
        ),
        status if preview.ok and not blocked else 400,
    )


@router.post("/admin/people/confirm")
def people_confirm(
    request: Request,
    payload: str = Form(""),
    digest: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(ADMIN),
    c: AppContext = Depends(ctx),
):
    """Step two: read the same text again (the database may have changed) and save it."""
    check_csrf(request, csrf)
    _guard(c)
    with c.sessions() as s:
        existing = people_store.load_people(s)
    preview = pp.parse_people_csv(payload, existing)
    if not preview.ok or preview.digest() != digest:
        raise HTTPException(409, "The people changed since the preview. Upload the file again.")
    try:
        people_store.save_people(
            c.sessions,
            [r.person for r in preview.rows],
            preview.rows,
            "csv",
            user.id,
            c.clock.now(),
        )
    except people_store.WouldLockOut:
        raise HTTPException(400, "That would leave nobody who can sign in as an admin.") from None
    return RedirectResponse("/admin/people?saved=csv", status_code=303)


def _form_person(
    email: str, name: str, title: str, roles: list[str], vendor: str, active: bool = True
) -> pp.Person:
    return pp.Person(
        email=pp.clean(email, 255).lower(),
        name=pp.clean(name),
        roles=tuple(dict.fromkeys(r for r in roles if r)),
        title=pp.clean(title) or None,
        vendor=pp.clean(vendor) or None,
        active=active,
    )


@router.get("/admin/people/edit")
def people_edit(
    request: Request, email: str = "", user: User = Depends(ADMIN), c: AppContext = Depends(ctx)
):
    _guard(c)
    with c.sessions() as s:
        person = people_store.load_people(s).get(email.strip().lower())
    if person is None:
        raise HTTPException(404)
    return render(request, "people.html", _people_context(c, edit=person))


@router.post("/admin/people/save")
def people_save(
    request: Request,
    email: str = Form(""),
    name: str = Form(""),
    title: str = Form(""),
    roles: list[str] = Form(default=[]),
    vendor: str = Form(""),
    adding: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(ADMIN),
    c: AppContext = Depends(ctx),
):
    """Add a person, or save an edit as a new version."""
    check_csrf(request, csrf)
    _guard(c)
    person = _form_person(email, name, title, roles, vendor)
    with c.sessions() as s:
        existing = people_store.load_people(s)
    problems = pp.validate_person(person)
    if adding and person.email in existing:
        problems.append("email: that person is already in the list; edit them instead")
    if not adding and person.email not in existing:
        raise HTTPException(404)
    if not problems and not pp.has_active_admin({**existing, person.email: person}):
        problems.append("roles: this would leave nobody who can sign in as an admin")
    if problems:
        return render(
            request,
            "people.html",
            _people_context(c, form_error=problems, edit=None if adding else person, draft=person),
            400,
        )
    people_store.save_people(c.sessions, [person], [], "manual", user.id, c.clock.now())
    return RedirectResponse("/admin/people?saved=person", status_code=303)


@router.post("/admin/people/active")
def people_active(
    request: Request,
    email: str = Form(""),
    active: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(ADMIN),
    c: AppContext = Depends(ctx),
):
    """Deactivate or reactivate a person (a new version; the history stays)."""
    check_csrf(request, csrf)
    _guard(c)
    with c.sessions() as s:
        existing = people_store.load_people(s)
    person = existing.get(email.strip().lower())
    if person is None:
        raise HTTPException(404)
    wanted = pp.Person(
        person.email, person.name, person.roles, person.title, person.vendor, active == "1"
    )
    if not wanted.active and person.email == user.id:
        raise HTTPException(400, "You cannot deactivate yourself.")
    try:
        people_store.save_people(c.sessions, [wanted], [], "manual", user.id, c.clock.now())
    except people_store.WouldLockOut:
        raise HTTPException(400, "That would leave nobody who can sign in as an admin.") from None
    return RedirectResponse("/admin/people?saved=active", status_code=303)


# ---- back up, clear, restore -----------------------------------------------------------------


def _data_context(c: AppContext, **extra) -> dict:
    return {
        "backups": bk.list_backups(c.sessions),
        "real_data": c.settings.real_data,
        "error": None,
        **extra,
    }


@router.get("/admin/data")
def data_page(request: Request, user: User = Depends(ADMIN), c: AppContext = Depends(ctx)):
    _guard(c)
    return render(
        request, "data_admin.html", _data_context(c, done=request.query_params.get("done"))
    )


def _after_change(c: AppContext) -> None:
    c.config.invalidate()
    c.reader.invalidate()
    c.reader.view()


@router.post("/admin/data/clear")
async def data_clear(
    request: Request,
    confirm: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(ADMIN),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    _guard(c)
    if confirm.strip() != "CLEAR":
        return render(
            request,
            "data_admin.html",
            _data_context(c, error="Type CLEAR exactly to back up and clear. Nothing was changed."),
            400,
        )
    engine = c.sessions.kw["bind"]
    try:
        await run_in_threadpool(
            bk.backup_and_clear,
            engine,
            c.sessions,
            actor=user.id,
            now=c.clock.now(),
            backup_dir=c.settings.data_dir / "backups",
        )
    except bk.BackupError as e:
        return render(request, "data_admin.html", _data_context(c, error=str(e)), 400)
    _after_change(c)
    return RedirectResponse("/admin/data?done=cleared", status_code=303)


@router.post("/admin/data/restore")
async def data_restore(
    request: Request,
    name: str = Form(""),
    confirm: str = Form(""),
    csrf: str = Form(""),
    user: User = Depends(ADMIN),
    c: AppContext = Depends(ctx),
):
    check_csrf(request, csrf)
    _guard(c)
    if confirm.strip() != "RESTORE":
        return render(
            request,
            "data_admin.html",
            _data_context(
                c, error="Type RESTORE exactly to restore a backup. Nothing was changed."
            ),
            400,
        )
    engine = c.sessions.kw["bind"]
    try:
        await run_in_threadpool(
            bk.restore,
            engine,
            c.sessions,
            name.strip(),
            actor=user.id,
            now=c.clock.now(),
            backup_dir=c.settings.data_dir / "backups",
        )
    except bk.BackupError as e:
        return render(request, "data_admin.html", _data_context(c, error=str(e)), 400)
    _after_change(c)
    return RedirectResponse("/admin/data?done=restored", status_code=303)
