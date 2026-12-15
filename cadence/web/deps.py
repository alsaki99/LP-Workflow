"""FastAPI dependencies: context, current user, roles, CSRF."""

from __future__ import annotations

import base64
import hmac
import secrets
from dataclasses import dataclass

from fastapi import Depends, Request
from sqlalchemy.orm import Session, sessionmaker

from cadence.core.clock import Clock
from cadence.core.models import User
from cadence.rules.config import AppConfig
from cadence.services import ConfigProvider, DataView, Reader
from cadence.settings import Settings


class LoginRequired(Exception):
    pass


class RoleRequired(Exception):
    def __init__(self, roles: tuple[str, ...]):
        self.roles = roles


class CsrfFailed(Exception):
    pass


class AccessDenied(Exception):
    """The person is signed in and has the right role, but this item is outside their markets."""

    def __init__(self, message: str):
        self.message = message


@dataclass
class AppContext:
    settings: Settings
    clock: Clock
    sessions: sessionmaker[Session]
    config: ConfigProvider
    reader: Reader
    auth: object
    files: object = None  # a cadence.files.FileStore

    @property
    def cfg(self) -> AppConfig:
        return self.config.get()

    def view(self) -> DataView:
        return self.reader.view()


def ctx(request: Request) -> AppContext:
    return request.app.state.ctx


def optional_user(request: Request, c: AppContext = Depends(ctx)) -> User | None:
    return c.auth.current_user(request)


def current_user(user: User | None = Depends(optional_user)) -> User:
    if user is None:
        raise LoginRequired()
    if not user.roles:
        raise RoleRequired(("any",))
    return user


def require_role(*roles: str):
    def dep(user: User = Depends(current_user)) -> User:
        if not user.has_role(*roles):
            raise RoleRequired(roles)
        return user

    return dep


def _session_token(request: Request) -> str:
    tok = request.session.get("csrf")
    if not tok:
        tok = secrets.token_urlsafe(32)
        request.session["csrf"] = tok
    return tok


def csrf_token(request: Request) -> str:
    """The token put into a form. It is masked with fresh random bytes on every render, so the page
    differs each time and compressing it (BREACH) cannot reveal the real token."""
    raw = _session_token(request).encode()
    mask = secrets.token_bytes(len(raw))
    masked = bytes(a ^ b for a, b in zip(raw, mask, strict=True))
    return base64.urlsafe_b64encode(mask + masked).decode().rstrip("=")


def check_csrf(request: Request, submitted: str | None) -> None:
    expected = request.session.get("csrf")
    if not expected or not submitted:
        raise CsrfFailed()
    try:
        blob = base64.urlsafe_b64decode(submitted + "=" * (-len(submitted) % 4))
    except (ValueError, TypeError):
        raise CsrfFailed() from None
    half = len(blob) // 2
    if half != len(expected.encode()) or len(blob) % 2:
        raise CsrfFailed()
    unmasked = bytes(a ^ b for a, b in zip(blob[:half], blob[half:], strict=True))
    if not hmac.compare_digest(unmasked, expected.encode()):
        raise CsrfFailed()
