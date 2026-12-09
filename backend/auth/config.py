"""Environment-aware authentication & session security configuration."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass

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

    if resolved_env == "production":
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
    )


def generate_ephemeral_secret() -> str:
    """Helper for generating a 32+ byte random secret."""
    return secrets.token_urlsafe(32)
