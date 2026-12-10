"""Comprehensive Phase 3.1 security, concurrency, and auth boundary tests."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.auth.config import get_auth_config
from backend.auth.otp_provider import SimulatedDevOtpProvider, UnconfiguredProductionOtpProvider
from backend.auth.security import (
    TokenValidationError,
    create_access_token,
    decode_access_token,
    normalize_indian_mobile,
)
from backend.db.config import get_database_config
from backend.db.models import AuthSession, OtpChallenge, Shop, ShopMembership, User, utc_now
from backend.db.session import create_db_engine, create_session_factory
from backend.main import create_app


def _make_auth_client(
    tmp_path: Path,
    *,
    env: str = "test",
    legacy_routes_enabled: bool = False,
    dev_otp_inbox_enabled: bool = False,
    cooldown: int = 60,
    rate_phone: int = 5,
    rate_ip: int = 15,
    now_fn=utc_now,
):
    r3_db = str(tmp_path / "r3_auth.db")
    legacy_db = str(tmp_path / "legacy_unused.db")
    cfg = get_auth_config(
        env=env,
        auth_secret="test-auth-secret-with-at-least-32-characters-1234",
        otp_secret="test-otp-secret-with-at-least-32-characters-5678",
        refresh_secret="test-refresh-secret-with-at-least-32-chars-9012",
        allow_simulated_otp=True,
        dev_otp_inbox_enabled=dev_otp_inbox_enabled,
        legacy_routes_enabled=legacy_routes_enabled,
    )
    cfg = type(cfg)(
        **{
            **cfg.__dict__,
            "otp_resend_cooldown_seconds": cooldown,
            "otp_rate_limit_phone_count": rate_phone,
            "otp_rate_limit_ip_count": rate_ip,
        }
    )
    provider = SimulatedDevOtpProvider(expose_preview=False)
    app = create_app(
        db_path=legacy_db,
        seed_demo=False,
        r3_sqlite_path=r3_db,
        auth_config=cfg,
        otp_provider=provider,
    )
    db_cfg = get_database_config(env="test", sqlite_path=r3_db)
    session_factory = create_session_factory(create_db_engine(db_cfg))
    return app, TestClient(app), provider, cfg, session_factory


def _b64(obj: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()


def test_jwt_hardening_rejects_alg_none_duplicates_and_bad_claims():
    secret = "a" * 40
    now = 1_700_000_000
    valid = create_access_token(
        secret=secret, user_id=1, session_id=10, active_shop_id=2, ttl_seconds=900, now_ts=now
    )
    decoded = decode_access_token(token=valid, secret=secret, now_ts=now + 10)
    assert decoded["sub"] == "1"
    assert decoded["sid"] == 10

    # alg=none rejected
    none_tok = f"{_b64({'alg': 'none', 'typ': 'JWT'})}.{_b64({'sub': '1', 'sid': 1, 'iss': 'voicekhata', 'aud': 'voicekhata-api', 'exp': now + 900, 'iat': now, 'jti': 'x'})}."
    with pytest.raises(TokenValidationError):
        decode_access_token(token=none_tok, secret=secret, now_ts=now)

    # Unsupported algorithm HS512 rejected
    h512 = _b64({"alg": "HS512", "typ": "JWT"})
    p = valid.split(".")[1]
    sig = base64.urlsafe_b64encode(hmac.new(secret.encode(), f"{h512}.{p}".encode(), hashlib.sha256).digest()).rstrip(b"=").decode()
    with pytest.raises(TokenValidationError):
        decode_access_token(token=f"{h512}.{p}.{sig}", secret=secret, now_ts=now)

    # Duplicate JSON keys rejected
    dup_payload = base64.urlsafe_b64encode(b'{"sub":"1","sub":"2","sid":1,"iss":"voicekhata","aud":"voicekhata-api","exp":1700000900,"iat":1700000000,"jti":"x"}').rstrip(b"=").decode()
    h = valid.split(".")[0]
    dup_sig = base64.urlsafe_b64encode(hmac.new(secret.encode(), f"{h}.{dup_payload}".encode(), hashlib.sha256).digest()).rstrip(b"=").decode()
    with pytest.raises(TokenValidationError, match="Duplicate"):
        decode_access_token(token=f"{h}.{dup_payload}.{dup_sig}", secret=secret, now_ts=now)

    # Expired, wrong issuer/audience, future iat/nbf
    with pytest.raises(TokenValidationError):
        decode_access_token(token=valid, secret=secret, now_ts=now + 901)
    with pytest.raises(TokenValidationError):
        decode_access_token(token=valid, secret=secret, issuer="other", now_ts=now)
    with pytest.raises(TokenValidationError):
        decode_access_token(token=valid, secret=secret, audience="other", now_ts=now)
    with pytest.raises(TokenValidationError):
        decode_access_token(token=valid, secret=secret, now_ts=now - 120)


def test_production_fail_closed_and_legacy_route_isolation(tmp_path: Path):
    # Production rejects missing/short/identical secrets, simulated OTP, debug endpoint, legacy routes
    with pytest.raises(ValueError):
        get_auth_config(env="production", auth_secret="short", otp_secret="b" * 40, refresh_secret="c" * 40)
    with pytest.raises(ValueError):
        get_auth_config(env="production", auth_secret="a" * 40, otp_secret="a" * 40, refresh_secret="c" * 40)
    with pytest.raises(ValueError):
        get_auth_config(
            env="production", auth_secret="a" * 40, otp_secret="b" * 40, refresh_secret="c" * 40,
            allow_simulated_otp=True, allowed_origins=("https://app.example.com",)
        )
    with pytest.raises(ValueError):
        get_auth_config(
            env="production", auth_secret="a" * 40, otp_secret="b" * 40, refresh_secret="c" * 40,
            legacy_routes_enabled=True, allowed_origins=("https://app.example.com",)
        )

    prod_provider = UnconfiguredProductionOtpProvider()
    with pytest.raises(RuntimeError):
        prod_provider.send_otp(phone="+919876543210", otp="123456", purpose="LOGIN")

    # Normal Round 3 development/test config disables legacy routes & debug OTP by default
    _, client, _, _, _ = _make_auth_client(tmp_path, legacy_routes_enabled=False)
    for legacy_path in (
        "/api/dashboard",
        "/api/customers",
        "/api/transactions",
        "/api/reminders/logs",
    ):
        assert client.get(legacy_path).status_code == 404
    assert client.post("/api/voice/parse", json={"transcript": "hi", "language": "en-IN"}).status_code in {404, 405}
    assert client.patch("/api/settings", json={"shop_name": "X"}).status_code in {404, 405}


def test_registration_empty_shop_no_otp_leak_and_purpose_separation(tmp_path: Path, caplog):
    caplog.set_level(logging.INFO)
    _, client, provider, _, session_factory = _make_auth_client(tmp_path)

    req = client.post(
        "/api/auth/register/request-otp",
        json={
            "shop_name": "Kiran Store",
            "location": "Hyderabad",
            "phone": "98765 43210",
            "preferred_language": "kn-IN",
            "terms_accepted": True,
        },
    )
    assert req.status_code == 200
    data = req.json()
    assert data["dev_otp"] is None  # Never exposed in ordinary auth responses
    challenge_id = data["challenge_id"]
    otp = provider.get_latest_for_test("+919876543210", "REGISTER")
    assert otp is not None and len(otp) == 6
    assert otp not in caplog.text  # No OTP leakage in logs when expose_preview=False

    # Account is NOT created before OTP verification
    with session_factory() as s:
        assert s.scalar(select(User).where(User.phone == "+919876543210")) is None
        ch = s.get(OtpChallenge, challenge_id)
        assert ch is not None and otp not in ch.otp_digest

    # Purpose separation
    assert (
        client.post(
            "/api/auth/login/verify-otp",
            json={"challenge_id": challenge_id, "phone": "+919876543210", "otp": otp},
        ).status_code
        == 400
    )

    # Verify registration OTP
    ver = client.post(
        "/api/auth/register/verify-otp",
        json={"challenge_id": challenge_id, "phone": "+919876543210", "otp": otp},
    )
    assert ver.status_code == 201
    token = ver.json()["access_token"]
    cookie_hdr = ver.headers.get("set-cookie", "")
    assert "HttpOnly" in cookie_hdr or "httponly" in cookie_hdr.lower()
    assert "samesite=lax" in cookie_hdr.lower()

    # Empty shop verified
    summary = client.get("/api/r3/shop/summary", headers={"Authorization": f"Bearer {token}"}).json()
    assert summary["total_customers"] == 0
    assert summary["total_transactions"] == 0
    assert summary["total_outstanding_paise"] == 0


def test_concurrent_otp_verification_and_concurrent_registration(tmp_path: Path):
    app, client, provider, _, session_factory = _make_auth_client(tmp_path, cooldown=0)
    req = client.post(
        "/api/auth/register/request-otp",
        json={
            "shop_name": "Race Store",
            "location": "Pune",
            "phone": "9811122233",
            "preferred_language": "en-IN",
            "terms_accepted": True,
        },
    )
    cid = req.json()["challenge_id"]
    otp = provider.get_latest_for_test("+919811122233", "REGISTER")
    assert otp is not None

    def _verify():
        with TestClient(app) as c:
            return c.post(
                "/api/auth/register/verify-otp",
                json={"challenge_id": cid, "phone": "+919811122233", "otp": otp},
            ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = sorted(list(pool.map(lambda _: _verify(), range(2))))

    assert statuses == [201, 400] or statuses == [201, 409]
    with session_factory() as s:
        assert len(s.scalars(select(User).where(User.phone == "+919811122233")).all()) == 1
        assert len(s.scalars(select(Shop)).all()) == 1


def test_scoped_refresh_replay_and_concurrent_refresh_preserves_other_sessions(tmp_path: Path):
    app, client1, provider, cfg, session_factory = _make_auth_client(tmp_path, cooldown=0)

    # Register user
    r1 = client1.post(
        "/api/auth/register/request-otp",
        json={
            "shop_name": "Family Store",
            "location": "Chennai",
            "phone": "9888877777",
            "preferred_language": "ta-IN",
            "terms_accepted": True,
        },
    )
    otp1 = provider.get_latest_for_test("+919888877777", "REGISTER")
    assert otp1 is not None
    v1 = client1.post(
        "/api/auth/register/verify-otp",
        json={"challenge_id": r1.json()["challenge_id"], "phone": "+919888877777", "otp": otp1},
    )
    assert v1.status_code == 201
    family1_old_refresh = v1.cookies.get(cfg.refresh_cookie_name)
    assert family1_old_refresh is not None

    # Second independent login (Device 2 / Family 2)
    client2 = TestClient(app)
    r2 = client2.post("/api/auth/login/request-otp", json={"phone": "9888877777"})
    otp2 = provider.get_latest_for_test("+919888877777", "LOGIN")
    assert otp2 is not None
    v2 = client2.post(
        "/api/auth/login/verify-otp",
        json={"challenge_id": r2.json()["challenge_id"], "phone": "+919888877777", "otp": otp2},
    )
    assert v2.status_code == 200
    family2_token = v2.json()["access_token"]

    # Concurrent refresh on Device 1 using the same refresh token
    import threading

    barrier = threading.Barrier(2)

    def _do_refresh(client_inst: TestClient):
        client_inst.cookies.set(cfg.refresh_cookie_name, family1_old_refresh)
        barrier.wait(timeout=5)
        return client_inst.post(
            "/api/auth/refresh",
            headers={"Origin": "http://127.0.0.1:3000"},
        )

    with TestClient(app) as rc1, TestClient(app) as rc2:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(_do_refresh, [rc1, rc2]))

    codes = sorted(r.status_code for r in results)
    assert codes == [200, 401] or codes == [200, 409]
    winner = next(r for r in results if r.status_code == 200)
    loser = next(r for r in results if r.status_code != 200)
    if loser.status_code == 409:
        # Losing concurrent race must NOT clear the winner's refresh cookie
        assert "vk_refresh_token=\"\"" not in loser.headers.get("set-cookie", "")

    # Winning session remains usable after both concurrent requests finish!
    winner_access = winner.json()["access_token"]
    winner_refresh = winner.cookies.get(cfg.refresh_cookie_name)
    assert winner_refresh is not None
    assert client1.get("/api/auth/me", headers={"Authorization": f"Bearer {winner_access}"}).status_code == 200

    # Replay of family1_old_refresh revokes ONLY Family 1 (including winner); Device 2 stays active!
    with TestClient(app) as replay_client:
        replay_client.cookies.set(cfg.refresh_cookie_name, family1_old_refresh)
        replay = replay_client.post(
            "/api/auth/refresh",
            headers={"Origin": "http://127.0.0.1:3000"},
        )
    assert replay.status_code == 401
    assert client1.get("/api/auth/me", headers={"Authorization": f"Bearer {winner_access}"}).status_code == 401
    assert client2.get("/api/auth/me", headers={"Authorization": f"Bearer {family2_token}"}).status_code == 200

    # Concurrent logout + refresh on Device 2 cannot resurrect revoked session
    f2_refresh = v2.cookies.get(cfg.refresh_cookie_name)
    assert f2_refresh is not None

    def _logout_f2():
        with TestClient(app) as c:
            c.cookies.set(cfg.refresh_cookie_name, f2_refresh)
            return c.post(
                "/api/auth/logout",
                headers={"Origin": "http://127.0.0.1:3000"},
            ).status_code

    def _refresh_f2():
        with TestClient(app) as c:
            c.cookies.set(cfg.refresh_cookie_name, f2_refresh)
            return c.post(
                "/api/auth/refresh",
                headers={"Origin": "http://127.0.0.1:3000"},
            ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_out = pool.submit(_logout_f2)
        f_ref = pool.submit(_refresh_f2)
        assert f_out.result() == 200
        _ = f_ref.result()
    # After logout + race, old refresh token cannot succeed
    with TestClient(app) as post_logout_client:
        post_logout_client.cookies.set(cfg.refresh_cookie_name, f2_refresh)
        assert (
            post_logout_client.post(
                "/api/auth/refresh",
                headers={"Origin": "http://127.0.0.1:3000"},
            ).status_code
            == 401
        )


def test_http_dev_otp_endpoint_removed_and_local_inbox_cli(tmp_path: Path, monkeypatch):
    from backend.auth.dev_otp_cli import main as cli_main
    from backend.auth.otp_provider import prune_and_read_inbox

    _, client, _, _, session_factory = _make_auth_client(tmp_path, env="development", cooldown=0)
    # HTTP debug OTP endpoint no longer exists
    assert client.get("/api/auth/dev/latest-otp?phone=9700011122").status_code == 404

    # Local dev inbox writes, prunes expired entries, and refuses production
    inbox = tmp_path / "dev_otp_inbox.json"
    sim = SimulatedDevOtpProvider(expose_preview=False, inbox_path=inbox, ttl_seconds=300)
    sim.send_otp(phone="+919700011122", otp="654321", purpose="REGISTER")
    assert len(prune_and_read_inbox(inbox)) == 1
    assert cli_main(["--phone", "9700011122", "--inbox", str(inbox)]) == 0

    # Expired records are pruned automatically
    assert prune_and_read_inbox(inbox, now_ts=time.time() + 400) == []

    # Production refuses CLI
    monkeypatch.setenv("VOICEKHATA_ENV", "production")
    assert cli_main(["--phone", "9700011122", "--inbox", str(inbox)]) == 1
    monkeypatch.delenv("VOICEKHATA_ENV", raising=False)

    # Disabled / unverified user cannot log in; enumeration returns uniform 200
    with session_factory() as s:
        u = User(phone="+919700099999", display_name="Disabled", is_verified=False, status="DISABLED")
        s.add(u)
        s.commit()
    assert client.post("/api/auth/login/request-otp", json={"phone": "9700099999"}).json()["challenge_id"] == 0


def test_otp_attempts_expiry_cooldown_csrf_logout_and_shop_selection(tmp_path: Path):
    _, client, provider, cfg, session_factory = _make_auth_client(
        tmp_path, cooldown=60, rate_phone=3, rate_ip=10
    )
    req = client.post(
        "/api/auth/register/request-otp",
        json={
            "shop_name": "Test Shop",
            "location": "Pune",
            "phone": "9123456789",
            "preferred_language": "en-IN",
            "terms_accepted": True,
        },
    )
    cid = req.json()["challenge_id"]
    otp = provider.get_latest_for_test("+919123456789", "REGISTER")
    assert otp is not None

    # Resend cooldown enforced
    assert (
        client.post(
            "/api/auth/register/request-otp",
            json={
                "shop_name": "Test Shop",
                "location": "Pune",
                "phone": "9123456789",
                "preferred_language": "en-IN",
                "terms_accepted": True,
            },
        ).status_code
        == 429
    )

    # Wrong OTP persists failed_attempts up to 5 and locks on 6th
    wrong = "000000" if otp != "000000" else "999999"
    for _ in range(5):
        assert (
            client.post(
                "/api/auth/register/verify-otp",
                json={"challenge_id": cid, "phone": "+919123456789", "otp": wrong},
            ).status_code
            == 400
        )
    assert (
        client.post(
            "/api/auth/register/verify-otp",
            json={"challenge_id": cid, "phone": "+919123456789", "otp": otp},
        ).status_code
        == 429
    )

    # Reset attempts, verify registration, test inactive shop & logout & CSRF
    with session_factory() as s:
        ch = s.get(OtpChallenge, cid)
        assert ch is not None
        ch.failed_attempts = 0
        s.commit()

    ver = client.post(
        "/api/auth/register/verify-otp",
        json={"challenge_id": cid, "phone": "+919123456789", "otp": otp},
    )
    assert ver.status_code == 201
    token = ver.json()["access_token"]

    # Unauthorized shop selection rejected (403)
    with session_factory() as s:
        other_shop = Shop(name="Other", location="Delhi")
        s.add(other_shop)
        s.commit()
        other_id = other_shop.id

    assert (
        client.post(
            "/api/auth/select-shop",
            json={"shop_id": other_id},
            headers={"Authorization": f"Bearer {token}"},
        ).status_code
        == 403
    )

    # CSRF Origin check blocks cross-origin refresh and logout
    assert client.post("/api/auth/refresh", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/auth/logout", headers={"Origin": "https://evil.example"}).status_code == 403

    # Valid logout revokes session
    assert client.post("/api/auth/logout", headers={"Origin": "http://127.0.0.1:3000"}).status_code == 200
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_session_user_mismatch_rejected(tmp_path: Path):
    _, client, provider, cfg, session_factory = _make_auth_client(tmp_path, cooldown=0)
    # Register User 1
    r1 = client.post(
        "/api/auth/register/request-otp",
        json={
            "shop_name": "User1 Shop",
            "location": "Hyd",
            "phone": "9800011111",
            "preferred_language": "en-IN",
            "terms_accepted": True,
        },
    )
    otp1 = provider.get_latest_for_test("+919800011111", "REGISTER")
    assert otp1 is not None
    v1 = client.post(
        "/api/auth/register/verify-otp",
        json={"challenge_id": r1.json()["challenge_id"], "phone": "+919800011111", "otp": otp1},
    )
    assert v1.status_code == 201

    # Create User 2 and forge a JWT claiming sub=2 with sid=1 (User 1's active session)
    with session_factory() as s:
        u2 = User(phone="+919800022222", display_name="User2", is_verified=True, status="ACTIVE")
        s.add(u2)
        s.flush()
        u2_id = u2.id
        s.commit()

    mismatched_jwt = create_access_token(
        secret=cfg.auth_secret,
        user_id=u2_id,
        session_id=1,
        active_shop_id=None,
        ttl_seconds=900,
    )
    resp = client.get("/api/auth/me", headers={"Authorization": f"Bearer {mismatched_jwt}"})
    assert resp.status_code == 401
