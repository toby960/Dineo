"""Permission catalogue and default role grants. Owned by the lead architect."""

from __future__ import annotations

from enum import StrEnum


class Permission(StrEnum):
    MENU_READ = "menu.read"
    MENU_MANAGE = "menu.manage"
    TABLES_MANAGE = "tables.manage"  # create tables, rotate QR, out-of-service
    TABLES_OPERATE = "tables.operate"  # vacate, cleaning, close session, assistance
    ORDERS_READ = "orders.read"
    ORDERS_MANAGE = "orders.manage"  # accept/reject/cancel/mark served
    ORDERS_CREATE = "orders.create"  # staff-assisted / manual order entry
    KITCHEN_OPERATE = "kitchen.operate"  # start/ready/bump/recall tickets
    BILLING_READ = "billing.read"
    BILLING_MANAGE = "billing.manage"  # discounts, split, void bill
    PAYMENTS_READ = "payments.read"
    PAYMENTS_REFUND = "payments.refund"
    PAYMENTS_RECORD_MANUAL = "payments.record_manual"  # cash / external terminal
    TASKS_OPERATE = "tasks.operate"
    TASKS_MANAGE = "tasks.manage"
    REPORTS_READ = "reports.read"
    SETTINGS_MANAGE = "settings.manage"
    USERS_MANAGE = "users.manage"
    AUDIT_READ = "audit.read"
    NOTIFICATIONS_READ = "notifications.read"


class Role(StrEnum):
    ADMIN = "admin"
    MANAGER = "manager"
    KITCHEN = "kitchen"
    SERVER = "server"
    CASHIER = "cashier"
    INVENTORY = "inventory"
    AUDITOR = "auditor"


P = Permission
ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.ADMIN: frozenset(Permission),
    Role.MANAGER: frozenset(Permission),
    Role.KITCHEN: frozenset({P.KITCHEN_OPERATE, P.ORDERS_READ, P.MENU_READ, P.NOTIFICATIONS_READ}),
    Role.SERVER: frozenset(
        {
            P.ORDERS_READ,
            P.ORDERS_MANAGE,
            P.ORDERS_CREATE,
            P.TABLES_OPERATE,
            P.TASKS_OPERATE,
            P.BILLING_READ,
            P.MENU_READ,
            P.NOTIFICATIONS_READ,
            P.PAYMENTS_READ,
        }
    ),
    Role.CASHIER: frozenset(
        {
            P.BILLING_READ,
            P.BILLING_MANAGE,
            P.PAYMENTS_READ,
            P.PAYMENTS_RECORD_MANUAL,
            P.ORDERS_READ,
            P.TABLES_OPERATE,
            P.TASKS_OPERATE,
            P.MENU_READ,
            P.NOTIFICATIONS_READ,
        }
    ),
    Role.INVENTORY: frozenset({P.MENU_READ}),
    Role.AUDITOR: frozenset(
        {
            P.REPORTS_READ,
            P.AUDIT_READ,
            P.PAYMENTS_READ,
            P.BILLING_READ,
            P.ORDERS_READ,
            P.MENU_READ,
        }
    ),
}


def permissions_for(roles: list[str] | list[Role]) -> frozenset[Permission]:
    out: set[Permission] = set()
    for r in roles:
        out |= ROLE_PERMISSIONS.get(Role(r), frozenset())
    return frozenset(out)
