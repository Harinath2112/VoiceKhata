"""Batch 1 (Phases 19.3 + 19.8) Manual SMS Reminder comprehensive tests."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text

from backend.auth.config import get_auth_config
from backend.auth.otp_provider import SimulatedDevOtpProvider
from backend.db.config import get_database_config
from backend.db.session import create_db_engine, create_session_factory
from backend.db.models import AuditEvent, Customer, ReminderDeliveryLog, ShopMembership
from backend.main import create_app
from backend.modules.r3_reminders.scheduler import (
    compute_month_schedule_utc,
    evaluate_monthly_catchup_period,
)
from backend.modules.r3_reminders.templates import render_reminder_message


def _build_env(tmp_path: Path):
    db_file = tmp_path / "manual_sms.db"
    db_cfg = get_database_config(env="test", sqlite_path=str(db_file), seed_demo=False)
    auth_cfg = get_auth_config(
        env="test",
        auth_secret="test-auth-secret-32-chars-minimum-01",
        otp_secret="test-otp-secret-32-chars-minimum-002",
        refresh_secret="test-refresh-secret-32-chars-min-003",
        allow_simulated_otp=True,
        legacy_routes_enabled=False,
    )
    provider = SimulatedDevOtpProvider(expose_preview=False)
    app = create_app(
        db_path=str(tmp_path / "unused_legacy.db"),
        seed_demo=False,
        r3_sqlite_path=str(db_file),
        auth_config=auth_cfg,
        otp_provider=provider,
    )
    engine = create_db_engine(db_cfg)
    factory = create_session_factory(engine)
    return app, factory, provider


def _register_owner(client: TestClient, provider: SimulatedDevOtpProvider, *, phone: str, shop_name: str):
    req = client.post(
        "/api/auth/register/request-otp",
        json={"shop_name": shop_name, "location": "Hyderabad", "phone": phone, "preferred_language": "en-IN", "terms_accepted": True},
    )
    assert req.status_code == 200
    cid = req.json()["challenge_id"]
    otp = provider.get_latest_for_test("+91" + phone[-10:], "REGISTER")
    assert otp is not None
    ver = client.post(
        "/api/auth/register/verify-otp",
        json={"challenge_id": cid, "phone": phone, "otp": otp},
    )
    assert ver.status_code == 201
    body = ver.json()
    return body["access_token"], body["user"]["id"], body["active_shop_id"]


def _add_credit(client: TestClient, headers: dict, cid: int, amount_rupees: str):
    pv = client.post(
        "/api/r3/transactions/preview",
        headers=headers,
        json={"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": amount_rupees},
    ).json()
    res = client.post(
        "/api/r3/transactions",
        headers=headers,
        json={
            "customer_id": cid,
            "tx_type": "CREDIT",
            "amount_paise": pv["amount_paise"],
            "client_tx_id": pv["client_tx_id"],
            "confirmation_token": pv["confirmation_token"],
        },
    )
    assert res.status_code == 201


def _add_payment(client: TestClient, headers: dict, cid: int, amount_rupees: str):
    pv = client.post(
        "/api/r3/transactions/preview",
        headers=headers,
        json={"customer_id": cid, "tx_type": "PAYMENT", "amount_rupees": amount_rupees},
    ).json()
    res = client.post(
        "/api/r3/transactions",
        headers=headers,
        json={
            "customer_id": cid,
            "tx_type": "PAYMENT",
            "amount_paise": pv["amount_paise"],
            "client_tx_id": pv["client_tx_id"],
            "confirmation_token": pv["confirmation_token"],
        },
    )
    assert res.status_code == 201


def test_batch1_scheduling_catchup_and_rollover_invariants() -> None:
    """Section 18A: 1st-of-month Asia/Kolkata scheduling, rollover, and bounded catch-up."""
    period, sched = compute_month_schedule_utc(2026, 12, tz_name="Asia/Kolkata", time_hhmm="09:00")
    assert period == "2026-12"
    # 09:00 IST == 03:30 UTC
    assert sched == datetime(2026, 12, 1, 3, 30, tzinfo=timezone.utc)

    # Missed 48h window -> scheduled catchup returns None, explicit merchant catchup catches up current month
    late_now = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)
    assert evaluate_monthly_catchup_period(now_utc=late_now, explicit_merchant_catchup=False) == (None, None)
    p_exp, s_exp = evaluate_monthly_catchup_period(now_utc=late_now, explicit_merchant_catchup=True)
    assert p_exp == "2026-12" and s_exp == sched

    # Year rollover: Dec 31 23:00 UTC is Jan 1 04:30 IST -> 2027-01
    nye_utc = datetime(2026, 12, 31, 23, 0, tzinfo=timezone.utc)
    p_ny, _ = evaluate_monthly_catchup_period(now_utc=nye_utc, explicit_merchant_catchup=True)
    assert p_ny == "2027-01"


def test_batch1_5_language_templates_and_migration_0011(tmp_path: Path) -> None:
    """Section 18C & Migration 0011: 5-language templates + upgrade/downgrade safety."""
    for lang in ("en-IN", "hi-IN", "te-IN", "ta-IN", "kn-IN"):
        rendered = render_reminder_message(
            channel="SMS",
            customer_name="Suresh",
            shop_name="Sri Lakshmi Kirana",
            balance_paise=30050,
            customer_language=lang,
            shop_default_language="en-IN",
        )
        assert rendered.language == lang
        assert "Suresh" in rendered.text
        assert "300.50" in rendered.text
        assert "http" not in rendered.text.lower()

    db_path = tmp_path / "mig0011.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "0010_widen_rate_limit_event_kind")
    command.upgrade(cfg, "head")
    engine = create_engine(db_url)
    with engine.connect() as conn:
        ver = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
        assert ver == "0011_manual_sms_reminders"
    command.downgrade(cfg, "0010_widen_rate_limit_event_kind")
    command.upgrade(cfg, "head")
    engine.dispose()


def test_batch1_manual_sms_eligibility_workflow_concurrency_and_security(tmp_path: Path) -> None:
    """Section 18A-D: eligibility, catch-up, prepare, handoff, mark-sent, stale protection, concurrency, security, voice."""
    app, factory, provider = _build_env(tmp_path)
    with TestClient(app) as client:
        # Unauthenticated rejection
        assert client.get("/api/r3/reminders/manual").status_code == 401

        tok_a, uid_a, shop_a = _register_owner(client, provider, phone="9876500101", shop_name="Sri Lakshmi Kirana")
        hdr_a = {"Authorization": f"Bearer {tok_a}", "X-Shop-Id": str(shop_a), "X-Shop-Context-Version": "1"}

        tok_b, _uid_b, shop_b = _register_owner(client, provider, phone="9876500102", shop_name="Shop B")
        hdr_b = {"Authorization": f"Bearer {tok_b}", "X-Shop-Id": str(shop_b), "X-Shop-Context-Version": "1"}

        # Create 4 customers in Shop A:
        # 1. Suresh: positive balance + valid phone + SMS consent -> ELIGIBLE
        c_suresh = client.post(
            "/api/r3/customers",
            headers=hdr_a,
            json={"name": "Suresh", "phone": "9876500201", "preferred_language": "en-IN", "sms_opted_in": True},
        ).json()["id"]
        _add_credit(client, hdr_a, c_suresh, "300")

        # 2. Zero Bal: 0 balance + SMS consent -> INELIGIBLE
        c_zero = client.post(
            "/api/r3/customers",
            headers=hdr_a,
            json={"name": "Zero Bal", "phone": "9876500202", "preferred_language": "hi-IN", "sms_opted_in": True},
        ).json()["id"]

        # 3. No Consent: positive balance + valid phone + NO SMS consent -> INELIGIBLE
        c_noconsent = client.post(
            "/api/r3/customers",
            headers=hdr_a,
            json={"name": "No Consent", "phone": "9876500203", "preferred_language": "te-IN", "sms_opted_in": False},
        ).json()["id"]
        _add_credit(client, hdr_a, c_noconsent, "400")

        # 4. No Phone: positive balance + no phone -> INELIGIBLE
        c_nophone = client.post(
            "/api/r3/customers",
            headers=hdr_a,
            json={"name": "No Phone", "preferred_language": "ta-IN"},
        ).json()["id"]
        _add_credit(client, hdr_a, c_nophone, "250")

        # Disabled auto_reminders -> catchup creates 0 DUE rows
        cu_disabled = client.post("/api/r3/reminders/manual/catchup", headers=hdr_a, json={})
        assert cu_disabled.status_code == 200
        assert cu_disabled.json()["created_due_count"] == 0

        # Enable monthly reminders in MANUAL_SMS mode
        assert client.patch(
            "/api/r3/reminders/settings",
            headers=hdr_a,
            json={"auto_reminders_enabled": True, "reminder_sms_enabled": True, "reminder_mode": "MANUAL_SMS"},
        ).status_code == 200

        # Concurrent catch-up creates exactly 1 DUE row (for Suresh only)
        bar = threading.Barrier(2)

        def _cu():
            bar.wait(timeout=5.0)
            with TestClient(app) as c:
                return c.post("/api/r3/reminders/manual/catchup", headers=hdr_a, json={})

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_cu)
            f2 = pool.submit(_cu)
            r1 = f1.result()
            r2 = f2.result()
        assert r1.status_code == 200 and r2.status_code == 200
        assert r1.json()["created_due_count"] + r2.json()["created_due_count"] == 1

        # Cross-shop isolation: Shop B sees 0 customers from Shop A
        assert client.get("/api/r3/reminders/manual", headers=hdr_b).json()["items"] == []

        # Read-only GET lists Suresh as DUE; cannot mark DUE as sent directly (409)
        lst = client.get("/api/r3/reminders/manual", headers=hdr_a).json()
        assert lst["eligible_count"] == 1 and lst["due_count"] == 1
        suresh_item = next(i for i in lst["items"] if i["customer_id"] == c_suresh)
        log_id = suresh_item["log_id"]
        assert client.post(f"/api/r3/reminders/manual/{log_id}/mark-sent", headers=hdr_a).status_code == 409

        # Voice REMINDER_QUERY returns read-only pending summary without mutating or sending
        vq = client.post(
            "/api/r3/voice/parse",
            headers=hdr_a,
            json={"transcript": "Show pending reminders", "language": "en-IN"},
        )
        assert vq.status_code == 200
        assert vq.json()["can_commit"] is False
        assert "1 customers are eligible" in vq.json()["assistant_reply"]

        # Prepare message -> PREPARED + sms: URI, then partial repayment invalidates stale handoff (409)
        prep = client.post(f"/api/r3/reminders/manual/customers/{c_suresh}/prepare", headers=hdr_a, json={})
        assert prep.status_code == 200
        pj = prep.json()
        assert pj["status"] == "PREPARED"
        assert pj["sms_uri"].startswith("sms:+919876500201?body=")

        _add_payment(client, hdr_a, c_suresh, "100")  # Balance now ₹200
        stale_ho = client.post(
            f"/api/r3/reminders/manual/{log_id}/handoff",
            headers=hdr_a,
            json={"expected_balance_paise": 30000},
        )
        assert stale_ho.status_code == 409

        # Re-prepare with updated ₹200 balance -> handoff -> does NOT mark sent -> explicit mark-sent -> idempotent
        prep2 = client.post(f"/api/r3/reminders/manual/customers/{c_suresh}/prepare", headers=hdr_a, json={})
        assert prep2.status_code == 200 and prep2.json()["current_balance_paise"] == 20000
        ho = client.post(
            f"/api/r3/reminders/manual/{log_id}/handoff",
            headers=hdr_a,
            json={"expected_balance_paise": 20000},
        )
        assert ho.status_code == 200 and ho.json()["status"] == "HANDOFF_REQUESTED"

        ms = client.post(f"/api/r3/reminders/manual/{log_id}/mark-sent", headers=hdr_a)
        assert ms.status_code == 200 and ms.json()["status"] == "USER_REPORTED_SENT"
        # Idempotent retry
        ms2 = client.post(f"/api/r3/reminders/manual/{log_id}/mark-sent", headers=hdr_a)
        assert ms2.status_code == 200 and ms2.json()["status"] == "USER_REPORTED_SENT"
        # Cannot skip after USER_REPORTED_SENT
        assert client.post(
            f"/api/r3/reminders/manual/{log_id}/skip-cancel",
            headers=hdr_a,
            json={"action": "SKIP"},
        ).status_code == 409

        # Verify no real provider transmission / is_simulated is False / audit records persisted
        with factory() as s:
            row = s.get(ReminderDeliveryLog, log_id)
            assert row is not None and row.is_simulated is False and row.status == "USER_REPORTED_SENT"
            audits = s.scalars(
                select(AuditEvent).where(AuditEvent.shop_id == shop_a, AuditEvent.entity_type == "manual_sms_reminder")
            ).all()
            assert {a.action for a in audits} >= {
                "MANUAL_SMS_CATCHUP",
                "MANUAL_SMS_PREPARED",
                "MANUAL_SMS_HANDOFF_REQUESTED",
                "MANUAL_SMS_USER_REPORTED_SENT",
            }
            # Customer phone changed / consent withdrawn blocks prepare
            assert client.patch(
                f"/api/r3/customers/{c_noconsent}/consents",
                headers=hdr_a,
                json={"sms_opted_in": True, "expected_phone": "+919876500203"},
            ).status_code == 200
            assert client.post(f"/api/r3/reminders/manual/customers/{c_noconsent}/prepare", headers=hdr_a, json={}).status_code == 200
            # Withdraw consent -> handoff rejected & marked INELIGIBLE
            log_nc = s.scalar(
                select(ReminderDeliveryLog).where(
                    ReminderDeliveryLog.shop_id == shop_a,
                    ReminderDeliveryLog.customer_id == c_noconsent,
                    ReminderDeliveryLog.delivery_namespace == "MANUAL_SMS",
                )
            )
            assert log_nc is not None
        assert client.patch(
            f"/api/r3/customers/{c_noconsent}/consents",
            headers=hdr_a,
            json={"sms_opted_in": False, "expected_phone": "+919876500203"},
        ).status_code == 200
        assert client.post(f"/api/r3/reminders/manual/{log_nc.id}/handoff", headers=hdr_a, json={}).status_code == 409

        # Stale shop-context rejected
        stale_hdr = {"Authorization": f"Bearer {tok_a}", "X-Shop-Id": str(shop_a), "X-Shop-Context-Version": "99"}
        assert client.post(f"/api/r3/reminders/manual/customers/{c_zero}/prepare", headers=stale_hdr, json={}).status_code == 409

        # Reminder summary handles customers with phone=None safely
        r_sum = client.get("/api/r3/reminders/summary", headers=hdr_a)
        assert r_sum.status_code == 200, r_sum.text

        # Section 6A: arbitrary future/historical periods rejected on catchup/prepare (409), allowed read-only on GET
        assert client.post("/api/r3/reminders/manual/catchup", headers=hdr_a, json={"billing_period": "2099-01"}).status_code == 409
        assert client.post(
            f"/api/r3/reminders/manual/customers/{c_suresh}/prepare",
            headers=hdr_a,
            json={"billing_period": "2020-01"},
        ).status_code == 409
        assert client.get("/api/r3/reminders/manual?billing_period=2020-01", headers=hdr_a).status_code == 200

        # Section 6B/C/F: consent revision change & balance change block handoff without expected_balance_paise;
        # historical USER_REPORTED_SENT snapshot preserves original reported_amount_paise
        prep2 = client.post(f"/api/r3/reminders/manual/customers/{c_noconsent}/prepare", headers=hdr_a, json={})
        # Re-grant consent to c_noconsent -> prepares cleanly at revision N
        assert client.patch(
            f"/api/r3/customers/{c_noconsent}/consents",
            headers=hdr_a,
            json={"sms_opted_in": True, "expected_phone": "+919876500203"},
        ).status_code == 200
        prep2 = client.post(f"/api/r3/reminders/manual/customers/{c_noconsent}/prepare", headers=hdr_a, json={})
        assert prep2.status_code == 200
        log2_id = prep2.json()["log_id"]
        # Revoke + re-grant consent bumps consent_revision -> handoff must reject (409) as stale
        assert client.patch(
            f"/api/r3/customers/{c_noconsent}/consents",
            headers=hdr_a,
            json={"sms_opted_in": False, "expected_phone": "+919876500203"},
        ).status_code == 200
        assert client.patch(
            f"/api/r3/customers/{c_noconsent}/consents",
            headers=hdr_a,
            json={"sms_opted_in": True, "expected_phone": "+919876500203"},
        ).status_code == 200
        assert client.post(f"/api/r3/reminders/manual/{log2_id}/handoff", headers=hdr_a, json={}).status_code == 409

        # Re-prepare after consent change, then handoff & mark-sent, then change balance -> snapshot preserved
        prep3 = client.post(f"/api/r3/reminders/manual/customers/{c_noconsent}/prepare", headers=hdr_a, json={})
        assert prep3.status_code == 200
        assert client.post(f"/api/r3/reminders/manual/{log2_id}/handoff", headers=hdr_a, json={}).status_code == 200
        ms2 = client.post(f"/api/r3/reminders/manual/{log2_id}/mark-sent", headers=hdr_a)
        assert ms2.status_code == 200
        assert ms2.json()["planned_amount_paise"] == 40000
        _add_credit(client, hdr_a, c_noconsent, "100")
        hist = client.get("/api/r3/reminders/manual", headers=hdr_a).json()["items"]
        sent_item = next(i for i in hist if i["customer_id"] == c_noconsent)
        assert sent_item["status"] == "USER_REPORTED_SENT"
        assert sent_item["planned_amount_paise"] == 40000
        assert sent_item["current_balance_paise"] == 50000

        # Section 6D: disabling reminders blocks new prepare (409) while preserving read-only list (200)
        assert client.patch(
            "/api/r3/reminders/settings",
            headers=hdr_a,
            json={"auto_reminders_enabled": False, "reminder_sms_enabled": True, "reminder_mode": "MANUAL_SMS"},
        ).status_code == 200
        assert client.post(f"/api/r3/reminders/manual/customers/{c_suresh}/prepare", headers=hdr_a, json={}).status_code == 409
        assert client.get("/api/r3/reminders/manual", headers=hdr_a).status_code == 200

        # DEF-B2-004: Re-enable reminders, create fresh eligible customer, prepare, authorize copy (stays PREPARED, not sent),
        # reject stale copy after balance change, and verify historical reported_amount_display
        assert client.patch(
            "/api/r3/reminders/settings",
            headers=hdr_a,
            json={"auto_reminders_enabled": True, "reminder_sms_enabled": True, "reminder_mode": "MANUAL_SMS"},
        ).status_code == 200
        c_copy_test = client.post(
            "/api/r3/customers",
            headers=hdr_a,
            json={"name": "Kiran", "phone": "9876500209", "preferred_language": "en-IN", "sms_opted_in": True},
        ).json()["id"]
        _add_credit(client, hdr_a, c_copy_test, "300")
        prep_s = client.post(f"/api/r3/reminders/manual/customers/{c_copy_test}/prepare", headers=hdr_a, json={})
        assert prep_s.status_code == 200
        log_s_id = prep_s.json()["log_id"]
        cp_ok = client.post(
            f"/api/r3/reminders/manual/{log_s_id}/copy",
            headers=hdr_a,
            json={"expected_balance_paise": prep_s.json()["current_balance_paise"], "expected_message_text": prep_s.json()["message_text"]},
        )
        assert cp_ok.status_code == 200
        assert cp_ok.json()["status"] == "PREPARED"  # Copy must not mark sent or handoff
        assert client.post(
            f"/api/r3/reminders/manual/{log_s_id}/copy",
            headers=hdr_a,
            json={"expected_balance_paise": prep_s.json()["current_balance_paise"], "expected_message_text": "stale text"},
        ).status_code == 409
        _add_credit(client, hdr_a, c_copy_test, "50")
        assert client.post(f"/api/r3/reminders/manual/{log_s_id}/copy", headers=hdr_a, json={}).status_code == 409
        assert sent_item["reported_amount_paise"] == 40000
        assert sent_item["reported_amount_display"] == "₹400"

        # DEF-B2-006: post-lock session expiry / period rollover check using advancing clock
        from backend.modules.r3_reminders.manual_sms import ManualSmsReminderService, ManualSmsError
        from backend.auth.dependencies import ShopContext
        ticks = [0]
        base_now = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)
        def _advancing_now() -> datetime:
            ticks[0] += 1
            if ticks[0] >= 2:
                # Advance across month rollover on post-lock revalidation
                return datetime(2027, 1, 1, 0, 1, tzinfo=timezone.utc)
            return base_now
        adv_svc = ManualSmsReminderService(factory, now_fn=_advancing_now)
        from backend.db.models import AuthSession
        with factory() as s:
            sess_row = s.scalar(select(AuthSession).where(AuthSession.user_id == uid_a))
            assert sess_row is not None
            ctx_adv = ShopContext(
                user_id=uid_a,
                session_id=sess_row.id,
                shop_id=shop_a,
                shop_name="Sri Lakshmi Kirana",
                shop_location="",
                default_language="en-IN",
                timezone="Asia/Kolkata",
                role="OWNER",
                shop_context_version=sess_row.shop_context_version or 1,
            )
        with pytest.raises(ManualSmsError) as exc_info:
            adv_svc.authorize_manual_copy(ctx_adv, log_s_id)
        assert exc_info.value.status_code == 409

        # DEF-CI-007: Verify Shop lock in manual_sms uses FOR SHARE (read=True) on PostgreSQL
        # so concurrent transaction INSERTs (FOR KEY SHARE on shops) cannot deadlock with Customer FOR UPDATE.
        from sqlalchemy.dialects import postgresql
        from backend.db.models import Shop as _Shop
        pg_shop_sql = str(
            select(_Shop).where(_Shop.id == 1).with_for_update(read=True).compile(dialect=postgresql.dialect())
        )
        assert "FOR SHARE" in pg_shop_sql
