"""Phase 4 comprehensive multi-shop tenant isolation and Round 3 business tests."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi.testclient import TestClient

from backend.auth.config import AuthConfig, get_auth_config
from backend.auth.otp_provider import SimulatedDevOtpProvider
from backend.db.config import get_database_config
from backend.db.models import Shop, ShopMembership, utc_now
from backend.db.session import create_db_engine, create_session_factory
from backend.main import create_app


def _build_app(tmp_path: Path):
    db_file = tmp_path / "r3_multi_shop.db"
    db_cfg = get_database_config(
        env="test",
        sqlite_path=str(db_file),
        seed_demo=False,
    )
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


def _register_shop(client: TestClient, provider: SimulatedDevOtpProvider, *, phone: str, shop_name: str):
    req = client.post(
        "/api/auth/register/request-otp",
        json={
            "phone": phone,
            "shop_name": shop_name,
            "location": "Hyderabad",
            "preferred_language": "en-IN",
            "terms_accepted": True,
        },
    )
    assert req.status_code == 200
    cid = req.json()["challenge_id"]
    norm_phone = "+91" + phone[-10:]
    otp = provider.get_latest_for_test(norm_phone, "REGISTER")
    assert otp is not None
    ver = client.post(
        "/api/auth/register/verify-otp",
        json={"challenge_id": cid, "phone": phone, "otp": otp},
    )
    assert ver.status_code in (200, 201)
    data = ver.json()
    return data["access_token"], data["user"]["id"], data["active_shop_id"]


def _ctx_headers(token: str, shop_id: int, scv: int = 1) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "X-Shop-Id": str(shop_id),
        "X-Shop-Context-Version": str(scv),
    }


def test_multi_shop_isolation_empty_shop_and_stale_jwt_override(tmp_path: Path) -> None:
    app, factory, provider = _build_app(tmp_path)
    with TestClient(app) as client_a, TestClient(app) as client_b:
        tok_a, user_a, shop_a = _register_shop(
            client_a, provider, phone="9876543210", shop_name="Alpha Kirana"
        )
        tok_b, _user_b, shop_b = _register_shop(
            client_b, provider, phone="9876543211", shop_name="Beta Stores"
        )
        headers_a = _ctx_headers(tok_a, shop_a, 1)
        headers_b = _ctx_headers(tok_b, shop_b, 1)

        # Newly registered shop starts completely empty
        dash_a = client_a.get("/api/r3/dashboard", headers=headers_a)
        assert dash_a.status_code == 200
        assert dash_a.json()["customers_count"] == 0
        assert dash_a.json()["total_outstanding_paise"] == 0

        # Create same-named customer in both shops, optional phone, default consents False
        c_a = client_a.post(
            "/api/r3/customers",
            headers=headers_a,
            json={"name": "Ramesh Kumar", "phone": ""},
        )
        assert c_a.status_code == 201
        cid_a = c_a.json()["id"]
        assert c_a.json()["whatsapp_opted_in"] is False
        assert c_a.json()["sms_opted_in"] is False

        # Duplicate name allowed in same shop
        c_a2 = client_a.post(
            "/api/r3/customers",
            headers=headers_a,
            json={"name": "Ramesh Kumar", "phone": "9988776655"},
        )
        assert c_a2.status_code == 201

        c_b = client_b.post(
            "/api/r3/customers",
            headers=headers_b,
            json={"name": "Ramesh Kumar", "phone": "9123456789"},
        )
        assert c_b.status_code == 201
        cid_b = c_b.json()["id"]

        # Shop B cannot read, edit, archive, consent, or transact on Shop A's customer
        assert client_b.get(f"/api/r3/customers/{cid_a}", headers=headers_b).status_code == 404
        assert (
            client_b.patch(
                f"/api/r3/customers/{cid_a}",
                headers=headers_b,
                json={"name": "Hijack"},
            ).status_code
            == 404
        )
        assert client_b.post(f"/api/r3/customers/{cid_a}/archive", headers=headers_b).status_code == 404
        assert (
            client_b.patch(
                f"/api/r3/customers/{cid_a}/consents",
                headers=headers_b,
                json={"whatsapp_opted_in": True},
            ).status_code
            == 404
        )
        assert (
            client_b.post(
                "/api/r3/transactions/preview",
                headers=headers_b,
                json={"customer_id": cid_a, "tx_type": "CREDIT", "amount_rupees": 100},
            ).status_code
            == 404
        )

        # Grant user_a OWNER membership in shop_b and test stale JWT shop_id override
        with factory() as s:
            s.add(
                ShopMembership(
                    shop_id=shop_b,
                    user_id=user_a,
                    role="OWNER",
                    status="ACTIVE",
                    created_at=utc_now(),
                )
            )
            s.commit()

        # Switch user_a's session to shop_b
        sel = client_a.post(
            "/api/auth/select-shop",
            headers=headers_a,
            json={"shop_id": shop_b},
        )
        assert sel.status_code == 200

        # Even if user_a replays the OLD tok_a (which has JWT claim shop_id=shop_a),
        # server-side auth_sessions.active_shop_id is shop_b, so Shop A customer is 404 and Shop B customer is 200!
        old_jwt_only = {"Authorization": f"Bearer {tok_a}"}
        assert client_a.get(f"/api/r3/customers/{cid_a}", headers=old_jwt_only).status_code == 404
        assert client_a.get(f"/api/r3/customers/{cid_b}", headers=old_jwt_only).status_code == 200


def test_confirmation_binding_shop_switch_idempotency_overpayment_and_concurrency(
    tmp_path: Path,
) -> None:
    app, factory, provider = _build_app(tmp_path)
    with TestClient(app) as client:
        tok_a, user_a, shop_a = _register_shop(
            client, provider, phone="9876543220", shop_name="Shop One"
        )
        headers = _ctx_headers(tok_a, shop_a, 1)

        # Create a second shop for user_a so we can switch A -> B -> A
        with factory() as s:
            shop_b = Shop(name="Shop Two", status="ACTIVE", created_at=utc_now())
            s.add(shop_b)
            s.flush()
            s.add(
                ShopMembership(
                    shop_id=shop_b.id,
                    user_id=user_a,
                    role="OWNER",
                    status="ACTIVE",
                    created_at=utc_now(),
                )
            )
            s.commit()
            shop_b_id = shop_b.id

        cust = client.post(
            "/api/r3/customers",
            headers=headers,
            json={"name": "Suresh Sharma", "phone": "9876500001"},
        ).json()
        cid = cust["id"]

        # Preview credit of Rs 500
        prev = client.post(
            "/api/r3/transactions/preview",
            headers=headers,
            json={"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": 500},
        )
        assert prev.status_code == 200
        pdata = prev.json()

        # Tampered token rejected
        bad = client.post(
            "/api/r3/transactions",
            headers=headers,
            json={
                "customer_id": cid,
                "tx_type": "CREDIT",
                "amount_paise": 50000,
                "client_tx_id": pdata["client_tx_id"],
                "confirmation_token": pdata["confirmation_token"] + "x",
            },
        )
        assert bad.status_code == 400

        # Mismatched amount rejected
        bad_amt = client.post(
            "/api/r3/transactions",
            headers=headers,
            json={
                "customer_id": cid,
                "tx_type": "CREDIT",
                "amount_paise": 90000,
                "client_tx_id": pdata["client_tx_id"],
                "confirmation_token": pdata["confirmation_token"],
            },
        )
        assert bad_amt.status_code == 400

        # Switch A -> B -> A: old confirmation_token MUST become invalid!
        assert client.post("/api/auth/select-shop", headers=headers, json={"shop_id": shop_b_id}).status_code == 200
        sel_back = client.post("/api/auth/select-shop", headers=headers, json={"shop_id": shop_a})
        assert sel_back.status_code == 200
        headers = _ctx_headers(
            sel_back.json()["access_token"],
            shop_a,
            sel_back.json()["shop_context_version"],
        )

        stale_confirm = client.post(
            "/api/r3/transactions",
            headers=headers,
            json={
                "customer_id": cid,
                "tx_type": "CREDIT",
                "amount_paise": 50000,
                "client_tx_id": pdata["client_tx_id"],
                "confirmation_token": pdata["confirmation_token"],
            },
        )
        assert stale_confirm.status_code == 400

        # Fresh preview -> commit succeeds
        prev2 = client.post(
            "/api/r3/transactions/preview",
            headers=headers,
            json={"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": 500},
        ).json()
        commit1 = client.post(
            "/api/r3/transactions",
            headers=headers,
            json={
                "customer_id": cid,
                "tx_type": "CREDIT",
                "amount_paise": 50000,
                "client_tx_id": prev2["client_tx_id"],
                "confirmation_token": prev2["confirmation_token"],
            },
        )
        assert commit1.status_code == 201

        # Idempotent retry returns 200 with duplicate_prevented=True
        commit_dup = client.post(
            "/api/r3/transactions",
            headers=headers,
            json={
                "customer_id": cid,
                "tx_type": "CREDIT",
                "amount_paise": 50000,
                "client_tx_id": prev2["client_tx_id"],
                "confirmation_token": prev2["confirmation_token"],
            },
        )
        assert commit_dup.status_code == 200
        assert commit_dup.json()["duplicate_prevented"] is True

        # Idempotency conflict with different payload returns 409
        prev_conflict = client.post(
            "/api/r3/transactions/preview",
            headers=headers,
            json={
                "customer_id": cid,
                "tx_type": "CREDIT",
                "amount_rupees": 100,
                "client_tx_id": prev2["client_tx_id"],
            },
        ).json()
        conflict_resp = client.post(
            "/api/r3/transactions",
            headers=headers,
            json={
                "customer_id": cid,
                "tx_type": "CREDIT",
                "amount_paise": 10000,
                "client_tx_id": prev2["client_tx_id"],
                "confirmation_token": prev_conflict["confirmation_token"],
            },
        )
        assert conflict_resp.status_code == 409

        # Overpayment (> Rs 500) rejected
        overpay = client.post(
            "/api/r3/transactions/preview",
            headers=headers,
            json={"customer_id": cid, "tx_type": "PAYMENT", "amount_rupees": 600},
        )
        assert overpay.status_code == 400

        # Concurrent repayments of Rs 400 each against Rs 500 balance: only 1 succeeds
        p1 = client.post(
            "/api/r3/transactions/preview",
            headers=headers,
            json={"customer_id": cid, "tx_type": "PAYMENT", "amount_rupees": 400},
        ).json()
        p2 = client.post(
            "/api/r3/transactions/preview",
            headers=headers,
            json={"customer_id": cid, "tx_type": "PAYMENT", "amount_rupees": 400},
        ).json()

        def _commit_pay(p):
            with TestClient(app) as c:
                return c.post(
                    "/api/r3/transactions",
                    headers=headers,
                    json={
                        "customer_id": cid,
                        "tx_type": "PAYMENT",
                        "amount_paise": 40000,
                        "client_tx_id": p["client_tx_id"],
                        "confirmation_token": p["confirmation_token"],
                    },
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            resps = list(pool.map(_commit_pay, [p1, p2]))

        statuses = sorted(r.status_code for r in resps)
        assert statuses in ([201, 400], [201, 409])
        detail = client.get(f"/api/r3/customers/{cid}", headers=headers).json()
        assert detail["customer"]["balance_paise"] == 10000


def test_voice_reminders_consents_archive_and_role_settings(tmp_path: Path) -> None:
    app, factory, provider = _build_app(tmp_path)
    with TestClient(app) as client_owner, TestClient(app) as client_emp:
        tok_owner, _uid, shop_id = _register_shop(
            client_owner, provider, phone="9876543230", shop_name="Lakshmi Mart"
        )
        headers_owner = _ctx_headers(tok_owner, shop_id, 1)

        # Register employee user and add EMPLOYEE membership to shop_id
        tok_emp, emp_uid, _emp_shop = _register_shop(
            client_emp, provider, phone="9876543231", shop_name="Emp Own Shop"
        )
        with factory() as s:
            s.add(
                ShopMembership(
                    shop_id=shop_id,
                    user_id=emp_uid,
                    role="EMPLOYEE",
                    status="ACTIVE",
                    created_at=utc_now(),
                )
            )
            s.commit()

        sel_emp = client_emp.post(
            "/api/auth/select-shop",
            headers={"Authorization": f"Bearer {tok_emp}"},
            json={"shop_id": shop_id},
        )
        headers_emp = _ctx_headers(
            sel_emp.json()["access_token"],
            shop_id,
            sel_emp.json()["shop_context_version"],
        )

        # Employee can read settings but cannot update them (403)
        assert client_emp.get("/api/r3/settings", headers=headers_emp).status_code == 200
        assert (
            client_emp.patch(
                "/api/r3/settings",
                headers=headers_emp,
                json={"name": "Unauthorized Rename"},
            ).status_code
            == 403
        )
        # Owner can update settings
        upd_set = client_owner.patch(
            "/api/r3/settings",
            headers=headers_owner,
            json={"name": "Lakshmi Super Mart", "default_language": "hi-IN"},
        )
        assert upd_set.status_code == 200
        assert upd_set.json()["name"] == "Lakshmi Super Mart"

        # Create customer and test voice parse -> signed confirmation -> commit
        cust = client_owner.post(
            "/api/r3/customers",
            headers=headers_owner,
            json={"name": "Ramesh Reddy", "phone": "9876511111"},
        ).json()
        cid = cust["id"]

        vp = client_owner.post(
            "/api/r3/voice/parse",
            headers=headers_owner,
            json={"transcript": "Add 250 credit to Ramesh Reddy", "language": "en-IN"},
        )
        assert vp.status_code == 200
        vdata = vp.json()
        assert vdata["intent"] == "CREDIT"
        assert vdata["can_commit"] is True
        assert vdata["confirmation_token"]

        vc = client_owner.post(
            "/api/r3/transactions",
            headers=headers_owner,
            json={
                "customer_id": cid,
                "tx_type": "CREDIT",
                "amount_paise": 25000,
                "source": "VOICE",
                "raw_transcript": vdata["transcript"],
                "client_tx_id": vdata["client_tx_id"],
                "confirmation_token": vdata["confirmation_token"],
            },
        )
        assert vc.status_code == 201

        # Independent WhatsApp vs SMS consent
        cons = client_owner.patch(
            f"/api/r3/customers/{cid}/consents",
            headers=headers_owner,
            json={"whatsapp_opted_in": True, "expected_phone": "9876511111"},
        )
        assert cons.status_code == 200
        assert cons.json()["whatsapp_opted_in"] is True
        assert cons.json()["sms_opted_in"] is False

        # Simulated WhatsApp dispatch succeeds; SMS dispatch skips
        wa_disp = client_owner.post(
            "/api/r3/reminders/dispatch",
            headers=headers_owner,
            json={"channel": "WHATSAPP"},
        )
        assert wa_disp.status_code == 200
        assert wa_disp.json()["sent_count"] == 1
        assert wa_disp.json()["is_simulated"] is True

        sms_disp = client_owner.post(
            "/api/r3/reminders/dispatch",
            headers=headers_owner,
            json={"channel": "SMS"},
        )
        assert sms_disp.status_code == 200
        assert sms_disp.json()["sent_count"] == 0
        assert sms_disp.json()["skipped_count"] == 1

        # Archival preserves history and blocks new transactions
        arch = client_owner.post(f"/api/r3/customers/{cid}/archive", headers=headers_owner)
        assert arch.status_code == 200
        assert arch.json()["is_archived"] is True
        detail = client_owner.get(f"/api/r3/customers/{cid}", headers=headers_owner).json()
        assert len(detail["transactions"]) == 1
        assert (
            client_owner.post(
                "/api/r3/transactions/preview",
                headers=headers_owner,
                json={"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": 50},
            ).status_code
            == 400
        )

        # Inactive membership & inactive shop rejected
        with factory() as s:
            mem = s.query(ShopMembership).filter_by(user_id=emp_uid, shop_id=shop_id).one()
            mem.status = "REVOKED"
            s.commit()
        assert client_emp.get("/api/r3/dashboard", headers=headers_emp).status_code == 403

        with factory() as s:
            shop = s.get(Shop, shop_id)
            shop.status = "SUSPENDED"
            s.commit()
        assert client_owner.get("/api/r3/dashboard", headers=headers_owner).status_code == 403


def test_confirmation_token_expiry_and_cross_user_rejection() -> None:
    import pytest
    from backend.modules.r3_business.confirmation import (
        ConfirmationTokenError,
        sign_confirmation_token,
        verify_confirmation_token,
    )

    secret = "test-auth-secret-32-chars-minimum-01"
    tok = sign_confirmation_token(
        secret=secret,
        user_id=1,
        session_id=10,
        shop_id=2,
        shop_context_version=1,
        customer_id=5,
        tx_type="CREDIT",
        amount_paise=15000,
        client_tx_id="tx-exp-1",
        expected_balance_paise=0,
        ttl_seconds=300,
        now_ts=1_000_000,
    )
    # Valid at t=1_000_100
    payload = verify_confirmation_token(
        secret=secret,
        token=tok,
        expected_user_id=1,
        expected_session_id=10,
        expected_shop_id=2,
        expected_shop_context_version=1,
        expected_customer_id=5,
        expected_tx_type="CREDIT",
        expected_amount_paise=15000,
        expected_client_tx_id="tx-exp-1",
        now_ts=1_000_100,
    )
    assert payload.amount_paise == 15000

    # Expired at t=1_000_301
    with pytest.raises(ConfirmationTokenError, match="expired"):
        verify_confirmation_token(
            secret=secret,
            token=tok,
            expected_user_id=1,
            expected_session_id=10,
            expected_shop_id=2,
            expected_shop_context_version=1,
            expected_customer_id=5,
            expected_tx_type="CREDIT",
            expected_amount_paise=15000,
            expected_client_tx_id="tx-exp-1",
            now_ts=1_000_301,
        )

    # Cross-user rejection
    with pytest.raises(ConfirmationTokenError, match="no longer valid"):
        verify_confirmation_token(
            secret=secret,
            token=tok,
            expected_user_id=2,
            expected_session_id=10,
            expected_shop_id=2,
            expected_shop_context_version=1,
            expected_customer_id=5,
            expected_tx_type="CREDIT",
            expected_amount_paise=15000,
            expected_client_tx_id="tx-exp-1",
            now_ts=1_000_100,
        )


def test_cancelled_confirmation_creates_no_ledger_record_and_cannot_execute(tmp_path: Path) -> None:
    app, _factory, provider = _build_app(tmp_path)
    with TestClient(app) as client:
        tok, _uid, _shop_id = _register_shop(
            client, provider, phone="9876543240", shop_name="Cancel Test Shop"
        )
        headers = _ctx_headers(tok, _shop_id, 1)

        cust = client.post(
            "/api/r3/customers",
            headers=headers,
            json={"name": "Kiran Rao", "phone": "9876599999"},
        ).json()
        cid = cust["id"]

        prev = client.post(
            "/api/r3/transactions/preview",
            headers=headers,
            json={"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": 300},
        ).json()

        # Cancel server-side
        cancel_resp = client.post(
            "/api/r3/transactions/cancel",
            headers=headers,
            json={
                "client_tx_id": prev["client_tx_id"],
                "confirmation_token": prev["confirmation_token"],
            },
        )
        assert cancel_resp.status_code == 200
        assert cancel_resp.json()["cancelled"] is True

        # No ledger record created
        txs = client.get(f"/api/r3/transactions?customer_id={cid}", headers=headers).json()
        assert txs == []
        detail = client.get(f"/api/r3/customers/{cid}", headers=headers).json()
        assert detail["customer"]["balance_paise"] == 0

        # Replaying cancelled confirmation must fail with 409
        replay_resp = client.post(
            "/api/r3/transactions",
            headers=headers,
            json={
                "customer_id": cid,
                "tx_type": "CREDIT",
                "amount_paise": 30000,
                "client_tx_id": prev["client_tx_id"],
                "confirmation_token": prev["confirmation_token"],
            },
        )
        assert replay_resp.status_code == 409

        # Still zero ledger records
        assert client.get(f"/api/r3/transactions?customer_id={cid}", headers=headers).json() == []

        # Alternate token encoding (e.g. extra padding) cannot evade cancellation
        alt_token = prev["confirmation_token"] + "=="
        alt_replay = client.post(
            "/api/r3/transactions",
            headers=headers,
            json={
                "customer_id": cid,
                "tx_type": "CREDIT",
                "amount_paise": 30000,
                "client_tx_id": prev["client_tx_id"],
                "confirmation_token": alt_token,
            },
        )
        assert alt_replay.status_code in (400, 409)
        assert client.get(f"/api/r3/transactions?customer_id={cid}", headers=headers).json() == []


def test_concurrent_cancel_vs_commit_and_stale_tab_headers(tmp_path: Path) -> None:
    app, factory, provider = _build_app(tmp_path)
    with TestClient(app) as client:
        tok, uid, shop_a = _register_shop(
            client, provider, phone="9876543250", shop_name="Race Shop A"
        )
        headers = _ctx_headers(tok, shop_a, 1)

        with factory() as s:
            shop_b = Shop(name="Race Shop B", status="ACTIVE", created_at=utc_now())
            s.add(shop_b)
            s.flush()
            s.add(
                ShopMembership(
                    shop_id=shop_b.id,
                    user_id=uid,
                    role="OWNER",
                    status="ACTIVE",
                    created_at=utc_now(),
                )
            )
            s.commit()
            shop_b_id = shop_b.id

        cid = client.post(
            "/api/r3/customers",
            headers=headers,
            json={"name": "Race Customer", "phone": "9876588888"},
        ).json()["id"]

        prev = client.post(
            "/api/r3/transactions/preview",
            headers=headers,
            json={"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": 200},
        ).json()

        def _do_cancel():
            with TestClient(app) as c:
                return c.post(
                    "/api/r3/transactions/cancel",
                    headers=headers,
                    json={
                        "client_tx_id": prev["client_tx_id"],
                        "confirmation_token": prev["confirmation_token"],
                    },
                )

        def _do_commit():
            with TestClient(app) as c:
                return c.post(
                    "/api/r3/transactions",
                    headers=headers,
                    json={
                        "customer_id": cid,
                        "tx_type": "CREDIT",
                        "amount_paise": 20000,
                        "client_tx_id": prev["client_tx_id"],
                        "confirmation_token": prev["confirmation_token"],
                    },
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_cancel = pool.submit(_do_cancel)
            f_commit = pool.submit(_do_commit)
            r_cancel = f_cancel.result()
            r_commit = f_commit.result()

        # Mutually exclusive outcomes
        assert (r_cancel.status_code, r_commit.status_code) in ((200, 409), (409, 201))
        txs = client.get(f"/api/r3/transactions?customer_id={cid}", headers=headers).json()
        if r_cancel.status_code == 200:
            assert txs == []
        else:
            assert len(txs) == 1

        # Stale-tab X-Shop-Id / X-Shop-Context-Version rejected after shop switch
        sel = client.post("/api/auth/select-shop", headers=headers, json={"shop_id": shop_b_id})
        assert sel.status_code == 200
        stale_create = client.post(
            "/api/r3/customers",
            headers={
                **headers,
                "X-Shop-Id": str(shop_a),
                "X-Shop-Context-Version": "1",
            },
            json={"name": "Wrong Shop Customer"},
        )
        assert stale_create.status_code == 409
        assert client.get("/api/r3/customers", headers={"Authorization": f"Bearer {sel.json()['access_token']}"}).json() == []


def test_missing_context_headers_stale_ab_switch_and_concurrent_shop_switch(
    tmp_path: Path,
) -> None:
    app, factory, provider = _build_app(tmp_path)
    with TestClient(app) as client:
        tok, uid, shop_a = _register_shop(
            client, provider, phone="9876543260", shop_name="Ctx Shop A"
        )
        headers_a_v1 = _ctx_headers(tok, shop_a, 1)

        with factory() as s:
            shop_b = Shop(name="Ctx Shop B", status="ACTIVE", created_at=utc_now())
            s.add(shop_b)
            s.flush()
            s.add(
                ShopMembership(
                    shop_id=shop_b.id,
                    user_id=uid,
                    role="OWNER",
                    status="ACTIVE",
                    created_at=utc_now(),
                )
            )
            s.commit()
            shop_b_id = shop_b.id

        # Missing X-Shop-Id / X-Shop-Context-Version on mutations rejected (400)
        assert (
            client.post(
                "/api/r3/customers",
                headers={"Authorization": f"Bearer {tok}"},
                json={"name": "Missing Both"},
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/r3/customers",
                headers={"Authorization": f"Bearer {tok}", "X-Shop-Id": str(shop_a)},
                json={"name": "Missing Version"},
            ).status_code
            == 400
        )

        cid = client.post(
            "/api/r3/customers",
            headers=headers_a_v1,
            json={"name": "Ctx Customer", "phone": "9876577777"},
        ).json()["id"]

        # Switch A -> B -> A: old v1 context header on A must be rejected with 409
        assert client.post("/api/auth/select-shop", headers={"Authorization": f"Bearer {tok}"}, json={"shop_id": shop_b_id}).status_code == 200
        sel_back = client.post("/api/auth/select-shop", headers={"Authorization": f"Bearer {tok}"}, json={"shop_id": shop_a})
        assert sel_back.status_code == 200
        scv_now = sel_back.json()["shop_context_version"]
        assert scv_now == 3

        assert (
            client.post(
                "/api/r3/transactions/preview",
                headers=headers_a_v1,
                json={"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": 100},
            ).status_code
            == 409
        )

        # Fresh preview at v3, then race select_shop(shop_b) vs commit_transaction(shop_a)
        headers_a_v3 = _ctx_headers(sel_back.json()["access_token"], shop_a, scv_now)
        prev = client.post(
            "/api/r3/transactions/preview",
            headers=headers_a_v3,
            json={"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": 150},
        ).json()

        def _switch_to_b():
            with TestClient(app) as c:
                return c.post(
                    "/api/auth/select-shop",
                    headers={"Authorization": f"Bearer {sel_back.json()['access_token']}"},
                    json={"shop_id": shop_b_id},
                )

        def _commit_on_a():
            with TestClient(app) as c:
                return c.post(
                    "/api/r3/transactions",
                    headers=headers_a_v3,
                    json={
                        "customer_id": cid,
                        "tx_type": "CREDIT",
                        "amount_paise": 15000,
                        "client_tx_id": prev["client_tx_id"],
                        "confirmation_token": prev["confirmation_token"],
                    },
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            fs = pool.submit(_switch_to_b)
            fc = pool.submit(_commit_on_a)
            rs = fs.result()
            rc = fc.result()

        assert rs.status_code == 200
        assert rc.status_code in (201, 409)
        # Never creates anything in shop_b
        assert client.get("/api/r3/customers", headers={"Authorization": f"Bearer {rs.json()['access_token']}"}).json() == []


def test_r3_nullable_customer_and_tx_fields_serialize_safely(tmp_path: Path) -> None:
    """Regression: nullable Customer.phone/address and LedgerTransaction.raw_transcript must not raise 500."""
    from backend.db.models import Customer, LedgerTransaction
    from backend.models import normalize_name

    app, factory, provider = _build_app(tmp_path)
    with TestClient(app) as client:
        token, user_id, shop_id = _register_shop(client, provider, phone="9876543299", shop_name="Nullable Field Store")

        with factory() as session:
            cust = Customer(
                shop_id=shop_id,
                name="Seetha Devi",
                normalized_name=normalize_name("Seetha Devi"),
                phone=None,
                address=None,
                preferred_language="te-IN",
            )
            session.add(cust)
            session.flush()
            tx = LedgerTransaction(
                shop_id=shop_id,
                customer_id=cust.id,
                client_tx_id="reg-nullable-1",
                tx_type="CREDIT",
                amount_paise=45000,
                note="Seeded credit",
                source="manual",
                created_by_user_id=user_id,
                raw_transcript=None,
            )
            session.add(tx)
            session.commit()
            cust_id = cust.id

        headers = {"Authorization": f"Bearer {token}"}
        dash = client.get("/api/r3/dashboard", headers=headers)
        assert dash.status_code == 200
        dash_body = dash.json()
        assert dash_body["total_outstanding_paise"] == 45000
        assert dash_body["top_dues"][0]["address"] == ""
        assert dash_body["top_dues"][0]["phone"] == ""
        assert dash_body["recent_transactions"][0]["raw_transcript"] == ""

        customers = client.get("/api/r3/customers", headers=headers)
        assert customers.status_code == 200
        assert customers.json()[0]["address"] == ""
        assert customers.json()[0]["phone"] == ""

        detail = client.get(f"/api/r3/customers/{cust_id}", headers=headers)
        assert detail.status_code == 200
        assert detail.json()["customer"]["address"] == ""
        assert detail.json()["transactions"][0]["raw_transcript"] == ""


def test_replaced_voice_preview_cannot_execute_after_cancel(tmp_path: Path) -> None:
    """Preflight regression: editing/replacing a voice preview invalidates old token server-side."""
    app, _, provider = _build_app(tmp_path)
    with TestClient(app) as client:
        token, _, shop_id = _register_shop(client, provider, phone="9876543288", shop_name="Voice Replace Store")
        headers = _ctx_headers(token, shop_id, 1)

        cust = client.post("/api/r3/customers", headers=headers, json={"name": "Ramesh", "phone": "9876501122"})
        assert cust.status_code == 201
        cid = cust.json()["id"]

        p1 = client.post(
            "/api/r3/voice/parse",
            headers=headers,
            json={"transcript": "Add 500 rupees credit to Ramesh", "language": "en-IN"},
        )
        assert p1.status_code == 200
        v1 = p1.json()
        assert v1["can_commit"] is True
        assert v1["confirmation_token"]

        # Simulate transcript edit -> server-side cancel of obsolete voice preview
        cancel_res = client.post(
            "/api/r3/transactions/cancel",
            headers=headers,
            json={"client_tx_id": v1["client_tx_id"], "confirmation_token": v1["confirmation_token"]},
        )
        assert cancel_res.status_code == 200
        assert cancel_res.json()["cancelled"] is True

        # Obsolete token must be rejected
        replay = client.post(
            "/api/r3/transactions",
            headers=headers,
            json={
                "customer_id": cid,
                "tx_type": "CREDIT",
                "amount_paise": 50000,
                "source": "VOICE",
                "client_tx_id": v1["client_tx_id"],
                "confirmation_token": v1["confirmation_token"],
            },
        )
        assert replay.status_code == 409

        # Fresh preview for edited transcript executes cleanly
        p2 = client.post(
            "/api/r3/voice/parse",
            headers=headers,
            json={"transcript": "Add 250 rupees credit to Ramesh", "language": "en-IN"},
        )
        assert p2.status_code == 200
        v2 = p2.json()
        assert v2["parsed"]["amount_paise"] == 25000
        commit = client.post(
            "/api/r3/transactions",
            headers=headers,
            json={
                "customer_id": cid,
                "tx_type": "CREDIT",
                "amount_paise": 25000,
                "source": "VOICE",
                "client_tx_id": v2["client_tx_id"],
                "confirmation_token": v2["confirmation_token"],
            },
        )
        assert commit.status_code == 201
        assert client.get(f"/api/r3/customers/{cid}", headers=headers).json()["customer"]["balance_paise"] == 25000


def test_voice_create_customer_confirmation_safety_and_financial_smoke(tmp_path: Path) -> None:
    """DEF-P19-011: voice CREATE_CUSTOMER requires signed confirmation, supports cancel/idempotency, and integrates cleanly with ledger smoke."""
    app, _factory, provider = _build_app(tmp_path)
    with TestClient(app) as client:
        token, _user_id, shop_id = _register_shop(client, provider, phone="9876543288", shop_name="Voice Customer Store")
        headers = {"Authorization": f"Bearer {token}", "X-Shop-Id": str(shop_id), "X-Shop-Context-Version": "1"}

        # 1. Preview only: zero customers & zero transactions created
        pv_cancel = client.post(
            "/api/r3/voice/parse",
            headers=headers,
            json={"transcript": "Add a new customer named Suresh Test.", "language": "en-IN"},
        )
        assert pv_cancel.status_code == 200
        pv1 = pv_cancel.json()
        assert pv1["intent"] == "CREATE_CUSTOMER"
        assert pv1["can_commit"] is True
        assert pv1["confirmation_token"]
        assert pv1["client_tx_id"]
        assert pv1["parsed"]["customer_name"] == "Suresh Test"
        assert client.get("/api/r3/customers", headers=headers).json() == []

        # 2. Cancel prevents customer creation and blocks replay
        c_res = client.post(
            "/api/r3/transactions/cancel",
            headers=headers,
            json={"client_tx_id": pv1["client_tx_id"], "confirmation_token": pv1["confirmation_token"]},
        )
        assert c_res.status_code == 200 and c_res.json()["cancelled"] is True
        replay_cancelled = client.post(
            "/api/r3/voice/create-customer",
            headers=headers,
            json={
                "name": "Suresh Test",
                "preferred_language": "en-IN",
                "client_tx_id": pv1["client_tx_id"],
                "confirmation_token": pv1["confirmation_token"],
            },
        )
        assert replay_cancelled.status_code == 409
        assert client.get("/api/r3/customers", headers=headers).json() == []

        # 3. Fresh preview -> tampered name rejected -> valid confirm creates customer with 0 tx
        pv2 = client.post(
            "/api/r3/voice/parse",
            headers=headers,
            json={"transcript": "Add a new customer named Suresh Test.", "language": "en-IN"},
        ).json()
        assert pv2["can_commit"] is True and pv2["confirmation_token"]

        tampered = client.post(
            "/api/r3/voice/create-customer",
            headers=headers,
            json={
                "name": "Other Person",
                "preferred_language": "en-IN",
                "client_tx_id": pv2["client_tx_id"],
                "confirmation_token": pv2["confirmation_token"],
            },
        )
        assert tampered.status_code == 400

        # Stale shop context version rejected
        stale = client.post(
            "/api/r3/voice/create-customer",
            headers={"Authorization": f"Bearer {token}", "X-Shop-Id": str(shop_id), "X-Shop-Context-Version": "99"},
            json={
                "name": "Suresh Test",
                "preferred_language": "en-IN",
                "client_tx_id": pv2["client_tx_id"],
                "confirmation_token": pv2["confirmation_token"],
            },
        )
        assert stale.status_code == 409

        created = client.post(
            "/api/r3/voice/create-customer",
            headers=headers,
            json={
                "name": "Suresh Test",
                "preferred_language": "en-IN",
                "client_tx_id": pv2["client_tx_id"],
                "confirmation_token": pv2["confirmation_token"],
                "raw_transcript": "Add a new customer named Suresh Test.",
            },
        )
        assert created.status_code == 201
        cust_out = created.json()["customer"]
        assert cust_out["name"] == "Suresh Test"
        assert cust_out["balance_paise"] == 0
        suresh_id = cust_out["id"]

        # Idempotent retry returns 200 duplicate_prevented=True with zero duplicate customer
        dup_retry = client.post(
            "/api/r3/voice/create-customer",
            headers=headers,
            json={
                "name": "Suresh Test",
                "preferred_language": "en-IN",
                "client_tx_id": pv2["client_tx_id"],
                "confirmation_token": pv2["confirmation_token"],
            },
        )
        assert dup_retry.status_code == 200
        assert dup_retry.json()["duplicate_prevented"] is True
        assert dup_retry.json()["customer"]["id"] == suresh_id
        assert len(client.get("/api/r3/customers", headers=headers).json()) == 1

        # Customer creation creates zero ledger transactions
        assert client.get("/api/r3/shop/summary", headers=headers).json()["total_outstanding_paise"] == 0

        # 4. Financial smoke: ₹500 credit -> ₹200 repayment -> ₹300 balance query & dashboard
        credit_pv = client.post(
            "/api/r3/voice/parse",
            headers=headers,
            json={"transcript": "Add 500 rupees credit to Suresh Test", "language": "en-IN"},
        ).json()
        assert credit_pv["can_commit"] is True and credit_pv["parsed"]["matched_customer_id"] == suresh_id
        assert client.post(
            "/api/r3/transactions",
            headers=headers,
            json={
                "customer_id": suresh_id,
                "tx_type": "CREDIT",
                "amount_paise": 50000,
                "source": "VOICE",
                "client_tx_id": credit_pv["client_tx_id"],
                "confirmation_token": credit_pv["confirmation_token"],
            },
        ).status_code == 201

        pay_pv = client.post(
            "/api/r3/voice/parse",
            headers=headers,
            json={"transcript": "Suresh Test paid 200 rupees", "language": "en-IN"},
        ).json()
        assert pay_pv["can_commit"] is True and pay_pv["parsed"]["matched_customer_id"] == suresh_id
        assert client.post(
            "/api/r3/transactions",
            headers=headers,
            json={
                "customer_id": suresh_id,
                "tx_type": "PAYMENT",
                "amount_paise": 20000,
                "source": "VOICE",
                "client_tx_id": pay_pv["client_tx_id"],
                "confirmation_token": pay_pv["confirmation_token"],
            },
        ).status_code == 201

        bal_q = client.post(
            "/api/r3/voice/parse",
            headers=headers,
            json={"transcript": "How much does Suresh Test owe?", "language": "en-IN"},
        ).json()
        assert bal_q["can_commit"] is False
        assert "300" in bal_q["assistant_reply"]

        detail = client.get(f"/api/r3/customers/{suresh_id}", headers=headers).json()
        assert detail["customer"]["balance_paise"] == 30000
        assert len(detail["transactions"]) == 2
        assert client.get("/api/r3/shop/summary", headers=headers).json()["total_outstanding_paise"] == 30000


def test_p19_final_gate_voice_customer_auth_expiry_idempotency_and_concurrency(tmp_path: Path, monkeypatch) -> None:
    """DEF-P19-012, DEF-P19-013, DEF-P19-014: post-lock auth/expiry, authoritative replay, and concurrency."""
    from datetime import datetime, timedelta, timezone
    import threading
    import pytest
    from sqlalchemy import select
    from backend.db.models import AuditEvent, AuthSession, Customer, CustomerConsent, ShopMembership, User

    app, factory, provider = _build_app(tmp_path)
    with TestClient(app) as client:
        owner_tok, owner_id, shop_a_id = _register_shop(
            client, provider, phone="9876543281", shop_name="Final Gate Shop A"
        )
        owner_hdr = {"Authorization": f"Bearer {owner_tok}", "X-Shop-Id": str(shop_a_id), "X-Shop-Context-Version": "1"}

        # Invite and join an employee for membership-deactivation & credential-version tests
        inv = client.post(
            "/api/r3/team/invitations",
            headers=owner_hdr,
            json={"employee_name": "Gate Emp", "phone": "9876543282", "role": "EMPLOYEE"},
        ).json()
        emp_tok, _emp_uid, _emp_shop_id = _register_shop(
            client, provider, phone="9876543282", shop_name="Emp Shop B"
        )
        emp_acc = client.post(f"/api/r3/invitations/{inv['id']}/accept", headers={"Authorization": f"Bearer {emp_tok}"})
        assert emp_acc.status_code == 200
        emp_sel = client.post(
            "/api/auth/select-shop",
            headers={"Authorization": f"Bearer {emp_tok}"},
            json={"shop_id": shop_a_id},
        ).json()
        emp_hdr = {
            "Authorization": f"Bearer {emp_sel['access_token']}",
            "X-Shop-Id": str(shop_a_id),
            "X-Shop-Context-Version": str(emp_sel["shop_context_version"]),
        }

        # DEF-P19-012a: Membership deactivated between preview and commit_voice_customer (service-level revalidation)
        pv_deact = client.post(
            "/api/r3/voice/parse",
            headers=emp_hdr,
            json={"transcript": "Add a new customer named Deact Blocked.", "language": "en-IN"},
        ).json()
        assert pv_deact["can_commit"] is True
        with factory() as s:
            mem = s.scalar(
                select(ShopMembership).where(
                    ShopMembership.shop_id == shop_a_id,
                    ShopMembership.role == "EMPLOYEE",
                )
            )
            assert mem is not None
            mem.status = "REVOKED"
            s.commit()
        deact_res = client.post(
            "/api/r3/voice/create-customer",
            headers=emp_hdr,
            json={
                "name": "Deact Blocked",
                "preferred_language": "en-IN",
                "client_tx_id": pv_deact["client_tx_id"],
                "confirmation_token": pv_deact["confirmation_token"],
            },
        )
        assert deact_res.status_code == 403
        with factory() as s:
            assert s.scalar(select(Customer).where(Customer.shop_id == shop_a_id, Customer.name == "Deact Blocked")) is None
            assert s.scalar(select(AuditEvent).where(AuditEvent.shop_id == shop_a_id, AuditEvent.entity_id == pv_deact["client_tx_id"])) is None
            # Restore employee membership for next test
            mem = s.scalar(select(ShopMembership).where(ShopMembership.shop_id == shop_a_id, ShopMembership.role == "EMPLOYEE"))
            mem.status = "ACTIVE"
            s.commit()

        # DEF-P19-012b: Credential version mismatch between preview and commit
        pv_cred = client.post(
            "/api/r3/voice/parse",
            headers=owner_hdr,
            json={"transcript": "Add a new customer named Cred Blocked.", "language": "en-IN"},
        ).json()
        with factory() as s:
            u = s.get(User, owner_id)
            u.credential_version = (u.credential_version or 1) + 1
            s.commit()
        cred_res = client.post(
            "/api/r3/voice/create-customer",
            headers=owner_hdr,
            json={
                "name": "Cred Blocked",
                "preferred_language": "en-IN",
                "client_tx_id": pv_cred["client_tx_id"],
                "confirmation_token": pv_cred["confirmation_token"],
            },
        )
        assert cred_res.status_code == 401
        with factory() as s:
            assert s.scalar(select(Customer).where(Customer.shop_id == shop_a_id, Customer.name == "Cred Blocked")) is None
            # Align session credential_version back for subsequent tests
            u = s.get(User, owner_id)
            sess = s.scalar(select(AuthSession).where(AuthSession.user_id == owner_id))
            sess.credential_version = u.credential_version
            s.commit()

        # DEF-P19-013: Controlled clock advances AFTER AuthSession/ShopMembership/Shop locks are acquired
        # (Would pass the old pre-lock timestamp check and FAIL the old code, proving post-lock utc_now() is used)
        pv_exp = client.post(
            "/api/r3/voice/parse",
            headers=owner_hdr,
            json={"transcript": "Add a new customer named Expired Lock.", "language": "en-IN"},
        ).json()
        import backend.modules.r3_business.service as r3_svc_mod
        from backend.db.models import LedgerTransaction
        from backend.auth.dependencies import ShopContext
        from backend.modules.r3_business.schemas import R3VoiceCustomerCommitRequest

        future_utc = datetime.now(timezone.utc) + timedelta(seconds=600)
        orig_utc_now = r3_svc_mod.utc_now
        clock_state = {"expired": False}

        def _controlled_clock():
            return future_utc if clock_state["expired"] else orig_utc_now()

        monkeypatch.setattr(r3_svc_mod, "utc_now", _controlled_clock)
        with factory() as s:
            sess = s.scalar(select(AuthSession).where(AuthSession.user_id == owner_id))
            sess.expires_at = future_utc + timedelta(hours=1)
            s.commit()

        # Advance clock only when commit_voice_customer reaches session.get(User, ...) AFTER all locks
        from sqlalchemy.orm import Session as _SASession
        orig_sa_get = _SASession.get

        def _spy_get(self_sess, entity, ident, **kw):
            res = orig_sa_get(self_sess, entity, ident, **kw)
            if entity is User:
                # All row locks (AuthSession, ShopMembership, Shop) have now been acquired;
                # advance clock so only a post-lock utc_now() observes expiry.
                clock_state["expired"] = True
            return res

        monkeypatch.setattr(_SASession, "get", _spy_get)
        exp_res = client.post(
            "/api/r3/voice/create-customer",
            headers=owner_hdr,
            json={
                "name": "Expired Lock",
                "preferred_language": "en-IN",
                "client_tx_id": pv_exp["client_tx_id"],
                "confirmation_token": pv_exp["confirmation_token"],
            },
        )
        monkeypatch.undo()
        assert exp_res.status_code == 400
        with factory() as s:
            assert s.scalar(select(Customer).where(Customer.shop_id == shop_a_id, Customer.name == "Expired Lock")) is None
            assert s.scalar(select(AuditEvent).where(AuditEvent.shop_id == shop_a_id, AuditEvent.entity_id == pv_exp["client_tx_id"])) is None

        # DEF-P19-012c: Service-level final authorization with stale ShopContext after membership revocation
        r3_service = r3_svc_mod.R3BusinessService(
            session_factory=factory,
            auth_config=get_auth_config(
                env="test",
                auth_secret="test-auth-secret-32-chars-minimum-01",
                otp_secret="test-otp-secret-32-chars-minimum-002",
                refresh_secret="test-refresh-secret-32-chars-min-003",
                allow_simulated_otp=True,
                legacy_routes_enabled=False,
            ),
        )
        pv_svc = client.post(
            "/api/r3/voice/parse",
            headers=emp_hdr,
            json={"transcript": "Add a new customer named Stale Ctx Cust.", "language": "en-IN"},
        ).json()
        with factory() as s:
            emp_mem = s.scalar(select(ShopMembership).where(ShopMembership.shop_id == shop_a_id, ShopMembership.role == "EMPLOYEE"))
            emp_sess = s.scalar(
                select(AuthSession).where(
                    AuthSession.user_id == emp_mem.user_id,
                    AuthSession.active_shop_id == shop_a_id,
                )
            )
            stale_ctx = ShopContext(
                user_id=emp_mem.user_id,
                session_id=emp_sess.id,
                shop_id=shop_a_id,
                shop_name="Final Gate Shop A",
                shop_location="Hyd",
                default_language="en-IN",
                timezone="Asia/Kolkata",
                role="EMPLOYEE",
                shop_context_version=int(emp_sel["shop_context_version"]),
            )
            emp_mem.status = "REVOKED"
            s.commit()
        with pytest.raises(r3_svc_mod.R3BusinessError) as svc_exc:
            r3_service.commit_voice_customer(
                stale_ctx,
                R3VoiceCustomerCommitRequest(
                    name="Stale Ctx Cust",
                    preferred_language="en-IN",
                    client_tx_id=pv_svc["client_tx_id"],
                    confirmation_token=pv_svc["confirmation_token"],
                ),
            )
        assert svc_exc.value.status_code == 403
        with factory() as s:
            assert s.scalar(select(Customer).where(Customer.shop_id == shop_a_id, Customer.name == "Stale Ctx Cust")) is None
            emp_mem = s.scalar(select(ShopMembership).where(ShopMembership.shop_id == shop_a_id, ShopMembership.role == "EMPLOYEE"))
            emp_mem.status = "ACTIVE"
            s.commit()

        # DEF-P19-014: Authoritative idempotent replay after credit + WhatsApp consent update
        pv_idem = client.post(
            "/api/r3/voice/parse",
            headers=owner_hdr,
            json={"transcript": "Add a new customer named Suresh Retry.", "language": "en-IN"},
        ).json()
        c_idem = client.post(
            "/api/r3/voice/create-customer",
            headers=owner_hdr,
            json={
                "name": "Suresh Retry",
                "preferred_language": "en-IN",
                "client_tx_id": pv_idem["client_tx_id"],
                "confirmation_token": pv_idem["confirmation_token"],
            },
        )
        assert c_idem.status_code == 201
        cid_idem = c_idem.json()["customer"]["id"]

        # Update phone & enable WhatsApp consent + record ₹500 credit
        assert client.patch(
            f"/api/r3/customers/{cid_idem}",
            headers=owner_hdr,
            json={"phone": "9876511111"},
        ).status_code == 200
        assert client.patch(
            f"/api/r3/customers/{cid_idem}/consents",
            headers=owner_hdr,
            json={"whatsapp_opted_in": True, "expected_phone": "+919876511111"},
        ).status_code == 200
        cr_pv = client.post(
            "/api/r3/transactions/preview",
            headers=owner_hdr,
            json={"customer_id": cid_idem, "tx_type": "CREDIT", "amount_rupees": "500"},
        ).json()
        assert client.post(
            "/api/r3/transactions",
            headers=owner_hdr,
            json={
                "customer_id": cid_idem,
                "tx_type": "CREDIT",
                "amount_paise": 50000,
                "client_tx_id": cr_pv["client_tx_id"],
                "confirmation_token": cr_pv["confirmation_token"],
            },
        ).status_code == 201

        replay = client.post(
            "/api/r3/voice/create-customer",
            headers=owner_hdr,
            json={
                "name": "Suresh Retry",
                "preferred_language": "en-IN",
                "client_tx_id": pv_idem["client_tx_id"],
                "confirmation_token": pv_idem["confirmation_token"],
            },
        )
        assert replay.status_code == 200
        rj = replay.json()
        assert rj["duplicate_prevented"] is True
        assert rj["customer"]["id"] == cid_idem
        assert rj["customer"]["balance_paise"] == 50000
        assert rj["customer"]["whatsapp_opted_in"] is True
        assert rj["customer"]["sms_opted_in"] is False

        with factory() as s:
            assert len(s.scalars(select(Customer).where(Customer.shop_id == shop_a_id, Customer.name == "Suresh Retry")).all()) == 1
            assert len(s.scalars(select(CustomerConsent).where(CustomerConsent.customer_id == cid_idem)).all()) == 2
            assert len(s.scalars(select(AuditEvent).where(AuditEvent.shop_id == shop_a_id, AuditEvent.action == "VOICE_CUSTOMER_CREATED", AuditEvent.entity_id == pv_idem["client_tx_id"])).all()) == 1

        # Concurrent commits using same confirmation
        pv_conc = client.post(
            "/api/r3/voice/parse",
            headers=owner_hdr,
            json={"transcript": "Add a new customer named Race Same.", "language": "en-IN"},
        ).json()

        def _commit_race():
            with TestClient(app) as c:
                return c.post(
                    "/api/r3/voice/create-customer",
                    headers=owner_hdr,
                    json={
                        "name": "Race Same",
                        "preferred_language": "en-IN",
                        "client_tx_id": pv_conc["client_tx_id"],
                        "confirmation_token": pv_conc["confirmation_token"],
                    },
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_commit_race)
            f2 = pool.submit(_commit_race)
            r1 = f1.result()
            r2 = f2.result()
        assert sorted([r1.status_code, r2.status_code]) == [200, 201]
        with factory() as s:
            assert len(s.scalars(select(Customer).where(Customer.shop_id == shop_a_id, Customer.name == "Race Same")).all()) == 1

        # Cancellation racing against commit
        pv_rc = client.post(
            "/api/r3/voice/parse",
            headers=owner_hdr,
            json={"transcript": "Add a new customer named Mahesh Alpha.", "language": "en-IN"},
        ).json()
        assert pv_rc["can_commit"] is True and pv_rc["confirmation_token"]

        def _rc_commit():
            with TestClient(app) as c:
                return c.post(
                    "/api/r3/voice/create-customer",
                    headers=owner_hdr,
                    json={
                        "name": "Mahesh Alpha",
                        "preferred_language": "en-IN",
                        "client_tx_id": pv_rc["client_tx_id"],
                        "confirmation_token": pv_rc["confirmation_token"],
                    },
                )

        def _rc_cancel():
            with TestClient(app) as c:
                return c.post(
                    "/api/r3/transactions/cancel",
                    headers=owner_hdr,
                    json={"client_tx_id": pv_rc["client_tx_id"], "confirmation_token": pv_rc["confirmation_token"]},
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            fc = pool.submit(_rc_commit)
            fx = pool.submit(_rc_cancel)
            res_c = fc.result()
            res_x = fx.result()
        assert (res_c.status_code == 201 and res_x.status_code == 409) or (res_c.status_code == 409 and res_x.status_code == 200)

        # Two separate previews for same normalized name -> genuinely concurrent commit race
        pv_d1 = client.post(
            "/api/r3/voice/parse",
            headers=owner_hdr,
            json={"transcript": "Add a new customer named Dup Name.", "language": "en-IN"},
        ).json()
        pv_d2 = client.post(
            "/api/r3/voice/parse",
            headers=owner_hdr,
            json={"transcript": "Add a new customer named Dup Name.", "language": "en-IN"},
        ).json()
        dup_barrier = threading.Barrier(2)

        def _dup_race(pv_obj: dict):
            dup_barrier.wait(timeout=5.0)
            with TestClient(app) as c:
                return c.post(
                    "/api/r3/voice/create-customer",
                    headers=owner_hdr,
                    json={
                        "name": "Dup Name",
                        "preferred_language": "en-IN",
                        "client_tx_id": pv_obj["client_tx_id"],
                        "confirmation_token": pv_obj["confirmation_token"],
                    },
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            df1 = pool.submit(_dup_race, pv_d1)
            df2 = pool.submit(_dup_race, pv_d2)
            d1_res = df1.result()
            d2_res = df2.result()
        assert sorted([d1_res.status_code, d2_res.status_code]) == [201, 409]
        with factory() as s:
            dup_custs = s.scalars(select(Customer).where(Customer.shop_id == shop_a_id, Customer.name == "Dup Name")).all()
            assert len(dup_custs) == 1
            assert len(s.scalars(select(CustomerConsent).where(CustomerConsent.customer_id == dup_custs[0].id)).all()) == 2
            assert len(s.scalars(select(LedgerTransaction).where(LedgerTransaction.customer_id == dup_custs[0].id)).all()) == 0
            assert len(s.scalars(select(AuditEvent).where(AuditEvent.shop_id == shop_a_id, AuditEvent.action == "VOICE_CUSTOMER_CREATED", AuditEvent.entity_id.in_([pv_d1["client_tx_id"], pv_d2["client_tx_id"]]))).all()) == 1
        # Manual customer creation still permits a distinct-phone same-name customer
        man_dup = client.post(
            "/api/r3/customers",
            headers=owner_hdr,
            json={"name": "Dup Name", "phone": "9876533333", "preferred_language": "en-IN"},
        )
        assert man_dup.status_code == 201
