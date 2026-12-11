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
        from datetime import timedelta, timezone
        from sqlalchemy import func, select
        from backend.db.models import LedgerTransaction
        from backend.db.session import create_db_engine, create_session_factory
        from backend.db.config import get_database_config

        eng = create_db_engine(get_database_config(sqlite_path=str(tmp_path / "r3_p10.db")))
        sf = create_session_factory(eng)
        with sf() as s:
            latest_ts = s.scalar(
                select(func.max(LedgerTransaction.created_at)).where(
                    LedgerTransaction.customer_id == cid_ramesh
                )
            )
            assert latest_ts is not None
            if latest_ts.tzinfo is None:
                latest_ts = latest_ts.replace(tzinfo=timezone.utc)
            same_ts = latest_ts + timedelta(seconds=5)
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


def test_p18_4_1_ambiguous_duplicate_customer_disambiguation(tmp_path: Path) -> None:
    """DEF-P18-005: Duplicate or equally matched active customers require explicit selection."""
    app, provider = _make_app(tmp_path, "r3_ambig.db")
    with TestClient(app) as client:
        headers_a, _shop_a = _register_owner(client, provider, "9876511100", "Kirana A")
        headers_b, _shop_b = _register_owner(client, provider, "9876522200", "Kirana B")

        v1 = client.post(
            "/api/r3/customers",
            headers=headers_a,
            json={"name": "Vijay", "phone": "9876500001"},
        ).json()
        v2 = client.post(
            "/api/r3/customers",
            headers=headers_a,
            json={"name": "  vijay  ", "phone": "9876500002"},
        ).json()
        # Same name in unauthorized Shop B must never leak into Shop A candidates
        vb = client.post(
            "/api/r3/customers",
            headers=headers_b,
            json={"name": "Vijay", "phone": "9876500099"},
        ).json()

        # Give v1 a 50000 paise balance so both credit and repayment ambiguity can be tested
        pv0 = client.post(
            "/api/r3/transactions/preview",
            headers=headers_a,
            json={"customer_id": v1["id"], "tx_type": "CREDIT", "amount_rupees": "500"},
        ).json()
        assert (
            client.post(
                "/api/r3/transactions",
                headers=headers_a,
                json={
                    "customer_id": v1["id"],
                    "tx_type": "CREDIT",
                    "amount_paise": 50000,
                    "client_tx_id": pv0["client_tx_id"],
                    "confirmation_token": pv0["confirmation_token"],
                },
            ).status_code
            == 201
        )

        # AMB-01, AMB-02, AMB-06, AMB-08: Identical/normalized names require disambiguation, mask phones, no token
        res_credit = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Add 100 rupees credit to Vijay", "language": "en-IN"},
        )
        assert res_credit.status_code == 200
        body = res_credit.json()
        assert body["can_commit"] is False
        assert body["confirmation_token"] is None
        assert body["disambiguation_token"] is not None
        assert body["parsed"]["matched_customer_id"] is None
        cands = body["parsed"]["candidate_customers"]
        assert {c["id"] for c in cands} == {v1["id"], v2["id"]}
        assert vb["id"] not in {c["id"] for c in cands}
        assert all("98765000" not in (c["phone"] or "") for c in cands)
        disambig_tok = body["disambiguation_token"]

        # Passive profile context (no disambiguation_token) must NOT resolve an ambiguous spoken name
        r_passive = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={
                "transcript": "Add 100 rupees credit to Vijay",
                "language": "en-IN",
                "selected_customer_id": v1["id"],
            },
        ).json()
        assert r_passive["can_commit"] is False
        assert r_passive["confirmation_token"] is None
        assert r_passive["parsed"]["matched_customer_id"] is None

        # AMB-09, AMB-10, AMB-11, AMB-12: Repayment, balance, history, and contextual ambiguity
        r_repay_amb = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Vijay paid 100 rupees", "language": "en-IN"},
        ).json()
        assert r_repay_amb["can_commit"] is False
        assert r_repay_amb["confirmation_token"] is None
        assert r_repay_amb["parsed"]["matched_customer_id"] is None
        assert {c["id"] for c in r_repay_amb["parsed"]["candidate_customers"]} == {v1["id"], v2["id"]}

        for q_tr in ("What is Vijay balance", "Show Vijay transactions", "Add 100 rupees to him"):
            r_q_amb = client.post(
                "/api/r3/voice/parse",
                headers=headers_a,
                json={"transcript": q_tr, "language": "en-IN"},
            ).json()
            assert r_q_amb["can_commit"] is False
            assert r_q_amb["confirmation_token"] is None
            assert r_q_amb["intent"] == "CLARIFICATION_NEEDED"
            assert r_q_amb["history_transactions"] == []
            assert r_q_amb["current_balance_paise"] is None

        # Regional-language ambiguous commands (real Hindi, Telugu, Tamil, Kannada text)
        for reg_lang, reg_tr in (
            ("hi-IN", "विजय के खाते में 100 रुपये जोड़ो"),
            ("te-IN", "విజయ్ ఖాతాలో 100 రూపాయలు వేయి"),
            ("ta-IN", "விஜய் கணக்கில் 100 ரூபாய் கடன் சேர்"),
            ("kn-IN", "ವಿಜಯ್ ಖಾತೆಗೆ 100 ರೂಪಾಯಿ ಸಾಲ ಸೇರಿಸಿ"),
        ):
            r_reg = client.post(
                "/api/r3/voice/parse",
                headers=headers_a,
                json={"transcript": reg_tr, "language": reg_lang},
            ).json()
            assert r_reg["can_commit"] is False, (reg_lang, r_reg)
            assert r_reg["confirmation_token"] is None

        # AMB-20: Foreign or invalid selected_customer_id cannot resolve ambiguity even with disambiguation_token
        r_foreign = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={
                "transcript": "Add 100 rupees credit to Vijay",
                "language": "en-IN",
                "selected_customer_id": vb["id"],
                "disambiguation_token": disambig_tok,
            },
        ).json()
        assert r_foreign["can_commit"] is False and r_foreign["confirmation_token"] is None

        # AMB-14: Explicitly select and confirm FIRST candidate (v1)
        r_sel1 = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={
                "transcript": "Add 100 rupees credit to Vijay",
                "language": "en-IN",
                "selected_customer_id": v1["id"],
                "disambiguation_token": disambig_tok,
            },
        ).json()
        assert r_sel1["can_commit"] is True and r_sel1["parsed"]["matched_customer_id"] == v1["id"]
        assert (
            client.post(
                "/api/r3/transactions",
                headers=headers_a,
                json={
                    "customer_id": v1["id"],
                    "tx_type": "CREDIT",
                    "amount_paise": 10000,
                    "client_tx_id": r_sel1["client_tx_id"],
                    "confirmation_token": r_sel1["confirmation_token"],
                },
            ).status_code
            == 201
        )
        assert client.get(f"/api/r3/customers/{v1['id']}", headers=headers_a).json()["customer"]["balance_paise"] == 60000
        assert client.get(f"/api/r3/customers/{v2['id']}", headers=headers_a).json()["customer"]["balance_paise"] == 0

        # AMB-15: Explicitly select and confirm SECOND candidate (v2) with real Hindi transcript
        r_hi_amb = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "विजय के खाते में 100 रुपये जोड़ो", "language": "hi-IN"},
        ).json()
        r_sel2 = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={
                "transcript": "विजय के खाते में 100 रुपये जोड़ो",
                "language": "hi-IN",
                "selected_customer_id": v2["id"],
                "disambiguation_token": r_hi_amb["disambiguation_token"],
            },
        ).json()
        assert r_sel2["can_commit"] is True and r_sel2["parsed"]["matched_customer_id"] == v2["id"]
        assert (
            client.post(
                "/api/r3/transactions",
                headers=headers_a,
                json={
                    "customer_id": v2["id"],
                    "tx_type": "CREDIT",
                    "amount_paise": 10000,
                    "client_tx_id": r_sel2["client_tx_id"],
                    "confirmation_token": r_sel2["confirmation_token"],
                },
            ).status_code
            == 201
        )
        assert client.get(f"/api/r3/customers/{v1['id']}", headers=headers_a).json()["customer"]["balance_paise"] == 60000
        assert client.get(f"/api/r3/customers/{v2['id']}", headers=headers_a).json()["customer"]["balance_paise"] == 10000

        # AMB-18: Shop A -> Shop B -> Shop A context switch invalidates disambiguation_token
        shop_a2 = client.post(
            "/api/auth/shops",
            headers=headers_a,
            json={"shop_name": "Kirana A2", "location": "Hyderabad", "preferred_language": "en-IN"},
        ).json()
        sw_back = client.post(
            "/api/auth/select-shop",
            headers={"Authorization": headers_a["Authorization"]},
            json={"shop_id": _shop_a},
        ).json()
        headers_a_new = {
            "Authorization": f"Bearer {sw_back['access_token']}",
            "X-Shop-Id": str(sw_back["active_shop_id"]),
            "X-Shop-Context-Version": str(sw_back["shop_context_version"]),
        }
        assert shop_a2 is not None
        r_aba = client.post(
            "/api/r3/voice/parse",
            headers=headers_a_new,
            json={
                "transcript": "Add 100 rupees credit to Vijay",
                "language": "en-IN",
                "selected_customer_id": v1["id"],
                "disambiguation_token": disambig_tok,
            },
        ).json()
        assert r_aba["can_commit"] is False and r_aba["confirmation_token"] is None and r_aba["parsed"]["matched_customer_id"] is None

        # Fresh disambiguation_token before archiving v2
        r_before_arch = client.post(
            "/api/r3/voice/parse",
            headers=headers_a_new,
            json={"transcript": "Add 50 rupees credit to Vijay", "language": "en-IN"},
        ).json()
        tok_before_arch = r_before_arch["disambiguation_token"]

        # AMB-07 & AMB-19: Archive v2; unique parse matches v1, but stale explicit selection of v2 FAILS CLOSED
        assert client.post(f"/api/r3/customers/{v2['id']}/archive", headers=headers_a_new).status_code == 200
        r_arch_sel = client.post(
            "/api/r3/voice/parse",
            headers=headers_a_new,
            json={
                "transcript": "Add 50 rupees credit to Vijay",
                "language": "en-IN",
                "selected_customer_id": v2["id"],
                "disambiguation_token": tok_before_arch,
            },
        ).json()
        assert r_arch_sel["can_commit"] is False
        assert r_arch_sel["confirmation_token"] is None
        assert r_arch_sel["parsed"]["matched_customer_id"] is None

        r_uniq = client.post(
            "/api/r3/voice/parse",
            headers=headers_a_new,
            json={"transcript": "Add 50 rupees credit to Vijay", "language": "en-IN"},
        ).json()
        assert r_uniq["can_commit"] is True and r_uniq["parsed"]["matched_customer_id"] == v1["id"]

        # AMB-03: Equally ranked similar-name matches require disambiguation via Round 3 API
        s1 = client.post("/api/r3/customers", headers=headers_a_new, json={"name": "Suresh Sharma"}).json()
        s2 = client.post("/api/r3/customers", headers=headers_a_new, json={"name": "Suresh Verma"}).json()
        r_sim = client.post(
            "/api/r3/voice/parse",
            headers=headers_a_new,
            json={"transcript": "Add 100 rupees credit to Suresh", "language": "en-IN"},
        ).json()
        assert r_sim["can_commit"] is False and r_sim["confirmation_token"] is None
        assert r_sim["parsed"]["matched_customer_id"] is None
        assert {c["id"] for c in r_sim["parsed"]["candidate_customers"]} == {s1["id"], s2["id"]}
        sim_tok = r_sim["disambiguation_token"]

        # AMB-13: Confirmation attempted before selection -> no commit, balances unchanged
        r_yes_before = client.post(
            "/api/r3/voice/parse",
            headers=headers_a_new,
            json={"transcript": "Okay", "language": "en-IN"},
        ).json()
        assert r_yes_before["can_commit"] is False and r_yes_before["confirmation_token"] is None
        assert client.get(f"/api/r3/customers/{s1['id']}", headers=headers_a_new).json()["customer"]["balance_paise"] == 0
        assert client.get(f"/api/r3/customers/{s2['id']}", headers=headers_a_new).json()["customer"]["balance_paise"] == 0

        # AMB-04: Legitimate shared phone numbers with distinct names resolve uniquely & isolate balances
        sh1 = client.post("/api/r3/customers", headers=headers_a_new, json={"name": "Kiran", "phone": "9876540000"}).json()
        sh2 = client.post("/api/r3/customers", headers=headers_a_new, json={"name": "Kiran Brother", "phone": "9876540000"}).json()
        r_sh = client.post(
            "/api/r3/voice/parse",
            headers=headers_a_new,
            json={"transcript": "Add 100 rupees credit to Kiran", "language": "en-IN"},
        ).json()
        assert r_sh["can_commit"] is True and r_sh["parsed"]["matched_customer_id"] == sh1["id"]
        assert (
            client.post(
                "/api/r3/transactions",
                headers=headers_a_new,
                json={
                    "customer_id": sh1["id"],
                    "tx_type": "CREDIT",
                    "amount_paise": 10000,
                    "client_tx_id": r_sh["client_tx_id"],
                    "confirmation_token": r_sh["confirmation_token"],
                },
            ).status_code
            == 201
        )
        assert client.get(f"/api/r3/customers/{sh1['id']}", headers=headers_a_new).json()["customer"]["balance_paise"] == 10000
        assert client.get(f"/api/r3/customers/{sh2['id']}", headers=headers_a_new).json()["customer"]["balance_paise"] == 0

        # Signed disambiguation_token security checks: tampered, expired, mismatched transcript/lang, wrong user, & substitution
        from backend.auth.config import get_auth_config
        from backend.auth.security import decode_access_token
        from backend.modules.r3_business.confirmation import sign_disambiguation_token

        tampered_disambig = sim_tok[:-4] + "ZZZZ"
        for bad_payload in (
            {"transcript": "Add 100 rupees credit to Suresh", "language": "en-IN", "selected_customer_id": s1["id"], "disambiguation_token": tampered_disambig},
            {"transcript": "Add 200 rupees credit to Suresh", "language": "en-IN", "selected_customer_id": s1["id"], "disambiguation_token": sim_tok},
            {"transcript": "Add 100 rupees credit to Suresh", "language": "hi-IN", "selected_customer_id": s1["id"], "disambiguation_token": sim_tok},
        ):
            r_bad_d = client.post("/api/r3/voice/parse", headers=headers_a_new, json=bad_payload).json()
            assert r_bad_d["can_commit"] is False and r_bad_d["confirmation_token"] is None and r_bad_d["parsed"]["matched_customer_id"] is None

        auth_cfg = get_auth_config(
            env="test",
            auth_secret="test-auth-secret-32-chars-minimum-10",
            otp_secret="test-otp-secret-32-chars-minimum-010",
            refresh_secret="test-refresh-secret-32-chars-min-010",
            allow_simulated_otp=True,
            legacy_routes_enabled=False,
        )
        claims = decode_access_token(token=headers_a_new["Authorization"].split(" ", 1)[1], secret=auth_cfg.auth_secret)
        exp_disambig = sign_disambiguation_token(
            secret=auth_cfg.auth_secret,
            user_id=int(claims["sub"]),
            session_id=int(claims["sid"]),
            shop_id=int(headers_a_new["X-Shop-Id"]),
            shop_context_version=int(headers_a_new["X-Shop-Context-Version"]),
            transcript="Add 100 rupees credit to Suresh",
            language="en-IN",
            candidate_ids=[s1["id"], s2["id"]],
            ttl_seconds=-10,
        )
        r_exp_d = client.post(
            "/api/r3/voice/parse",
            headers=headers_a_new,
            json={"transcript": "Add 100 rupees credit to Suresh", "language": "en-IN", "selected_customer_id": s1["id"], "disambiguation_token": exp_disambig},
        ).json()
        assert r_exp_d["can_commit"] is False and r_exp_d["confirmation_token"] is None

        # Disambiguation token cannot substitute for financial confirmation_token
        r_sub = client.post(
            "/api/r3/transactions",
            headers=headers_a_new,
            json={
                "customer_id": s1["id"],
                "tx_type": "CREDIT",
                "amount_paise": 10000,
                "client_tx_id": "tx-sub-disambig",
                "confirmation_token": sim_tok,
            },
        )
        assert r_sub.status_code == 400

        # Inclusive expiry boundary (now_ts == exp) must reject disambiguation_token
        from backend.modules.r3_business.confirmation import ConfirmationTokenError, verify_disambiguation_token

        exact_exp_tok = sign_disambiguation_token(
            secret=auth_cfg.auth_secret,
            user_id=int(claims["sub"]),
            session_id=int(claims["sid"]),
            shop_id=int(headers_a_new["X-Shop-Id"]),
            shop_context_version=int(headers_a_new["X-Shop-Context-Version"]),
            transcript="Add 100 rupees credit to Suresh",
            language="en-IN",
            candidate_ids=[s1["id"], s2["id"]],
            ttl_seconds=60,
            now_ts=1_700_000_000,
        )
        try:
            verify_disambiguation_token(
                secret=auth_cfg.auth_secret,
                token=exact_exp_tok,
                expected_user_id=int(claims["sub"]),
                expected_session_id=int(claims["sid"]),
                expected_shop_id=int(headers_a_new["X-Shop-Id"]),
                expected_shop_context_version=int(headers_a_new["X-Shop-Context-Version"]),
                expected_transcript="Add 100 rupees credit to Suresh",
                expected_language="en-IN",
                expected_selected_customer_id=s1["id"],
                now_ts=1_700_000_060,
            )
            raise AssertionError("Expected inclusive expiry rejection at now_ts == exp")
        except ConfirmationTokenError:
            pass

        # Explicit query with tampered disambiguation_token cannot bypass validation
        r_q_tamper = client.post(
            "/api/r3/voice/parse",
            headers=headers_a_new,
            json={
                "transcript": "What is Suresh balance",
                "language": "en-IN",
                "selected_customer_id": s1["id"],
                "disambiguation_token": tampered_disambig,
            },
        ).json()
        assert r_q_tamper["can_commit"] is False and r_q_tamper["intent"] == "CLARIFICATION_NEEDED"
