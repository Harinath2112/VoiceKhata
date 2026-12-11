"""Comprehensive offline tests for Phase 16 Financial Reports, Analytics, and Secure Exports."""

from __future__ import annotations

import csv
import io
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.auth import SimulatedDevOtpProvider, get_auth_config
from backend.db.config import get_database_config
from backend.db.models import (
    Customer,
    LedgerTransaction,
    ReminderDeliveryAttempt,
    ReminderDeliveryLog,
    ReminderJob,
    Shop,
    ShopMembership,
    utc_now,
)
from backend.db.session import create_db_engine, create_session_factory
from backend.main import create_app
from backend.modules.r3_reports.date_ranges import ReportDateError, resolve_report_window
from backend.modules.r3_reports.exports import (
    MAX_EXPORT_ROWS,
    ReportExportLimitError,
    build_csv_bytes,
    paise_to_decimal_str,
    sanitize_csv_text,
)


def _make_app(tmp_path: Path, db_name: str = "r3_p16.db"):
    db_file = tmp_path / db_name
    cfg = get_auth_config(
        env="test",
        auth_secret="test-p16-secret-key-at-least-32-chars!!",
        otp_secret="test-p16-otp-secret-32-chars-minimum-1",
        refresh_secret="test-p16-refresh-secret-32-chars-min-1",
        allow_simulated_otp=True,
        legacy_routes_enabled=False,
    )
    provider = SimulatedDevOtpProvider(expose_preview=False)
    app = create_app(
        db_path=str(tmp_path / "legacy.db"),
        seed_demo=False,
        r3_sqlite_path=str(db_file),
        auth_config=cfg,
        otp_provider=provider,
    )
    return app, provider, db_file


def _register_owner(client: TestClient, provider: SimulatedDevOtpProvider, phone: str, shop_name: str) -> tuple[dict[str, str], int, int]:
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
    r = client.post(
        "/api/auth/register/verify-otp",
        json={"challenge_id": r1.json()["challenge_id"], "phone": phone, "otp": otp},
    )
    assert r.status_code in (200, 201), r.text
    body = r.json()
    headers = {
        "Authorization": f"Bearer {body['access_token']}",
        "X-Shop-Id": str(body["active_shop_id"]),
        "X-Shop-Context-Version": str(body["shop_context_version"]),
    }
    return headers, int(body["active_shop_id"]), int(body["user"]["id"])


def test_p16_date_ranges_timezones_dst_leap_year_and_validation() -> None:
    # 2024 leap year Feb + Asia/Kolkata half-open boundaries
    now_mar = datetime(2024, 3, 5, 6, 0, tzinfo=timezone.utc)
    w_last = resolve_report_window(preset="last_month", timezone_name="Asia/Kolkata", now_utc=now_mar)
    assert w_last.start_date.isoformat() == "2024-02-01"
    assert w_last.end_date.isoformat() == "2024-02-29"
    # 2024-02-01 00:00 IST = 2024-01-31 18:30 UTC
    assert w_last.start_utc == datetime(2024, 1, 31, 18, 30, tzinfo=timezone.utc)
    # 2024-03-01 00:00 IST = 2024-02-29 18:30 UTC (half-open end!)
    assert w_last.end_utc_exclusive == datetime(2024, 2, 29, 18, 30, tzinfo=timezone.utc)

    # Monday week boundary & Dec->Jan transition
    now_jan = datetime(2026, 1, 2, 10, 0, tzinfo=timezone.utc)  # Friday in IST
    w_wk = resolve_report_window(preset="this_week", timezone_name="Asia/Kolkata", now_utc=now_jan)
    assert w_wk.start_date.isoformat() == "2025-12-29"  # Monday
    assert w_wk.end_date.isoformat() == "2026-01-02"
    w_ly = resolve_report_window(preset="last_year", timezone_name="Asia/Kolkata", now_utc=now_jan)
    assert w_ly.start_date.isoformat() == "2025-01-01" and w_ly.end_date.isoformat() == "2025-12-31"

    # DST transition timezone (America/New_York spring forward 2026-03-08)
    w_dst = resolve_report_window(
        preset="custom",
        start_date_str="2026-03-08",
        end_date_str="2026-03-08",
        timezone_name="America/New_York",
        now_utc=datetime(2026, 3, 10, 12, 0, tzinfo=timezone.utc),
    )
    assert (w_dst.end_utc_exclusive - w_dst.start_utc) == timedelta(hours=23)

    # Validation failures
    for kwargs in (
        {"preset": "custom", "start_date_str": None, "end_date_str": "2026-01-01"},
        {"preset": "custom", "start_date_str": "2026-02-30", "end_date_str": "2026-03-01"},
        {"preset": "custom", "start_date_str": "2026-03-05", "end_date_str": "2026-03-01"},
        {"preset": "custom", "start_date_str": "2024-01-01", "end_date_str": "2025-06-01"},  # > 366 days
        {"preset": "custom", "start_date_str": "2026-01-01", "end_date_str": "2026-01-10", "now_utc": now_jan},  # future
        {"preset": "today", "timezone_name": "Invalid/Zone"},
    ):
        with pytest.raises(ReportDateError):
            resolve_report_window(**kwargs)


def test_p16_reconciliation_reversals_archived_trends_and_comparisons(tmp_path: Path) -> None:
    app, provider, db_file = _make_app(tmp_path, "p16_recon.db")
    with TestClient(app) as client:
        headers_a, shop_a, uid_a = _register_owner(client, provider, "9876546001", "Kirana Reports")
        headers_b, shop_b, _ = _register_owner(client, provider, "9876546002", "Other Shop")

        engine = create_db_engine(get_database_config(sqlite_path=str(db_file)))
        sf = create_session_factory(engine)

        # Deterministic synthetic fixture:
        # Jan (before Feb period): Ramesh +1000.00 (100000p), Suresh +500.00 (50000p), Archived +200.50 (20050p)
        # Wait: let's test the exact ₹1000 opening + ₹500 credit - ₹300 repayment - ₹100 cr_rev + ₹50 pay_rev = ₹1150 on Shop A!
        # Put Archived customer with +200.50, Settled customer (0), NoTx customer (0).
        # Let's keep Shop A total opening = ₹1000 (Ramesh 79950 + Archived 20050 = 100000p)!
        t_jan_10 = datetime(2026, 1, 10, 10, 0, tzinfo=timezone.utc)
        t_jan_15 = datetime(2026, 1, 15, 10, 0, tzinfo=timezone.utc)
        t_feb_01_start = datetime(2026, 1, 31, 18, 30, tzinfo=timezone.utc)  # exact 2026-02-01 00:00 IST inclusive!
        t_feb_10 = datetime(2026, 2, 10, 8, 0, tzinfo=timezone.utc)
        t_feb_15 = datetime(2026, 2, 15, 8, 0, tzinfo=timezone.utc)
        t_mar_01_excl = datetime(2026, 2, 28, 18, 30, tzinfo=timezone.utc)  # exact 2026-03-01 00:00 IST exclusive!

        with sf() as s:
            ramesh = Customer(shop_id=shop_a, name="Ramesh", normalized_name="ramesh", phone="9876500001", created_at=t_jan_10, updated_at=t_jan_10)
            archived_c = Customer(shop_id=shop_a, name="OldArch", normalized_name="oldarch", phone="9876500002", is_archived=True, created_at=t_jan_10, updated_at=t_jan_10)
            settled_c = Customer(shop_id=shop_a, name="Settled", normalized_name="settled", phone="9876500003", created_at=t_jan_10, updated_at=t_jan_10)
            notx_c = Customer(shop_id=shop_a, name="NoTx", normalized_name="notx", phone="", created_at=t_jan_10, updated_at=t_jan_10)
            shopb_c = Customer(shop_id=shop_b, name="Ramesh", normalized_name="ramesh", phone="9876500001", created_at=t_jan_10, updated_at=t_jan_10)
            s.add_all([ramesh, archived_c, settled_c, notx_c, shopb_c])
            s.flush()

            # Pre-Feb transactions (Opening = 79950 + 20050 = 100000 paise = ₹1,000.00)
            c_jan = LedgerTransaction(shop_id=shop_a, customer_id=ramesh.id, client_tx_id="j1", tx_type="CREDIT", amount_paise=79950, note="Jan Cr", created_at=t_jan_10)
            c_arch = LedgerTransaction(shop_id=shop_a, customer_id=archived_c.id, client_tx_id="j2", tx_type="CREDIT", amount_paise=20050, note="Arch Cr", created_at=t_jan_10)
            c_set1 = LedgerTransaction(shop_id=shop_a, customer_id=settled_c.id, client_tx_id="j3", tx_type="CREDIT", amount_paise=10000, note="Set Cr", created_at=t_jan_10)
            c_set2 = LedgerTransaction(shop_id=shop_a, customer_id=settled_c.id, client_tx_id="j4", tx_type="PAYMENT", amount_paise=10000, note="Set Pay", created_at=t_jan_15)
            # Shop B unrelated tx
            c_b = LedgerTransaction(shop_id=shop_b, customer_id=shopb_c.id, client_tx_id="jb1", tx_type="CREDIT", amount_paise=999900, note="ShopB", created_at=t_feb_10)
            s.add_all([c_jan, c_arch, c_set1, c_set2, c_b])
            s.flush()

            # Feb transactions (exact boundary start + identical timestamps + cross-period reversal of c_jan? No, let's reverse a Feb credit & Feb payment, plus reverse c_jan in Mar!)
            f_cr1 = LedgerTransaction(shop_id=shop_a, customer_id=ramesh.id, client_tx_id="f1", tx_type="CREDIT", amount_paise=50000, note="Feb Cr 500", created_at=t_feb_01_start)
            f_pay1 = LedgerTransaction(shop_id=shop_a, customer_id=ramesh.id, client_tx_id="f2", tx_type="PAYMENT", amount_paise=30000, note="Feb Pay 300", created_at=t_feb_10)
            s.add_all([f_cr1, f_pay1])
            s.flush()
            f_cr_rev = LedgerTransaction(shop_id=shop_a, customer_id=ramesh.id, client_tx_id="f3", tx_type="REVERSAL", amount_paise=10000, reverses_tx_id=f_cr1.id, note="Cr Rev 100", created_at=t_feb_10)
            f_pay_rev = LedgerTransaction(shop_id=shop_a, customer_id=ramesh.id, client_tx_id="f4", tx_type="REVERSAL", amount_paise=5000, reverses_tx_id=f_pay1.id, note="Pay Rev 50", created_at=t_feb_15)
            # March 1 00:00 IST (exclusive to Feb!): reverse ₹200 of Jan credit
            m_rev = LedgerTransaction(shop_id=shop_a, customer_id=ramesh.id, client_tx_id="m1", tx_type="REVERSAL", amount_paise=20000, reverses_tx_id=c_jan.id, note="Mar Rev", created_at=t_mar_01_excl)
            s.add_all([f_cr_rev, f_pay_rev, m_rev])
            s.commit()

        # Check Feb 2026 report: Opening 100000 + 50000 - 30000 - 10000 + 5000 = 115000 (₹1,150.00)!
        # Current outstanding (includes Mar reversal of 20000) = 115000 - 20000 = 95000!
        ov = client.get(
            "/api/r3/reports/overview?preset=custom&start_date=2026-02-01&end_date=2026-02-28&granularity=daily",
            headers=headers_a,
        )
        assert ov.status_code == 200, ov.text
        m = ov.json()["metrics"]
        assert m["opening_balance_paise"] == 100000
        assert m["gross_credit_paise"] == 50000
        assert m["gross_repayments_paise"] == 30000
        assert m["credit_reversals_paise"] == 10000
        assert m["payment_reversals_paise"] == 5000
        assert m["net_credit_paise"] == 40000
        assert m["net_repayments_paise"] == 25000
        assert m["net_balance_movement_paise"] == 15000
        assert m["closing_balance_paise"] == 115000
        assert m["opening_balance_paise"] + m["net_balance_movement_paise"] == m["closing_balance_paise"]
        assert m["current_outstanding_paise"] == 95000
        assert m["archived_with_outstanding_count"] == 1
        assert m["collection_to_credit_ratio_pct"] == "60.00"

        # Trends: 28 daily buckets, zero-activity days carry forward closing balance, bucket totals reconcile!
        tr = client.get(
            "/api/r3/reports/trends?preset=custom&start_date=2026-02-01&end_date=2026-02-28&granularity=daily",
            headers=headers_a,
        ).json()
        assert len(tr["buckets"]) == 28
        assert sum(b["gross_credit_paise"] for b in tr["buckets"]) == 50000
        assert sum(b["gross_repayments_paise"] for b in tr["buckets"]) == 30000
        assert tr["buckets"][-1]["closing_balance_paise"] == 115000
        assert tr["buckets"][1]["closing_balance_paise"] == tr["buckets"][0]["closing_balance_paise"]

        # Customer report totals reconcile with shop totals
        cust_rep = client.get(
            "/api/r3/reports/customers?preset=custom&start_date=2026-02-01&end_date=2026-02-28",
            headers=headers_a,
        ).json()
        assert sum(c["closing_balance_paise"] for c in cust_rep["items"]) == 115000
        assert sum(c["current_outstanding_paise"] for c in cust_rep["items"]) == 95000

        # Balance distribution & ties
        bd = client.get("/api/r3/reports/balance-distribution?preset=custom&start_date=2026-02-01&end_date=2026-02-28", headers=headers_a).json()
        assert bd["total_customers"] == 4
        assert sum(b["customer_count"] for b in bd["bands"]) == 4
        assert bd["total_positive_outstanding_paise"] == 95000


def test_p16_authorization_isolation_reminders_and_csv_security(tmp_path: Path) -> None:
    app, provider, db_file = _make_app(tmp_path, "p16_sec.db")
    with TestClient(app) as client, TestClient(app) as emp_client:
        headers_a, shop_a, _ = _register_owner(client, provider, "9876546011", "Owner Shop")
        headers_b, shop_b, _ = _register_owner(client, provider, "9876546012", "Shop B")
        emp_hdr, _, emp_uid = _register_owner(emp_client, provider, "9876546013", "Emp Temp")

        engine = create_db_engine(get_database_config(sqlite_path=str(db_file)))
        sf = create_session_factory(engine)
        now = utc_now()
        with sf() as s:
            s.add(ShopMembership(shop_id=shop_a, user_id=emp_uid, role="EMPLOYEE", status="ACTIVE", created_at=now))
            # Malicious formula-injection customer name & note, plus Unicode & negative movement
            evil = Customer(
                shop_id=shop_a,
                name='=CMD("calc") రమేష్, "VIP"',
                normalized_name="evil",
                phone="9876500099",
                created_at=now,
                updated_at=now,
            )
            s.add(evil)
            s.flush()
            c_tx = LedgerTransaction(shop_id=shop_a, customer_id=evil.id, client_tx_id="s1", tx_type="CREDIT", amount_paise=15000, note="+SUM(A1:A2)\nline2", created_at=now)
            p_tx = LedgerTransaction(shop_id=shop_a, customer_id=evil.id, client_tx_id="s2", tx_type="PAYMENT", amount_paise=30000, note="@HYPERLINK()", created_at=now)
            s.add_all([c_tx, p_tx])

            # Reminder analytics: 1 SIMULATION log, 1 TEST log with 2 attempts
            job_sim = ReminderJob(shop_id=shop_a, billing_period="2026-12", delivery_namespace="SIMULATION", scheduled_at=now, status="COMPLETED", retry_count=0, created_at=now, updated_at=now)
            job_test = ReminderJob(shop_id=shop_a, billing_period="2026-12", delivery_namespace="TEST", scheduled_at=now, status="COMPLETED", retry_count=0, created_at=now, updated_at=now)
            s.add_all([job_sim, job_test])
            s.flush()
            l_sim = ReminderDeliveryLog(job_id=job_sim.id, shop_id=shop_a, customer_id=evil.id, channel="SMS", billing_period="2026-12", delivery_namespace="SIMULATION", status="SIMULATED", attempt_count=1, message_language="en-IN", template_version="v1", is_simulated=True, message_text="Sim", created_at=now, updated_at=now)
            l_test = ReminderDeliveryLog(job_id=job_test.id, shop_id=shop_a, customer_id=evil.id, channel="WHATSAPP", billing_period="2026-12", delivery_namespace="TEST", status="TEST_COMPLETED", attempt_count=2, message_language="en-IN", template_version="v1", is_simulated=False, message_text="Test", created_at=now, updated_at=now)
            s.add_all([l_sim, l_test])
            s.flush()
            s.add_all([
                ReminderDeliveryAttempt(log_id=l_test.id, shop_id=shop_a, channel="WHATSAPP", delivery_namespace="TEST", attempt_id="att-1", attempt_number=1, provider_name="META_CLOUD_API", started_at=now, status="RETRYABLE_FAILURE", created_at=now),
                ReminderDeliveryAttempt(log_id=l_test.id, shop_id=shop_a, channel="WHATSAPP", delivery_namespace="TEST", attempt_id="att-2", attempt_number=2, provider_name="META_CLOUD_API", started_at=now, status="TEST_COMPLETED", created_at=now),
            ])
            s.commit()
            evil_id = evil.id

        sel = emp_client.post("/api/auth/select-shop", headers={"Authorization": emp_hdr["Authorization"]}, json={"shop_id": shop_a}).json()
        emp_a_hdr = {"Authorization": f"Bearer {sel['access_token']}", "X-Shop-Id": str(shop_a), "X-Shop-Context-Version": str(sel["shop_context_version"])}

        # Employee blocked from reports and exports
        assert emp_client.get("/api/r3/reports/overview", headers=emp_a_hdr).status_code == 403
        assert emp_client.get("/api/r3/reports/export?report_type=balances", headers=emp_a_hdr).status_code == 403
        # Cross-shop customer report denied (404 in Shop B)
        assert client.get(f"/api/r3/reports/customers/{evil_id}", headers=headers_b).status_code == 404

        # Reminder analytics strictly separates SIMULATION vs TEST and logical vs attempts
        rem_rep = client.get("/api/r3/reports/reminders?preset=today", headers=headers_a).json()
        assert rem_rep["live_enabled"] is False
        assert rem_rep["total_logical_reminders"] == 2
        assert rem_rep["total_attempts"] == 2

        # CSV export security & formula neutralization
        exp_tx = client.get("/api/r3/reports/export?report_type=transactions&preset=today", headers=headers_a)
        assert exp_tx.status_code == 200
        assert "text/csv" in exp_tx.headers["content-type"]
        assert exp_tx.headers.get("cache-control") == "no-store"
        assert exp_tx.content.startswith(b"\xef\xbb\xbf")

        parsed = list(csv.reader(io.StringIO(exp_tx.content.decode("utf-8-sig"))))
        assert len(parsed) == 3  # header + 2 tx
        notes = [row[10] for row in parsed[1:]]
        names = [row[3] for row in parsed[1:]]
        signed_inr = [row[6] for row in parsed[1:]]
        assert all(n.startswith("'") for n in names)
        assert all(note.startswith("'") for note in notes)
        assert "-300.00" in signed_inr  # negative numeric value preserved without quote prefix!

        # Direct formula-sanitization and MAX_EXPORT_ROWS checks
        assert sanitize_csv_text("  =1+1") == "'  =1+1"
        assert sanitize_csv_text("\t@SUM()") == "'\t@SUM()"
        assert paise_to_decimal_str(-15000) == "-150.00"
        with pytest.raises(ReportExportLimitError):
            build_csv_bytes(["A"], ([i] for i in range(MAX_EXPORT_ROWS + 1)))


def test_p16_bounded_performance_100_customers_1000_transactions(tmp_path: Path) -> None:
    app, provider, db_file = _make_app(tmp_path, "p16_perf.db")
    with TestClient(app) as client:
        headers_a, shop_a, _ = _register_owner(client, provider, "9876546099", "Perf Shop")
        engine = create_db_engine(get_database_config(sqlite_path=str(db_file)))
        sf = create_session_factory(engine)
        now = utc_now()
        with sf() as s:
            custs = [
                Customer(shop_id=shop_a, name=f"Cust {i}", normalized_name=f"cust {i}", phone=f"98765{i:05d}", created_at=now, updated_at=now)
                for i in range(100)
            ]
            s.add_all(custs)
            s.flush()
            txs = [
                LedgerTransaction(
                    shop_id=shop_a,
                    customer_id=custs[i % 100].id,
                    client_tx_id=f"perf-{i}",
                    tx_type="CREDIT" if i % 3 != 0 else "PAYMENT",
                    amount_paise=10000,
                    note="Perf",
                    created_at=now - timedelta(days=i % 25),
                )
                for i in range(1000)
            ]
            s.add_all(txs)
            s.commit()

        t0 = time.perf_counter()
        ov = client.get("/api/r3/reports/overview?preset=this_month", headers=headers_a)
        t_ov = time.perf_counter() - t0
        assert ov.status_code == 200 and ov.json()["metrics"]["transaction_count"] <= 1000

        t1 = time.perf_counter()
        cu = client.get("/api/r3/reports/customers?preset=this_month&limit=100", headers=headers_a)
        t_cu = time.perf_counter() - t1
        assert cu.status_code == 200 and cu.json()["total_count"] == 100

        t_tr0 = time.perf_counter()
        tr = client.get("/api/r3/reports/trends?preset=this_month&granularity=daily", headers=headers_a)
        t_tr = time.perf_counter() - t_tr0
        assert tr.status_code == 200

        t2 = time.perf_counter()
        ex = client.get("/api/r3/reports/export?report_type=transactions&preset=this_month", headers=headers_a)
        t_ex = time.perf_counter() - t2
        assert ex.status_code == 200
        print(f"PERF_100C_1000TX overview={t_ov:.4f}s customers={t_cu:.4f}s trends={t_tr:.4f}s export={t_ex:.4f}s")
        assert t_ov < 5.0 and t_cu < 5.0 and t_tr < 5.0 and t_ex < 5.0


def test_p16_preflight_snapshot_concurrency_csv_edges_and_stale_context(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    app, provider, db_file = _make_app(tmp_path, "p16_conc.db")
    with TestClient(app) as client:
        headers_a, shop_a, _ = _register_owner(client, provider, "9876546088", "Conc Report Shop")
        cust = client.post("/api/r3/customers", headers=headers_a, json={"name": "Ramesh", "phone": "9876500088"}).json()

        # Unauthenticated and stale shop-context rejected
        assert client.get("/api/r3/reports/overview").status_code == 401
        stale_hdr = {**headers_a, "X-Shop-Context-Version": "999"}
        assert client.get("/api/r3/reports/overview", headers=stale_hdr).status_code == 409

        # Cache-Control: no-store on JSON report responses
        ov0 = client.get("/api/r3/reports/overview?preset=today", headers=headers_a)
        assert ov0.status_code == 200 and ov0.headers.get("cache-control") == "no-store"

        # Concurrent credit commits while overview reports run must always yield internally consistent snapshots
        def _write_credit(idx: int) -> int:
            pv = client.post(
                "/api/r3/transactions/preview",
                headers=headers_a,
                json={"customer_id": cust["id"], "tx_type": "CREDIT", "amount_rupees": "10", "note": f"C{idx}"},
            ).json()
            res = client.post(
                "/api/r3/transactions",
                headers=headers_a,
                json={
                    "customer_id": cust["id"],
                    "tx_type": "CREDIT",
                    "amount_paise": pv["amount_paise"],
                    "note": f"C{idx}",
                    "source": "MANUAL",
                    "client_tx_id": pv["client_tx_id"],
                    "confirmation_token": pv["confirmation_token"],
                },
            )
            return res.status_code

        def _read_ov(_: int) -> dict:
            r = client.get("/api/r3/reports/overview?preset=today", headers=headers_a)
            assert r.status_code == 200
            return r.json()["metrics"]

        with ThreadPoolExecutor(max_workers=4) as pool:
            f_writes = [pool.submit(_write_credit, i) for i in range(4)]
            f_reads = [pool.submit(_read_ov, i) for i in range(4)]
            w_codes = [fw.result() for fw in f_writes]
            assert all(code in (201, 409) for code in w_codes)
            assert any(code == 201 for code in w_codes)
            for fr in f_reads:
                m = fr.result()
                assert m["opening_balance_paise"] + m["net_balance_movement_paise"] == m["closing_balance_paise"]

        # Exact MAX_EXPORT_ROWS boundary (10000 allowed, 10001 rejected) & CR/LF/minus triggers
        ok_csv = build_csv_bytes(["T"], ([i] for i in range(MAX_EXPORT_ROWS)), numeric_columns=frozenset({0}))
        assert ok_csv.startswith(b"\xef\xbb\xbf")
        assert sanitize_csv_text("-1+1") == "'-1+1"
        assert sanitize_csv_text("\r=CMD()") == "'\r=CMD()"
        assert sanitize_csv_text("\n+1") == "'\n+1"
        assert sanitize_csv_text("\uff1d1+1") == "'\uff1d1+1"
        assert sanitize_csv_text("\uff0bSUM(A1)") == "'\uff0bSUM(A1)"
        assert sanitize_csv_text("\u00a0=1+1") == "'\u00a0=1+1"


def test_p16_sqlite_snapshot_isolation_with_barriers(tmp_path: Path) -> None:
    import threading
    from backend.modules.r3_reports.financial_aggregates import (
        begin_consistent_read_snapshot,
        fetch_customer_aggregates,
    )

    db_file = tmp_path / "r3_snap_barriers.db"
    cfg = get_database_config(sqlite_path=str(db_file))
    engine = create_db_engine(cfg)
    from backend.db.models import Base
    Base.metadata.create_all(engine)
    sf = create_session_factory(engine)

    with sf() as s:
        shop = Shop(name="SnapShop", location="Hyd", default_language="en-IN", timezone="Asia/Kolkata", status="ACTIVE")
        s.add(shop)
        s.flush()
        cust = Customer(shop_id=shop.id, name="SnapCust", normalized_name="snapcust", phone="9800011123")
        s.add(cust)
        s.flush()
        t0 = datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc)
        s.add(
            LedgerTransaction(
                shop_id=shop.id,
                customer_id=cust.id,
                client_tx_id="snap-init-1",
                tx_type="CREDIT",
                amount_paise=50000,
                source="manual",
                note="init",
                created_at=t0,
            )
        )
        s.commit()
        shop_id, cust_id = shop.id, cust.id

    b_snap_open = threading.Barrier(2, timeout=5)
    b_writer_committed = threading.Barrier(2, timeout=5)
    snap_start = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
    snap_end = datetime(2026, 6, 2, 0, 0, tzinfo=timezone.utc)
    reader_results: list[int] = []

    def _reader() -> None:
        with sf() as s1:
            begin_consistent_read_snapshot(s1)
            rows1 = fetch_customer_aggregates(
                s1, shop_id=shop_id, start_utc=snap_start, effective_end_utc=snap_end, snapshot_as_of_utc=snap_end
            )
            reader_results.append(sum(r.gross_credit_paise for r in rows1))
            b_snap_open.wait()
            b_writer_committed.wait()
            rows2 = fetch_customer_aggregates(
                s1, shop_id=shop_id, start_utc=snap_start, effective_end_utc=snap_end, snapshot_as_of_utc=snap_end
            )
            reader_results.append(sum(r.gross_credit_paise for r in rows2))

    def _writer() -> None:
        b_snap_open.wait()
        with sf() as s2:
            s2.add(
                LedgerTransaction(
                    shop_id=shop_id,
                    customer_id=cust_id,
                    client_tx_id="snap-concurrent-2",
                    tx_type="CREDIT",
                    amount_paise=25000,
                    source="manual",
                    note="concurrent",
                    created_at=datetime(2026, 6, 1, 11, 0, tzinfo=timezone.utc),
                )
            )
            s2.commit()
        b_writer_committed.wait()

    t_r = threading.Thread(target=_reader)
    t_w = threading.Thread(target=_writer)
    t_r.start()
    t_w.start()
    t_r.join()
    t_w.join()

    assert reader_results == [50000, 50000]
    with sf() as s3:
        begin_consistent_read_snapshot(s3)
        rows3 = fetch_customer_aggregates(
            s3, shop_id=shop_id, start_utc=snap_start, effective_end_utc=snap_end, snapshot_as_of_utc=snap_end
        )
        assert sum(r.gross_credit_paise for r in rows3) == 75000
    engine.dispose()


def test_p16_in_tx_auth_revalidation_and_stale_context_rejection(tmp_path: Path) -> None:
    from backend.db.models import AuthSession

    app, provider, db_file = _make_app(tmp_path, "r3_p16_auth_reval.db")
    with TestClient(app) as client:
        headers, shop_id, user_id = _register_owner(client, provider, "9888811111", "Reval Shop")
        ok = client.get("/api/r3/reports/overview?preset=today", headers=headers)
        assert ok.status_code == 200

        cfg = get_database_config(sqlite_path=str(db_file))
        eng = create_db_engine(cfg)
        sf = create_session_factory(eng)
        try:
            # 1. Stale shop_context_version in AuthSession -> 409
            with sf() as s:
                sess = s.scalar(select(AuthSession).where(AuthSession.user_id == user_id))
                assert sess is not None
                sess.shop_context_version = 99
                s.commit()
            r_stale = client.get("/api/r3/reports/overview?preset=today", headers=headers)
            assert r_stale.status_code == 409

            # Restore version, deactivate membership -> 403
            with sf() as s:
                sess = s.scalar(select(AuthSession).where(AuthSession.user_id == user_id))
                sess.shop_context_version = 1
                mem = s.scalar(
                    select(ShopMembership).where(
                        ShopMembership.shop_id == shop_id, ShopMembership.user_id == user_id
                    )
                )
                assert mem is not None
                mem.status = "REVOKED"
                s.commit()
            r_mem = client.get("/api/r3/reports/overview?preset=today", headers=headers)
            assert r_mem.status_code == 403

            # Restore membership, revoke session -> 401
            with sf() as s:
                mem = s.scalar(
                    select(ShopMembership).where(
                        ShopMembership.shop_id == shop_id, ShopMembership.user_id == user_id
                    )
                )
                mem.status = "ACTIVE"
                sess = s.scalar(select(AuthSession).where(AuthSession.user_id == user_id))
                sess.revoked_at = utc_now()
                s.commit()
            r_rev = client.get("/api/r3/reports/overview?preset=today", headers=headers)
            assert r_rev.status_code == 401
        finally:
            eng.dispose()


def test_p16_corrective_date_bounds_ties_bands_export_limits_and_fullwidth_csv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import backend.modules.r3_reports.service as r3_rep_service

    # 1. Date overflow/underflow guard (0001-01-01 and 1899-12-31 rejected safely)
    with pytest.raises(ReportDateError):
        resolve_report_window(
            preset="custom",
            timezone_name="Asia/Kolkata",
            start_date_str="0001-01-01",
            end_date_str="0001-01-02",
        )
    with pytest.raises(ReportDateError):
        resolve_report_window(
            preset="custom",
            timezone_name="Asia/Kolkata",
            start_date_str="1899-12-31",
            end_date_str="1900-01-01",
        )

    # 2. Today elapsed comparison semantics
    now_ist_14 = datetime(2026, 6, 15, 8, 30, tzinfo=timezone.utc)  # 14:00 IST
    w_today = resolve_report_window(preset="today", timezone_name="Asia/Kolkata", now_utc=now_ist_14)
    # Previous window is yesterday 00:00 IST -> yesterday 14:00 IST (14h elapsed)
    assert w_today.prev_start_utc == datetime(2026, 6, 13, 18, 30, tzinfo=timezone.utc)
    assert w_today.prev_end_utc_exclusive == datetime(2026, 6, 14, 8, 30, 0, 1, tzinfo=timezone.utc)
    assert w_today.comparison_unequal_duration is False

    app, provider, db_file = _make_app(tmp_path, "r3_p16_corrective.db")
    with TestClient(app) as client:
        headers, shop_id, _ = _register_owner(client, provider, "9877711111", "Corrective Shop")

        # HTTP 400 on 0001-01-01 custom date (never 500)
        r_bad_dt = client.get(
            "/api/r3/reports/overview?preset=custom&start_date=0001-01-01&end_date=0001-01-02",
            headers=headers,
        )
        assert r_bad_dt.status_code == 400

        # Create 11 tied customers (Alpha 01..10, Beta 11) + 1 negative-balance legacy customer
        cust_ids: list[int] = []
        for idx in range(11):
            label = f"Alpha {idx:02d}" if idx < 10 else "Beta 10"
            rc = client.post("/api/r3/customers", headers=headers, json={"name": label})
            assert rc.status_code == 201
            cid = rc.json()["id"]
            cust_ids.append(cid)
            pv = client.post(
                "/api/r3/transactions/preview",
                headers=headers,
                json={"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": "200", "note": "＝1+1"},
            ).json()
            assert (
                client.post(
                    "/api/r3/transactions",
                    headers=headers,
                    json={
                        "customer_id": cid,
                        "tx_type": "CREDIT",
                        "amount_paise": pv["amount_paise"],
                        "note": "＝1+1",
                        "source": "MANUAL",
                        "client_tx_id": pv["client_tx_id"],
                        "confirmation_token": pv["confirmation_token"],
                    },
                ).status_code
                == 201
            )

        rc_neg = client.post("/api/r3/customers", headers=headers, json={"name": "Legacy Negative"})
        assert rc_neg.status_code == 201
        neg_cid = rc_neg.json()["id"]
        cfg = get_database_config(sqlite_path=str(db_file))
        eng = create_db_engine(cfg)
        sf = create_session_factory(eng)
        try:
            with sf() as s:
                s.add(
                    LedgerTransaction(
                        shop_id=shop_id,
                        customer_id=neg_cid,
                        client_tx_id="neg-legacy-1",
                        tx_type="PAYMENT",
                        amount_paise=5000,
                        source="manual",
                        note="legacy overpayment",
                        created_at=utc_now(),
                    )
                )
                s.commit()
        finally:
            eng.dispose()

        # Balance distribution: 11 tied top-10 -> all 10 must have is_tied=True; most_active has metric_unit=COUNT; NEGATIVE band present
        bd = client.get("/api/r3/reports/balance-distribution?preset=today", headers=headers).json()
        ho = bd["rankings"]["highest_outstanding"]
        assert len(ho) == 10
        assert all(item["is_tied"] is True for item in ho)
        ma = bd["rankings"]["most_active"]
        assert all(item["metric_unit"] == "COUNT" for item in ma)
        band_keys = {b["band_key"]: b for b in bd["bands"]}
        assert "NEGATIVE" in band_keys
        assert band_keys["NEGATIVE"]["customer_count"] == 1
        assert band_keys["NEGATIVE"]["total_outstanding_paise"] == -5000

        # Customer created today did not exist in last_year
        old_custs = client.get("/api/r3/reports/customers?preset=last_year", headers=headers).json()["items"]
        assert all(c["existed_in_period"] is False for c in old_custs)

        # CSV export includes Period & Report As Of (UTC) and neutralizes fullwidth ＝1+1
        csv_res = client.get("/api/r3/reports/export?report_type=transactions&preset=today", headers=headers)
        assert csv_res.status_code == 200
        rows = list(csv.reader(io.StringIO(csv_res.content.decode("utf-8-sig"))))
        assert rows[0][-2:] == ["Period", "Report As Of (UTC)"]
        assert any(row[10] == "'＝1+1" for row in rows[1:])

        # Filtered export limit enforcement (limit=5: unfiltered 12 rows -> 400, filtered search=Beta -> 1 row -> 200)
        monkeypatch.setattr(r3_rep_service, "MAX_EXPORT_ROWS", 5)
        r_too_many = client.get("/api/r3/reports/export?report_type=balances&preset=today", headers=headers)
        assert r_too_many.status_code == 400
        r_filtered_ok = client.get(
            "/api/r3/reports/export?report_type=balances&preset=today&search=Beta",
            headers=headers,
        )
        assert r_filtered_ok.status_code == 200


def test_p16_single_customer_jan_feb_reversal_order_and_csv_dictreader(tmp_path: Path) -> None:
    app, provider, db_file = _make_app(tmp_path, "r3_p16_hist_rev.db")
    with TestClient(app) as client:
        headers, shop_id, _ = _register_owner(client, provider, "9877722222", "HistRev Shop")
        rep_c = client.post(
            "/api/r3/customers",
            headers=headers,
            json={"name": "=SUM(1,1) RepCust", "phone": "9876509011"},
        ).json()
        pv = client.post(
            "/api/r3/transactions/preview",
            headers=headers,
            json={"customer_id": rep_c["id"], "tx_type": "CREDIT", "amount_rupees": "400", "note": "+CMD"},
        ).json()
        assert (
            client.post(
                "/api/r3/transactions",
                headers=headers,
                json={
                    "customer_id": rep_c["id"],
                    "tx_type": "CREDIT",
                    "amount_paise": pv["amount_paise"],
                    "note": "+CMD",
                    "source": "MANUAL",
                    "client_tx_id": pv["client_tx_id"],
                    "confirmation_token": pv["confirmation_token"],
                },
            ).status_code
            == 201
        )

        hist_c = client.post(
            "/api/r3/customers",
            headers=headers,
            json={"name": "SQLite Hist Cust", "phone": "9876509012"},
        ).json()
        hist_cid = hist_c["id"]
        cfg = get_database_config(sqlite_path=str(db_file))
        eng = create_db_engine(cfg)
        sf = create_session_factory(eng)
        try:
            with sf() as s:
                row_c = s.get(Customer, hist_cid)
                assert row_c is not None
                row_c.created_at = datetime(2025, 1, 10, 10, 0, tzinfo=timezone.utc)
                jan_cred = LedgerTransaction(
                    shop_id=shop_id,
                    customer_id=hist_cid,
                    client_tx_id="sq-hist-jan-cred",
                    tx_type="CREDIT",
                    amount_paise=50000,
                    source="manual",
                    note="Jan credit",
                    created_at=datetime(2025, 1, 15, 10, 0, tzinfo=timezone.utc),
                )
                jan_pay = LedgerTransaction(
                    shop_id=shop_id,
                    customer_id=hist_cid,
                    client_tx_id="sq-hist-jan-pay",
                    tx_type="PAYMENT",
                    amount_paise=20000,
                    source="manual",
                    note="Jan payment",
                    created_at=datetime(2025, 1, 20, 10, 0, tzinfo=timezone.utc),
                )
                s.add_all([jan_cred, jan_pay])
                s.flush()
                s.add_all([
                    LedgerTransaction(
                        shop_id=shop_id,
                        customer_id=hist_cid,
                        client_tx_id="sq-hist-feb-prev",
                        tx_type="REVERSAL",
                        amount_paise=20000,
                        reverses_tx_id=jan_pay.id,
                        source="manual",
                        note="Feb payment rev",
                        created_at=datetime(2025, 2, 5, 10, 0, tzinfo=timezone.utc),
                    ),
                    LedgerTransaction(
                        shop_id=shop_id,
                        customer_id=hist_cid,
                        client_tx_id="sq-hist-feb-crev",
                        tx_type="REVERSAL",
                        amount_paise=50000,
                        reverses_tx_id=jan_cred.id,
                        source="manual",
                        note="Feb credit rev",
                        created_at=datetime(2025, 2, 6, 10, 0, tzinfo=timezone.utc),
                    ),
                ])
                s.commit()
        finally:
            eng.dispose()

        jan_item = client.get(
            f"/api/r3/reports/customers/{hist_cid}?preset=custom&start_date=2025-01-01&end_date=2025-01-31",
            headers=headers,
        ).json()
        assert jan_item["existed_in_period"] is True
        assert jan_item["opening_balance_paise"] == 0
        assert jan_item["gross_credit_paise"] == 50000
        assert jan_item["gross_repayments_paise"] == 20000
        assert jan_item["net_movement_paise"] == 30000
        assert jan_item["closing_balance_paise"] == 30000

        feb_item = client.get(
            f"/api/r3/reports/customers/{hist_cid}?preset=custom&start_date=2025-02-01&end_date=2025-02-28",
            headers=headers,
        ).json()
        assert feb_item["existed_in_period"] is True
        assert feb_item["opening_balance_paise"] == 30000
        assert feb_item["gross_credit_paise"] == 0
        assert feb_item["gross_repayments_paise"] == 0
        assert feb_item["credit_reversals_paise"] == 50000
        assert feb_item["payment_reversals_paise"] == 20000
        assert feb_item["net_movement_paise"] == -30000
        assert feb_item["closing_balance_paise"] == 0

        csv_res = client.get("/api/r3/reports/export?report_type=balances&preset=today", headers=headers)
        assert csv_res.status_code == 200 and csv_res.content.startswith(b"\xef\xbb\xbf")
        reader = csv.DictReader(io.StringIO(csv_res.content.decode("utf-8-sig")))
        assert reader.fieldnames is not None and reader.fieldnames[-2:] == ["Period", "Report As Of (UTC)"]
        rep_row = next(r for r in reader if r["Customer ID"] == str(rep_c["id"]))
        assert rep_row["Customer Name"] == "'=SUM(1,1) RepCust"
        assert rep_row["Closing Balance (INR)"] == "400.00"


def test_p18_10_negative_and_sqlite_overflow_report_boundaries(tmp_path: Path) -> None:
    """Verify negative safe-int boundaries (-MAX_SAFE_JS_INTEGER - 1) and SQLite SUM overflow across all report paths & CSV."""
    from sqlalchemy import select
    from backend.db.models import Customer, LedgerTransaction
    from backend.db.session import create_db_engine, create_session_factory
    from backend.models import MAX_SAFE_JS_INTEGER

    app, provider, db_file = _make_app(tmp_path, "r3_p18_10_neg_overflow.db")
    with TestClient(app) as client:
        headers, shop_id, _ = _register_owner(client, provider, "9876539001", "Neg Overflow Shop")
        cust = client.post("/api/r3/customers", headers=headers, json={"name": "Neg Cust"}).json()
        cid = cust["id"]
        pv = client.post("/api/r3/transactions/preview", headers=headers, json={"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": "100", "note": "Seed"}).json()
        client.post("/api/r3/transactions", headers=headers, json={"customer_id": cid, "tx_type": "CREDIT", "amount_paise": pv["amount_paise"], "note": "Seed", "source": "MANUAL", "client_tx_id": pv["client_tx_id"], "confirmation_token": pv["confirmation_token"]})

        eng = create_db_engine(get_database_config(sqlite_path=str(db_file)))
        sf = create_session_factory(eng)
        try:
            with sf() as s:
                s.add_all([
                    LedgerTransaction(
                        shop_id=shop_id,
                        customer_id=cid,
                        client_tx_id="neg-safe-1",
                        tx_type="PAYMENT",
                        amount_paise=MAX_SAFE_JS_INTEGER,
                        source="manual",
                        note="Neg boundary 1",
                        created_at=datetime.now(timezone.utc),
                    ),
                    LedgerTransaction(
                        shop_id=shop_id,
                        customer_id=cid,
                        client_tx_id="neg-safe-2",
                        tx_type="PAYMENT",
                        amount_paise=10001,
                        source="manual",
                        note="Neg boundary 2",
                        created_at=datetime.now(timezone.utc),
                    ),
                ])
                s.commit()
        finally:
            eng.dispose()

        # Negative aggregate beyond -MAX_SAFE_JS_INTEGER -> controlled 422 on JSON endpoints, exact in CSV
        for path in (
            "/api/r3/reports/overview?preset=today",
            "/api/r3/reports/trends?preset=today",
            "/api/r3/reports/customers?preset=today",
            f"/api/r3/reports/customers/{cid}?preset=today",
            "/api/r3/reports/balance-distribution?preset=today",
        ):
            assert client.get(path, headers=headers).status_code == 422, path

        csv_neg = client.get("/api/r3/reports/export?report_type=balances&preset=today", headers=headers)
        assert csv_neg.status_code == 200
        assert "-90071992547409.92" in csv_neg.text

        # Extreme SQLite signed 64-bit SUM() overflow -> controlled 422 on every report endpoint & CSV export
        eng2 = create_db_engine(get_database_config(sqlite_path=str(db_file)))
        sf2 = create_session_factory(eng2)
        try:
            with sf2() as s2:
                s2.add_all([
                    LedgerTransaction(
                        shop_id=shop_id,
                        customer_id=cid,
                        client_tx_id="ovf-1",
                        tx_type="CREDIT",
                        amount_paise=5_000_000_000_000_000_000,
                        source="manual",
                        note="Overflow 1",
                        created_at=datetime.now(timezone.utc),
                    ),
                    LedgerTransaction(
                        shop_id=shop_id,
                        customer_id=cid,
                        client_tx_id="ovf-2",
                        tx_type="CREDIT",
                        amount_paise=5_000_000_000_000_000_000,
                        source="manual",
                        note="Overflow 2",
                        created_at=datetime.now(timezone.utc),
                    ),
                ])
                s2.commit()
        finally:
            eng2.dispose()

        for ovf_path in (
            "/api/r3/reports/overview?preset=today",
            "/api/r3/reports/trends?preset=today",
            "/api/r3/reports/customers?preset=today",
            f"/api/r3/reports/customers/{cid}?preset=today",
            "/api/r3/reports/balance-distribution?preset=today",
            "/api/r3/reports/export?report_type=balances&preset=today",
            "/api/r3/reports/export?report_type=customer_activity&preset=today",
            "/api/r3/reports/export?report_type=overview&preset=today",
            "/api/r3/reports/export?report_type=trends&preset=today",
        ):
            assert client.get(ovf_path, headers=headers).status_code == 422, ovf_path

        tx_csv = client.get("/api/r3/reports/export?report_type=transactions&preset=today", headers=headers)
        assert tx_csv.status_code == 200
        assert "50000000000000000.00" in tx_csv.text
