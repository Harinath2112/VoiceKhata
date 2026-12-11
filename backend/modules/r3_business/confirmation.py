"""Server-signed confirmation tokens bound to user, session, shop, and shop context version."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from dataclasses import dataclass
from typing import Optional


class ConfirmationTokenError(ValueError):
    """Raised when a transaction confirmation token is invalid, expired, or mismatched."""


@dataclass(frozen=True)
class ConfirmationPayload:
    jti: str
    user_id: int
    session_id: int
    shop_id: int
    shop_context_version: int
    customer_id: int
    tx_type: str
    amount_paise: int
    client_tx_id: str
    expected_balance_paise: int
    exp: int
    reverses_tx_id: Optional[int] = None
    reason_hash: Optional[str] = None


def hash_reversal_reason(reason: str) -> str:
    """Compute a deterministic SHA-256 digest of the normalized reversal reason."""
    normalized = " ".join((reason or "").strip().split()).casefold()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:32]


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def sign_confirmation_token(
    *,
    secret: str,
    user_id: int,
    session_id: int,
    shop_id: int,
    shop_context_version: int,
    customer_id: int,
    tx_type: str,
    amount_paise: int,
    client_tx_id: str,
    expected_balance_paise: int,
    ttl_seconds: int = 300,
    now_ts: Optional[int] = None,
    reverses_tx_id: Optional[int] = None,
    reason_hash: Optional[str] = None,
) -> str:
    """Create an HMAC-SHA256 signed confirmation token bound to exact preview state."""
    issued = int(time.time()) if now_ts is None else int(now_ts)
    body: dict[str, object] = {
        "jti": uuid.uuid4().hex,
        "uid": user_id,
        "sid": session_id,
        "shop": shop_id,
        "scv": shop_context_version,
        "cid": customer_id,
        "typ": tx_type,
        "amt": amount_paise,
        "ctx": client_tx_id,
        "bal": expected_balance_paise,
        "exp": issued + ttl_seconds,
    }
    if reverses_tx_id is not None:
        body["rev"] = int(reverses_tx_id)
    if reason_hash is not None:
        body["rsh"] = str(reason_hash)
    encoded = _b64url_encode(json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    sig = hmac.new(secret.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256).digest()
    return f"{encoded}.{_b64url_encode(sig)}"


def verify_confirmation_token(
    *,
    secret: str,
    token: str,
    expected_user_id: int,
    expected_session_id: int,
    expected_shop_id: int,
    expected_shop_context_version: int,
    expected_customer_id: int,
    expected_tx_type: str,
    expected_amount_paise: int,
    expected_client_tx_id: str,
    expected_reverses_tx_id: Optional[int] = None,
    expected_reason_hash: Optional[str] = None,
    now_ts: Optional[int] = None,
) -> ConfirmationPayload:
    """Verify signature, expiration, and strict context/payload binding."""
    if not token or "." not in token:
        raise ConfirmationTokenError("Missing or malformed confirmation token.")
    parts = token.split(".")
    if len(parts) != 2:
        raise ConfirmationTokenError("Malformed confirmation token.")
    encoded, sig_b64 = parts
    try:
        actual_sig = _b64url_decode(sig_b64)
        expected_sig = hmac.new(secret.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256).digest()
        if not hmac.compare_digest(actual_sig, expected_sig):
            raise ConfirmationTokenError("Invalid confirmation token signature.")
        raw_json = _b64url_decode(encoded).decode("utf-8")
        data = json.loads(raw_json)
    except ConfirmationTokenError:
        raise
    except Exception as exc:
        raise ConfirmationTokenError("Malformed confirmation token payload.") from exc

    if not isinstance(data, dict):
        raise ConfirmationTokenError("Invalid confirmation token structure.")

    required_keys = {"jti", "uid", "sid", "shop", "scv", "cid", "typ", "amt", "ctx", "bal", "exp"}
    if not required_keys.issubset(data.keys()):
        raise ConfirmationTokenError("Incomplete confirmation token.")

    now = int(time.time()) if now_ts is None else int(now_ts)
    if int(data["exp"]) < now:
        raise ConfirmationTokenError("Confirmation token has expired. Please preview again.")

    if (
        int(data["uid"]) != expected_user_id
        or int(data["sid"]) != expected_session_id
        or int(data["shop"]) != expected_shop_id
        or int(data["scv"]) != expected_shop_context_version
    ):
        raise ConfirmationTokenError(
            "Confirmation is no longer valid for the current shop or session. Please preview again."
        )

    if (
        int(data["cid"]) != expected_customer_id
        or str(data["typ"]) != expected_tx_type
        or int(data["amt"]) != expected_amount_paise
        or str(data["ctx"]) != expected_client_tx_id
    ):
        raise ConfirmationTokenError("Confirmation token does not match transaction details.")

    token_rev = int(data["rev"]) if data.get("rev") is not None else None
    token_rsh = str(data["rsh"]) if data.get("rsh") is not None else None
    if token_rev != expected_reverses_tx_id or token_rsh != expected_reason_hash:
        raise ConfirmationTokenError("Confirmation token does not match reversal target or reason.")

    return ConfirmationPayload(
        jti=str(data["jti"]),
        user_id=int(data["uid"]),
        session_id=int(data["sid"]),
        shop_id=int(data["shop"]),
        shop_context_version=int(data["scv"]),
        customer_id=int(data["cid"]),
        tx_type=str(data["typ"]),
        amount_paise=int(data["amt"]),
        client_tx_id=str(data["ctx"]),
        expected_balance_paise=int(data["bal"]),
        exp=int(data["exp"]),
        reverses_tx_id=token_rev,
        reason_hash=token_rsh,
    )


def verify_confirmation_token_for_cancel(
    *,
    secret: str,
    token: str,
    expected_user_id: int,
    expected_session_id: int,
    expected_shop_id: int,
    expected_shop_context_version: int,
    expected_client_tx_id: str,
    expected_reverses_tx_id: Optional[int] = None,
    expected_reason_hash: Optional[str] = None,
    now_ts: Optional[int] = None,
) -> ConfirmationPayload:
    """Verify signature and session/shop/client_tx_id binding for cancelling a pending confirmation."""
    if not token or "." not in token:
        raise ConfirmationTokenError("Missing or malformed confirmation token.")
    parts = token.split(".")
    if len(parts) != 2:
        raise ConfirmationTokenError("Malformed confirmation token.")
    encoded, sig_b64 = parts
    try:
        actual_sig = _b64url_decode(sig_b64)
        expected_sig = hmac.new(secret.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256).digest()
        if not hmac.compare_digest(actual_sig, expected_sig):
            raise ConfirmationTokenError("Invalid confirmation token signature.")
        data = json.loads(_b64url_decode(encoded).decode("utf-8"))
    except ConfirmationTokenError:
        raise
    except Exception as exc:
        raise ConfirmationTokenError("Malformed confirmation token payload.") from exc

    required_keys = {"jti", "uid", "sid", "shop", "scv", "cid", "typ", "amt", "ctx", "bal", "exp"}
    if not isinstance(data, dict) or not required_keys.issubset(data.keys()):
        raise ConfirmationTokenError("Incomplete confirmation token.")

    now = int(time.time()) if now_ts is None else int(now_ts)
    if int(data["exp"]) < now:
        raise ConfirmationTokenError("Confirmation token has already expired.")

    if (
        int(data["uid"]) != expected_user_id
        or int(data["sid"]) != expected_session_id
        or int(data["shop"]) != expected_shop_id
        or int(data["scv"]) != expected_shop_context_version
        or str(data["ctx"]) != expected_client_tx_id
    ):
        raise ConfirmationTokenError("Confirmation token does not match current session or transaction.")

    return ConfirmationPayload(
        jti=str(data["jti"]),
        user_id=int(data["uid"]),
        session_id=int(data["sid"]),
        shop_id=int(data["shop"]),
        shop_context_version=int(data["scv"]),
        customer_id=int(data["cid"]),
        tx_type=str(data["typ"]),
        amount_paise=int(data["amt"]),
        client_tx_id=str(data["ctx"]),
        expected_balance_paise=int(data["bal"]),
        exp=int(data["exp"]),
    )


def hash_transcript_for_disambiguation(transcript: str) -> str:
    """Compute a deterministic SHA-256 digest of the normalized voice transcript."""
    normalized = " ".join((transcript or "").strip().split()).casefold()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:32]


@dataclass(frozen=True)
class DisambiguationPayload:
    jti: str
    user_id: int
    session_id: int
    shop_id: int
    shop_context_version: int
    transcript_hash: str
    language: str
    candidate_ids: tuple[int, ...]
    exp: int


def sign_disambiguation_token(
    *,
    secret: str,
    user_id: int,
    session_id: int,
    shop_id: int,
    shop_context_version: int,
    transcript: str,
    language: str,
    candidate_ids: list[int],
    ttl_seconds: int = 300,
    now_ts: Optional[int] = None,
) -> str:
    """Create an HMAC-SHA256 signed token binding candidate selection to original ambiguous command & context."""
    issued = int(time.time()) if now_ts is None else int(now_ts)
    body = {
        "purpose": "DISAMBIGUATION",
        "jti": uuid.uuid4().hex,
        "uid": int(user_id),
        "sid": int(session_id),
        "shop": int(shop_id),
        "scv": int(shop_context_version),
        "trh": hash_transcript_for_disambiguation(transcript),
        "lang": str(language),
        "cids": sorted(int(cid) for cid in candidate_ids),
        "exp": issued + ttl_seconds,
    }
    encoded = _b64url_encode(json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    sig = hmac.new(secret.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256).digest()
    return f"{encoded}.{_b64url_encode(sig)}"


def verify_disambiguation_token(
    *,
    secret: str,
    token: str,
    expected_user_id: int,
    expected_session_id: int,
    expected_shop_id: int,
    expected_shop_context_version: int,
    expected_transcript: str,
    expected_language: str,
    expected_selected_customer_id: Optional[int],
    now_ts: Optional[int] = None,
) -> DisambiguationPayload:
    """Verify signed candidate-selection token and fail closed on mismatch, expiry, or non-member candidate."""
    if not token or "." not in token:
        raise ConfirmationTokenError("Invalid disambiguation token format.")
    try:
        encoded, sig_b64 = token.split(".", 1)
        actual_sig = _b64url_decode(sig_b64)
        expected_sig = hmac.new(secret.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256).digest()
        if not hmac.compare_digest(actual_sig, expected_sig):
            raise ConfirmationTokenError("Invalid disambiguation token signature.")
        data = json.loads(_b64url_decode(encoded).decode("utf-8"))
    except ConfirmationTokenError:
        raise
    except Exception as exc:
        raise ConfirmationTokenError("Malformed disambiguation token payload.") from exc

    required = {"purpose", "jti", "uid", "sid", "shop", "scv", "trh", "lang", "cids", "exp"}
    if not isinstance(data, dict) or data.get("purpose") != "DISAMBIGUATION" or not required.issubset(data.keys()):
        raise ConfirmationTokenError("Incomplete or invalid disambiguation token.")

    now = int(time.time()) if now_ts is None else int(now_ts)
    if int(data["exp"]) <= now:
        raise ConfirmationTokenError("Candidate selection expired. Please repeat your command.")

    if (
        int(data["uid"]) != expected_user_id
        or int(data["sid"]) != expected_session_id
        or int(data["shop"]) != expected_shop_id
        or int(data["scv"]) != expected_shop_context_version
        or str(data["trh"]) != hash_transcript_for_disambiguation(expected_transcript)
        or str(data["lang"]) != str(expected_language)
    ):
        raise ConfirmationTokenError("Candidate selection is no longer valid for the current command or shop context.")

    cids = tuple(int(c) for c in data["cids"])
    if expected_selected_customer_id is None or int(expected_selected_customer_id) not in cids:
        raise ConfirmationTokenError("Selected customer is not part of the authorized candidate list.")

    return DisambiguationPayload(
        jti=str(data["jti"]),
        user_id=int(data["uid"]),
        session_id=int(data["sid"]),
        shop_id=int(data["shop"]),
        shop_context_version=int(data["scv"]),
        transcript_hash=str(data["trh"]),
        language=str(data["lang"]),
        candidate_ids=cids,
        exp=int(data["exp"]),
    )
