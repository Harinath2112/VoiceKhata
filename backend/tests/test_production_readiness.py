"""Batch 2 production readiness, fail-closed config, /api/ready, and security header tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.auth.config import get_auth_config
from backend.db.config import get_database_config
from backend.main import create_app


def _prod_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOICEKHATA_ENV", "production")
    monkeypatch.setenv("VOICEKHATA_AUTH_MODE", "password")
    monkeypatch.setenv("VOICEKHATA_RESTRICTED_REGISTRATION", "true")
    monkeypatch.setenv("VOICEKHATA_ALLOW_SIMULATED_OTP", "false")
    monkeypatch.setenv("VOICEKHATA_DEV_OTP_INBOX", "false")
    monkeypatch.setenv("VOICEKHATA_LEGACY_ROUTES", "false")
    monkeypatch.setenv("VOICEKHATA_SEED_DEMO", "false")
    monkeypatch.setenv("VOICEKHATA_ENABLE_LIVE_MESSAGING", "false")
    monkeypatch.setenv("VOICEKHATA_AUTH_SECRET", "prod-auth-secret-32-chars-minimum-01")
    monkeypatch.setenv("VOICEKHATA_OTP_SECRET", "prod-otp-secret-32-chars-minimum-002")
    monkeypatch.setenv("VOICEKHATA_REFRESH_SECRET", "prod-ref-secret-32-chars-minimum-003")
    monkeypatch.setenv("VOICEKHATA_ALLOWED_ORIGINS", "https://voicekhata.example.com")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://vk:pw@db.example.com:5432/vk?sslmode=require")


def test_production_config_fails_closed_for_unsafe_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    _prod_env(monkeypatch)
    cfg = get_auth_config()
    assert cfg.env == "production"
    assert cfg.cookie_secure is True
    assert cfg.allow_simulated_otp is False
    assert cfg.dev_otp_inbox_enabled is False
    assert cfg.legacy_routes_enabled is False
    assert cfg.restricted_registration is True

    db_cfg = get_database_config()
    assert db_cfg.is_postgresql is True
    assert db_cfg.seed_demo_allowed is False
    assert db_cfg.pool_size == 5
    assert db_cfg.max_overflow == 5

    # Wildcard, HTTP, credentials, path, query, fragment CORS origins rejected
    for bad_origin in [
        "*",
        "http://voicekhata.example.com",
        "https://*.example.com",
        "https://user:pass@voicekhata.example.com",
        "https://voicekhata.example.com/app",
        "https://voicekhata.example.com?x=1",
        "https://voicekhata.example.com#frag",
    ]:
        monkeypatch.setenv("VOICEKHATA_ALLOWED_ORIGINS", bad_origin)
        with pytest.raises(ValueError, match="explicit HTTPS origins"):
            get_auth_config()
    monkeypatch.setenv("VOICEKHATA_ALLOWED_ORIGINS", "https://voicekhata.example.com")

    # Live messaging rejected (both actual messaging config and legacy alias)
    monkeypatch.setenv("VOICEKHATA_MESSAGING_LIVE_ENABLED", "true")
    with pytest.raises(ValueError, match="Live external messaging"):
        get_auth_config()
    monkeypatch.setenv("VOICEKHATA_MESSAGING_LIVE_ENABLED", "false")
    monkeypatch.setenv("VOICEKHATA_MESSAGING_MODE", "LIVE")
    with pytest.raises(ValueError, match="Live external messaging"):
        get_auth_config()
    monkeypatch.setenv("VOICEKHATA_MESSAGING_MODE", "SIMULATION")

    # Demo seed rejected
    monkeypatch.setenv("VOICEKHATA_SEED_DEMO", "true")
    with pytest.raises(ValueError, match="Demo seeding"):
        get_database_config()
    monkeypatch.setenv("VOICEKHATA_SEED_DEMO", "false")

    # Pool sizing bounded
    monkeypatch.setenv("VOICEKHATA_DB_POOL_SIZE", "3")
    monkeypatch.setenv("VOICEKHATA_DB_MAX_OVERFLOW", "2")
    db_cfg2 = get_database_config()
    assert db_cfg2.pool_size == 3
    assert db_cfg2.max_overflow == 2


def test_readiness_endpoint_and_security_headers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "ready_test.db"
    monkeypatch.setenv("VOICEKHATA_ENV", "test")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("VOICEKHATA_SQLITE_PATH", str(db_file))

    app = create_app(r3_sqlite_path=str(db_file))
    with TestClient(app) as client:
        r_health = client.get("/api/health")
        assert r_health.status_code == 200
        assert r_health.json()["status"] == "ok"
        assert r_health.headers["X-Content-Type-Options"] == "nosniff"
        assert r_health.headers["X-Frame-Options"] == "DENY"
        assert "microphone=(self)" in r_health.headers["Permissions-Policy"]

        r_ready = client.get("/api/ready")
        assert r_ready.status_code == 200
        assert r_ready.json() == {"status": "ready", "database": "ok", "schema_ready": True}
        assert r_ready.headers.get("Cache-Control") == "no-store"

        # Malformed / oversized / null-byte password input never triggers 500
        for bad_pw in ["\x00" * 20, "A" * 500, "short\u200b"]:
            r_bad = client.post("/api/auth/login/password", json={"phone": "9876543210", "password": bad_pw})
            assert r_bad.status_code in (400, 401, 422), r_bad.text

    # Schema mismatch -> 503 without leaking paths/tracebacks
    acfg = AlembicConfig(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    acfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file}")
    alembic_command.downgrade(acfg, "0010_widen_rate_limit_event_kind")
    with TestClient(app) as client:
        r_mismatch = client.get("/api/ready")
        assert r_mismatch.status_code == 503
        body = r_mismatch.json()
        assert body == {"status": "unavailable", "database": "ok", "schema_ready": False}
        assert str(db_file) not in r_mismatch.text

    # Database unavailable (drop alembic_version) -> 503 without leakage
    db_file2 = tmp_path / "ready_broken.db"
    monkeypatch.setenv("VOICEKHATA_SQLITE_PATH", str(db_file2))
    app_broken = create_app(r3_sqlite_path=str(db_file2))
    from sqlalchemy import create_engine
    eng = create_engine(f"sqlite:///{db_file2}")
    with eng.begin() as conn:
        conn.execute(text("DROP TABLE alembic_version"))
    eng.dispose()
    with TestClient(app_broken) as client:
        r_unavail = client.get("/api/ready")
        assert r_unavail.status_code == 503
        assert r_unavail.json()["status"] == "unavailable"
        assert str(db_file) not in r_unavail.text
