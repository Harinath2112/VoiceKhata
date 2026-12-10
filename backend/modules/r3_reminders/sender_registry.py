"""Shop-scoped sender binding resolution and collision-resistant sender fingerprinting."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Optional

from .config import MessagingProviderConfig, redact_secret


def sender_fingerprint(provider_name: str, account_ref: str, sender_ref: str) -> str:
    """Return a 64-char SHA-256 hex fingerprint binding provider, account, and exact sender identity."""
    raw = f"{(provider_name or '').strip()}:{(account_ref or '').strip()}:{(sender_ref or '').strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class SenderBinding:
    shop_id: int
    channel: str
    provider_name: str
    sender_ref: str
    account_ref: str
    masked_sender_ref: str
    sender_fingerprint: str
    active: bool = True


def resolve_shop_sender(
    cfg: MessagingProviderConfig,
    *,
    shop_id: int,
    channel: str,
    shop_sender_override: Optional[str] = None,
) -> Optional[SenderBinding]:
    """Resolve the active sender identity scoped to a shop and channel."""
    ch = channel.upper()
    if ch == "WHATSAPP":
        sender_id = (shop_sender_override or cfg.whatsapp_phone_number_id or "").strip()
        if not sender_id:
            return None
        acct = (cfg.whatsapp_waba_id or "").strip()
        return SenderBinding(
            shop_id=shop_id,
            channel="WHATSAPP",
            provider_name="META_CLOUD_API",
            sender_ref=sender_id,
            account_ref=acct,
            masked_sender_ref=redact_secret(sender_id),
            sender_fingerprint=sender_fingerprint("META_CLOUD_API", acct, sender_id),
            active=True,
        )
    if ch == "SMS":
        sender_id = (
            shop_sender_override
            or cfg.twilio_messaging_service_sid
            or cfg.twilio_from_number
            or ""
        ).strip()
        if not sender_id:
            return None
        acct = (cfg.twilio_account_sid or "").strip()
        return SenderBinding(
            shop_id=shop_id,
            channel="SMS",
            provider_name="TWILIO_PROGRAMMABLE_SMS",
            sender_ref=sender_id,
            account_ref=acct,
            masked_sender_ref=redact_secret(sender_id),
            sender_fingerprint=sender_fingerprint("TWILIO_PROGRAMMABLE_SMS", acct, sender_id),
            active=True,
        )
    return None
