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


def test_p18_7_query_duplicate_candidate_selection_and_overflow_guards(tmp_path: Path) -> None:
    """Ambiguous balance & history queries require valid disambiguation_token and fail closed on invalid/stale/archived/foreign/switched contexts."""
    from backend.models import MAX_SAFE_JS_INTEGER

    app, provider, _ = _make_app(tmp_path, "r3_p18_7_disambig.db")
    with TestClient(app) as client:
        headers_a, shop_a_id = _register_owner(client, provider, "9876525600", "Shop Query A")
        headers_other, shop_b_id = _register_owner(client, provider, "9876525601", "Foreign Shop C")
        # Invite Account A as employee of Shop C so we can test A -> B -> A shop switching
        inv = client.post(
            "/api/r3/team/invitations",
            headers=headers_other,
            json={"employee_name": "Owner A", "phone": "9876525600", "intended_role": "EMPLOYEE"},
        )
        assert inv.status_code == 201
        acc = client.post(
            f"/api/r3/invitations/{inv.json()['id']}/accept",
            headers={"Authorization": headers_a["Authorization"]},
        )
        assert acc.status_code == 200

        v1 = client.post(
            "/api/r3/customers",
            headers=headers_a,
            json={"name": "Vijay", "phone": "9876511001"},
        ).json()
        v2 = client.post(
            "/api/r3/customers",
            headers=headers_a,
            json={"name": "Vijay", "phone": "9876511002"},
        ).json()
        v_foreign = client.post(
            "/api/r3/customers",
            headers=headers_other,
            json={"name": "Vijay", "phone": "9876511003"},
        ).json()

        _commit_tx(client, headers_a, v1["id"], "CREDIT", "350", "Vijay1 Rice")
        _commit_tx(client, headers_a, v2["id"], "CREDIT", "820", "Vijay2 Oil")
        _commit_tx(client, headers_other, v_foreign["id"], "CREDIT", "999", "Foreign")

        # 1. Duplicate balance query without token -> CLARIFICATION_NEEDED + disambiguation_token + candidates
        q_bal = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "How much does Vijay owe?", "language": "en-IN"},
        )
        assert q_bal.status_code == 200
        q_bal_b = q_bal.json()
        assert q_bal_b["can_commit"] is False
        assert q_bal_b["disambiguation_token"]
        assert {c["id"] for c in q_bal_b["parsed"]["candidate_customers"]} == {v1["id"], v2["id"]}
        for cand_item in q_bal_b["parsed"]["candidate_customers"]:
            assert "9876511001" not in cand_item["phone"]
            assert "9876511002" not in cand_item["phone"]
            assert cand_item["phone"].endswith(("1001", "1002"))
        assert q_bal_b["query_result"]["query_intent"] == "CLARIFICATION_NEEDED"
        tok_bal = q_bal_b["disambiguation_token"]

        # 2. Passive selected_customer_id WITHOUT disambiguation_token must NOT resolve duplicate query
        q_passive = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={
                "transcript": "How much does Vijay owe?",
                "language": "en-IN",
                "selected_customer_id": v1["id"],
            },
        ).json()
        assert q_passive["query_result"]["query_intent"] == "CLARIFICATION_NEEDED"
        assert q_passive["query_result"]["customer_ids"] == []

        # 3. Valid disambiguation_token + v1 / v2 resolves exact balance
        res_v1 = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={
                "transcript": "How much does Vijay owe?",
                "language": "en-IN",
                "selected_customer_id": v1["id"],
                "disambiguation_token": tok_bal,
            },
        ).json()
        assert res_v1["query_result"]["query_intent"] == "CUSTOMER_BALANCE"
        assert res_v1["query_result"]["customer_ids"] == [v1["id"]]
        assert res_v1["query_result"]["amount_paise"] == 35000

        res_v2 = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={
                "transcript": "How much does Vijay owe?",
                "language": "en-IN",
                "selected_customer_id": v2["id"],
                "disambiguation_token": tok_bal,
            },
        ).json()
        assert res_v2["query_result"]["query_intent"] == "CUSTOMER_BALANCE"
        assert res_v2["query_result"]["customer_ids"] == [v2["id"]]
        assert res_v2["query_result"]["amount_paise"] == 82000

        # 4. Duplicate transaction history query -> disambiguation -> valid candidate selection
        q_hist = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Show Vijay transactions", "language": "en-IN"},
        ).json()
        assert q_hist["disambiguation_token"]
        tok_hist = q_hist["disambiguation_token"]

        res_hist = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={
                "transcript": "Show Vijay transactions",
                "language": "en-IN",
                "selected_customer_id": v1["id"],
                "disambiguation_token": tok_hist,
            },
        ).json()
        assert res_hist["query_result"]["query_intent"] == "CUSTOMER_HISTORY"
        assert res_hist["query_result"]["customer_ids"] == [v1["id"]]
        assert len(res_hist["query_result"]["transactions"]) == 1
        assert res_hist["query_result"]["transactions"][0]["amount_paise"] == 35000

        # 5. Tampered / invalid / foreign candidate token -> fail closed, never leaks records
        for bad_tok, bad_cid in (
            (tok_bal[:-2] + "xx", v1["id"]),
            ("invalid.token.value", v1["id"]),
            (tok_bal, v_foreign["id"]),
        ):
            bad_q = client.post(
                "/api/r3/voice/parse",
                headers=headers_a,
                json={
                    "transcript": "How much does Vijay owe?",
                    "language": "en-IN",
                    "selected_customer_id": bad_cid,
                    "disambiguation_token": bad_tok,
                },
            ).json()
            assert bad_q["can_commit"] is False
            assert bad_q["query_result"]["query_intent"] == "CLARIFICATION_NEEDED"
            assert bad_q["query_result"]["customer_ids"] == []
            assert bad_q["query_result"]["transactions"] == []

        # 6. Archived candidate fails closed
        arch_resp = client.post(f"/api/r3/customers/{v1['id']}/archive", headers=headers_a)
        assert arch_resp.status_code == 200
        arch_q = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={
                "transcript": "How much does Vijay owe?",
                "language": "en-IN",
                "selected_customer_id": v1["id"],
                "disambiguation_token": tok_bal,
            },
        ).json()
        assert arch_q["query_result"]["query_intent"] == "CLARIFICATION_NEEDED"
        assert arch_q["query_result"]["customer_ids"] == []

        # 7. A -> B -> A shop switch invalidates token via shop_context_version
        sw_b = client.post(
            "/api/auth/select-shop",
            headers={"Authorization": headers_a["Authorization"]},
            json={"shop_id": shop_b_id},
        )
        assert sw_b.status_code == 200
        sw_a = client.post(
            "/api/auth/select-shop",
            headers={"Authorization": headers_a["Authorization"]},
            json={"shop_id": shop_a_id},
        )
        assert sw_a.status_code == 200
        headers_a_new = {
            "Authorization": headers_a["Authorization"],
            "X-Shop-Id": str(shop_a_id),
            "X-Shop-Context-Version": str(sw_a.json()["shop_context_version"]),
        }
        stale_q = client.post(
            "/api/r3/voice/parse",
            headers=headers_a_new,
            json={
                "transcript": "How much does Vijay owe?",
                "language": "en-IN",
                "selected_customer_id": v2["id"],
                "disambiguation_token": tok_bal,
            },
        ).json()
        assert stale_q["query_result"]["query_intent"] == "CLARIFICATION_NEEDED"
        assert stale_q["query_result"]["customer_ids"] == []
        assert MAX_SAFE_JS_INTEGER == 9007199254740991


def test_p18_5_6_7_five_language_balance_and_selected_language_routing(tmp_path: Path) -> None:
    """V10/V14 romanized + 5-language native-script balance enquiries and selected-language output routing."""
    app, provider, _ = _make_app(tmp_path, "r3_p18_lang_routing.db")
    with TestClient(app) as client:
        headers, _ = _register_owner(client, provider, "9876525700", "Lang Shop")
        suresh = client.post(
            "/api/r3/customers",
            headers=headers,
            json={"name": "Suresh", "phone": "9876512001"},
        ).json()
        _commit_tx(client, headers, suresh["id"], "CREDIT", "400", "Initial credit")

        cases = [
            ("Suresh ka baaki kitna hai", "hi-IN", "\u0900", "\u097f"),
            ("Suresh ka balance kitna hai?", "hi-IN", "\u0900", "\u097f"),
            ("सुरेश का बकाया कितना है?", "hi-IN", "\u0900", "\u097f"),
            ("Suresh baki entha", "te-IN", "\u0c00", "\u0c7f"),
            ("Suresh ki entha baki undi?", "te-IN", "\u0c00", "\u0c7f"),
            ("సురేష్ బాకీ ఎంత?", "te-IN", "\u0c00", "\u0c7f"),
            ("சுரேஷ் பாக்கி எவ்வளவு?", "ta-IN", "\u0b80", "\u0bff"),
            ("ಸುರೇಶ್ ಬಾಕಿ ಎಷ್ಟು?", "kn-IN", "\u0c80", "\u0cff"),
            ("How much does Suresh owe me?", "en-IN", "A", "z"),
            # English input while regional language is selected -> must reply in selected language
            ("How much does Suresh owe me?", "hi-IN", "\u0900", "\u097f"),
            ("How much does Suresh owe me?", "te-IN", "\u0c00", "\u0c7f"),
            ("How much does Suresh owe me?", "ta-IN", "\u0b80", "\u0bff"),
            ("How much does Suresh owe me?", "kn-IN", "\u0c80", "\u0cff"),
        ]
        for transcript, lang, u_lo, u_hi in cases:
            r = client.post(
                "/api/r3/voice/parse",
                headers=headers,
                json={"transcript": transcript, "language": lang},
            )
            assert r.status_code == 200, transcript
            body = r.json()
            assert body["can_commit"] is False, transcript
            assert body["confirmation_token"] is None, transcript
            assert body["query_result"]["query_intent"] == "CUSTOMER_BALANCE", transcript
            assert body["query_result"]["customer_ids"] == [suresh["id"]], transcript
            assert body["query_result"]["amount_paise"] == 40000, transcript
            assert any(u_lo <= ch <= u_hi for ch in body["spoken_reply"]), (lang, body["spoken_reply"])

        # English mutation command while regional language is selected -> localized confirmation prompt
        for lang, u_lo, u_hi in (
            ("hi-IN", "\u0900", "\u097f"),
            ("te-IN", "\u0c00", "\u0c7f"),
            ("ta-IN", "\u0b80", "\u0bff"),
            ("kn-IN", "\u0c80", "\u0cff"),
        ):
            m = client.post(
                "/api/r3/voice/parse",
                headers=headers,
                json={"transcript": "Add 100 rupees credit to Suresh", "language": lang},
            )
            assert m.status_code == 200, lang
            mb = m.json()
            assert mb["can_commit"] is True, lang
            assert any(u_lo <= ch <= u_hi for ch in mb["spoken_reply"]), (lang, mb["spoken_reply"])

        # Unknown Indic name must not match unrelated customer
        unk_hi = client.post(
            "/api/r3/voice/parse",
            headers=headers,
            json={"transcript": "विक्रम का बकाया कितना है?", "language": "hi-IN"},
        ).json()
        assert unk_hi["can_commit"] is False
        assert unk_hi["query_result"]["query_intent"] in ("CLARIFICATION_NEEDED", "UNSUPPORTED_QUERY")
        assert unk_hi["query_result"]["customer_ids"] == []

        # Native-script stored customer name matches directly
        nat = client.post(
            "/api/r3/customers",
            headers=headers,
            json={"name": "महेश", "phone": "9876512009"},
        ).json()
        _commit_tx(client, headers, nat["id"], "CREDIT", "250", "Native")
        nat_q = client.post(
            "/api/r3/voice/parse",
            headers=headers,
            json={"transcript": "महेश का बकाया कितना है?", "language": "hi-IN"},
        ).json()
        assert nat_q["query_result"]["query_intent"] == "CUSTOMER_BALANCE"
        assert nat_q["query_result"]["customer_ids"] == [nat["id"]]
        assert nat_q["query_result"]["amount_paise"] == 25000
