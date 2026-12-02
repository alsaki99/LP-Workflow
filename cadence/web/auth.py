"""Authentication seam (handover Chunk 19). SSO will be another AuthProvider."""

from __future__ import annotations

from typing import Protocol

from starlette.requests import Request

from cadence.core.models import User
from cadence.rules.config import UserDirectory

SESSION_USER = "uid"
TEST_USER_HEADER = "x-cadence-test-user"


class AuthProvider(Protocol):
    def current_user(self, request: Request) -> User | None:
        ...


class DevAuthProvider:
    """Pick a user from users.yaml on a login page. Refused in production."""

    login_page = True

    def __init__(self, users_fn):
        self._users = users_fn  # callable returning the current UserDirectory

    def users(self) -> UserDirectory:
        return self._users()

    def current_user(self, request: Request) -> User | None:
        uid = request.session.get(SESSION_USER)
        return self._users().get(uid) if uid else None


class NoAuthProvider:
    """Tests only: the user comes from a request header."""

    login_page = False

    def __init__(self, users_fn):
        self._users = users_fn

    def users(self) -> UserDirectory:
        return self._users()

    def current_user(self, request: Request) -> User | None:
        uid = request.headers.get(TEST_USER_HEADER)
        return self._users().get(uid) if uid else None
