"""Provider template approval registry, parameter validation, and SMS segment estimation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional

SUPPORTED_LANGUAGES = ("en-IN", "hi-IN", "te-IN", "ta-IN", "kn-IN")
VALID_TEMPLATE_STATUSES = frozenset(
    {"LOCAL_SIMULATION", "PENDING_APPROVAL", "APPROVED", "REJECTED", "DISABLED"}
)

_GSM7_BASIC = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞ\x1bÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
_GSM7_EXTENDED = set("^{}\\[~]|€")


@dataclass(frozen=True)
class TemplateSpec:
    template_key: str
    channel: str
    language: str
    provider_template_name: str
    dlt_template_id: str
    status: str
    required_params: tuple[str, ...] = ("customer_name", "amount_display", "shop_name")
    max_param_length: int = 80
    unicode_safe: bool = True


_META_LANG_MAP = {
    "en-IN": "en_IN",
    "hi-IN": "hi",
    "te-IN": "te",
    "ta-IN": "ta",
    "kn-IN": "kn",
}


def get_template_spec(
    *,
    channel: str,
    language: str,
    status_override: Optional[str] = None,
    dlt_template_id: str = "",
) -> TemplateSpec:
    """Return the canonical template specification for a channel and language."""
    ch = channel.upper()
    lang = language if language in SUPPORTED_LANGUAGES else "en-IN"
    st = status_override if status_override in VALID_TEMPLATE_STATUSES else "LOCAL_SIMULATION"
    lang_slug = lang.lower().replace("-", "_")
    return TemplateSpec(
        template_key=f"monthly_balance_v1_{ch.lower()}_{lang_slug}",
        channel=ch,
        language=lang,
        provider_template_name=f"vk_monthly_balance_{_META_LANG_MAP.get(lang, 'en_IN')}",
        dlt_template_id=dlt_template_id.strip(),
        status=st,
    )


def validate_template_parameters(
    spec: TemplateSpec,
    params: Mapping[str, str],
    *,
    require_approved: bool = False,
) -> tuple[bool, str]:
    """Validate template approval status and sanitize parameters before provider calls."""
    if require_approved and spec.status != "APPROVED":
        return False, f"TEMPLATE_NOT_APPROVED:{spec.status}"
    if spec.status in ("REJECTED", "DISABLED"):
        return False, f"TEMPLATE_{spec.status}"
    for key in spec.required_params:
        raw = params.get(key)
        if raw is None or not str(raw).strip():
            return False, f"MISSING_PARAM:{key}"
        val = str(raw)
        if len(val) > spec.max_param_length:
            return False, f"PARAM_TOO_LONG:{key}"
        if any(ch in val for ch in ("\r", "\n", "\x00", "\t")):
            return False, f"INVALID_CONTROL_CHAR:{key}"
    return True, "OK"


def estimate_sms_segments(text: str) -> tuple[str, int]:
    """Estimate SMS encoding (GSM7 vs UCS2) and segment count per Indian carrier rules."""
    if not text:
        return "GSM7", 0
    gsm_len = 0
    is_gsm7 = True
    for ch in text:
        if ch in _GSM7_BASIC:
            gsm_len += 1
        elif ch in _GSM7_EXTENDED:
            gsm_len += 2
        else:
            is_gsm7 = False
            break
    if is_gsm7:
        if gsm_len <= 160:
            return "GSM7", 1
        return "GSM7", (gsm_len + 152) // 153
    ucs_len = len(text)
    if ucs_len <= 70:
        return "UCS2", 1
    return "UCS2", (ucs_len + 66) // 67
