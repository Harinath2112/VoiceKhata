"""Offline tests for Phase 15 Secure WhatsApp and SMS Provider Integration."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from backend.auth import SimulatedDevOtpProvider, get_auth_config
from backend.db.config import get_database_config
from backend.db.models import (
    Customer,
    CustomerConsent,
    LedgerTransaction,
    ReminderDeliveryAttempt,
    ReminderDeliveryLog,
    ReminderJob,
    Shop,
    ShopMembership,
    WebhookEventRecord,
    utc_now,
)
from backend.db.session import create_db_engine, create_session_factory
from backend.main import create_app
from backend.modules.r3_reminders.adapters.base import ProviderSendRequest
from backend.modules.r3_reminders.adapters.twilio_sms import TwilioSmsAdapter
from backend.modules.r3_reminders.adapters.whatsapp_cloud import MetaWhatsAppCloudAdapter
from backend.modules.r3_reminders.config import MessagingProviderConfig, redact_secret, validate_provider_readiness
from backend.modules.r3_reminders.delivery_service import ProviderDeliveryService
from backend.modules.r3_reminders.engine import MonthlyReminderEngine
from backend.modules.r3_reminders.template_registry import (
    estimate_sms_segments,
    get_template_spec,
    validate_template_parameters,
)

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


def _make_app(tmp_path: Path, db_name: str = "r3_p15.db"):
    db_file = tmp_path / db_name
    cfg = get_auth_config(
        env="test",
        auth_secret="test-p15-secret-key-at-least-32-chars!!",
        otp_secret="test-p15-otp-secret-32-chars-minimum-1",
        refresh_secret="test-p15-refresh-secret-32-chars-min-1",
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


def _commit_tx(client: TestClient, headers: dict[str, str], customer_id: int, tx_type: str, amount_rupees: str, note: str) -> None:
    pv = client.post(
        "/api/r3/transactions/preview",
        headers=headers,
        json={"customer_id": customer_id, "tx_type": tx_type, "amount_rupees": amount_rupees, "note": note},
    )
    assert pv.status_code == 200, pv.text
    p = pv.json()
    cm = client.post(
        "/api/r3/transactions",
        headers=headers,
        json={
            "customer_id": customer_id,
            "tx_type": tx_type,
            "amount_paise": p["amount_paise"],
            "note": note,
            "source": "MANUAL",
            "client_tx_id": p["client_tx_id"],
            "confirmation_token": p["confirmation_token"],
        },
    )
    assert cm.status_code == 201, cm.text


def test_p15_migration_0006_to_0007_preserves_data_and_refuses_unsafe_downgrade(tmp_path: Path) -> None:
    db_file = tmp_path / "mig_p15.db"
    cfg = get_database_config(sqlite_path=str(db_file))
    acfg = AlembicConfig(str(ALEMBIC_INI))
    acfg.set_main_option("sqlalchemy.url", cfg.database_url)
    alembic_command.upgrade(acfg, "0006_monthly_reminders")

    engine = create_db_engine(cfg)
    sf = create_session_factory(engine)
    now = utc_now()
    with sf() as s:
        shop_id = s.execute(
            text(
                "INSERT INTO shops "
                "(name, location, default_language, timezone, status, auto_reminders_enabled, reminder_time_local, reminder_sms_enabled, reminder_whatsapp_enabled, created_at, updated_at) "
                "VALUES ('Mig Shop', '', 'en-IN', 'Asia/Kolkata', 'ACTIVE', 0, '09:00', 1, 1, :now, :now) "
                "RETURNING id"
            ),
            {"now": now.isoformat()},
        ).scalar_one()
        cust_id = s.execute(
            text(
                "INSERT INTO customers "
                "(shop_id, name, normalized_name, phone, is_archived, created_at, updated_at) "
                "VALUES (:sid, 'Ramesh', 'ramesh', '9876543210', 0, :now, :now) "
                "RETURNING id"
            ),
            {"sid": shop_id, "now": now.isoformat()},
        ).scalar_one()
        s.execute(
            text(
                "INSERT INTO customer_consents "
                "(shop_id, customer_id, channel, is_consented, consented_at, consent_source, metadata_json, created_at, updated_at) "
                "VALUES (:sid, :cid, 'WHATSAPP', 1, :now, 'manual', '{}', :now, :now)"
            ),
            {"sid": shop_id, "cid": cust_id, "now": now.isoformat()},
        )
        s.commit()

    alembic_command.upgrade(acfg, "head")
    with sf() as s:
        c = s.scalar(select(CustomerConsent))
        assert c is not None
        assert c.consent_revision == 1
        assert c.consent_purpose == "MONTHLY_BALANCE_REMINDER"
        assert c.consent_recipient_phone == ""

        # Insert a TEST-namespace delivery log; downgrade must refuse to lose provider state
        job = ReminderJob(
            shop_id=c.shop_id,
            billing_period="2026-10",
            delivery_namespace="TEST",
            scheduled_at=now,
            status="COMPLETED",
            retry_count=0,
            created_at=now,
            updated_at=now,
        )
        s.add(job)
        s.flush()
        s.add(
            ReminderDeliveryLog(
                job_id=job.id,
                shop_id=c.shop_id,
                customer_id=c.customer_id,
                channel="WHATSAPP",
                billing_period="2026-10",
                delivery_namespace="TEST",
                status="TEST_COMPLETED",
                attempt_count=1,
                message_language="en-IN",
                template_version="v1",
                is_simulated=False,
                message_text="Test",
                created_at=now,
                updated_at=now,
            )
        )
        s.commit()

    with pytest.raises(RuntimeError, match="Cannot downgrade 0007_messaging_providers"):
        alembic_command.downgrade(acfg, "0006_monthly_reminders")


def test_p15_consent_revision_phone_aba_and_scoped_manual_dispatch(tmp_path: Path) -> None:
    app, provider, db_file = _make_app(tmp_path, "p15_consent.db")
    with TestClient(app) as client:
        headers_a, shop_a, _ = _register_owner(client, provider, "9876541111", "Kirana A")
        c1 = client.post("/api/r3/customers", headers=headers_a, json={"name": "Ramesh", "phone": "9876500001"}).json()
        c2 = client.post("/api/r3/customers", headers=headers_a, json={"name": "Suresh", "phone": "9876500002"}).json()
        _commit_tx(client, headers_a, c1["id"], "CREDIT", "500", "Credit")
        _commit_tx(client, headers_a, c2["id"], "CREDIT", "300", "Credit")

        assert client.patch(
            f"/api/r3/customers/{c1['id']}/consents",
            headers=headers_a,
            json={"whatsapp_opted_in": True, "sms_opted_in": True, "expected_phone": "9876500001"},
        ).status_code == 200
        assert client.patch(
            f"/api/r3/customers/{c2['id']}/consents",
            headers=headers_a,
            json={"whatsapp_opted_in": True, "sms_opted_in": True, "expected_phone": "9876500002"},
        ).status_code == 200

        # Enqueue auto-style pending job for c1 SMS, then change phone A -> B -> A
        engine = create_db_engine(get_database_config(sqlite_path=str(db_file)))
        sf = create_session_factory(engine)
        rem = MonthlyReminderEngine(sf, now_fn=lambda: datetime(2026, 9, 1, 3, 45, tzinfo=timezone.utc))
        rem.enqueue_shop_period(
            shop_id=shop_a,
            billing_period="2026-09",
            scheduled_at_utc=datetime(2026, 9, 1, 3, 30, tzinfo=timezone.utc),
            channels=("SMS",),
            customer_ids=[c1["id"]],
            processing_origin="SCHEDULED",
        )
        # Phone change A -> B -> A revokes and increments consent_revision
        assert client.patch(f"/api/r3/customers/{c1['id']}", headers=headers_a, json={"phone": "9876500099"}).status_code == 200
        assert client.patch(f"/api/r3/customers/{c1['id']}", headers=headers_a, json={"phone": "9876500001"}).status_code == 200
        with sf() as s:
            con = s.scalar(select(CustomerConsent).where(CustomerConsent.customer_id == c1["id"], CustomerConsent.channel == "SMS"))
            assert con is not None and con.is_consented is False and con.consent_revision >= 2

        # Old pending log is immediately CANCELLED on phone change and cannot be claimed or reactivated
        claims = rem.claim_due_logs(limit=10, shop_id=shop_a, billing_period="2026-09", processing_origin="SCHEDULED")
        assert len(claims) == 0
        with sf() as s:
            st_log = s.scalar(select(ReminderDeliveryLog).where(ReminderDeliveryLog.customer_id == c1["id"], ReminderDeliveryLog.billing_period == "2026-09"))
            assert st_log is not None and st_log.status == "CANCELLED" and st_log.eligibility_reason == "PHONE_CHANGED_AFTER_CONSENT"

        # Scoped manual dispatch for c2 WHATSAPP must not claim unrelated logs
        disp = client.post(
            "/api/r3/reminders/dispatch",
            headers=headers_a,
            json={"channel": "WHATSAPP", "billing_period": "2026-10", "customer_ids": [c2["id"]]},
        )
        assert disp.status_code == 200, disp.text
        body = disp.json()
        assert body["sent_count"] == 1
        assert len(body["items"]) == 1
        assert body["items"][0]["customer_id"] == c2["id"]


def test_p15_adapters_fail_closed_dlt_segments_timeout_unknown_and_budget(tmp_path: Path) -> None:
    # 1. Fail-closed readiness and adapter checks
    cfg_default = MessagingProviderConfig()
    readiness = validate_provider_readiness(cfg_default)
    assert readiness["live_enabled"] is False
    assert readiness["simulation"]["ready"] is True
    assert readiness["whatsapp"]["live_ready"] is False
    assert readiness["sms"]["live_ready"] is False
    assert redact_secret("super-secret-token-1234") == "****1234"

    # GSM-7 vs Unicode UCS-2 Indian script segment estimation
    enc_en, seg_en = estimate_sms_segments("Namaste Ramesh, Rs 500 pending at Kirana.")
    enc_hi, seg_hi = estimate_sms_segments("नमस्ते रमेश, आपका ₹500 बकाया है। कृपया समय पर भुगतान करें। धन्यवाद किराना स्टोर से।")
    assert enc_en == "GSM7" and seg_en == 1
    assert enc_hi == "UCS2" and seg_hi >= 2

    # Template validation rejects control chars / unapproved when required
    spec = get_template_spec(channel="WHATSAPP", language="te-IN", status_override="PENDING_APPROVAL")
    ok, reason = validate_template_parameters(
        spec,
        {"customer_name": "Ramesh", "amount_display": "₹500", "shop_name": "Sri Lakshmi"},
        require_approved=True,
    )
    assert ok is False and "TEMPLATE_NOT_APPROVED" in reason

    # LIVE blocked when live_enabled=False; TEST blocked without mock transport
    wa_no_mock = MetaWhatsAppCloudAdapter(access_token="tok")
    req_live = ProviderSendRequest(
        recipient_phone="9876500001",
        message_text="Hello",
        idempotency_key="k1",
        template_name="vk_monthly_balance_en_IN",
        template_language="en-IN",
        template_variables={"customer_name": "Ramesh", "amount_display": "₹500", "shop_name": "Shop"},
        sender_ref="123456",
        account_ref="waba1",
        execution_mode="LIVE",
        live_enabled=False,
    )
    assert wa_no_mock.send(req_live).outcome_code == "LIVE_MODE_DISABLED"
    req_test = ProviderSendRequest(
        recipient_phone="9876500001",
        message_text="Hello",
        idempotency_key="k2",
        template_name="vk_monthly_balance_en_IN",
        template_language="en-IN",
        template_variables={"customer_name": "Ramesh", "amount_display": "₹500", "shop_name": "Shop"},
        sender_ref="123456",
        account_ref="waba1",
        execution_mode="TEST",
        live_enabled=False,
    )
    assert wa_no_mock.send(req_test).outcome_code == "TEST_REQUIRES_MOCK_TRANSPORT"

    # 2. Mocked Meta WhatsApp + Twilio SMS + Timeout DELIVERY_UNKNOWN + Quota gate
    app, provider, db_file = _make_app(tmp_path, "p15_adapters.db")
    with TestClient(app) as client:
        headers_a, shop_a, uid_a = _register_owner(client, provider, "9876542222", "Lakshmi Store")
        c1 = client.post("/api/r3/customers", headers=headers_a, json={"name": "Ramesh", "phone": "9876500011"}).json()
        c2 = client.post("/api/r3/customers", headers=headers_a, json={"name": "Mahesh", "phone": "9876500012"}).json()
        _commit_tx(client, headers_a, c1["id"], "CREDIT", "500", "Credit")
        _commit_tx(client, headers_a, c2["id"], "CREDIT", "400", "Credit")
        client.patch(
            f"/api/r3/customers/{c1['id']}/consents",
            headers=headers_a,
            json={"whatsapp_opted_in": True, "sms_opted_in": True, "expected_phone": "9876500011"},
        )
        client.patch(
            f"/api/r3/customers/{c2['id']}/consents",
            headers=headers_a,
            json={"whatsapp_opted_in": True, "sms_opted_in": True, "expected_phone": "9876500012"},
        )

        engine = create_db_engine(get_database_config(sqlite_path=str(db_file)))
        sf = create_session_factory(engine)
        rem = MonthlyReminderEngine(sf)
        rem.enqueue_shop_period(
            shop_id=shop_a,
            billing_period="2026-10",
            scheduled_at_utc=datetime(2026, 10, 1, 3, 30, tzinfo=timezone.utc),
            channels=("WHATSAPP", "SMS"),
            delivery_namespace="TEST",
        )
        with sf() as s:
            wa_log = s.scalar(select(ReminderDeliveryLog).where(ReminderDeliveryLog.customer_id == c1["id"], ReminderDeliveryLog.channel == "WHATSAPP", ReminderDeliveryLog.delivery_namespace == "TEST"))
            sms_log = s.scalar(select(ReminderDeliveryLog).where(ReminderDeliveryLog.customer_id == c1["id"], ReminderDeliveryLog.channel == "SMS", ReminderDeliveryLog.delivery_namespace == "TEST"))
            timeout_log = s.scalar(select(ReminderDeliveryLog).where(ReminderDeliveryLog.customer_id == c2["id"], ReminderDeliveryLog.channel == "WHATSAPP", ReminderDeliveryLog.delivery_namespace == "TEST"))
            budget_log = s.scalar(select(ReminderDeliveryLog).where(ReminderDeliveryLog.customer_id == c2["id"], ReminderDeliveryLog.channel == "SMS", ReminderDeliveryLog.delivery_namespace == "TEST"))
            assert wa_log and sms_log and timeout_log and budget_log

        captured_urls: list[str] = []

        def wa_handler(request: httpx.Request) -> httpx.Response:
            captured_urls.append(str(request.url))
            return httpx.Response(200, json={"messages": [{"id": "wamid.test.101"}]})

        def sms_handler(request: httpx.Request) -> httpx.Response:
            captured_urls.append(str(request.url))
            body_text = request.content.decode("utf-8")
            assert "DltPEId=ENT123" in body_text and "DltTemplateId=TPL456" in body_text
            return httpx.Response(201, json={"sid": "SMtest102"})

        def timeout_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("Simulated read timeout")

        test_cfg = MessagingProviderConfig(
            execution_mode="TEST",
            live_enabled=False,
            whatsapp_access_token="wa-test-tok",
            whatsapp_phone_number_id="100200300",
            whatsapp_waba_id="waba-99",
            twilio_account_sid="ACtest0001",
            twilio_auth_token="tw-auth-tok",
            twilio_from_number="+919800000000",
            twilio_dlt_entity_id="ENT123",
            twilio_dlt_template_id="TPL456",
            daily_shop_cap=10,
            monthly_shop_cap=10,
            monthly_budget_paise=150,  # allows 3 x 50 paise, blocks 4th!
        )
        svc = ProviderDeliveryService(
            sf,
            config=test_cfg,
            whatsapp_adapter=MetaWhatsAppCloudAdapter(access_token="wa-test-tok", transport=httpx.MockTransport(wa_handler)),
            sms_adapter=TwilioSmsAdapter(account_sid="ACtest0001", auth_token="tw-auth-tok", transport=httpx.MockTransport(sms_handler)),
        )
        assert svc.execute_provider_log(wa_log.id, execution_mode="TEST", actor_user_id=uid_a) == "TEST_COMPLETED"
        assert svc.execute_provider_log(sms_log.id, execution_mode="TEST", actor_user_id=uid_a) == "TEST_COMPLETED"
        assert any(u.startswith("https://graph.facebook.com/") for u in captured_urls)
        assert any(u.startswith("https://api.twilio.com/") for u in captured_urls)

        # Ambiguous timeout -> DELIVERY_UNKNOWN (and retry endpoint refuses blind retry with 409)
        svc_timeout = ProviderDeliveryService(
            sf,
            config=test_cfg,
            whatsapp_adapter=MetaWhatsAppCloudAdapter(access_token="wa-test-tok", transport=httpx.MockTransport(timeout_handler)),
        )
        assert svc_timeout.execute_provider_log(timeout_log.id, execution_mode="TEST", actor_user_id=uid_a) == "DELIVERY_UNKNOWN"
        assert svc_timeout.execute_provider_log(timeout_log.id, execution_mode="TEST", actor_user_id=uid_a) == "ALREADY_FINAL_OR_UNKNOWN"
        retry_resp = client.post(f"/api/r3/reminders/logs/{timeout_log.id}/retry", headers=headers_a)
        assert retry_resp.status_code == 400

        # 4th send exceeds monthly_budget_paise=150
        assert svc.execute_provider_log(budget_log.id, execution_mode="TEST", actor_user_id=uid_a) == "MONTHLY_BUDGET_EXCEEDED"

        # Readiness & Attempts APIs
        rd_resp = client.get("/api/r3/reminders/provider-readiness", headers=headers_a)
        assert rd_resp.status_code == 200 and rd_resp.json()["live_enabled"] is False
        att_resp = client.get("/api/r3/reminders/attempts", headers=headers_a)
        assert att_resp.status_code == 200 and len(att_resp.json()) >= 3


def test_p15_webhooks_signatures_dedup_monotonic_and_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app, provider, db_file = _make_app(tmp_path, "p15_webhooks.db")
    monkeypatch.setenv("VOICEKHATA_WA_APP_SECRET", "wa-app-secret-123")
    monkeypatch.setenv("VOICEKHATA_WA_WEBHOOK_VERIFY_TOKEN", "verify-tok-xyz")
    monkeypatch.setenv("VOICEKHATA_TWILIO_AUTH_TOKEN", "twilio-auth-secret-123")
    monkeypatch.setenv("VOICEKHATA_TWILIO_WEBHOOK_PUBLIC_URL", "http://testserver/api/r3/webhooks/twilio")

    with TestClient(app) as client:
        headers_a, shop_a, _ = _register_owner(client, provider, "9876543333", "Webhook Shop")
        c1 = client.post("/api/r3/customers", headers=headers_a, json={"name": "Ramesh", "phone": "9876500021"}).json()
        _commit_tx(client, headers_a, c1["id"], "CREDIT", "500", "Credit")
        client.patch(
            f"/api/r3/customers/{c1['id']}/consents",
            headers=headers_a,
            json={"whatsapp_opted_in": True, "sms_opted_in": True, "expected_phone": "9876500021"},
        )
        engine = create_db_engine(get_database_config(sqlite_path=str(db_file)))
        sf = create_session_factory(engine)
        now = utc_now()
        with sf() as s:
            rem = MonthlyReminderEngine(sf)
            job_id, _ = rem.enqueue_shop_period(
                shop_id=shop_a,
                billing_period="2026-10",
                scheduled_at_utc=now,
                channels=("WHATSAPP", "SMS"),
                delivery_namespace="TEST",
            )
            wa_test = s.scalar(select(ReminderDeliveryLog).where(ReminderDeliveryLog.job_id == job_id, ReminderDeliveryLog.channel == "WHATSAPP"))
            sms_test = s.scalar(select(ReminderDeliveryLog).where(ReminderDeliveryLog.job_id == job_id, ReminderDeliveryLog.channel == "SMS"))
            wa_test.status = "PROVIDER_ACCEPTED"
            wa_test.provider_name = "META_CLOUD_API"
            wa_test.provider_account_ref = "waba_1"
            wa_test.provider_sender_ref = "100200"
            wa_test.provider_message_id = "wamid.test.only"
            sms_test.status = "PROVIDER_ACCEPTED"
            sms_test.provider_name = "TWILIO_PROGRAMMABLE_SMS"
            sms_test.provider_account_ref = "AC_1"
            sms_test.provider_sender_ref = "+919800000001"
            sms_test.provider_message_id = "SMtestonly"

            live_job_id, _ = rem.enqueue_shop_period(
                shop_id=shop_a,
                billing_period="2026-11",
                scheduled_at_utc=now,
                channels=("WHATSAPP", "SMS"),
                delivery_namespace="LIVE",
            )
            wa_log = s.scalar(select(ReminderDeliveryLog).where(ReminderDeliveryLog.job_id == live_job_id, ReminderDeliveryLog.channel == "WHATSAPP"))
            sms_log = s.scalar(select(ReminderDeliveryLog).where(ReminderDeliveryLog.job_id == live_job_id, ReminderDeliveryLog.channel == "SMS"))
            wa_log.status = "PROVIDER_ACCEPTED"
            wa_log.provider_name = "META_CLOUD_API"
            wa_log.provider_account_ref = "waba_1"
            wa_log.provider_sender_ref = "100200"
            wa_log.provider_message_id = "wamid.hook.1"
            sms_log.status = "DELIVERY_UNKNOWN"
            sms_log.provider_name = "TWILIO_PROGRAMMABLE_SMS"
            sms_log.provider_account_ref = "AC_1"
            sms_log.provider_sender_ref = "+919800000001"
            sms_log.provider_message_id = "SMhook2"
            s.commit()

        # Meta GET challenge
        assert client.get("/api/r3/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=wrong&hub.challenge=ch1").status_code == 403
        ch_ok = client.get("/api/r3/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=verify-tok-xyz&hub.challenge=ch1")
        assert ch_ok.status_code == 200 and ch_ok.text == "ch1"

        # Public route must NOT mutate offline TEST record
        test_meta_body = json.dumps({
            "entry": [{"id": "waba_1", "changes": [{"value": {"metadata": {"phone_number_id": "100200"}, "statuses": [
                {"id": "wamid.test.only", "status": "delivered", "timestamp": "1700000000"},
            ]}}]}]
        }).encode("utf-8")
        test_sig = "sha256=" + hmac.new(b"wa-app-secret-123", test_meta_body, hashlib.sha256).hexdigest()
        pub_test_resp = client.post("/api/r3/webhooks/whatsapp", content=test_meta_body, headers={"Content-Type": "application/json", "X-Hub-Signature-256": test_sig})
        assert pub_test_resp.status_code == 200 and pub_test_resp.json()["unmatched"] == 1 and pub_test_resp.json()["processed"] == 0
        with sf() as s:
            assert s.get(ReminderDeliveryLog, wa_test.id).status == "PROVIDER_ACCEPTED"

        # Meta POST invalid signature -> 401; wrong content-type -> 415
        assert client.post("/api/r3/webhooks/whatsapp", content=b"bad", headers={"Content-Type": "text/plain"}).status_code == 415
        meta_body = json.dumps({
            "entry": [{"id": "waba_1", "changes": [{"value": {"metadata": {"phone_number_id": "100200"}, "statuses": [
                {"id": "wamid.hook.1", "status": "delivered", "timestamp": "1700000002"},
                {"id": "wamid.hook.1", "status": "sent", "timestamp": "1700000001"},
            ]}}]}]
        }).encode("utf-8")
        assert client.post("/api/r3/webhooks/whatsapp", content=meta_body, headers={"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=deadbeef"}).status_code == 401

        meta_sig = "sha256=" + hmac.new(b"wa-app-secret-123", meta_body, hashlib.sha256).hexdigest()
        ok1 = client.post("/api/r3/webhooks/whatsapp", content=meta_body, headers={"Content-Type": "application/json", "X-Hub-Signature-256": meta_sig})
        assert ok1.status_code == 200
        assert ok1.json()["processed"] == 1
        assert ok1.json()["ignored_stale"] == 1  # out-of-order SENT cannot regress DELIVERED!

        # Duplicate replay -> duplicates == 2, processed == 0
        ok_dup = client.post("/api/r3/webhooks/whatsapp", content=meta_body, headers={"Content-Type": "application/json", "X-Hub-Signature-256": meta_sig})
        assert ok_dup.status_code == 200 and ok_dup.json()["duplicates"] == 2 and ok_dup.json()["processed"] == 0

        # Twilio POST reconciles DELIVERY_UNKNOWN -> DELIVERED (requires AccountSid + From/MessagingServiceSid)
        tw_params = {"MessageSid": "SMhook2", "MessageStatus": "delivered", "AccountSid": "AC_1", "From": "+919800000001"}
        tw_concat = "http://testserver/api/r3/webhooks/twilio" + "".join(f"{k}{tw_params[k]}" for k in sorted(tw_params))
        tw_sig = base64.b64encode(hmac.new(b"twilio-auth-secret-123", tw_concat.encode("utf-8"), hashlib.sha1).digest()).decode("ascii")
        assert client.post("/api/r3/webhooks/twilio", data=tw_params, headers={"X-Twilio-Signature": "wrong"}).status_code == 401
        tw_ok = client.post("/api/r3/webhooks/twilio", data=tw_params, headers={"X-Twilio-Signature": tw_sig})
        assert tw_ok.status_code == 200 and tw_ok.json()["processed"] == 1

        with sf() as s:
            assert s.get(ReminderDeliveryLog, wa_log.id).status == "DELIVERED"
            assert s.get(ReminderDeliveryLog, sms_log.id).status == "DELIVERED"
            assert len(s.scalars(select(WebhookEventRecord)).all()) == 3


def test_p15_populated_scheduler_cli_verification(tmp_path: Path) -> None:
    db_file = tmp_path / "cli_p15_populated.db"
    cfg = get_database_config(sqlite_path=str(db_file))
    acfg = AlembicConfig(str(ALEMBIC_INI))
    acfg.set_main_option("sqlalchemy.url", cfg.database_url)
    alembic_command.upgrade(acfg, "head")

    engine = create_db_engine(cfg)
    sf = create_session_factory(engine)
    now = utc_now()
    with sf() as s:
        shop = Shop(
            name="Sri Venkateswara Kirana",
            default_language="te-IN",
            timezone="Asia/Kolkata",
            status="ACTIVE",
            auto_reminders_enabled=True,
            reminder_sms_enabled=True,
            reminder_whatsapp_enabled=True,
            created_at=now,
            updated_at=now,
        )
        s.add(shop)
        s.flush()
        c1 = Customer(shop_id=shop.id, name="Ramesh", normalized_name="ramesh", phone="9876501001", preferred_language="te-IN", created_at=now, updated_at=now)
        c2 = Customer(shop_id=shop.id, name="Suresh", normalized_name="suresh", phone="9876501002", preferred_language="hi-IN", created_at=now, updated_at=now)
        c3 = Customer(shop_id=shop.id, name="Mahesh", normalized_name="mahesh", phone="9876501003", preferred_language="en-IN", created_at=now, updated_at=now)
        s.add_all([c1, c2, c3])
        s.flush()
        # 2 SMS (c1, c3), 2 WA (c1, c2), total 250000 paise (100000 + 80000 + 70000)
        s.add_all([
            LedgerTransaction(shop_id=shop.id, customer_id=c1.id, client_tx_id="p15-tx-1", tx_type="CREDIT", amount_paise=100000, note="Cr", created_at=now),
            LedgerTransaction(shop_id=shop.id, customer_id=c2.id, client_tx_id="p15-tx-2", tx_type="CREDIT", amount_paise=80000, note="Cr", created_at=now),
            LedgerTransaction(shop_id=shop.id, customer_id=c3.id, client_tx_id="p15-tx-3", tx_type="CREDIT", amount_paise=70000, note="Cr", created_at=now),
            CustomerConsent(shop_id=shop.id, customer_id=c1.id, channel="SMS", is_consented=True, consented_at=now, consent_recipient_phone="9876501001", updated_at=now),
            CustomerConsent(shop_id=shop.id, customer_id=c1.id, channel="WHATSAPP", is_consented=True, consented_at=now, consent_recipient_phone="9876501001", updated_at=now),
            CustomerConsent(shop_id=shop.id, customer_id=c2.id, channel="WHATSAPP", is_consented=True, consented_at=now, consent_recipient_phone="9876501002", updated_at=now),
            CustomerConsent(shop_id=shop.id, customer_id=c3.id, channel="SMS", is_consented=True, consented_at=now, consent_recipient_phone="9876501003", updated_at=now),
        ])
        s.commit()

    import os
    dev_env = os.environ.copy()
    dev_env["VOICEKHATA_ENV"] = "development"
    # 2026-10-01 03:45 UTC = 2026-10-01 09:15 IST (after 09:00 IST schedule)
    proc1 = subprocess.run(
        [sys.executable, "-m", "backend.modules.r3_reminders", "--sqlite-path", str(db_file), "--now-utc", "2026-10-01T03:45:00Z", "--allow-test-clock"],
        capture_output=True,
        text=True,
        check=True,
        env=dev_env,
    )
    out1 = json.loads(proc1.stdout)
    assert out1["shops_evaluated"] == 1
    assert out1["logs_enqueued"] == 4
    assert out1["logs_simulated"] == 4

    # Idempotent rerun
    proc2 = subprocess.run(
        [sys.executable, "-m", "backend.modules.r3_reminders", "--sqlite-path", str(db_file), "--now-utc", "2026-10-01T03:50:00Z", "--allow-test-clock"],
        capture_output=True,
        text=True,
        check=True,
        env=dev_env,
    )
    out2 = json.loads(proc2.stdout)
    assert out2["logs_enqueued"] == 0
    assert out2["logs_simulated"] == 0

    with sf() as s:
        logs = s.scalars(select(ReminderDeliveryLog).where(ReminderDeliveryLog.billing_period == "2026-10")).all()
        assert len(logs) == 4
        assert sum(1 for l in logs if l.channel == "SMS") == 2
        assert sum(1 for l in logs if l.channel == "WHATSAPP") == 2
        assert len({l.customer_id for l in logs}) == 3
        attempts = s.scalars(select(ReminderDeliveryAttempt)).all()
        assert len(attempts) == 4


def test_p15_preflight_security_gates_state_machine_and_clock_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os
    from backend.modules.r3_reminders.config import get_messaging_provider_config
    from backend.modules.r3_reminders.webhook_service import WebhookService

    # 1. LIVE mode cannot be bypassed by env vars or constructor flags, and real HTTP calls are blocked
    monkeypatch.setenv("VOICEKHATA_MESSAGING_MODE", "LIVE")
    monkeypatch.setenv("VOICEKHATA_MESSAGING_LIVE_ENABLED", "true")
    cfg_env = get_messaging_provider_config()
    assert cfg_env.is_live_allowed is False
    assert cfg_env.live_enabled is False
    cfg_ctor = MessagingProviderConfig(execution_mode="LIVE", live_enabled=True)
    assert cfg_ctor.is_live_allowed is False

    def _forbid_network(*args, **kwargs):
        raise AssertionError("Real external HTTP request attempted!")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", _forbid_network)
    wa_real_transport = MetaWhatsAppCloudAdapter(access_token="tok", transport=httpx.HTTPTransport())
    req_base = ProviderSendRequest(
        recipient_phone="9876500001",
        message_text="Hi",
        idempotency_key="k-gate",
        template_name="vk_monthly_balance_en_IN",
        template_language="en-IN",
        template_variables={"customer_name": "Ramesh", "amount_display": "₹500", "shop_name": "Shop"},
        sender_ref="123456",
        account_ref="waba1",
        execution_mode="TEST",
        live_enabled=True,
    )
    assert wa_real_transport.send(req_base).outcome_code == "TEST_REQUIRES_MOCK_TRANSPORT"

    # 2. CLI clock guards: missing env, staging, production, --use-env-db, missing --allow-test-clock, naive timestamp must all fail
    db_file = tmp_path / "clock_guard.db"
    dev_env = os.environ.copy()
    dev_env["VOICEKHATA_ENV"] = "development"
    no_flag = subprocess.run(
        [sys.executable, "-m", "backend.modules.r3_reminders", "--sqlite-path", str(db_file), "--now-utc", "2026-10-01T03:45:00Z"],
        capture_output=True,
        text=True,
        env=dev_env,
    )
    assert no_flag.returncode != 0
    naive_ts = subprocess.run(
        [sys.executable, "-m", "backend.modules.r3_reminders", "--sqlite-path", str(db_file), "--now-utc", "2026-10-01T03:45:00", "--allow-test-clock"],
        capture_output=True,
        text=True,
        env=dev_env,
    )
    assert naive_ts.returncode != 0
    use_env_db_run = subprocess.run(
        [sys.executable, "-m", "backend.modules.r3_reminders", "--use-env-db", "--now-utc", "2026-10-01T03:45:00Z", "--allow-test-clock"],
        capture_output=True,
        text=True,
        env=dev_env,
    )
    assert use_env_db_run.returncode != 0
    for bad_env_val in ("", "staging", "production"):
        bad_env = os.environ.copy()
        if bad_env_val:
            bad_env["VOICEKHATA_ENV"] = bad_env_val
        else:
            bad_env.pop("VOICEKHATA_ENV", None)
            bad_env.pop("ENV", None)
        bad_run = subprocess.run(
            [sys.executable, "-m", "backend.modules.r3_reminders", "--sqlite-path", str(db_file), "--now-utc", "2026-10-01T03:45:00Z", "--allow-test-clock"],
            capture_output=True,
            text=True,
            env=bad_env,
        )
        assert bad_run.returncode != 0

    # 3. Webhook state machine, strict account/sender/ambiguous isolation, concurrent dedup, crash recovery, and 413
    from concurrent.futures import ThreadPoolExecutor
    from datetime import timedelta

    app, provider, app_db = _make_app(tmp_path, "p15_preflight_wh.db")
    monkeypatch.setenv("VOICEKHATA_WA_APP_SECRET", "wa-sec")
    monkeypatch.setenv("VOICEKHATA_TWILIO_AUTH_TOKEN", "tw-sec")
    monkeypatch.setenv("VOICEKHATA_TWILIO_WEBHOOK_PUBLIC_URL", "http://testserver/api/r3/webhooks/twilio")
    with TestClient(app) as client:
        headers_a, shop_a, _ = _register_owner(client, provider, "9876544444", "Preflight Shop")
        c1 = client.post("/api/r3/customers", headers=headers_a, json={"name": "Ramesh", "phone": "9876500044"}).json()
        _commit_tx(client, headers_a, c1["id"], "CREDIT", "500", "Credit")
        client.patch(
            f"/api/r3/customers/{c1['id']}/consents",
            headers=headers_a,
            json={"whatsapp_opted_in": True, "sms_opted_in": True, "expected_phone": "9876500044"},
        )
        engine = create_db_engine(get_database_config(sqlite_path=str(app_db)))
        sf = create_session_factory(engine)
        now = utc_now()
        with sf() as s:
            assert s.execute(text("PRAGMA foreign_key_check")).fetchall() == []
            rem = MonthlyReminderEngine(sf)
            rem.enqueue_shop_period(shop_id=shop_a, billing_period="2026-09", scheduled_at_utc=now, channels=("WHATSAPP",), delivery_namespace="SIMULATION")
            sim_log = s.scalar(select(ReminderDeliveryLog).where(ReminderDeliveryLog.delivery_namespace == "SIMULATION"))
            sim_log.status = "SIMULATED"
            sim_log.provider_message_id = "wamid.sim.only"
            sim_log.provider_name = "META_CLOUD_API"
            sim_log.provider_account_ref = "waba_1"
            sim_log.provider_sender_ref = "100200"

            rem.enqueue_shop_period(shop_id=shop_a, billing_period="2026-10", scheduled_at_utc=now, channels=("WHATSAPP", "SMS"), delivery_namespace="TEST")
            sms_log = s.scalar(select(ReminderDeliveryLog).where(ReminderDeliveryLog.delivery_namespace == "TEST", ReminderDeliveryLog.channel == "SMS"))
            sms_log.status = "PROVIDER_ACCEPTED"
            sms_log.provider_name = "TWILIO_PROGRAMMABLE_SMS"
            sms_log.provider_account_ref = "AC_REAL_1"
            sms_log.provider_sender_ref = "+919800000001"
            sms_log.provider_message_id = "SM_PRE_1"
            s.commit()

        wh_svc = WebhookService(sf, allow_test_namespace=True)
        # Simulation log cannot be updated even by internal test webhook service
        sim_res = wh_svc.process_meta_payload(
            {"entry": [{"id": "waba_1", "changes": [{"value": {"metadata": {"phone_number_id": "100200"}, "statuses": [{"id": "wamid.sim.only", "status": "delivered", "timestamp": "1"}]}}]}]}
        )
        assert sim_res.unmatched == 1 and sim_res.processed == 0

        # Missing account, missing sender, wrong account, wrong sender must fail closed
        assert wh_svc.process_twilio_form({"MessageSid": "SM_PRE_1", "MessageStatus": "delivered", "From": "+919800000001"}).unmatched == 1
        assert wh_svc.process_twilio_form({"MessageSid": "SM_PRE_1", "MessageStatus": "delivered", "AccountSid": "AC_REAL_1"}).unmatched == 1
        assert wh_svc.process_twilio_form({"MessageSid": "SM_PRE_1", "MessageStatus": "delivered", "AccountSid": "AC_OTHER", "From": "+919800000001"}).unmatched == 1
        assert wh_svc.process_twilio_form({"MessageSid": "SM_PRE_1", "MessageStatus": "delivered", "AccountSid": "AC_REAL_1", "From": "+919899999999"}).unmatched == 1

        # Callback before ack persistence (UNMATCHED) does not burn fingerprint; concurrent duplicate callbacks deduplicate
        early = wh_svc.process_twilio_form({"MessageSid": "SM_DELAYED", "MessageStatus": "delivered", "AccountSid": "AC_REAL_1", "From": "+919800000001"})
        assert early.unmatched == 1
        with sf() as s:
            wa_test = s.scalar(select(ReminderDeliveryLog).where(ReminderDeliveryLog.delivery_namespace == "TEST", ReminderDeliveryLog.channel == "WHATSAPP"))
            wa_test.status = "PROVIDER_ACCEPTED"
            wa_test.provider_name = "TWILIO_PROGRAMMABLE_SMS"
            wa_test.provider_account_ref = "AC_REAL_1"
            wa_test.provider_sender_ref = "+919800000001"
            wa_test.provider_message_id = "SM_DELAYED"
            s.commit()
        with ThreadPoolExecutor(max_workers=2) as pool:
            conc = list(pool.map(lambda _: wh_svc.process_twilio_form({"MessageSid": "SM_DELAYED", "MessageStatus": "delivered", "AccountSid": "AC_REAL_1", "From": "+919800000001"}), range(2)))
        assert sum(r.processed for r in conc) == 1
        assert sum(r.duplicates for r in conc) == 1

        # Valid failure after PROVIDER_ACCEPTED -> FAILED_PERMANENT, then conflicting DELIVERED -> ignored_stale
        fail_res = wh_svc.process_twilio_form({"MessageSid": "SM_PRE_1", "MessageStatus": "failed", "AccountSid": "AC_REAL_1", "From": "+919800000001", "ErrorCode": "30007"})
        assert fail_res.processed == 1
        conflict = wh_svc.process_twilio_form({"MessageSid": "SM_PRE_1", "MessageStatus": "delivered", "AccountSid": "AC_REAL_1", "From": "+919800000001"})
        assert conflict.ignored_stale == 1
        with sf() as s:
            assert s.get(ReminderDeliveryLog, sms_log.id).status == "FAILED_PERMANENT"

        # Crash recovery: STARTED attempt with expired lease -> DELIVERY_UNKNOWN (non-retryable)
        with sf() as s:
            rem.enqueue_shop_period(shop_id=shop_a, billing_period="2026-12", scheduled_at_utc=now, channels=("SMS",), delivery_namespace="TEST")
            crash_log = s.scalar(select(ReminderDeliveryLog).where(ReminderDeliveryLog.delivery_namespace == "TEST", ReminderDeliveryLog.billing_period == "2026-12"))
            crash_log.status = "PROCESSING"
            crash_log.claim_token = "crashed-worker-tok"
            crash_log.lease_expires_at = now - timedelta(seconds=30)
            s.add(
                ReminderDeliveryAttempt(
                    log_id=crash_log.id,
                    shop_id=shop_a,
                    channel="SMS",
                    delivery_namespace="TEST",
                    attempt_id=f"crash:{crash_log.id}:1",
                    attempt_number=1,
                    provider_name="TWILIO_PROGRAMMABLE_SMS",
                    started_at=now - timedelta(seconds=150),
                    status="STARTED",
                    created_at=now - timedelta(seconds=150),
                )
            )
            s.commit()
            crash_id = crash_log.id
        svc_rec = ProviderDeliveryService(sf, now_fn=lambda: now)
        assert svc_rec.reconcile_expired_started_attempts(log_id=crash_id) == 1
        assert svc_rec.execute_provider_log(crash_id, execution_mode="TEST", expected_claim_token="crashed-worker-tok") == "STALE_CLAIM_TOKEN"
        with sf() as s:
            assert s.get(ReminderDeliveryLog, crash_id).status == "DELIVERY_UNKNOWN"

        # Oversized webhook body (>65536 bytes) rejected with 413
        oversized = b'{"x":"' + (b"a" * 70000) + b'"}'
        over_resp = client.post("/api/r3/webhooks/whatsapp", content=oversized, headers={"Content-Type": "application/json"})
        assert over_resp.status_code == 413


def test_p15_corrective_safety_defects_and_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import timedelta
    from backend.modules.r3_reminders.sender_registry import sender_fingerprint
    from backend.modules.r3_reminders.webhook_service import WebhookService

    # 1. Unconditional execution mode allowlist on both adapters (network-blocking spy)
    def _forbid_net(*args, **kwargs):
        raise AssertionError("Real HTTP transport called!")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", _forbid_net)
    wa = MetaWhatsAppCloudAdapter(access_token="tok", transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"messages": [{"id": "w1"}]})))
    tw = TwilioSmsAdapter(account_sid="AC1", auth_token="tok", transport=httpx.MockTransport(lambda r: httpx.Response(201, json={"sid": "SM1"})))
    for bad_mode in ("", "UNKNOWN", "PROD", "SIMULATION", "LIVE", "invalid_mode"):
        for adapter in (wa, tw):
            req = ProviderSendRequest(
                recipient_phone="9876500001",
                message_text="Hi",
                idempotency_key="k",
                template_name="vk",
                template_language="en-IN",
                template_variables={"customer_name": "Ramesh", "amount_display": "₹500", "shop_name": "Shop"},
                sender_ref="9990001234",
                account_ref="acct1",
                execution_mode=bad_mode,
                live_enabled=True,
            )
            res = adapter.send(req)
            assert res.outcome == "BLOCKED"

    # 2. Namespace isolation, retry timing, exhausted attempts, inline crash guard, and exact sender fingerprint
    app, provider, app_db = _make_app(tmp_path, "p15_corr.db")
    with TestClient(app) as client:
        headers_a, shop_a, _ = _register_owner(client, provider, "9876545555", "Corr Shop")
        c1 = client.post("/api/r3/customers", headers=headers_a, json={"name": "Ramesh", "phone": "9876500055"}).json()
        _commit_tx(client, headers_a, c1["id"], "CREDIT", "500", "Credit")
        client.patch(
            f"/api/r3/customers/{c1['id']}/consents",
            headers=headers_a,
            json={"whatsapp_opted_in": True, "sms_opted_in": True, "expected_phone": "9876500055"},
        )
        engine = create_db_engine(get_database_config(sqlite_path=str(app_db)))
        sf = create_session_factory(engine)
        now = utc_now()
        rem = MonthlyReminderEngine(sf)
        rem.enqueue_shop_period(shop_id=shop_a, billing_period="2026-09", scheduled_at_utc=now, channels=("SMS",), delivery_namespace="SIMULATION")
        rem.enqueue_shop_period(shop_id=shop_a, billing_period="2026-10", scheduled_at_utc=now, channels=("WHATSAPP", "SMS"), delivery_namespace="TEST")

        with sf() as s:
            sim_log = s.scalar(select(ReminderDeliveryLog).where(ReminderDeliveryLog.delivery_namespace == "SIMULATION"))
            wa_test = s.scalar(select(ReminderDeliveryLog).where(ReminderDeliveryLog.delivery_namespace == "TEST", ReminderDeliveryLog.channel == "WHATSAPP"))
            sms_test = s.scalar(select(ReminderDeliveryLog).where(ReminderDeliveryLog.delivery_namespace == "TEST", ReminderDeliveryLog.channel == "SMS"))
            assert sim_log and wa_test and sms_test
            sim_id, wa_id, sms_id = sim_log.id, wa_test.id, sms_test.id

        calls: list[str] = []
        mock_cfg = MessagingProviderConfig(
            execution_mode="TEST",
            live_enabled=False,
            whatsapp_access_token="wa-tok",
            whatsapp_phone_number_id="9990001234",
            whatsapp_waba_id="waba_exact",
            twilio_account_sid="AC_EXACT",
            twilio_auth_token="tw-tok",
            twilio_from_number="9990001234",
        )
        svc = ProviderDeliveryService(
            sf,
            config=mock_cfg,
            whatsapp_adapter=MetaWhatsAppCloudAdapter(access_token="wa-tok", transport=httpx.MockTransport(lambda r: (calls.append("wa"), httpx.Response(200, json={"messages": [{"id": "wamid.ok"}]}))[1])),
            sms_adapter=TwilioSmsAdapter(account_sid="AC_EXACT", auth_token="tw-tok", transport=httpx.MockTransport(lambda r: (calls.append("sms"), httpx.Response(201, json={"sid": "SMok"}))[1])),
            now_fn=lambda: now,
        )

        # Reject unknown mode and namespace mismatch with zero DB mutations / zero transport calls
        assert svc.execute_provider_log(wa_id, execution_mode="UNKNOWN") == "BLOCKED_EXECUTION_MODE"
        assert svc.execute_provider_log(sim_id, execution_mode="TEST") == "NAMESPACE_MISMATCH"
        assert len(calls) == 0

        # Premature retry and exhausted attempts rejected with zero mutations
        with sf() as s:
            r_wa = s.get(ReminderDeliveryLog, wa_id)
            r_wa.status = "RETRY_PENDING"
            r_wa.next_retry_at = now + timedelta(minutes=5)
            r_sms = s.get(ReminderDeliveryLog, sms_id)
            r_sms.attempt_count = 3
            s.commit()
        assert svc.execute_provider_log(wa_id, execution_mode="TEST") == "RETRY_NOT_DUE"
        assert svc.execute_provider_log(sms_id, execution_mode="TEST") == "ATTEMPTS_EXHAUSTED"
        assert len(calls) == 0

        # Direct execute_provider_log after expired STARTED attempt (WITHOUT calling reconcile first) -> DELIVERY_UNKNOWN, 0 calls
        with sf() as s:
            r_wa = s.get(ReminderDeliveryLog, wa_id)
            r_wa.status = "PROCESSING"
            r_wa.claim_token = "old-crash"
            r_wa.lease_expires_at = now - timedelta(seconds=10)
            s.add(
                ReminderDeliveryAttempt(
                    log_id=wa_id,
                    shop_id=shop_a,
                    channel="WHATSAPP",
                    delivery_namespace="TEST",
                    attempt_id=f"inline-crash:{wa_id}:1",
                    attempt_number=1,
                    provider_name="META_CLOUD_API",
                    started_at=now - timedelta(seconds=150),
                    status="STARTED",
                    created_at=now - timedelta(seconds=150),
                )
            )
            s.commit()
        assert svc.execute_provider_log(wa_id, execution_mode="TEST") == "DELIVERY_UNKNOWN"
        assert len(calls) == 0

        # Exact sender identity: distinct sender sharing last 4 digits ('8880001234' vs '9990001234') MUST NOT match
        with sf() as s:
            r_wa = s.get(ReminderDeliveryLog, wa_id)
            r_wa.status = "PROVIDER_ACCEPTED"
            r_wa.provider_name = "META_CLOUD_API"
            r_wa.provider_account_ref = "waba_exact"
            r_wa.provider_sender_ref = sender_fingerprint("META_CLOUD_API", "waba_exact", "9990001234")
            r_wa.provider_message_id = "wamid.collision.test"
            s.commit()

        wh_test = WebhookService(sf, allow_test_namespace=True)
        wrong_sender = wh_test.process_meta_payload(
            {"entry": [{"id": "waba_exact", "changes": [{"value": {"metadata": {"phone_number_id": "8880001234"}, "statuses": [{"id": "wamid.collision.test", "status": "delivered", "timestamp": "1"}]}}]}]}
        )
        assert wrong_sender.unmatched == 1 and wrong_sender.processed == 0

        exact_sender = wh_test.process_meta_payload(
            {"entry": [{"id": "waba_exact", "changes": [{"value": {"metadata": {"phone_number_id": "9990001234"}, "statuses": [{"id": "wamid.collision.test", "status": "delivered", "timestamp": "1"}]}}]}]}
        )
        assert exact_sender.processed == 1
