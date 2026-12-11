"""Centralized, secrets-safe database configuration for VoiceKhata Round 3."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

DEFAULT_R3_SQLITE_PATH = "./data/voicekhata_r3.db"
VALID_ENVIRONMENTS = {"development", "test", "production"}


def normalize_database_url(raw_url: str) -> str:
    """Normalize PostgreSQL URLs to use the Psycopg 3 SQLAlchemy dialect."""
    cleaned = raw_url.strip()
    if cleaned.startswith("postgres://"):
        return "postgresql+psycopg://" + cleaned[len("postgres://") :]
    if cleaned.startswith("postgresql://"):
        return "postgresql+psycopg://" + cleaned[len("postgresql://") :]
    return cleaned


def redact_database_url(url: str) -> str:
    """Return a connection string with any embedded password masked."""
    if url.startswith("sqlite"):
        return url
    parts = urlsplit(url)
    if parts.password is None:
        return url
    user = parts.username or ""
    host = parts.hostname or ""
    port = f":{parts.port}" if parts.port else ""
    netloc = f"{user}:***@{host}{port}" if user else f"***@{host}{port}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


@dataclass(frozen=True)
class DatabaseConfig:
    """Validated database configuration for a specific runtime environment."""

    env: str
    database_url: str
    is_sqlite: bool
    is_postgresql: bool
    seed_demo_allowed: bool
    pool_size: int = 5
    max_overflow: int = 10
    echo: bool = False

    def redacted_url(self) -> str:
        """Return a safe URL suitable for diagnostics and logs."""
        return redact_database_url(self.database_url)


def get_database_config(
    *,
    env: str | None = None,
    database_url: str | None = None,
    sqlite_path: str | None = None,
    seed_demo: bool | None = None,
) -> DatabaseConfig:
    """Build and validate DatabaseConfig from explicit args or environment variables.

    Production never falls back to SQLite and never permits automatic demo seeding.
    """
    resolved_env = (env or os.getenv("VOICEKHATA_ENV", "development")).strip().lower()
    if resolved_env not in VALID_ENVIRONMENTS:
        raise ValueError(
            f"Invalid VOICEKHATA_ENV={resolved_env!r}; expected one of {sorted(VALID_ENVIRONMENTS)}."
        )

    raw_db_url = (database_url if database_url is not None else os.getenv("DATABASE_URL", "")).strip()
    raw_sqlite_url = os.getenv("VOICEKHATA_SQLITE_URL", "").strip()
    raw_sqlite_path = (
        sqlite_path
        if sqlite_path is not None
        else os.getenv("VOICEKHATA_SQLITE_PATH", DEFAULT_R3_SQLITE_PATH)
    ).strip()

    if resolved_env == "production":
        if (
            os.getenv("VOICEKHATA_SEED_DEMO", "false").strip().lower() in {"1", "true", "yes"}
            or os.getenv("VOICEKHATA_DEMO_SEED", "false").strip().lower() in {"1", "true", "yes"}
        ):
            raise ValueError("Demo seeding is forbidden in production.")
        if not raw_db_url:
            raise ValueError(
                "DATABASE_URL is required when VOICEKHATA_ENV='production'; SQLite fallback is disabled."
            )
        normalized = normalize_database_url(raw_db_url)
        if not normalized.startswith("postgresql+psycopg://"):
            raise ValueError(
                "Production DATABASE_URL must be a PostgreSQL URL (postgresql+psycopg://...)."
            )
        pool_size = max(1, min(20, int(os.getenv("VOICEKHATA_DB_POOL_SIZE", "5"))))
        max_overflow = max(0, min(20, int(os.getenv("VOICEKHATA_DB_MAX_OVERFLOW", "5"))))
        return DatabaseConfig(
            env=resolved_env,
            database_url=normalized,
            is_sqlite=False,
            is_postgresql=True,
            seed_demo_allowed=False,
            pool_size=pool_size,
            max_overflow=max_overflow,
        )

    if raw_db_url:
        normalized = normalize_database_url(raw_db_url)
        is_pg = normalized.startswith("postgresql+psycopg://")
        is_sq = normalized.startswith("sqlite")
        if not (is_pg or is_sq):
            raise ValueError(f"Unsupported DATABASE_URL scheme: {redact_database_url(normalized)}")
    elif raw_sqlite_url:
        normalized = raw_sqlite_url
        is_pg = False
        is_sq = True
    else:
        if raw_sqlite_path == ":memory:":
            normalized = "sqlite:///:memory:"
        else:
            legacy_path = Path(os.getenv("VOICEKHATA_DB_PATH", "./data/voicekhata.db")).resolve()
            target_path = Path(raw_sqlite_path).resolve()
            if target_path.name == "voicekhata.db" or (
                os.getenv("VOICEKHATA_DB_PATH") and target_path == legacy_path
            ):
                raise ValueError(
                    "Round 3 database path cannot target the legacy Round 2 database file."
                )
            Path(raw_sqlite_path).parent.mkdir(parents=True, exist_ok=True)
            normalized = f"sqlite:///{Path(raw_sqlite_path).as_posix()}"
        is_pg = False
        is_sq = True

    if seed_demo is not None:
        resolved_seed = bool(seed_demo)
    else:
        resolved_seed = os.getenv("VOICEKHATA_SEED_DEMO", "false").strip().lower() in {
            "1",
            "true",
            "yes",
        }

    return DatabaseConfig(
        env=resolved_env,
        database_url=normalized,
        is_sqlite=is_sq,
        is_postgresql=is_pg,
        seed_demo_allowed=resolved_seed,
    )
