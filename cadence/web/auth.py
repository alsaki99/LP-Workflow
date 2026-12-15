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


class DirectoryAuthProvider:
    """Use a verified identity from the configured provider and roles from the local directory."""

    def __init__(self, provider: AuthProvider, users_fn):
        self._provider = provider
        self._users = users_fn

    def current_user(self, request: Request) -> User | None:
        identity = self._provider.current_user(request)
        return self._users().get(identity.id) if identity else None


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


class DemoAuthProvider(DevAuthProvider):
    """Fixed synthetic personas for the isolated hosted demo."""

    PERSONAS = (
        ("admin.one@example.com", "admin"),
        ("engineer.one@example.com", "engineer"),
        ("manager.one@example.com", "manager"),
        ("permit.one@example.com", "permitting"),
        ("vendor.one@example.com", "vendor"),
    )

    def users(self) -> UserDirectory:
        configured = self._users()
        personas = {
            uid: user
            for uid, role in self.PERSONAS
            if (user := configured.get(uid)) is not None and user.has_role(role)
        }
        # the invented seed team (seed/config) has no fixed personas: offer every member
        return UserDirectory(users=personas or dict(configured.users))

    def current_user(self, request: Request) -> User | None:
        uid = request.session.get(SESSION_USER)
        return self.users().get(uid) if uid else None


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
