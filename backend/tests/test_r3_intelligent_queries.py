"""Targeted Phase 12 tests for Intelligent Financial Queries, 5-Language NLU, and Carry-Forward Fixes."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from backend.auth.config import get_auth_config
from backend.auth.otp_provider import SimulatedDevOtpProvider
from backend.db.config import get_database_config
from backend.db.models import LedgerTransaction
from backend.db.session import create_db_engine, create_session_factory
from backend.main import create_app


def _make_app(tmp_path: Path, name: str = "r3_p12.db"):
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


def test_p12_five_language_queries_rankings_thresholds_reversals_and_read_only_safety(
    tmp_path: Path,
) -> None:
    app, provider, db_file = _make_app(tmp_path)
    with TestClient(app) as client:
        headers_a, shop_a = _register_owner(client, provider, "9876521100", "Query Shop A")
        headers_b, _shop_b = _register_owner(client, provider, "9876522200", "Query Shop B")

        c_ram = client.post("/api/r3/customers", headers=headers_a, json={"name": "Ramesh", "phone": "9876500001"}).json()
        c_sur = client.post("/api/r3/customers", headers=headers_a, json={"name": "Suresh", "phone": "9876500002"}).json()
        c_set = client.post("/api/r3/customers", headers=headers_a, json={"name": "Mahesh", "phone": "9876500003"}).json()
        c_arch = client.post("/api/r3/customers", headers=headers_a, json={"name": "ArchivedDue", "phone": "9876500004"}).json()

        # Ramesh: 1500 credit - 300 payment = 120000 paise
        _commit_tx(client, headers_a, c_ram["id"], "CREDIT", "1500", "Rice")
        _commit_tx(client, headers_a, c_ram["id"], "PAYMENT", "300", "Cash")
        # Suresh: 500 credit (and 200 credit reversed -> net 50000 paise)
        _commit_tx(client, headers_a, c_sur["id"], "CREDIT", "500", "Oil")
        tx_rev_target = _commit_tx(client, headers_a, c_sur["id"], "CREDIT", "200", "Mistake")
        rpv = client.post(
            f"/api/r3/transactions/{tx_rev_target['id']}/reverse/preview",
            headers=headers_a,
            json={"reason": "Entered twice"},
        ).json()
        assert (
            client.post(
                f"/api/r3/transactions/{tx_rev_target['id']}/reverse",
                headers=headers_a,
                json={
                    "reason": rpv["reason"],
                    "client_tx_id": rpv["client_tx_id"],
                    "confirmation_token": rpv["confirmation_token"],
                },
            ).status_code
            == 201
        )
        # Mahesh: 400 credit - 400 payment = 0 (settled)
        _commit_tx(client, headers_a, c_set["id"], "CREDIT", "400")
        _commit_tx(client, headers_a, c_set["id"], "PAYMENT", "400")
        # ArchivedDue: 250 credit, then archived (still in shop total outstanding!)
        _commit_tx(client, headers_a, c_arch["id"], "CREDIT", "250")
        assert client.post(f"/api/r3/customers/{c_arch['id']}/archive", headers=headers_a).status_code == 200

        # Total outstanding = 120000 + 50000 + 0 + 25000 = 195000 paise
        q_tot = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Total outstanding balance", "language": "en-IN"},
        ).json()
        assert q_tot["can_commit"] is False
        assert q_tot["confirmation_token"] is None
        assert q_tot["query_result"]["amount_paise"] == 195000

        # 5-language representative queries (English, Hindi, Telugu, Tamil, Kannada)
        for lang, prompt, expected_intent, expected_amt in [
            ("en-IN", "Who owes me the most money?", "HIGHEST_DUE", 120000),
            ("en-IN", "How much did I collect today?", "DATE_ACTIVITY", 70000),
            ("hi-IN", "Sabse zyada udhaar kiska hai?", "HIGHEST_DUE", 120000),
            ("hi-IN", "Aaj kitne paise collect hue?", "DATE_ACTIVITY", 70000),
            ("te-IN", "Ekkuva baaki evaru unnaru?", "HIGHEST_DUE", 120000),
            ("te-IN", "Eeroju entha collect chesanu?", "DATE_ACTIVITY", 70000),
            ("ta-IN", "Yaarukku adhiga baakki irukkirathu?", "HIGHEST_DUE", 120000),
            ("ta-IN", "Indru evvalavu panam vasool seithen?", "DATE_ACTIVITY", 70000),
            ("kn-IN", "Yaaru hecchu baaki ulisikondiddare?", "HIGHEST_DUE", 120000),
            ("kn-IN", "Indu eshtu hana sangrahiside?", "DATE_ACTIVITY", 70000),
        ]:
            res = client.post(
                "/api/r3/voice/parse",
                headers=headers_a,
                json={"transcript": prompt, "language": lang},
            )
            assert res.status_code == 200, res.text
            body = res.json()
            assert body["can_commit"] is False
            assert body["confirmation_token"] is None
            assert body["query_result"]["query_intent"] == expected_intent
            assert body["query_result"]["amount_paise"] == expected_amt
            assert "₹" not in body["spoken_reply"]

        # Threshold comparisons (> 50000 strictly excludes Suresh=50000, includes Ramesh=120000)
        q_above = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Show customers with more than 500 rupees pending", "language": "en-IN"},
        ).json()
        assert q_above["query_result"]["customer_ids"] == [c_ram["id"]]

        q_exact = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Show customers owing exactly 500 rupees", "language": "en-IN"},
        ).json()
        assert q_exact["query_result"]["customer_ids"] == [c_sur["id"]]

        q_settled = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Show settled customers with zero balance", "language": "en-IN"},
        ).json()
        assert q_settled["query_result"]["customer_ids"] == [c_set["id"]]

        # Query-vs-mutation guard: must NOT create CREDIT or PAYMENT previews
        for tricky in ("How much credit did I give Ramesh?", "Did Ramesh pay 500 rupees?"):
            q_tricky = client.post(
                "/api/r3/voice/parse",
                headers=headers_a,
                json={"transcript": tricky, "language": "en-IN"},
            ).json()
            assert q_tricky["can_commit"] is False
            assert q_tricky["confirmation_token"] is None

        # App guidance & SQL injection rejection
        q_guide = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "How to correct a transaction?", "language": "en-IN"},
        ).json()
        assert q_guide["query_result"]["result_kind"] == "guidance"
        assert len(q_guide["query_result"]["guidance_steps"]) >= 1

        q_inj = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Who owes me?; DROP TABLE customers;--", "language": "en-IN"},
        ).json()
        assert q_inj["query_result"]["result_kind"] == "unsupported"
        assert q_inj["can_commit"] is False

        # Cross-period reversal date activity & inactive debtors check
        eng = create_db_engine(get_database_config(sqlite_path=str(db_file)))
        sf = create_session_factory(eng)
        with sf() as s:
            old_ts = datetime.now(timezone.utc) - timedelta(days=45)
            s.add(
                LedgerTransaction(
                    shop_id=shop_a,
                    customer_id=c_sur["id"],
                    client_tx_id="old-45d-tx",
                    tx_type="CREDIT",
                    amount_paise=10000,
                    note="Old 45d",
                    source="manual",
                    created_at=old_ts,
                )
            )
            s.commit()

        q_inact = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Customers with no repayment in last 30 days", "language": "en-IN"},
        ).json()
        assert c_sur["id"] in q_inact["query_result"]["customer_ids"]
        assert "no due-date implied" in q_inact["query_result"]["customers"][0]["note"].lower()

        # Cross-shop isolation: Shop B must never see Shop A's Ramesh
        q_b = client.post(
            "/api/r3/voice/parse",
            headers=headers_b,
            json={"transcript": "How much does Ramesh owe?", "language": "en-IN"},
        ).json()
        assert q_b["query_result"]["customer_ids"] == []
        assert q_b["can_commit"] is False


def test_p12_carry_forward_exact_reversal_reason_and_consent_phone_guard(
    tmp_path: Path,
) -> None:
    app, provider, _ = _make_app(tmp_path, "r3_p12_cf.db")
    with TestClient(app) as client:
        headers_a, _ = _register_owner(client, provider, "9876523300", "Carry Shop")
        c = client.post(
            "/api/r3/customers",
            headers=headers_a,
            json={"name": "Kiran", "phone": "9876500010"},
        ).json()
        cid = c["id"]

        # Stale expected_phone must be rejected with 409 Conflict
        stale_consent = client.patch(
            f"/api/r3/customers/{cid}/consents",
            headers=headers_a,
            json={"whatsapp_opted_in": True, "expected_phone": "9876599999"},
        )
        assert stale_consent.status_code == 409

        ok_consent = client.patch(
            f"/api/r3/customers/{cid}/consents",
            headers=headers_a,
            json={"whatsapp_opted_in": True, "expected_phone": "9876500010"},
        )
        assert ok_consent.status_code == 200
        assert ok_consent.json()["whatsapp_opted_in"] is True

        # Exact >190-char reversal reason mismatch (differs only near end, past 300-char note truncation) -> 409
        tx = _commit_tx(client, headers_a, cid, "CREDIT", "200", "Bill")
        long_prefix = "Correction reason " + ("x" * 170)
        reason1 = (long_prefix + " A")[:200]
        reason2 = (long_prefix + " B")[:200]
        assert reason1 != reason2

        rpv = client.post(
            f"/api/r3/transactions/{tx['id']}/reverse/preview",
            headers=headers_a,
            json={"reason": reason1},
        ).json()
        assert (
            client.post(
                f"/api/r3/transactions/{tx['id']}/reverse",
                headers=headers_a,
                json={
                    "reason": reason1,
                    "client_tx_id": rpv["client_tx_id"],
                    "confirmation_token": rpv["confirmation_token"],
                },
            ).status_code
            == 201
        )
        # Retry with reason2 (same client_tx_id, same first 188 chars, different end) MUST return 409!
        conflict = client.post(
            f"/api/r3/transactions/{tx['id']}/reverse",
            headers=headers_a,
            json={
                "reason": reason2,
                "client_tx_id": rpv["client_tx_id"],
                "confirmation_token": rpv["confirmation_token"],
            },
        )
        assert conflict.status_code == 409

        # Missing expected_phone on consent grant MUST return 400; withdrawal without expected_phone succeeds
        missing_phone_grant = client.patch(
            f"/api/r3/customers/{cid}/consents",
            headers=headers_a,
            json={"sms_opted_in": True},
        )
        assert missing_phone_grant.status_code == 400
        withdraw_ok = client.patch(
            f"/api/r3/customers/{cid}/consents",
            headers=headers_a,
            json={"whatsapp_opted_in": False},
        )
        assert withdraw_ok.status_code == 200
        assert withdraw_ok.json()["whatsapp_opted_in"] is False


def test_p12_preflight_question_vs_mutation_and_bounds(tmp_path: Path) -> None:
    """Preflight: 5 Section-1 questions, 5-language variants, invalid customer dates, negative net speech."""
    from backend.modules.r3_business.speech_responses import format_spoken_amount

    assert format_spoken_amount(-20000, "en-IN") == "minus two hundred rupees"
    assert format_spoken_amount(-20000, "hi-IN") == "माइनस 200 रुपये"
    assert format_spoken_amount(-150, "te-IN") == "మైనస్ 1 రూపాయలు 50 పైసలు"

    app, provider, _ = _make_app(tmp_path, "r3_p12_preflight.db")
    with TestClient(app) as client:
        headers_a, _ = _register_owner(client, provider, "9876524400", "Preflight Shop")
        ramesh = client.post(
            "/api/r3/customers",
            headers=headers_a,
            json={"name": "Ramesh", "phone": "9876500020"},
        ).json()
        _commit_tx(client, headers_a, ramesh["id"], "CREDIT", "800", "Initial")

        non_mutation_questions = [
            ("Did Ramesh pay 500 rupees?", "en-IN"),
            ("Did Ramesh pay 500 rupees", "en-IN"),
            ("How much credit did I give Ramesh?", "en-IN"),
            ("How do I add 500 rupees credit?", "en-IN"),
            ("What happens if I record a payment?", "en-IN"),
            ("Show customers who owe more than 500 rupees.", "en-IN"),
            ("Kya Ramesh ne 500 rupaye diye", "hi-IN"),
            ("Ramesh ne 500 rupaye diye kya", "hi-IN"),
            ("Ramesh 500 rupayalu ichada", "te-IN"),
            ("Ramesh 500 rubai koduththara", "ta-IN"),
            ("Ramesh 500 rupayi kottara", "kn-IN"),
        ]
        for transcript, lang in non_mutation_questions:
            resp = client.post(
                "/api/r3/voice/parse",
                headers=headers_a,
                json={"transcript": transcript, "language": lang},
            )
            assert resp.status_code == 200, f"Failed on {transcript!r}: {resp.text}"
            body = resp.json()
            assert body["can_commit"] is False, f"Question produced can_commit=True: {transcript!r}"
            assert body["confirmation_token"] is None, f"Question produced token: {transcript!r}"

        # Explicit command still produces executable financial preview
        cmd = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Add 500 rupees credit to Ramesh", "language": "en-IN"},
        )
        assert cmd.status_code == 200
        cmd_body = cmd.json()
        assert cmd_body["can_commit"] is True
        assert cmd_body["confirmation_token"]
        assert cmd_body["parsed"]["intent"] == "CREDIT"
        assert cmd_body["parsed"]["amount_paise"] == 50000

        # Invalid calendar date / inverted range on customer-specific query -> CLARIFICATION_NEEDED, not 500
        bad_cust_date = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Show Ramesh transactions from 2026-02-30 to 2026-03-01", "language": "en-IN"},
        )
        assert bad_cust_date.status_code == 200
        assert bad_cust_date.json()["can_commit"] is False
        assert bad_cust_date.json()["query_result"]["query_intent"] == "CLARIFICATION_NEEDED"

        inv_cust_date = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Show Ramesh transactions from 2026-04-10 to 2026-04-01", "language": "en-IN"},
        )
        assert inv_cust_date.status_code == 200
        assert inv_cust_date.json()["can_commit"] is False
        assert inv_cust_date.json()["query_result"]["query_intent"] == "CLARIFICATION_NEEDED"

        huge_days = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Collections in the last 9999 days", "language": "en-IN"},
        )
        assert huge_days.status_code == 200
        assert huge_days.json()["can_commit"] is False


def test_p12_selected_customer_context_and_malformed_thresholds(tmp_path: Path) -> None:
    """Selected customer fallback only on omitted/contextual refs; reject malformed/negative thresholds."""
    app, provider, _ = _make_app(tmp_path, "r3_p12_sel_thresh.db")
    with TestClient(app) as client:
        headers_a, _ = _register_owner(client, provider, "9876525500", "Shop Alpha")
        headers_b, _ = _register_owner(client, provider, "9876525501", "Shop Beta")

        ramesh = client.post(
            "/api/r3/customers",
            headers=headers_a,
            json={"name": "Ramesh", "phone": "9876500030"},
        ).json()
        suresh = client.post(
            "/api/r3/customers",
            headers=headers_a,
            json={"name": "Suresh", "phone": "9876500031"},
        ).json()
        shop_b_cust = client.post(
            "/api/r3/customers",
            headers=headers_b,
            json={"name": "Vikram", "phone": "9876500032"},
        ).json()

        _commit_tx(client, headers_a, ramesh["id"], "CREDIT", "700", "Ramesh bill")
        _commit_tx(client, headers_a, suresh["id"], "CREDIT", "300", "Suresh bill")
        _commit_tx(client, headers_b, shop_b_cust["id"], "CREDIT", "999", "Beta bill")

        # 1. Selected Ramesh, enquiry explicitly naming unknown customer -> CLARIFICATION_NEEDED (never Ramesh!)
        unk = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={
                "transcript": "How much does Vikram owe?",
                "language": "en-IN",
                "selected_customer_id": ramesh["id"],
            },
        )
        assert unk.status_code == 200
        unk_body = unk.json()
        assert unk_body["can_commit"] is False
        assert unk_body["query_result"]["query_intent"] == "CLARIFICATION_NEEDED"
        assert unk_body["query_result"]["customer_ids"] == []

        # 2. Selected Ramesh, enquiry explicitly naming another existing customer -> Suresh's balance
        other = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={
                "transcript": "How much does Suresh owe?",
                "language": "en-IN",
                "selected_customer_id": ramesh["id"],
            },
        )
        assert other.status_code == 200
        other_body = other.json()
        assert other_body["can_commit"] is False
        assert other_body["query_result"]["query_intent"] == "CUSTOMER_BALANCE"
        assert other_body["query_result"]["customer_ids"] == [suresh["id"]]
        assert other_body["query_result"]["amount_paise"] == 30000

        # 3. Selected Ramesh, valid enquiry omitting customer name -> uses Ramesh
        omitted = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={
                "transcript": "What is the balance?",
                "language": "en-IN",
                "selected_customer_id": ramesh["id"],
            },
        )
        assert omitted.status_code == 200
        om_body = omitted.json()
        assert om_body["can_commit"] is False
        assert om_body["query_result"]["query_intent"] == "CUSTOMER_BALANCE"
        assert om_body["query_result"]["customer_ids"] == [ramesh["id"]]
        assert om_body["query_result"]["amount_paise"] == 70000

        # 4. Invalid or cross-shop selected_customer_id -> CLARIFICATION_NEEDED, never leaks Shop B
        for bad_id in (999999, shop_b_cust["id"]):
            bad_sel = client.post(
                "/api/r3/voice/parse",
                headers=headers_a,
                json={
                    "transcript": "Show passbook",
                    "language": "en-IN",
                    "selected_customer_id": bad_id,
                },
            )
            assert bad_sel.status_code == 200
            bad_body = bad_sel.json()
            assert bad_body["can_commit"] is False
            assert bad_body["query_result"]["query_intent"] == "CLARIFICATION_NEEDED"
            assert bad_body["query_result"]["customer_ids"] == []

        # 5. Malformed fractional & negative monetary thresholds -> CLARIFICATION_NEEDED
        for bad_thresh in (
            "Show customers who owe more than -500 rupees",
            "Show customers who owe more than 500.123 rupees",
            "Show customers who owe between 100.1.2 and 500 rupees",
        ):
            t_resp = client.post(
                "/api/r3/voice/parse",
                headers=headers_a,
                json={"transcript": bad_thresh, "language": "en-IN"},
            )
            assert t_resp.status_code == 200
            t_body = t_resp.json()
            assert t_body["can_commit"] is False
            assert t_body["query_result"]["query_intent"] == "CLARIFICATION_NEEDED"
