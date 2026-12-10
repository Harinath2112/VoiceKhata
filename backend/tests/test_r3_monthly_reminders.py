"""Phase 14 automated tests for Automatic Monthly Reminders, Eligibility, Concurrency & Retries."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from backend.auth.config import get_auth_config
from backend.auth.otp_provider import SimulatedDevOtpProvider
from backend.db.config import get_database_config
from backend.db.models import Customer, ReminderDeliveryLog, ShopMembership, utc_now
from backend.db.session import create_db_engine, create_session_factory
from backend.main import create_app
from backend.modules.r3_reminders.__main__ import main as cli_main
from backend.modules.r3_reminders.engine import MonthlyReminderEngine
from backend.modules.r3_reminders.providers import DeliveryOutcome
from backend.modules.r3_reminders.scheduler import (
    compute_month_schedule_utc,
    compute_next_scheduled_run,
    evaluate_due_monthly_period,
)
from backend.modules.r3_reminders.templates import render_reminder_message


def _make_app(tmp_path: Path, name: str = "r3_p14.db"):
    db_file = tmp_path / name
    auth_cfg = get_auth_config(
        env="test",
        auth_secret="test-auth-secret-32-chars-minimum-12",
        otp_secret="test-otp-secret-32-chars-minimum-012",
        refresh_secret="test-refresh-secret-32-chars-min-012",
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
    return app, provider, db_file


def _register_owner(
    client: TestClient,
    provider: SimulatedDevOtpProvider,
    phone: str,
    shop_name: str,
) -> tuple[dict[str, str], int, int]:
    r1 = client.post(
        "/api/auth/register/request-otp",
        json={
            "phone": phone,
            "shop_name": shop_name,
            "location": "Hyderabad",
            "preferred_language": "en-IN",
            "terms_accepted": True,
        },
    )
    assert r1.status_code == 200, r1.text
    otp = provider.get_latest_for_test(f"+91{phone}", "REGISTER")
    assert otp is not None
    v1 = client.post(
        "/api/auth/register/verify-otp",
        json={"challenge_id": r1.json()["challenge_id"], "phone": phone, "otp": otp},
    )
    assert v1.status_code in (200, 201), v1.text
    body = v1.json()
    return (
        {
            "Authorization": f"Bearer {body['access_token']}",
            "X-Shop-Id": str(body["active_shop_id"]),
            "X-Shop-Context-Version": str(body["shop_context_version"]),
        },
        int(body["active_shop_id"]),
        int(body["user"]["id"]),
    )


def _commit_tx(
    client: TestClient,
    headers: dict[str, str],
    customer_id: int,
    tx_type: str,
    amount_rupees: str,
    note: str = "",
) -> dict:
    pv = client.post(
        "/api/r3/transactions/preview",
        headers=headers,
        json={"customer_id": customer_id, "tx_type": tx_type, "amount_rupees": amount_rupees, "note": note},
    )
    assert pv.status_code == 200, pv.text
    pv_body = pv.json()
    cm = client.post(
        "/api/r3/transactions",
        headers=headers,
        json={
            "customer_id": customer_id,
            "tx_type": tx_type,
            "amount_paise": pv_body["amount_paise"],
            "note": note,
            "source": "MANUAL",
            "client_tx_id": pv_body["client_tx_id"],
            "confirmation_token": pv_body["confirmation_token"],
        },
    )
    assert cm.status_code == 201, cm.text
    return cm.json()


def test_p14_monthly_schedule_transitions_leap_year_and_catchup() -> None:
    # IST (+05:30) 2026-01-01 09:00 = 2026-01-01 03:30 UTC
    p_jan, dt_jan = compute_month_schedule_utc(2026, 1, tz_name="Asia/Kolkata", time_hhmm="09:00")
    assert p_jan == "2026-01"
    assert dt_jan == datetime(2026, 1, 1, 3, 30, tzinfo=timezone.utc)

    # Dec -> Jan year rollover: after 2026-12-01 09:00 IST -> next is 2027-01-01 09:00 IST
    np, ndt = compute_next_scheduled_run(
        now_utc=datetime(2026, 12, 1, 4, 0, tzinfo=timezone.utc),
        tz_name="Asia/Kolkata",
        time_hhmm="09:00",
    )
    assert np == "2027-01"
    assert ndt == datetime(2027, 1, 1, 3, 30, tzinfo=timezone.utc)

    # Leap year Feb -> Mar: 2028-02-29 10:00 IST -> next is 2028-03-01 09:00 IST
    np_leap, _ = compute_next_scheduled_run(
        now_utc=datetime(2028, 2, 29, 4, 30, tzinfo=timezone.utc),
        tz_name="Asia/Kolkata",
        time_hhmm="09:00",
    )
    assert np_leap == "2028-03"

    # Bounded 48h catch-up: due at 1st 09:00..3rd 09:00, NOT on 4th
    due_p, _ = evaluate_due_monthly_period(
        now_utc=datetime(2026, 5, 2, 12, 0, tzinfo=timezone.utc),
        tz_name="Asia/Kolkata",
        time_hhmm="09:00",
        catchup_hours=48,
    )
    assert due_p == "2026-05"
    missed_p, _ = evaluate_due_monthly_period(
        now_utc=datetime(2026, 5, 4, 12, 0, tzinfo=timezone.utc),
        tz_name="Asia/Kolkata",
        time_hhmm="09:00",
        catchup_hours=48,
    )
    assert missed_p is None


def test_p14_five_language_templates_and_fallback() -> None:
    for lang, expected_word in (
        ("en-IN", "Namaste"),
        ("hi-IN", "नमस्ते"),
        ("te-IN", "నమస్తే"),
        ("ta-IN", "வணக்கம்"),
        ("kn-IN", "ನಮಸ್ಕಾರ"),
    ):
        wa = render_reminder_message(
            channel="WHATSAPP",
            customer_name="Ramesh",
            shop_name="Sri Lakshmi Kirana",
            balance_paise=125000,
            customer_language=lang,
        )
        sms = render_reminder_message(
            channel="SMS",
            customer_name="Ramesh",
            shop_name="Sri Lakshmi Kirana",
            balance_paise=125000,
            customer_language=lang,
        )
        assert expected_word in wa.text
        assert "₹1,250" in wa.text
        assert expected_word in sms.text
        assert "₹1,250" in sms.text

    # Unsupported language falls back to shop default, then en-IN
    fb = render_reminder_message(
        channel="SMS",
        customer_name="Ramesh",
        shop_name="Kirana",
        balance_paise=50000,
        customer_language="fr-FR",
        shop_default_language="te-IN",
    )
    assert fb.language == "te-IN"


def test_p14_eligibility_consent_revalidation_retries_leases_and_rbac(tmp_path: Path) -> None:
    app, provider, db_file = _make_app(tmp_path, "r3_p14_engine.db")
    with TestClient(app) as client, TestClient(app) as emp_client:
        headers_a, shop_a, owner_uid = _register_owner(client, provider, "9876540001", "Lakshmi Kirana")
        headers_b, shop_b, _ = _register_owner(client, provider, "9876540002", "Other Kirana")
        emp_hdr, _, emp_uid = _register_owner(emp_client, provider, "9876540003", "Emp Temp")

        # Attach employee to shop_a
        engine = create_db_engine(get_database_config(sqlite_path=str(db_file)))
        sf = create_session_factory(engine)
        with sf() as s:
            s.add(ShopMembership(shop_id=shop_a, user_id=emp_uid, role="EMPLOYEE", status="ACTIVE", created_at=utc_now()))
            s.commit()
        sel = emp_client.post(
            "/api/auth/select-shop",
            headers={"Authorization": emp_hdr["Authorization"]},
            json={"shop_id": shop_a},
        ).json()
        emp_a_hdr = {
            "Authorization": f"Bearer {sel['access_token']}",
            "X-Shop-Id": str(shop_a),
            "X-Shop-Context-Version": str(sel["shop_context_version"]),
        }

        # Employee cannot access or update reminder settings / dispatch
        assert emp_client.get("/api/r3/reminders/settings", headers=emp_a_hdr).status_code == 403
        assert emp_client.patch("/api/r3/reminders/settings", headers=emp_a_hdr, json={"auto_reminders_enabled": True}).status_code == 403
        assert emp_client.post("/api/r3/reminders/dispatch", headers=emp_a_hdr, json={"channel": "SMS"}).status_code == 403

        # Owner reminder settings default to auto_reminders_enabled=False
        st0 = client.get("/api/r3/reminders/settings", headers=headers_a).json()
        assert st0["auto_reminders_enabled"] is False
        assert st0["simulation_mode"] is True

        # Enable automatic monthly reminders for shop_a
        st1 = client.patch(
            "/api/r3/reminders/settings",
            headers=headers_a,
            json={"auto_reminders_enabled": True, "reminder_time_local": "09:00"},
        )
        assert st1.status_code == 200
        assert st1.json()["auto_reminders_enabled"] is True

        # Create customers covering eligibility scenarios
        c_both = client.post("/api/r3/customers", headers=headers_a, json={"name": "Ramesh", "phone": "9876501001", "preferred_language": "te-IN"}).json()
        c_sms = client.post("/api/r3/customers", headers=headers_a, json={"name": "Suresh", "phone": "9876501002", "preferred_language": "hi-IN"}).json()
        c_zero = client.post("/api/r3/customers", headers=headers_a, json={"name": "ZeroBal", "phone": "9876501003"}).json()
        c_nophone = client.post("/api/r3/customers", headers=headers_a, json={"name": "NoPhone"}).json()

        _commit_tx(client, headers_a, c_both["id"], "CREDIT", "500", "Credit")
        _commit_tx(client, headers_a, c_sms["id"], "CREDIT", "300", "Credit")
        _commit_tx(client, headers_a, c_zero["id"], "CREDIT", "100", "Credit")
        _commit_tx(client, headers_a, c_zero["id"], "PAYMENT", "100", "Settled")

        assert client.patch(f"/api/r3/customers/{c_both['id']}/consents", headers=headers_a, json={"whatsapp_opted_in": True, "sms_opted_in": True, "expected_phone": "9876501001"}).status_code == 200
        assert client.patch(f"/api/r3/customers/{c_sms['id']}/consents", headers=headers_a, json={"sms_opted_in": True, "expected_phone": "9876501002"}).status_code == 200

        # Summary must NOT double-count c_both's balance (500 + 300 = 800 INR = 80000 paise)
        sum_body = client.get("/api/r3/reminders/summary", headers=headers_a).json()
        assert sum_body["eligible_customers_count"] == 2
        assert sum_body["eligible_whatsapp_jobs_count"] == 1
        assert sum_body["eligible_sms_jobs_count"] == 2
        assert sum_body["total_eligible_outstanding_paise"] == 80000

        # Cross-shop isolation: Shop B sees 0 previews
        assert client.get("/api/r3/reminders/preview", headers=headers_b).json() == []

        # Enqueue & test processing-time revalidation (phone change A->B->A, consent withdrawal, settlement)
        sched_now = datetime(2026, 6, 1, 4, 0, tzinfo=timezone.utc)  # 09:30 IST on 1st June
        fail_attempts = {"SMS": 0}

        def _injector(ch: str, _phone: str, attempt: int):
            if ch == "SMS" and attempt <= 2:
                fail_attempts["SMS"] += 1
                return DeliveryOutcome(False, True, None, "SIM_TEMP", "Transient timeout", True)
            return None

        rem_engine = MonthlyReminderEngine(
            sf, now_fn=lambda: sched_now, failure_injector=_injector
        )
        tick1 = rem_engine.run_scheduler_tick(batch_limit=20)
        # 3 logs enqueued (Ramesh WA + SMS, Suresh SMS):
        # Ramesh WA succeeds (SIMULATED), Ramesh SMS & Suresh SMS fail retryably (RETRY_PENDING)
        assert tick1.logs_enqueued == 3
        assert tick1.logs_simulated == 1
        assert tick1.logs_retried == 2

        # Duplicate scheduler tick while retry_pending is in future -> 0 new logs, 0 claimed
        tick_dup = rem_engine.run_scheduler_tick(batch_limit=20)
        assert tick_dup.logs_enqueued == 0
        assert tick_dup.logs_claimed == 0

        # Settle Suresh's balance before retry + change Ramesh phone A -> B -> A (must cancel Ramesh SMS!)
        _commit_tx(client, headers_a, c_sms["id"], "PAYMENT", "300", "Paid before retry")
        client.patch(f"/api/r3/customers/{c_both['id']}", headers=headers_a, json={"phone": "9876509999"})
        client.patch(f"/api/r3/customers/{c_both['id']}", headers=headers_a, json={"phone": "9876501001"})

        # Advance clock past retry backoff (2 minutes)
        later = sched_now + timedelta(minutes=2)
        rem_engine_2 = MonthlyReminderEngine(sf, now_fn=lambda: later)
        tick2 = rem_engine_2.run_scheduler_tick(batch_limit=20)
        # Suresh SMS -> SKIPPED (settled); Ramesh SMS -> already CANCELLED on phone change
        assert tick2.logs_skipped == 1
        with sf() as s:
            ramesh_sms = (
                s.query(ReminderDeliveryLog)
                .filter(
                    ReminderDeliveryLog.customer_id == c_both["id"],
                    ReminderDeliveryLog.channel == "SMS",
                )
                .one()
            )
            assert ramesh_sms.status == "CANCELLED"

        # Verify CLI entry point runs cleanly on an isolated DB
        cli_db = tmp_path / "cli_p14.db"
        assert cli_main(["--sqlite-path", str(cli_db), "--batch-limit", "10"]) == 0
        engine.dispose()


def test_p14_concurrent_enqueue_claim_stale_lease_and_permanent_failure(tmp_path: Path) -> None:
    app, provider, db_file = _make_app(tmp_path, "r3_p14_conc.db")
    with TestClient(app) as client:
        headers_a, shop_a, _ = _register_owner(client, provider, "9876540010", "Conc Kirana")
        cust = client.post("/api/r3/customers", headers=headers_a, json={"name": "Kiran", "phone": "9876502001"}).json()
        _commit_tx(client, headers_a, cust["id"], "CREDIT", "400", "Bill")
        assert client.patch(
            f"/api/r3/customers/{cust['id']}/consents",
            headers=headers_a,
            json={"whatsapp_opted_in": True, "expected_phone": "9876502001"},
        ).status_code == 200

        engine = create_db_engine(get_database_config(sqlite_path=str(db_file)))
        sf = create_session_factory(engine)
        now = datetime(2026, 7, 1, 4, 0, tzinfo=timezone.utc)

        # Concurrent enqueue -> idempotency creates exactly 1 log
        def _enq():
            e = MonthlyReminderEngine(sf, now_fn=lambda: now)
            return e.enqueue_shop_period(shop_id=shop_a, billing_period="2026-07", scheduled_at_utc=now)

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda _: _enq(), range(2)))

        with sf() as s:
            logs = s.query(ReminderDeliveryLog).filter(ReminderDeliveryLog.shop_id == shop_a).all()
            assert len(logs) == 1
            log_id = logs[0].id

        # Concurrent claim -> only 1 worker wins the claim
        def _claim():
            e = MonthlyReminderEngine(sf, now_fn=lambda: now)
            return e.claim_due_logs(limit=10, shop_id=shop_a, lease_seconds=60)

        with ThreadPoolExecutor(max_workers=2) as pool:
            c_res = list(pool.map(lambda _: _claim(), range(2)))
        total_claimed = sum(len(x) for x in c_res)
        assert total_claimed == 1

        # Simulate worker crash: advance clock past 60s lease -> stale lease is reclaimed and succeeds!
        after_lease = now + timedelta(seconds=90)
        e_rec = MonthlyReminderEngine(sf, now_fn=lambda: after_lease)
        reclaimed = e_rec.claim_due_logs(limit=10, shop_id=shop_a, lease_seconds=60)
        assert len(reclaimed) == 1
        assert reclaimed[0][0] == log_id
        outcome = e_rec.process_claimed_log(log_id=log_id, claim_token=reclaimed[0][1])
        assert outcome == "SIMULATED"

        # Repeated manual API dispatch for same period & channel -> idempotent, still 1 log
        d1 = client.post("/api/r3/reminders/dispatch", headers=headers_a, json={"channel": "WHATSAPP", "billing_period": "2026-07"})
        assert d1.status_code == 200
        with sf() as s:
            assert s.query(ReminderDeliveryLog).filter(ReminderDeliveryLog.shop_id == shop_a).count() == 1
        engine.dispose()


def test_p14_preflight_fencing_regrant_balance_revalidation_and_migration(tmp_path: Path) -> None:
    """Preflight: stale claim fencing, same-second consent regrant, balance revalidation, perm fail, 0005->0006."""
    from alembic import command as alembic_command
    from alembic.config import Config as AlembicConfig
    from backend.db.models import ReminderJob, Shop

    # 1. CLI refuses to run without explicit --sqlite-path or --use-env-db
    try:
        cli_main([])
        raise AssertionError("Expected SystemExit(2)")
    except SystemExit as exc:
        assert exc.code == 2

    # 2. Migration 0005 -> 0006 preserves existing shop/reminder data and defaults auto_reminders_enabled=False
    mig_db = tmp_path / "mig_0005_to_0006.db"
    cfg = get_database_config(sqlite_path=str(mig_db))
    acfg = AlembicConfig(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    acfg.set_main_option("sqlalchemy.url", cfg.database_url)
    alembic_command.upgrade(acfg, "0005_employee_invitations")

    eng_m = create_db_engine(cfg)
    with eng_m.begin() as conn:
        now_str = utc_now().isoformat()
        conn.exec_driver_sql(
            "INSERT INTO shops (name, location, default_language, timezone, status, created_at, updated_at) "
            "VALUES ('Old Shop', 'Hyd', 'en-IN', 'Asia/Kolkata', 'ACTIVE', ?, ?)",
            (now_str, now_str),
        )
        shop_id = conn.exec_driver_sql("SELECT id FROM shops").scalar_one()
        conn.exec_driver_sql(
            "INSERT INTO customers (shop_id, name, normalized_name, phone, preferred_language, is_archived, created_at, updated_at) "
            "VALUES (?, 'OldCust', 'oldcust', '9876500001', 'en-IN', 0, ?, ?)",
            (shop_id, now_str, now_str),
        )
        cust_id = conn.exec_driver_sql("SELECT id FROM customers").scalar_one()
        conn.exec_driver_sql(
            "INSERT INTO reminder_jobs (shop_id, billing_period, scheduled_at, status, retry_count, created_at, updated_at) "
            "VALUES (?, '2026-01', ?, 'COMPLETED', 0, ?, ?)",
            (shop_id, now_str, now_str, now_str),
        )
        job_id = conn.exec_driver_sql("SELECT id FROM reminder_jobs").scalar_one()
        conn.exec_driver_sql(
            "INSERT INTO reminder_delivery_logs (job_id, shop_id, customer_id, channel, billing_period, status, attempt_count, is_simulated, message_text, created_at, updated_at) "
            "VALUES (?, ?, ?, 'WHATSAPP', '2026-01', 'SIMULATED', 1, 1, 'Old msg', ?, ?)",
            (job_id, shop_id, cust_id, now_str, now_str),
        )
    eng_m.dispose()

    alembic_command.upgrade(acfg, "head")
    eng_m2 = create_db_engine(cfg)
    sf_m = create_session_factory(eng_m2)
    with sf_m() as s:
        sh = s.get(Shop, shop_id)
        assert sh is not None and sh.auto_reminders_enabled is False
        old_log = s.query(ReminderDeliveryLog).filter(ReminderDeliveryLog.shop_id == shop_id).one()
        assert old_log.delivery_namespace == "SIMULATION"
        assert old_log.status == "SIMULATED"
        # Coexisting LIVE + SIMULATION rows block unsafe downgrade
        s.add(
            ReminderJob(
                shop_id=shop_id,
                billing_period="2026-01",
                delivery_namespace="LIVE",
                scheduled_at=utc_now(),
                status="PENDING",
            )
        )
        s.commit()
    try:
        alembic_command.downgrade(acfg, "0005_employee_invitations")
        raise AssertionError("Expected RuntimeError when SIMULATION and LIVE rows coexist")
    except RuntimeError:
        pass
    eng_m2.dispose()

    # 3. Stale claim fencing + same-second consent regrant + partial repayment/reversal balance revalidation + perm fail
    app, provider, db_file = _make_app(tmp_path, "r3_p14_preflight.db")
    with TestClient(app) as client:
        headers_a, shop_a, _ = _register_owner(client, provider, "9876540020", "Preflight Kirana")
        c1 = client.post("/api/r3/customers", headers=headers_a, json={"name": "Ramesh", "phone": "9876503001"}).json()
        c2 = client.post("/api/r3/customers", headers=headers_a, json={"name": "Suresh", "phone": "9876503002"}).json()
        tx_cr = _commit_tx(client, headers_a, c1["id"], "CREDIT", "500", "Init")
        _commit_tx(client, headers_a, c2["id"], "CREDIT", "300", "Init2")
        client.patch(f"/api/r3/customers/{c1['id']}/consents", headers=headers_a, json={"whatsapp_opted_in": True, "expected_phone": "9876503001"})
        client.patch(f"/api/r3/customers/{c2['id']}/consents", headers=headers_a, json={"sms_opted_in": True, "expected_phone": "9876503002"})

        eng = create_db_engine(get_database_config(sqlite_path=str(db_file)))
        sf = create_session_factory(eng)
        t0 = datetime(2026, 9, 1, 4, 0, tzinfo=timezone.utc)
        e1 = MonthlyReminderEngine(sf, now_fn=lambda: t0)
        e1.enqueue_shop_period(shop_id=shop_a, billing_period="2026-09", scheduled_at_utc=t0)

        # Partial repayment before processing -> balance revalidated to 30000 paise
        _commit_tx(client, headers_a, c1["id"], "PAYMENT", "200", "Partial")
        # Same-second withdraw + re-grant consent for c2 -> stale queued job MUST be CANCELLED!
        client.patch(f"/api/r3/customers/{c2['id']}/consents", headers=headers_a, json={"sms_opted_in": False})
        client.patch(f"/api/r3/customers/{c2['id']}/consents", headers=headers_a, json={"sms_opted_in": True, "expected_phone": "9876503002"})

        # Worker 1 claims remaining eligible log (c2 was already CANCELLED on withdrawal), then stalls past lease
        claims1 = e1.claim_due_logs(limit=10, shop_id=shop_a, lease_seconds=30)
        assert len(claims1) == 1
        t1 = t0 + timedelta(seconds=60)
        e2 = MonthlyReminderEngine(sf, now_fn=lambda: t1)
        claims2 = e2.claim_due_logs(limit=10, shop_id=shop_a, lease_seconds=30)
        assert len(claims2) == 1

        for lid, tok2 in claims2:
            e2.process_claimed_log(log_id=lid, claim_token=tok2)
        # Stale Worker 1 attempts to process with expired tokens -> MUST return IGNORED
        for lid, tok1 in claims1:
            assert e1.process_claimed_log(log_id=lid, claim_token=tok1) == "IGNORED"

        with sf() as s:
            l1 = s.query(ReminderDeliveryLog).filter(ReminderDeliveryLog.customer_id == c1["id"]).one()
            l2 = s.query(ReminderDeliveryLog).filter(ReminderDeliveryLog.customer_id == c2["id"]).one()
            assert l1.status == "SIMULATED"
            assert l1.processed_amount_paise == 30000
            assert l2.status == "CANCELLED"
            assert l2.eligibility_reason == "CONSENT_WITHDRAWN"

        # Permanent failure cannot be retried via API
        c3 = client.post("/api/r3/customers", headers=headers_a, json={"name": "PermFail", "phone": "9876503003"}).json()
        _commit_tx(client, headers_a, c3["id"], "CREDIT", "100", "Bill")
        client.patch(f"/api/r3/customers/{c3['id']}/consents", headers=headers_a, json={"sms_opted_in": True, "expected_phone": "9876503003"})
        e_perm = MonthlyReminderEngine(
            sf,
            now_fn=lambda: t0,
            failure_injector=lambda _ch, _ph, _att: DeliveryOutcome(False, False, None, "PERM_ERR", "Blocked", True),
        )
        e_perm.enqueue_shop_period(shop_id=shop_a, billing_period="2026-10", scheduled_at_utc=t0)
        perm_claims = e_perm.claim_due_logs(limit=10, shop_id=shop_a)
        for lid, tok in perm_claims:
            assert e_perm.process_claimed_log(log_id=lid, claim_token=tok) == "FAILED_PERMANENT"
            assert client.post(f"/api/r3/reminders/logs/{lid}/retry", headers=headers_a).status_code == 400
        eng.dispose()
