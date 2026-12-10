"""Centralized shop-membership Role-Based Access Control (RBAC) for VoiceKhata Round 3."""

from __future__ import annotations

from fastapi import HTTPException, status

from .dependencies import ShopContext

# Explicit permission constants (deny-by-default)
PERM_DASHBOARD_VIEW = "dashboard:view"
PERM_CUSTOMER_VIEW = "customer:view"
PERM_CUSTOMER_CREATE = "customer:create"
PERM_CUSTOMER_UPDATE = "customer:update"
PERM_CUSTOMER_ARCHIVE = "customer:archive"
PERM_CUSTOMER_RESTORE = "customer:restore"
PERM_CONSENT_UPDATE = "consent:update"
PERM_TRANSACTION_VIEW = "transaction:view"
PERM_TRANSACTION_WRITE = "transaction:write"
PERM_TRANSACTION_REVERSE = "transaction:reverse"
PERM_VOICE_USE = "voice:use"
PERM_REMINDER_VIEW = "reminder:view"
PERM_REMINDER_DISPATCH = "reminder:dispatch"
PERM_SETTINGS_VIEW = "settings:view"
PERM_SETTINGS_UPDATE = "settings:update"
PERM_TEAM_MANAGE = "team:manage"
PERM_AUDIT_VIEW = "audit:view"
PERM_REPORT_VIEW = "report:view"
PERM_REPORT_EXPORT = "report:export"

ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "OWNER": frozenset(
        {
            PERM_DASHBOARD_VIEW,
            PERM_CUSTOMER_VIEW,
            PERM_CUSTOMER_CREATE,
            PERM_CUSTOMER_UPDATE,
            PERM_CUSTOMER_ARCHIVE,
            PERM_CUSTOMER_RESTORE,
            PERM_CONSENT_UPDATE,
            PERM_TRANSACTION_VIEW,
            PERM_TRANSACTION_WRITE,
            PERM_TRANSACTION_REVERSE,
            PERM_VOICE_USE,
            PERM_REMINDER_VIEW,
            PERM_REMINDER_DISPATCH,
            PERM_SETTINGS_VIEW,
            PERM_SETTINGS_UPDATE,
            PERM_TEAM_MANAGE,
            PERM_AUDIT_VIEW,
            PERM_REPORT_VIEW,
            PERM_REPORT_EXPORT,
        }
    ),
    "EMPLOYEE": frozenset(
        {
            PERM_DASHBOARD_VIEW,
            PERM_CUSTOMER_VIEW,
            PERM_CUSTOMER_CREATE,
            PERM_CUSTOMER_UPDATE,
            PERM_TRANSACTION_VIEW,
            PERM_TRANSACTION_WRITE,
            PERM_VOICE_USE,
            PERM_SETTINGS_VIEW,
        }
    ),
}


def has_shop_permission(role: str, permission: str) -> bool:
    return permission in ROLE_PERMISSIONS.get(role, frozenset())


def assert_shop_permission(ctx: ShopContext, permission: str) -> None:
    if not has_shop_permission(ctx.role, permission):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Role '{ctx.role}' is not authorized for '{permission}'.",
        )
