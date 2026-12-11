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


def test_p18_12_def_002_003_004_cooldown_multiworker_and_jwt_typ(tmp_path: Path) -> None:
    """Verify DEF-P18-002 (cooldown vs quota), DEF-P18-003 (multi-worker DB auth), and DEF-P18-004 (JWT typ)."""
    import base64
    import hashlib
    import hmac
    import json
    import time
    from concurrent.futures import ThreadPoolExecutor
    from datetime import datetime, timedelta, timezone
    from alembic import command
    from alembic.config import Config
    from backend.auth.config import get_auth_config
    from backend.auth.otp_provider import SimulatedDevOtpProvider
    from backend.auth.schemas import RegisterRequestOtpIn, RegisterVerifyOtpIn
    from backend.auth.security import TokenValidationError, decode_access_token
    from backend.auth.service import AuthService, AuthServiceError
    from backend.db.config import get_database_config
    from backend.db.session import create_db_engine, create_session_factory

    # 1. DEF-P18-004: Valid signed control token passes; missing or non-JWT typ header fails
    secret = "test-auth-secret-32-chars-minimum-12"
    now_i = int(time.time())
    ctrl_h = base64.urlsafe_b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode()).rstrip(b"=").decode()
    ctrl_p = base64.urlsafe_b64encode(
        json.dumps({
            "iss": "voicekhata",
            "aud": "voicekhata-api",
            "sub": "1",
            "sid": 1,
            "jti": "j1",
            "iat": now_i,
            "exp": now_i + 300,
        }).encode()
    ).rstrip(b"=").decode()
    ctrl_sig = base64.urlsafe_b64encode(
        hmac.new(secret.encode(), f"{ctrl_h}.{ctrl_p}".encode(), hashlib.sha256).digest()
    ).rstrip(b"=").decode()
    ctrl_claims = decode_access_token(secret=secret, token=f"{ctrl_h}.{ctrl_p}.{ctrl_sig}", now_ts=now_i)
    assert ctrl_claims["sub"] == "1"

    for bad_hdr in ({"alg": "HS256"}, {"alg": "HS256", "typ": "at+jwt"}):
        h_b64 = base64.urlsafe_b64encode(json.dumps(bad_hdr).encode()).rstrip(b"=").decode()
        sig = base64.urlsafe_b64encode(
            hmac.new(secret.encode(), f"{h_b64}.{ctrl_p}".encode(), hashlib.sha256).digest()
        ).rstrip(b"=").decode()
        with pytest.raises(TokenValidationError):
            decode_access_token(secret=secret, token=f"{h_b64}.{ctrl_p}.{sig}", now_ts=now_i)

    # 2. DEF-P18-002 & DEF-P18-003: Alembic 0008 upgrade/downgrade/upgrade + multi-worker coordination
    db_file = tmp_path / "auth_p18_12.db"
    db_cfg = get_database_config(sqlite_path=str(db_file))
    al_cfg = Config("alembic.ini")
    al_cfg.set_main_option("sqlalchemy.url", db_cfg.database_url)
    command.upgrade(al_cfg, "head")
    command.downgrade(al_cfg, "0007_messaging_providers")
    command.upgrade(al_cfg, "0008_durable_auth_coordination")

    eng = create_db_engine(db_cfg)
    sf = create_session_factory(eng)
    try:
        clock = [datetime(2026, 12, 11, 10, 0, 0, tzinfo=timezone.utc)]
        cfg = get_auth_config(
            env="test",
            auth_secret=secret,
            otp_secret="test-otp-secret-32-chars-minimum-012",
            refresh_secret="test-refresh-secret-32-chars-min-012",
            allow_simulated_otp=True,
            legacy_routes_enabled=False,
        )
        prov = SimulatedDevOtpProvider(expose_preview=False)
        worker1 = AuthService(config=cfg, session_factory=sf, otp_provider=prov, now_fn=lambda: clock[0])
        worker2 = AuthService(config=cfg, session_factory=sf, otp_provider=prov, now_fn=lambda: clock[0])

        req_payload = RegisterRequestOtpIn(
            owner_name="O1",
            phone="9876543210",
            shop_name="W1 Shop",
            location="Hyd",
            preferred_language="en-IN",
            terms_accepted=True,
        )
        # Issue #1 succeeds
        r1 = worker1.request_registration_otp(req_payload, client_ip="10.0.0.1")
        assert r1.challenge_id > 0

        # 4 cooldown rejections within 60s must NOT consume 5/900s quota
        for _ in range(4):
            clock[0] += timedelta(seconds=5)
            with pytest.raises(AuthServiceError) as exc_cd:
                worker2.request_registration_otp(req_payload, client_ip="10.0.0.1")
            assert exc_cd.value.status_code == 429

        # Advance past 60s cooldown 4 more times -> issues #2..#5 succeed across worker1 & worker2
        for idx in range(4):
            clock[0] += timedelta(seconds=61)
            w = worker2 if idx % 2 == 0 else worker1
            res = w.request_registration_otp(req_payload, client_ip="10.0.0.1")
            assert res.challenge_id > 0

        # 6th issued OTP within 900s fails with 429 across workers (even after cooldown)
        clock[0] += timedelta(seconds=61)
        with pytest.raises(AuthServiceError) as exc_q:
            worker2.request_registration_otp(req_payload, client_ip="10.0.0.1")
        assert exc_q.value.status_code == 429

        # Cross-phone & cross-IP remain unaffected
        r_other = worker2.request_registration_otp(
            RegisterRequestOtpIn(
                owner_name="O2",
                phone="9876543219",
                shop_name="W2 Shop",
                location="Hyd",
                preferred_language="en-IN",
                terms_accepted=True,
            ),
            client_ip="10.0.0.2",
        )
        assert r_other.challenge_id > 0

        # Multi-worker concurrent refresh on same token (overlapping via Barrier) -> 1 succeeds, other gets 409 without revoking family
        import threading as _th
        otp_ok = prov.get_latest_for_test("+919876543219", "REGISTER")
        assert otp_ok is not None
        _, ref_tok = worker2.verify_registration_otp(
            RegisterVerifyOtpIn(challenge_id=r_other.challenge_id, phone="9876543219", otp=otp_ok)
        )
        orig_w1_issue = worker1._issue_session
        entered = _th.Event()
        release = _th.Event()

        def _slow_w1_issue(*args, **kwargs):
            entered.set()
            release.wait(timeout=3.0)
            return orig_w1_issue(*args, **kwargs)

        worker1._issue_session = _slow_w1_issue  # type: ignore[method-assign]
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(worker1.refresh_session, ref_tok)
            assert entered.wait(timeout=3.0)
            f2 = pool.submit(worker2.refresh_session, ref_tok)
            try:
                f2_out = f2.result(timeout=3.0)
                outcomes = [("ok", f2_out)]
            except AuthServiceError as e:
                outcomes = [(e.status_code, e.clear_cookie)]
            finally:
                release.set()
            outcomes.append(("ok", f1.result(timeout=3.0)))
        worker1._issue_session = orig_w1_issue  # type: ignore[method-assign]
        ok_res = [o for o in outcomes if o[0] == "ok"]
        c409_res = [o for o in outcomes if o == (409, False)]
        assert len(ok_res) == 1 and len(c409_res) == 1
        new_ref = ok_res[0][1][1]
        # New refresh token from winning worker works cleanly (family NOT revoked)
        out2, _ = worker1.refresh_session(new_ref)
        assert out2.access_token
        # Subsequent reuse of old token after completion triggers 401 replay revocation
        with pytest.raises(AuthServiceError) as exc_rep:
            worker2.refresh_session(ref_tok)
        assert exc_rep.value.status_code == 401 and exc_rep.value.clear_cookie is True

        # 3. Verify persisted DB event counts (OTP_ISSUED vs OTP_COOLDOWN_REJECTED), same-phone-diff-IP quota,
        #    restart persistence, and expired/abandoned refresh lease recovery
        from sqlalchemy import func, select
        from backend.db.models import AuthRateLimitEvent, AuthRefreshInflight, OtpChallenge

        with sf() as s:
            issued_ph = s.scalar(
                select(func.count(AuthRateLimitEvent.id)).where(
                    AuthRateLimitEvent.scope_type == "PHONE",
                    AuthRateLimitEvent.scope_key == "+919876543210",
                    AuthRateLimitEvent.event_kind == "OTP_ISSUED",
                )
            )
            cd_ph = s.scalar(
                select(func.count(AuthRateLimitEvent.id)).where(
                    AuthRateLimitEvent.scope_type == "PHONE",
                    AuthRateLimitEvent.scope_key == "+919876543210",
                    AuthRateLimitEvent.event_kind == "OTP_COOLDOWN_REJECTED",
                )
            )
            chal_cnt = s.scalar(
                select(func.count(OtpChallenge.id)).where(OtpChallenge.phone == "+919876543210")
            )
            assert issued_ph == 5
            assert cd_ph == 4
            assert chal_cnt == 5

            # Abandoned expired lease in auth_refresh_inflight is recovered cleanly
            s.add(
                AuthRefreshInflight(
                    token_digest="stale-digest-placeholder",
                    worker_id="dead-worker",
                    expires_at=clock[0] - timedelta(seconds=30),
                )
            )
            s.commit()

        # Process restart: fresh AuthService instance still enforces persisted quota
        worker_restarted = AuthService(config=cfg, session_factory=sf, otp_provider=prov, now_fn=lambda: clock[0])
        with pytest.raises(AuthServiceError) as exc_restart:
            worker_restarted.request_registration_otp(req_payload, client_ip="10.0.0.99")
        assert exc_restart.value.status_code == 429

        # Same phone from different IPs shares the 5/900s phone quota; LOGIN path cooldown persists without consuming quota
        from backend.auth.schemas import LoginRequestOtpIn
        login_p = LoginRequestOtpIn(phone="9876543219")
        clock[0] += timedelta(seconds=1000)
        assert worker1.request_login_otp(login_p, client_ip="10.0.1.1").challenge_id > 0
        clock[0] += timedelta(seconds=5)
        with pytest.raises(AuthServiceError) as exc_l_cd:
            worker2.request_login_otp(login_p, client_ip="10.0.1.2")
        assert exc_l_cd.value.status_code == 429
        for i in range(4):
            clock[0] += timedelta(seconds=61)
            assert worker1.request_login_otp(login_p, client_ip=f"10.0.1.{i + 3}").challenge_id > 0
        clock[0] += timedelta(seconds=61)
        with pytest.raises(AuthServiceError) as exc_l_q:
            worker2.request_login_otp(login_p, client_ip="10.0.1.9")
        assert exc_l_q.value.status_code == 429

        # 4. Concurrent quota barriers (same phone diff IPs, diff phones same IP, concurrent cooldown)
        from backend.auth.otp_provider import OtpDeliveryProvider, OtpDeliveryResult
        from backend.auth.security import compute_token_digest
        from backend.db.models import AuditEvent, AuthSession

        # 4a. Same phone, different IPs at 5-OTP quota boundary
        conc_phone = "9876543301"
        b_ph = _th.Barrier(6)

        def _req_reg_ip(idx: int) -> int:
            w = AuthService(config=cfg, session_factory=sf, otp_provider=prov, now_fn=lambda: clock[0])
            b_ph.wait(timeout=3.0)
            try:
                w.request_registration_otp(
                    RegisterRequestOtpIn(
                        owner_name="C",
                        phone=conc_phone,
                        shop_name="Conc",
                        location="Hyd",
                        preferred_language="en-IN",
                        terms_accepted=True,
                    ),
                    client_ip=f"10.2.0.{idx}",
                )
                return 200
            except AuthServiceError as e:
                return e.status_code

        with ThreadPoolExecutor(max_workers=6) as pool:
            ph_codes = list(pool.map(_req_reg_ip, range(6)))
        # Only 1 can win during cooldown (others 429 cooldown)
        assert ph_codes.count(200) == 1 and ph_codes.count(429) == 5

        # 4b. Different phones, same IP at 15-OTP IP quota boundary
        b_ip = _th.Barrier(17)
        shared_ip = "10.3.0.1"

        def _req_diff_phone(idx: int) -> int:
            w = AuthService(config=cfg, session_factory=sf, otp_provider=prov, now_fn=lambda: clock[0])
            b_ip.wait(timeout=3.0)
            try:
                w.request_registration_otp(
                    RegisterRequestOtpIn(
                        owner_name="C",
                        phone=f"9876544{idx:03d}",
                        shop_name="ConcIP",
                        location="Hyd",
                        preferred_language="en-IN",
                        terms_accepted=True,
                    ),
                    client_ip=shared_ip,
                )
                return 200
            except AuthServiceError as e:
                return e.status_code

        with ThreadPoolExecutor(max_workers=17) as pool:
            ip_codes = list(pool.map(_req_diff_phone, range(17)))
        assert ip_codes.count(200) == 15 and ip_codes.count(429) == 2

        # 5. Refresh lease expiry recovery, >15s slow-worker fencing, stale release guard, & concurrent logout
        r_lease = worker1.request_registration_otp(
            RegisterRequestOtpIn(
                owner_name="L",
                phone="9876545001",
                shop_name="Lease Shop",
                location="Hyd",
                preferred_language="en-IN",
                terms_accepted=True,
            ),
            client_ip="10.4.0.1",
        )
        otp_lease = prov.get_latest_for_test("+919876545001", "REGISTER")
        assert otp_lease is not None
        _, ref_lease = worker1.verify_registration_otp(
            RegisterVerifyOtpIn(challenge_id=r_lease.challenge_id, phone="9876545001", otp=otp_lease)
        )
        # Unrelated session stays active across family revocation
        r_unrel = worker1.request_registration_otp(
            RegisterRequestOtpIn(
                owner_name="U",
                phone="9876545002",
                shop_name="Unrel Shop",
                location="Hyd",
                preferred_language="en-IN",
                terms_accepted=True,
            ),
            client_ip="10.4.0.2",
        )
        otp_unrel = prov.get_latest_for_test("+919876545002", "REGISTER")
        assert otp_unrel is not None
        out_unrel, ref_unrel = worker1.verify_registration_otp(
            RegisterVerifyOtpIn(challenge_id=r_unrel.challenge_id, phone="9876545002", otp=otp_unrel)
        )

        # Insert expired lease for actual token digest -> recovered cleanly
        dig_lease = compute_token_digest(secret=cfg.refresh_secret, token=ref_lease)
        with sf() as s:
            s.add(
                AuthRefreshInflight(
                    token_digest=dig_lease,
                    worker_id="crashed-worker:0001",
                    expires_at=clock[0] - timedelta(seconds=5),
                )
            )
            s.commit()
        out_l2, ref_l2 = worker1.refresh_session(ref_lease)
        assert out_l2.access_token

        # Stale lease release does NOT delete a newer owner's lock
        with sf() as s:
            s.add(
                AuthRefreshInflight(
                    token_digest="active-digest-keep",
                    worker_id="newer-owner:1111",
                    expires_at=clock[0] + timedelta(seconds=15),
                )
            )
            s.commit()
        worker1._release_refresh_inflight("active-digest-keep", "stale-owner:0000")
        with sf() as s:
            assert s.get(AuthRefreshInflight, "active-digest-keep") is not None

        # Slow worker exceeding 15s lease -> ownership transfers to worker2 -> stale worker1 is fenced (409, clear_cookie=False)
        # and does NOT revoke the session family; also verify missing lease record fails closed with 409.
        orig_acq = worker1._acquire_refresh_inflight

        def _slow_acq_transfer(d: str, n: datetime) -> str:
            lo = orig_acq(d, n)
            clock[0] += timedelta(seconds=20)
            # Worker 2 takes over expired lease and rotates ref_l2 before worker 1 reaches BEGIN IMMEDIATE
            out_takeover, ref_takeover = worker2.refresh_session(ref_l2)
            assert out_takeover.access_token
            _slow_acq_transfer.ref_takeover = ref_takeover  # type: ignore[attr-defined]
            return lo

        worker1._acquire_refresh_inflight = _slow_acq_transfer  # type: ignore[method-assign]
        try:
            with pytest.raises(AuthServiceError) as exc_stale:
                worker1.refresh_session(ref_l2)
            assert exc_stale.value.status_code == 409
            assert exc_stale.value.clear_cookie is False
        finally:
            worker1._acquire_refresh_inflight = orig_acq  # type: ignore[method-assign]

        # Family was NOT revoked by stale worker1: worker2's rotated token still refreshes cleanly
        out_l3, ref_l3 = worker2.refresh_session(_slow_acq_transfer.ref_takeover)  # type: ignore[attr-defined]
        assert out_l3.access_token

        # Missing lease record (e.g. deleted before refresh_session enters tx) also fails closed with 409
        def _missing_acq(d: str, n: datetime) -> str:
            _ = orig_acq(d, n)
            worker1._release_refresh_inflight(d, "nonexistent")
            with sf() as s:
                row = s.get(AuthRefreshInflight, d)
                if row is not None:
                    s.delete(row)
                    s.commit()
            return "missing-owner:9999"

        worker1._acquire_refresh_inflight = _missing_acq  # type: ignore[method-assign]
        try:
            with pytest.raises(AuthServiceError) as exc_miss:
                worker1.refresh_session(ref_l3)
            assert exc_miss.value.status_code == 409
            assert exc_miss.value.clear_cookie is False
        finally:
            worker1._acquire_refresh_inflight = orig_acq  # type: ignore[method-assign]

        # Logout while an active refresh lease exists succeeds cleanly (no NameError/500) and revokes session
        dig_l3 = compute_token_digest(secret=cfg.refresh_secret, token=ref_l3)
        with sf() as s:
            s.add(
                AuthRefreshInflight(
                    token_digest=dig_l3,
                    worker_id="other-worker:2222",
                    expires_at=clock[0] + timedelta(seconds=15),
                )
            )
            s.commit()
        worker1.logout(ref_l3)
        with sf() as s:
            sess_l3 = s.scalar(select(AuthSession).where(AuthSession.refresh_token_digest == dig_l3))
            assert sess_l3 is not None and sess_l3.revoked_at is not None
        clock[0] += timedelta(seconds=16)
        with pytest.raises(AuthServiceError) as exc_after_logout:
            worker2.refresh_session(ref_l3)
        assert exc_after_logout.value.status_code == 401 and exc_after_logout.value.clear_cookie is True

        # Concurrent logout + refresh never raises NameError/500 and leaves no unauthorized active session
        import threading
        r_conc = worker1.request_registration_otp(
            RegisterRequestOtpIn(
                owner_name="L4",
                phone="9876545003",
                shop_name="Lease Shop 4",
                location="Hyd",
                preferred_language="en-IN",
                terms_accepted=True,
            ),
            client_ip="10.4.0.3",
        )
        otp_conc = prov.get_latest_for_test("+919876545003", "REGISTER")
        assert otp_conc is not None
        out_conc, ref_conc = worker1.verify_registration_otp(
            RegisterVerifyOtpIn(challenge_id=r_conc.challenge_id, phone="9876545003", otp=otp_conc)
        )
        conc_barrier = threading.Barrier(2)
        conc_results: list[tuple[str, object]] = []

        def _do_logout() -> None:
            conc_barrier.wait(timeout=5.0)
            worker2.logout(ref_conc)
            conc_results.append(("logout", "ok"))

        def _do_refresh() -> None:
            conc_barrier.wait(timeout=5.0)
            try:
                _, new_ref = worker1.refresh_session(ref_conc)
                conc_results.append(("refresh", new_ref))
            except AuthServiceError as e:
                conc_results.append(("refresh_err", e.status_code))

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_do_logout)
            f2 = pool.submit(_do_refresh)
            f1.result(timeout=5.0)
            f2.result(timeout=5.0)
        assert ("logout", "ok") in conc_results
        for kind, val in conc_results:
            if kind == "refresh" and isinstance(val, str):
                worker2.logout(val)
        with sf() as s:
            active_conc = s.scalars(
                select(AuthSession).where(
                    AuthSession.family_id == out_conc.user.id,  # check via user_id below
                )
            ).all()
            _ = active_conc
            user_active = s.scalars(
                select(AuthSession).where(
                    AuthSession.user_id == out_conc.user.id,
                    AuthSession.revoked_at.is_(None),
                )
            ).all()
            assert len(user_active) == 0

        # Verify replay on ref_lease revokes its family while ref_unrel stays active
        with pytest.raises(AuthServiceError) as exc_r2:
            worker2.refresh_session(ref_lease)
        assert exc_r2.value.status_code == 401 and exc_r2.value.clear_cookie is True
        with sf() as s:
            rep_ev = s.scalar(select(AuditEvent).where(AuditEvent.action == "SESSION_REPLAY_DETECTED"))
            assert rep_ev is not None
        out_unrel2, _ = worker1.refresh_session(ref_unrel)
        assert out_unrel2.access_token

        # 6. OTP delivery failure & uncertain outcome across REGISTER / LOGIN / JOIN_INVITE (no quota restore)
        class _FailingOtpProvider(OtpDeliveryProvider):
            def __init__(self, mode: str) -> None:
                self.mode = mode
                self.calls = 0

            def send_otp(self, *, phone: str, otp: str, purpose: str) -> OtpDeliveryResult:
                self.calls += 1
                if self.mode == "raise":
                    raise RuntimeError("Gateway timeout secret_key_xyz")
                if self.mode == "uncertain":
                    return OtpDeliveryResult(delivered=False, is_simulated=True, provider_name="FAIL_TEST")
                return OtpDeliveryResult(delivered=True, is_simulated=True, provider_name="OK_TEST")

        fail_prov = _FailingOtpProvider("raise")
        fail_svc = AuthService(config=cfg, session_factory=sf, otp_provider=fail_prov, now_fn=lambda: clock[0])
        with pytest.raises(AuthServiceError) as exc_fail:
            fail_svc.request_registration_otp(
                RegisterRequestOtpIn(
                    owner_name="F",
                    phone="9876546001",
                    shop_name="Fail Shop",
                    location="Hyd",
                    preferred_language="en-IN",
                    terms_accepted=True,
                ),
                client_ip="10.5.0.1",
            )
        assert exc_fail.value.status_code == 503
        assert "secret_key_xyz" not in str(exc_fail.value)
        assert fail_prov.calls == 1
        # Quota was consumed (1 OTP_ISSUED persisted) and uncertain delivery also returns 503 without restore
        fail_prov.mode = "uncertain"
        clock[0] += timedelta(seconds=61)
        with pytest.raises(AuthServiceError) as exc_unc:
            fail_svc.request_login_otp(LoginRequestOtpIn(phone="9876545002"), client_ip="10.5.0.2")
        assert exc_unc.value.status_code == 503
        assert fail_prov.calls == 2
        with sf() as s:
            assert (
                s.scalar(
                    select(func.count(AuthRateLimitEvent.id)).where(
                        AuthRateLimitEvent.scope_type == "PHONE",
                        AuthRateLimitEvent.scope_key == "+919876546001",
                        AuthRateLimitEvent.event_kind == "OTP_ISSUED",
                    )
                )
                == 1
            )
        # Subsequent resend after cooldown succeeds once provider recovers
        fail_prov.mode = "ok"
        clock[0] += timedelta(seconds=61)
        ok_resend = fail_svc.request_registration_otp(
            RegisterRequestOtpIn(
                owner_name="F",
                phone="9876546001",
                shop_name="Fail Shop",
                location="Hyd",
                preferred_language="en-IN",
                terms_accepted=True,
            ),
            client_ip="10.5.0.1",
        )
        assert ok_resend.challenge_id > 0 and fail_prov.calls == 3
    finally:
        eng.dispose()
