"""Persistent per-shop daily/monthly caps, monthly budget controls, and in-process minute rate guard."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db.models import ShopMessagingQuota


@dataclass(frozen=True)
class QuotaCheckResult:
    allowed: bool
    reason: str
    daily_remaining: int
    monthly_remaining: int
    budget_remaining_paise: int


def _utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def check_and_reserve_quota(
    session: Session,
    *,
    shop_id: int,
    channel: str,
    billing_period: str,
    now_utc: datetime,
    estimated_cost_paise: int = 0,
    daily_cap: int = 250,
    monthly_cap: int = 2000,
    monthly_budget_paise: int = 100_000,
) -> QuotaCheckResult:
    """Atomically verify and reserve per-shop daily/monthly quotas and budget inside an active transaction."""
    now = _utc(now_utc)
    today_str = now.strftime("%Y-%m-%d")
    month_str = billing_period or now.strftime("%Y-%m")

    stmt = select(ShopMessagingQuota).where(ShopMessagingQuota.shop_id == shop_id)
    if session.get_bind().dialect.name == "postgresql":
        stmt = stmt.with_for_update()

    quota = session.scalar(stmt)
    if quota is None:
        quota = ShopMessagingQuota(
            shop_id=shop_id,
            daily_limit=daily_cap,
            monthly_limit=monthly_cap,
            daily_used=0,
            monthly_used=0,
            usage_date=today_str,
            usage_month=month_str,
            max_monthly_budget_paise=monthly_budget_paise,
            spent_monthly_paise=0,
            updated_at=now,
        )
        session.add(quota)
        session.flush()

    if quota.usage_date != today_str:
        quota.usage_date = today_str
        quota.daily_used = 0
    if quota.usage_month != month_str:
        quota.usage_month = month_str
        quota.monthly_used = 0
        quota.spent_monthly_paise = 0

    eff_daily_cap = min(int(quota.daily_limit), int(daily_cap))
    eff_monthly_cap = min(int(quota.monthly_limit), int(monthly_cap))
    eff_budget = (
        min(int(quota.max_monthly_budget_paise), int(monthly_budget_paise))
        if int(quota.max_monthly_budget_paise) > 0
        else int(monthly_budget_paise)
    )

    daily_rem = max(0, eff_daily_cap - int(quota.daily_used))
    monthly_rem = max(0, eff_monthly_cap - int(quota.monthly_used))
    budget_rem = max(0, eff_budget - int(quota.spent_monthly_paise))

    if int(quota.daily_used) >= eff_daily_cap:
        return QuotaCheckResult(False, "DAILY_CAP_EXCEEDED", daily_rem, monthly_rem, budget_rem)
    if int(quota.monthly_used) >= eff_monthly_cap:
        return QuotaCheckResult(False, "MONTHLY_CAP_EXCEEDED", daily_rem, monthly_rem, budget_rem)
    if int(quota.spent_monthly_paise) + max(0, int(estimated_cost_paise)) > eff_budget:
        return QuotaCheckResult(False, "MONTHLY_BUDGET_EXCEEDED", daily_rem, monthly_rem, budget_rem)

    quota.daily_used = int(quota.daily_used) + 1
    quota.monthly_used = int(quota.monthly_used) + 1
    quota.spent_monthly_paise = int(quota.spent_monthly_paise) + max(0, int(estimated_cost_paise))
    quota.updated_at = now
    return QuotaCheckResult(
        True,
        "ALLOWED",
        max(0, eff_daily_cap - int(quota.daily_used)),
        max(0, eff_monthly_cap - int(quota.monthly_used)),
        max(0, eff_budget - int(quota.spent_monthly_paise)),
    )
