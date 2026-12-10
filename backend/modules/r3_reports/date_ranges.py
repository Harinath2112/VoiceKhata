"""Shop-timezone-aware half-open UTC date range resolution and validation for Phase 16 reports."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MAX_REPORT_DAYS = 366

VALID_PRESETS = frozenset(
    {
        "today",
        "yesterday",
        "this_week",
        "last_week",
        "this_month",
        "last_month",
        "this_year",
        "last_year",
        "custom",
    }
)

VALID_GRANULARITIES = frozenset({"daily", "weekly", "monthly"})


class ReportDateError(ValueError):
    """Typed validation error for invalid report dates, timezones, or ranges."""

    def __init__(self, detail: str, *, status_code: int = 400) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


@dataclass(frozen=True)
class ResolvedDateWindow:
    preset: str
    timezone_name: str
    start_date: date
    end_date: date
    start_utc: datetime
    end_utc_exclusive: datetime
    effective_end_utc: datetime
    snapshot_as_of_utc: datetime
    is_partial_current_period: bool
    granularity: str
    prev_start_date: date
    prev_end_date: date
    prev_start_utc: datetime
    prev_end_utc_exclusive: datetime
    comparison_unequal_duration: bool
    comparison_note: str


def _parse_iso_date(raw: Optional[str], field_name: str) -> date:
    val = (raw or "").strip()
    if not val:
        raise ReportDateError(f"{field_name} is required in YYYY-MM-DD format.")
    try:
        return date.fromisoformat(val)
    except ValueError as exc:
        raise ReportDateError(f"Invalid {field_name} '{val}': expected valid YYYY-MM-DD calendar date.") from exc


def _local_day_start_utc(d: date, tz: ZoneInfo) -> datetime:
    return datetime.combine(d, time.min, tzinfo=tz).astimezone(timezone.utc)


def _month_end(year: int, month: int) -> date:
    if month == 12:
        return date(year, 12, 31)
    return date(year, month + 1, 1) - timedelta(days=1)


def resolve_report_window(
    *,
    preset: str = "this_month",
    start_date_str: Optional[str] = None,
    end_date_str: Optional[str] = None,
    granularity: Optional[str] = None,
    timezone_name: str = "Asia/Kolkata",
    now_utc: Optional[datetime] = None,
    max_days: int = MAX_REPORT_DAYS,
) -> ResolvedDateWindow:
    """Resolve shop-local calendar presets/custom ranges into half-open UTC boundaries."""
    clean_preset = (preset or "this_month").strip().lower()
    if clean_preset not in VALID_PRESETS:
        raise ReportDateError(f"Unsupported reporting preset '{preset}'.")

    tz_clean = (timezone_name or "Asia/Kolkata").strip()
    try:
        tz = ZoneInfo(tz_clean)
    except (ZoneInfoNotFoundError, Exception) as exc:
        raise ReportDateError(f"Unsupported shop timezone '{timezone_name}'.") from exc

    snap_utc = now_utc or datetime.now(timezone.utc)
    if snap_utc.tzinfo is None:
        snap_utc = snap_utc.replace(tzinfo=timezone.utc)
    else:
        snap_utc = snap_utc.astimezone(timezone.utc)

    local_now = snap_utc.astimezone(tz)
    local_today = local_now.date()

    if clean_preset == "today":
        s_date = e_date = local_today
    elif clean_preset == "yesterday":
        s_date = e_date = local_today - timedelta(days=1)
    elif clean_preset == "this_week":
        s_date = local_today - timedelta(days=local_today.weekday())
        e_date = local_today
    elif clean_preset == "last_week":
        this_mon = local_today - timedelta(days=local_today.weekday())
        s_date = this_mon - timedelta(days=7)
        e_date = this_mon - timedelta(days=1)
    elif clean_preset == "this_month":
        s_date = date(local_today.year, local_today.month, 1)
        e_date = local_today
    elif clean_preset == "last_month":
        first_this = date(local_today.year, local_today.month, 1)
        e_date = first_this - timedelta(days=1)
        s_date = date(e_date.year, e_date.month, 1)
    elif clean_preset == "this_year":
        s_date = date(local_today.year, 1, 1)
        e_date = local_today
    elif clean_preset == "last_year":
        s_date = date(local_today.year - 1, 1, 1)
        e_date = date(local_today.year - 1, 12, 31)
    else:
        s_date = _parse_iso_date(start_date_str, "start_date")
        e_date = _parse_iso_date(end_date_str, "end_date")

    if s_date > e_date:
        raise ReportDateError("start_date cannot be after end_date.")
    if e_date > local_today:
        raise ReportDateError("Future reporting dates are not permitted.")

    span_days = (e_date - s_date).days + 1
    if span_days > max_days:
        raise ReportDateError(
            f"Reporting range ({span_days} days) exceeds maximum allowed {max_days} days."
        )

    start_utc = _local_day_start_utc(s_date, tz)
    end_utc_excl = _local_day_start_utc(e_date + timedelta(days=1), tz)
    is_partial = e_date == local_today
    effective_end_utc = min(end_utc_excl, snap_utc) if is_partial else end_utc_excl

    # Choose granularity
    if granularity:
        clean_gran = granularity.strip().lower()
        if clean_gran not in VALID_GRANULARITIES:
            raise ReportDateError(f"Unsupported granularity '{granularity}'.")
    else:
        if span_days <= 31:
            clean_gran = "daily"
        elif span_days <= 120:
            clean_gran = "weekly"
        else:
            clean_gran = "monthly"

    # Compute comparison window
    unequal_dur = False
    comp_note = "Preceding equal-length period"
    if clean_preset == "this_month":
        prev_mo = 12 if local_today.month == 1 else local_today.month - 1
        prev_yr = local_today.year - 1 if local_today.month == 1 else local_today.year
        prev_s = date(prev_yr, prev_mo, 1)
        prev_max_e = _month_end(prev_yr, prev_mo)
        elapsed_idx = local_today.day
        prev_e = min(date(prev_yr, prev_mo, min(elapsed_idx, prev_max_e.day)), prev_max_e)
        prev_s_utc = _local_day_start_utc(prev_s, tz)
        # Match elapsed local time on the final day when same day-of-month exists
        if prev_e.day == local_today.day:
            prev_e_dt = datetime.combine(prev_e, local_now.timetz()).astimezone(timezone.utc)
        else:
            prev_e_dt = _local_day_start_utc(prev_e + timedelta(days=1), tz)
            unequal_dur = True
        comp_note = "Same elapsed portion of previous month"
    elif clean_preset == "last_month":
        prev_mo = 12 if s_date.month == 1 else s_date.month - 1
        prev_yr = s_date.year - 1 if s_date.month == 1 else s_date.year
        prev_s = date(prev_yr, prev_mo, 1)
        prev_e = _month_end(prev_yr, prev_mo)
        prev_s_utc = _local_day_start_utc(prev_s, tz)
        prev_e_dt = _local_day_start_utc(prev_e + timedelta(days=1), tz)
        unequal_dur = (e_date - s_date).days != (prev_e - prev_s).days
        comp_note = "Previous calendar month" + (" (unequal calendar days)" if unequal_dur else "")
    elif clean_preset == "this_week":
        prev_s = s_date - timedelta(days=7)
        prev_e = e_date - timedelta(days=7)
        prev_s_utc = _local_day_start_utc(prev_s, tz)
        prev_e_dt = datetime.combine(prev_e, local_now.timetz()).astimezone(timezone.utc)
        comp_note = "Same elapsed portion of previous week"
    elif clean_preset == "this_year":
        prev_s = date(local_today.year - 1, 1, 1)
        prev_max_e = date(local_today.year - 1, 12, 31)
        try:
            prev_e = date(local_today.year - 1, local_today.month, local_today.day)
        except ValueError:
            prev_e = date(local_today.year - 1, 2, 28)
            unequal_dur = True
        prev_e = min(prev_e, prev_max_e)
        prev_s_utc = _local_day_start_utc(prev_s, tz)
        prev_e_dt = datetime.combine(prev_e, local_now.timetz()).astimezone(timezone.utc)
        comp_note = "Same elapsed portion of previous year"
    elif clean_preset == "last_year":
        prev_s = date(s_date.year - 1, 1, 1)
        prev_e = date(s_date.year - 1, 12, 31)
        prev_s_utc = _local_day_start_utc(prev_s, tz)
        prev_e_dt = _local_day_start_utc(prev_e + timedelta(days=1), tz)
        unequal_dur = (e_date - s_date).days != (prev_e - prev_s).days
        comp_note = "Previous calendar year" + (" (leap-year difference)" if unequal_dur else "")
    else:
        prev_e = s_date - timedelta(days=1)
        prev_s = prev_e - timedelta(days=span_days - 1)
        prev_s_utc = _local_day_start_utc(prev_s, tz)
        prev_e_dt = _local_day_start_utc(prev_e + timedelta(days=1), tz)

    return ResolvedDateWindow(
        preset=clean_preset,
        timezone_name=tz_clean,
        start_date=s_date,
        end_date=e_date,
        start_utc=start_utc,
        end_utc_exclusive=end_utc_excl,
        effective_end_utc=effective_end_utc,
        snapshot_as_of_utc=snap_utc,
        is_partial_current_period=is_partial,
        granularity=clean_gran,
        prev_start_date=prev_s,
        prev_end_date=prev_e,
        prev_start_utc=prev_s_utc,
        prev_end_utc_exclusive=prev_e_dt,
        comparison_unequal_duration=unequal_dur,
        comparison_note=comp_note,
    )
