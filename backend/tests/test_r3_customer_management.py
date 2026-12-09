"""Targeted Phase 10 tests for Advanced Customer Management, Passbook, RBAC, and Voice context."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.auth.config import get_auth_config
from backend.auth.otp_provider import SimulatedDevOtpProvider
from backend.main import create_app


def _make_app(tmp_path: Path, name: str = "r3_p10.db"):
    db_file = tmp_path / name
    auth_cfg = get_auth_config(
        env="test",
        auth_secret="test-auth-secret-32-chars-minimum-10",
        otp_secret="test-otp-secret-32-chars-minimum-010",
        refresh_secret="test-refresh-secret-32-chars-min-010",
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
    return app, provider


def _register_owner(
    client: TestClient,
    provider: SimulatedDevOtpProvider,
    phone: str,
    shop_name: str,
) -> tuple[dict[str, str], int]:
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
    assert v1.status_code == 201, v1.text
    body = v1.json()
    headers = {
        "Authorization": f"Bearer {body['access_token']}",
        "X-Shop-Id": str(body["active_shop_id"]),
        "X-Shop-Context-Version": str(body["shop_context_version"]),
    }
    return headers, int(body["active_shop_id"])


def test_p10_directory_duplicates_passbook_archive_restore_and_voice_context(
    tmp_path: Path,
) -> None:
    app, provider = _make_app(tmp_path)
    with TestClient(app) as client:
        headers_a, shop_a = _register_owner(client, provider, "9876501100", "Kirana A")
        headers_b, _shop_b = _register_owner(client, provider, "9876502200", "Kirana B")

        # 1. Create customer without phone and with normalized Indian phone
        c_nophone = client.post(
            "/api/r3/customers",
            headers=headers_a,
            json={"name": "ರಮೇಶ್", "preferred_language": "kn-IN"},
        )
        assert c_nophone.status_code == 201, c_nophone.text
        cid_nophone = c_nophone.json()["id"]
        assert c_nophone.json()["phone"] == ""
        assert c_nophone.json()["whatsapp_opted_in"] is False
        assert c_nophone.json()["sms_opted_in"] is False
        assert c_nophone.json()["messaging_eligible"] is False

        # Consent cannot be enabled without a valid phone
        no_phone_consent = client.patch(
            f"/api/r3/customers/{cid_nophone}/consents",
            headers=headers_a,
            json={"whatsapp_opted_in": True},
        )
        assert no_phone_consent.status_code == 400

        c_ramesh = client.post(
            "/api/r3/customers",
            headers=headers_a,
            json={
                "name": "Ramesh Kumar",
                "phone": "9876509999",
                "address": "MG Road",
                "preferred_language": "en-IN",
            },
        )
        assert c_ramesh.status_code == 201, c_ramesh.text
        cid_ramesh = c_ramesh.json()["id"]
        assert c_ramesh.json()["phone"] == "9876509999"
        # Consent is NOT auto-granted merely because phone is provided
        assert c_ramesh.json()["whatsapp_opted_in"] is False
        assert c_ramesh.json()["sms_opted_in"] is False

        # 2. Duplicate detection is shop-scoped and allows shared family phones
        dup_a = client.get(
            "/api/r3/customers/check-duplicate",
            headers=headers_a,
            params={"name": "Ramesh Kumar", "phone": "9876509999"},
        )
        assert dup_a.status_code == 200
        assert len(dup_a.json()) == 1
        assert dup_a.json()[0]["match_reason"] == "EXACT_PHONE"

        # Shop B must NOT see Shop A's customer in duplicate check
        dup_b = client.get(
            "/api/r3/customers/check-duplicate",
            headers=headers_b,
            params={"name": "Ramesh Kumar", "phone": "9876509999"},
        )
        assert dup_b.status_code == 200
        assert dup_b.json() == []

        # 3. Record transactions for both no-phone customer and Ramesh
        for cid, tx_type, rupees, note in [
            (cid_nophone, "CREDIT", "300", "Rice bag"),
            (cid_ramesh, "CREDIT", "500", "Sugar & oil"),
            (cid_ramesh, "PAYMENT", "200", "Part cash"),
            (cid_ramesh, "CREDIT", "100", "Tea powder"),
        ]:
            pv = client.post(
                "/api/r3/transactions/preview",
                headers=headers_a,
                json={"customer_id": cid, "tx_type": tx_type, "amount_rupees": rupees, "note": note},
            )
            assert pv.status_code == 200, pv.text
            cm = client.post(
                "/api/r3/transactions",
                headers=headers_a,
                json={
                    "customer_id": cid,
                    "tx_type": tx_type,
                    "amount_paise": pv.json()["amount_paise"],
                    "note": note,
                    "source": "MANUAL",
                    "client_tx_id": pv.json()["client_tx_id"],
                    "confirmation_token": pv.json()["confirmation_token"],
                },
            )
            assert cm.status_code == 201, cm.text

        # 4. Passbook summary and filtered running balance accuracy
        # Chronological for Ramesh: +50000 (bal 50000), -20000 (bal 30000), +10000 (bal 40000)
        detail_filtered = client.get(
            f"/api/r3/customers/{cid_ramesh}",
            headers=headers_a,
            params={"tx_type": "PAYMENT"},
        )
        assert detail_filtered.status_code == 200
        det_body = detail_filtered.json()
        assert det_body["financial_summary"]["total_credit_paise"] == 60000
        assert det_body["financial_summary"]["total_payment_paise"] == 20000
        assert det_body["financial_summary"]["current_balance_paise"] == 40000
        assert det_body["financial_summary"]["transaction_count"] == 3
        assert len(det_body["transactions"]) == 1
        # Filtered running balance must still be 30000 (NOT -20000 from a zero opening balance!)
        assert det_body["transactions"][0]["running_balance_paise"] == 30000

        # 5. Directory search (Unicode + phone), sorting, pagination
        dir_resp = client.get(
            "/api/r3/customers/directory",
            headers=headers_a,
            params={"sort_by": "balance_desc", "page": 1, "page_size": 1},
        )
        assert dir_resp.status_code == 200
        dir_body = dir_resp.json()
        assert dir_body["total_count"] == 2
        assert dir_body["total_pages"] == 2
        assert len(dir_body["items"]) == 1
        assert dir_body["items"][0]["id"] == cid_ramesh
        assert dir_body["summary"]["total_outstanding_paise"] == 70000

        unicode_search = client.get(
            "/api/r3/customers/directory",
            headers=headers_a,
            params={"q": "ರಮೇಶ್"},
        )
        assert unicode_search.status_code == 200
        assert [i["id"] for i in unicode_search.json()["items"]] == [cid_nophone]

        # 6. Archive preserves outstanding debt in dashboard & directory summary; blocks new tx; restore reactivates
        arch = client.post(f"/api/r3/customers/{cid_ramesh}/archive", headers=headers_a)
        assert arch.status_code == 200
        assert arch.json()["is_archived"] is True

        dash = client.get("/api/r3/dashboard", headers=headers_a)
        assert dash.status_code == 200
        assert dash.json()["total_outstanding_paise"] == 70000

        blocked_pv = client.post(
            "/api/r3/transactions/preview",
            headers=headers_a,
            json={"customer_id": cid_ramesh, "tx_type": "CREDIT", "amount_rupees": "50"},
        )
        assert blocked_pv.status_code == 400

        restored = client.post(f"/api/r3/customers/{cid_ramesh}/restore", headers=headers_a)
        assert restored.status_code == 200
        assert restored.json()["is_archived"] is False

        # 7. Consent update & withdrawal
        c_on = client.patch(
            f"/api/r3/customers/{cid_ramesh}/consents",
            headers=headers_a,
            json={"whatsapp_opted_in": True, "sms_opted_in": True, "expected_phone": "9876509999"},
        )
        assert c_on.status_code == 200
        assert c_on.json()["messaging_eligible"] is True

        c_off = client.patch(
            f"/api/r3/customers/{cid_ramesh}/consents",
            headers=headers_a,
            json={"whatsapp_opted_in": False, "sms_opted_in": False},
        )
        assert c_off.status_code == 200
        assert c_off.json()["messaging_eligible"] is False

        # Re-enable consent, then change phone -> existing consent must be revoked automatically
        c_on_again = client.patch(
            f"/api/r3/customers/{cid_ramesh}/consents",
            headers=headers_a,
            json={"whatsapp_opted_in": True, "sms_opted_in": True, "expected_phone": "9876509999"},
        )
        assert c_on_again.status_code == 200
        assert c_on_again.json()["whatsapp_opted_in"] is True
        assert c_on_again.json()["sms_opted_in"] is True

        phone_changed = client.patch(
            f"/api/r3/customers/{cid_ramesh}",
            headers=headers_a,
            json={"phone": "9876508888"},
        )
        assert phone_changed.status_code == 200
        assert phone_changed.json()["phone"] == "9876508888"
        assert phone_changed.json()["whatsapp_opted_in"] is False
        assert phone_changed.json()["sms_opted_in"] is False
        assert phone_changed.json()["messaging_eligible"] is False

        # Re-enable, then remove phone -> consent revoked automatically
        assert (
            client.patch(
                f"/api/r3/customers/{cid_ramesh}/consents",
                headers=headers_a,
                json={"sms_opted_in": True, "expected_phone": "9876508888"},
            ).json()["sms_opted_in"]
            is True
        )
        phone_removed = client.patch(
            f"/api/r3/customers/{cid_ramesh}",
            headers=headers_a,
            json={"phone": ""},
        )
        assert phone_removed.status_code == 200
        assert phone_removed.json()["phone"] == ""
        assert phone_removed.json()["sms_opted_in"] is False
        assert phone_removed.json()["messaging_eligible"] is False

        # Restore phone for remaining checks
        assert (
            client.patch(
                f"/api/r3/customers/{cid_ramesh}",
                headers=headers_a,
                json={"phone": "9876509999"},
            ).status_code
            == 200
        )

        # Same-timestamp transactions preserve deterministic chronological running balances across pagination
        from datetime import datetime, timezone
        from backend.db.models import LedgerTransaction
        from backend.db.session import create_db_engine, create_session_factory
        from backend.db.config import get_database_config

        same_ts = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)
        eng = create_db_engine(get_database_config(sqlite_path=str(tmp_path / "r3_p10.db")))
        sf = create_session_factory(eng)
        with sf() as s:
            s.add_all(
                [
                    LedgerTransaction(
                        shop_id=shop_a,
                        customer_id=cid_ramesh,
                        client_tx_id="same-ts-1",
                        tx_type="CREDIT",
                        amount_paise=15000,
                        note="Same ts 1",
                        source="manual",
                        created_at=same_ts,
                    ),
                    LedgerTransaction(
                        shop_id=shop_a,
                        customer_id=cid_ramesh,
                        client_tx_id="same-ts-2",
                        tx_type="PAYMENT",
                        amount_paise=5000,
                        note="Same ts 2",
                        source="manual",
                        created_at=same_ts,
                    ),
                ]
            )
            s.commit()

        p1_same = client.get(
            f"/api/r3/customers/{cid_ramesh}",
            headers=headers_a,
            params={"page": 1, "page_size": 2},
        ).json()
        assert len(p1_same["transactions"]) == 2
        # Latest first (same-ts-2 PAYMENT -5000 -> bal 50000; same-ts-1 CREDIT +15000 -> bal 55000)
        assert p1_same["transactions"][0]["client_tx_id"] == "same-ts-2"
        assert p1_same["transactions"][0]["running_balance_paise"] == 50000
        assert p1_same["transactions"][1]["client_tx_id"] == "same-ts-1"
        assert p1_same["transactions"][1]["running_balance_paise"] == 55000

        # 8. Voice selected_customer_id context: never overrides a different spoken customer & ignores cross-shop ID
        # Cross-shop customer ID must be ignored safely
        cross_voice = client.post(
            "/api/r3/voice/parse",
            headers=headers_b,
            json={"transcript": "Add 100 rupees credit", "language": "en-IN", "selected_customer_id": cid_ramesh},
        )
        assert cross_voice.status_code == 200
        assert cross_voice.json()["can_commit"] is False
        assert cross_voice.json()["parsed"]["matched_customer_id"] is None

        # Same-shop selected_customer_id helps when no customer name is spoken, without auto-committing
        ctx_voice = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Add 100 rupees credit", "language": "en-IN", "selected_customer_id": cid_ramesh},
        )
        assert ctx_voice.status_code == 200
        assert ctx_voice.json()["parsed"]["matched_customer_id"] == cid_ramesh
        assert ctx_voice.json()["can_commit"] is True
        assert ctx_voice.json()["confirmation_token"] is not None

        # Explicit different spoken name must NOT be overridden by selected_customer_id
        other_voice = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={
                "transcript": "Add 100 rupees credit to UnknownPerson",
                "language": "en-IN",
                "selected_customer_id": cid_ramesh,
            },
        )
        assert other_voice.status_code == 200
        assert other_voice.json()["parsed"]["matched_customer_id"] != cid_ramesh

        # Stale shop-context version header rejected on customer mutation
        stale_arch = client.post(
            f"/api/r3/customers/{cid_ramesh}/archive",
            headers={**headers_a, "X-Shop-Context-Version": "999"},
        )
        assert stale_arch.status_code == 409

        # Cross-shop direct customer detail access rejected
        assert client.get(f"/api/r3/customers/{cid_ramesh}", headers=headers_b).status_code == 404


def test_p10_employee_cannot_archive_restore_or_change_consents(tmp_path: Path) -> None:
    app, provider = _make_app(tmp_path, "r3_p10_rbac.db")
    with TestClient(app) as client:
        owner_headers, _shop_id = _register_owner(client, provider, "9876503300", "RBAC Shop")

        # Invite employee & accept
        inv = client.post(
            "/api/r3/team/invitations",
            headers=owner_headers,
            json={"phone": "9876504400", "employee_name": "Staff 1"},
        )
        assert inv.status_code == 201, inv.text

        with TestClient(app) as emp_client:
            req = emp_client.post("/api/auth/join/request-otp", json={"phone": "9876504400"})
            assert req.status_code == 200, req.text
            otp = provider.get_latest_for_test("+919876504400", "JOIN_INVITE")
            assert otp is not None
            ver = emp_client.post(
                "/api/auth/join/verify-otp",
                json={"challenge_id": req.json()["challenge_id"], "phone": "9876504400", "otp": otp},
            )
            assert ver.status_code == 200, ver.text
            emp_tok = ver.json()["access_token"]
            inv_id = inv.json()["id"]
            acc = emp_client.post(
                f"/api/r3/invitations/{inv_id}/accept",
                headers={"Authorization": f"Bearer {emp_tok}"},
            )
            assert acc.status_code == 200, acc.text
            sel = emp_client.post(
                "/api/auth/select-shop",
                headers={"Authorization": f"Bearer {emp_tok}"},
                json={"shop_id": _shop_id},
            )
            assert sel.status_code == 200, sel.text
            sel_body = sel.json()
            emp_headers = {
                "Authorization": f"Bearer {sel_body['access_token']}",
                "X-Shop-Id": str(sel_body["active_shop_id"]),
                "X-Shop-Context-Version": str(sel_body["shop_context_version"]),
            }

            c = emp_client.post("/api/r3/customers", headers=emp_headers, json={"name": "Mohan"})
            assert c.status_code == 201, c.text
            cid = c.json()["id"]

            assert emp_client.post(f"/api/r3/customers/{cid}/archive", headers=emp_headers).status_code == 403
            assert emp_client.post(f"/api/r3/customers/{cid}/restore", headers=emp_headers).status_code == 403
            assert (
                emp_client.patch(
                    f"/api/r3/customers/{cid}/consents",
                    headers=emp_headers,
                    json={"sms_opted_in": True},
                ).status_code
                == 403
            )
