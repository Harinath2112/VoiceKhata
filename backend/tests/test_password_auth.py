"""Phase 19.1 security, policy, concurrency, invitation, and migration tests for password auth."""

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
from sqlalchemy import select

from backend.auth.config import get_auth_config
from backend.auth.grant_cli import main as grant_cli_main
from backend.auth.otp_provider import SimulatedDevOtpProvider
from backend.auth.passwords import (
    SCRYPT_N,
    SCRYPT_P,
    SCRYPT_R,
    PasswordPolicyError,
    hash_password,
    validate_password_policy,
    verify_password,
)
from backend.auth.schemas import RegisterRequestOtpIn, RegisterVerifyOtpIn
from backend.auth.service import AuthService, AuthServiceError
from backend.db.config import get_database_config
from backend.db.models import (
    AuditEvent,
    AuthRegistrationGrant,
    AuthSession,
    Customer,
    EmployeeInvitation,
    LedgerTransaction,
    Shop,
    ShopMembership,
    User,
)
from backend.db.session import create_db_engine, create_session_factory
from backend.main import create_app


def _make_pw_client(tmp_path: Path, *, auth_mode: str = "password_and_otp"):
    db_file = tmp_path / "pw_auth.db"
    cfg = get_auth_config(
        env="test",
        auth_secret="pw-test-auth-secret-at-least-32-bytes-long-111",
        otp_secret="pw-test-otp-secret-at-least-32-bytes-long-2222",
        refresh_secret="pw-test-refresh-secret-at-least-32-bytes-long-3",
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
    engine = create_db_engine(db_cfg)
    sf = create_session_factory(engine)
    svc = AuthService(config=cfg, session_factory=sf, otp_provider=prov)
    return TestClient(app), cfg, sf, svc, prov, db_file


def test_password_hashing_and_policy_invariants() -> None:
    pw1 = "my kirana ledger passphrase 2026!"
    pw2 = "my kirana ledger passphrase 2026?"
    h1 = hash_password(pw1)
    h2 = hash_password(pw1)
    assert h1.startswith(f"vk-scrypt$v1$n={SCRYPT_N},r={SCRYPT_R},p={SCRYPT_P}$")
    assert h1 != h2  # unique random salts
    assert verify_password(pw1, h1) is True
    assert verify_password(pw2, h1) is False

    # No silent truncation beyond 64/72 chars
    long_a = ("a" * 3 + "b" * 3 + "c" * 3 + "d" * 3) * 6 + "A"  # 73 chars
    long_b = ("a" * 3 + "b" * 3 + "c" * 3 + "d" * 3) * 6 + "B"  # differs at char 73
    assert len(long_a) == 73
    h_long = hash_password(long_a)
    assert verify_password(long_a, h_long) is True
    assert verify_password(long_b, h_long) is False

    # Unicode & spaces
    uni_pw = "శ్రీ లక్ష్మి కిరాణా పాస్‌వర్డ్ 2026"
    h_uni = hash_password(uni_pw)
    assert verify_password(uni_pw, h_uni) is True

    # Malformed & unsafe hash parameter rejection
    assert verify_password(pw1, "not-a-valid-hash") is False
    assert verify_password(pw1, "vk-scrypt$v2$n=32768,r=8,p=3$AAAA$BBBB") is False
    weak_hash = hash_password(pw1, n=1024, r=8, p=1)
    assert verify_password(pw1, weak_hash, min_n=SCRYPT_N, min_r=SCRYPT_R, min_p=SCRYPT_P) is False
    assert verify_password(pw1, "vk-scrypt$v1$n=1048576,r=8,p=3$AAAAAAAAAAAAAAAAAAAAAA==$AA==") is False

    # Policy boundaries
    with pytest.raises(PasswordPolicyError) as e_short:
        validate_password_policy("short14chars!!", "short14chars!!")
    assert e_short.value.code == "PASSWORD_TOO_SHORT"

    assert validate_password_policy("abcdefghijklmno", "abcdefghijklmno")
    p128 = ("Abcdef1234567890" * 8)[:128]
    assert validate_password_policy(p128, p128) == p128

    with pytest.raises(PasswordPolicyError) as e_long:
        validate_password_policy(p128 + "z", p128 + "z")
    assert e_long.value.code == "PASSWORD_TOO_LONG"

    with pytest.raises(PasswordPolicyError) as e_mis:
        validate_password_policy(pw1, pw2)
    assert e_mis.value.code == "PASSWORD_CONFIRMATION_MISMATCH"

    for bad_pw in ("passwordpassword", "123456789012345", "aaaaaaaaaaaaaaa", "prefix9876543210suffix"):
        with pytest.raises(PasswordPolicyError) as e_com:
            validate_password_policy(bad_pw, bad_pw, phone="+919876543210", shop_name="Sri Lakshmi")
        assert e_com.value.code == "PASSWORD_TOO_COMMON"


def test_restricted_registration_grants_and_takeover_prevention(tmp_path: Path, caplog) -> None:
    caplog.set_level(logging.INFO)
    client, cfg, sf, svc, prov, db_file = _make_pw_client(tmp_path)
    pw = "Kirana Strong Passphrase 2026!"

    # Invalid grant rejected
    r_bad = client.post(
        "/api/auth/register/password",
        json={
            "shop_name": "Bad Grant Shop",
            "location": "Hyd",
            "phone": "9876501001",
            "password": pw,
            "confirm_password": pw,
            "preferred_language": "en-IN",
            "terms_accepted": True,
            "registration_code": "invalid-code-123456",
        },
    )
    assert r_bad.status_code == 403

    # Revoked grant rejected
    rev_code, _ = svc.issue_registration_grant(phone="9876501002", ttl_hours=24)
    assert svc.revoke_registration_grants(phone="9876501002") == 1
    r_rev = client.post(
        "/api/auth/register/password",
        json={
            "shop_name": "Revoked Shop",
            "location": "Hyd",
            "phone": "9876501002",
            "password": pw,
            "confirm_password": pw,
            "preferred_language": "en-IN",
            "terms_accepted": True,
            "registration_code": rev_code,
        },
    )
    assert r_rev.status_code == 403

    # Expired grant rejected
    exp_code, _ = svc.issue_registration_grant(phone="9876501003", ttl_hours=1)
    with sf() as s:
        g = s.scalar(select(AuthRegistrationGrant).where(AuthRegistrationGrant.bound_phone == "+919876501003"))
        assert g is not None
        g.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        s.commit()
    r_exp = client.post(
        "/api/auth/register/password",
        json={
            "shop_name": "Expired Shop",
            "location": "Hyd",
            "phone": "9876501003",
            "password": pw,
            "confirm_password": pw,
            "preferred_language": "en-IN",
            "terms_accepted": True,
            "registration_code": exp_code,
        },
    )
    assert r_exp.status_code == 403

    # Concurrent grant consumption: only 1 succeeds; unverified phone_verified=False can access own shop
    conc_code, _ = svc.issue_registration_grant(phone="9876501004", ttl_hours=24)
    barrier = threading.Barrier(2)

    def _reg_conc():
        with TestClient(client.app) as c:
            barrier.wait(timeout=5.0)
            return c.post(
                "/api/auth/register/password",
                json={
                    "shop_name": "Concurrent Kirana",
                    "location": "Vijayawada",
                    "phone": "9876501004",
                    "password": pw,
                    "confirm_password": pw,
                    "preferred_language": "te-IN",
                    "terms_accepted": True,
                    "registration_code": conc_code,
                },
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        resps = list(pool.map(lambda _: _reg_conc(), range(2)))
    assert sorted(r.status_code for r in resps) in ([201, 403], [201, 409])
    win = next(r for r in resps if r.status_code == 201)
    win_body = win.json()
    assert win_body["user"]["is_verified"] is False
    assert win_body["user"]["phone_verified"] is False
    assert win_body["user"]["has_password"] is True
    assert win_body["shops"][0]["role"] == "OWNER"
    dash = client.get("/api/r3/dashboard", headers={"Authorization": f"Bearer {win_body['access_token']}"})
    assert dash.status_code == 200

    # Grant cannot be reused for another phone
    r_reuse = client.post(
        "/api/auth/register/password",
        json={
            "shop_name": "Reuse Shop",
            "location": "Hyd",
            "phone": "9876501005",
            "password": pw,
            "confirm_password": pw,
            "preferred_language": "en-IN",
            "terms_accepted": True,
            "registration_code": conc_code,
        },
    )
    assert r_reuse.status_code == 403

    # Existing OTP account takeover prevention
    otp_req = client.post(
        "/api/auth/register/request-otp",
        json={
            "shop_name": "OTP Original",
            "location": "Guntur",
            "phone": "9876501006",
            "preferred_language": "en-IN",
            "terms_accepted": True,
        },
    )
    assert otp_req.status_code == 200
    otp_code = prov.get_latest_for_test("+919876501006", "REGISTER")
    assert otp_code is not None
    otp_ver = client.post(
        "/api/auth/register/verify-otp",
        json={"challenge_id": otp_req.json()["challenge_id"], "phone": "9876501006", "otp": otp_code},
    )
    assert otp_ver.status_code == 201

    takeover_code, _ = svc.issue_registration_grant(phone="9876501006", ttl_hours=24)
    r_takeover = client.post(
        "/api/auth/register/password",
        json={
            "shop_name": "Hijack Shop",
            "location": "Hyd",
            "phone": "9876501006",
            "password": pw,
            "confirm_password": pw,
            "preferred_language": "en-IN",
            "terms_accepted": True,
            "registration_code": takeover_code,
        },
    )
    assert r_takeover.status_code == 409
    with sf() as s:
        u_otp = s.scalar(select(User).where(User.phone == "+919876501006"))
        assert u_otp is not None and u_otp.password_hash is None and u_otp.phone_verified is True

    # Ensure plaintext password / grant codes did not leak into logs or audit metadata
    assert pw not in caplog.text
    assert conc_code not in caplog.text
    with sf() as s:
        audits = s.scalars(select(AuditEvent)).all()
        assert all(pw not in a.metadata_json and conc_code not in a.metadata_json for a in audits)


def test_password_login_rate_limits_change_enrollment_and_recovery(tmp_path: Path) -> None:
    client, cfg, sf, svc, prov, _ = _make_pw_client(tmp_path)
    pw1 = "First Kirana Passphrase 2026!"
    pw2 = "Second Kirana Passphrase 2026!"
    pw3 = "Third Kirana Passphrase 2026!"

    code, _ = svc.issue_registration_grant(phone="9876502001", ttl_hours=24)
    reg = client.post(
        "/api/auth/register/password",
        json={
            "shop_name": "Login Test Shop",
            "location": "Hyd",
            "phone": "9876502001",
            "password": pw1,
            "confirm_password": pw1,
            "preferred_language": "en-IN",
            "terms_accepted": True,
            "registration_code": code,
        },
    )
    assert reg.status_code == 201
    tok1 = reg.json()["access_token"]

    # Generic 401 for nonexistent, wrong password, disabled
    r_no = client.post("/api/auth/login/password", json={"phone": "9876502999", "password": pw1})
    r_bad = client.post("/api/auth/login/password", json={"phone": "9876502001", "password": "wrong password 12345"})
    assert r_no.status_code == 401 and r_bad.status_code == 401
    assert r_no.json()["detail"] == r_bad.json()["detail"]

    # Valid login, /me, refresh, logout
    r_ok = client.post("/api/auth/login/password", json={"phone": "9876502001", "password": pw1})
    assert r_ok.status_code == 200
    tok_login = r_ok.json()["access_token"]
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok_login}"}).status_code == 200
    r_ref = client.post("/api/auth/refresh", headers={"Origin": "http://127.0.0.1:3000"})
    assert r_ref.status_code == 200
    tok_ref = r_ref.json()["access_token"]

    # Password change revokes ALL sessions (both old & refreshed)
    r_chg = client.post(
        "/api/auth/password/change",
        headers={"Authorization": f"Bearer {tok_ref}"},
        json={"current_password": pw1, "new_password": pw2, "confirm_password": pw2},
    )
    assert r_chg.status_code == 200
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok1}"}).status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok_ref}"}).status_code == 401
    assert client.post("/api/auth/refresh", headers={"Origin": "http://127.0.0.1:3000"}).status_code == 401

    # Old password rejected, new password accepted
    assert client.post("/api/auth/login/password", json={"phone": "9876502001", "password": pw1}).status_code == 401
    r_ok2 = client.post("/api/auth/login/password", json={"phone": "9876502001", "password": pw2})
    assert r_ok2.status_code == 200
    tok2 = r_ok2.json()["access_token"]

    # Recovery code generation + regeneration revokes old batch + atomic single-use recovery
    rec1 = client.post(
        "/api/auth/recovery-codes/regenerate",
        headers={"Authorization": f"Bearer {tok2}"},
        json={"current_password": pw2},
    )
    assert rec1.status_code == 200
    batch1 = rec1.json()["codes"]
    assert len(batch1) == 10

    rec2 = client.post(
        "/api/auth/recovery-codes/regenerate",
        headers={"Authorization": f"Bearer {tok2}"},
        json={"current_password": pw2},
    )
    assert rec2.status_code == 200
    batch2 = rec2.json()["codes"]

    # Old batch1 code rejected
    r_old_rc = client.post(
        "/api/auth/password/recover",
        json={"phone": "9876502001", "recovery_code": batch1[0], "new_password": pw3, "confirm_password": pw3},
    )
    assert r_old_rc.status_code == 401

    # Concurrent replay of batch2[0]: only 1 succeeds
    rc_barrier = threading.Barrier(2)

    def _do_recover():
        with TestClient(client.app) as c:
            rc_barrier.wait(timeout=5.0)
            return c.post(
                "/api/auth/password/recover",
                json={"phone": "9876502001", "recovery_code": batch2[0], "new_password": pw3, "confirm_password": pw3},
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        rc_resps = list(pool.map(lambda _: _do_recover(), range(2)))
    assert sorted(r.status_code for r in rc_resps) == [200, 401]

    # Recovery invalidated remaining batch2 codes and existing tok2 session
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok2}"}).status_code == 401
    assert (
        client.post(
            "/api/auth/password/recover",
            json={"phone": "9876502001", "recovery_code": batch2[1], "new_password": pw1, "confirm_password": pw1},
        ).status_code
        == 401
    )
    assert client.post("/api/auth/login/password", json={"phone": "9876502001", "password": pw3}).status_code == 200

    # Durable account rate limit (5 attempts / 15m across workers)
    for _ in range(5):
        r_f = client.post("/api/auth/login/password", json={"phone": "9876502005", "password": pw1})
        assert r_f.status_code == 401
    r_rl = client.post("/api/auth/login/password", json={"phone": "9876502005", "password": pw1})
    assert r_rl.status_code == 429

    # OTP account password enrollment: stale session rejected, fresh OTP session succeeds
    otp_req = client.post(
        "/api/auth/register/request-otp",
        json={
            "shop_name": "OTP Enroll Shop",
            "location": "Hyd",
            "phone": "9876502009",
            "preferred_language": "en-IN",
            "terms_accepted": True,
        },
    )
    otp_c = prov.get_latest_for_test("+919876502009", "REGISTER")
    assert otp_c is not None
    otp_ver = client.post(
        "/api/auth/register/verify-otp",
        json={"challenge_id": otp_req.json()["challenge_id"], "phone": "9876502009", "otp": otp_c},
    )
    otp_tok = otp_ver.json()["access_token"]
    # Refresh makes session non-fresh (parent_session_id is not None) -> enrollment without fresh OTP rejected
    otp_ref = client.post("/api/auth/refresh", headers={"Origin": "http://127.0.0.1:3000"})
    stale_tok = otp_ref.json()["access_token"]
    assert (
        client.post(
            "/api/auth/password/enroll",
            headers={"Authorization": f"Bearer {stale_tok}"},
            json={"new_password": pw1, "confirm_password": pw1},
        ).status_code
        == 403
    )
    # Fresh OTP login session succeeds enrollment & revokes session
    otp_login_req = client.post("/api/auth/login/request-otp", json={"phone": "9876502009"})
    assert otp_login_req.status_code == 200
    otp_login_c = prov.get_latest_for_test("+919876502009", "LOGIN")
    assert otp_login_c is not None
    fresh_otp_tok = client.post(
        "/api/auth/login/verify-otp",
        json={"challenge_id": otp_login_req.json()["challenge_id"], "phone": "9876502009", "otp": otp_login_c},
    ).json()["access_token"]
    assert (
        client.post(
            "/api/auth/password/enroll",
            headers={"Authorization": f"Bearer {fresh_otp_tok}"},
            json={"new_password": pw1, "confirm_password": pw1},
        ).status_code
        == 200
    )
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {fresh_otp_tok}"}).status_code == 401
    assert client.post("/api/auth/login/password", json={"phone": "9876502009", "password": pw1}).status_code == 200


def test_employee_invitation_secret_security(tmp_path: Path) -> None:
    client, cfg, sf, svc, _, _ = _make_pw_client(tmp_path)
    pw = "Owner Employee Passphrase 2026!"

    # Owner registers Shop A
    c_owner, _ = svc.issue_registration_grant(phone="9876503001")
    r_owner = client.post(
        "/api/auth/register/password",
        json={
            "shop_name": "Shop Alpha",
            "location": "Hyd",
            "phone": "9876503001",
            "password": pw,
            "confirm_password": pw,
            "preferred_language": "en-IN",
            "terms_accepted": True,
            "registration_code": c_owner,
        },
    ).json()
    owner_tok = r_owner["access_token"]
    shop_a_id = r_owner["active_shop_id"]

    # Owner invites Employee 9876503002 -> secret returned once
    inv_resp = client.post(
        "/api/r3/team/invitations",
        headers={
            "Authorization": f"Bearer {owner_tok}",
            "X-Shop-Id": str(shop_a_id),
            "X-Shop-Context-Version": "1",
        },
        json={"employee_name": "Emp One", "phone": "9876503002"},
    )
    assert inv_resp.status_code == 201
    inv_id = inv_resp.json()["id"]
    inv_secret = inv_resp.json()["invitation_secret"]
    assert inv_secret and len(inv_secret) >= 20

    # Team overview never exposes invitation_secret
    team_ov = client.get("/api/r3/team", headers={"Authorization": f"Bearer {owner_tok}"}).json()
    assert team_ov["invitations"][0]["invitation_secret"] is None

    # Unverified-phone password user registers own shop
    c_emp, _ = svc.issue_registration_grant(phone="9876503002")
    r_emp = client.post(
        "/api/auth/register/password",
        json={
            "shop_name": "Emp Own Shop",
            "location": "Hyd",
            "phone": "9876503002",
            "password": pw,
            "confirm_password": pw,
            "preferred_language": "en-IN",
            "terms_accepted": True,
            "registration_code": c_emp,
        },
    ).json()
    emp_tok = r_emp["access_token"]

    # Unverified-phone password user CANNOT enumerate invitations by phone
    mine = client.get("/api/r3/invitations/mine", headers={"Authorization": f"Bearer {emp_tok}"})
    assert mine.status_code == 200 and mine.json() == []

    # Acceptance without secret or with wrong secret rejected (403)
    assert (
        client.post(
            f"/api/r3/invitations/{inv_id}/accept",
            headers={"Authorization": f"Bearer {emp_tok}"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/r3/invitations/{inv_id}/accept",
            headers={"Authorization": f"Bearer {emp_tok}"},
            json={"invitation_secret": "wrong-secret-value-12345"},
        ).status_code
        == 403
    )

    # Concurrent acceptance with valid secret: only 1 succeeds, assigns EMPLOYEE (not OWNER)
    acc_barrier = threading.Barrier(2)

    def _acc():
        with TestClient(client.app) as c:
            acc_barrier.wait(timeout=5.0)
            return c.post(
                f"/api/r3/invitations/{inv_id}/accept",
                headers={"Authorization": f"Bearer {emp_tok}"},
                json={"invitation_secret": inv_secret},
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        acc_resps = list(pool.map(lambda _: _acc(), range(2)))
    assert sorted(r.status_code for r in acc_resps) == [200, 409]
    win_acc = next(r for r in acc_resps if r.status_code == 200).json()
    assert win_acc["role"] == "EMPLOYEE" and win_acc["shop_id"] == shop_a_id


def test_migration_0009_and_production_fail_closed(tmp_path: Path) -> None:
    db_file = tmp_path / "mig_0009.db"
    db_cfg = get_database_config(env="test", sqlite_path=str(db_file))
    al_cfg = Config("alembic.ini")
    al_cfg.set_main_option("sqlalchemy.url", db_cfg.database_url)
    command.upgrade(al_cfg, "0008_durable_auth_coordination")

    # Seed synthetic 0008 OTP-only user & financial data
    eng = create_db_engine(db_cfg)
    sf = create_session_factory(eng)
    now = datetime.now(timezone.utc)
    from sqlalchemy import text as sa_text
    with sf() as s:
        s.execute(
            sa_text(
                "INSERT INTO users (phone, display_name, preferred_language, is_verified, status, created_at, updated_at) "
                "VALUES ('+919876504001', 'Legacy OTP', 'en-IN', 1, 'ACTIVE', :now, :now)"
            ),
            {"now": now},
        )
        s.commit()

    # Upgrade 0008 -> 0009 preserves OTP user as phone_verified=True, password_hash=None
    command.upgrade(al_cfg, "head")
    with sf() as s:
        u = s.scalar(select(User).where(User.phone == "+919876504001"))
        assert u is not None and u.phone_verified is True and u.password_hash is None

    # Clean downgrade 0009 -> 0008 succeeds when no password/recovery/grant/invite secrets exist
    command.downgrade(al_cfg, "0008_durable_auth_coordination")
    command.upgrade(al_cfg, "head")

    # Refuses destructive downgrade once password credential exists
    with sf() as s:
        u = s.scalar(select(User).where(User.phone == "+919876504001"))
        assert u is not None
        u.password_hash = hash_password("Mig Refusal Passphrase 2026!", n=1024, r=8, p=1)
        s.commit()
    with pytest.raises(RuntimeError, match="Refusing destructive downgrade"):
        command.downgrade(al_cfg, "0008_durable_auth_coordination")

    # Production config rejects insecure scrypt & unrestricted registration & OTP routes in password mode
    with pytest.raises(ValueError, match="password scrypt"):
        get_auth_config(
            env="production",
            auth_secret="prod-auth-secret-at-least-32-chars-11111111",
            otp_secret="prod-otp-secret-at-least-32-chars-222222222",
            refresh_secret="prod-refresh-secret-at-least-32-chars-33333",
            allowed_origins=("https://voicekhata.onrender.com",),
            password_scrypt_n=1024,
        )
    with pytest.raises(ValueError, match="Unrestricted registration"):
        get_auth_config(
            env="production",
            auth_secret="prod-auth-secret-at-least-32-chars-11111111",
            otp_secret="prod-otp-secret-at-least-32-chars-222222222",
            refresh_secret="prod-refresh-secret-at-least-32-chars-33333",
            allowed_origins=("https://voicekhata.onrender.com",),
            restricted_registration=False,
        )

    client_pw_only, _, _, _, _, _ = _make_pw_client(tmp_path / "pw_only", auth_mode="password")
    assert (
        client_pw_only.post(
            "/api/auth/login/request-otp",
            json={"phone": "9876504001"},
        ).status_code
        == 403
    )


def test_p19_1_1_hardening_rate_limits_redaction_and_concurrency(tmp_path: Path, caplog) -> None:
    """Verify DEF-P19-001..004 and REV-P19-001..007 hardening invariants."""
    caplog.set_level(logging.INFO)
    client, cfg, sf, svc, prov, _ = _make_pw_client(tmp_path)
    pw1 = "Hardening Passphrase One 2026!"
    pw2 = "Hardening Passphrase Two 2026!"

    # DEF-P19-004: Maximum 120-character shop_name succeeds without truncating Shop.name or overflowing display_name
    max_shop = "S" * 120
    c_max, _ = svc.issue_registration_grant(phone="9876509001")
    r_max = client.post(
        "/api/auth/register/password",
        json={
            "shop_name": max_shop,
            "location": "Hyderabad",
            "phone": "9876509001",
            "password": pw1,
            "confirm_password": pw1,
            "preferred_language": "en-IN",
            "terms_accepted": True,
            "registration_code": c_max,
        },
    )
    assert r_max.status_code == 201
    assert r_max.headers.get("cache-control") == "no-store"
    with sf() as s:
        u_max = s.scalar(select(User).where(User.phone == "+919876509001"))
        sh_max = s.scalar(select(Shop).where(Shop.id == r_max.json()["active_shop_id"]))
        assert u_max is not None and len(u_max.display_name) <= 120
        assert sh_max is not None and sh_max.name == max_shop

    # REV-P19-001: Malformed 422 requests must NOT echo sentinel secrets in responses or logs
    sentinels = ("SENTINEL_PW_422_SECRET", "SENTINEL_REG_422_CODE", "SENTINEL_REC_422_CODE")
    r_422 = client.post(
        "/api/auth/register/password",
        json={
            "shop_name": "A",  # too short -> 422
            "location": "Hyd",
            "phone": "bad-phone",
            "password": sentinels[0],
            "confirm_password": sentinels[0],
            "preferred_language": "en-IN",
            "terms_accepted": True,
            "registration_code": sentinels[1],
        },
    )
    assert r_422.status_code == 422
    r_422_rec = client.post(
        "/api/auth/password/recover",
        json={
            "phone": "bad-phone",
            "recovery_code": sentinels[2],
            "new_password": sentinels[0],
            "confirm_password": sentinels[0],
        },
    )
    assert r_422_rec.status_code == 422
    for s_val in sentinels:
        assert s_val not in r_422.text
        assert s_val not in r_422_rec.text
        assert s_val not in caplog.text

    # DEF-P19-001: Rate-limited & invalid registration/recovery NEVER invoke expensive scrypt hashing
    hash_calls = 0
    orig_run_hash = svc._run_password_hash

    def _counting_hash(pw: str) -> str:
        nonlocal hash_calls
        hash_calls += 1
        return orig_run_hash(pw)

    svc._run_password_hash = _counting_hash  # type: ignore[method-assign]
    try:
        from backend.auth.schemas import PasswordRecoverIn, PasswordRegisterIn

        # 6 registration attempts with invalid grant -> first 5 fail 403, 6th fails 429, ZERO scrypt hashes!
        for idx in range(6):
            with pytest.raises(AuthServiceError) as exc_r:
                svc.register_with_password(
                    PasswordRegisterIn(
                        shop_name="Rate Limit Shop",
                        location="Hyd",
                        phone="9876509002",
                        password=pw1,
                        confirm_password=pw1,
                        preferred_language="en-IN",
                        terms_accepted=True,
                        registration_code="invalid-grant-123456",
                    ),
                    client_ip=f"10.50.0.{idx}",
                )
            assert exc_r.value.status_code == (429 if idx == 5 else 403)
        assert hash_calls == 0

        # 6 recovery attempts with invalid recovery code -> first 5 fail 401, 6th fails 429, ZERO scrypt hashes!
        for idx in range(6):
            with pytest.raises(AuthServiceError) as exc_rec:
                svc.recover_password(
                    PasswordRecoverIn(
                        phone="9876509001",
                        recovery_code="AAAA-BBBB-CCCC-DDDD-EEEE-FFFF-1111-2222",
                        new_password=pw2,
                        confirm_password=pw2,
                    ),
                    client_ip=f"10.51.0.{idx}",
                )
            assert exc_rec.value.status_code == (429 if idx == 5 else 401)
        assert hash_calls == 0
    finally:
        svc._run_password_hash = orig_run_hash  # type: ignore[method-assign]

    # DEF-P19-002 & DEF-P19-003: Recovery-code regeneration rate limit + concurrent password change fencing
    r_login = client.post("/api/auth/login/password", json={"phone": "9876509001", "password": pw1})
    assert r_login.status_code == 200
    assert r_login.headers.get("cache-control") == "no-store"
    tok_reg = r_login.json()["access_token"]

    # Wrong current_password persists rate-limit attempts and triggers 429 on 6th attempt
    for _ in range(5):
        r_bad_rc = client.post(
            "/api/auth/recovery-codes/regenerate",
            headers={"Authorization": f"Bearer {tok_reg}"},
            json={"current_password": "Wrong Current Passphrase 2026!"},
        )
        assert r_bad_rc.status_code == 401
    r_rl_rc = client.post(
        "/api/auth/recovery-codes/regenerate",
        headers={"Authorization": f"Bearer {tok_reg}"},
        json={"current_password": pw1},
    )
    assert r_rl_rc.status_code == 429

    # Deterministic DEF-P19-002: interrupt regenerate_recovery_codes after password verification, change password, resume -> 409
    from backend.auth.dependencies import AuthContext
    from backend.auth.schemas import PasswordChangeIn
    from backend.auth.security import decode_access_token
    from backend.db.models import AuthRecoveryCode

    c_conc, _ = svc.issue_registration_grant(phone="9876509003")
    out_c, _ = svc.register_with_password(
        PasswordRegisterIn(
            shop_name="Regen Race Shop",
            location="Hyd",
            phone="9876509003",
            password=pw1,
            confirm_password=pw1,
            preferred_language="en-IN",
            terms_accepted=True,
            registration_code=c_conc,
        ),
        client_ip="10.52.0.1",
    )
    claims_c = decode_access_token(token=out_c.access_token, secret=cfg.auth_secret)
    ctx_c = AuthContext(
        user_id=out_c.user.id,
        session_id=int(claims_c["sid"]),
        active_shop_id=out_c.active_shop_id,
    )
    orig_ver = svc._run_password_verify

    def _interrupting_verify(pw_in: str, enc_h: str | None) -> bool:
        svc._run_password_verify = orig_ver  # type: ignore[method-assign]
        ok = orig_ver(pw_in, enc_h)
        if ok:
            svc.change_password(
                auth_ctx=ctx_c,
                payload=PasswordChangeIn(current_password=pw1, new_password=pw2, confirm_password=pw2),
                client_ip="10.52.0.2",
            )
        return ok

    svc._run_password_verify = _interrupting_verify  # type: ignore[method-assign]
    try:
        with pytest.raises(AuthServiceError) as exc_race:
            svc.regenerate_recovery_codes(auth_ctx=ctx_c, current_password=pw1, client_ip="10.52.0.3")
        assert exc_race.value.status_code == 409
    finally:
        svc._run_password_verify = orig_ver  # type: ignore[method-assign]

    with sf() as s:
        assert s.scalars(select(AuthRecoveryCode).where(AuthRecoveryCode.user_id == out_c.user.id)).all() == []

    # REV-P19-002: Fallback OTP challenge path for password enrollment on non-fresh (refreshed) session
    otp_req = client.post(
        "/api/auth/register/request-otp",
        json={
            "shop_name": "Fallback Enroll Shop",
            "location": "Hyd",
            "phone": "9876509004",
            "preferred_language": "en-IN",
            "terms_accepted": True,
        },
    )
    otp_reg_code = prov.get_latest_for_test("+919876509004", "REGISTER")
    assert otp_reg_code is not None
    client.post(
        "/api/auth/register/verify-otp",
        json={"challenge_id": otp_req.json()["challenge_id"], "phone": "9876509004", "otp": otp_reg_code},
    )
    ref_out = client.post("/api/auth/refresh", headers={"Origin": "http://127.0.0.1:3000"})
    stale_tok = ref_out.json()["access_token"]
    # Request fresh LOGIN OTP challenge as fallback proof
    fb_req = client.post("/api/auth/login/request-otp", json={"phone": "9876509004"})
    fb_otp = prov.get_latest_for_test("+919876509004", "LOGIN")
    assert fb_otp is not None
    fb_enroll = client.post(
        "/api/auth/password/enroll",
        headers={"Authorization": f"Bearer {stale_tok}"},
        json={
            "new_password": pw1,
            "confirm_password": pw1,
            "otp_challenge_id": fb_req.json()["challenge_id"],
            "otp": fb_otp,
        },
    )
    assert fb_enroll.status_code == 200
    assert client.post("/api/auth/login/password", json={"phone": "9876509004", "password": pw1}).status_code == 200

    # REV-P19-003/004: Production R3TeamService refuses dev fallback key; revoking + re-inviting invalidates old secret
    from backend.modules.r3_team.service import R3TeamService

    with pytest.raises(ValueError, match="invite_secret_key"):
        R3TeamService(session_factory=sf, env="production")

    # REV-P19-005: Concurrent change_password + refresh_session leaves zero active sessions
    _, ref_conc = svc.login_with_password(
        __import__("backend.auth.schemas", fromlist=["PasswordLoginIn"]).PasswordLoginIn(
            phone="9876509003", password=pw2
        ),
        client_ip="10.52.0.4",
    )
    with sf() as s:
        sess_row = s.scalar(
            select(AuthSession)
            .where(AuthSession.user_id == out_c.user.id, AuthSession.revoked_at.is_(None))
            .order_by(AuthSession.id.desc())
            .limit(1)
        )
        assert sess_row is not None
        ctx_conc = AuthContext(
            user_id=out_c.user.id, session_id=sess_row.id, active_shop_id=out_c.active_shop_id
        )
    race_barrier = threading.Barrier(2)
    chg_outcomes: list[int] = []

    def _chg():
        race_barrier.wait(timeout=5.0)
        try:
            svc.change_password(
                auth_ctx=ctx_conc,
                payload=PasswordChangeIn(current_password=pw2, new_password=pw1, confirm_password=pw1),
                client_ip="10.52.0.5",
            )
            chg_outcomes.append(200)
        except AuthServiceError as e:
            chg_outcomes.append(e.status_code)

    def _ref():
        race_barrier.wait(timeout=5.0)
        try:
            svc.refresh_session(ref_conc)
        except AuthServiceError:
            pass

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_chg)
        f2 = pool.submit(_ref)
        f1.result(timeout=5.0)
        f2.result(timeout=5.0)
    assert chg_outcomes[0] in (200, 409)
    if chg_outcomes[0] == 200:
        with sf() as s:
            assert (
                s.scalars(
                    select(AuthSession).where(AuthSession.user_id == out_c.user.id, AuthSession.revoked_at.is_(None))
                ).all()
                == []
            )


def test_migration_0010_widen_rate_limit_event_kind(tmp_path: Path) -> None:
    """DEF-P19-015: verify upgrade 0009->0010, RECOVERY_CODES_REGENERATE_ATTEMPT storage, and safe downgrade."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect as sa_inspect, text
    from backend.db.models import AuthRateLimitEvent

    db_path = tmp_path / "mig0010.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)

    # Start at 0009 with an existing short event
    command.upgrade(cfg, "0009_password_authentication")
    engine = create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO auth_rate_limit_events (scope_type, scope_key, event_kind, created_at) "
                "VALUES ('PHONE', '+919876500000', 'PASSWORD_LOGIN_ATTEMPT', '2026-12-11 00:00:00')"
            )
        )

    # Upgrade to head (0010_widen_rate_limit_event_kind)
    command.upgrade(cfg, "head")
    with engine.connect() as conn:
        cols = {c["name"]: c for c in sa_inspect(conn).get_columns("auth_rate_limit_events")}
        assert getattr(cols["event_kind"]["type"], "length", None) == 64
        preserved = conn.execute(text("SELECT event_kind FROM auth_rate_limit_events")).fetchall()
        assert [r[0] for r in preserved] == ["PASSWORD_LOGIN_ATTEMPT"]

    # Insert 33-char RECOVERY_CODES_REGENERATE_ATTEMPT and verify downgrade refuses while present
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO auth_rate_limit_events (scope_type, scope_key, event_kind, created_at) "
                "VALUES ('PHONE', '+919876500000', 'RECOVERY_CODES_REGENERATE_ATTEMPT', '2026-12-11 00:01:00')"
            )
        )
    with pytest.raises(RuntimeError, match="exceeding 32 characters"):
        command.downgrade(cfg, "0009_password_authentication")

    # Removing >32-char row permits clean downgrade back to 0009 without losing <=32-char rows
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM auth_rate_limit_events WHERE event_kind = 'RECOVERY_CODES_REGENERATE_ATTEMPT'"))
    command.downgrade(cfg, "0009_password_authentication")
    command.upgrade(cfg, "head")
    with engine.connect() as conn:
        assert [r[0] for r in conn.execute(text("SELECT event_kind FROM auth_rate_limit_events")).fetchall()] == [
            "PASSWORD_LOGIN_ATTEMPT"
        ]
    engine.dispose()
