"""Phase 15 messaging provider configuration and fail-closed readiness checks."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Optional

VALID_EXECUTION_MODES = frozenset({"SIMULATION", "TEST", "LIVE"})
# Architectural Phase 15 safety lock: LIVE external delivery remains disabled across all modes.
PHASE_15_LIVE_DELIVERY_ENABLED = False


def redact_secret(value: Optional[str]) -> str:
    """Return a safe masked representation of a secret without leaking credentials."""
    raw = (value or "").strip()
    if not raw:
        return ""
    if len(raw) >= 8:
        return f"****{raw[-4:]}"
    return "****"


def _parse_int(raw: Optional[str], default: int, *, minimum: int = 1, maximum: int = 10_000_000) -> int:
    try:
        val = int((raw or "").strip())
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, val))


def _parse_float(raw: Optional[str], default: float, *, minimum: float = 0.5, maximum: float = 30.0) -> float:
    try:
        val = float((raw or "").strip())
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, val))


@dataclass(frozen=True)
class MessagingProviderConfig:
    execution_mode: str = "SIMULATION"
    live_enabled: bool = False
    whatsapp_access_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_waba_id: str = ""
    whatsapp_app_secret: str = ""
    whatsapp_webhook_verify_token: str = ""
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_from_number: str = ""
    twilio_messaging_service_sid: str = ""
    twilio_dlt_entity_id: str = ""
    twilio_dlt_template_id: str = ""
    twilio_webhook_public_url: str = ""
    request_timeout_seconds: float = 10.0
    daily_shop_cap: int = 250
    monthly_shop_cap: int = 2000
    monthly_budget_paise: int = 100_000
    per_minute_rate_limit: int = 30
    max_webhook_body_bytes: int = 65_536

    @property
    def is_live_allowed(self) -> bool:
        """LIVE mode is fail-closed in Phase 15 regardless of env or constructor flags."""
        return bool(
            PHASE_15_LIVE_DELIVERY_ENABLED
            and self.execution_mode == "LIVE"
            and self.live_enabled
        )


def get_messaging_provider_config() -> MessagingProviderConfig:
    """Load messaging provider configuration from environment variables safely."""
    raw_mode = (os.getenv("VOICEKHATA_MESSAGING_MODE") or "SIMULATION").strip().upper()
    mode = raw_mode if raw_mode in VALID_EXECUTION_MODES else "SIMULATION"
    raw_live = (os.getenv("VOICEKHATA_MESSAGING_LIVE_ENABLED") or "false").strip().lower()
    live_flag = bool(PHASE_15_LIVE_DELIVERY_ENABLED and raw_live == "true" and mode == "LIVE")
    return MessagingProviderConfig(
        execution_mode=mode,
        live_enabled=live_flag,
        whatsapp_access_token=(os.getenv("VOICEKHATA_WA_ACCESS_TOKEN") or "").strip(),
        whatsapp_phone_number_id=(os.getenv("VOICEKHATA_WA_PHONE_NUMBER_ID") or "").strip(),
        whatsapp_waba_id=(os.getenv("VOICEKHATA_WA_WABA_ID") or "").strip(),
        whatsapp_app_secret=(os.getenv("VOICEKHATA_WA_APP_SECRET") or "").strip(),
        whatsapp_webhook_verify_token=(os.getenv("VOICEKHATA_WA_WEBHOOK_VERIFY_TOKEN") or "").strip(),
        twilio_account_sid=(os.getenv("VOICEKHATA_TWILIO_ACCOUNT_SID") or "").strip(),
        twilio_auth_token=(os.getenv("VOICEKHATA_TWILIO_AUTH_TOKEN") or "").strip(),
        twilio_from_number=(os.getenv("VOICEKHATA_TWILIO_FROM_NUMBER") or "").strip(),
        twilio_messaging_service_sid=(os.getenv("VOICEKHATA_TWILIO_MESSAGING_SERVICE_SID") or "").strip(),
        twilio_dlt_entity_id=(os.getenv("VOICEKHATA_TWILIO_DLT_ENTITY_ID") or "").strip(),
        twilio_dlt_template_id=(os.getenv("VOICEKHATA_TWILIO_DLT_TEMPLATE_ID") or "").strip(),
        twilio_webhook_public_url=(os.getenv("VOICEKHATA_TWILIO_WEBHOOK_PUBLIC_URL") or "").strip(),
        request_timeout_seconds=_parse_float(os.getenv("VOICEKHATA_MESSAGING_TIMEOUT_SEC"), 10.0),
        daily_shop_cap=_parse_int(os.getenv("VOICEKHATA_MESSAGING_DAILY_CAP"), 250, maximum=100_000),
        monthly_shop_cap=_parse_int(os.getenv("VOICEKHATA_MESSAGING_MONTHLY_CAP"), 2000, maximum=1_000_000),
        monthly_budget_paise=_parse_int(os.getenv("VOICEKHATA_MESSAGING_MONTHLY_BUDGET_PAISE"), 100_000, maximum=100_000_000),
        per_minute_rate_limit=_parse_int(os.getenv("VOICEKHATA_MESSAGING_PER_MIN_LIMIT"), 30, maximum=1000),
        max_webhook_body_bytes=_parse_int(os.getenv("VOICEKHATA_MESSAGING_MAX_WEBHOOK_BYTES"), 65_536, minimum=1024, maximum=1_048_576),
    )


def validate_provider_readiness(cfg: Optional[MessagingProviderConfig] = None) -> dict[str, Any]:
    """Return non-secret readiness summary for simulation, WhatsApp, and SMS providers."""
    c = cfg or get_messaging_provider_config()

    wa_missing: list[str] = []
    if not c.whatsapp_access_token:
        wa_missing.append("VOICEKHATA_WA_ACCESS_TOKEN")
    if not c.whatsapp_phone_number_id:
        wa_missing.append("VOICEKHATA_WA_PHONE_NUMBER_ID")
    if not c.whatsapp_app_secret:
        wa_missing.append("VOICEKHATA_WA_APP_SECRET")
    if not c.whatsapp_webhook_verify_token:
        wa_missing.append("VOICEKHATA_WA_WEBHOOK_VERIFY_TOKEN")

    sms_missing: list[str] = []
    if not c.twilio_account_sid:
        sms_missing.append("VOICEKHATA_TWILIO_ACCOUNT_SID")
    if not c.twilio_auth_token:
        sms_missing.append("VOICEKHATA_TWILIO_AUTH_TOKEN")
    if not (c.twilio_from_number or c.twilio_messaging_service_sid):
        sms_missing.append("VOICEKHATA_TWILIO_FROM_NUMBER")
    if not c.twilio_dlt_entity_id:
        sms_missing.append("VOICEKHATA_TWILIO_DLT_ENTITY_ID")
    if not c.twilio_dlt_template_id:
        sms_missing.append("VOICEKHATA_TWILIO_DLT_TEMPLATE_ID")

    return {
        "execution_mode": c.execution_mode,
        "live_enabled": bool(c.is_live_allowed),
        "simulation": {
            "provider": "SIMULATED_LOCAL",
            "ready": True,
            "mode": "SIMULATION",
        },
        "whatsapp": {
            "provider": "META_CLOUD_API",
            "configured": len(wa_missing) == 0,
            "live_ready": bool(c.is_live_allowed and len(wa_missing) == 0),
            "webhook_secret_configured": bool(c.whatsapp_app_secret and c.whatsapp_webhook_verify_token),
            "sender_ref": redact_secret(c.whatsapp_phone_number_id),
            "missing_env_vars": wa_missing,
        },
        "sms": {
            "provider": "TWILIO_PROGRAMMABLE_SMS",
            "configured": len(sms_missing) == 0,
            "live_ready": bool(c.is_live_allowed and len(sms_missing) == 0),
            "dlt_configured": bool(c.twilio_dlt_entity_id and c.twilio_dlt_template_id),
            "webhook_secret_configured": bool(c.twilio_auth_token),
            "sender_ref": redact_secret(c.twilio_from_number or c.twilio_messaging_service_sid),
            "missing_env_vars": sms_missing,
        },
        "limits": {
            "daily_shop_cap": c.daily_shop_cap,
            "monthly_shop_cap": c.monthly_shop_cap,
            "monthly_budget_paise": c.monthly_budget_paise,
            "per_minute_rate_limit": c.per_minute_rate_limit,
        },
    }
