"""Deterministic 5-language SMS and WhatsApp reminder templates (Phase 14)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
from urllib.parse import quote

from backend.models import format_inr

SUPPORTED_TEMPLATE_LANGUAGES = ("en-IN", "hi-IN", "te-IN", "ta-IN", "kn-IN")
TEMPLATE_VERSION = "v1"


@dataclass(frozen=True)
class RenderedReminderMessage:
    channel: str
    language: str
    template_id: str
    template_version: str
    text: str
    template_variables: dict[str, str]


def resolve_customer_reminder_language(
    customer_lang: Optional[str],
    shop_default_lang: Optional[str] = "en-IN",
) -> str:
    """Use customer's preferred language, falling back to shop default, then en-IN."""
    for cand in (customer_lang, shop_default_lang, "en-IN"):
        if cand and cand.strip() in SUPPORTED_TEMPLATE_LANGUAGES:
            return cand.strip()
    return "en-IN"


def _clean_display_name(val: str, fallback: str, max_len: int = 60) -> str:
    cleaned = " ".join((val or "").strip().split())
    if not cleaned:
        return fallback
    return cleaned[:max_len]


def render_reminder_message(
    *,
    channel: str,
    customer_name: str,
    shop_name: str,
    balance_paise: int,
    customer_language: Optional[str],
    shop_default_language: Optional[str] = "en-IN",
) -> RenderedReminderMessage:
    """Render a polite, non-threatening balance reminder in the customer's language."""
    lang = resolve_customer_reminder_language(customer_language, shop_default_language)
    cname = _clean_display_name(customer_name, "Customer", max_len=50)
    sname = _clean_display_name(shop_name, "Shop", max_len=50)
    amt = format_inr(max(0, int(balance_paise)))

    sms_templates = {
        "en-IN": (
            f"Namaste {cname}, your current khata balance at {sname} is {amt}. "
            f"Please pay at your convenience or contact {sname}. - VoiceKhata"
        ),
        "hi-IN": (
            f"नमस्ते {cname}, {sname} में आपका वर्तमान खाता बकाया {amt} है। "
            f"कृपया सुविधा अनुसार भुगतान करें या {sname} से संपर्क करें। - VoiceKhata"
        ),
        "te-IN": (
            f"నమస్తే {cname}, {sname} లో మీ ప్రస్తుత ఖాతా బాకీ {amt}. "
            f"దయచేసి మీ వీలును బట్టి చెల్లించండి లేదా {sname} ను సంప్రదించండి. - VoiceKhata"
        ),
        "ta-IN": (
            f"வணக்கம் {cname}, {sname} கடையில் உங்கள் தற்போதைய கணக்கு பாக்கி {amt}. "
            f"தயவுசெய்து வசதிப்படி செலுத்தவும் அல்லது {sname} ஐ தொடர்பு கொள்ளவும். - VoiceKhata"
        ),
        "kn-IN": (
            f"ನಮಸ್ಕಾರ {cname}, {sname} ನಲ್ಲಿ ನಿಮ್ಮ ಪ್ರಸ್ತುತ ಖಾತಾ ಬಾಕಿ {amt}. "
            f"ದಯವಿಟ್ಟು ನಿಮ್ಮ ಅನುಕೂಲಕ್ಕೆ ತಕ್ಕಂತೆ ಪಾವತಿಸಿ ಅಥವಾ {sname} ಅನ್ನು ಸಂಪರ್ಕಿಸಿ. - VoiceKhata"
        ),
    }

    wa_templates = {
        "en-IN": (
            f"Namaste {cname},\n"
            f"This is a gentle reminder from {sname}.\n"
            f"Your current khata balance is {amt}.\n"
            f"Please pay at your convenience or reach out to {sname} for any questions.\n"
            f"Thank you — VoiceKhata"
        ),
        "hi-IN": (
            f"नमस्ते {cname},\n"
            f"{sname} की ओर से विनम्र सूचना।\n"
            f"आपका वर्तमान खाता बकाया {amt} है।\n"
            f"कृपया अपनी सुविधा अनुसार भुगतान करें या किसी भी जानकारी के लिए {sname} से संपर्क करें।\n"
            f"धन्यवाद — VoiceKhata"
        ),
        "te-IN": (
            f"నమస్తే {cname},\n"
            f"{sname} నుండి సున్నితమైన గుర్తుచేయడం.\n"
            f"మీ ప్రస్తుత ఖాతా బాకీ {amt}.\n"
            f"దయచేసి మీ వీలును బట్టి చెల్లించండి లేదా వివరాల కోసం {sname} ను సంప్రదించండి.\n"
            f"ధన్యవాదాలు — VoiceKhata"
        ),
        "ta-IN": (
            f"வணக்கம் {cname},\n"
            f"{sname} கடையிலிருந்து அன்பான நினைவூட்டல்.\n"
            f"உங்கள் தற்போதைய கணக்கு பாக்கி {amt}.\n"
            f"தயவுசெய்து உங்கள் வசதிப்படி செலுத்தவும் அல்லது விவரங்களுக்கு {sname} ஐ தொடர்பு கொள்ளவும்.\n"
            f"நன்றி — VoiceKhata"
        ),
        "kn-IN": (
            f"ನಮಸ್ಕಾರ {cname},\n"
            f"{sname} ವತಿಯಿಂದ ವಿನಮ್ರ ನೆನಪಿಸುವಿಕೆ.\n"
            f"ನಿಮ್ಮ ಪ್ರಸ್ತುತ ಖಾತಾ ಬಾಕಿ {amt}.\n"
            f"ದಯವಿಟ್ಟು ನಿಮ್ಮ ಅನುಕೂಲಕ್ಕೆ ತಕ್ಕಂತೆ ಪಾವತಿಸಿ ಅಥವಾ ಮಾಹಿತಿಗಾಗಿ {sname} ಅನ್ನು ಸಂಪರ್ಕಿಸಿ.\n"
            f"ಧನ್ಯವಾದಗಳು — VoiceKhata"
        ),
    }

    norm_channel = channel.upper()
    text = (
        wa_templates.get(lang, wa_templates["en-IN"])
        if norm_channel == "WHATSAPP"
        else sms_templates.get(lang, sms_templates["en-IN"])
    )
    tpl_id = f"khata_monthly_balance_{norm_channel.lower()}_{lang.replace('-', '_').lower()}"
    return RenderedReminderMessage(
        channel=norm_channel,
        language=lang,
        template_id=tpl_id,
        template_version=TEMPLATE_VERSION,
        text=text,
        template_variables={
            "customer_name": cname,
            "shop_name": sname,
            "amount_display": amt,
        },
    )


def build_sms_uri(phone_10: str, message_text: str) -> str:
    """Build a standards-compliant sms: URI with +91 E.164 recipient and percent-encoded body."""
    digits = "".join(ch for ch in (phone_10 or "") if ch.isdigit())
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    if len(digits) != 10:
        return ""
    encoded_body = quote(message_text or "", safe="")
    return f"sms:+91{digits}?body={encoded_body}"
