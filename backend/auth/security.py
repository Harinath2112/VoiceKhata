"""Cryptographic helpers for Indian mobile normalization, keyed OTP digests, and HS256 JWT."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
import uuid
from typing import Any


class TokenValidationError(ValueError):
    """Raised when an access token is invalid, tampered, or expired."""


def normalize_indian_mobile(raw_phone: str) -> str:
    """Normalize valid Indian mobile numbers to E.164 format (+91XXXXXXXXXX)."""
    digits = re.sub(r"[\s\-\(\)\.]+", "", raw_phone.strip())
    if digits.startswith("+"):
        digits = digits[1:]
    if digits.startswith("91") and len(digits) == 12:
        digits = digits[2:]
    elif digits.startswith("0") and len(digits) == 11:
        digits = digits[1:]

    if not re.fullmatch(r"[6-9]\d{9}", digits):
        raise ValueError(
            "Enter a valid 10-digit Indian mobile number (starting with 6, 7, 8, or 9)."
        )
    return f"+91{digits}"


def mask_indian_mobile(e164_phone: str) -> str:
    """Mask a normalized +91XXXXXXXXXX number as +91 ******3210."""
    if len(e164_phone) >= 13:
        return f"{e164_phone[:3]} ******{e164_phone[-4:]}"
    return "******"


def generate_otp_code() -> str:
    """Generate a cryptographically random 6-digit OTP code."""
    return f"{secrets.randbelow(1_000_000):06d}"


def compute_otp_digest(*, secret: str, phone: str, purpose: str, otp: str) -> str:
    """Compute a keyed HMAC-SHA256 digest bound to phone and purpose."""
    msg = f"{phone}|{purpose}|{otp}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def verify_otp_digest(
    *, secret: str, phone: str, purpose: str, otp: str, expected_digest: str
) -> bool:
    """Constant-time verification of a 6-digit OTP against its stored digest."""
    actual = compute_otp_digest(secret=secret, phone=phone, purpose=purpose, otp=otp)
    return hmac.compare_digest(actual, expected_digest)


def generate_refresh_token() -> str:
    """Generate a cryptographically random opaque refresh token."""
    return secrets.token_urlsafe(48)


def compute_token_digest(*, secret: str, token: str) -> str:
    """Compute a keyed HMAC-SHA256 digest for storing refresh tokens safely."""
    return hmac.new(secret.encode("utf-8"), token.encode("utf-8"), hashlib.sha256).hexdigest()


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    if not segment or "=" in segment:
        raise TokenValidationError("Invalid base64url segment.")
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode((segment + padding).encode("ascii"))


def _strict_json_loads(raw: bytes) -> dict[str, Any]:
    def _no_dups(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        obj: dict[str, Any] = {}
        for k, v in pairs:
            if k in obj:
                raise TokenValidationError(f"Duplicate JSON key in token: {k}")
            obj[k] = v
        return obj

    parsed = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_dups)
    if not isinstance(parsed, dict):
        raise TokenValidationError("Token segment must be a JSON object.")
    return parsed


def create_access_token(
    *,
    secret: str,
    user_id: int,
    session_id: int,
    active_shop_id: int | None,
    ttl_seconds: int,
    issuer: str = "voicekhata",
    audience: str = "voicekhata-api",
    now_ts: int | None = None,
) -> str:
    """Create a signed HS256 JWT access token."""
    now = now_ts if now_ts is not None else int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload: dict[str, Any] = {
        "iss": issuer,
        "aud": audience,
        "sub": str(user_id),
        "sid": session_id,
        "shop_id": active_shop_id,
        "iat": now,
        "nbf": now,
        "exp": now + ttl_seconds,
        "jti": uuid.uuid4().hex,
    }
    h_b64 = _b64url_encode(json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    p_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{h_b64}.{p_b64}.{_b64url_encode(sig)}"


def decode_access_token(
    *,
    token: str,
    secret: str,
    issuer: str = "voicekhata",
    audience: str = "voicekhata-api",
    now_ts: int | None = None,
    clock_skew_seconds: int = 60,
) -> dict[str, Any]:
    """Validate HS256 signature, algorithm, duplicate keys, issuer, audience, and timestamps."""
    parts = token.split(".")
    if len(parts) != 3:
        raise TokenValidationError("Malformed token.")
    h_b64, p_b64, s_b64 = parts

    try:
        header = _strict_json_loads(_b64url_decode(h_b64))
        payload = _strict_json_loads(_b64url_decode(p_b64))
        provided_sig = _b64url_decode(s_b64)
    except TokenValidationError:
        raise
    except Exception as exc:
        raise TokenValidationError("Invalid token encoding.") from exc

    if header.get("alg") != "HS256":
        raise TokenValidationError("Unsupported token algorithm.")
    if "typ" in header and header.get("typ") != "JWT":
        raise TokenValidationError("Unsupported token type.")

    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    expected_sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    if not hmac.compare_digest(provided_sig, expected_sig):
        raise TokenValidationError("Invalid token signature.")

    now = now_ts if now_ts is not None else int(time.time())
    if payload.get("iss") != issuer or payload.get("aud") != audience:
        raise TokenValidationError("Invalid token issuer or audience.")

    exp = payload.get("exp")
    iat = payload.get("iat")
    nbf = payload.get("nbf")
    if type(exp) is not int or exp <= now:
        raise TokenValidationError("Token expired.")
    if type(iat) is not int or iat > now + clock_skew_seconds:
        raise TokenValidationError("Invalid token issued-at claim.")
    if nbf is not None and (type(nbf) is not int or nbf > now + clock_skew_seconds):
        raise TokenValidationError("Token not yet valid.")

    sub = payload.get("sub")
    sid = payload.get("sid")
    jti = payload.get("jti")
    if not isinstance(sub, str) or not sub.isdigit() or int(sub) <= 0:
        raise TokenValidationError("Invalid token subject.")
    if type(sid) is not int or sid <= 0:
        raise TokenValidationError("Invalid token session.")
    if not isinstance(jti, str) or not jti:
        raise TokenValidationError("Missing token identifier.")

    return payload
