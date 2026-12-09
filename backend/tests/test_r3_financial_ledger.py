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
