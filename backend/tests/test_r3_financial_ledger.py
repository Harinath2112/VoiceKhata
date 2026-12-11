"""Targeted Phase 11 tests for Financial Ledger Integrity, Reversals, Receipts, and Concurrency."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi.testclient import TestClient

from backend.auth.config import get_auth_config
from backend.auth.otp_provider import SimulatedDevOtpProvider
from backend.main import create_app


def _make_app(tmp_path: Path, name: str = "r3_p11.db"):
    db_file = tmp_path / name
    auth_cfg = get_auth_config(
        env="test",
        auth_secret="test-auth-secret-32-chars-minimum-11",
        otp_secret="test-otp-secret-32-chars-minimum-011",
        refresh_secret="test-refresh-secret-32-chars-min-011",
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


def test_p11_reversals_correction_receipts_and_negative_balance_guard(tmp_path: Path) -> None:
    app, provider = _make_app(tmp_path)
    with TestClient(app) as client:
        headers_a, shop_a = _register_owner(client, provider, "9876511100", "Ledger Shop A")
        headers_b, _shop_b = _register_owner(client, provider, "9876512200", "Ledger Shop B")

        c = client.post("/api/r3/customers", headers=headers_a, json={"name": "Ramesh", "phone": "9876500001"})
        assert c.status_code == 201
        cid = c.json()["id"]

        # 1. Fractional rupee amounts & invalid amounts
        assert (
            client.post(
                "/api/r3/transactions/preview",
                headers=headers_a,
                json={"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": "0"},
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/r3/transactions/preview",
                headers=headers_a,
                json={"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": "10.123"},
            ).status_code
            == 400
        )

        # 2-stage Correction Workflow: incorrect 500 credit -> reverse 500 -> new 300 credit (125.50 test too)
        tx500 = _commit_tx(client, headers_a, cid, "CREDIT", "500", "Wrong entry")
        assert tx500["amount_paise"] == 50000

        # Short/empty reversal reason rejected
        assert (
            client.post(
                f"/api/r3/transactions/{tx500['id']}/reverse/preview",
                headers=headers_a,
                json={"reason": "ab"},
            ).status_code
            == 422
        )

        # Reversal preview & commit
        rpv = client.post(
            f"/api/r3/transactions/{tx500['id']}/reverse/preview",
            headers=headers_a,
            json={"reason": "Wrong amount entered"},
        )
        assert rpv.status_code == 200, rpv.text
        rpv_body = rpv.json()
        assert rpv_body["amount_paise"] == 50000
        assert rpv_body["projected_balance_paise"] == 0

        # Tampered reason or mismatched client_tx_id must be rejected
        tampered = client.post(
            f"/api/r3/transactions/{tx500['id']}/reverse",
            headers=headers_a,
            json={
                "reason": "Different tampered reason",
                "client_tx_id": rpv_body["client_tx_id"],
                "confirmation_token": rpv_body["confirmation_token"],
            },
        )
        assert tampered.status_code == 400

        # Normal credit/payment endpoint cannot accept a REVERSAL token
        cross_op = client.post(
            "/api/r3/transactions",
            headers=headers_a,
            json={
                "customer_id": cid,
                "tx_type": "CREDIT",
                "amount_paise": 50000,
                "client_tx_id": rpv_body["client_tx_id"],
                "confirmation_token": rpv_body["confirmation_token"],
            },
        )
        assert cross_op.status_code == 400

        # Commit reversal
        rev_tx = client.post(
            f"/api/r3/transactions/{tx500['id']}/reverse",
            headers=headers_a,
            json={
                "reason": rpv_body["reason"],
                "client_tx_id": rpv_body["client_tx_id"],
                "confirmation_token": rpv_body["confirmation_token"],
            },
        )
        assert rev_tx.status_code == 201, rev_tx.text
        rev_data = rev_tx.json()
        assert rev_data["tx_type"] == "REVERSAL"
        assert rev_data["reverses_tx_id"] == tx500["id"]

        # Idempotent retry returns 200 with duplicate_prevented=True
        rev_retry = client.post(
            f"/api/r3/transactions/{tx500['id']}/reverse",
            headers=headers_a,
            json={
                "reason": rpv_body["reason"],
                "client_tx_id": rpv_body["client_tx_id"],
                "confirmation_token": rpv_body["confirmation_token"],
            },
        )
        assert rev_retry.status_code == 200
        assert rev_retry.json()["duplicate_prevented"] is True

        # Conflicting retry with same client_tx_id but different reason must return 409
        rev_conflict = client.post(
            f"/api/r3/transactions/{tx500['id']}/reverse",
            headers=headers_a,
            json={
                "reason": "Different conflicting reason",
                "client_tx_id": rpv_body["client_tx_id"],
                "confirmation_token": rpv_body["confirmation_token"],
            },
        )
        assert rev_conflict.status_code == 409

        # Duplicate reversal & reversal-of-reversal rejected
        assert (
            client.post(
                f"/api/r3/transactions/{tx500['id']}/reverse/preview",
                headers=headers_a,
                json={"reason": "Second reversal"},
            ).status_code
            == 409
        )
        assert (
            client.post(
                f"/api/r3/transactions/{rev_data['id']}/reverse/preview",
                headers=headers_a,
                json={"reason": "Reverse the reversal"},
            ).status_code
            == 400
        )

        # Stage 2 of correction: new previewed & confirmed 300.50 credit
        tx300 = _commit_tx(client, headers_a, cid, "CREDIT", "300.50", "Corrected bill")
        assert tx300["amount_paise"] == 30050

        # Partial repayment 200 -> balance 100.50 -> credit reversal of 300.50 MUST fail (negative balance guard!)
        pay200 = _commit_tx(client, headers_a, cid, "PAYMENT", "200", "Partial cash")
        neg_rev = client.post(
            f"/api/r3/transactions/{tx300['id']}/reverse/preview",
            headers=headers_a,
            json={"reason": "Try reversing after repayment"},
        )
        assert neg_rev.status_code == 400

        # Repayment reversal increases balance back to 300.50
        pay_rev_pv = client.post(
            f"/api/r3/transactions/{pay200['id']}/reverse/preview",
            headers=headers_a,
            json={"reason": "Cheque bounced"},
        ).json()
        assert pay_rev_pv["projected_balance_paise"] == 30050
        pay_rev = client.post(
            f"/api/r3/transactions/{pay200['id']}/reverse",
            headers=headers_a,
            json={
                "reason": pay_rev_pv["reason"],
                "client_tx_id": pay_rev_pv["client_tx_id"],
                "confirmation_token": pay_rev_pv["confirmation_token"],
            },
        )
        assert pay_rev.status_code == 201

        # Receipt / transaction detail & cross-shop isolation
        det = client.get(f"/api/r3/transactions/{tx500['id']}", headers=headers_a)
        assert det.status_code == 200
        det_body = det.json()
        assert det_body["is_reversed"] is True
        assert det_body["reversed_by_tx_id"] == rev_data["id"]
        assert det_body["receipt_reference"] == f"VK-{shop_a}-{tx500['id']}"
        assert "not a bank transfer" in det_body["receipt_disclaimer"]

        assert client.get(f"/api/r3/transactions/{tx500['id']}", headers=headers_b).status_code == 404
        assert (
            client.post(
                f"/api/r3/transactions/{tx300['id']}/reverse/preview",
                headers=headers_b,
                json={"reason": "Cross shop"},
            ).status_code
            == 404
        )

        # Cancelled reversal preview cannot execute
        canc_pv = client.post(
            f"/api/r3/transactions/{tx300['id']}/reverse/preview",
            headers=headers_a,
            json={"reason": "Cancel this preview"},
        ).json()
        assert (
            client.post(
                "/api/r3/transactions/cancel",
                headers=headers_a,
                json={"client_tx_id": canc_pv["client_tx_id"], "confirmation_token": canc_pv["confirmation_token"]},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/r3/transactions/{tx300['id']}/reverse",
                headers=headers_a,
                json={
                    "reason": canc_pv["reason"],
                    "client_tx_id": canc_pv["client_tx_id"],
                    "confirmation_token": canc_pv["confirmation_token"],
                },
            ).status_code
            == 409
        )

        # Dashboard & customer summary match net 30050 paise
        dash = client.get("/api/r3/dashboard", headers=headers_a).json()
        assert dash["total_outstanding_paise"] == 30050


def test_p11_concurrent_reversals_and_employee_rbac(tmp_path: Path) -> None:
    app, provider = _make_app(tmp_path, "r3_p11_conc.db")
    with TestClient(app) as client:
        owner_headers, shop_id = _register_owner(client, provider, "9876513300", "Conc Shop")
        c = client.post("/api/r3/customers", headers=owner_headers, json={"name": "Suresh", "phone": "9876500002"})
        cid = c.json()["id"]
        tx = _commit_tx(client, owner_headers, cid, "CREDIT", "400", "Concurrent test")

        # Invite employee & verify employee CANNOT preview or commit reversal (403)
        inv = client.post(
            "/api/r3/team/invitations",
            headers=owner_headers,
            json={"phone": "9876514400", "employee_name": "Clerk"},
        )
        assert inv.status_code == 201
        with TestClient(app) as emp_client:
            jreq = emp_client.post("/api/auth/join/request-otp", json={"phone": "9876514400"})
            jotp = provider.get_latest_for_test("+919876514400", "JOIN_INVITE")
            jver = emp_client.post(
                "/api/auth/join/verify-otp",
                json={"challenge_id": jreq.json()["challenge_id"], "phone": "9876514400", "otp": jotp},
            )
            emp_tok = jver.json()["access_token"]
            emp_client.post(
                f"/api/r3/invitations/{inv.json()['id']}/accept",
                headers={"Authorization": f"Bearer {emp_tok}"},
            )
            sel = emp_client.post(
                "/api/auth/select-shop",
                headers={"Authorization": f"Bearer {emp_tok}"},
                json={"shop_id": shop_id},
            ).json()
            emp_headers = {
                "Authorization": f"Bearer {sel['access_token']}",
                "X-Shop-Id": str(sel["active_shop_id"]),
                "X-Shop-Context-Version": str(sel["shop_context_version"]),
            }
            assert (
                emp_client.post(
                    f"/api/r3/transactions/{tx['id']}/reverse/preview",
                    headers=emp_headers,
                    json={"reason": "Unauthorized staff"},
                ).status_code
                == 403
            )

        # Two concurrent reversal commits with separate previews: exactly 1 succeeds (201), 1 fails (409)
        pv1 = client.post(
            f"/api/r3/transactions/{tx['id']}/reverse/preview",
            headers=owner_headers,
            json={"reason": "Dup 1"},
        ).json()
        pv2 = client.post(
            f"/api/r3/transactions/{tx['id']}/reverse/preview",
            headers=owner_headers,
            json={"reason": "Dup 2"},
        ).json()

        def _do_rev(pv):
            with TestClient(app) as c_worker:
                return c_worker.post(
                    f"/api/r3/transactions/{tx['id']}/reverse",
                    headers=owner_headers,
                    json={
                        "reason": pv["reason"],
                        "client_tx_id": pv["client_tx_id"],
                        "confirmation_token": pv["confirmation_token"],
                    },
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            codes = list(pool.map(_do_rev, [pv1, pv2]))
        assert sorted(codes) == [201, 409]

        # Concurrent repayment vs credit reversal cannot produce a negative balance
        tx500 = _commit_tx(client, owner_headers, cid, "CREDIT", "500", "Race credit")
        pay_pv = client.post(
            "/api/r3/transactions/preview",
            headers=owner_headers,
            json={"customer_id": cid, "tx_type": "PAYMENT", "amount_rupees": "300"},
        ).json()
        rev_pv = client.post(
            f"/api/r3/transactions/{tx500['id']}/reverse/preview",
            headers=owner_headers,
            json={"reason": "Race reversal"},
        ).json()

        def _race_pay():
            with TestClient(app) as cw:
                return cw.post(
                    "/api/r3/transactions",
                    headers=owner_headers,
                    json={
                        "customer_id": cid,
                        "tx_type": "PAYMENT",
                        "amount_paise": pay_pv["amount_paise"],
                        "client_tx_id": pay_pv["client_tx_id"],
                        "confirmation_token": pay_pv["confirmation_token"],
                    },
                ).status_code

        def _race_rev():
            with TestClient(app) as cw:
                return cw.post(
                    f"/api/r3/transactions/{tx500['id']}/reverse",
                    headers=owner_headers,
                    json={
                        "reason": rev_pv["reason"],
                        "client_tx_id": rev_pv["client_tx_id"],
                        "confirmation_token": rev_pv["confirmation_token"],
                    },
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool2:
            f_pay = pool2.submit(_race_pay)
            f_rev = pool2.submit(_race_rev)
            race_codes = sorted([f_pay.result(), f_rev.result()])
        assert race_codes[1] == 400 or race_codes in ([201, 400], [201, 409])
        final_bal = client.get(f"/api/r3/customers/{cid}", headers=owner_headers).json()["customer"]["balance_paise"]
        assert final_bal >= 0


def test_p18_4_1_monetary_range_boundaries_and_overflow_guards(tmp_path: Path) -> None:
    """DEF-P18-006: Enforce technical transaction and customer-balance bounds on preview, voice, commit, and reversal."""
    from backend.auth.config import get_auth_config
    from backend.auth.security import decode_access_token
    from backend.models import MAX_CUSTOMER_BALANCE_PAISE, MAX_TRANSACTION_PAISE, paise_to_rupees_str
    from backend.modules.r3_business.confirmation import sign_confirmation_token

    app, provider = _make_app(tmp_path, "r3_amt_bounds.db")
    with TestClient(app) as client:
        owner_headers, shop_id = _register_owner(client, provider, "9876599900", "Bounds Shop")
        cid = client.post(
            "/api/r3/customers",
            headers=owner_headers,
            json={"name": "Bounds Cust"},
        ).json()["id"]

        # AMT-05, AMT-06, AMT-07: Exact upper boundary and +1 paise rejection
        max_rupees = paise_to_rupees_str(MAX_TRANSACTION_PAISE)
        below_rupees = paise_to_rupees_str(MAX_TRANSACTION_PAISE - 1)
        above_rupees = paise_to_rupees_str(MAX_TRANSACTION_PAISE + 1)

        assert (
            client.post(
                "/api/r3/transactions/preview",
                headers=owner_headers,
                json={"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": below_rupees},
            ).status_code
            == 200
        )
        pv_max = client.post(
            "/api/r3/transactions/preview",
            headers=owner_headers,
            json={"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": max_rupees},
        )
        assert pv_max.status_code == 200
        assert pv_max.json()["amount_paise"] == MAX_TRANSACTION_PAISE

        assert (
            client.post(
                "/api/r3/transactions/preview",
                headers=owner_headers,
                json={"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": above_rupees},
            ).status_code
            == 400
        )

        # AMT-08..AMT-14: Extreme numbers, NaN/Infinity, scientific notation, >2 decimals, malformed
        for bad_amt in (
            "999999999999999999999999",
            "-999999999999999999999999",
            "NaN",
            "Infinity",
            "-Infinity",
            "1e5000",
            "1e5",
            "10.123",
            "0",
            "-10",
            "abc",
        ):
            r_bad = client.post(
                "/api/r3/transactions/preview",
                headers=owner_headers,
                json={"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": bad_amt},
            )
            assert r_bad.status_code in (400, 422), (bad_amt, r_bad.status_code, r_bad.text)

        # AMT-15: Oversized voice transaction rejected safely without 500 or executable token
        r_voice_big = client.post(
            "/api/r3/voice/parse",
            headers=owner_headers,
            json={"transcript": "Add 999999999999999999999999 rupees credit to Bounds Cust", "language": "en-IN"},
        )
        assert r_voice_big.status_code == 200
        assert r_voice_big.json()["can_commit"] is False
        assert r_voice_big.json()["confirmation_token"] is None

        # AMT-17: Commit-path boundary enforcement even with a signed token above MAX_TRANSACTION_PAISE
        auth_cfg = get_auth_config(
            env="test",
            auth_secret="test-auth-secret-32-chars-minimum-11",
            otp_secret="test-otp-secret-32-chars-minimum-011",
            refresh_secret="test-refresh-secret-32-chars-min-011",
            allow_simulated_otp=True,
            legacy_routes_enabled=False,
        )
        tok = owner_headers["Authorization"].split(" ", 1)[1]
        claims = decode_access_token(token=tok, secret=auth_cfg.auth_secret)
        oversized_tok = sign_confirmation_token(
            secret=auth_cfg.auth_secret,
            user_id=int(claims["sub"]),
            session_id=int(claims["sid"]),
            shop_id=shop_id,
            shop_context_version=int(owner_headers["X-Shop-Context-Version"]),
            customer_id=cid,
            tx_type="CREDIT",
            amount_paise=MAX_TRANSACTION_PAISE + 1,
            client_tx_id="tx-oversized-commit",
            expected_balance_paise=0,
        )
        r_cm_over = client.post(
            "/api/r3/transactions",
            headers=owner_headers,
            json={
                "customer_id": cid,
                "tx_type": "CREDIT",
                "amount_paise": MAX_TRANSACTION_PAISE + 1,
                "client_tx_id": "tx-oversized-commit",
                "confirmation_token": oversized_tok,
            },
        )
        assert r_cm_over.status_code == 400

        # AMT-18, AMT-21: Commit at MAX_TRANSACTION_PAISE, replay idempotently, and enforce MAX_CUSTOMER_BALANCE_PAISE
        pv_data = pv_max.json()
        cm1 = client.post(
            "/api/r3/transactions",
            headers=owner_headers,
            json={
                "customer_id": cid,
                "tx_type": "CREDIT",
                "amount_paise": MAX_TRANSACTION_PAISE,
                "client_tx_id": pv_data["client_tx_id"],
                "confirmation_token": pv_data["confirmation_token"],
            },
        )
        assert cm1.status_code == 201
        cm1_rep = client.post(
            "/api/r3/transactions",
            headers=owner_headers,
            json={
                "customer_id": cid,
                "tx_type": "CREDIT",
                "amount_paise": MAX_TRANSACTION_PAISE,
                "client_tx_id": pv_data["client_tx_id"],
                "confirmation_token": pv_data["confirmation_token"],
            },
        )
        assert cm1_rep.status_code == 200 and cm1_rep.json()["duplicate_prevented"] is True

        # Bring balance up to MAX_CUSTOMER_BALANCE_PAISE via 9 more MAX_TRANSACTION_PAISE credits, then reject +1 paise
        for _ in range(9):
            _commit_tx(client, owner_headers, cid, "CREDIT", max_rupees, "approach cap")
        bal_at_cap = client.get(f"/api/r3/customers/{cid}", headers=owner_headers).json()["customer"]["balance_paise"]
        assert bal_at_cap == MAX_CUSTOMER_BALANCE_PAISE

        r_over_bal = client.post(
            "/api/r3/transactions/preview",
            headers=owner_headers,
            json={"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": "0.01"},
        )
        assert r_over_bal.status_code == 400
        assert client.get(f"/api/r3/customers/{cid}", headers=owner_headers).json()["customer"]["balance_paise"] == MAX_CUSTOMER_BALANCE_PAISE

        # Bool coercion & fractional-paise rejection on preview/commit/legacy schemas (AMT-15 / P18.5)
        for bad_payload in (
            {"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": True},
            {"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": False},
            {"customer_id": cid, "tx_type": "CREDIT", "amount_paise": True},
            {"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": "0.005"},
            {"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": "10.123"},
            {"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": "1.999"},
        ):
            assert (
                client.post(
                    "/api/r3/transactions/preview",
                    headers=owner_headers,
                    json=bad_payload,
                ).status_code
                in (400, 422)
            ), bad_payload
        r_spoken_big = client.post(
            "/api/r3/voice/parse",
            headers=owner_headers,
            json={"transcript": "Add crore crore crore rupees credit to Bounds Cust", "language": "en-IN"},
        ).json()
        assert r_spoken_big["can_commit"] is False and r_spoken_big["confirmation_token"] is None

        # AMT-06 (separate customer for MAX_TRANSACTION_PAISE - 1 commit) & AMT-19 (concurrent credits at MAX_CUSTOMER_BALANCE_PAISE - MAX_TRANSACTION_PAISE)
        cid_below = client.post("/api/r3/customers", headers=owner_headers, json={"name": "Below Max Cust"}).json()["id"]
        _commit_tx(client, owner_headers, cid_below, "CREDIT", below_rupees, "amt-06")
        assert client.get(f"/api/r3/customers/{cid_below}", headers=owner_headers).json()["customer"]["balance_paise"] == MAX_TRANSACTION_PAISE - 1

        cid2 = client.post("/api/r3/customers", headers=owner_headers, json={"name": "Bounds Cust 2"}).json()["id"]
        for i_step in range(9):
            _commit_tx(client, owner_headers, cid2, "CREDIT", max_rupees, f"amt-19 prep {i_step}")
        det2_before = client.get(f"/api/r3/customers/{cid2}", headers=owner_headers).json()
        assert det2_before["customer"]["balance_paise"] == MAX_CUSTOMER_BALANCE_PAISE - MAX_TRANSACTION_PAISE
        tx_cnt_before = det2_before["total_transactions"]

        pv_c1 = client.post(
            "/api/r3/transactions/preview",
            headers=owner_headers,
            json={"customer_id": cid2, "tx_type": "CREDIT", "amount_rupees": max_rupees},
        ).json()
        pv_c2 = client.post(
            "/api/r3/transactions/preview",
            headers=owner_headers,
            json={"customer_id": cid2, "tx_type": "CREDIT", "amount_rupees": max_rupees},
        ).json()
        with ThreadPoolExecutor(max_workers=2) as pool_b:
            codes_b = sorted(
                pool_b.map(
                    lambda pv: TestClient(app).post(
                        "/api/r3/transactions",
                        headers=owner_headers,
                        json={
                            "customer_id": cid2,
                            "tx_type": "CREDIT",
                            "amount_paise": pv["amount_paise"],
                            "client_tx_id": pv["client_tx_id"],
                            "confirmation_token": pv["confirmation_token"],
                        },
                    ).status_code,
                    [pv_c1, pv_c2],
                )
            )
        assert codes_b in ([201, 409], [201, 400])
        det2_after = client.get(f"/api/r3/customers/{cid2}", headers=owner_headers).json()
        bal2 = det2_after["customer"]["balance_paise"]
        assert bal2 == MAX_CUSTOMER_BALANCE_PAISE
        assert det2_after["total_transactions"] == tx_cnt_before + 1

        # AMT-24: Shop aggregate exact integer serialization across dashboard & reports
        dash = client.get("/api/r3/dashboard", headers=owner_headers).json()
        assert dash["total_outstanding_paise"] == MAX_CUSTOMER_BALANCE_PAISE + (MAX_TRANSACTION_PAISE - 1) + bal2
        rep_ov = client.get("/api/r3/reports/overview?preset=today", headers=owner_headers).json()
        assert rep_ov["metrics"]["current_outstanding_paise"] == MAX_CUSTOMER_BALANCE_PAISE + (MAX_TRANSACTION_PAISE - 1) + bal2

        # AMT-04: Legitimate large amount 9999999.99 preview & commit
        cid_legit = client.post("/api/r3/customers", headers=owner_headers, json={"name": "Legit Large"}).json()["id"]
        _commit_tx(client, owner_headers, cid_legit, "CREDIT", "9999999.99", "amt-04")
        assert client.get(f"/api/r3/customers/{cid_legit}", headers=owner_headers).json()["customer"]["balance_paise"] == 999999999

        # AMT-20: Reversal at MAX_CUSTOMER_BALANCE_PAISE boundary (allowed up to cap, rejected above cap)
        pay_at_cap = _commit_tx(client, owner_headers, cid, "PAYMENT", "100", "amt-20 pay")
        assert client.get(f"/api/r3/customers/{cid}", headers=owner_headers).json()["customer"]["balance_paise"] == MAX_CUSTOMER_BALANCE_PAISE - 10000
        rpv_ok = client.post(
            f"/api/r3/transactions/{pay_at_cap['id']}/reverse/preview",
            headers=owner_headers,
            json={"reason": "Reverse at cap"},
        )
        assert rpv_ok.status_code == 200
        rpv_ok_d = rpv_ok.json()
        assert (
            client.post(
                f"/api/r3/transactions/{pay_at_cap['id']}/reverse",
                headers=owner_headers,
                json={"reason": "Reverse at cap", "client_tx_id": rpv_ok_d["client_tx_id"], "confirmation_token": rpv_ok_d["confirmation_token"]},
            ).status_code
            == 201
        )
        assert client.get(f"/api/r3/customers/{cid}", headers=owner_headers).json()["customer"]["balance_paise"] == MAX_CUSTOMER_BALANCE_PAISE

        # Reversal exceeding MAX_CUSTOMER_BALANCE_PAISE is rejected (pay 50000 while at cap, add 50000 credit to restore cap, then try reversing pay -> 400)
        pay_over = _commit_tx(client, owner_headers, cid, "PAYMENT", "500", "amt-20 pay2")
        _commit_tx(client, owner_headers, cid, "CREDIT", "500", "amt-20 refill")
        assert (
            client.post(
                f"/api/r3/transactions/{pay_over['id']}/reverse/preview",
                headers=owner_headers,
                json={"reason": "Would exceed cap"},
            ).status_code
            == 400
        )
        assert client.get(f"/api/r3/customers/{cid}", headers=owner_headers).json()["customer"]["balance_paise"] == MAX_CUSTOMER_BALANCE_PAISE

        # AMT-24: Aggregate safety at 9007199254740991 vs 9007199254740992 (fail closed in JSON endpoints, exact in CSV)
        from backend.models import MAX_SAFE_JS_INTEGER, ensure_js_safe_aggregate

        assert ensure_js_safe_aggregate(MAX_SAFE_JS_INTEGER) == MAX_SAFE_JS_INTEGER
        try:
            ensure_js_safe_aggregate(MAX_SAFE_JS_INTEGER + 1)
            raise AssertionError("Expected ValueError above MAX_SAFE_JS_INTEGER")
        except ValueError:
            pass

        # Seed direct LedgerTransaction rows on a dedicated shop to reach exact 9007199254740991 then +1
        from backend.db.config import get_database_config
        from backend.db.models import LedgerTransaction
        from backend.db.session import create_db_engine, create_session_factory

        h_agg, _s_agg = _register_owner(client, provider, "9876577700", "Agg Boundary Shop")
        cid_agg = client.post("/api/r3/customers", headers=h_agg, json={"name": "Agg Cust"}).json()["id"]
        eng = create_db_engine(get_database_config(sqlite_path=str(tmp_path / "r3_amt_bounds.db")))
        sf = create_session_factory(eng)
        with sf() as s:
            s.add(
                LedgerTransaction(
                    shop_id=_s_agg,
                    customer_id=cid_agg,
                    client_tx_id="agg-exact-js-max",
                    tx_type="CREDIT",
                    amount_paise=MAX_SAFE_JS_INTEGER,
                    note="Exact JS max",
                    source="manual",
                )
            )
            s.commit()
        assert client.get("/api/r3/dashboard", headers=h_agg).json()["total_outstanding_paise"] == MAX_SAFE_JS_INTEGER
        assert client.get("/api/r3/reports/overview?preset=today", headers=h_agg).json()["metrics"]["current_outstanding_paise"] == MAX_SAFE_JS_INTEGER

        with sf() as s:
            s.add(
                LedgerTransaction(
                    shop_id=_s_agg,
                    customer_id=cid_agg,
                    client_tx_id="agg-over-js-max",
                    tx_type="CREDIT",
                    amount_paise=1,
                    note="Push over JS safe int",
                    source="manual",
                )
            )
            s.commit()
        assert client.get("/api/r3/dashboard", headers=h_agg).status_code == 422
        assert client.get("/api/r3/customers/directory", headers=h_agg).status_code == 422
        assert client.get("/api/r3/reports/overview?preset=today", headers=h_agg).status_code == 422
        assert client.get("/api/r3/reports/trends?preset=today", headers=h_agg).status_code == 422
        assert client.get("/api/r3/reports/customers?preset=today", headers=h_agg).status_code == 422
        assert client.get(f"/api/r3/reports/customers/{cid_agg}?preset=today", headers=h_agg).status_code == 422
        assert client.get("/api/r3/reports/balance-distribution?preset=today", headers=h_agg).status_code == 422
        assert client.get("/api/r3/reports/transactions?preset=today", headers=h_agg).status_code == 200
        assert (
            client.post(
                "/api/r3/voice/parse",
                headers=h_agg,
                json={"transcript": "What is the total pending balance", "language": "en-IN"},
            ).status_code
            == 422
        )
        csv_big = client.get("/api/r3/reports/export?report_type=balances&preset=today", headers=h_agg)
        assert csv_big.status_code == 200 and "90071992547409.92" in csv_big.text

        # Valid bounded commit on another customer in the same shop still succeeds (201) even when shop aggregate > MAX_SAFE_JS_INTEGER
        cid_ok = client.post("/api/r3/customers", headers=h_agg, json={"name": "Normal Cust"}).json()["id"]
        _commit_tx(client, h_agg, cid_ok, "CREDIT", "50", "commit unaffected by agg error")
        assert client.get(f"/api/r3/customers/{cid_ok}", headers=h_agg).json()["customer"]["balance_paise"] == 5000

        # SQLite signed 64-bit SUM() integer overflow (> 2^63 - 1) returns controlled 422 instead of unhandled 500
        h_ov, _s_ov = _register_owner(client, provider, "9876566600", "SQLite Overflow Shop")
        cid_ov = client.post("/api/r3/customers", headers=h_ov, json={"name": "Overflow Cust"}).json()["id"]
        with sf() as s:
            s.add_all(
                [
                    LedgerTransaction(
                        shop_id=_s_ov,
                        customer_id=cid_ov,
                        client_tx_id="ov-1",
                        tx_type="CREDIT",
                        amount_paise=5_000_000_000_000_000_000,
                        note="Synthetic overflow 1",
                        source="manual",
                    ),
                    LedgerTransaction(
                        shop_id=_s_ov,
                        customer_id=cid_ov,
                        client_tx_id="ov-2",
                        tx_type="CREDIT",
                        amount_paise=5_000_000_000_000_000_000,
                        note="Synthetic overflow 2",
                        source="manual",
                    ),
                ]
            )
            s.commit()
        assert client.get("/api/r3/reports/overview?preset=today", headers=h_ov).status_code == 422


def test_p18_4_1_fault_injection_uncertain_outcomes(tmp_path: Path) -> None:
    """CONF-16..18: Service-level fault injection for post-commit response drop and pre-commit/cancel failures."""
    from backend.modules.r3_business.service import R3BusinessService

    app, provider = _make_app(tmp_path, "r3_faults.db")
    with TestClient(app) as client:
        owner_headers, _shop_id = _register_owner(client, provider, "9876588800", "Fault Shop")
        cid = client.post("/api/r3/customers", headers=owner_headers, json={"name": "Fault Cust"}).json()["id"]

        # CONF-16: Commit succeeds in DB, response delivery fails -> client retries with same client_tx_id -> 200 duplicate_prevented
        pv1 = client.post(
            "/api/r3/transactions/preview",
            headers=owner_headers,
            json={"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": "250"},
        ).json()
        orig_commit = R3BusinessService.commit_transaction

        def _drop_after_commit(self_svc, ctx, payload):
            orig_commit(self_svc, ctx, payload)
            raise RuntimeError("Simulated post-commit response drop")

        R3BusinessService.commit_transaction = _drop_after_commit  # type: ignore[method-assign]
        try:
            try:
                client.post(
                    "/api/r3/transactions",
                    headers=owner_headers,
                    json={
                        "customer_id": cid,
                        "tx_type": "CREDIT",
                        "amount_paise": 25000,
                        "client_tx_id": pv1["client_tx_id"],
                        "confirmation_token": pv1["confirmation_token"],
                    },
                )
            except RuntimeError:
                pass
        finally:
            R3BusinessService.commit_transaction = orig_commit  # type: ignore[method-assign]

        assert client.get(f"/api/r3/customers/{cid}", headers=owner_headers).json()["customer"]["balance_paise"] == 25000
        retry = client.post(
            "/api/r3/transactions",
            headers=owner_headers,
            json={
                "customer_id": cid,
                "tx_type": "CREDIT",
                "amount_paise": 25000,
                "client_tx_id": pv1["client_tx_id"],
                "confirmation_token": pv1["confirmation_token"],
            },
        )
        assert retry.status_code == 200 and retry.json()["duplicate_prevented"] is True
        assert client.get(f"/api/r3/customers/{cid}", headers=owner_headers).json()["customer"]["balance_paise"] == 25000

        # CONF-17: Interruption before commit -> 0 ledger mutation, retry commits once
        pv2 = client.post(
            "/api/r3/transactions/preview",
            headers=owner_headers,
            json={"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": "100"},
        ).json()

        def _fail_before_commit(self_svc, ctx, payload):
            raise RuntimeError("Simulated pre-commit interruption")

        R3BusinessService.commit_transaction = _fail_before_commit  # type: ignore[method-assign]
        try:
            try:
                client.post(
                    "/api/r3/transactions",
                    headers=owner_headers,
                    json={
                        "customer_id": cid,
                        "tx_type": "CREDIT",
                        "amount_paise": 10000,
                        "client_tx_id": pv2["client_tx_id"],
                        "confirmation_token": pv2["confirmation_token"],
                    },
                )
            except RuntimeError:
                pass
        finally:
            R3BusinessService.commit_transaction = orig_commit  # type: ignore[method-assign]

        assert client.get(f"/api/r3/customers/{cid}", headers=owner_headers).json()["customer"]["balance_paise"] == 25000
        ok2 = client.post(
            "/api/r3/transactions",
            headers=owner_headers,
            json={
                "customer_id": cid,
                "tx_type": "CREDIT",
                "amount_paise": 10000,
                "client_tx_id": pv2["client_tx_id"],
                "confirmation_token": pv2["confirmation_token"],
            },
        )
        assert ok2.status_code == 201
        assert client.get(f"/api/r3/customers/{cid}", headers=owner_headers).json()["customer"]["balance_paise"] == 35000

        # CONF-18: Interruption during cancel -> retry cancel succeeds and blocks execution (409)
        pv3 = client.post(
            "/api/r3/transactions/preview",
            headers=owner_headers,
            json={"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": "50"},
        ).json()
        orig_cancel = R3BusinessService.cancel_transaction

        def _fail_cancel(self_svc, ctx, payload):
            raise RuntimeError("Simulated cancel interruption")

        R3BusinessService.cancel_transaction = _fail_cancel  # type: ignore[method-assign]
        try:
            try:
                client.post(
                    "/api/r3/transactions/cancel",
                    headers=owner_headers,
                    json={"client_tx_id": pv3["client_tx_id"], "confirmation_token": pv3["confirmation_token"]},
                )
            except RuntimeError:
                pass
        finally:
            R3BusinessService.cancel_transaction = orig_cancel  # type: ignore[method-assign]

        can_ok = client.post(
            "/api/r3/transactions/cancel",
            headers=owner_headers,
            json={"client_tx_id": pv3["client_tx_id"], "confirmation_token": pv3["confirmation_token"]},
        )
        assert can_ok.status_code == 200 and can_ok.json()["cancelled"] is True
        exec_blocked = client.post(
            "/api/r3/transactions",
            headers=owner_headers,
            json={
                "customer_id": cid,
                "tx_type": "CREDIT",
                "amount_paise": 5000,
                "client_tx_id": pv3["client_tx_id"],
                "confirmation_token": pv3["confirmation_token"],
            },
        )
        assert exec_blocked.status_code == 409
        assert client.get(f"/api/r3/customers/{cid}", headers=owner_headers).json()["customer"]["balance_paise"] == 35000
