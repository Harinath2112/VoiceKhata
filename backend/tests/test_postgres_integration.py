"""Live PostgreSQL integration & concurrency test suite for VoiceKhata Round 3.

Executed when `VOICEKHATA_RUN_PG_TESTS=1` and `DATABASE_URL` points to PostgreSQL.
Never silently falls back to SQLite.
"""

from __future__ import annotations

import csv
import io
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

from backend.auth.config import get_auth_config
from backend.auth.otp_provider import SimulatedDevOtpProvider
from backend.database import Database as LegacyDatabase
from backend.db.config import get_database_config
from backend.db.legacy_migration import migrate_legacy_database
from backend.db.models import (
    AuthSession,
    Customer,
    LedgerTransaction,
    OtpChallenge,
    Shop,
    ShopMembership,
    User,
)
from backend.db.session import create_db_engine, create_session_factory, session_scope
from backend.main import create_app

RUN_PG = os.getenv("VOICEKHATA_RUN_PG_TESTS", "0") == "1"
pytestmark = [
    pytest.mark.postgres,
    pytest.mark.skipif(not RUN_PG, reason="Set VOICEKHATA_RUN_PG_TESTS=1 with PostgreSQL DATABASE_URL"),
]


def _pg_config():
    cfg = get_database_config(env="test", database_url=os.getenv("DATABASE_URL", ""))
    assert cfg.is_postgresql, "PostgreSQL integration tests require a PostgreSQL DATABASE_URL."
    assert not cfg.is_sqlite
    return cfg


def test_postgres_connection_dialect_and_alembic_cycle():
    import psycopg  # noqa: F401

    cfg = _pg_config()
    engine = create_db_engine(cfg)
    assert engine.dialect.name == "postgresql"

    with engine.connect() as conn:
        ver = conn.execute(text("SELECT version()")).scalar_one()
        assert "PostgreSQL" in ver

    acfg = Config("alembic.ini")
    acfg.set_main_option("sqlalchemy.url", cfg.database_url)
    command.downgrade(acfg, "base")
    command.upgrade(acfg, "head")
    command.upgrade(acfg, "head")  # idempotent repeat

    tables = set(inspect(engine).get_table_names())
    assert {
        "users",
        "otp_challenges",
        "auth_sessions",
        "shops",
        "shop_memberships",
        "customers",
        "customer_consents",
        "transactions",
        "reminder_jobs",
        "reminder_delivery_logs",
        "audit_events",
        "employee_invitations",
    }.issubset(tables)


def test_postgres_constraints_composite_fks_and_rollback():
    cfg = _pg_config()
    engine = create_db_engine(cfg)
    factory = create_session_factory(engine)

    with session_scope(factory) as s:
        s1 = Shop(name="PG Shop 1")
        s2 = Shop(name="PG Shop 2")
        s.add_all([s1, s2])
        s.flush()
        c1 = Customer(shop_id=s1.id, name="Cust A", normalized_name="cust a")
        c2 = Customer(shop_id=s2.id, name="Cust B", normalized_name="cust b")
        s.add_all([c1, c2])
        s.flush()
        s1_id, c1_id, c2_id = s1.id, c1.id, c2.id

    # Cross-shop customer FK rejected by PostgreSQL
    with pytest.raises(IntegrityError):
        with session_scope(factory) as s:
            s.add(
                LedgerTransaction(
                    shop_id=s1_id,
                    customer_id=c2_id,
                    client_tx_id="pg-cross-1",
                    tx_type="CREDIT",
                    amount_paise=1000,
                    source="manual",
                )
            )

    # Transaction rollback: flush to DB, confirm written in-tx, then fail and verify absent
    with pytest.raises(RuntimeError):
        with session_scope(factory) as s:
            s.add(
                LedgerTransaction(
                    shop_id=s1_id,
                    customer_id=c1_id,
                    client_tx_id="pg-rollback-1",
                    tx_type="CREDIT",
                    amount_paise=1000,
                    source="manual",
                )
            )
            s.flush()
            in_tx_id = s.scalar(
                select(LedgerTransaction.id).where(LedgerTransaction.client_tx_id == "pg-rollback-1")
            )
            assert in_tx_id is not None
            raise RuntimeError("force rollback")

    with session_scope(factory) as s:
        assert s.scalar(select(LedgerTransaction).where(LedgerTransaction.client_tx_id == "pg-rollback-1")) is None


def test_postgres_auth_concurrency_replay_and_legacy_migration(tmp_path: Path):
    cfg = _pg_config()
    engine = create_db_engine(cfg)
    factory = create_session_factory(engine)
    auth_cfg = get_auth_config(
        env="test",
        auth_secret="pg-test-auth-secret-with-at-least-32-chars-1234",
        otp_secret="pg-test-otp-secret-with-at-least-32-chars-5678",
        refresh_secret="pg-test-refresh-secret-with-at-least-32-chars-9",
        allow_simulated_otp=True,
        legacy_routes_enabled=False,
    )
    provider = SimulatedDevOtpProvider(expose_preview=False)
    app = create_app(seed_demo=False, auth_config=auth_cfg, otp_provider=provider)
    client = TestClient(app)

    req = client.post(
        "/api/auth/register/request-otp",
        json={
            "shop_name": "PG Kirana",
            "location": "Hyderabad",
            "phone": "9849012345",
            "preferred_language": "te-IN",
            "terms_accepted": True,
        },
    )
    assert req.status_code == 200
    cid = req.json()["challenge_id"]
    otp = provider.get_latest_for_test("+919849012345", "REGISTER")
    assert otp is not None

    # Concurrent OTP registration on PostgreSQL
    def _verify():
        with TestClient(app) as c:
            return c.post(
                "/api/auth/register/verify-otp",
                json={"challenge_id": cid, "phone": "+919849012345", "otp": otp},
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        resps = list(pool.map(lambda _: _verify(), range(2)))

    assert sorted(r.status_code for r in resps) == [201, 400]
    winner = next(r for r in resps if r.status_code == 201)
    old_refresh = winner.cookies.get(auth_cfg.refresh_cookie_name)
    assert old_refresh is not None
    shop_id = winner.json()["active_shop_id"]

    # Concurrent refresh on PostgreSQL
    import threading

    ref_barrier = threading.Barrier(2)

    def _refresh(c_inst: TestClient):
        c_inst.cookies.set(auth_cfg.refresh_cookie_name, old_refresh)
        ref_barrier.wait(timeout=5)
        return c_inst.post(
            "/api/auth/refresh",
            headers={"Origin": "http://127.0.0.1:3000"},
        )

    with TestClient(app) as rc1, TestClient(app) as rc2:
        with ThreadPoolExecutor(max_workers=2) as pool:
            ref_resps = list(pool.map(_refresh, [rc1, rc2]))

    assert sorted(r.status_code for r in ref_resps) in ([200, 401], [200, 409])
    winner_ref = next(r for r in ref_resps if r.status_code == 200)
    winner_access = winner_ref.json()["access_token"]
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {winner_access}"}).status_code == 200

    # Replay detection on PostgreSQL revokes the family
    with TestClient(app) as replay_client:
        replay_client.cookies.set(auth_cfg.refresh_cookie_name, old_refresh)
        replay = replay_client.post(
            "/api/auth/refresh",
            headers={"Origin": "http://127.0.0.1:3000"},
        )
    assert replay.status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {winner_access}"}).status_code == 401

    # Legacy SQLite -> PostgreSQL migration & reconciliation
    legacy_path = tmp_path / "pg_legacy.db"
    ldb = LegacyDatabase(str(legacy_path))
    ldb.init_schema()
    ldb.seed_demo_data_if_empty()
    summary = migrate_legacy_database(
        source_db_path=legacy_path,
        session_factory=factory,
        target_shop_id=shop_id,
    )
    assert summary.reconciled is True
    assert summary.imported_customers == 5
    assert summary.imported_transactions == 8

    # Durable 0008 auth coordination on PostgreSQL: cooldown persistence, independent phone/IP quota, & multi-worker refresh
    from datetime import timedelta
    from sqlalchemy import func
    from backend.auth.schemas import LoginRequestOtpIn
    from backend.auth.security import compute_token_digest
    from backend.auth.service import AuthService, AuthServiceError
    from backend.db.models import AuthRateLimitEvent, AuthRefreshInflight, AuthSession, OtpChallenge, utc_now

    # Initial registration OTP (1 event) is preserved in the DB; advance controlled clock beyond its 900s quota window
    pg_window_start = utc_now() + timedelta(seconds=905)
    pg_clock = [pg_window_start]
    with session_scope(factory) as s:
        prior_reg_cnt = s.scalar(
            select(func.count(AuthRateLimitEvent.id)).where(
                AuthRateLimitEvent.scope_type == "PHONE",
                AuthRateLimitEvent.scope_key == "+919849012345",
                AuthRateLimitEvent.event_kind == "OTP_ISSUED",
            )
        )
        assert prior_reg_cnt == 1
        win_init_cnt = s.scalar(
            select(func.count(AuthRateLimitEvent.id)).where(
                AuthRateLimitEvent.scope_type == "PHONE",
                AuthRateLimitEvent.scope_key == "+919849012345",
                AuthRateLimitEvent.event_kind == "OTP_ISSUED",
                AuthRateLimitEvent.created_at >= pg_window_start - timedelta(seconds=auth_cfg.otp_rate_limit_window_seconds),
            )
        )
        assert win_init_cnt == 0

    pg_w1 = AuthService(config=auth_cfg, session_factory=factory, otp_provider=provider, now_fn=lambda: pg_clock[0])
    pg_w2 = AuthService(config=auth_cfg, session_factory=factory, otp_provider=provider, now_fn=lambda: pg_clock[0])
    login_req_pg = LoginRequestOtpIn(phone="9849012345")
    assert pg_w1.request_login_otp(login_req_pg, client_ip="10.10.0.1").challenge_id > 0
    pg_clock[0] += timedelta(seconds=5)
    with pytest.raises(AuthServiceError) as pg_cd_exc:
        pg_w2.request_login_otp(login_req_pg, client_ip="10.10.0.2")
    assert pg_cd_exc.value.status_code == 429
    with session_scope(factory) as s:
        cd_cnt = s.scalar(
            select(func.count(AuthRateLimitEvent.id)).where(
                AuthRateLimitEvent.scope_type == "PHONE",
                AuthRateLimitEvent.scope_key == "+919849012345",
                AuthRateLimitEvent.event_kind == "OTP_COOLDOWN_REJECTED",
            )
        )
        assert cd_cnt == 1
        s.add(
            AuthRefreshInflight(
                token_digest="pg-stale-digest",
                worker_id="dead-pg-worker",
                expires_at=pg_clock[0] - timedelta(seconds=60),
            )
        )
        s.commit()

    # Concurrent multi-worker OTP quota on PostgreSQL across different IPs for same phone + shared IP across diff phones
    pg_barrier_cd = threading.Barrier(4)

    def _pg_conc_cd(idx: int) -> int:
        w = AuthService(config=auth_cfg, session_factory=factory, otp_provider=provider, now_fn=lambda: pg_clock[0])
        pg_barrier_cd.wait(timeout=5.0)
        try:
            w.request_login_otp(login_req_pg, client_ip=f"10.10.2.{idx}")
            return 200
        except AuthServiceError as e:
            return e.status_code

    pg_clock[0] += timedelta(seconds=61)
    with ThreadPoolExecutor(max_workers=4) as pool:
        cd_codes = list(pool.map(_pg_conc_cd, range(4)))
    assert cd_codes.count(200) == 1 and cd_codes.count(429) == 3

    with session_scope(factory) as s:
        mid_issued = s.scalar(
            select(func.count(AuthRateLimitEvent.id)).where(
                AuthRateLimitEvent.scope_type == "PHONE",
                AuthRateLimitEvent.scope_key == "+919849012345",
                AuthRateLimitEvent.event_kind == "OTP_ISSUED",
                AuthRateLimitEvent.created_at >= pg_window_start,
            )
        )
        mid_cd = s.scalar(
            select(func.count(AuthRateLimitEvent.id)).where(
                AuthRateLimitEvent.scope_type == "PHONE",
                AuthRateLimitEvent.scope_key == "+919849012345",
                AuthRateLimitEvent.event_kind == "OTP_COOLDOWN_REJECTED",
                AuthRateLimitEvent.created_at >= pg_window_start,
            )
        )
        # Cooldown rejections (4 total) do not consume the 5-per-900s issuance quota (only 2 issued so far)
        assert mid_issued == 2 and mid_cd == 4

    for step_i in range(3):
        pg_clock[0] += timedelta(seconds=61)
        assert pg_w1.request_login_otp(login_req_pg, client_ip=f"10.10.1.{step_i}").challenge_id > 0
    with session_scope(factory) as s:
        win_issued = s.scalar(
            select(func.count(AuthRateLimitEvent.id)).where(
                AuthRateLimitEvent.scope_type == "PHONE",
                AuthRateLimitEvent.scope_key == "+919849012345",
                AuthRateLimitEvent.event_kind == "OTP_ISSUED",
                AuthRateLimitEvent.created_at >= pg_window_start,
            )
        )
        login_chal_cnt = s.scalar(
            select(func.count(OtpChallenge.id)).where(
                OtpChallenge.phone == "+919849012345",
                OtpChallenge.purpose == "LOGIN",
            )
        )
        assert win_issued == 5 and login_chal_cnt == 5

    pg_clock[0] += timedelta(seconds=61)
    with pytest.raises(AuthServiceError) as pg_q_exc:
        pg_w2.request_login_otp(login_req_pg, client_ip="10.10.1.99")
    assert pg_q_exc.value.status_code == 429

    # Shared IP across different phones at 15-OTP IP boundary on PostgreSQL
    from backend.auth.schemas import RegisterRequestOtpIn
    pg_ip_barrier = threading.Barrier(17)

    def _pg_ip_conc(idx: int) -> int:
        w = AuthService(config=auth_cfg, session_factory=factory, otp_provider=provider, now_fn=lambda: pg_clock[0])
        pg_ip_barrier.wait(timeout=5.0)
        try:
            w.request_registration_otp(
                RegisterRequestOtpIn(
                    owner_name="PGC",
                    phone=f"9849099{idx:03d}",
                    shop_name="PG Conc",
                    location="Hyd",
                    preferred_language="en-IN",
                    terms_accepted=True,
                ),
                client_ip="10.20.0.1",
            )
            return 200
        except AuthServiceError as e:
            return e.status_code

    with ThreadPoolExecutor(max_workers=17) as pool:
        pg_ip_codes = list(pool.map(_pg_ip_conc, range(17)))
    assert pg_ip_codes.count(200) == 15 and pg_ip_codes.count(429) == 2
    with session_scope(factory) as s:
        ip_issued_cnt = s.scalar(
            select(func.count(AuthRateLimitEvent.id)).where(
                AuthRateLimitEvent.scope_type == "IP",
                AuthRateLimitEvent.scope_key == "10.20.0.1",
                AuthRateLimitEvent.event_kind == "OTP_ISSUED",
            )
        )
        assert ip_issued_cnt == 15

    # PostgreSQL slow-worker refresh lease fencing, missing-lease rejection, & concurrent logout/refresh safety
    from backend.auth.schemas import RegisterVerifyOtpIn as PgRegVerifyOtpIn
    pg_lease_req = pg_w1.request_registration_otp(
        RegisterRequestOtpIn(
            owner_name="PG Lease",
            phone="9849088001",
            shop_name="PG Lease Shop",
            location="Hyd",
            preferred_language="en-IN",
            terms_accepted=True,
        ),
        client_ip="10.20.0.2",
    )
    pg_lease_otp = provider.get_latest_for_test("+919849088001", "REGISTER")
    assert pg_lease_otp is not None
    pg_lease_out, pg_lease_ref = pg_w1.verify_registration_otp(
        PgRegVerifyOtpIn(challenge_id=pg_lease_req.challenge_id, phone="9849088001", otp=pg_lease_otp)
    )
    orig_pg_acq = pg_w1._acquire_refresh_inflight

    def _pg_slow_acq(d: str, n: datetime) -> str:
        lo = orig_pg_acq(d, n)
        pg_clock[0] += timedelta(seconds=20)
        out_t, ref_t = pg_w2.refresh_session(pg_lease_ref)
        assert out_t.access_token
        _pg_slow_acq.ref_t = ref_t  # type: ignore[attr-defined]
        return lo

    pg_w1._acquire_refresh_inflight = _pg_slow_acq  # type: ignore[method-assign]
    try:
        with pytest.raises(AuthServiceError) as pg_stale_exc:
            pg_w1.refresh_session(pg_lease_ref)
        assert pg_stale_exc.value.status_code == 409
        assert pg_stale_exc.value.clear_cookie is False
    finally:
        pg_w1._acquire_refresh_inflight = orig_pg_acq  # type: ignore[method-assign]

    # Family remains active; missing lease fails closed with 409; logout while inflight lease exists succeeds cleanly
    pg_out2, pg_ref2 = pg_w2.refresh_session(_pg_slow_acq.ref_t)  # type: ignore[attr-defined]
    assert pg_out2.access_token

    def _pg_missing_acq(d: str, n: datetime) -> str:
        _ = orig_pg_acq(d, n)
        with factory() as s:
            row = s.get(AuthRefreshInflight, d)
            if row is not None:
                s.delete(row)
                s.commit()
        return "pg-missing:9999"

    pg_w1._acquire_refresh_inflight = _pg_missing_acq  # type: ignore[method-assign]
    try:
        with pytest.raises(AuthServiceError) as pg_miss_exc:
            pg_w1.refresh_session(pg_ref2)
        assert pg_miss_exc.value.status_code == 409
        assert pg_miss_exc.value.clear_cookie is False
    finally:
        pg_w1._acquire_refresh_inflight = orig_pg_acq  # type: ignore[method-assign]

    pg_dig2 = compute_token_digest(secret=auth_cfg.refresh_secret, token=pg_ref2)
    with factory() as s:
        s.add(
            AuthRefreshInflight(
                token_digest=pg_dig2,
                worker_id="pg-other:3333",
                expires_at=pg_clock[0] + timedelta(seconds=15),
            )
        )
        s.commit()
    pg_w1.logout(pg_ref2)
    with factory() as s:
        rem = s.scalars(
            select(AuthSession).where(
                AuthSession.user_id == pg_lease_out.user.id,
                AuthSession.revoked_at.is_(None),
            )
        ).all()
        assert len(rem) == 0

    # Concurrent logout + refresh on PostgreSQL: original logout invalidates family without logging out replacement token
    pg_conc_req = pg_w1.request_registration_otp(
        RegisterRequestOtpIn(
            owner_name="PG Conc Logout",
            phone="9849088002",
            shop_name="PG Conc Shop",
            location="Hyd",
            preferred_language="en-IN",
            terms_accepted=True,
        ),
        client_ip="10.20.0.3",
    )
    pg_conc_otp = provider.get_latest_for_test("+919849088002", "REGISTER")
    assert pg_conc_otp is not None
    pg_conc_out, pg_conc_ref = pg_w1.verify_registration_otp(
        PgRegVerifyOtpIn(challenge_id=pg_conc_req.challenge_id, phone="9849088002", otp=pg_conc_otp)
    )
    pg_lr_barrier = threading.Barrier(2)

    def _pg_do_logout() -> None:
        pg_lr_barrier.wait(timeout=5.0)
        pg_w2.logout(pg_conc_ref)

    def _pg_do_refresh() -> None:
        pg_lr_barrier.wait(timeout=5.0)
        try:
            pg_w1.refresh_session(pg_conc_ref)
        except AuthServiceError:
            pass

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_pg_do_logout)
        f2 = pool.submit(_pg_do_refresh)
        f1.result(timeout=5.0)
        f2.result(timeout=5.0)

    with factory() as s:
        rem_conc = s.scalars(
            select(AuthSession).where(
                AuthSession.user_id == pg_conc_out.user.id,
                AuthSession.revoked_at.is_(None),
            )
        ).all()
        assert len(rem_conc) == 0

    # Phase 19.1 PostgreSQL password registration grant, login rate-limit, recovery replay, & session invalidation
    from backend.auth.dependencies import AuthContext
    from backend.auth.schemas import PasswordLoginIn, PasswordRecoverIn, PasswordRegisterIn
    from backend.auth.security import decode_access_token
    from backend.db.models import AuthRegistrationGrant

    max_pg_shop = "P" * 120
    pg_grant_code, _ = pg_w1.issue_registration_grant(phone="9849077001", ttl_hours=24)
    pg_pw_barrier = threading.Barrier(2)

    def _pg_pw_reg(worker: AuthService) -> int:
        pg_pw_barrier.wait(timeout=5.0)
        try:
            worker.register_with_password(
                PasswordRegisterIn(
                    shop_name=max_pg_shop,
                    location="Hyderabad",
                    phone="9849077001",
                    password="PG Kirana Passphrase 2026!",
                    confirm_password="PG Kirana Passphrase 2026!",
                    preferred_language="en-IN",
                    terms_accepted=True,
                    registration_code=pg_grant_code,
                ),
                client_ip="10.30.0.1",
            )
            return 201
        except AuthServiceError as e:
            return e.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        pw_reg_codes = list(pool.map(_pg_pw_reg, [pg_w1, pg_w2]))
    assert sorted(pw_reg_codes) in ([201, 403], [201, 409])

    pg_pw_out, pg_pw_ref = pg_w1.login_with_password(
        PasswordLoginIn(phone="9849077001", password="PG Kirana Passphrase 2026!"),
        client_ip="10.30.0.2",
    )
    assert pg_pw_out.user.phone_verified is False and pg_pw_out.user.has_password is True
    assert len(pg_pw_out.shops) == 1 and pg_pw_out.shops[0].role == "OWNER"
    assert pg_pw_out.shops[0].name == max_pg_shop

    with factory() as s:
        pg_grant_row = s.scalar(
            select(AuthRegistrationGrant).where(AuthRegistrationGrant.bound_phone == "+919849077001")
        )
        assert pg_grant_row is not None and pg_grant_row.consumed_at is not None
        assert pg_grant_row.consumed_by_user_id == pg_pw_out.user.id

    pg_claims = decode_access_token(
        token=pg_pw_out.access_token,
        secret=auth_cfg.auth_secret,
        now_ts=int(pg_clock[0].timestamp()),
    )
    pg_auth_ctx = AuthContext(
        user_id=pg_pw_out.user.id,
        session_id=int(pg_claims["sid"]),
        active_shop_id=pg_pw_out.active_shop_id,
    )
    pg_rc_codes = pg_w1.regenerate_recovery_codes(
        auth_ctx=pg_auth_ctx,
        current_password="PG Kirana Passphrase 2026!",
        client_ip="10.30.0.2",
    )
    assert len(pg_rc_codes) == 10
    with factory() as s:
        rl_rows = s.scalars(
            select(AuthRateLimitEvent).where(
                AuthRateLimitEvent.event_kind == "RECOVERY_CODES_REGENERATE_ATTEMPT"
            )
        ).all()
        assert {(r.scope_type, r.scope_key) for r in rl_rows} >= {
            ("PHONE", "+919849077001"),
            ("IP", "10.30.0.2"),
        }
    pg_rc_barrier = threading.Barrier(2)

    def _pg_pw_rec(worker: AuthService) -> int:
        pg_rc_barrier.wait(timeout=5.0)
        try:
            worker.recover_password(
                PasswordRecoverIn(
                    phone="9849077001",
                    recovery_code=pg_rc_codes[0],
                    new_password="PG Recovered Passphrase 2026!",
                    confirm_password="PG Recovered Passphrase 2026!",
                ),
                client_ip="10.30.0.3",
            )
            return 200
        except AuthServiceError as e:
            return e.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        rec_codes_res = list(pool.map(_pg_pw_rec, [pg_w1, pg_w2]))
    assert sorted(rec_codes_res) == [200, 401]

    # Verify credential_version increment, old session invalidation, old password rejection, & new password login
    with factory() as s:
        pg_u = s.get(User, pg_pw_out.user.id)
        assert pg_u is not None and pg_u.credential_version == 2
        assert (
            s.scalars(
                select(AuthSession).where(AuthSession.user_id == pg_u.id, AuthSession.revoked_at.is_(None))
            ).all()
            == []
        )
    with pytest.raises(AuthServiceError) as pg_old_ref_exc:
        pg_w1.refresh_session(pg_pw_ref)
    assert pg_old_ref_exc.value.status_code == 401
    with pytest.raises(AuthServiceError) as pg_old_pw_exc:
        pg_w1.login_with_password(
            PasswordLoginIn(phone="9849077001", password="PG Kirana Passphrase 2026!"),
            client_ip="10.30.0.4",
        )
    assert pg_old_pw_exc.value.status_code == 401
    pg_new_out, _ = pg_w1.login_with_password(
        PasswordLoginIn(phone="9849077001", password="PG Recovered Passphrase 2026!"),
        client_ip="10.30.0.5",
    )
    assert pg_new_out.access_token

    # Phase 19.1.2 PostgreSQL employee password onboarding: atomic join, concurrent consumption, duplicate phone, & revocation race
    from backend.auth.schemas import PasswordJoinIn
    from backend.modules.r3_team.schemas import R3InviteCreateIn
    from backend.modules.r3_team.service import R3TeamService

    pg_team_svc = R3TeamService(session_factory=factory, invite_secret_key=auth_cfg.auth_secret, env="test")
    pg_owner_claims = decode_access_token(
        token=pg_new_out.access_token,
        secret=auth_cfg.auth_secret,
        now_ts=int(pg_clock[0].timestamp()),
    )
    from backend.auth.dependencies import ShopContext

    pg_shop_ctx = ShopContext(
        user_id=pg_new_out.user.id,
        session_id=int(pg_owner_claims["sid"]),
        shop_id=pg_new_out.shops[0].id,
        shop_name=pg_new_out.shops[0].name,
        shop_location="Hyderabad",
        default_language="en-IN",
        timezone="Asia/Kolkata",
        role="OWNER",
        shop_context_version=pg_new_out.shop_context_version,
    )
    pg_emp_inv = pg_team_svc.create_invitation(
        pg_shop_ctx, R3InviteCreateIn(employee_name="PG Emp One", phone="9849077002")
    )
    assert pg_emp_inv.invitation_secret is not None

    with factory() as s:
        shops_before = len(s.scalars(select(Shop)).all())

    pg_emp_barrier = threading.Barrier(2)

    def _pg_emp_join(worker: AuthService) -> int:
        pg_emp_barrier.wait(timeout=5.0)
        try:
            worker.join_with_password(
                PasswordJoinIn(
                    phone="9849077002",
                    password="PG Employee Passphrase 2026!",
                    confirm_password="PG Employee Passphrase 2026!",
                    preferred_language="en-IN",
                    invitation_id=pg_emp_inv.id,
                    invitation_secret=pg_emp_inv.invitation_secret or "",
                    terms_accepted=True,
                ),
                client_ip="10.30.0.6",
            )
            return 201
        except AuthServiceError as e:
            return e.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        emp_join_codes = list(pool.map(_pg_emp_join, [pg_w1, pg_w2]))
    assert sorted(emp_join_codes) in ([201, 403], [201, 409])

    with factory() as s:
        assert len(s.scalars(select(Shop)).all()) == shops_before  # No extra shop created
        pg_emp_u = s.scalar(select(User).where(User.phone == "+919849077002"))
        assert pg_emp_u is not None and pg_emp_u.phone_verified is False
        pg_emp_mems = s.scalars(select(ShopMembership).where(ShopMembership.user_id == pg_emp_u.id)).all()
        assert len(pg_emp_mems) == 1 and pg_emp_mems[0].role == "EMPLOYEE"

    # Deterministic invitation revocation race on PostgreSQL (REV-P19-013)
    pg_rev_inv = pg_team_svc.create_invitation(
        pg_shop_ctx, R3InviteCreateIn(employee_name="PG Rev Emp", phone="9849077003")
    )
    orig_pg_hash = pg_w1._run_password_hash

    def _pg_revoke_mid_join(p: str) -> str:
        pg_w1._run_password_hash = orig_pg_hash  # type: ignore[method-assign]
        pg_team_svc.revoke_invitation(pg_shop_ctx, pg_rev_inv.id)
        return orig_pg_hash(p)

    pg_w1._run_password_hash = _pg_revoke_mid_join  # type: ignore[method-assign]
    try:
        with pytest.raises(AuthServiceError) as pg_rev_exc:
            pg_w1.join_with_password(
                PasswordJoinIn(
                    phone="9849077003",
                    password="PG Employee Passphrase 2026!",
                    confirm_password="PG Employee Passphrase 2026!",
                    preferred_language="en-IN",
                    invitation_id=pg_rev_inv.id,
                    invitation_secret=pg_rev_inv.invitation_secret or "",
                    terms_accepted=True,
                ),
                client_ip="10.30.0.7",
            )
        assert pg_rev_exc.value.status_code == 403
    finally:
        pg_w1._run_password_hash = orig_pg_hash  # type: ignore[method-assign]
    with factory() as s:
        assert s.scalar(select(User).where(User.phone == "+919849077003")) is None


@pytest.mark.postgres
def test_postgres_r3_multi_shop_isolation_and_concurrency(tmp_path: Path) -> None:
    """Verify Phase 4 migration 0004, multi-shop isolation, shop-switch invalidation, and PG locking."""
    cfg = _pg_config()
    engine = create_db_engine(cfg)
    acfg = Config("alembic.ini")
    acfg.set_main_option("sqlalchemy.url", cfg.database_url)
    command.upgrade(acfg, "head")

    from backend.db.models import AuthSession, Shop, ShopMembership, utc_now

    factory = create_session_factory(engine)
    auth_cfg = get_auth_config(
        env="test",
        auth_secret="pg-test-auth-secret-32-chars-min-001",
        otp_secret="pg-test-otp-secret-32-chars-min-0002",
        refresh_secret="pg-test-refresh-secret-32-chars-0003",
        allow_simulated_otp=True,
        legacy_routes_enabled=False,
    )
    provider = SimulatedDevOtpProvider(expose_preview=False)
    app = create_app(
        seed_demo=False,
        auth_config=auth_cfg,
        otp_provider=provider,
    )

    with TestClient(app) as client_a, TestClient(app) as client_b:
        r1 = client_a.post(
            "/api/auth/register/request-otp",
            json={
                "phone": "9888811111",
                "shop_name": "PG Shop A",
                "location": "Hyderabad",
                "preferred_language": "en-IN",
                "terms_accepted": True,
            },
        )
        assert r1.status_code == 200
        otp1 = provider.get_latest_for_test("+919888811111", "REGISTER")
        assert otp1 is not None
        v1 = client_a.post(
            "/api/auth/register/verify-otp",
            json={
                "challenge_id": r1.json()["challenge_id"],
                "phone": "9888811111",
                "otp": otp1,
            },
        )
        assert v1.status_code in (200, 201)
        tok_a = v1.json()["access_token"]
        user_a = v1.json()["user"]["id"]
        shop_a = v1.json()["active_shop_id"]
        scv_a = v1.json().get("shop_context_version", 1)
        headers_a = {
            "Authorization": f"Bearer {tok_a}",
            "X-Shop-Id": str(shop_a),
            "X-Shop-Context-Version": str(scv_a),
        }

        r2 = client_b.post(
            "/api/auth/register/request-otp",
            json={
                "phone": "9888822222",
                "shop_name": "PG Shop B",
                "location": "Bengaluru",
                "preferred_language": "en-IN",
                "terms_accepted": True,
            },
        )
        assert r2.status_code == 200
        otp2 = provider.get_latest_for_test("+919888822222", "REGISTER")
        assert otp2 is not None
        v2 = client_b.post(
            "/api/auth/register/verify-otp",
            json={
                "challenge_id": r2.json()["challenge_id"],
                "phone": "9888822222",
                "otp": otp2,
            },
        )
        assert v2.status_code in (200, 201)
        tok_b = v2.json()["access_token"]
        shop_b_own = v2.json()["active_shop_id"]
        scv_b = v2.json().get("shop_context_version", 1)
        headers_b = {
            "Authorization": f"Bearer {tok_b}",
            "X-Shop-Id": str(shop_b_own),
            "X-Shop-Context-Version": str(scv_b),
        }

        # Missing context headers on mutation rejected
        assert (
            client_a.post(
                "/api/r3/customers",
                headers={"Authorization": f"Bearer {tok_a}"},
                json={"name": "No Headers"},
            ).status_code
            == 400
        )

        # Create customer in Shop A & verify Shop B gets 404
        c_a = client_a.post(
            "/api/r3/customers",
            headers=headers_a,
            json={"name": "PG Customer", "phone": "9888833333"},
        ).json()
        cid_a = c_a["id"]
        assert client_b.get(f"/api/r3/customers/{cid_a}", headers=headers_b).status_code == 404

        # Add Shop B membership for user_a and test A -> B -> A confirmation invalidation
        with factory() as s:
            shop_b_row = s.query(Shop).filter(Shop.name == "PG Shop B").one()
            shop_b_id = shop_b_row.id
            s.add(
                ShopMembership(
                    shop_id=shop_b_id,
                    user_id=user_a,
                    role="OWNER",
                    status="ACTIVE",
                    created_at=utc_now(),
                )
            )
            sess_row = s.query(AuthSession).filter(AuthSession.user_id == user_a).first()
            assert sess_row is not None and sess_row.shop_context_version >= 1
            s.commit()

        prev = client_a.post(
            "/api/r3/transactions/preview",
            headers=headers_a,
            json={"customer_id": cid_a, "tx_type": "CREDIT", "amount_rupees": 500},
        ).json()

        assert client_a.post("/api/auth/select-shop", headers=headers_a, json={"shop_id": shop_b_id}).status_code == 200
        sel_back = client_a.post("/api/auth/select-shop", headers=headers_a, json={"shop_id": shop_a})
        assert sel_back.status_code == 200
        scv_a = sel_back.json().get("shop_context_version", 3)
        headers_a = {
            "Authorization": f"Bearer {sel_back.json()['access_token']}",
            "X-Shop-Id": str(shop_a),
            "X-Shop-Context-Version": str(scv_a),
        }

        stale = client_a.post(
            "/api/r3/transactions",
            headers=headers_a,
            json={
                "customer_id": cid_a,
                "tx_type": "CREDIT",
                "amount_paise": 50000,
                "client_tx_id": prev["client_tx_id"],
                "confirmation_token": prev["confirmation_token"],
            },
        )
        assert stale.status_code == 400

        # Commit Rs 500 credit, then test concurrent Rs 400 repayments under PG FOR UPDATE
        prev2 = client_a.post(
            "/api/r3/transactions/preview",
            headers=headers_a,
            json={"customer_id": cid_a, "tx_type": "CREDIT", "amount_rupees": 500},
        ).json()
        assert (
            client_a.post(
                "/api/r3/transactions",
                headers=headers_a,
                json={
                    "customer_id": cid_a,
                    "tx_type": "CREDIT",
                    "amount_paise": 50000,
                    "client_tx_id": prev2["client_tx_id"],
                    "confirmation_token": prev2["confirmation_token"],
                },
            ).status_code
            == 201
        )

        p1 = client_a.post(
            "/api/r3/transactions/preview",
            headers=headers_a,
            json={"customer_id": cid_a, "tx_type": "PAYMENT", "amount_rupees": 400},
        ).json()
        p2 = client_a.post(
            "/api/r3/transactions/preview",
            headers=headers_a,
            json={"customer_id": cid_a, "tx_type": "PAYMENT", "amount_rupees": 400},
        ).json()

        def _pg_pay(p):
            with TestClient(app) as c:
                return c.post(
                    "/api/r3/transactions",
                    headers=headers_a,
                    json={
                        "customer_id": cid_a,
                        "tx_type": "PAYMENT",
                        "amount_paise": 40000,
                        "client_tx_id": p["client_tx_id"],
                        "confirmation_token": p["confirmation_token"],
                    },
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            resps = list(pool.map(_pg_pay, [p1, p2]))

        assert sorted(r.status_code for r in resps) in ([201, 400], [201, 409])
        assert client_a.get(f"/api/r3/customers/{cid_a}", headers=headers_a).json()["customer"]["balance_paise"] == 10000

        # Concurrent cancellation vs commit on PostgreSQL FOR UPDATE
        prev_race = client_a.post(
            "/api/r3/transactions/preview",
            headers=headers_a,
            json={"customer_id": cid_a, "tx_type": "CREDIT", "amount_rupees": 250},
        ).json()

        def _pg_cancel():
            with TestClient(app) as c:
                return c.post(
                    "/api/r3/transactions/cancel",
                    headers=headers_a,
                    json={
                        "client_tx_id": prev_race["client_tx_id"],
                        "confirmation_token": prev_race["confirmation_token"],
                    },
                )

        def _pg_commit():
            with TestClient(app) as c:
                return c.post(
                    "/api/r3/transactions",
                    headers=headers_a,
                    json={
                        "customer_id": cid_a,
                        "tx_type": "CREDIT",
                        "amount_paise": 25000,
                        "client_tx_id": prev_race["client_tx_id"],
                        "confirmation_token": prev_race["confirmation_token"],
                    },
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            fc = pool.submit(_pg_cancel)
            fm = pool.submit(_pg_commit)
            rc = fc.result()
            rm = fm.result()

        assert (rc.status_code, rm.status_code) in ((200, 409), (409, 201))

        # Regression: nullable Customer.phone/address and LedgerTransaction.raw_transcript on PostgreSQL
        from backend.db.models import Customer, LedgerTransaction
        from backend.models import normalize_name

        with factory() as session:
            null_cust = Customer(
                shop_id=shop_a,
                name="PG Nullable Customer",
                normalized_name=normalize_name("PG Nullable Customer"),
                phone=None,
                address=None,
                preferred_language="te-IN",
            )
            session.add(null_cust)
            session.flush()
            session.add(
                LedgerTransaction(
                    shop_id=shop_a,
                    customer_id=null_cust.id,
                    client_tx_id="pg-nullable-tx-1",
                    tx_type="CREDIT",
                    amount_paise=30000,
                    note="PG nullable regression",
                    source="manual",
                    created_by_user_id=user_a,
                    raw_transcript=None,
                )
            )
            session.commit()
            null_cid = null_cust.id

        pg_dash = client_a.get("/api/r3/dashboard", headers=headers_a)
        assert pg_dash.status_code == 200
        pg_custs = client_a.get("/api/r3/customers", headers=headers_a)
        assert pg_custs.status_code == 200
        matched = [c for c in pg_custs.json() if c["id"] == null_cid]
        assert len(matched) == 1
        assert matched[0]["phone"] == ""
        assert matched[0]["address"] == ""
        pg_detail = client_a.get(f"/api/r3/customers/{null_cid}", headers=headers_a)
        assert pg_detail.status_code == 200
        assert pg_detail.json()["customer"]["address"] == ""
        assert pg_detail.json()["transactions"][0]["raw_transcript"] == ""

        # Phase 8 PostgreSQL voice parsing isolation: dedicated customer "Ramesh" in Shop A
        ramesh_resp = client_a.post(
            "/api/r3/customers",
            headers=headers_a,
            json={"name": "Ramesh", "phone": "9888844444"},
        )
        assert ramesh_resp.status_code == 201
        ramesh_id = ramesh_resp.json()["id"]

        before_detail = client_a.get(f"/api/r3/customers/{ramesh_id}", headers=headers_a).json()
        before_count = len(before_detail["transactions"])
        before_bal = before_detail["customer"]["balance_paise"]

        pg_voice = client_a.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "ரமேஷ் கணக்கில் 500 ரூபாய் கடன் சேர்க்கவும்.", "language": "ta-IN"},
        )
        assert pg_voice.status_code == 200
        pv_body = pg_voice.json()
        assert pv_body["intent"] == "CREDIT"
        assert pv_body["parsed"]["amount_paise"] == 50000
        assert pv_body["parsed"]["matched_customer_id"] == ramesh_id
        assert pv_body["can_commit"] is True

        # Parsing alone must NOT change ledger count or balance
        after_parse = client_a.get(f"/api/r3/customers/{ramesh_id}", headers=headers_a).json()
        assert len(after_parse["transactions"]) == before_count
        assert after_parse["customer"]["balance_paise"] == before_bal

        # Cancelling the voice preview prevents subsequent execution on PostgreSQL
        pg_v_cancel = client_a.post(
            "/api/r3/transactions/cancel",
            headers=headers_a,
            json={"client_tx_id": pv_body["client_tx_id"], "confirmation_token": pv_body["confirmation_token"]},
        )
        assert pg_v_cancel.status_code == 200
        assert pg_v_cancel.json()["cancelled"] is True

        pg_v_replay = client_a.post(
            "/api/r3/transactions",
            headers=headers_a,
            json={
                "customer_id": ramesh_id,
                "tx_type": "CREDIT",
                "amount_paise": 50000,
                "source": "VOICE",
                "client_tx_id": pv_body["client_tx_id"],
                "confirmation_token": pv_body["confirmation_token"],
            },
        )
        assert pg_v_replay.status_code == 409

        after_cancel = client_a.get(f"/api/r3/customers/{ramesh_id}", headers=headers_a).json()
        assert len(after_cancel["transactions"]) == before_count
        assert after_cancel["customer"]["balance_paise"] == before_bal

        # Fresh multilingual preview can be explicitly confirmed & committed exactly once
        pg_voice_fresh = client_a.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "ரமேஷ் கணக்கில் 500 ரூபாய் கடன் சேர்க்கவும்.", "language": "ta-IN"},
        )
        assert pg_voice_fresh.status_code == 200
        pv_fresh = pg_voice_fresh.json()
        assert pv_fresh["can_commit"] is True
        assert "ரூபாய்" in pv_fresh["spoken_reply"]
        assert "₹" not in pv_fresh["spoken_reply"]
        pg_v_commit = client_a.post(
            "/api/r3/transactions",
            headers=headers_a,
            json={
                "customer_id": ramesh_id,
                "tx_type": "CREDIT",
                "amount_paise": 50000,
                "source": "VOICE",
                "client_tx_id": pv_fresh["client_tx_id"],
                "confirmation_token": pv_fresh["confirmation_token"],
            },
        )
        assert pg_v_commit.status_code == 201
        after_commit = client_a.get(f"/api/r3/customers/{ramesh_id}", headers=headers_a).json()
        assert len(after_commit["transactions"]) == before_count + 1
        assert after_commit["customer"]["balance_paise"] == before_bal + 50000

        # Shop B (with valid headers_b) cannot resolve Shop A's Ramesh customer via Kannada voice parse
        pg_voice_b = client_b.post(
            "/api/r3/voice/parse",
            headers=headers_b,
            json={"transcript": "ರಮೇಶ್ ಖಾತೆಗೆ 500 ರೂಪಾಯಿ ಸಾಲ ಸೇರಿಸಿ.", "language": "kn-IN"},
        )
        assert pg_voice_b.status_code == 200
        vb_body = pg_voice_b.json()
        assert vb_body["shop_id"] == shop_b_own
        assert vb_body["can_commit"] is False
        assert vb_body["parsed"]["matched_customer_id"] is None
        assert vb_body["current_balance_paise"] is None

        # Phase 10 PostgreSQL checks: directory summary/pagination, duplicates, running balance, archive/restore, consent
        pg_dir = client_a.get(
            "/api/r3/customers/directory",
            headers=headers_a,
            params={"sort_by": "balance_desc", "page": 1, "page_size": 10},
        )
        assert pg_dir.status_code == 200
        assert pg_dir.json()["summary"]["total_outstanding_paise"] >= 50000

        pg_dup_b = client_b.get(
            "/api/r3/customers/check-duplicate",
            headers=headers_b,
            params={"name": "Ramesh"},
        )
        assert pg_dup_b.status_code == 200
        assert pg_dup_b.json() == []

        pg_det = client_a.get(f"/api/r3/customers/{ramesh_id}", headers=headers_a).json()
        assert pg_det["financial_summary"]["current_balance_paise"] == before_bal + 50000
        assert pg_det["transactions"][0]["running_balance_paise"] == before_bal + 50000

        assert client_a.post(f"/api/r3/customers/{ramesh_id}/archive", headers=headers_a).status_code == 200
        pg_dash_arch = client_a.get("/api/r3/dashboard", headers=headers_a).json()
        assert pg_dash_arch["total_outstanding_paise"] >= before_bal + 50000
        assert client_a.post(f"/api/r3/customers/{ramesh_id}/restore", headers=headers_a).status_code == 200

        # Phase 11 PostgreSQL checks: reversal locking, unique constraint, receipt, and idempotency
        pg_rev_pv1 = client_a.post(
            f"/api/r3/transactions/{pg_v_commit.json()['id']}/reverse/preview",
            headers=headers_a,
            json={"reason": "PG correction 1"},
        ).json()
        pg_rev_pv2 = client_a.post(
            f"/api/r3/transactions/{pg_v_commit.json()['id']}/reverse/preview",
            headers=headers_a,
            json={"reason": "PG correction 2"},
        ).json()

        def _pg_rev(pv):
            with TestClient(app) as c_pg:
                return c_pg.post(
                    f"/api/r3/transactions/{pg_v_commit.json()['id']}/reverse",
                    headers=headers_a,
                    json={
                        "reason": pv["reason"],
                        "client_tx_id": pv["client_tx_id"],
                        "confirmation_token": pv["confirmation_token"],
                    },
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as pg_pool:
            pg_rev_codes = list(pg_pool.map(_pg_rev, [pg_rev_pv1, pg_rev_pv2]))
        assert sorted(pg_rev_codes) == [201, 409]

        pg_rcpt = client_a.get(f"/api/r3/transactions/{pg_v_commit.json()['id']}", headers=headers_a)
        assert pg_rcpt.status_code == 200
        assert pg_rcpt.json()["is_reversed"] is True

        # Phase 12 PostgreSQL checks: intelligent queries (ranking, date activity, cross-shop isolation, read-only)
        pg_q_tot = client_a.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Total outstanding balance", "language": "en-IN"},
        )
        assert pg_q_tot.status_code == 200
        assert pg_q_tot.json()["can_commit"] is False
        assert pg_q_tot.json()["query_result"]["query_intent"] == "TOTAL_OUTSTANDING"

        pg_q_b = client_b.post(
            "/api/r3/voice/parse",
            headers=headers_b,
            json={"transcript": "How much does Ramesh owe?", "language": "en-IN"},
        )
        assert pg_q_b.status_code == 200
        assert pg_q_b.json()["query_result"]["customer_ids"] == []
        assert pg_q_b.json()["can_commit"] is False

        # Phase 13 PostgreSQL checks: conversational context, cross-shop context rejection,
        # contextual mutation preview (no write before confirm), and reversal-aware comparison
        pg_ctx_q1 = client_a.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Who owes me the most money?", "language": "en-IN"},
        )
        assert pg_ctx_q1.status_code == 200
        pg_ctx_b1 = pg_ctx_q1.json()
        pg_ctx_tok = pg_ctx_b1["context_token"]
        assert pg_ctx_tok
        top_cid = pg_ctx_b1["conversation_context"]["active_customer_id"]
        assert top_cid is not None

        pg_ctx_q2 = client_a.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "When did he last pay?", "language": "en-IN", "context_token": pg_ctx_tok},
        )
        assert pg_ctx_q2.status_code == 200
        assert pg_ctx_q2.json()["used_context"] is True
        assert pg_ctx_q2.json()["query_result"]["customer_ids"] == [top_cid]

        # Cross-shop context token MUST be invalidated on Shop B
        pg_ctx_cross = client_b.post(
            "/api/r3/voice/parse",
            headers=headers_b,
            json={"transcript": "When did he last pay?", "language": "en-IN", "context_token": pg_ctx_tok},
        )
        assert pg_ctx_cross.status_code == 200
        assert pg_ctx_cross.json()["context_invalidated"] is True
        assert pg_ctx_cross.json()["can_commit"] is False

        # Contextual mutation preview ("Add 50 rupees credit to him") creates preview without writing
        pg_bal_before = client_a.get(f"/api/r3/customers/{top_cid}", headers=headers_a).json()["financial_summary"]["current_balance_paise"]
        pg_ctx_mut = client_a.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Add 50 rupees credit to him", "language": "en-IN", "context_token": pg_ctx_tok},
        )
        assert pg_ctx_mut.status_code == 200
        assert pg_ctx_mut.json()["can_commit"] is True
        assert pg_ctx_mut.json()["confirmation_token"]
        assert pg_ctx_mut.json()["parsed"]["matched_customer_id"] == top_cid
        pg_bal_after = client_a.get(f"/api/r3/customers/{top_cid}", headers=headers_a).json()["financial_summary"]["current_balance_paise"]
        assert pg_bal_after == pg_bal_before

        # Reversal-aware period comparison
        pg_cmp = client_a.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Compare today and yesterday collections", "language": "en-IN"},
        )
        assert pg_cmp.status_code == 200
        assert pg_cmp.json()["can_commit"] is False
        assert pg_cmp.json()["query_result"]["result_kind"] == "comparison"

        # Phase 14 PostgreSQL checks: dedicated customer fixture, settings, idempotency,
        # SKIP LOCKED concurrent claiming, stale claim fencing, consent & balance revalidation
        from datetime import datetime, timedelta, timezone
        from backend.db.models import ReminderDeliveryLog
        from backend.modules.r3_reminders.engine import MonthlyReminderEngine

        pg_rem_cust = client_a.post(
            "/api/r3/customers",
            headers=headers_a,
            json={"name": "PG Reminder Cust", "phone": "9876598765", "preferred_language": "te-IN"},
        )
        assert pg_rem_cust.status_code == 201, pg_rem_cust.text
        rem_cid = pg_rem_cust.json()["id"]

        rem_pv = client_a.post(
            "/api/r3/transactions/preview",
            headers=headers_a,
            json={"customer_id": rem_cid, "tx_type": "CREDIT", "amount_rupees": "500", "note": "PG Reminder Credit"},
        )
        assert rem_pv.status_code == 200, rem_pv.text
        rem_pv_b = rem_pv.json()
        rem_cm = client_a.post(
            "/api/r3/transactions",
            headers=headers_a,
            json={
                "customer_id": rem_cid,
                "tx_type": "CREDIT",
                "amount_paise": rem_pv_b["amount_paise"],
                "note": "PG Reminder Credit",
                "source": "MANUAL",
                "client_tx_id": rem_pv_b["client_tx_id"],
                "confirmation_token": rem_pv_b["confirmation_token"],
            },
        )
        assert rem_cm.status_code == 201, rem_cm.text

        rem_det = client_a.get(f"/api/r3/customers/{rem_cid}", headers=headers_a)
        assert rem_det.status_code == 200
        rem_det_b = rem_det.json()
        assert rem_det_b["financial_summary"]["current_balance_paise"] == 50000
        rem_phone = rem_det_b["customer"]["phone"]
        assert rem_phone == "9876598765"

        pg_rem_st = client_a.patch(
            "/api/r3/reminders/settings",
            headers=headers_a,
            json={"auto_reminders_enabled": True, "reminder_time_local": "09:00"},
        )
        assert pg_rem_st.status_code == 200
        assert pg_rem_st.json()["auto_reminders_enabled"] is True

        assert (
            client_a.patch(
                f"/api/r3/customers/{rem_cid}/consents",
                headers=headers_a,
                json={"whatsapp_opted_in": True, "expected_phone": rem_phone},
            ).status_code
            == 200
        )
        pg_d1 = client_a.post(
            "/api/r3/reminders/dispatch",
            headers=headers_a,
            json={"channel": "WHATSAPP", "billing_period": "2026-08", "customer_ids": [rem_cid]},
        )
        assert pg_d1.status_code == 200
        assert pg_d1.json()["is_simulated"] is True
        assert pg_d1.json()["sent_count"] == 1
        # Repeated dispatch for same shop/period/channel is idempotent
        pg_d2 = client_a.post(
            "/api/r3/reminders/dispatch",
            headers=headers_a,
            json={"channel": "WHATSAPP", "billing_period": "2026-08", "customer_ids": [rem_cid]},
        )
        assert pg_d2.status_code == 200
        pg_logs = client_a.get(
            "/api/r3/reminders/logs",
            headers=headers_a,
            params={"billing_period": "2026-08", "channel": "WHATSAPP", "customer_id": rem_cid},
        ).json()
        assert len(pg_logs) == 1
        assert pg_logs[0]["status"] == "SIMULATED"
        assert pg_logs[0]["processed_amount_paise"] == 50000
        assert pg_logs[0]["delivery_namespace"] == "SIMULATION"
        assert pg_logs[0]["is_simulated"] is True
        assert client_b.get("/api/r3/reminders/logs", headers=headers_b, params={"billing_period": "2026-08"}).json() == []

        # Concurrent enqueue & SKIP LOCKED claim on PostgreSQL + stale claim fencing
        pg_sched_now = datetime(2026, 9, 1, 4, 0, tzinfo=timezone.utc)
        with ThreadPoolExecutor(max_workers=2) as pg_pool:
            list(
                pg_pool.map(
                    lambda _: MonthlyReminderEngine(factory, now_fn=lambda: pg_sched_now).enqueue_shop_period(
                        shop_id=shop_a,
                        billing_period="2026-09",
                        scheduled_at_utc=pg_sched_now,
                        channels=("WHATSAPP",),
                        customer_ids=[rem_cid],
                    ),
                    range(2),
                )
            )
            pg_claims = list(
                pg_pool.map(
                    lambda _: MonthlyReminderEngine(factory, now_fn=lambda: pg_sched_now).claim_due_logs(
                        limit=10, shop_id=shop_a, lease_seconds=30
                    ),
                    range(2),
                )
            )
        flat_claims = [item for sub in pg_claims for item in sub]
        assert len(flat_claims) == 1
        stale_lid, stale_tok = flat_claims[0]

        pg_after_lease = pg_sched_now + timedelta(seconds=60)
        e_rec = MonthlyReminderEngine(factory, now_fn=lambda: pg_after_lease)
        reclaimed = e_rec.claim_due_logs(limit=10, shop_id=shop_a, lease_seconds=30)
        assert len(reclaimed) == 1 and reclaimed[0][0] == stale_lid
        assert e_rec.process_claimed_log(log_id=stale_lid, claim_token=reclaimed[0][1]) == "SIMULATED"
        assert MonthlyReminderEngine(factory, now_fn=lambda: pg_sched_now).process_claimed_log(
            log_id=stale_lid, claim_token=stale_tok
        ) == "IGNORED"

        # Consent withdrawal & partial repayment balance revalidation on PostgreSQL
        e_oct = MonthlyReminderEngine(factory, now_fn=lambda: pg_sched_now)
        e_oct.enqueue_shop_period(
            shop_id=shop_a, billing_period="2026-10", scheduled_at_utc=pg_sched_now, channels=("WHATSAPP",), customer_ids=[rem_cid]
        )
        assert client_a.patch(f"/api/r3/customers/{rem_cid}/consents", headers=headers_a, json={"whatsapp_opted_in": False}).status_code == 200
        oct_claims = e_oct.claim_due_logs(limit=10, shop_id=shop_a)
        assert len(oct_claims) == 0
        with factory() as s:
            oct_log = s.scalar(
                select(ReminderDeliveryLog).where(
                    ReminderDeliveryLog.shop_id == shop_a,
                    ReminderDeliveryLog.billing_period == "2026-10",
                )
            )
            assert oct_log is not None and oct_log.status == "CANCELLED"

        assert (
            client_a.patch(
                f"/api/r3/customers/{rem_cid}/consents",
                headers=headers_a,
                json={"whatsapp_opted_in": True, "expected_phone": rem_phone},
            ).status_code
            == 200
        )
        e_oct.enqueue_shop_period(
            shop_id=shop_a, billing_period="2026-11", scheduled_at_utc=pg_sched_now, channels=("WHATSAPP",), customer_ids=[rem_cid]
        )
        pay_pv = client_a.post(
            "/api/r3/transactions/preview",
            headers=headers_a,
            json={"customer_id": rem_cid, "tx_type": "PAYMENT", "amount_rupees": "200", "note": "Partial"},
        ).json()
        assert (
            client_a.post(
                "/api/r3/transactions",
                headers=headers_a,
                json={
                    "customer_id": rem_cid,
                    "tx_type": "PAYMENT",
                    "amount_paise": pay_pv["amount_paise"],
                    "note": "Partial",
                    "source": "MANUAL",
                    "client_tx_id": pay_pv["client_tx_id"],
                    "confirmation_token": pay_pv["confirmation_token"],
                },
            ).status_code
            == 201
        )
        nov_claims = e_oct.claim_due_logs(limit=10, shop_id=shop_a)
        assert len(nov_claims) == 1
        assert e_oct.process_claimed_log(log_id=nov_claims[0][0], claim_token=nov_claims[0][1]) == "SIMULATED"
        with factory() as s:
            nov_log = s.get(ReminderDeliveryLog, nov_claims[0][0])
            assert nov_log is not None and nov_log.processed_amount_paise == 30000

        # Phase 15: provider readiness, consent_revision, delivery attempts, webhook dedup, and quota on PostgreSQL
        from backend.db.models import CustomerConsent, ReminderDeliveryAttempt, ShopMessagingQuota, WebhookEventRecord
        from backend.modules.r3_reminders.config import MessagingProviderConfig
        from backend.modules.r3_reminders.delivery_limits import check_and_reserve_quota
        from backend.modules.r3_reminders.webhook_service import WebhookService

        rd_resp = client_a.get("/api/r3/reminders/provider-readiness", headers=headers_a)
        assert rd_resp.status_code == 200 and rd_resp.json()["live_enabled"] is False
        with factory() as s:
            pg_con = s.scalar(
                select(CustomerConsent).where(
                    CustomerConsent.shop_id == shop_a,
                    CustomerConsent.customer_id == rem_cid,
                    CustomerConsent.channel == "WHATSAPP",
                )
            )
            assert pg_con is not None and pg_con.consent_revision >= 2
            pg_att = s.scalars(select(ReminderDeliveryAttempt).where(ReminderDeliveryAttempt.shop_id == shop_a)).all()
            assert len(pg_att) >= 1
            q1 = check_and_reserve_quota(
                s,
                shop_id=shop_a,
                channel="WHATSAPP",
                billing_period="2026-11",
                now_utc=pg_sched_now,
                estimated_cost_paise=50,
                daily_cap=5,
                monthly_cap=10,
                monthly_budget_paise=100,
            )
            assert q1.allowed is True
            s.commit()

        wh_svc = WebhookService(factory, allow_test_namespace=True)
        with factory() as s:
            from backend.db.models import ReminderJob
            test_job = ReminderJob(
                shop_id=shop_a,
                billing_period="2026-12",
                delivery_namespace="TEST",
                scheduled_at=pg_sched_now,
                status="RUNNING",
                retry_count=0,
                created_at=pg_sched_now,
                updated_at=pg_sched_now,
            )
            s.add(test_job)
            s.flush()
            test_log = ReminderDeliveryLog(
                job_id=test_job.id,
                shop_id=shop_a,
                customer_id=rem_cid,
                channel="WHATSAPP",
                billing_period="2026-12",
                delivery_namespace="TEST",
                status="PROVIDER_ACCEPTED",
                attempt_count=1,
                provider_name="META_CLOUD_API",
                provider_account_ref="waba_pg_1",
                provider_sender_ref="100200",
                provider_message_id="wamid.pg.1",
                message_language="en-IN",
                template_version="v1",
                is_simulated=False,
                message_text="PG Test",
                created_at=pg_sched_now,
                updated_at=pg_sched_now,
            )
            s.add(test_log)
            s.commit()
            test_log_id = test_log.id
        meta_pg_payload = {
            "entry": [
                {
                    "id": "waba_pg_1",
                    "changes": [
                        {
                            "value": {
                                "metadata": {"phone_number_id": "100200"},
                                "statuses": [{"id": "wamid.pg.1", "status": "delivered", "timestamp": "1700000100"}],
                            }
                        }
                    ],
                }
            ]
        }
        wh_res1 = wh_svc.process_meta_payload(meta_pg_payload)
        wh_res2 = wh_svc.process_meta_payload(meta_pg_payload)
        assert wh_res1.processed == 1 and wh_res2.duplicates == 1
        with factory() as s:
            assert s.get(ReminderDeliveryLog, test_log_id).status == "DELIVERED"
            assert s.scalar(select(ShopMessagingQuota).where(ShopMessagingQuota.shop_id == shop_a)) is not None
            assert s.scalar(select(WebhookEventRecord).where(WebhookEventRecord.provider_message_id == "wamid.pg.1")) is not None

        # Phase 16: Financial Reports, REPEATABLE READ snapshot, cross-period reversal, isolation, and CSV export on PostgreSQL
        pg_rep_c = client_a.post(
            "/api/r3/customers",
            headers=headers_a,
            json={"name": '=SUM(1,1) RepCust', "phone": "9876509011"},
        ).json()
        pv_rep = client_a.post(
            "/api/r3/transactions/preview",
            headers=headers_a,
            json={"customer_id": pg_rep_c["id"], "tx_type": "CREDIT", "amount_rupees": "400", "note": "+CMD"},
        ).json()
        assert (
            client_a.post(
                "/api/r3/transactions",
                headers=headers_a,
                json={
                    "customer_id": pg_rep_c["id"],
                    "tx_type": "CREDIT",
                    "amount_paise": pv_rep["amount_paise"],
                    "note": "+CMD",
                    "source": "MANUAL",
                    "client_tx_id": pv_rep["client_tx_id"],
                    "confirmation_token": pv_rep["confirmation_token"],
                },
            ).status_code
            == 201
        )
        pg_ov = client_a.get("/api/r3/reports/overview?preset=today", headers=headers_a)
        assert pg_ov.status_code == 200
        ov_m = pg_ov.json()["metrics"]
        assert ov_m["opening_balance_paise"] + ov_m["net_balance_movement_paise"] == ov_m["closing_balance_paise"]
        assert client_b.get(f"/api/r3/reports/customers/{pg_rep_c['id']}?preset=today", headers=headers_b).status_code == 404
        # Stale shop-context version rejected on reporting endpoint
        stale_rep_headers = {**headers_a, "X-Shop-Context-Version": "999"}
        assert client_a.get("/api/r3/reports/overview?preset=today", headers=stale_rep_headers).status_code == 409

        # Cross-period credit reversal & payment reversal + exact opening/closing balance on PostgreSQL
        pg_hist_c = client_a.post(
            "/api/r3/customers",
            headers=headers_a,
            json={"name": "PG Hist Cust", "phone": "9876509012"},
        ).json()
        hist_cid = pg_hist_c["id"]
        with factory() as s:
            hist_cust_row = s.get(Customer, hist_cid)
            assert hist_cust_row is not None
            hist_cust_row.created_at = datetime(2025, 1, 10, 10, 0, tzinfo=timezone.utc)
            jan_cred = LedgerTransaction(
                shop_id=shop_a,
                customer_id=hist_cid,
                client_tx_id="pg-hist-jan-cred",
                tx_type="CREDIT",
                amount_paise=50000,
                source="manual",
                note="Jan credit",
                created_at=datetime(2025, 1, 15, 10, 0, tzinfo=timezone.utc),
            )
            jan_pay = LedgerTransaction(
                shop_id=shop_a,
                customer_id=hist_cid,
                client_tx_id="pg-hist-jan-pay",
                tx_type="PAYMENT",
                amount_paise=20000,
                source="manual",
                note="Jan payment",
                created_at=datetime(2025, 1, 20, 10, 0, tzinfo=timezone.utc),
            )
            s.add_all([jan_cred, jan_pay])
            s.flush()
            # Chronologically valid sequence: reverse repayment first (30000 -> 50000), then reverse credit (50000 -> 0)
            s.add_all([
                LedgerTransaction(
                    shop_id=shop_a,
                    customer_id=hist_cid,
                    client_tx_id="pg-hist-feb-prev",
                    tx_type="REVERSAL",
                    amount_paise=20000,
                    reverses_tx_id=jan_pay.id,
                    source="manual",
                    note="Feb payment rev",
                    created_at=datetime(2025, 2, 5, 10, 0, tzinfo=timezone.utc),
                ),
                LedgerTransaction(
                    shop_id=shop_a,
                    customer_id=hist_cid,
                    client_tx_id="pg-hist-feb-crev",
                    tx_type="REVERSAL",
                    amount_paise=50000,
                    reverses_tx_id=jan_cred.id,
                    source="manual",
                    note="Feb credit rev",
                    created_at=datetime(2025, 2, 6, 10, 0, tzinfo=timezone.utc),
                ),
            ])
            s.commit()

        jan_cust = client_a.get(
            f"/api/r3/reports/customers/{hist_cid}?preset=custom&start_date=2025-01-01&end_date=2025-01-31",
            headers=headers_a,
        )
        assert jan_cust.status_code == 200
        jan_item = jan_cust.json()
        assert jan_item["existed_in_period"] is True
        assert jan_item["opening_balance_paise"] == 0
        assert jan_item["gross_credit_paise"] == 50000
        assert jan_item["gross_repayments_paise"] == 20000
        assert jan_item["credit_reversals_paise"] == 0
        assert jan_item["payment_reversals_paise"] == 0
        assert jan_item["net_movement_paise"] == 30000
        assert jan_item["closing_balance_paise"] == 30000

        feb_cust = client_a.get(
            f"/api/r3/reports/customers/{hist_cid}?preset=custom&start_date=2025-02-01&end_date=2025-02-28",
            headers=headers_a,
        )
        assert feb_cust.status_code == 200
        feb_item = feb_cust.json()
        assert feb_item["existed_in_period"] is True
        assert feb_item["opening_balance_paise"] == 30000
        assert feb_item["gross_credit_paise"] == 0
        assert feb_item["gross_repayments_paise"] == 0
        assert feb_item["credit_reversals_paise"] == 50000
        assert feb_item["payment_reversals_paise"] == 20000
        assert feb_item["net_movement_paise"] == -30000
        assert feb_item["closing_balance_paise"] == 0

        # PostgreSQL REPEATABLE READ READ ONLY snapshot isolation
        from backend.modules.r3_reports.financial_aggregates import (
            begin_consistent_read_snapshot,
            fetch_customer_aggregates,
        )
        pg_snap_s = datetime(2025, 2, 1, 0, 0, tzinfo=timezone.utc)
        pg_snap_e = datetime(2025, 3, 1, 0, 0, tzinfo=timezone.utc)
        with factory() as s_snap:
            begin_consistent_read_snapshot(s_snap)
            rows_before = fetch_customer_aggregates(
                s_snap, shop_id=shop_a, start_utc=pg_snap_s, effective_end_utc=pg_snap_e, snapshot_as_of_utc=pg_snap_e
            )
            hist_before = next(r for r in rows_before if r.customer_id == hist_cid)
            assert hist_before.gross_credit_paise == 0
            with factory() as s_writer:
                s_writer.add(
                    LedgerTransaction(
                        shop_id=shop_a,
                        customer_id=hist_cid,
                        client_tx_id="pg-snap-concurrent-1",
                        tx_type="CREDIT",
                        amount_paise=12300,
                        source="manual",
                        note="Concurrent",
                        created_at=datetime(2025, 2, 10, 10, 0, tzinfo=timezone.utc),
                    )
                )
                s_writer.commit()
            rows_after = fetch_customer_aggregates(
                s_snap, shop_id=shop_a, start_utc=pg_snap_s, effective_end_utc=pg_snap_e, snapshot_as_of_utc=pg_snap_e
            )
            hist_after = next(r for r in rows_after if r.customer_id == hist_cid)
            assert hist_after.gross_credit_paise == 0
            assert sum(r.gross_credit_paise for r in rows_before) == sum(r.gross_credit_paise for r in rows_after)

        with factory() as s_fresh:
            begin_consistent_read_snapshot(s_fresh)
            rows_fresh = fetch_customer_aggregates(
                s_fresh, shop_id=shop_a, start_utc=pg_snap_s, effective_end_utc=pg_snap_e, snapshot_as_of_utc=pg_snap_e
            )
            hist_fresh = next(r for r in rows_fresh if r.customer_id == hist_cid)
            assert hist_fresh.gross_credit_paise == 12300

        pg_csv = client_a.get("/api/r3/reports/export?report_type=balances&preset=today", headers=headers_a)
        assert pg_csv.status_code == 200 and pg_csv.content.startswith(b"\xef\xbb\xbf")
        csv_reader = csv.DictReader(io.StringIO(pg_csv.content.decode("utf-8-sig")))
        assert csv_reader.fieldnames is not None
        assert "Customer Name" in csv_reader.fieldnames
        assert "Closing Balance (INR)" in csv_reader.fieldnames
        assert csv_reader.fieldnames[-2:] == ["Period", "Report As Of (UTC)"]
        csv_rows = list(csv_reader)
        rep_row = next(r for r in csv_rows if r["Customer ID"] == str(pg_rep_c["id"]))
        assert rep_row["Customer Name"] == "'=SUM(1,1) RepCust"
        assert rep_row["Closing Balance (INR)"] == "400.00"
        assert len(rep_row["Period"]) > 0 and len(rep_row["Report As Of (UTC)"]) > 0

        # Monetary boundary check & BIGINT persistence on PostgreSQL (MAX_TRANSACTION_PAISE + 1 rejected, MAX persisted)
        from backend.models import MAX_TRANSACTION_PAISE, paise_to_rupees_str

        bal_before_pg = client_a.get(f"/api/r3/customers/{pg_rep_c['id']}", headers=headers_a).json()["customer"]["balance_paise"]
        assert (
            client_a.post(
                "/api/r3/transactions/preview",
                headers=headers_a,
                json={
                    "customer_id": pg_rep_c["id"],
                    "tx_type": "CREDIT",
                    "amount_rupees": paise_to_rupees_str(MAX_TRANSACTION_PAISE + 1),
                },
            ).status_code
            == 400
        )
        assert (
            client_a.post(
                "/api/r3/transactions/preview",
                headers=headers_a,
                json={"customer_id": pg_rep_c["id"], "tx_type": "CREDIT", "amount_rupees": "999999999999999999999999"},
            ).status_code
            == 400
        )
        pv_pg_max = client_a.post(
            "/api/r3/transactions/preview",
            headers=headers_a,
            json={
                "customer_id": pg_rep_c["id"],
                "tx_type": "CREDIT",
                "amount_rupees": paise_to_rupees_str(MAX_TRANSACTION_PAISE),
            },
        )
        assert pv_pg_max.status_code == 200
        pg_max_d = pv_pg_max.json()
        cm_pg_max = client_a.post(
            "/api/r3/transactions",
            headers=headers_a,
            json={
                "customer_id": pg_rep_c["id"],
                "tx_type": "CREDIT",
                "amount_paise": MAX_TRANSACTION_PAISE,
                "client_tx_id": pg_max_d["client_tx_id"],
                "confirmation_token": pg_max_d["confirmation_token"],
            },
        )
        assert cm_pg_max.status_code == 201
        bal_after_pg = client_a.get(f"/api/r3/customers/{pg_rep_c['id']}", headers=headers_a).json()["customer"]["balance_paise"]
        assert bal_after_pg == bal_before_pg + MAX_TRANSACTION_PAISE

        # Duplicate customer disambiguation & fail-closed stale selection on PostgreSQL
        pg_d1 = client_a.post("/api/r3/customers", headers=headers_a, json={"name": "PgVijay"}).json()
        pg_d2 = client_a.post("/api/r3/customers", headers=headers_a, json={"name": "  pgvijay  "}).json()
        pg_amb = client_a.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Add 100 rupees credit to PgVijay", "language": "en-IN"},
        ).json()
        assert pg_amb["can_commit"] is False and pg_amb["disambiguation_token"] is not None
        assert client_a.post(f"/api/r3/customers/{pg_d2['id']}/archive", headers=headers_a).status_code == 200
        pg_stale = client_a.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={
                "transcript": "Add 100 rupees credit to PgVijay",
                "language": "en-IN",
                "selected_customer_id": pg_d2["id"],
                "disambiguation_token": pg_amb["disambiguation_token"],
            },
        ).json()
        assert pg_stale["can_commit"] is False and pg_stale["confirmation_token"] is None and pg_stale["parsed"]["matched_customer_id"] is None
        assert pg_d1["id"] is not None

        # Concurrent boundary credits & reversal boundary on PostgreSQL
        from backend.models import MAX_CUSTOMER_BALANCE_PAISE, MAX_SAFE_JS_INTEGER, ensure_js_safe_aggregate

        assert ensure_js_safe_aggregate(MAX_SAFE_JS_INTEGER) == MAX_SAFE_JS_INTEGER
        pg_bc = client_a.post("/api/r3/customers", headers=headers_a, json={"name": "PgBounds"}).json()
        for idx in range(9):
            pv_step = client_a.post(
                "/api/r3/transactions/preview",
                headers=headers_a,
                json={"customer_id": pg_bc["id"], "tx_type": "CREDIT", "amount_rupees": paise_to_rupees_str(MAX_TRANSACTION_PAISE)},
            ).json()
            assert (
                client_a.post(
                    "/api/r3/transactions",
                    headers=headers_a,
                    json={
                        "customer_id": pg_bc["id"],
                        "tx_type": "CREDIT",
                        "amount_paise": MAX_TRANSACTION_PAISE,
                        "client_tx_id": pv_step["client_tx_id"],
                        "confirmation_token": pv_step["confirmation_token"],
                    },
                ).status_code
                == 201
            )
        pv_b1 = client_a.post(
            "/api/r3/transactions/preview",
            headers=headers_a,
            json={"customer_id": pg_bc["id"], "tx_type": "CREDIT", "amount_rupees": paise_to_rupees_str(MAX_TRANSACTION_PAISE)},
        ).json()
        pv_b2 = client_a.post(
            "/api/r3/transactions/preview",
            headers=headers_a,
            json={"customer_id": pg_bc["id"], "tx_type": "CREDIT", "amount_rupees": paise_to_rupees_str(MAX_TRANSACTION_PAISE)},
        ).json()
        with ThreadPoolExecutor(max_workers=2) as pg_bpool:
            b_codes = sorted(
                pg_bpool.map(
                    lambda pv: client_a.post(
                        "/api/r3/transactions",
                        headers=headers_a,
                        json={
                            "customer_id": pg_bc["id"],
                            "tx_type": "CREDIT",
                            "amount_paise": pv["amount_paise"],
                            "client_tx_id": pv["client_tx_id"],
                            "confirmation_token": pv["confirmation_token"],
                        },
                    ).status_code,
                    [pv_b1, pv_b2],
                )
            )
        assert b_codes in ([201, 409], [201, 400])
        assert client_a.get(f"/api/r3/customers/{pg_bc['id']}", headers=headers_a).json()["customer"]["balance_paise"] == MAX_CUSTOMER_BALANCE_PAISE
        # +0.01 rejected & leaves balance unchanged
        assert (
            client_a.post(
                "/api/r3/transactions/preview",
                headers=headers_a,
                json={"customer_id": pg_bc["id"], "tx_type": "CREDIT", "amount_rupees": "0.01"},
            ).status_code
            == 400
        )
        assert client_a.get(f"/api/r3/customers/{pg_bc['id']}", headers=headers_a).json()["customer"]["balance_paise"] == MAX_CUSTOMER_BALANCE_PAISE

        # Actual PostgreSQL AMT-20 reversal boundary assertions
        pg_pay_pv = client_a.post(
            "/api/r3/transactions/preview",
            headers=headers_a,
            json={"customer_id": pg_bc["id"], "tx_type": "PAYMENT", "amount_rupees": "100"},
        ).json()
        pg_pay_tx = client_a.post(
            "/api/r3/transactions",
            headers=headers_a,
            json={
                "customer_id": pg_bc["id"],
                "tx_type": "PAYMENT",
                "amount_paise": 10000,
                "client_tx_id": pg_pay_pv["client_tx_id"],
                "confirmation_token": pg_pay_pv["confirmation_token"],
            },
        ).json()
        pg_rev_ok_pv = client_a.post(
            f"/api/r3/transactions/{pg_pay_tx['id']}/reverse/preview",
            headers=headers_a,
            json={"reason": "PG cap reversal"},
        )
        assert pg_rev_ok_pv.status_code == 200
        pg_rev_ok_d = pg_rev_ok_pv.json()
        assert (
            client_a.post(
                f"/api/r3/transactions/{pg_pay_tx['id']}/reverse",
                headers=headers_a,
                json={"reason": "PG cap reversal", "client_tx_id": pg_rev_ok_d["client_tx_id"], "confirmation_token": pg_rev_ok_d["confirmation_token"]},
            ).status_code
            == 201
        )
        assert client_a.get(f"/api/r3/customers/{pg_bc['id']}", headers=headers_a).json()["customer"]["balance_paise"] == MAX_CUSTOMER_BALANCE_PAISE

        pg_pay2_pv = client_a.post(
            "/api/r3/transactions/preview",
            headers=headers_a,
            json={"customer_id": pg_bc["id"], "tx_type": "PAYMENT", "amount_rupees": "500"},
        ).json()
        pg_pay2_tx = client_a.post(
            "/api/r3/transactions",
            headers=headers_a,
            json={
                "customer_id": pg_bc["id"],
                "tx_type": "PAYMENT",
                "amount_paise": 50000,
                "client_tx_id": pg_pay2_pv["client_tx_id"],
                "confirmation_token": pg_pay2_pv["confirmation_token"],
            },
        ).json()
        pg_refill_pv = client_a.post(
            "/api/r3/transactions/preview",
            headers=headers_a,
            json={"customer_id": pg_bc["id"], "tx_type": "CREDIT", "amount_rupees": "500"},
        ).json()
        assert (
            client_a.post(
                "/api/r3/transactions",
                headers=headers_a,
                json={
                    "customer_id": pg_bc["id"],
                    "tx_type": "CREDIT",
                    "amount_paise": 50000,
                    "client_tx_id": pg_refill_pv["client_tx_id"],
                    "confirmation_token": pg_refill_pv["confirmation_token"],
                },
            ).status_code
            == 201
        )
        assert (
            client_a.post(
                f"/api/r3/transactions/{pg_pay2_tx['id']}/reverse/preview",
                headers=headers_a,
                json={"reason": "Exceeds cap"},
            ).status_code
            == 400
        )
        assert client_a.get(f"/api/r3/customers/{pg_bc['id']}", headers=headers_a).json()["customer"]["balance_paise"] == MAX_CUSTOMER_BALANCE_PAISE


@pytest.mark.postgres
def test_postgres_r3_team_invitations_rbac_and_revocation(tmp_path: Path) -> None:
    """Verify Phase 5 migration 0005, invitation constraints, concurrent acceptance, RBAC, and PG revocation."""
    cfg = _pg_config()
    engine = create_db_engine(cfg)
    acfg = Config("alembic.ini")
    acfg.set_main_option("sqlalchemy.url", cfg.database_url)
    command.upgrade(acfg, "head")

    auth_cfg = get_auth_config(
        env="test",
        auth_secret="pg-test-auth-secret-32-chars-min-001",
        otp_secret="pg-test-otp-secret-32-chars-min-0002",
        refresh_secret="pg-test-refresh-secret-32-chars-0003",
        allow_simulated_otp=True,
        legacy_routes_enabled=False,
    )
    provider = SimulatedDevOtpProvider(expose_preview=False)
    app = create_app(seed_demo=False, auth_config=auth_cfg, otp_provider=provider)

    with TestClient(app) as owner_c, TestClient(app) as emp_c:
        r_own = owner_c.post(
            "/api/auth/register/request-otp",
            json={
                "phone": "9888855551",
                "shop_name": "PG Team Shop",
                "location": "Hyderabad",
                "preferred_language": "en-IN",
                "terms_accepted": True,
            },
        )
        assert r_own.status_code == 200
        v_own = owner_c.post(
            "/api/auth/register/verify-otp",
            json={
                "challenge_id": r_own.json()["challenge_id"],
                "phone": "9888855551",
                "otp": provider.get_latest_for_test("+919888855551", "REGISTER"),
            },
        )
        assert v_own.status_code in (200, 201)
        tok_own = v_own.json()["access_token"]
        shop_id = v_own.json()["active_shop_id"]
        own_hdr = {
            "Authorization": f"Bearer {tok_own}",
            "X-Shop-Id": str(shop_id),
            "X-Shop-Context-Version": str(v_own.json().get("shop_context_version", 1)),
        }

        inv = owner_c.post(
            "/api/r3/team/invitations",
            headers=own_hdr,
            json={"employee_name": "PG Employee", "phone": "9888855552"},
        )
        assert inv.status_code == 201
        inv_id = inv.json()["id"]

        # Partial unique index prevents duplicate pending invite
        assert (
            owner_c.post(
                "/api/r3/team/invitations",
                headers=own_hdr,
                json={"employee_name": "PG Employee Dup", "phone": "9888855552"},
            ).status_code
            == 409
        )

        # Employee joins via OTP
        jr = emp_c.post("/api/auth/join/request-otp", json={"phone": "9888855552"})
        assert jr.status_code == 200
        jv = emp_c.post(
            "/api/auth/join/verify-otp",
            json={
                "challenge_id": jr.json()["challenge_id"],
                "phone": "9888855552",
                "otp": provider.get_latest_for_test("+919888855552", "JOIN_INVITE"),
            },
        )
        assert jv.status_code == 200
        emp_tok = jv.json()["access_token"]

        # Concurrent invitation acceptance on PostgreSQL
        def _pg_accept():
            with TestClient(app) as c:
                return c.post(
                    f"/api/r3/invitations/{inv_id}/accept",
                    headers={"Authorization": f"Bearer {emp_tok}"},
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            acc = list(pool.map(lambda _: _pg_accept(), range(2)))
        assert sorted(r.status_code for r in acc) == [200, 409]
        mem_id = next(r.json()["membership_id"] for r in acc if r.status_code == 200)

        sel = emp_c.post(
            "/api/auth/select-shop",
            headers={"Authorization": f"Bearer {emp_tok}"},
            json={"shop_id": shop_id},
        )
        assert sel.status_code == 200
        emp_hdr = {
            "Authorization": f"Bearer {sel.json()['access_token']}",
            "X-Shop-Id": str(shop_id),
            "X-Shop-Context-Version": str(sel.json().get("shop_context_version", 1)),
        }

        # Employee blocked from team & settings
        assert emp_c.get("/api/r3/team", headers=emp_hdr).status_code == 403
        assert (
            emp_c.patch(
                "/api/r3/settings",
                headers=emp_hdr,
                json={"name": "Nope"},
            ).status_code
            == 403
        )

        # Concurrent deactivation vs credit commit on PostgreSQL
        cid = emp_c.post(
            "/api/r3/customers",
            headers=emp_hdr,
            json={"name": "PG Team Cust", "phone": "9888855553"},
        ).json()["id"]
        prev = emp_c.post(
            "/api/r3/transactions/preview",
            headers=emp_hdr,
            json={"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": 120},
        ).json()

        def _pg_deact():
            with TestClient(app) as c:
                return c.post(f"/api/r3/team/members/{mem_id}/deactivate", headers=own_hdr)

        def _pg_tx():
            with TestClient(app) as c:
                return c.post(
                    "/api/r3/transactions",
                    headers=emp_hdr,
                    json={
                        "customer_id": cid,
                        "tx_type": "CREDIT",
                        "amount_paise": 12000,
                        "client_tx_id": prev["client_tx_id"],
                        "confirmation_token": prev["confirmation_token"],
                    },
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            fd = pool.submit(_pg_deact)
            ft = pool.submit(_pg_tx)
            rd = fd.result()
            rt = ft.result()

        assert rd.status_code == 200
        assert rt.status_code in (201, 403, 409)
        if rt.status_code == 201:
            assert rt.json()["created_by_name"] == "PG Employee"
        assert emp_c.get("/api/r3/dashboard", headers=emp_hdr).status_code == 403

        # DEF-P19-014 / DEF-CI-006: Exercise voice CREATE_CUSTOMER with distinct names (avoiding fuzzy collision with "PG Team Cust")
        pg_vc_pv = owner_c.post(
            "/api/r3/voice/parse",
            headers=own_hdr,
            json={"transcript": "Add a new customer named Karthik Rao.", "language": "en-IN"},
        )
        assert pg_vc_pv.status_code == 200, pg_vc_pv.text
        pg_vc = pg_vc_pv.json()
        assert pg_vc["can_commit"] is True and pg_vc["confirmation_token"], {
            "intent": pg_vc.get("intent"),
            "parsed": pg_vc.get("parsed"),
            "can_commit": pg_vc.get("can_commit"),
            "has_token": bool(pg_vc.get("confirmation_token")),
            "assistant_reply": pg_vc.get("assistant_reply"),
        }

        def _pg_vc_commit():
            with TestClient(app) as c:
                return c.post(
                    "/api/r3/voice/create-customer",
                    headers=own_hdr,
                    json={
                        "name": "Karthik Rao",
                        "preferred_language": "en-IN",
                        "client_tx_id": pg_vc["client_tx_id"],
                        "confirmation_token": pg_vc["confirmation_token"],
                    },
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            v1 = pool.submit(_pg_vc_commit)
            v2 = pool.submit(_pg_vc_commit)
            rv1, rv2 = v1.result(), v2.result()
        assert sorted([rv1.status_code, rv2.status_code]) == [200, 201]

        pg_d1 = owner_c.post(
            "/api/r3/voice/parse",
            headers=own_hdr,
            json={"transcript": "Add a new customer named Bhavana Devi.", "language": "en-IN"},
        ).json()
        pg_d2 = owner_c.post(
            "/api/r3/voice/parse",
            headers=own_hdr,
            json={"transcript": "Add a new customer named Bhavana Devi.", "language": "en-IN"},
        ).json()
        assert pg_d1["can_commit"] is True and pg_d2["can_commit"] is True
        pg_dup_bar = threading.Barrier(2)

        def _pg_dup_commit(pv_obj: dict):
            pg_dup_bar.wait(timeout=5.0)
            with TestClient(app) as c:
                return c.post(
                    "/api/r3/voice/create-customer",
                    headers=own_hdr,
                    json={
                        "name": "Bhavana Devi",
                        "preferred_language": "en-IN",
                        "client_tx_id": pv_obj["client_tx_id"],
                        "confirmation_token": pv_obj["confirmation_token"],
                    },
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            df1 = pool.submit(_pg_dup_commit, pg_d1)
            df2 = pool.submit(_pg_dup_commit, pg_d2)
            dr1, dr2 = df1.result(), df2.result()
        assert sorted([dr1.status_code, dr2.status_code]) == [201, 409]

        # Batch 1 Manual SMS Reminder workflow & concurrent catch-up on PostgreSQL
        pg_sms_cust = owner_c.post(
            "/api/r3/customers",
            headers=own_hdr,
            json={"name": "PG Manual SMS", "phone": "9876543888", "preferred_language": "te-IN", "sms_opted_in": True},
        )
        assert pg_sms_cust.status_code == 201
        pg_sms_cid = pg_sms_cust.json()["id"]
        pg_sms_cr = owner_c.post(
            "/api/r3/transactions/preview",
            headers=own_hdr,
            json={"customer_id": pg_sms_cid, "tx_type": "CREDIT", "amount_rupees": "300"},
        ).json()
        assert owner_c.post(
            "/api/r3/transactions",
            headers=own_hdr,
            json={
                "customer_id": pg_sms_cid,
                "tx_type": "CREDIT",
                "amount_paise": 30000,
                "client_tx_id": pg_sms_cr["client_tx_id"],
                "confirmation_token": pg_sms_cr["confirmation_token"],
            },
        ).status_code == 201
        assert owner_c.patch(
            "/api/r3/reminders/settings",
            headers=own_hdr,
            json={"auto_reminders_enabled": True, "reminder_sms_enabled": True, "reminder_mode": "MANUAL_SMS"},
        ).status_code == 200

        pg_cu_bar = threading.Barrier(2)

        def _pg_cu():
            pg_cu_bar.wait(timeout=5.0)
            with TestClient(app) as c:
                return c.post("/api/r3/reminders/manual/catchup", headers=own_hdr, json={})

        with ThreadPoolExecutor(max_workers=2) as pool:
            cf1 = pool.submit(_pg_cu)
            cf2 = pool.submit(_pg_cu)
            cr1, cr2 = cf1.result(), cf2.result()
        assert cr1.status_code == 200 and cr2.status_code == 200
        prep_pg = owner_c.post(f"/api/r3/reminders/manual/customers/{pg_sms_cid}/prepare", headers=own_hdr, json={})
        assert prep_pg.status_code == 200
        pg_log_id = prep_pg.json()["log_id"]
        assert owner_c.post(f"/api/r3/reminders/manual/{pg_log_id}/handoff", headers=own_hdr, json={"expected_balance_paise": 30000}).status_code == 200
        sent_pg = owner_c.post(f"/api/r3/reminders/manual/{pg_log_id}/mark-sent", headers=own_hdr)
        assert sent_pg.status_code == 200 and sent_pg.json()["status"] == "USER_REPORTED_SENT"

        # DEF-B2-001 / DEF-B2-004 / DEF-B2-006 / DEF-CI-007:
        # PostgreSQL copy authorization & real FOR UPDATE lock-wait revalidation (proven via pg_blocking_pids)
        pg_lock_cust = owner_c.post(
            "/api/r3/customers",
            headers=own_hdr,
            json={"name": "PG Lock SMS", "phone": "9876543889", "preferred_language": "en-IN", "sms_opted_in": True},
        )
        assert pg_lock_cust.status_code == 201
        pg_lock_cid = pg_lock_cust.json()["id"]
        pg_lock_cr = owner_c.post(
            "/api/r3/transactions/preview",
            headers=own_hdr,
            json={"customer_id": pg_lock_cid, "tx_type": "CREDIT", "amount_rupees": "250"},
        ).json()
        assert owner_c.post(
            "/api/r3/transactions",
            headers=own_hdr,
            json={
                "customer_id": pg_lock_cid,
                "tx_type": "CREDIT",
                "amount_paise": 25000,
                "client_tx_id": pg_lock_cr["client_tx_id"],
                "confirmation_token": pg_lock_cr["confirmation_token"],
            },
        ).status_code == 201
        prep_lock = owner_c.post(f"/api/r3/reminders/manual/customers/{pg_lock_cid}/prepare", headers=own_hdr, json={})
        assert prep_lock.status_code == 200
        assert prep_lock.json()["planned_amount_paise"] == 25000
        pg_lock_log_id = prep_lock.json()["log_id"]
        prep_msg_250 = prep_lock.json()["message_text"]
        cp_pg = owner_c.post(
            f"/api/r3/reminders/manual/{pg_lock_log_id}/copy",
            headers=own_hdr,
            json={"expected_balance_paise": 25000, "expected_message_text": prep_msg_250},
        )
        assert cp_pg.status_code == 200 and cp_pg.json()["status"] == "PREPARED"

        # Hold FOR UPDATE on Customer row in one PG session, wait until pg_blocking_pids proves
        # the concurrent /copy request is blocked on this lock, then commit +5000 paise CREDIT.
        import time as _time
        pg_engine = create_db_engine(_pg_config())
        pg_sf = create_session_factory(pg_engine)
        lock_acquired = threading.Event()
        release_lock = threading.Event()
        holder_pid_box: list[int] = []
        blocked_observed = False

        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                def _locked_holder() -> None:
                    with pg_sf() as ls:
                        pid = int(ls.execute(text("SELECT pg_backend_pid()")).scalar_one())
                        holder_pid_box.append(pid)
                        ls.execute(
                            text("SELECT id FROM customers WHERE id = :cid FOR UPDATE"),
                            {"cid": pg_lock_cid},
                        )
                        lock_acquired.set()
                        assert release_lock.wait(timeout=10.0), "Timed out waiting for blocked /copy observer"
                        ls.execute(
                            text(
                                "INSERT INTO transactions "
                                "(shop_id, customer_id, client_tx_id, tx_type, amount_paise, note, source, created_at) "
                                "VALUES (:sid, :cid, :ctx, 'CREDIT', 5000, 'lock wait add', 'manual', NOW())"
                            ),
                            {"sid": shop_id, "cid": pg_lock_cid, "ctx": "pg-lock-wait-5000"},
                        )
                        ls.commit()

                def _concurrent_copy():
                    with TestClient(app) as c:
                        return c.post(
                            f"/api/r3/reminders/manual/{pg_lock_log_id}/copy",
                            headers=own_hdr,
                            json={"expected_balance_paise": 25000, "expected_message_text": prep_msg_250},
                        )

                fut_holder = pool.submit(_locked_holder)
                assert lock_acquired.wait(timeout=5.0)
                holder_pid = holder_pid_box[0]
                fut_copy = pool.submit(_concurrent_copy)

                deadline = _time.monotonic() + 5.0
                while _time.monotonic() < deadline:
                    with pg_sf() as obs:
                        waiters = obs.execute(
                            text(
                                "SELECT pid FROM pg_stat_activity "
                                "WHERE state = 'active' AND :hpid = ANY(pg_blocking_pids(pid))"
                            ),
                            {"hpid": holder_pid},
                        ).fetchall()
                        if waiters:
                            blocked_observed = True
                            break
                    _time.sleep(0.02)

                release_lock.set()
                fut_holder.result(timeout=10.0)
                cp_wait = fut_copy.result(timeout=10.0)
        finally:
            release_lock.set()
            pg_engine.dispose()

        assert blocked_observed is True, "Expected /copy request to block on Customer FOR UPDATE lock"
        assert cp_wait.status_code == 409, cp_wait.text
        cp_detail = (cp_wait.json().get("detail") or "").lower()
        assert "changed" in cp_detail or "stale" in cp_detail, cp_wait.text

        # Verify balance is now 30000 paise, exactly 2 transactions exist, reminder was not marked sent,
        # and fresh 30000 prepare+copy succeeds
        cust_300 = owner_c.get(f"/api/r3/customers/{pg_lock_cid}", headers=own_hdr)
        assert cust_300.status_code == 200, cust_300.text
        cust_300_body = cust_300.json()
        assert cust_300_body["customer"]["balance_paise"] == 30000, cust_300_body
        assert cust_300_body["total_transactions"] == 2, cust_300_body
        prep_300 = owner_c.post(f"/api/r3/reminders/manual/customers/{pg_lock_cid}/prepare", headers=own_hdr, json={})
        assert prep_300.status_code == 200, prep_300.text
        assert prep_300.json()["status"] == "PREPARED"
        assert prep_300.json()["planned_amount_paise"] == 30000
        assert "300" in prep_300.json()["message_text"]
        cp_300 = owner_c.post(
            f"/api/r3/reminders/manual/{pg_lock_log_id}/copy",
            headers=own_hdr,
            json={"expected_balance_paise": 30000, "expected_message_text": prep_300.json()["message_text"]},
        )
        assert cp_300.status_code == 200 and cp_300.json()["status"] == "PREPARED"
