"""HMAC-signed, bounded conversational context envelopes for Phase 13."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass
from typing import Optional


DEFAULT_CONTEXT_TTL_SECONDS = 600


def get_context_ttl_seconds() -> int:
    """Return bounded conversation context lifetime in seconds (default 600s / 10m)."""
    raw = os.environ.get("VOICEKHATA_CONTEXT_TTL_SECONDS", "").strip()
    if raw.isdigit():
        return max(30, min(3600, int(raw)))
    return DEFAULT_CONTEXT_TTL_SECONDS


class ConversationContextError(ValueError):
    """Raised when a conversation context token is invalid, expired, or mismatched."""

    def __init__(self, message: str, *, expired: bool = False) -> None:
        super().__init__(message)
        self.expired = expired


@dataclass(frozen=True)
class VerifiedConversationContext:
    version: int
    user_id: int
    session_id: int
    shop_id: int
    shop_context_version: int
    customer_id: Optional[int]
    customer_name: Optional[str]
    last_intent: Optional[str]
    last_metric: Optional[str]
    last_period: Optional[str]
    last_n_days: Optional[int]
    last_start_date: Optional[str]
    last_end_date: Optional[str]
    last_focus: Optional[str]
    last_limit: int
    last_threshold_paise: Optional[int]
    last_threshold_max_paise: Optional[int]
    language: str
    issued_at: int
    expires_at: int


def _derive_context_key(secret: str) -> bytes:
    """Derive a domain-separated signing key distinct from auth and confirmation tokens."""
    return hmac.new(
        secret.encode("utf-8"),
        b"voicekhata:r3:conversation-context:v1",
        hashlib.sha256,
    ).digest()


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def sign_conversation_context(
    *,
    secret: str,
    user_id: int,
    session_id: int,
    shop_id: int,
    shop_context_version: int,
    customer_id: Optional[int] = None,
    customer_name: Optional[str] = None,
    last_intent: Optional[str] = None,
    last_metric: Optional[str] = None,
    last_period: Optional[str] = None,
    last_n_days: Optional[int] = None,
    last_start_date: Optional[str] = None,
    last_end_date: Optional[str] = None,
    last_focus: Optional[str] = None,
    last_limit: int = 10,
    last_threshold_paise: Optional[int] = None,
    last_threshold_max_paise: Optional[int] = None,
    language: str = "en-IN",
    ttl_seconds: Optional[int] = None,
    now_ts: Optional[int] = None,
) -> tuple[str, int]:
    """Create a domain-separated HMAC-SHA256 signed conversation context token."""
    issued = int(time.time()) if now_ts is None else int(now_ts)
    ttl = get_context_ttl_seconds() if ttl_seconds is None else max(1, int(ttl_seconds))
    exp = issued + ttl
    body: dict[str, object] = {
        "ver": 1,
        "uid": int(user_id),
        "sid": int(session_id),
        "shop": int(shop_id),
        "scv": int(shop_context_version),
        "cid": int(customer_id) if customer_id is not None else None,
        "cname": str(customer_name)[:80] if customer_name else None,
        "intent": str(last_intent)[:48] if last_intent else None,
        "metric": str(last_metric)[:32] if last_metric else None,
        "period": str(last_period)[:24] if last_period else None,
        "ndays": int(last_n_days) if last_n_days is not None else None,
        "sdate": str(last_start_date)[:16] if last_start_date else None,
        "edate": str(last_end_date)[:16] if last_end_date else None,
        "focus": str(last_focus)[:16] if last_focus else None,
        "lim": max(1, min(20, int(last_limit))),
        "tmin": int(last_threshold_paise) if last_threshold_paise is not None else None,
        "tmax": int(last_threshold_max_paise) if last_threshold_max_paise is not None else None,
        "lang": str(language)[:16],
        "iat": issued,
        "exp": exp,
    }
    encoded = _b64url_encode(json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    key = _derive_context_key(secret)
    sig = hmac.new(key, encoded.encode("ascii"), hashlib.sha256).digest()
    return f"{encoded}.{_b64url_encode(sig)}", exp


def verify_conversation_context(
    *,
    secret: str,
    token: str,
    expected_user_id: int,
    expected_session_id: int,
    expected_shop_id: int,
    expected_shop_context_version: int,
    now_ts: Optional[int] = None,
) -> VerifiedConversationContext:
    """Verify signature, expiration, and user/session/shop/context-version binding."""
    if not token or "." not in token:
        raise ConversationContextError("Malformed conversation context token.")
    try:
        encoded, sig_b64 = token.split(".", 1)
        expected_sig = hmac.new(_derive_context_key(secret), encoded.encode("ascii"), hashlib.sha256).digest()
        actual_sig = _b64url_decode(sig_b64)
    except Exception as exc:
        raise ConversationContextError("Malformed conversation context token.") from exc

    if not hmac.compare_digest(expected_sig, actual_sig):
        raise ConversationContextError("Invalid conversation context signature.")

    try:
        data = json.loads(_b64url_decode(encoded).decode("utf-8"))
    except Exception as exc:
        raise ConversationContextError("Malformed conversation context payload.") from exc

    if not isinstance(data, dict) or int(data.get("ver", 0)) != 1:
        raise ConversationContextError("Unsupported conversation context version.")

    now = int(time.time()) if now_ts is None else int(now_ts)
    exp = int(data.get("exp", 0))
    if now > exp:
        raise ConversationContextError("Conversation context expired.", expired=True)

    if int(data.get("uid", -1)) != int(expected_user_id):
        raise ConversationContextError("Conversation context user mismatch.")
    if int(data.get("sid", -1)) != int(expected_session_id):
        raise ConversationContextError("Conversation context session mismatch.")
    if int(data.get("shop", -1)) != int(expected_shop_id):
        raise ConversationContextError("Conversation context shop mismatch.")
    if int(data.get("scv", -1)) != int(expected_shop_context_version):
        raise ConversationContextError("Conversation context shop version mismatch.")

    raw_cid = data.get("cid")
    cid = int(raw_cid) if raw_cid is not None else None
    raw_lim = int(data.get("lim", 10))
    return VerifiedConversationContext(
        version=1,
        user_id=int(data["uid"]),
        session_id=int(data["sid"]),
        shop_id=int(data["shop"]),
        shop_context_version=int(data["scv"]),
        customer_id=cid,
        customer_name=str(data["cname"]) if data.get("cname") else None,
        last_intent=str(data["intent"]) if data.get("intent") else None,
        last_metric=str(data["metric"]) if data.get("metric") else None,
        last_period=str(data["period"]) if data.get("period") else None,
        last_n_days=int(data["ndays"]) if data.get("ndays") is not None else None,
        last_start_date=str(data["sdate"]) if data.get("sdate") else None,
        last_end_date=str(data["edate"]) if data.get("edate") else None,
        last_focus=str(data["focus"]) if data.get("focus") else None,
        last_limit=max(1, min(20, raw_lim)),
        last_threshold_paise=int(data["tmin"]) if data.get("tmin") is not None else None,
        last_threshold_max_paise=int(data["tmax"]) if data.get("tmax") is not None else None,
        language=str(data.get("lang") or "en-IN"),
        issued_at=int(data.get("iat", 0)),
        expires_at=exp,
    )
