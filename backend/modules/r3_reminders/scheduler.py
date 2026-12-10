"""Calendar-month reminder scheduling in shop-local timezones with bounded catch-up."""

from __future__ import annotations

import re
from datetime import datetime, time, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_REMINDER_TIME_LOCAL = "09:00"
DEFAULT_CATCHUP_HOURS = 48

_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def parse_reminder_time(time_hhmm: Optional[str]) -> tuple[int, int]:
    """Validate and parse HH:MM local reminder time (default 09:00)."""
    clean = (time_hhmm or DEFAULT_REMINDER_TIME_LOCAL).strip()
    m = _TIME_RE.match(clean)
    if not m:
        raise ValueError("Reminder time must be in 24-hour HH:MM format (00:00 to 23:59).")
    return int(m.group(1)), int(m.group(2))


def resolve_shop_tz(tz_name: Optional[str]) -> ZoneInfo:
    try:
        return ZoneInfo((tz_name or "Asia/Kolkata").strip() or "Asia/Kolkata")
    except ZoneInfoNotFoundError:
        return ZoneInfo("Asia/Kolkata")


def compute_month_schedule_utc(
    year: int,
    month: int,
    *,
    tz_name: str = "Asia/Kolkata",
    time_hhmm: str = DEFAULT_REMINDER_TIME_LOCAL,
) -> tuple[str, datetime]:
    """Return (YYYY-MM, scheduled_at_utc) for the 1st day of (year, month) in shop timezone."""
    hour, minute = parse_reminder_time(time_hhmm)
    tz = resolve_shop_tz(tz_name)
    local_dt = datetime(year, month, 1, hour, minute, 0, tzinfo=tz)
    return f"{year:04d}-{month:02d}", local_dt.astimezone(timezone.utc)


def compute_next_scheduled_run(
    *,
    now_utc: Optional[datetime] = None,
    tz_name: str = "Asia/Kolkata",
    time_hhmm: str = DEFAULT_REMINDER_TIME_LOCAL,
) -> tuple[str, datetime]:
    """Compute the next upcoming 1st-of-month scheduled run in UTC."""
    ref = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    tz = resolve_shop_tz(tz_name)
    local_now = ref.astimezone(tz)
    period, this_month_utc = compute_month_schedule_utc(
        local_now.year, local_now.month, tz_name=tz_name, time_hhmm=time_hhmm
    )
    if ref <= this_month_utc:
        return period, this_month_utc
    if local_now.month == 12:
        ny, nm = local_now.year + 1, 1
    else:
        ny, nm = local_now.year, local_now.month + 1
    return compute_month_schedule_utc(ny, nm, tz_name=tz_name, time_hhmm=time_hhmm)


def evaluate_due_monthly_period(
    *,
    now_utc: Optional[datetime] = None,
    tz_name: str = "Asia/Kolkata",
    time_hhmm: str = DEFAULT_REMINDER_TIME_LOCAL,
    catchup_hours: int = DEFAULT_CATCHUP_HOURS,
) -> tuple[Optional[str], Optional[datetime]]:
    """Return (billing_period, scheduled_at_utc) if now_utc is within the 48h catch-up window.

    Never backfills historical months prior to the current calendar month.
    """
    ref = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    tz = resolve_shop_tz(tz_name)
    local_now = ref.astimezone(tz)
    period, sched_utc = compute_month_schedule_utc(
        local_now.year, local_now.month, tz_name=tz_name, time_hhmm=time_hhmm
    )
    window_end = sched_utc + timedelta(hours=max(1, int(catchup_hours)))
    if sched_utc <= ref <= window_end:
        return period, sched_utc
    return None, None
