"""Customer and channel eligibility evaluation with explicit reason codes."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from backend.db.models import Customer, CustomerConsent, Shop

VALID_INDIAN_MOBILE_RE = re.compile(r"^[6-9]\d{9}$")

ELIGIBLE = "ELIGIBLE"
SHOP_REMINDERS_DISABLED = "SHOP_REMINDERS_DISABLED"
CHANNEL_DISABLED = "CHANNEL_DISABLED"
CUSTOMER_ARCHIVED = "CUSTOMER_ARCHIVED"
NO_OUTSTANDING_BALANCE = "NO_OUTSTANDING_BALANCE"
MISSING_PHONE = "MISSING_PHONE"
INVALID_PHONE = "INVALID_PHONE"
NO_CHANNEL_CONSENT = "NO_CHANNEL_CONSENT"
CONSENT_WITHDRAWN = "CONSENT_WITHDRAWN"
RECIPIENT_CHANGED = "RECIPIENT_CHANGED"
ALREADY_PROCESSED = "ALREADY_PROCESSED"
OUTSIDE_SCHEDULE_WINDOW = "OUTSIDE_SCHEDULE_WINDOW"

COMPLETED_STATUSES = frozenset(
    {"SIMULATED", "TEST_COMPLETED", "PROVIDER_ACCEPTED", "SENT", "DELIVERED", "READ", "DELIVERY_UNKNOWN"}
)


def normalize_mobile_10(phone: Optional[str]) -> str:
    """Normalize a stored phone string to 10 digits if possible."""
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits


def mask_phone_display(phone: Optional[str]) -> str:
    norm = normalize_mobile_10(phone)
    if len(norm) == 10:
        return f"******{norm[-4:]}"
    return "—"


@dataclass(frozen=True)
class ChannelEligibilityResult:
    channel: str
    eligible: bool
    reason: str
    normalized_phone: str
    consent_granted_at: Optional[datetime]
    consent_revision: Optional[int] = None


def evaluate_customer_channel_eligibility(
    *,
    shop: Shop,
    customer: Customer,
    channel: str,
    balance_paise: int,
    consent: Optional[CustomerConsent],
    existing_status: Optional[str] = None,
    require_shop_auto_enabled: bool = False,
    expected_phone_snapshot: Optional[str] = None,
    expected_consent_at: Optional[datetime] = None,
    expected_consent_revision: Optional[int] = None,
) -> ChannelEligibilityResult:
    """Evaluate all eligibility rules for a single (customer, channel) pair."""
    ch = channel.upper()
    norm_phone = normalize_mobile_10(customer.phone)

    if shop.status != "ACTIVE":
        return ChannelEligibilityResult(ch, False, SHOP_REMINDERS_DISABLED, norm_phone, None)
    if require_shop_auto_enabled and not bool(shop.auto_reminders_enabled):
        return ChannelEligibilityResult(ch, False, SHOP_REMINDERS_DISABLED, norm_phone, None)
    if ch == "SMS" and not bool(shop.reminder_sms_enabled):
        return ChannelEligibilityResult(ch, False, CHANNEL_DISABLED, norm_phone, None)
    if ch == "WHATSAPP" and not bool(shop.reminder_whatsapp_enabled):
        return ChannelEligibilityResult(ch, False, CHANNEL_DISABLED, norm_phone, None)

    if customer.is_archived:
        return ChannelEligibilityResult(ch, False, CUSTOMER_ARCHIVED, norm_phone, None)
    if int(balance_paise) <= 0:
        return ChannelEligibilityResult(ch, False, NO_OUTSTANDING_BALANCE, norm_phone, None)
    if not (customer.phone or "").strip():
        return ChannelEligibilityResult(ch, False, MISSING_PHONE, norm_phone, None)
    if not VALID_INDIAN_MOBILE_RE.match(norm_phone):
        return ChannelEligibilityResult(ch, False, INVALID_PHONE, norm_phone, None)

    if expected_phone_snapshot is not None and norm_phone != expected_phone_snapshot:
        return ChannelEligibilityResult(ch, False, RECIPIENT_CHANGED, norm_phone, None)

    if consent is None:
        return ChannelEligibilityResult(ch, False, NO_CHANNEL_CONSENT, norm_phone, None)
    if not bool(consent.is_consented):
        return ChannelEligibilityResult(ch, False, CONSENT_WITHDRAWN, norm_phone, None)

    consent_ts = getattr(consent, "consented_at", None) or consent.updated_at
    consent_rev = int(getattr(consent, "consent_revision", 1) or 1)
    consent_phone_bound = (getattr(consent, "consent_recipient_phone", "") or "").strip()
    if consent_phone_bound and normalize_mobile_10(consent_phone_bound) != norm_phone:
        return ChannelEligibilityResult(ch, False, RECIPIENT_CHANGED, norm_phone, consent_ts, consent_rev)
    if expected_consent_revision is not None and consent_rev != int(expected_consent_revision):
        return ChannelEligibilityResult(ch, False, RECIPIENT_CHANGED, norm_phone, consent_ts, consent_rev)
    if expected_consent_at is not None and consent_ts is not None:
        # Compare UTC timestamps at microsecond precision so same-second regrants are detected
        c_utc = (
            consent_ts.replace(tzinfo=timezone.utc)
            if consent_ts.tzinfo is None
            else consent_ts.astimezone(timezone.utc)
        )
        e_utc = (
            expected_consent_at.replace(tzinfo=timezone.utc)
            if expected_consent_at.tzinfo is None
            else expected_consent_at.astimezone(timezone.utc)
        )
        if c_utc != e_utc:
            return ChannelEligibilityResult(ch, False, RECIPIENT_CHANGED, norm_phone, consent_ts, consent_rev)

    if existing_status in COMPLETED_STATUSES:
        return ChannelEligibilityResult(ch, False, ALREADY_PROCESSED, norm_phone, consent_ts, consent_rev)

    return ChannelEligibilityResult(ch, True, ELIGIBLE, norm_phone, consent_ts, consent_rev)
