from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from contracts.permissions import Permission
from modules.identity.api.dependencies import (
    clear_auth_cookies,
    issue_staff_token,
    require_staff,
    resolve_principal,
    set_auth_cookies,
)
from modules.identity.api.schemas import (
    LocationCreate,
    LocationOut,
    LoginOut,
    LoginRequest,
    MembershipOut,
    MeOut,
    PasswordChange,
    PasswordReset,
    UserCreate,
    UserOut,
    UserUpdate,
)
from modules.identity.application import services as svc
from modules.identity.application.services import StaffPrincipal
from modules.identity.domain.policies import Membership
from modules.identity.infrastructure.models import UserModel
from shared_kernel.db import DbSession
from shared_kernel.errors import Unauthenticated
from shared_kernel.ratelimit import limiter

router = APIRouter(prefix="/api/v1", tags=["identity"])
# All attempts per client IP + account (burst control).
_login_limiter = limiter(10, 60)
# FAILED attempts per account from any IP (slow distributed guessing). Only failures count,
# and the key is the submitted email whether or not it exists, so this neither blocks normal
# use nor reveals which emails are registered.
_login_failures_per_account = limiter(20, 15 * 60)
# Failed current-password checks per user (stolen session cannot brute-force the password).
_password_change_failures = limiter(5, 15 * 60)


def _normalise_email(email: str) -> str:
    """Same normalisation as `authenticate`, so limiter keys cannot be varied by
    whitespace or case to bypass rate limiting."""
    return email.strip().lower()


Authenticated = Annotated[StaffPrincipal, Depends(require_staff())]
UserAdmin = Annotated[StaffPrincipal, Depends(require_staff(Permission.USERS_MANAGE))]


def _me(principal_or_user: StaffPrincipal, must_change: bool = False) -> MeOut:
    p = principal_or_user
    loc_ids: set[uuid.UUID | None] = {m.location_id for m in p.memberships}
    return MeOut(
        user_id=p.user_id,
        tenant_id=p.tenant_id,
        email=p.email,
        display_name=p.display_name,
        memberships=[MembershipOut(location_id=m.location_id, roles=list(m.roles)) for m in p.memberships],
        permissions_by_location={str(loc) if loc else "*": sorted(p.permissions_at(loc)) for loc in loc_ids},
        must_change_password=must_change,
    )


def _user_out(u: UserModel, memberships: tuple[Membership, ...]) -> UserOut:
    return UserOut(
        id=u.id,
        email=u.email,
        display_name=u.display_name,
        status=u.status,
        must_change_password=u.must_change_password,
        last_login_at=u.last_login_at,
        memberships=[MembershipOut(location_id=m.location_id, roles=list(m.roles)) for m in memberships],
    )


@router.post("/auth/login", response_model=LoginOut)
def login(body: LoginRequest, request: Request, response: Response, db: DbSession) -> LoginOut:
    client = request.client.host if request.client else "unknown"
    email = _normalise_email(body.email)
    _login_limiter.hit(f"{client}:{email}")
    _login_failures_per_account.check(email)
    try:
        user = svc.authenticate(db, email, body.password)
    except Unauthenticated:
        _login_failures_per_account.record(email)
        raise
    token = issue_staff_token(user.id, user.tenant_id, user.token_version)
    csrf = set_auth_cookies(response, token)
    principal = svc.load_principal(db, user.id, user.token_version)
    return LoginOut(user=_me(principal, user.must_change_password), access_token=token, csrf_token=csrf)


@router.post("/auth/logout", status_code=204)
def logout(response: Response) -> Response:
    clear_auth_cookies(response)
    response.status_code = 204
    return response


@router.post("/auth/logout-all", status_code=204)
def logout_all(principal: Authenticated, response: Response, db: DbSession) -> Response:
    svc.revoke_sessions(db, principal)
    clear_auth_cookies(response)
    response.status_code = 204
    return response


@router.get("/auth/me", response_model=MeOut)
def me(request: Request, db: DbSession) -> MeOut:
    principal = resolve_principal(request, db)
    user = svc.get_user(db, principal, principal.user_id)
    return _me(principal, user.must_change_password)


@router.post("/auth/password", response_model=LoginOut)
def change_password(
    body: PasswordChange, principal: Authenticated, response: Response, db: DbSession
) -> LoginOut:
    key = str(principal.user_id)
    _password_change_failures.check(key)
    try:
        user = svc.change_own_password(db, principal, body.current_password, body.new_password)
    except Unauthenticated:
        _password_change_failures.record(key)
        raise
    token = issue_staff_token(user.id, user.tenant_id, user.token_version)
    csrf = set_auth_cookies(response, token)
    return LoginOut(user=_me(principal), access_token=token, csrf_token=csrf)


@router.get("/locations", response_model=list[LocationOut])
def list_locations(principal: Authenticated, db: DbSession) -> list[LocationOut]:
    return [LocationOut.model_validate(x) for x in svc.list_locations(db, principal)]


@router.post("/locations", response_model=LocationOut, status_code=201)
def create_location(body: LocationCreate, principal: Authenticated, db: DbSession) -> LocationOut:
    return LocationOut.model_validate(svc.create_location(db, principal, body.name))


@router.get("/users", response_model=list[UserOut])
def list_users(principal: UserAdmin, db: DbSession) -> list[UserOut]:
    return [_user_out(u, ms) for u, ms in svc.list_users(db, principal)]


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(body: UserCreate, principal: UserAdmin, db: DbSession) -> UserOut:
    user = svc.create_user(
        db,
        principal,
        email=body.email,
        display_name=body.display_name,
        password=body.temporary_password,
        memberships=[svc.MembershipInput(m.location_id, m.roles) for m in body.memberships],
    )
    return _user_out(user, svc.user_memberships(db, user.id))


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(user_id: uuid.UUID, body: UserUpdate, principal: UserAdmin, db: DbSession) -> UserOut:
    user = svc.update_user(
        db,
        principal,
        user_id,
        display_name=body.display_name,
        status=body.status,
        memberships=None
        if body.memberships is None
        else [svc.MembershipInput(m.location_id, m.roles) for m in body.memberships],
    )
    db.flush()
    return _user_out(user, svc.user_memberships(db, user.id))


@router.post("/users/{user_id}/password-reset", status_code=204)
def reset_password(user_id: uuid.UUID, body: PasswordReset, principal: UserAdmin, db: DbSession) -> Response:
    svc.reset_password(db, principal, user_id, body.new_password)
    return Response(status_code=204)
