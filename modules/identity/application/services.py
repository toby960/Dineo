from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from contracts.permissions import Permission, Role
from modules.identity.domain.policies import Membership, can_grant_roles, permissions_at
from modules.identity.infrastructure.models import (
    LocationModel,
    MembershipModel,
    TenantModel,
    UserModel,
)
from modules.identity.security import (
    MIN_PASSWORD_LENGTH,
    hash_password,
    is_common_password,
    needs_rehash,
    verify_password,
)
from shared_kernel.audit import record_audit
from shared_kernel.clock import utcnow
from shared_kernel.errors import Conflict, Forbidden, NotFound, Unauthenticated, ValidationFailed
from shared_kernel.events import Actor


@dataclass(frozen=True)
class StaffPrincipal:
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    email: str
    display_name: str
    memberships: tuple[Membership, ...]
    must_change_password: bool = False

    def permissions_at(self, location_id: uuid.UUID | None) -> frozenset[Permission]:
        return permissions_at(list(self.memberships), location_id)

    def has(self, permission: Permission, location_id: uuid.UUID | None) -> bool:
        return permission in self.permissions_at(location_id)

    @property
    def actor(self) -> Actor:
        return Actor(type="staff", id=str(self.user_id))


def _check_password_policy(password: str, email: str | None = None) -> None:
    """NIST SP 800-63B style: length, not a known-common password, not the account email."""
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValidationFailed(
            f"Password must be at least {MIN_PASSWORD_LENGTH} characters", code="WEAK_PASSWORD"
        )
    if len(set(password)) < 4 or is_common_password(password):
        raise ValidationFailed("Password is too common or easy to guess", code="WEAK_PASSWORD")
    if email:
        lowered = password.strip().lower()
        if lowered in {email.strip().lower(), email.strip().lower().split("@", 1)[0]}:
            raise ValidationFailed("Password must not be your email address", code="WEAK_PASSWORD")


def _memberships(session: Session, user_id: uuid.UUID) -> tuple[Membership, ...]:
    rows = session.execute(select(MembershipModel).where(MembershipModel.user_id == user_id)).scalars()
    return tuple(Membership(r.location_id, tuple(Role(x) for x in r.roles)) for r in rows)


def load_principal(session: Session, user_id: uuid.UUID, token_version: int) -> StaffPrincipal:
    user = session.get(UserModel, user_id)
    if user is None or user.status != "active" or user.token_version != token_version:
        raise Unauthenticated("Session is no longer valid", code="SESSION_REVOKED")
    return StaffPrincipal(
        user.id,
        user.tenant_id,
        user.email,
        user.display_name,
        _memberships(session, user.id),
        must_change_password=user.must_change_password,
    )


def authenticate(session: Session, email: str, password: str) -> UserModel:
    user = session.execute(
        select(UserModel).where(UserModel.email == email.strip().lower())
    ).scalar_one_or_none()
    ok = verify_password(user.password_hash if user else None, password)
    if user is None or not ok or user.status != "active":
        raise Unauthenticated("Invalid email or password", code="INVALID_CREDENTIALS")
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    user.last_login_at = utcnow()
    return user


def _own_user(session: Session, principal: StaffPrincipal) -> UserModel:
    user = session.get(UserModel, principal.user_id)
    if user is None:  # deleted between authentication and this call
        raise Unauthenticated("Session is no longer valid", code="SESSION_REVOKED")
    return user


def revoke_sessions(session: Session, principal: StaffPrincipal) -> None:
    _own_user(session, principal).token_version += 1


# ------------------------------------------------------------------ tenancy / onboarding
@dataclass(frozen=True)
class CreatedTenant:
    tenant_id: uuid.UUID
    location_id: uuid.UUID
    admin_user_id: uuid.UUID


def create_tenant(
    session: Session,
    *,
    tenant_name: str,
    location_name: str,
    admin_email: str,
    admin_password: str,
    admin_name: str,
) -> CreatedTenant:
    _check_password_policy(admin_password, admin_email)
    email = admin_email.strip().lower()
    if session.execute(select(UserModel.id).where(UserModel.email == email)).first():
        raise Conflict("A user with this email already exists", code="EMAIL_TAKEN")
    tenant = TenantModel(name=tenant_name)
    session.add(tenant)
    session.flush()
    location = LocationModel(tenant_id=tenant.id, name=location_name)
    user = UserModel(
        tenant_id=tenant.id,
        email=email,
        display_name=admin_name,
        password_hash=hash_password(admin_password),
    )
    session.add_all([location, user])
    session.flush()
    session.add(MembershipModel(tenant_id=tenant.id, user_id=user.id, location_id=None, roles=["admin"]))
    record_audit(
        session,
        tenant_id=tenant.id,
        location_id=None,
        actor=Actor.system("onboarding"),
        action="tenant.created",
        resource_type="tenant",
        resource_id=tenant.id,
        details={"location_id": str(location.id), "admin_user_id": str(user.id)},
    )
    return CreatedTenant(tenant.id, location.id, user.id)


def list_locations(session: Session, principal: StaffPrincipal) -> list[LocationModel]:
    rows = (
        session.execute(
            select(LocationModel)
            .where(LocationModel.tenant_id == principal.tenant_id)
            .order_by(LocationModel.created_at)
        )
        .scalars()
        .all()
    )
    tenant_wide = any(m.location_id is None for m in principal.memberships)
    allowed = {m.location_id for m in principal.memberships}
    return [r for r in rows if tenant_wide or r.id in allowed]


def create_location(session: Session, principal: StaffPrincipal, name: str) -> LocationModel:
    if not principal.has(Permission.SETTINGS_MANAGE, None):
        raise Forbidden("Tenant-wide settings permission required")
    loc = LocationModel(tenant_id=principal.tenant_id, name=name)
    session.add(loc)
    session.flush()
    record_audit(
        session,
        tenant_id=principal.tenant_id,
        location_id=loc.id,
        actor=principal.actor,
        action="location.created",
        resource_type="location",
        resource_id=loc.id,
    )
    return loc


def get_location(session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID) -> LocationModel:
    loc = session.get(LocationModel, location_id)
    if loc is None or loc.tenant_id != tenant_id:
        raise NotFound("Location not found")
    return loc


# ------------------------------------------------------------------ users
@dataclass(frozen=True)
class MembershipInput:
    location_id: uuid.UUID | None
    roles: list[Role]


def _validate_memberships(
    session: Session, principal: StaffPrincipal, memberships: list[MembershipInput]
) -> None:
    if not memberships:
        raise ValidationFailed("At least one membership is required")
    for m in memberships:
        if not m.roles:
            raise ValidationFailed("Membership requires at least one role")
        if m.location_id is not None:
            get_location(session, principal.tenant_id, m.location_id)
        if not can_grant_roles(list(principal.memberships), m.roles, m.location_id):
            raise Forbidden("You cannot grant these roles at this scope")


def create_user(
    session: Session,
    principal: StaffPrincipal,
    *,
    email: str,
    display_name: str,
    password: str,
    memberships: list[MembershipInput],
) -> UserModel:
    _check_password_policy(password, email)
    _validate_memberships(session, principal, memberships)
    email = email.strip().lower()
    if session.execute(select(UserModel.id).where(UserModel.email == email)).first():
        raise Conflict("A user with this email already exists", code="EMAIL_TAKEN")
    user = UserModel(
        tenant_id=principal.tenant_id,
        email=email,
        display_name=display_name,
        password_hash=hash_password(password),
        must_change_password=True,
    )
    session.add(user)
    session.flush()
    for m in memberships:
        session.add(
            MembershipModel(
                tenant_id=principal.tenant_id,
                user_id=user.id,
                location_id=m.location_id,
                roles=[r.value for r in m.roles],
            )
        )
    record_audit(
        session,
        tenant_id=principal.tenant_id,
        location_id=None,
        actor=principal.actor,
        action="user.created",
        resource_type="user",
        resource_id=user.id,
        details={
            "memberships": [
                {
                    "location_id": str(m.location_id) if m.location_id else None,
                    "roles": [r.value for r in m.roles],
                }
                for m in memberships
            ]
        },
    )
    return user


def get_user(session: Session, principal: StaffPrincipal, user_id: uuid.UUID) -> UserModel:
    user = session.get(UserModel, user_id)
    if user is None or user.tenant_id != principal.tenant_id:
        raise NotFound("User not found")
    return user


def list_users(session: Session, principal: StaffPrincipal) -> list[tuple[UserModel, tuple[Membership, ...]]]:
    users = (
        session.execute(
            select(UserModel).where(UserModel.tenant_id == principal.tenant_id).order_by(UserModel.email)
        )
        .scalars()
        .all()
    )
    return [(u, _memberships(session, u.id)) for u in users]


def user_memberships(session: Session, user_id: uuid.UUID) -> tuple[Membership, ...]:
    return _memberships(session, user_id)


def _ensure_can_manage(session: Session, principal: StaffPrincipal, target: UserModel) -> None:
    """A user may only be changed by someone who could grant ALL of that user's current roles
    at their current scopes. Stops e.g. a manager from resetting an admin's password (account
    takeover), demoting or deactivating an admin."""
    for m in _memberships(session, target.id):
        if not can_grant_roles(list(principal.memberships), list(m.roles), m.location_id):
            raise Forbidden("You cannot manage a user with higher privileges", code="FORBIDDEN")


def _same_memberships(session: Session, user_id: uuid.UUID, memberships: list[MembershipInput]) -> bool:
    current = {
        (row.location_id, frozenset(row.roles))
        for row in session.execute(
            select(MembershipModel).where(MembershipModel.user_id == user_id)
        ).scalars()
    }
    wanted = {(m.location_id, frozenset(r.value for r in m.roles)) for m in memberships}
    return len(wanted) == len(memberships) and current == wanted


def update_user(
    session: Session,
    principal: StaffPrincipal,
    user_id: uuid.UUID,
    *,
    display_name: str | None = None,
    status: str | None = None,
    memberships: list[MembershipInput] | None = None,
) -> UserModel:
    user = get_user(session, principal, user_id)
    _ensure_can_manage(session, principal, user)
    changes: dict[str, object] = {}
    if display_name is not None:
        user.display_name = display_name
        changes["display_name"] = display_name
    if status is not None:
        if status not in {"active", "deactivated"}:
            raise ValidationFailed("Invalid status")
        if user.id == principal.user_id and status == "deactivated":
            raise ValidationFailed("You cannot deactivate yourself")
        if status != user.status:
            user.status = status
            user.token_version += 1  # revoke sessions on any status change
            changes["status"] = status
    if memberships is not None and _same_memberships(session, user.id, memberships):
        # The edit form always sends the memberships; unchanged ones are not a role change, so
        # editing only the display name neither trips the self-protection nor signs anyone out.
        memberships = None
    if memberships is not None:
        _validate_memberships(session, principal, memberships)
        if user.id == principal.user_id:
            raise ValidationFailed("You cannot change your own roles")
        for row in session.execute(
            select(MembershipModel).where(MembershipModel.user_id == user.id)
        ).scalars():
            session.delete(row)
        session.flush()
        for m in memberships:
            session.add(
                MembershipModel(
                    tenant_id=principal.tenant_id,
                    user_id=user.id,
                    location_id=m.location_id,
                    roles=[r.value for r in m.roles],
                )
            )
        user.token_version += 1
        changes["memberships"] = [
            {
                "location_id": str(m.location_id) if m.location_id else None,
                "roles": [r.value for r in m.roles],
            }
            for m in memberships
        ]
    if changes:
        record_audit(
            session,
            tenant_id=principal.tenant_id,
            location_id=None,
            actor=principal.actor,
            action="user.updated",
            resource_type="user",
            resource_id=user.id,
            details=changes,
        )
    return user


def reset_password(
    session: Session, principal: StaffPrincipal, user_id: uuid.UUID, new_password: str
) -> None:
    user = get_user(session, principal, user_id)
    if user.id == principal.user_id:
        raise ValidationFailed(
            "Use the change-password endpoint for your own password", code="SELF_RESET_NOT_ALLOWED"
        )
    _ensure_can_manage(session, principal, user)
    _check_password_policy(new_password, user.email)
    user.password_hash = hash_password(new_password)
    user.must_change_password = True
    user.token_version += 1
    record_audit(
        session,
        tenant_id=principal.tenant_id,
        location_id=None,
        actor=principal.actor,
        action="user.password_reset",
        resource_type="user",
        resource_id=user.id,
    )


def change_own_password(
    session: Session, principal: StaffPrincipal, current: str, new_password: str
) -> UserModel:
    user = _own_user(session, principal)
    if not verify_password(user.password_hash, current):
        raise Unauthenticated("Current password is incorrect", code="INVALID_CREDENTIALS")
    _check_password_policy(new_password, user.email)
    if verify_password(user.password_hash, new_password):
        raise ValidationFailed("New password must differ from the current one", code="WEAK_PASSWORD")
    user.password_hash = hash_password(new_password)
    user.must_change_password = False
    user.token_version += 1
    record_audit(
        session,
        tenant_id=principal.tenant_id,
        location_id=None,
        actor=principal.actor,
        action="user.password_changed",
        resource_type="user",
        resource_id=user.id,
    )
    return user


def count_tenant_users(session: Session, tenant_id: uuid.UUID) -> int:
    return int(
        session.execute(
            select(func.count()).select_from(UserModel).where(UserModel.tenant_id == tenant_id)
        ).scalar_one()
    )


@dataclass(frozen=True)
class StaffMemberInfo:
    user_id: uuid.UUID
    display_name: str
    status: str


def get_staff_member(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, user_id: uuid.UUID
) -> StaffMemberInfo | None:
    user = session.get(UserModel, user_id)
    if user is None or user.tenant_id != tenant_id or user.status != "active":
        return None
    ms = _memberships(session, user.id)
    if not any(m.location_id is None or m.location_id == location_id for m in ms):
        return None
    return StaffMemberInfo(user.id, user.display_name, user.status)
