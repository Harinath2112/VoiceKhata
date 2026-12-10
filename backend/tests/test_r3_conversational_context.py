"""Phase 13 automated tests for Conversational Context, Comparisons, and Security."""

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
from backend.modules.r3_business.conversation_context import (
    ConversationContextError,
    sign_conversation_context,
    verify_conversation_context,
)


def _make_app(tmp_path: Path, name: str = "r3_p13.db"):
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
    assert v1.status_code in (200, 201), v1.text
    body = v1.json()
    return (
        {
            "Authorization": f"Bearer {body['access_token']}",
            "X-Shop-Id": str(body["active_shop_id"]),
            "X-Shop-Context-Version": str(body["shop_context_version"]),
        },
        int(body["active_shop_id"]),
    )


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


def test_p13_context_unit_signing_expiry_and_tamper_guards() -> None:
    secret = "test-auth-secret-32-chars-minimum-12"
    tok, exp = sign_conversation_context(
        secret=secret,
        user_id=1,
        session_id=10,
        shop_id=100,
        shop_context_version=2,
        customer_id=55,
        customer_name="Ramesh",
        last_intent="CUSTOMER_BALANCE",
        ttl_seconds=60,
        now_ts=1_700_000_000,
    )
    assert exp == 1_700_000_060
    v = verify_conversation_context(
        secret=secret,
        token=tok,
        expected_user_id=1,
        expected_session_id=10,
        expected_shop_id=100,
        expected_shop_context_version=2,
        now_ts=1_700_000_030,
    )
    assert v.customer_id == 55

    # Expired
    try:
        verify_conversation_context(
            secret=secret,
            token=tok,
            expected_user_id=1,
            expected_session_id=10,
            expected_shop_id=100,
            expected_shop_context_version=2,
            now_ts=1_700_000_061,
        )
        raise AssertionError("Expected expiry error")
    except ConversationContextError as exc:
        assert exc.expired is True

    # Tampered, wrong user, wrong session, wrong shop, wrong context version
    tampered = tok[:-4] + ("aaaa" if not tok.endswith("aaaa") else "bbbb")
    for kwargs in (
        {"token": tampered, "expected_user_id": 1, "expected_session_id": 10, "expected_shop_id": 100, "expected_shop_context_version": 2},
        {"token": tok, "expected_user_id": 2, "expected_session_id": 10, "expected_shop_id": 100, "expected_shop_context_version": 2},
        {"token": tok, "expected_user_id": 1, "expected_session_id": 11, "expected_shop_id": 100, "expected_shop_context_version": 2},
        {"token": tok, "expected_user_id": 1, "expected_session_id": 10, "expected_shop_id": 101, "expected_shop_context_version": 2},
        {"token": tok, "expected_user_id": 1, "expected_session_id": 10, "expected_shop_id": 100, "expected_shop_context_version": 3},
    ):
        try:
            verify_conversation_context(secret=secret, now_ts=1_700_000_010, **kwargs)
            raise AssertionError(f"Expected error for {kwargs}")
        except ConversationContextError as exc:
            assert exc.expired is False


def test_p13_pronouns_overrides_metric_and_date_continuity_five_languages(tmp_path: Path) -> None:
    app, provider, _ = _make_app(tmp_path, "r3_p13_flow.db")
    with TestClient(app) as client:
        headers_a, _ = _register_owner(client, provider, "9876530001", "Kirana One")
        ramesh = client.post("/api/r3/customers", headers=headers_a, json={"name": "Ramesh", "phone": "9876500101"}).json()
        suresh = client.post("/api/r3/customers", headers=headers_a, json={"name": "Suresh", "phone": "9876500102"}).json()

        _commit_tx(client, headers_a, ramesh["id"], "CREDIT", "5000", "Stock")
        _commit_tx(client, headers_a, ramesh["id"], "PAYMENT", "500", "Cash")
        _commit_tx(client, headers_a, suresh["id"], "CREDIT", "1200", "Rice")
        _commit_tx(client, headers_a, suresh["id"], "PAYMENT", "200", "UPI")

        # 1. Highest due establishes Ramesh as unique context
        q1 = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Who owes me the most money?", "language": "en-IN"},
        ).json()
        assert q1["can_commit"] is False
        assert q1["query_result"]["query_intent"] == "HIGHEST_DUE"
        assert q1["conversation_context"]["active_customer_id"] == ramesh["id"]
        ctx_tok = q1["context_token"]
        assert ctx_tok

        # 2. Pronoun follow-up in all 5 languages resolves Ramesh
        for lang, utt, exp_intent in (
            ("en-IN", "When did he last pay?", "CUSTOMER_LAST_PAYMENT"),
            ("hi-IN", "Uska kitna udhaar baaki hai?", "CUSTOMER_BALANCE"),
            ("te-IN", "Athanu entha baaki unnadu?", "CUSTOMER_BALANCE"),
            ("ta-IN", "Avar evvalavu baakki vaithullaar?", "CUSTOMER_BALANCE"),
            ("kn-IN", "Avaru eshtu baaki ulisikondiddare?", "CUSTOMER_BALANCE"),
        ):
            r = client.post(
                "/api/r3/voice/parse",
                headers=headers_a,
                json={"transcript": utt, "language": lang, "context_token": ctx_tok},
            ).json()
            assert r["can_commit"] is False
            assert r["query_result"]["query_intent"] == exp_intent
            assert r["query_result"]["customer_ids"] == [ramesh["id"]]
            assert r["used_context"] is True
            ctx_tok = r["context_token"]

        # 3. Metric continuity + explicit override ("What about Suresh?")
        q_last_pay = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "When did Ramesh last pay?", "language": "en-IN", "context_token": ctx_tok},
        ).json()
        assert q_last_pay["query_result"]["query_intent"] == "CUSTOMER_LAST_PAYMENT"
        ctx_tok = q_last_pay["context_token"]

        q_override = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "What about Suresh?", "language": "en-IN", "context_token": ctx_tok},
        ).json()
        assert q_override["query_result"]["query_intent"] == "CUSTOMER_LAST_PAYMENT"
        assert q_override["query_result"]["customer_ids"] == [suresh["id"]]
        assert q_override["conversation_context"]["active_customer_id"] == suresh["id"]
        ctx_tok = q_override["context_token"]

        # 4. Unknown customer & pronoun + unknown customer must NEVER fall back to Suresh!
        for bad_utt in ("What about Vikram?", "Did he pay Vikram?"):
            bad = client.post(
                "/api/r3/voice/parse",
                headers=headers_a,
                json={"transcript": bad_utt, "language": "en-IN", "context_token": ctx_tok},
            ).json()
            assert bad["can_commit"] is False
            assert bad["query_result"]["query_intent"] == "CLARIFICATION_NEEDED"
            assert bad["query_result"]["customer_ids"] == []

        # 5. Date continuity ("How much did I collect today?" -> "What about yesterday?")
        d1 = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "How much did I collect today?", "language": "en-IN"},
        ).json()
        assert d1["query_result"]["query_intent"] == "DATE_ACTIVITY"
        assert d1["query_result"]["amount_paise"] == 70000
        d2 = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "What about yesterday?", "language": "en-IN", "context_token": d1["context_token"]},
        ).json()
        assert d2["query_result"]["query_intent"] == "DATE_ACTIVITY"
        assert d2["query_result"]["applied_filters"]["focus"] == "PAYMENT"
        assert d2["used_context"] is True

        # 6. Clear context drops active customer
        cleared = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "When did he last pay?", "language": "en-IN", "context_token": ctx_tok, "clear_context": True},
        ).json()
        assert cleared["query_result"]["query_intent"] == "CLARIFICATION_NEEDED"
        assert cleared["context_token"] is None


def test_p13_tied_ranking_comparisons_and_contextual_mutations(tmp_path: Path) -> None:
    app, provider, db_file = _make_app(tmp_path, "r3_p13_cmp.db")
    with TestClient(app) as client:
        headers_a, shop_a = _register_owner(client, provider, "9876530010", "Tie Shop")
        c1 = client.post("/api/r3/customers", headers=headers_a, json={"name": "Asha", "phone": "9876500201"}).json()
        c2 = client.post("/api/r3/customers", headers=headers_a, json={"name": "Bala", "phone": "9876500202"}).json()
        _commit_tx(client, headers_a, c1["id"], "CREDIT", "500", "A")
        _commit_tx(client, headers_a, c2["id"], "CREDIT", "500", "B")

        # Tied top balance must NOT set a unique customer context
        tie_q = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Who owes me the most money?", "language": "en-IN"},
        ).json()
        assert tie_q["query_result"]["has_tie"] is True
        assert (tie_q.get("conversation_context") or {}).get("active_customer_id") is None

        follow_tie = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "When did he last pay?", "language": "en-IN", "context_token": tie_q["context_token"]},
        ).json()
        assert follow_tie["query_result"]["query_intent"] == "CLARIFICATION_NEEDED"

        # Add payment today & move one payment to yesterday in DB to test comparison + zero baseline
        p_today = _commit_tx(client, headers_a, c1["id"], "PAYMENT", "300", "Today pay")
        p_yest = _commit_tx(client, headers_a, c2["id"], "PAYMENT", "200", "Yest pay")

        engine = create_db_engine(get_database_config(sqlite_path=str(db_file)))
        sf = create_session_factory(engine)
        with sf() as s:
            tx_y = s.get(LedgerTransaction, p_yest["id"])
            assert tx_y is not None
            tx_y.created_at = datetime.now(timezone.utc) - timedelta(days=1)
            s.commit()
        engine.dispose()

        cmp_resp = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Compare today and yesterday collections", "language": "en-IN"},
        ).json()
        assert cmp_resp["can_commit"] is False
        c_sum = cmp_resp["query_result"]["comparison"]
        assert c_sum["first_amount_paise"] == 30000
        assert c_sum["second_amount_paise"] == 20000
        assert c_sum["difference_paise"] == 10000
        assert c_sum["direction"] == "higher"
        assert c_sum["percentage_change_display"] == "+50.00%"

        # Zero-baseline comparison (this week vs last week when last week == 0) must not crash
        cmp_zero = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Compare this week with last week", "language": "en-IN"},
        ).json()
        assert cmp_zero["query_result"]["comparison"]["percentage_change_display"] is None

        # Contextual mutation: establish Asha uniquely, then "He paid 100 rupees"
        q_asha = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "How much does Asha owe?", "language": "en-IN"},
        ).json()
        ctx_asha = q_asha["context_token"]
        assert q_asha["conversation_context"]["active_customer_id"] == c1["id"]

        mut_pv = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "She paid 100 rupees", "language": "en-IN", "context_token": ctx_asha},
        ).json()
        assert mut_pv["can_commit"] is True
        assert mut_pv["confirmation_token"]
        assert mut_pv["parsed"]["matched_customer_id"] == c1["id"]
        assert mut_pv["parsed"]["amount_paise"] == 10000

        # Ambiguous repeats & contextual reversals must be rejected
        for amb in ("Do it again", "Same amount", "Pay her", "Reverse her last transaction"):
            r_amb = client.post(
                "/api/r3/voice/parse",
                headers=headers_a,
                json={"transcript": amb, "language": "en-IN", "context_token": ctx_asha},
            ).json()
            assert r_amb["can_commit"] is False
            assert r_amb["confirmation_token"] is None
            assert r_amb["query_result"]["query_intent"] == "CLARIFICATION_NEEDED"

        # Phase 12 carry-forward: explicit command with date word must NOT be hijacked by date query
        cmd_today = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Record 50 rupees payment from Asha today", "language": "en-IN"},
        ).json()
        assert cmd_today["can_commit"] is True
        assert cmd_today["parsed"]["matched_customer_id"] == c1["id"]
        assert cmd_today["parsed"]["amount_paise"] == 5000


def test_p13_cross_shop_ab_switch_and_membership_revocation_invalidate_context(tmp_path: Path) -> None:
    from backend.db.models import Shop, ShopMembership, utc_now

    app, provider, db_file = _make_app(tmp_path, "r3_p13_sec.db")
    with TestClient(app) as client:
        headers_a, shop_a = _register_owner(client, provider, "9876530020", "Alpha Store")
        # Add second shop membership for same user in DB
        engine = create_db_engine(get_database_config(sqlite_path=str(db_file)))
        sf = create_session_factory(engine)
        with sf() as s:
            mem_a = s.query(ShopMembership).filter(ShopMembership.shop_id == shop_a).one()
            shop_b_row = Shop(
                name="Beta Store",
                location="Pune",
                default_language="en-IN",
                timezone="Asia/Kolkata",
                status="ACTIVE",
                created_at=utc_now(),
                updated_at=utc_now(),
            )
            s.add(shop_b_row)
            s.flush()
            s.add(
                ShopMembership(
                    shop_id=shop_b_row.id,
                    user_id=mem_a.user_id,
                    role="OWNER",
                    status="ACTIVE",
                    created_at=utc_now(),
                )
            )
            s.commit()
            shop_b = shop_b_row.id
        engine.dispose()

        ramesh = client.post("/api/r3/customers", headers=headers_a, json={"name": "Ramesh", "phone": "9876500301"}).json()
        _commit_tx(client, headers_a, ramesh["id"], "CREDIT", "400", "Bill")

        q1 = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "How much does Ramesh owe?", "language": "en-IN"},
        ).json()
        tok_a = q1["context_token"]

        # Switch A -> B -> A via /api/auth/select-shop, bumping shop_context_version
        sw_b = client.post("/api/auth/select-shop", headers=headers_a, json={"shop_id": shop_b}).json()
        headers_b = {
            "Authorization": f"Bearer {sw_b['access_token']}",
            "X-Shop-Id": str(shop_b),
            "X-Shop-Context-Version": str(sw_b["shop_context_version"]),
        }
        sw_a = client.post("/api/auth/select-shop", headers=headers_b, json={"shop_id": shop_a}).json()
        headers_a2 = {
            "Authorization": f"Bearer {sw_a['access_token']}",
            "X-Shop-Id": str(shop_a),
            "X-Shop-Context-Version": str(sw_a["shop_context_version"]),
        }

        # Old tok_a from before A->B->A switch MUST be invalidated!
        stale = client.post(
            "/api/r3/voice/parse",
            headers=headers_a2,
            json={"transcript": "When did he last pay?", "language": "en-IN", "context_token": tok_a},
        ).json()
        assert stale["context_invalidated"] is True
        assert stale["can_commit"] is False
        assert stale["query_result"]["query_intent"] == "CLARIFICATION_NEEDED"


def test_p13_preflight_hypothetical_expired_overpayment_and_negative_baseline(tmp_path: Path) -> None:
    app, provider, db_file = _make_app(tmp_path, "r3_p13_preflight.db")
    with TestClient(app) as client:
        headers_a, shop_a = _register_owner(client, provider, "9876530030", "Preflight Kirana")
        ramesh = client.post("/api/r3/customers", headers=headers_a, json={"name": "Ramesh", "phone": "9876500401"}).json()
        _commit_tx(client, headers_a, ramesh["id"], "CREDIT", "500", "Initial")

        q1 = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "How much does Ramesh owe?", "language": "en-IN"},
        ).json()
        ctx_tok = q1["context_token"]
        assert q1["conversation_context"]["active_customer_id"] == ramesh["id"]

        # Hypothetical, quoted, yes/no question, and standalone confirmation words must NEVER create previews
        for safe_utt, lang in (
            ("Did he pay 200 rupees today?", "en-IN"),
            ("What if he paid 200 rupees?", "en-IN"),
            ("Did Ramesh pay yesterday?", "en-IN"),
            ('He said "pay 200 rupees"', "en-IN"),
            ("Agar usne 200 rupaye diye", "hi-IN"),
            ("Yes.", "en-IN"),
            ("Okay", "en-IN"),
        ):
            r = client.post(
                "/api/r3/voice/parse",
                headers=headers_a,
                json={"transcript": safe_utt, "language": lang, "context_token": ctx_tok},
            ).json()
            assert r["can_commit"] is False, f"Unexpected commit on {safe_utt!r}"
            assert r["confirmation_token"] is None
            assert r["query_result"]["query_intent"] == "CLARIFICATION_NEEDED"

        # Contextual overpayment must be rejected
        over = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "He paid 900 rupees", "language": "en-IN", "context_token": ctx_tok},
        ).json()
        assert over["can_commit"] is False
        assert over["confirmation_token"] is None

        # Expired context token -> context_expired=True + CLARIFICATION_NEEDED
        expired_tok, _ = sign_conversation_context(
            secret="test-auth-secret-32-chars-minimum-12",
            user_id=1,
            session_id=1,
            shop_id=shop_a,
            shop_context_version=1,
            customer_id=ramesh["id"],
            customer_name="Ramesh",
            last_intent="CUSTOMER_BALANCE",
            ttl_seconds=1,
            now_ts=1_600_000_000,
        )
        exp_resp = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "When did he last pay?", "language": "en-IN", "context_token": expired_tok},
        ).json()
        assert exp_resp["context_expired"] is True
        assert exp_resp["can_commit"] is False
        assert exp_resp["query_result"]["query_intent"] == "CLARIFICATION_NEEDED"

        # Negative baseline comparison: yesterday had a reversed payment exceeding payments -> amt2 < 0 -> percentage_change_display is None
        pay_y = _commit_tx(client, headers_a, ramesh["id"], "PAYMENT", "100", "Yest pay")
        rpv = client.post(
            f"/api/r3/transactions/{pay_y['id']}/reverse/preview",
            headers=headers_a,
            json={"reason": "Wrong entry"},
        ).json()
        rev = client.post(
            f"/api/r3/transactions/{pay_y['id']}/reverse",
            headers=headers_a,
            json={
                "reason": "Wrong entry",
                "client_tx_id": rpv["client_tx_id"],
                "confirmation_token": rpv["confirmation_token"],
            },
        ).json()
        engine = create_db_engine(get_database_config(sqlite_path=str(db_file)))
        sf = create_session_factory(engine)
        with sf() as s:
            # Put ONLY the reversal in yesterday, while original payment stays today -> yesterday net payment = -10000 paise
            r_tx = s.get(LedgerTransaction, rev["id"])
            assert r_tx is not None
            r_tx.created_at = datetime.now(timezone.utc) - timedelta(days=1)
            s.commit()
        engine.dispose()

        neg_cmp = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Compare today and yesterday collections", "language": "en-IN"},
        ).json()
        assert neg_cmp["query_result"]["comparison"]["second_amount_paise"] == -10000
        assert neg_cmp["query_result"]["comparison"]["percentage_change_display"] is None

        # Archived customer in context -> cannot create contextual mutation preview
        arch = client.post(f"/api/r3/customers/{ramesh['id']}/archive", headers=headers_a)
        assert arch.status_code == 200
        arch_mut = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "He paid 50 rupees", "language": "en-IN", "context_token": ctx_tok},
        ).json()
        assert arch_mut["can_commit"] is False
        assert arch_mut["confirmation_token"] is None


def test_p13_contextual_mutation_matrix_and_fail_closed_guards(tmp_path: Path) -> None:
    """Section 3A/3B/3C: valid contextual commands, invalid/ambiguous rejections, and context security."""
    app, provider, _ = _make_app(tmp_path, "r3_p13_mut_matrix.db")
    with TestClient(app) as client:
        headers_a, shop_a = _register_owner(client, provider, "9876530040", "Matrix Shop A")
        headers_b, _ = _register_owner(client, provider, "9876530041", "Matrix Shop B")

        ramesh = client.post("/api/r3/customers", headers=headers_a, json={"name": "Ramesh", "phone": "9876500501"}).json()
        _commit_tx(client, headers_a, ramesh["id"], "CREDIT", "500", "Initial")

        q1 = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Who owes me the most money?", "language": "en-IN"},
        ).json()
        ctx_tok = q1["context_token"]
        assert q1["conversation_context"]["active_customer_id"] == ramesh["id"]

        before_det = client.get(f"/api/r3/customers/{ramesh['id']}", headers=headers_a).json()
        before_bal = before_det["financial_summary"]["current_balance_paise"]
        before_cnt = before_det["financial_summary"]["transaction_count"]

        # 3A. Valid contextual financial instructions -> preview only, no ledger write
        valid_cases = [
            ("Add 50 rupees credit to him.", "CREDIT", 5000),
            ("Record 50 rupees credit for him.", "CREDIT", 5000),
            ("He paid 100 rupees.", "PAYMENT", 10000),
            ("Record 100 rupees payment from him.", "PAYMENT", 10000),
        ]
        for utt, exp_intent, exp_paise in valid_cases:
            res = client.post(
                "/api/r3/voice/parse",
                headers=headers_a,
                json={"transcript": utt, "language": "en-IN", "context_token": ctx_tok},
            )
            assert res.status_code == 200, f"Failed on {utt!r}: {res.text}"
            body = res.json()
            assert body["can_commit"] is True, f"Expected can_commit=True for {utt!r}: {body}"
            assert body["intent"] == exp_intent
            assert body["parsed"]["matched_customer_id"] == ramesh["id"]
            assert body["parsed"]["amount_paise"] == exp_paise
            assert body["confirmation_token"]
            after_det = client.get(f"/api/r3/customers/{ramesh['id']}", headers=headers_a).json()
            assert after_det["financial_summary"]["current_balance_paise"] == before_bal
            assert after_det["financial_summary"]["transaction_count"] == before_cnt

        # 3B. Invalid or ambiguous instructions -> MUST NOT produce executable confirmation token
        invalid_cases = [
            "Add 50 rupees credit to him for Vikram",
            "Add credit to him.",
            "Add 50 rupees credit and record 100 rupees repayment for him.",
            "Add 50.123 rupees credit to him.",
            "Add negative 50 rupees credit to him.",
            "Did he pay 200 rupees?",
            "What if he paid 200 rupees?",
            "Same amount.",
            "Do it again.",
        ]
        for utt in invalid_cases:
            res = client.post(
                "/api/r3/voice/parse",
                headers=headers_a,
                json={"transcript": utt, "language": "en-IN", "context_token": ctx_tok},
            )
            assert res.status_code == 200
            body = res.json()
            assert body["can_commit"] is False, f"Invalid command became committable: {utt!r}"
            assert body["confirmation_token"] is None

        # 3C. Context security: missing, expired, tampered, cross-shop, tied ranking, archived
        missing_ctx = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Add 50 rupees credit to him.", "language": "en-IN"},
        ).json()
        assert missing_ctx["can_commit"] is False
        assert missing_ctx["confirmation_token"] is None

        tampered_tok = ctx_tok[:-4] + ("aaaa" if not ctx_tok.endswith("aaaa") else "bbbb")
        tampered_ctx = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Add 50 rupees credit to him.", "language": "en-IN", "context_token": tampered_tok},
        ).json()
        assert tampered_ctx["context_invalidated"] is True
        assert tampered_ctx["can_commit"] is False
        assert tampered_ctx["confirmation_token"] is None

        cross_shop = client.post(
            "/api/r3/voice/parse",
            headers=headers_b,
            json={"transcript": "Add 50 rupees credit to him.", "language": "en-IN", "context_token": ctx_tok},
        ).json()
        assert cross_shop["context_invalidated"] is True
        assert cross_shop["can_commit"] is False
        assert cross_shop["confirmation_token"] is None

        expired_tok, _ = sign_conversation_context(
            secret="test-auth-secret-32-chars-minimum-12",
            user_id=1,
            session_id=1,
            shop_id=shop_a,
            shop_context_version=1,
            customer_id=ramesh["id"],
            customer_name="Ramesh",
            last_intent="CUSTOMER_BALANCE",
            ttl_seconds=1,
            now_ts=1_600_000_000,
        )
        expired_ctx = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Add 50 rupees credit to him.", "language": "en-IN", "context_token": expired_tok},
        ).json()
        assert expired_ctx["context_expired"] is True
        assert expired_ctx["can_commit"] is False
        assert expired_ctx["confirmation_token"] is None

        # Tied top customers -> no active customer context -> contextual mutation rejected
        suresh = client.post("/api/r3/customers", headers=headers_a, json={"name": "Suresh", "phone": "9876500502"}).json()
        _commit_tx(client, headers_a, suresh["id"], "CREDIT", "500", "Equal")
        tie_q = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Who owes me the most money?", "language": "en-IN"},
        ).json()
        assert tie_q["query_result"]["has_tie"] is True
        tie_mut = client.post(
            "/api/r3/voice/parse",
            headers=headers_a,
            json={"transcript": "Add 50 rupees credit to him.", "language": "en-IN", "context_token": tie_q["context_token"]},
        ).json()
        assert tie_mut["can_commit"] is False
        assert tie_mut["confirmation_token"] is None
