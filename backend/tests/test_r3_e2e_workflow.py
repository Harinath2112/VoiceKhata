"""Batch 18.11 — Complete 24-Step End-to-End Merchant Workflow Integration Test."""

from __future__ import annotations

import csv
import io
from pathlib import Path

from fastapi.testclient import TestClient

from backend.auth.config import get_auth_config
from backend.auth.otp_provider import SimulatedDevOtpProvider
from backend.main import create_app


def test_p18_11_complete_24_step_merchant_e2e_workflow(tmp_path: Path) -> None:
    """Exercise all 24 merchant E2E steps from signup/OTP to reports/CSV/logout."""
    db_file = tmp_path / "r3_p18_11_e2e.db"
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

    with TestClient(app) as client:
        # 1-3. Signup + OTP verification + shop creation + preferred language
        reg_req = client.post(
            "/api/auth/register/request-otp",
            json={
                "owner_name": "E2E Merchant",
                "phone": "9876540001",
                "shop_name": "E2E Kirana",
                "location": "Hyderabad",
                "preferred_language": "te-IN",
                "terms_accepted": True,
            },
        )
        assert reg_req.status_code == 200
        otp = provider.get_latest_for_test("+919876540001", "REGISTER")
        assert otp is not None
        reg_ver = client.post(
            "/api/auth/register/verify-otp",
            json={
                "challenge_id": reg_req.json()["challenge_id"],
                "phone": "9876540001",
                "otp": otp,
            },
        )
        assert reg_ver.status_code in (200, 201)
        sess = reg_ver.json()
        shop_id = sess["active_shop_id"]
        headers = {
            "Authorization": f"Bearer {sess['access_token']}",
            "X-Shop-Id": str(shop_id),
            "X-Shop-Context-Version": str(sess["shop_context_version"]),
        }

        # 4-5. Session /me + subsequent OTP login flow + Dashboard
        assert client.get("/api/auth/me", headers=headers).status_code == 200
        login_req = client.post("/api/auth/login/request-otp", json={"phone": "9876540001"})
        assert login_req.status_code == 200
        login_otp = provider.get_latest_for_test("+919876540001", "LOGIN")
        assert login_otp is not None
        login_ver = client.post(
            "/api/auth/login/verify-otp",
            json={"challenge_id": login_req.json()["challenge_id"], "phone": "9876540001", "otp": login_otp},
        )
        assert login_ver.status_code == 200
        sess2 = login_ver.json()
        assert sess2["active_shop_id"] == shop_id
        headers = {
            "Authorization": f"Bearer {sess2['access_token']}",
            "X-Shop-Id": str(shop_id),
            "X-Shop-Context-Version": str(sess2["shop_context_version"]),
        }
        assert client.get("/api/auth/me", headers=headers).status_code == 200
        dash0 = client.get("/api/r3/dashboard", headers=headers)
        assert dash0.status_code == 200 and dash0.json()["total_outstanding_paise"] == 0

        # 6-7. Customer creation + phone & consent preferences
        c_ram = client.post(
            "/api/r3/customers",
            headers=headers,
            json={"name": "Ramesh", "phone": "9876500001"},
        )
        assert c_ram.status_code == 201
        cid_ram = c_ram.json()["id"]
        assert (
            client.patch(
                f"/api/r3/customers/{cid_ram}/consents",
                headers=headers,
                json={"whatsapp_opted_in": True, "sms_opted_in": True, "expected_phone": "9876500001"},
            ).status_code
            == 200
        )

        # 8. Existing-customer credit (₹500)
        pv1 = client.post(
            "/api/r3/transactions/preview",
            headers=headers,
            json={"customer_id": cid_ram, "tx_type": "CREDIT", "amount_rupees": "500", "note": "Rice"},
        ).json()
        cm1 = client.post(
            "/api/r3/transactions",
            headers=headers,
            json={
                "customer_id": cid_ram,
                "tx_type": "CREDIT",
                "amount_paise": pv1["amount_paise"],
                "note": "Rice",
                "source": "MANUAL",
                "client_tx_id": pv1["client_tx_id"],
                "confirmation_token": pv1["confirmation_token"],
            },
        )
        assert cm1.status_code == 201

        # 9. Unknown customer voice parse fails closed -> create Vikram -> voice credit ₹250 -> commit
        vp_unk = client.post(
            "/api/r3/voice/parse",
            headers=headers,
            json={"transcript": "Add 250 rupees credit to Vikram", "language": "en-IN"},
        ).json()
        assert vp_unk["can_commit"] is False and vp_unk["confirmation_token"] is None
        c_vik = client.post(
            "/api/r3/customers",
            headers=headers,
            json={"name": "Vikram", "phone": "9876500009"},
        )
        assert c_vik.status_code == 201
        cid_vik = c_vik.json()["id"]
        vp_new = client.post(
            "/api/r3/voice/parse",
            headers=headers,
            json={"transcript": "Add 250 rupees credit to Vikram", "language": "en-IN"},
        ).json()
        assert vp_new["can_commit"] is True and vp_new["confirmation_token"]
        assert vp_new["parsed"]["matched_customer_id"] == cid_vik
        assert vp_new["parsed"]["amount_paise"] == 25000
        assert vp_new["projected_balance_paise"] == 25000
        assert client.get(f"/api/r3/customers/{cid_vik}", headers=headers).json()["customer"]["balance_paise"] == 0
        cm_new = client.post(
            "/api/r3/transactions",
            headers=headers,
            json={
                "customer_id": cid_vik,
                "tx_type": "CREDIT",
                "amount_paise": 25000,
                "note": "Voice credit",
                "source": "VOICE",
                "client_tx_id": vp_new["client_tx_id"],
                "confirmation_token": vp_new["confirmation_token"],
            },
        )
        assert cm_new.status_code == 201
        vik_after = client.get(f"/api/r3/customers/{cid_vik}", headers=headers).json()
        assert vik_after["customer"]["balance_paise"] == 25000
        assert len(vik_after["transactions"]) == 1

        # 10-11. Financial preview + positive confirmation (₹300 credit to Ramesh -> ₹800)
        pv2 = client.post(
            "/api/r3/transactions/preview",
            headers=headers,
            json={"customer_id": cid_ram, "tx_type": "CREDIT", "amount_rupees": "300", "note": "Dal"},
        ).json()
        cm2 = client.post(
            "/api/r3/transactions",
            headers=headers,
            json={
                "customer_id": cid_ram,
                "tx_type": "CREDIT",
                "amount_paise": pv2["amount_paise"],
                "note": "Dal",
                "source": "MANUAL",
                "client_tx_id": pv2["client_tx_id"],
                "confirmation_token": pv2["confirmation_token"],
            },
        )
        assert cm2.status_code == 201
        tx2_id = cm2.json()["id"]

        # 12. Cancellation safety (cancelled token cannot commit)
        pv_can = client.post(
            "/api/r3/transactions/preview",
            headers=headers,
            json={"customer_id": cid_ram, "tx_type": "CREDIT", "amount_rupees": "100", "note": "Cancel me"},
        ).json()
        can_res = client.post(
            "/api/r3/transactions/cancel",
            headers=headers,
            json={"client_tx_id": pv_can["client_tx_id"], "confirmation_token": pv_can["confirmation_token"]},
        )
        assert can_res.status_code == 200 and can_res.json()["cancelled"] is True
        replay_can = client.post(
            "/api/r3/transactions",
            headers=headers,
            json={
                "customer_id": cid_ram,
                "tx_type": "CREDIT",
                "amount_paise": pv_can["amount_paise"],
                "note": "Cancel me",
                "source": "MANUAL",
                "client_tx_id": pv_can["client_tx_id"],
                "confirmation_token": pv_can["confirmation_token"],
            },
        )
        assert replay_can.status_code in (400, 409)

        # 13. Repayment (₹200 for Ramesh -> ₹600)
        pv_pay = client.post(
            "/api/r3/transactions/preview",
            headers=headers,
            json={"customer_id": cid_ram, "tx_type": "PAYMENT", "amount_rupees": "200", "note": "Cash"},
        ).json()
        assert (
            client.post(
                "/api/r3/transactions",
                headers=headers,
                json={
                    "customer_id": cid_ram,
                    "tx_type": "PAYMENT",
                    "amount_paise": pv_pay["amount_paise"],
                    "note": "Cash",
                    "source": "MANUAL",
                    "client_tx_id": pv_pay["client_tx_id"],
                    "confirmation_token": pv_pay["confirmation_token"],
                },
            ).status_code
            == 201
        )

        # 14-16. Exact balance reconciliation, passbook history & transaction detail
        dash1 = client.get("/api/r3/dashboard", headers=headers).json()
        assert dash1["total_outstanding_paise"] == 85000  # Ramesh 60000 + Vikram 25000
        ram_detail = client.get(f"/api/r3/customers/{cid_ram}", headers=headers).json()
        assert ram_detail["customer"]["balance_paise"] == 60000
        assert len(ram_detail["transactions"]) == 3
        tx_detail = client.get(f"/api/r3/transactions/{tx2_id}", headers=headers)
        assert tx_detail.status_code == 200 and tx_detail.json()["transaction"]["amount_paise"] == 30000

        # 17-19. Voice query + intelligent total + conversational follow-up
        q_tot = client.post(
            "/api/r3/voice/parse",
            headers=headers,
            json={"transcript": "What is the total pending balance?", "language": "en-IN"},
        ).json()
        assert q_tot["can_commit"] is False and q_tot["query_result"]["amount_paise"] == 85000

        q_ram = client.post(
            "/api/r3/voice/parse",
            headers=headers,
            json={"transcript": "How much does Ramesh owe?", "language": "en-IN"},
        ).json()
        assert q_ram["query_result"]["amount_paise"] == 60000
        ctx_tok = q_ram["context_token"]
        q_fol = client.post(
            "/api/r3/voice/parse",
            headers=headers,
            json={"transcript": "Show his transactions", "language": "en-IN", "context_token": ctx_tok},
        ).json()
        assert q_fol["query_result"]["query_intent"] == "CUSTOMER_HISTORY"
        assert q_fol["query_result"]["customer_ids"] == [cid_ram]
        assert len(q_fol["query_result"]["transactions"]) == 3

        # 20-21. Monthly reminder settings & simulated dispatch
        rem_upd = client.patch(
            "/api/r3/reminders/settings",
            headers=headers,
            json={
                "auto_reminders_enabled": True,
                "reminder_whatsapp_enabled": True,
                "reminder_sms_enabled": True,
            },
        )
        assert rem_upd.status_code == 200
        rem_prev = client.get("/api/r3/reminders/preview", headers=headers)
        assert rem_prev.status_code == 200
        ram_prev = next(p for p in rem_prev.json() if p["customer_id"] == cid_ram)
        assert ram_prev["balance_paise"] == 60000
        assert ram_prev["masked_phone"].endswith("0001")
        assert ram_prev["whatsapp_opted_in"] is True
        rem_log = client.post(
            "/api/r3/reminders/dispatch",
            headers=headers,
            json={"customer_ids": [cid_ram], "channel": "WHATSAPP"},
        )
        assert rem_log.status_code == 200
        rem_body = rem_log.json()
        assert rem_body["is_simulated"] is True
        assert client.get("/api/r3/reminders/provider-readiness", headers=headers).json()["live_enabled"] is False

        # 22-23. Reports & CSV export parity
        rep_ov = client.get("/api/r3/reports/overview?preset=today", headers=headers).json()
        assert rep_ov["metrics"]["closing_balance_paise"] == 85000
        for rt in ("balances", "transactions", "overview"):
            csv_r = client.get(f"/api/r3/reports/export?report_type={rt}&preset=today", headers=headers)
            assert csv_r.status_code == 200 and csv_r.content.startswith(b"\xef\xbb\xbf")
        bal_rows = list(
            csv.DictReader(
                io.StringIO(
                    client.get("/api/r3/reports/export?report_type=balances&preset=today", headers=headers)
                    .content.decode("utf-8-sig")
                )
            )
        )
        ram_csv = next(r for r in bal_rows if r["Customer ID"] == str(cid_ram))
        assert ram_csv["Closing Balance (INR)"] == "600.00"
        vik_csv = next(r for r in bal_rows if r["Customer ID"] == str(cid_vik))
        assert vik_csv["Closing Balance (INR)"] == "250.00"
        tx_rows = list(
            csv.DictReader(
                io.StringIO(
                    client.get("/api/r3/reports/export?report_type=transactions&preset=today", headers=headers)
                    .content.decode("utf-8-sig")
                )
            )
        )
        assert len(tx_rows) == 4

        # 24. Persist language update via settings endpoint & logout
        upd_set = client.patch(
            "/api/r3/settings",
            headers=headers,
            json={"default_language": "hi-IN"},
        )
        assert upd_set.status_code == 200 and upd_set.json()["default_language"] == "hi-IN"
        assert client.get("/api/r3/settings", headers=headers).json()["default_language"] == "hi-IN"
        q_hi = client.post(
            "/api/r3/voice/parse",
            headers=headers,
            json={"transcript": "How much does Ramesh owe?", "language": "hi-IN"},
        )
        assert q_hi.status_code == 200
        assert any("\u0900" <= ch <= "\u097f" for ch in q_hi.json()["spoken_reply"])
        assert client.post("/api/auth/logout", headers=headers).status_code == 200
        assert client.get("/api/auth/me", headers=headers).status_code == 401
