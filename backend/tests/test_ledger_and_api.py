"""Integration tests for SQLite ledger math, idempotency, and FastAPI endpoints."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.models import format_inr, paise_to_rupees_str, rupees_to_paise


def test_money_conversion_precision_and_no_floats():
    assert rupees_to_paise("19.99") == 1999
    assert rupees_to_paise("100") == 10000
    assert rupees_to_paise(250) == 25000
    assert paise_to_rupees_str(1999) == "19.99"
    assert paise_to_rupees_str(10000) == "100"
    assert format_inr(125050) == "₹1,250.50"
    assert format_inr(123456700) == "₹12,34,567"

    with pytest.raises(ValueError):
        rupees_to_paise(12.34)  # type: ignore[arg-type]


def test_api_ledger_flow_and_idempotency(tmp_path: Path):
    db_file = str(tmp_path / "test_khata.db")
    app = create_app(db_path=db_file, shop_name="Test Kirana", seed_demo=False)
    client = TestClient(app)

    # Health starts empty
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["customers_count"] == 0

    # Create customer & enforce duplicate-customer conflict check
    c_resp = client.post(
        "/api/customers",
        json={"name": "Anand Rao", "phone": "+91 90000 11111", "preferred_language": "te-IN"},
    )
    assert c_resp.status_code == 201
    cid = c_resp.json()["id"]

    dup_resp = client.post(
        "/api/customers",
        json={"name": "Anand Rao", "phone": "+91 90000 11111", "preferred_language": "en-IN"},
    )
    assert dup_resp.status_code == 409

    distinct_phone_resp = client.post(
        "/api/customers",
        json={"name": "Anand Rao", "phone": "+91 90000 22222", "preferred_language": "en-IN"},
    )
    assert distinct_phone_resp.status_code == 201

    # Voice parse should NOT write to database
    vp = client.post(
        "/api/voice/parse",
        json={"transcript": "Anand Rao khata lo 125.50 rupees add cheyyi", "language": "te-IN"},
    )
    assert vp.status_code == 200
    vp_data = vp.json()
    assert vp_data["requires_confirmation"] is True
    assert vp_data["parsed"]["amount_paise"] == 12550
    assert vp_data["parsed"]["matched_customer_id"] == cid
    assert client.get(f"/api/customers/{cid}").json()["customer"]["balance_paise"] == 0

    # Commit credit transaction
    tx_payload = {
        "client_tx_id": vp_data["suggested_client_tx_id"],
        "customer_id": cid,
        "tx_type": "CREDIT",
        "amount_rupees": "125.50",
        "note": "Sugar & tea",
        "source": "voice",
        "raw_transcript": "Anand Rao khata lo 125.50 rupees add cheyyi",
    }
    tx1 = client.post("/api/transactions", json=tx_payload)
    assert tx1.status_code == 201
    assert tx1.json()["balance_after_paise"] == 12550
    assert tx1.json()["duplicate_prevented"] is False

    # Repeat exact same client_tx_id -> idempotent, no duplicate balance mutation
    tx2 = client.post("/api/transactions", json=tx_payload)
    assert tx2.status_code == 200
    assert tx2.json()["duplicate_prevented"] is True
    assert client.get(f"/api/customers/{cid}").json()["customer"]["balance_paise"] == 12550

    # Commit partial payment
    pay = client.post(
        "/api/transactions",
        json={
            "client_tx_id": "manual-pay-001",
            "customer_id": cid,
            "tx_type": "PAYMENT",
            "amount_rupees": "25.50",
            "note": "Cash",
            "source": "manual",
        },
    )
    assert pay.status_code == 201
    assert pay.json()["balance_after_paise"] == 10000

    # Dashboard reflects exact integer paise totals and today's count
    dash = client.get("/api/dashboard").json()
    assert dash["total_receivable_paise"] == 10000
    assert dash["total_credit_issued_paise"] == 12550
    assert dash["total_payments_collected_paise"] == 2550
    assert dash["today_transactions_count"] == 2

    # Persistent shop name update
    settings_resp = client.patch("/api/settings", json={"shop_name": "Anand General Store"})
    assert settings_resp.status_code == 200
    assert client.get("/api/dashboard").json()["shop_name"] == "Anand General Store"

    # Simulated monthly reminders
    rem = client.post(
        "/api/reminders/simulate-send",
        json={"channel": "whatsapp_preview"},
    )
    assert rem.status_code == 200
    rem_data = rem.json()
    assert rem_data["is_simulated"] is True
    assert rem_data["total_recipients"] == 1
    assert "₹100" in rem_data["previews"][0]["message_text"]
    assert "Anand General Store" in rem_data["previews"][0]["message_text"]

    # Pausing reminder_consent excludes customer from consented reminder previews
    patch_cust = client.patch(f"/api/customers/{cid}", json={"reminder_consent": False})
    assert patch_cust.status_code == 200
    assert patch_cust.json()["reminder_consent"] is False
    rem_paused = client.post(
        "/api/reminders/preview",
        json={"channel": "sms_preview", "respect_consent": True},
    ).json()
    assert rem_paused["total_recipients"] == 0
    assert rem_paused["skipped_unconsented_count"] == 1

    logs = client.get("/api/reminders/logs").json()
    assert len(logs) == 1
    assert logs[0]["is_simulated"] is True

    # Delete customer cascades cleanly and returns deleted summary
    del_resp = client.delete(f"/api/customers/{cid}")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted_id"] == cid
    assert del_resp.json()["deleted_name"] == "Anand Rao"
    assert client.get(f"/api/customers/{cid}").status_code == 404


def test_unknown_customer_voice_credit_atomic_and_cancel_safe(tmp_path: Path):
    db_file = str(tmp_path / "test_voice_flow.db")
    app = create_app(db_path=db_file, shop_name="Kirana Test", seed_demo=True)
    client = TestClient(app)

    # Parse unknown customer natural English credit command
    parse_resp = client.post(
        "/api/voice/parse",
        json={"transcript": "Kiran took products worth 100 rupees.", "language": "en-IN"},
    )
    assert parse_resp.status_code == 200
    parsed_data = parse_resp.json()
    assert parsed_data["intent"] == "CREDIT"
    assert parsed_data["can_commit"] is True
    assert parsed_data["parsed"]["customer_name"] == "Kiran"
    assert parsed_data["parsed"]["matched_customer_id"] is None
    assert parsed_data["parsed"]["current_balance_paise"] == 0
    assert parsed_data["parsed"]["projected_balance_paise"] == 10000

    # Parse does NOT mutate database (cancel safety before confirmation)
    customers_before = client.get("/api/customers").json()
    assert not any(c["name"] == "Kiran" for c in customers_before)

    # Conflicting transcript cannot commit
    conflict_resp = client.post(
        "/api/voice/parse",
        json={"transcript": "Ramesh took 100 rupees and paid 50 rupees.", "language": "en-IN"},
    )
    assert conflict_resp.status_code == 200
    assert conflict_resp.json()["intent"] == "UNKNOWN"
    assert conflict_resp.json()["can_commit"] is False

    # Confirming creates Kiran (optional phone) + ₹100 credit atomically
    commit_payload = {
        "customer_name": "Kiran",
        "tx_type": "CREDIT",
        "amount_paise": 10000,
        "note": "products",
        "raw_transcript": "Kiran took products worth 100 rupees.",
        "source": "voice",
        "client_tx_id": "tx-kiran-atomic-001",
    }
    tx_resp = client.post("/api/transactions", json=commit_payload)
    assert tx_resp.status_code == 201
    tx_data = tx_resp.json()
    assert tx_data["balance_after_paise"] == 10000
    assert tx_data["duplicate_prevented"] is False
    kiran_id = tx_data["customer_id"]

    # Idempotent retry does not double-charge or recreate customer
    replay_resp = client.post("/api/transactions", json=commit_payload)
    assert replay_resp.status_code == 200
    assert replay_resp.json()["id"] == tx_data["id"]
    assert replay_resp.json()["duplicate_prevented"] is True
    assert client.get(f"/api/customers/{kiran_id}").json()["customer"]["balance_paise"] == 10000

    # Read-only voice transaction history endpoint returns passbook entries
    hist_resp = client.post(
        "/api/voice/parse",
        json={"transcript": "Show Kiran's transactions.", "language": "en-IN"},
    )
    assert hist_resp.status_code == 200
    hist_data = hist_resp.json()
    assert hist_data["intent"] == "TRANSACTION_HISTORY"
    assert hist_data["can_commit"] is False
    assert len(hist_data["recent_transactions"]) == 1
    assert hist_data["recent_transactions"][0]["amount_paise"] == 10000


def test_local_tts_endpoints_generate_valid_telugu_and_hindi_wav(tmp_path) -> None:
    import io
    import wave

    app = create_app(db_path=str(tmp_path / "test_tts.db"), seed_demo=False)
    client = TestClient(app)

    status_resp = client.get("/api/tts/status")
    assert status_resp.status_code == 200
    status_data = status_resp.json()
    assert status_data["available"] is True
    assert status_data["engine"] == "espeak-ng"
    assert "te" in status_data["voices"]

    for lang, expected_voice, text in [
        ("te-IN", "te", "లావాదేవీని రద్దు చేశాను. ఖాతాలో ఎలాంటి మార్పులు చేయలేదు."),
        ("te-IN", "te", "Suresh ఖాతాలో ₹750 బాకీ నమోదు చేయాలా? దయచేసి Avunu లేదా Vaddu అని చెప్పండి."),
        ("hi-IN", "hi", "लेनदेन सफलतापूर्वक दर्ज हो गया है।"),
    ]:
        tts_resp = client.post("/api/tts", json={"text": text, "language": lang})
        assert tts_resp.status_code == 200
        assert tts_resp.headers["content-type"].startswith("audio/wav")
        assert tts_resp.headers["x-voicekhata-tts-voice"] == expected_voice
        assert tts_resp.content[:4] == b"RIFF"
        assert tts_resp.content[8:12] == b"WAVE"
        with wave.open(io.BytesIO(tts_resp.content), "rb") as wav_file:
            assert wav_file.getnchannels() == 1
            assert wav_file.getframerate() == 22050
            duration_s = wav_file.getnframes() / float(wav_file.getframerate())
            assert 0.5 < duration_s < 20.0

    blank_resp = client.post("/api/tts", json={"text": "   ", "language": "te-IN"})
    assert blank_resp.status_code == 400
