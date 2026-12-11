"""Phase 19.1.2 tests for employee password onboarding, invitation rotation, and final auth hardening."""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select, text as sa_text

from backend.auth.config import get_auth_config
from backend.auth.dependencies import AuthContext
from backend.auth.otp_provider import SimulatedDevOtpProvider
from backend.auth.schemas import PasswordChangeIn, PasswordJoinIn, PasswordRecoverIn
from backend.auth.security import decode_access_token
from backend.auth.service import AuthService, AuthServiceError
from backend.db.config import get_database_config
from backend.db.models import (
    AuthRateLimitEvent,
    AuthRecoveryCode,
    AuthSession,
    EmployeeInvitation,
    Shop,
    ShopMembership,
    User,
)
from backend.db.session import create_db_engine, create_session_factory
from backend.main import create_app


def _make_env(tmp_path: Path, *, auth_mode: str = "password_and_otp"):
    db_file = tmp_path / "emp_onboard.db"
    cfg = get_auth_config(
        env="test",
        auth_secret="emp-test-auth-secret-at-least-32-bytes-long-111",
        otp_secret="emp-test-otp-secret-at-least-32-bytes-long-2222",
        refresh_secret="emp-test-refresh-secret-at-least-32-bytes-long-3",
        allow_simulated_otp=True,
        legacy_routes_enabled=False,
        auth_mode=auth_mode,
        restricted_registration=True,
    )
    prov = SimulatedDevOtpProvider(expose_preview=False)
    app = create_app(
        r3_sqlite_path=str(db_file),
        seed_demo=False,
        auth_config=cfg,
        otp_provider=prov,
    )
    db_cfg = get_database_config(env="test", sqlite_path=str(db_file))
    sf = create_session_factory(create_db_engine(db_cfg))
    svc = AuthService(config=cfg, session_factory=sf, otp_provider=prov)
    return TestClient(app), cfg, sf, svc, prov, db_file


def _register_owner(client: TestClient, svc: AuthService, *, phone: str, shop_name: str, pw: str):
    code, _ = svc.issue_registration_grant(phone=phone)
    resp = client.post(
        "/api/auth/register/password",
        json={
            "shop_name": shop_name,
            "location": "Hyderabad",
            "phone": phone,
            "password": pw,
            "confirm_password": pw,
            "preferred_language": "en-IN",
            "terms_accepted": True,
            "registration_code": code,
        },
    )
    assert resp.status_code == 201
    return resp.json()


def _create_invite(client: TestClient, owner: dict, *, name: str, phone: str):
    resp = client.post(
        "/api/r3/team/invitations",
        headers={
            "Authorization": f"Bearer {owner['access_token']}",
            "X-Shop-Id": str(owner["active_shop_id"]),
            "X-Shop-Context-Version": str(owner["shop_context_version"]),
        },
        json={"employee_name": name, "phone": phone},
    )
    assert resp.status_code == 201
    assert resp.headers.get("cache-control") == "no-store"
    assert resp.headers.get("pragma") == "no-cache"
    return resp.json()


def test_employee_password_join_happy_path_and_no_extra_shop(tmp_path: Path) -> None:
    client, cfg, sf, svc, _, _ = _make_env(tmp_path)
    pw_owner = "Owner Passphrase 2026 Strong!"
    pw_emp = "Employee Passphrase 2026 Strong!"
    owner = _register_owner(client, svc, phone="9876510001", shop_name="Alpha Kirana", pw=pw_owner)
    inv = _create_invite(client, owner, name="Raju Helper", phone="9876510002")

    join_resp = client.post(
        "/api/auth/join/password",
        json={
            "phone": "9876510002",
            "password": pw_emp,
            "confirm_password": pw_emp,
            "preferred_language": "te-IN",
            "invitation_id": inv["id"],
            "invitation_secret": inv["invitation_secret"],
            "terms_accepted": True,
        },
    )
    assert join_resp.status_code == 201
    assert join_resp.headers.get("cache-control") == "no-store"
    assert join_resp.headers.get("pragma") == "no-cache"
    body = join_resp.json()
    assert body["active_shop_id"] == owner["active_shop_id"]
    assert body["user"]["is_verified"] is False
    assert body["user"]["phone_verified"] is False
    assert body["user"]["has_password"] is True
    assert len(body["shops"]) == 1 and body["shops"][0]["role"] == "EMPLOYEE"

    with sf() as s:
        assert len(s.scalars(select(Shop)).all()) == 1  # No extra shop created
        u = s.get(User, body["user"]["id"])
        assert u is not None and u.password_hash != pw_emp and u.display_name == "Raju Helper"
        mems = s.scalars(select(ShopMembership).where(ShopMembership.user_id == u.id)).all()
        assert len(mems) == 1 and mems[0].role == "EMPLOYEE"

    # Subsequent password login succeeds; employee cannot access owner-only team management (403)
    assert client.post("/api/auth/login/password", json={"phone": "9876510002", "password": pw_emp}).status_code == 200
    assert (
        client.get("/api/r3/team", headers={"Authorization": f"Bearer {body['access_token']}"}).status_code
        == 403
    )


def test_employee_password_join_rejects_invalid_takeover_and_rate_limits(tmp_path: Path, caplog) -> None:
    caplog.set_level(logging.INFO)
    client, cfg, sf, svc, prov, _ = _make_env(tmp_path)
    pw = "Secure Join Passphrase 2026!"
    owner = _register_owner(client, svc, phone="9876511001", shop_name="Beta Kirana", pw=pw)
    inv = _create_invite(client, owner, name="Emp Two", phone="9876511002")

    # Wrong phone, invalid ID, missing terms, 422 redaction (before exhausting 9876511002 rate limit)
    assert (
        client.post(
            "/api/auth/join/password",
            json={
                "phone": "9876511999",
                "password": pw,
                "confirm_password": pw,
                "preferred_language": "en-IN",
                "invitation_id": inv["id"],
                "invitation_secret": inv["invitation_secret"],
                "terms_accepted": True,
            },
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/auth/join/password",
            json={
                "phone": "9876511002",
                "password": pw,
                "confirm_password": pw,
                "preferred_language": "en-IN",
                "invitation_id": 999999,
                "invitation_secret": inv["invitation_secret"],
                "terms_accepted": True,
            },
        ).status_code
        == 404
    )

    # Wrong secret & invalid invitation never invoke scrypt hashing
    hash_calls = 0
    orig_hash = svc._run_password_hash

    def _counting_hash(p: str) -> str:
        nonlocal hash_calls
        hash_calls += 1
        return orig_hash(p)

    svc._run_password_hash = _counting_hash  # type: ignore[method-assign]
    try:
        for idx in range(6):
            with pytest.raises(AuthServiceError) as exc_bad:
                svc.join_with_password(
                    PasswordJoinIn(
                        phone="9876511004",
                        password=pw,
                        confirm_password=pw,
                        preferred_language="en-IN",
                        invitation_id=inv["id"],
                        invitation_secret="wrong-secret-0123456789",
                        terms_accepted=True,
                    ),
                    client_ip=f"10.60.0.{idx}",
                )
            assert exc_bad.value.status_code == (429 if idx == 5 else 403)
        assert hash_calls == 0
    finally:
        svc._run_password_hash = orig_hash  # type: ignore[method-assign]
    r_422 = client.post(
        "/api/auth/join/password",
        json={
            "phone": "bad",
            "password": "SENTINEL_JOIN_PW_422",
            "confirm_password": "SENTINEL_JOIN_PW_422",
            "preferred_language": "en-IN",
            "invitation_id": inv["id"],
            "invitation_secret": "SENTINEL_JOIN_SECRET_422",
            "terms_accepted": False,
        },
    )
    assert r_422.status_code == 422
    assert "SENTINEL_JOIN_PW_422" not in r_422.text
    assert "SENTINEL_JOIN_SECRET_422" not in r_422.text
    assert "SENTINEL_JOIN_SECRET_422" not in caplog.text

    # Existing OTP account takeover rejected (409, password_hash stays None)
    otp_req = client.post(
        "/api/auth/register/request-otp",
        json={
            "shop_name": "OTP Emp Shop",
            "location": "Hyd",
            "phone": "9876511003",
            "preferred_language": "en-IN",
            "terms_accepted": True,
        },
    )
    otp_c = prov.get_latest_for_test("+919876511003", "REGISTER")
    assert otp_c is not None
    client.post(
        "/api/auth/register/verify-otp",
        json={"challenge_id": otp_req.json()["challenge_id"], "phone": "9876511003", "otp": otp_c},
    )
    inv_otp = _create_invite(client, owner, name="OTP Emp", phone="9876511003")
    r_take = client.post(
        "/api/auth/join/password",
        json={
            "phone": "9876511003",
            "password": pw,
            "confirm_password": pw,
            "preferred_language": "en-IN",
            "invitation_id": inv_otp["id"],
            "invitation_secret": inv_otp["invitation_secret"],
            "terms_accepted": True,
        },
    )
    assert r_take.status_code == 409
    with sf() as s:
        u_otp = s.scalar(select(User).where(User.phone == "+919876511003"))
        assert u_otp is not None and u_otp.password_hash is None


def test_employee_password_join_concurrency_and_rollback(tmp_path: Path) -> None:
    client, cfg, sf, svc, _, _ = _make_env(tmp_path)
    pw = "Concurrent Join Passphrase 2026!"
    owner1 = _register_owner(client, svc, phone="9876512001", shop_name="Shop One", pw=pw)
    owner2 = _register_owner(client, svc, phone="9876512002", shop_name="Shop Two", pw=pw)
    inv1 = _create_invite(client, owner1, name="Conc Emp", phone="9876512003")
    inv2 = _create_invite(client, owner2, name="Conc Emp", phone="9876512003")

    # Rollback on failure during _issue_session: User, Membership, Invitation remain clean while rate-limit persists
    orig_issue = svc._issue_session

    def _fail_issue(*args, **kwargs):
        raise RuntimeError("Simulated session failure")

    svc._issue_session = _fail_issue  # type: ignore[method-assign]
    try:
        with pytest.raises(RuntimeError, match="Simulated session failure"):
            svc.join_with_password(
                PasswordJoinIn(
                    phone="9876512003",
                    password=pw,
                    confirm_password=pw,
                    preferred_language="en-IN",
                    invitation_id=inv1["id"],
                    invitation_secret=inv1["invitation_secret"],
                    terms_accepted=True,
                ),
                client_ip="10.61.0.1",
            )
    finally:
        svc._issue_session = orig_issue  # type: ignore[method-assign]

    with sf() as s:
        assert s.scalar(select(User).where(User.phone == "+919876512003")) is None
        inv_row = s.get(EmployeeInvitation, inv1["id"])
        assert inv_row is not None and inv_row.status == "PENDING"
        assert (
            s.scalar(
                select(AuthRateLimitEvent).where(
                    AuthRateLimitEvent.scope_key == "+919876512003",
                    AuthRateLimitEvent.event_kind == "PASSWORD_REGISTER_ATTEMPT",
                )
            )
            is not None
        )

    # Concurrent join using different invitation IDs for the same phone: only 1 succeeds
    b_diff = threading.Barrier(2)

    def _join_inv(inv_obj: dict) -> int:
        with TestClient(client.app) as c:
            b_diff.wait(timeout=5.0)
            return c.post(
                "/api/auth/join/password",
                json={
                    "phone": "9876512003",
                    "password": pw,
                    "confirm_password": pw,
                    "preferred_language": "en-IN",
                    "invitation_id": inv_obj["id"],
                    "invitation_secret": inv_obj["invitation_secret"],
                    "terms_accepted": True,
                },
            ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = list(pool.map(_join_inv, [inv1, inv2]))
    assert sorted(codes) == [201, 409]


def test_invitation_rotation_invalidates_old_secret(tmp_path: Path) -> None:
    """REV-P19-009: Revoking and re-issuing invalidates old invitation and secret."""
    client, cfg, sf, svc, _, _ = _make_env(tmp_path)
    pw = "Rotation Test Passphrase 2026!"
    owner = _register_owner(client, svc, phone="9876513001", shop_name="Rot Shop", pw=pw)
    inv_a = _create_invite(client, owner, name="Rot Emp", phone="9876513002")
    secret_a = inv_a["invitation_secret"]

    # Revoke invitation A, then issue invitation B
    rev = client.post(
        f"/api/r3/team/invitations/{inv_a['id']}/revoke",
        headers={
            "Authorization": f"Bearer {owner['access_token']}",
            "X-Shop-Id": str(owner["active_shop_id"]),
            "X-Shop-Context-Version": str(owner["shop_context_version"]),
        },
    )
    assert rev.status_code == 200
    inv_b = _create_invite(client, owner, name="Rot Emp", phone="9876513002")
    secret_b = inv_b["invitation_secret"]
    assert secret_b != secret_a

    # Create employee account via another shop or accept after login: first test join on old A & secret A on B
    assert (
        client.post(
            "/api/auth/join/password",
            json={
                "phone": "9876513002",
                "password": pw,
                "confirm_password": pw,
                "preferred_language": "en-IN",
                "invitation_id": inv_a["id"],
                "invitation_secret": secret_a,
                "terms_accepted": True,
            },
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/auth/join/password",
            json={
                "phone": "9876513002",
                "password": pw,
                "confirm_password": pw,
                "preferred_language": "en-IN",
                "invitation_id": inv_b["id"],
                "invitation_secret": secret_a,
                "terms_accepted": True,
            },
        ).status_code
        == 403
    )

    # Valid secret B on invitation B succeeds with exactly 1 EMPLOYEE membership
    ok_b = client.post(
        "/api/auth/join/password",
        json={
            "phone": "9876513002",
            "password": pw,
            "confirm_password": pw,
            "preferred_language": "en-IN",
            "invitation_id": inv_b["id"],
            "invitation_secret": secret_b,
            "terms_accepted": True,
        },
    )
    assert ok_b.status_code == 201
    with sf() as s:
        mems = s.scalars(select(ShopMembership).where(ShopMembership.user_id == ok_b.json()["user"]["id"])).all()
        assert len(mems) == 1 and mems[0].role == "EMPLOYEE"


def test_password_change_session_revalidation_and_recovery_invalidation(tmp_path: Path) -> None:
    """DEF-P19-006: Revoked initiating session cannot complete change_password; change revokes old recovery codes."""
    client, cfg, sf, svc, _, _ = _make_env(tmp_path)
    pw1 = "Change Revalidate One 2026!"
    pw2 = "Change Revalidate Two 2026!"
    owner = _register_owner(client, svc, phone="9876514001", shop_name="Chg Shop", pw=pw1)

    # Generate recovery codes, then change password -> old recovery codes invalidated
    rec = client.post(
        "/api/auth/recovery-codes/regenerate",
        headers={"Authorization": f"Bearer {owner['access_token']}"},
        json={"current_password": pw1},
    )
    assert rec.status_code == 200
    old_code = rec.json()["codes"][0]

    chg = client.post(
        "/api/auth/password/change",
        headers={"Authorization": f"Bearer {owner['access_token']}"},
        json={"current_password": pw1, "new_password": pw2, "confirm_password": pw2},
    )
    assert chg.status_code == 200
    assert (
        client.post(
            "/api/auth/password/recover",
            json={"phone": "9876514001", "recovery_code": old_code, "new_password": pw1, "confirm_password": pw1},
        ).status_code
        == 401
    )

    # Interrupt change_password after password verification and call logout -> change_password rejected (409)
    out2, ref2 = svc.login_with_password(
        __import__("backend.auth.schemas", fromlist=["PasswordLoginIn"]).PasswordLoginIn(
            phone="9876514001", password=pw2
        ),
        client_ip="10.62.0.1",
    )
    claims2 = decode_access_token(token=out2.access_token, secret=cfg.auth_secret)
    ctx2 = AuthContext(user_id=out2.user.id, session_id=int(claims2["sid"]), active_shop_id=out2.active_shop_id)
    orig_ver = svc._run_password_verify

    def _logout_mid_change(p: str, h: str | None) -> bool:
        svc._run_password_verify = orig_ver  # type: ignore[method-assign]
        ok = orig_ver(p, h)
        if ok:
            svc.logout(ref2)
        return ok

    svc._run_password_verify = _logout_mid_change  # type: ignore[method-assign]
    try:
        with pytest.raises(AuthServiceError) as exc_chg:
            svc.change_password(
                auth_ctx=ctx2,
                payload=PasswordChangeIn(current_password=pw2, new_password=pw1, confirm_password=pw1),
                client_ip="10.62.0.2",
            )
        assert exc_chg.value.status_code == 409
    finally:
        svc._run_password_verify = orig_ver  # type: ignore[method-assign]


def test_scrypt_config_expiry_post_lock_and_downgrade_rate_limit_guard(tmp_path: Path) -> None:
    """REV-P19-010, REV-P19-011, REV-P19-012."""
    # REV-P19-010: Production rejects non-(32768, 8, 3) scrypt tuples & non-power-of-2
    for bad_params in ((65536, 8, 3), (32768, 8, 4), (30000, 8, 3)):
        with pytest.raises(ValueError, match="scrypt"):
            get_auth_config(
                env="production",
                auth_secret="prod-auth-secret-at-least-32-chars-11111111",
                otp_secret="prod-otp-secret-at-least-32-chars-222222222",
                refresh_secret="prod-refresh-secret-at-least-32-chars-33333",
                allowed_origins=("https://voicekhata.onrender.com",),
                password_scrypt_n=bad_params[0],
                password_scrypt_r=bad_params[1],
                password_scrypt_p=bad_params[2],
            )

    # REV-P19-011: Controlled clock expires grant after hashing before final lock check
    client, cfg, sf, svc, _, _ = _make_env(tmp_path / "clock")
    clock = [datetime(2026, 12, 11, 15, 0, 0, tzinfo=timezone.utc)]
    c_svc = AuthService(config=cfg, session_factory=sf, otp_provider=SimulatedDevOtpProvider(), now_fn=lambda: clock[0])
    grant_code, _ = c_svc.issue_registration_grant(phone="9876515001", ttl_hours=1)
    orig_hash = c_svc._run_password_hash

    def _advance_clock_hash(p: str) -> str:
        clock[0] += timedelta(hours=2)  # grant expires while hashing!
        return orig_hash(p)

    c_svc._run_password_hash = _advance_clock_hash  # type: ignore[method-assign]
    try:
        with pytest.raises(AuthServiceError) as exc_exp:
            c_svc.register_with_password(
                __import__("backend.auth.schemas", fromlist=["PasswordRegisterIn"]).PasswordRegisterIn(
                    shop_name="Clock Exp Shop",
                    location="Hyd",
                    phone="9876515001",
                    password="Clock Expiry Passphrase 2026!",
                    confirm_password="Clock Expiry Passphrase 2026!",
                    preferred_language="en-IN",
                    terms_accepted=True,
                    registration_code=grant_code,
                ),
                client_ip="10.63.0.1",
            )
        assert exc_exp.value.status_code == 403
    finally:
        c_svc._run_password_hash = orig_hash  # type: ignore[method-assign]

    # REV-P19-012: 0009 downgrade refuses when password rate-limit events exist even with 0 password users
    db_mig = tmp_path / "mig_rl.db"
    db_cfg = get_database_config(env="test", sqlite_path=str(db_mig))
    al_cfg = Config("alembic.ini")
    al_cfg.set_main_option("sqlalchemy.url", db_cfg.database_url)
    command.upgrade(al_cfg, "head")
    eng = create_db_engine(db_cfg)
    with create_session_factory(eng)() as s:
        s.execute(
            sa_text(
                "INSERT INTO auth_rate_limit_events (scope_type, scope_key, event_kind, created_at) "
                "VALUES ('PHONE', '+919876515002', 'PASSWORD_LOGIN_ATTEMPT', :now)"
            ),
            {"now": datetime.now(timezone.utc)},
        )
        s.commit()
    with pytest.raises(RuntimeError, match="password rate-limit events"):
        command.downgrade(al_cfg, "0008_durable_auth_coordination")


def test_p19_2_backend_preflight_gate_invariants(tmp_path: Path) -> None:
    """Verify DEF-P19-008, REV-P19-011, REV-P19-013, REV-P19-014, and REV-P19-015."""
    client, cfg, sf, svc, _, _ = _make_env(tmp_path / "gate")

    # DEF-P19-008: Exactly one POST /api/auth/join/password route and unique OpenAPI operationIds
    from backend.auth.router import create_auth_router

    auth_router = create_auth_router(auth_service=svc, config=cfg, session_factory=sf)
    join_routes = [
        r
        for r in auth_router.routes
        if getattr(r, "path", None) == "/api/auth/join/password" and "POST" in getattr(r, "methods", set())
    ]
    assert len(join_routes) == 1
    openapi = client.get("/openapi.json").json()
    assert "post" in openapi["paths"]["/api/auth/join/password"]
    op_ids = [
        op["operationId"]
        for path_item in openapi["paths"].values()
        for op in path_item.values()
        if isinstance(op, dict) and "operationId" in op
    ]
    assert len(op_ids) == len(set(op_ids))

    # Auth capabilities endpoint exposes non-sensitive mode flags only
    caps = client.get("/api/auth/capabilities").json()
    assert caps["password_enabled"] is True and "secret" not in str(caps).lower()

    # REV-P19-015: Correct invited phone + correct invitation ID + wrong secret = 0 scrypt hashes
    pw1 = "Gate Passphrase One 2026!"
    pw2 = "Gate Passphrase Two 2026!"
    owner = _register_owner(client, svc, phone="9876520001", shop_name="Gate Shop", pw=pw1)
    inv = _create_invite(client, owner, name="Gate Emp", phone="9876520002")
    hash_calls = 0
    orig_hash = svc._run_password_hash

    def _cnt_hash(p: str) -> str:
        nonlocal hash_calls
        hash_calls += 1
        return orig_hash(p)

    svc._run_password_hash = _cnt_hash  # type: ignore[method-assign]
    try:
        with pytest.raises(AuthServiceError) as exc_ws:
            svc.join_with_password(
                PasswordJoinIn(
                    phone="9876520002",
                    password=pw1,
                    confirm_password=pw1,
                    preferred_language="en-IN",
                    invitation_id=inv["id"],
                    invitation_secret="wrong-secret-for-exact-phone",
                    terms_accepted=True,
                ),
                client_ip="10.70.0.1",
            )
        assert exc_ws.value.status_code == 403 and hash_calls == 0
    finally:
        svc._run_password_hash = orig_hash  # type: ignore[method-assign]

    # REV-P19-013: Deterministic revocation race (interrupt join_with_password after pre-validation -> owner revokes -> resume fails 403)
    def _revoke_mid_join(p: str) -> str:
        svc._run_password_hash = orig_hash  # type: ignore[method-assign]
        rev_r = client.post(
            f"/api/r3/team/invitations/{inv['id']}/revoke",
            headers={
                "Authorization": f"Bearer {owner['access_token']}",
                "X-Shop-Id": str(owner["active_shop_id"]),
                "X-Shop-Context-Version": str(owner["shop_context_version"]),
            },
        )
        assert rev_r.status_code == 200
        return orig_hash(p)

    svc._run_password_hash = _revoke_mid_join  # type: ignore[method-assign]
    try:
        with pytest.raises(AuthServiceError) as exc_rev_race:
            svc.join_with_password(
                PasswordJoinIn(
                    phone="9876520002",
                    password=pw1,
                    confirm_password=pw1,
                    preferred_language="en-IN",
                    invitation_id=inv["id"],
                    invitation_secret=inv["invitation_secret"],
                    terms_accepted=True,
                ),
                client_ip="10.70.0.2",
            )
        assert exc_rev_race.value.status_code == 403
    finally:
        svc._run_password_hash = orig_hash  # type: ignore[method-assign]
    with sf() as s:
        assert s.scalar(select(User).where(User.phone == "+919876520002")) is None

    # REV-P19-011: Controlled-clock expiry on join_with_password during hashing
    clock = [datetime(2026, 12, 11, 16, 0, 0, tzinfo=timezone.utc)]
    inv2 = _create_invite(client, owner, name="Clock Emp", phone="9876520003")
    with sf() as s:
        ir = s.get(EmployeeInvitation, inv2["id"])
        assert ir is not None
        ir.expires_at = clock[0] + timedelta(minutes=10)
        s.commit()
    c_svc = AuthService(config=cfg, session_factory=sf, otp_provider=SimulatedDevOtpProvider(), now_fn=lambda: clock[0])
    orig_ch = c_svc._run_password_hash

    def _adv_hash(p: str) -> str:
        clock[0] += timedelta(minutes=20)
        return orig_ch(p)

    c_svc._run_password_hash = _adv_hash  # type: ignore[method-assign]
    try:
        with pytest.raises(AuthServiceError) as exc_ce:
            c_svc.join_with_password(
                PasswordJoinIn(
                    phone="9876520003",
                    password=pw1,
                    confirm_password=pw1,
                    preferred_language="en-IN",
                    invitation_id=inv2["id"],
                    invitation_secret=inv2["invitation_secret"],
                    terms_accepted=True,
                ),
                client_ip="10.70.0.3",
            )
        assert exc_ce.value.status_code == 403
    finally:
        c_svc._run_password_hash = orig_ch  # type: ignore[method-assign]

    # REV-P19-014: Deterministic verification of BOTH outcomes (200 win AND 409 refresh-interrupted)
    # Branch A: change_password interrupted by refresh_session -> 409, old password & recovery code unchanged, refreshed session usable
    rec_g = client.post(
        "/api/auth/recovery-codes/regenerate",
        headers={"Authorization": f"Bearer {owner['access_token']}"},
        json={"current_password": pw1},
    ).json()
    out_a, ref_a = svc.login_with_password(
        __import__("backend.auth.schemas", fromlist=["PasswordLoginIn"]).PasswordLoginIn(phone="9876520001", password=pw1),
        client_ip="10.70.0.4",
    )
    claims_a = decode_access_token(token=out_a.access_token, secret=cfg.auth_secret)
    ctx_a = AuthContext(user_id=out_a.user.id, session_id=int(claims_a["sid"]), active_shop_id=out_a.active_shop_id)
    orig_v = svc._run_password_verify
    ref_new_holder: list[str] = []

    def _refresh_mid_change(p: str, h: str | None) -> bool:
        svc._run_password_verify = orig_v  # type: ignore[method-assign]
        ok = orig_v(p, h)
        if ok:
            out_r, new_r = svc.refresh_session(ref_a)
            ref_new_holder.append(out_r.access_token)
            _ = new_r
        return ok

    svc._run_password_verify = _refresh_mid_change  # type: ignore[method-assign]
    try:
        with pytest.raises(AuthServiceError) as exc_409:
            svc.change_password(
                auth_ctx=ctx_a,
                payload=PasswordChangeIn(current_password=pw1, new_password=pw2, confirm_password=pw2),
                client_ip="10.70.0.5",
            )
        assert exc_409.value.status_code == 409
    finally:
        svc._run_password_verify = orig_v  # type: ignore[method-assign]

    # Password & credential_version unchanged, refreshed session still usable, recovery codes still active
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {ref_new_holder[0]}"}).status_code == 200
    assert client.post("/api/auth/login/password", json={"phone": "9876520001", "password": pw1}).status_code == 200
    with sf() as s:
        u_g = s.get(User, out_a.user.id)
        assert u_g is not None and u_g.credential_version == 1
        active_rcs = s.scalars(
            select(AuthRecoveryCode).where(
                AuthRecoveryCode.user_id == u_g.id, AuthRecoveryCode.used_at.is_(None), AuthRecoveryCode.revoked_at.is_(None)
            )
        ).all()
        assert len(active_rcs) == 10

    # Branch B: change_password succeeds -> new password works, old password fails, old sessions & recovery codes invalidated
    out_b, _ = svc.login_with_password(
        __import__("backend.auth.schemas", fromlist=["PasswordLoginIn"]).PasswordLoginIn(phone="9876520001", password=pw1),
        client_ip="10.70.0.6",
    )
    claims_b = decode_access_token(token=out_b.access_token, secret=cfg.auth_secret)
    svc.change_password(
        auth_ctx=AuthContext(user_id=out_b.user.id, session_id=int(claims_b["sid"]), active_shop_id=out_b.active_shop_id),
        payload=PasswordChangeIn(current_password=pw1, new_password=pw2, confirm_password=pw2),
        client_ip="10.70.0.7",
    )
    assert client.post("/api/auth/login/password", json={"phone": "9876520001", "password": pw2}).status_code == 200
    assert client.post("/api/auth/login/password", json={"phone": "9876520001", "password": pw1}).status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {ref_new_holder[0]}"}).status_code == 401
    assert (
        client.post(
            "/api/auth/password/recover",
            json={"phone": "9876520001", "recovery_code": rec_g["codes"][0], "new_password": pw1, "confirm_password": pw1},
        ).status_code
        == 401
    )
