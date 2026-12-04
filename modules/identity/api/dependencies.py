"""Staff authentication/authorization dependencies (exported via identity.public)."""

from __future__ import annotations

import hmac
import secrets
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Request, Response
from sqlalchemy.orm import Session

from contracts.permissions import Permission
from modules.identity.application.services import StaffPrincipal, get_location, load_principal
from shared_kernel.config import get_settings
from shared_kernel.db import DbSession
from shared_kernel.errors import Forbidden, NotFound, Unauthenticated, ValidationFailed
from shared_kernel.tokens import sign_token, verify_token

STAFF_COOKIE = "ss_staff"
CSRF_COOKIE = "ss_csrf"
CSRF_HEADER = "x-csrf-token"
_TOKEN_KIND = "staff"  # noqa: S105  # nosec B105 - token type label, not a secret
_UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


def issue_staff_token(user_id: uuid.UUID, tenant_id: uuid.UUID, token_version: int) -> str:
    return sign_token(
        _TOKEN_KIND,
        {"sub": str(user_id), "tid": str(tenant_id), "tv": token_version},
        get_settings().staff_token_ttl_seconds,
    )


def set_auth_cookies(response: Response, token: str) -> str:
    s = get_settings()
    csrf = secrets.token_urlsafe(24)
    response.set_cookie(
        STAFF_COOKIE,
        token,
        httponly=True,
        secure=s.cookie_secure,
        samesite="lax",
        max_age=s.staff_token_ttl_seconds,
        path="/",
    )
    response.set_cookie(
        CSRF_COOKIE,
        csrf,
        httponly=False,
        secure=s.cookie_secure,
        samesite="lax",
        max_age=s.staff_token_ttl_seconds,
        path="/",
    )
    return csrf


def clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(STAFF_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")


def csrf_matches(sent: str, expected: str) -> bool:
    """Constant-time double-submit check. Compares UTF-8 bytes because `hmac.compare_digest`
    raises TypeError for non-ASCII str (an attacker-controlled header would cause a 500)."""
    if not expected or not sent:
        return False
    return hmac.compare_digest(sent.encode("utf-8"), expected.encode("utf-8"))


def _extract_token(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    cookie = request.cookies.get(STAFF_COOKIE)
    if cookie:
        if request.method in _UNSAFE:
            sent = request.headers.get(CSRF_HEADER, "")
            expected = request.cookies.get(CSRF_COOKIE, "")
            if not csrf_matches(sent, expected):
                raise Forbidden("CSRF token missing or invalid", code="CSRF_FAILED")
        return cookie
    return None


# Reachable while a temporary password is still in use (everything else: 403).
_PASSWORD_CHANGE_ALLOWED = frozenset(
    {"/api/v1/auth/me", "/api/v1/auth/password", "/api/v1/auth/logout", "/api/v1/auth/logout-all"}
)


def _enforce_password_change(request: Request, principal: StaffPrincipal) -> StaffPrincipal:
    if principal.must_change_password and request.url.path not in _PASSWORD_CHANGE_ALLOWED:
        raise Forbidden("Change your temporary password before continuing", code="PASSWORD_CHANGE_REQUIRED")
    return principal


def resolve_principal(request: Request, session: Session) -> StaffPrincipal:
    cached = getattr(request.state, "staff_principal", None)
    if isinstance(cached, StaffPrincipal):
        return _enforce_password_change(request, cached)
    token = _extract_token(request)
    if not token:
        raise Unauthenticated("Authentication required")
    claims = verify_token(_TOKEN_KIND, token)
    try:
        user_id = uuid.UUID(claims["sub"])
        tv = int(claims["tv"])
    except (KeyError, ValueError) as exc:
        raise Unauthenticated("Invalid token", code="TOKEN_INVALID") from exc
    principal = load_principal(session, user_id, tv)
    request.state.staff_principal = principal
    return _enforce_password_change(request, principal)


def require_staff(*permissions: Permission) -> Callable[..., StaffPrincipal]:
    """Authenticated staff with the given TENANT-WIDE permissions."""

    def dependency(request: Request, session: DbSession) -> StaffPrincipal:
        principal = resolve_principal(request, session)
        missing = [p for p in permissions if not principal.has(p, None)]
        if missing:
            raise Forbidden("Missing permission", details=[{"missing": [str(p) for p in missing]}])
        return principal

    return dependency


@dataclass(frozen=True)
class StaffContext:
    """Staff acting at a specific location (from the `location_id` path parameter)."""

    principal: StaffPrincipal
    tenant_id: uuid.UUID
    location_id: uuid.UUID

    @property
    def actor(self):  # type: ignore[no-untyped-def]
        return self.principal.actor

    def has(self, permission: Permission) -> bool:
        return self.principal.has(permission, self.location_id)


def require_location_staff(*permissions: Permission) -> Callable[..., StaffContext]:
    """Route must declare a `location_id: uuid.UUID` path parameter."""

    def dependency(request: Request, session: DbSession) -> StaffContext:
        principal = resolve_principal(request, session)
        raw = request.path_params.get("location_id")
        try:
            location_id = uuid.UUID(str(raw))
        except ValueError as exc:
            raise ValidationFailed("Invalid location id") from exc
        # wrong tenant or no membership => 404, existence not leaked
        get_location(session, principal.tenant_id, location_id)
        if not principal.permissions_at(location_id):
            raise NotFound("Location not found")
        missing = [p for p in permissions if not principal.has(p, location_id)]
        if missing:
            raise Forbidden("Missing permission", details=[{"missing": [str(p) for p in missing]}])
        return StaffContext(principal, principal.tenant_id, location_id)

    return dependency
