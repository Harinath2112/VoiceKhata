"""Environment-aware authentication & session security configuration."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from urllib.parse import urlsplit

_DEV_FALLBACK_AUTH_SECRET = "voicekhata-dev-only-auth-secret-do-not-use-in-prod-32bytes"
_DEV_FALLBACK_OTP_SECRET = "voicekhata-dev-only-otp-secret-do-not-use-in-prod-32bytes"
_DEV_FALLBACK_REFRESH_SECRET = "voicekhata-dev-only-refresh-secret-do-not-use-in-prod-32bytes"


@dataclass(frozen=True)
class AuthConfig:
    env: str
    auth_secret: str
    otp_secret: str
    refresh_secret: str
    jwt_issuer: str = "voicekhata"
    jwt_audience: str = "voicekhata-api"
    access_token_ttl_seconds: int = 900       # 15 minutes
    refresh_token_ttl_seconds: int = 604800   # 7 days
    otp_ttl_seconds: int = 300                # 5 minutes
    otp_max_attempts: int = 5
    otp_resend_cooldown_seconds: int = 60
    otp_rate_limit_phone_count: int = 5
    otp_rate_limit_ip_count: int = 15
    otp_rate_limit_window_seconds: int = 900  # 15 minutes
    refresh_cookie_name: str = "vk_refresh_token"
    refresh_cookie_path: str = "/api/auth"
    cookie_secure: bool = False
    cookie_samesite: str = "lax"
    allowed_origins: tuple[str, ...] = (
        "http://127.0.0.1:3000",
        "http://localhost:3000",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    )
    allow_simulated_otp: bool = False
    dev_otp_inbox_enabled: bool = False
    dev_otp_inbox_path: str = ".audit/dev_otp_inbox.json"
    legacy_routes_enabled: bool = False
    auth_mode: str = "password_and_otp"
    restricted_registration: bool = True
    password_login_rate_limit_account_count: int = 5
    password_login_rate_limit_ip_count: int = 15
    password_login_rate_limit_window_seconds: int = 900
    password_scrypt_n: int = 32768
    password_scrypt_r: int = 8
    password_scrypt_p: int = 3


def get_auth_config(
    *,
    env: str | None = None,
    auth_secret: str | None = None,
    otp_secret: str | None = None,
    refresh_secret: str | None = None,
    allow_simulated_otp: bool | None = None,
    dev_otp_inbox_enabled: bool | None = None,
    legacy_routes_enabled: bool | None = None,
    allowed_origins: tuple[str, ...] | None = None,
    auth_mode: str | None = None,
    restricted_registration: bool | None = None,
    password_scrypt_n: int | None = None,
    password_scrypt_r: int | None = None,
    password_scrypt_p: int | None = None,
) -> AuthConfig:
    """Load and validate AuthConfig; fails closed in production."""
    resolved_env = (env or os.getenv("VOICEKHATA_ENV", "development")).strip().lower()
    raw_auth_secret = (
        auth_secret if auth_secret is not None else os.getenv("VOICEKHATA_AUTH_SECRET", "")
    ).strip()
    raw_otp_secret = (
        otp_secret if otp_secret is not None else os.getenv("VOICEKHATA_OTP_SECRET", "")
    ).strip()
    raw_refresh_secret = (
        refresh_secret
        if refresh_secret is not None
        else os.getenv("VOICEKHATA_REFRESH_SECRET", "")
    ).strip()

    resolved_auth_mode = (
        auth_mode if auth_mode is not None else os.getenv("VOICEKHATA_AUTH_MODE", "").strip().lower()
    )
    resolved_restricted_reg = (
        restricted_registration
        if restricted_registration is not None
        else os.getenv("VOICEKHATA_RESTRICTED_REGISTRATION", "true").lower() not in {"0", "false", "no"}
    )
    scrypt_n = password_scrypt_n if password_scrypt_n is not None else 32768
    scrypt_r = password_scrypt_r if password_scrypt_r is not None else 8
    scrypt_p = password_scrypt_p if password_scrypt_p is not None else 3

    if (
        scrypt_n < 1024
        or scrypt_n > 65536
        or (scrypt_n & (scrypt_n - 1)) != 0
        or scrypt_r < 1
        or scrypt_r > 16
        or scrypt_p < 1
        or scrypt_p > 8
        or (128 * scrypt_n * scrypt_r) > (64 * 1024 * 1024)
    ):
        raise ValueError("Unsupported password scrypt configuration.")

    if resolved_env == "production":
        if (scrypt_n, scrypt_r, scrypt_p) != (32768, 8, 3):
            raise ValueError("Insecure or unsupported password scrypt parameters are forbidden in production.")
        prod_auth_mode = resolved_auth_mode or "password"
        if prod_auth_mode not in {"password", "password_and_otp"}:
            raise ValueError(f"Unsupported VOICEKHATA_AUTH_MODE in production: {prod_auth_mode!r}")
        if not resolved_restricted_reg:
            raise ValueError("Unrestricted registration is forbidden in this production release.")
        for label, val, dev_default in (
            ("VOICEKHATA_AUTH_SECRET", raw_auth_secret, _DEV_FALLBACK_AUTH_SECRET),
            ("VOICEKHATA_OTP_SECRET", raw_otp_secret, _DEV_FALLBACK_OTP_SECRET),
            ("VOICEKHATA_REFRESH_SECRET", raw_refresh_secret, _DEV_FALLBACK_REFRESH_SECRET),
        ):
            if len(val) < 32 or val == dev_default:
                raise ValueError(f"{label} (>= 32 chars) is required in production.")
        if len({raw_auth_secret, raw_otp_secret, raw_refresh_secret}) < 3:
            raise ValueError("AUTH, OTP, and REFRESH secrets must be distinct in production.")
        if allow_simulated_otp is True or os.getenv("VOICEKHATA_ALLOW_SIMULATED_OTP", "").lower() in {"1", "true", "yes"}:
            raise ValueError("Simulated OTP provider is forbidden in production.")
        if dev_otp_inbox_enabled is True or os.getenv("VOICEKHATA_DEV_OTP_INBOX", "").lower() in {"1", "true", "yes"}:
            raise ValueError("Dev OTP inbox is forbidden in production.")
        if legacy_routes_enabled is True or os.getenv("VOICEKHATA_LEGACY_ROUTES", "").lower() in {"1", "true", "yes"}:
            raise ValueError("Unauthenticated legacy routes are forbidden in production.")

        origins_env = os.getenv("VOICEKHATA_ALLOWED_ORIGINS", "").strip()
        resolved_origins = allowed_origins or tuple(
            o.strip() for o in origins_env.split(",") if o.strip()
        )
        if not resolved_origins:
            raise ValueError("VOICEKHATA_ALLOWED_ORIGINS must be set in production.")
        for origin in resolved_origins:
            parsed = urlsplit(origin)
            if (
                parsed.scheme != "https"
                or not parsed.netloc
                or not parsed.hostname
                or "*" in origin
                or parsed.username is not None
                or parsed.password is not None
                or parsed.path not in ("", "/")
                or bool(parsed.query)
                or bool(parsed.fragment)
            ):
                raise ValueError(
                    f"VOICEKHATA_ALLOWED_ORIGINS must contain explicit HTTPS origins only (invalid: {origin!r})."
                )
            if parsed.path == "/":
                raise ValueError(
                    f"VOICEKHATA_ALLOWED_ORIGINS must not include a trailing path (invalid: {origin!r})."
                )
        if (
            os.getenv("VOICEKHATA_ENABLE_LIVE_MESSAGING", "false").strip().lower() in {"1", "true", "yes"}
            or os.getenv("VOICEKHATA_MESSAGING_LIVE_ENABLED", "false").strip().lower() in {"1", "true", "yes"}
            or os.getenv("VOICEKHATA_MESSAGING_MODE", "SIMULATION").strip().upper() == "LIVE"
        ):
            raise ValueError("Live external messaging is forbidden in this production release.")

        return AuthConfig(
            env=resolved_env,
            auth_secret=raw_auth_secret,
            otp_secret=raw_otp_secret,
            refresh_secret=raw_refresh_secret,
            cookie_secure=True,
            cookie_samesite="lax",
            allowed_origins=resolved_origins,
            allow_simulated_otp=False,
            dev_otp_inbox_enabled=False,
            legacy_routes_enabled=False,
            auth_mode=prod_auth_mode,
            restricted_registration=True,
            password_scrypt_n=scrypt_n,
            password_scrypt_r=scrypt_r,
            password_scrypt_p=scrypt_p,
        )

    # Development / test defaults (explicit opt-in required for simulation & legacy routes)
    resolved_auth = raw_auth_secret or _DEV_FALLBACK_AUTH_SECRET
    resolved_otp = raw_otp_secret or _DEV_FALLBACK_OTP_SECRET
    resolved_refresh = raw_refresh_secret or _DEV_FALLBACK_REFRESH_SECRET
    resolved_sim = (
        allow_simulated_otp
        if allow_simulated_otp is not None
        else os.getenv("VOICEKHATA_ALLOW_SIMULATED_OTP", "false").lower() in {"1", "true", "yes"}
    )
    resolved_inbox = (
        dev_otp_inbox_enabled
        if dev_otp_inbox_enabled is not None
        else (
            resolved_env == "development"
            and resolved_sim
            and os.getenv("VOICEKHATA_DEV_OTP_INBOX", "false").lower() in {"1", "true", "yes"}
        )
    )
    resolved_legacy = (
        legacy_routes_enabled
        if legacy_routes_enabled is not None
        else os.getenv("VOICEKHATA_LEGACY_ROUTES", "false").lower() in {"1", "true", "yes"}
    )
    return AuthConfig(
        env=resolved_env,
        auth_secret=resolved_auth,
        otp_secret=resolved_otp,
        refresh_secret=resolved_refresh,
        cookie_secure=False,
        cookie_samesite="lax",
        allowed_origins=allowed_origins or AuthConfig.allowed_origins,
        allow_simulated_otp=resolved_sim,
        dev_otp_inbox_enabled=resolved_inbox,
        legacy_routes_enabled=resolved_legacy,
        auth_mode=resolved_auth_mode or "password_and_otp",
        restricted_registration=resolved_restricted_reg,
        password_scrypt_n=scrypt_n,
        password_scrypt_r=scrypt_r,
        password_scrypt_p=scrypt_p,
    )


def generate_ephemeral_secret() -> str:
    """Helper for generating a 32+ byte random secret."""
    return secrets.token_urlsafe(32)
