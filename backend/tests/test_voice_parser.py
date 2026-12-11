"""Unit tests for the deterministic English/Hinglish/Tenglish voice parser."""

from __future__ import annotations

import pytest

from backend.database import Database
from backend.models import TransactionType, VoiceIntent
from backend.voice_parser import parse_voice_transcript


def _setup_rows():
    db = Database(":memory:")
    db.init_schema()
    db.seed_demo_data_if_empty()
    with db.connection() as conn:
        return conn.execute("SELECT * FROM customers ORDER BY name ASC").fetchall()


def test_english_credit_and_note():
    rows = _setup_rows()
    res = parse_voice_transcript("Add 150.50 rupees to Suresh for milk.", "en-IN", rows)
    assert res.intent == VoiceIntent.CREDIT
    assert res.parsed.tx_type == TransactionType.CREDIT
    assert res.parsed.amount_paise == 15050
    assert res.parsed.customer_name == "Suresh Sharma"
    assert res.parsed.note == "Milk"
    assert res.requires_confirmation is True
    assert res.can_commit is True


def test_tenglish_credit_with_veyyi_verb():
    rows = _setup_rows()
    res = parse_voice_transcript("Suresh khata lo 250 veyyi", "te-IN", rows)
    assert res.intent == VoiceIntent.CREDIT
    assert res.parsed.amount_paise == 25000
    assert res.parsed.customer_name == "Suresh Sharma"
    assert res.parsed.language_detected == "te-IN"
    assert res.can_commit is True


def test_tenglish_payment_icchadu():
    rows = _setup_rows()
    res = parse_voice_transcript("Lakshmi 100 rupees icchadu", "te-IN", rows)
    assert res.intent == VoiceIntent.PAYMENT
    assert res.parsed.tx_type == TransactionType.PAYMENT
    assert res.parsed.amount_paise == 10000
    assert res.parsed.customer_name == "Lakshmi Devi"
    assert res.can_commit is True


def test_hinglish_credit_and_payment():
    rows = _setup_rows()
    res_credit = parse_voice_transcript(
        "Suresh ke account mein 100 rupees add karo", "hi-IN", rows
    )
    assert res_credit.intent == VoiceIntent.CREDIT
    assert res_credit.parsed.amount_paise == 10000
    assert res_credit.parsed.customer_name == "Suresh Sharma"
    assert res_credit.parsed.language_detected == "hi-IN"

    res_pay = parse_voice_transcript("Suresh ne 300 jama kiye", "hi-IN", rows)
    assert res_pay.intent == VoiceIntent.PAYMENT
    assert res_pay.parsed.amount_paise == 30000
    assert res_pay.parsed.customer_name == "Suresh Sharma"


def test_indic_scripts_devanagari_and_telugu():
    rows = _setup_rows()
    res_hi = parse_voice_transcript("रमेश के खाते में 100 रुपये जोड़ो", "hi-IN", rows)
    assert res_hi.intent == VoiceIntent.CREDIT
    assert res_hi.parsed.amount_paise == 10000
    assert res_hi.needs_disambiguation is True

    res_te = parse_voice_transcript("రమేష్ ఖాతాలో 100 రూపాయలు యాడ్ చెయ్యి", "te-IN", rows)
    assert res_te.intent == VoiceIntent.CREDIT
    assert res_te.parsed.amount_paise == 10000
    assert res_te.needs_disambiguation is True


def test_duplicate_name_disambiguation():
    rows = _setup_rows()
    res = parse_voice_transcript("Ramesh khata lo 100 rupees add cheyyi", "te-IN", rows)
    assert res.intent == VoiceIntent.CREDIT
    assert res.needs_disambiguation is True
    assert res.can_commit is False
    assert res.parsed.matched_customer_id is None
    candidate_names = {c.name for c in res.candidates}
    assert "Ramesh Kumar" in candidate_names
    assert "Ramesh Reddy" in candidate_names


def test_new_customer_and_comma_amount():
    rows = _setup_rows()
    res = parse_voice_transcript("Add 1,250.50 rupees to Vikram.", "en-IN", rows)
    assert res.intent == VoiceIntent.CREDIT
    assert res.parsed.amount_paise == 125050
    assert res.parsed.customer_name == "Vikram"
    assert res.parsed.is_new_customer is True
    assert res.can_commit is True


def test_cancel_and_balance_query():
    rows = _setup_rows()
    cancel_res = parse_voice_transcript("Mat karo cancel", "hi-IN", rows)
    assert cancel_res.intent == VoiceIntent.CANCEL
    assert cancel_res.can_commit is False

    bal_res = parse_voice_transcript("Suresh khata balance entha", "te-IN", rows)
    assert bal_res.intent == VoiceIntent.BALANCE_QUERY
    assert bal_res.parsed.matched_customer_id is not None
    assert bal_res.can_commit is False


def test_for_customer_name_not_stolen_as_note():
    rows = _setup_rows()
    res = parse_voice_transcript("Add 200 rupees for Ramesh", "en-IN", rows)
    assert res.intent == VoiceIntent.CREDIT
    assert res.parsed.amount_paise == 20000
    assert res.parsed.note == ""
    assert res.needs_disambiguation is True


def test_tell_me_balance_and_remove_and_create_customer():
    rows = _setup_rows()

    # Natural "tell me the balance of X customer"
    bal_suresh = parse_voice_transcript("Tell me the balance of Suresh customer", "en-IN", rows)
    assert bal_suresh.intent == VoiceIntent.BALANCE_QUERY
    assert bal_suresh.parsed.customer_name == "Suresh Sharma"
    assert bal_suresh.parsed.matched_customer_id is not None
    assert "₹750" in bal_suresh.tts_prompt

    # Natural "tell me the balance of Ramesh" -> disambiguates and speaks both balances
    bal_ramesh = parse_voice_transcript("Tell me the balance of Ramesh", "en-IN", rows)
    assert bal_ramesh.intent == VoiceIntent.BALANCE_QUERY
    assert bal_ramesh.needs_disambiguation is True
    assert "Ramesh Kumar" in bal_ramesh.tts_prompt
    assert "Ramesh Reddy" in bal_ramesh.tts_prompt

    # "Remove Suresh customer" -> DELETE_CUSTOMER requiring confirmation
    del_suresh = parse_voice_transcript("Remove Suresh customer", "en-IN", rows)
    assert del_suresh.intent == VoiceIntent.DELETE_CUSTOMER
    assert del_suresh.parsed.customer_name == "Suresh Sharma"
    assert del_suresh.requires_confirmation is True
    assert del_suresh.can_commit is True

    # "Remove 100 from Suresh" -> PAYMENT (NOT delete customer)
    rem_pay = parse_voice_transcript("Remove 100 from Suresh", "en-IN", rows)
    assert rem_pay.intent == VoiceIntent.PAYMENT
    assert rem_pay.parsed.amount_paise == 10000
    assert rem_pay.parsed.customer_name == "Suresh Sharma"

    # "Add new customer Kiran 9876543210" -> CREATE_CUSTOMER with extracted phone
    create_cust = parse_voice_transcript("Add new customer Kiran 9876543210", "en-IN", rows)
    assert create_cust.intent == VoiceIntent.CREATE_CUSTOMER
    assert create_cust.parsed.customer_name == "Kiran"
    assert create_cust.parsed.customer_phone == "+91 98765 43210"
    assert create_cust.can_commit is True

    # "Total pending balance" -> SHOP_SUMMARY
    summary = parse_voice_transcript("Tell me the total pending balance", "en-IN", rows)
    assert summary.intent == VoiceIntent.SHOP_SUMMARY


def test_natural_english_credit_and_item_phrases():
    rows = _setup_rows()

    phrases = [
        ("Hey VoiceKhata, Ramesh took products worth 100 rupees.", 10000),
        ("Ramesh took 100 rupees worth of products.", 10000),
        ("Ramesh took 100 rupees.", 10000),
        ("Ramesh bought groceries worth 250 rupees.", 25000),
        ("Ramesh purchased items worth 150 rupees.", 15000),
        ("Ramesh took groceries worth 100 rupees on credit.", 10000),
        ("Ramesh took 100 rupees from me.", 10000),
    ]
    for transcript, expected_paise in phrases:
        res = parse_voice_transcript(transcript, "en-IN", rows)
        assert res.intent == VoiceIntent.CREDIT, transcript
        assert res.parsed.amount_paise == expected_paise, transcript
        assert res.needs_disambiguation is True, transcript
        assert res.requires_confirmation is True, transcript
        # Ambiguous "Ramesh" must NOT allow silent commit before picking a candidate
        assert res.can_commit is False, transcript

    # Same phrase with unique existing customer "Suresh" IS immediately confirmable
    suresh_credit = parse_voice_transcript("Hey VoiceKhata, Suresh took products worth 100 rupees.", "en-IN", rows)
    assert suresh_credit.intent == VoiceIntent.CREDIT
    assert suresh_credit.parsed.matched_customer_id is not None
    assert suresh_credit.can_commit is True

    groceries_res = parse_voice_transcript(
        "Ramesh bought groceries worth 250 rupees.", "en-IN", rows
    )
    assert "groceries" in groceries_res.parsed.note.lower()

    # Unknown customer auto-detected cleanly with 0 -> 100 balance preview
    kiran = parse_voice_transcript("Kiran took products worth 100 rupees.", "en-IN", rows)
    assert kiran.intent == VoiceIntent.CREDIT
    assert kiran.parsed.customer_name == "Kiran"
    assert kiran.parsed.matched_customer_id is None
    assert kiran.parsed.amount_paise == 10000
    assert kiran.parsed.current_balance_paise == 0
    assert kiran.parsed.projected_balance_paise == 10000
    assert kiran.can_commit is True
    assert "new customer" in kiran.tts_prompt.lower()


def test_conflicting_and_ambiguous_commands_rejected_safely():
    rows = _setup_rows()

    mixed = parse_voice_transcript("Ramesh took 100 rupees and paid 50 rupees.", "en-IN", rows)
    assert mixed.intent == VoiceIntent.UNKNOWN
    assert mixed.parsed.tx_type is None
    assert mixed.parsed.amount_paise is None
    assert mixed.can_commit is False
    assert len(mixed.warnings) > 0

    ambiguous = parse_voice_transcript("I paid Ramesh 100 rupees.", "en-IN", rows)
    assert ambiguous.intent == VoiceIntent.UNKNOWN
    assert ambiguous.parsed.tx_type is None
    assert ambiguous.can_commit is False
    assert len(ambiguous.warnings) > 0


def test_balance_preview_localization_and_transaction_history():
    rows = _setup_rows()

    credit_preview = parse_voice_transcript("Suresh took products worth 100 rupees", "en-IN", rows)
    assert credit_preview.intent == VoiceIntent.CREDIT
    assert credit_preview.parsed.matched_customer_id is not None
    assert credit_preview.parsed.current_balance_paise == 75000
    assert credit_preview.parsed.projected_balance_paise == 85000
    assert "₹750" in credit_preview.tts_prompt
    assert "₹850" in credit_preview.tts_prompt

    pay_preview = parse_voice_transcript("Suresh paid 250 rupees", "en-IN", rows)
    assert pay_preview.intent == VoiceIntent.PAYMENT
    assert pay_preview.parsed.current_balance_paise == 75000
    assert pay_preview.parsed.projected_balance_paise == 50000
    assert "₹500" in pay_preview.tts_prompt

    # Selected UI language should localize tts_prompt in Hindi and Telugu
    hi_prompt = parse_voice_transcript("Suresh took products worth 100 rupees", "hi-IN", rows)
    assert "750" in hi_prompt.tts_prompt
    assert "850" in hi_prompt.tts_prompt
    assert "बकाया" in hi_prompt.tts_prompt

    te_prompt = parse_voice_transcript("Suresh took products worth 100 rupees", "te-IN", rows)
    assert "750" in te_prompt.tts_prompt
    assert "850" in te_prompt.tts_prompt
    assert "బాకీ" in te_prompt.tts_prompt

    # Read-only voice transaction history intent
    hist_ambig = parse_voice_transcript("Show Ramesh's transactions.", "en-IN", rows)
    assert hist_ambig.intent == VoiceIntent.TRANSACTION_HISTORY
    assert hist_ambig.needs_disambiguation is True
    assert hist_ambig.can_commit is False

    hist_suresh = parse_voice_transcript("Show Suresh's transactions", "en-IN", rows)
    assert hist_suresh.intent == VoiceIntent.TRANSACTION_HISTORY
    assert hist_suresh.parsed.customer_name == "Suresh Sharma"
    assert hist_suresh.can_commit is False


def test_hindi_hinglish_devanagari_credit_repayment_and_balance():
    rows = _setup_rows()

    credit_cases = [
        "Suresh ke khate mein 100 rupaye jod do.",
        "Suresh ke account mein 100 rupees add karo.",
        "Suresh ne 100 rupaye ka samaan liya.",
        "सुरेश के खाते में 100 रुपये जोड़ दो।",
        "सुरेश के खाते में सौ रुपये जोड़ दो।",
        "सुरेश ने 100 रुपये का सामान लिया।",
    ]
    for phrase in credit_cases:
        res = parse_voice_transcript(phrase, "hi-IN", rows)
        assert res.intent == VoiceIntent.CREDIT, phrase
        assert res.parsed.amount_paise == 10000, phrase
        assert res.parsed.customer_name == "Suresh Sharma", phrase
        assert res.parsed.matched_customer_id == 3, phrase
        assert res.can_commit is True, phrase

    payment_cases = [
        "Suresh ne 100 rupaye jama kiye.",
        "Suresh ne 100 rupaye diye.",
        "सुरेश ने 100 रुपये जमा किए।",
        "सुरेश ने 100 रुपये दिए।",
    ]
    for phrase in payment_cases:
        res = parse_voice_transcript(phrase, "hi-IN", rows)
        assert res.intent == VoiceIntent.PAYMENT, phrase
        assert res.parsed.amount_paise == 10000, phrase
        assert res.parsed.customer_name == "Suresh Sharma", phrase
        assert res.parsed.matched_customer_id == 3, phrase
        assert res.can_commit is True, phrase

    balance_cases = [
        "Suresh ka kitna paisa baaki hai?",
        "सुरेश के कितने रुपये बाकी हैं?",
    ]
    for phrase in balance_cases:
        res = parse_voice_transcript(phrase, "hi-IN", rows)
        assert res.intent == VoiceIntent.BALANCE_QUERY, phrase
        assert res.parsed.customer_name == "Suresh Sharma", phrase
        assert res.parsed.matched_customer_id == 3, phrase
        assert res.can_commit is False, phrase

    # Duplicate-customer disambiguation still works for Devanagari Ramesh
    dev_ramesh = parse_voice_transcript("रमेश के खाते में 100 रुपये जोड़ दो।", "hi-IN", rows)
    assert dev_ramesh.intent == VoiceIntent.CREDIT
    assert dev_ramesh.needs_disambiguation is True
    assert dev_ramesh.can_commit is False


@pytest.mark.parametrize(
    ("transcript", "lang", "expected_intent", "expected_paise", "expected_cid"),
    [
        # English
        ("Add 500 rupees credit to Ramesh.", "en-IN", VoiceIntent.CREDIT, 50000, 1),
        ("Ramesh took goods worth 500.", "en-IN", VoiceIntent.CREDIT, 50000, 1),
        ("Ramesh paid 200 rupees.", "en-IN", VoiceIntent.PAYMENT, 20000, 1),
        # Hindi (Devanagari) & Hinglish
        ("रमेश के खाते में 500 रुपये उधार जोड़ो।", "hi-IN", VoiceIntent.CREDIT, 50000, 1),
        ("रमेश ने 200 रुपये दिए।", "hi-IN", VoiceIntent.PAYMENT, 20000, 1),
        ("Ramesh ke account mein 500 rupees udhaar add karo.", "hi-IN", VoiceIntent.CREDIT, 50000, 1),
        # Telugu & Tenglish
        ("రమేష్ కి 500 రూపాయలు అప్పుగా నమోదు చేయి.", "te-IN", VoiceIntent.CREDIT, 50000, 1),
        ("రమేష్ 200 రూపాయలు చెల్లించాడు.", "te-IN", VoiceIntent.PAYMENT, 20000, 1),
        ("Ramesh ki 500 rupees credit add cheyi.", "te-IN", VoiceIntent.CREDIT, 50000, 1),
        ("Ramesh 200 pay chesadu.", "te-IN", VoiceIntent.PAYMENT, 20000, 1),
        # Tamil & Tamil-English
        ("ரமேஷ் கணக்கில் 500 ரூபாய் கடன் சேர்க்கவும்.", "ta-IN", VoiceIntent.CREDIT, 50000, 1),
        ("ரமேஷ் 200 ரூபாய் செலுத்தினார்.", "ta-IN", VoiceIntent.PAYMENT, 20000, 1),
        ("Ramesh account-la 500 rupees credit add pannunga.", "ta-IN", VoiceIntent.CREDIT, 50000, 1),
        # Kannada & Kannada-English
        ("ರಮೇಶ್ ಖಾತೆಗೆ 500 ರೂಪಾಯಿ ಸಾಲ ಸೇರಿಸಿ.", "kn-IN", VoiceIntent.CREDIT, 50000, 1),
        ("ರಮೇಶ್ 200 ರೂಪಾಯಿ ಪಾವತಿಸಿದ್ದಾರೆ.", "kn-IN", VoiceIntent.PAYMENT, 20000, 1),
        ("Ramesh account ge 500 rupees credit add maadi.", "kn-IN", VoiceIntent.CREDIT, 50000, 1),
    ],
)
def test_phase8_five_language_and_mixed_credit_repayment(
    transcript: str,
    lang: str,
    expected_intent: VoiceIntent,
    expected_paise: int,
    expected_cid: int,
) -> None:
    rows = [
        {"id": 1, "name": "Ramesh", "normalized_name": "ramesh", "phone": None, "preferred_language": lang, "balance_paise": 80000},
    ]
    res = parse_voice_transcript(transcript, lang, rows)
    assert res.intent == expected_intent, transcript
    assert res.parsed.amount_paise == expected_paise, transcript
    assert res.parsed.matched_customer_id == expected_cid, transcript
    assert res.can_commit is True, transcript


@pytest.mark.parametrize(
    ("transcript", "lang"),
    [
        ("How much does Suresh Sharma owe me?", "en-IN"),
        ("How much does Suresh Sharma owns me?", "en-IN"),  # DEF-P0-01 regression
        ("सुरेश शर्मा का कितना उधार बाकी है?", "hi-IN"),
        ("సురేష్ శర్మ ఎంత బాకీ ఉన్నాడు?", "te-IN"),
        ("சுரேஷ் சர்மா எவ்வளவு பாக்கி வைத்துள்ளார்?", "ta-IN"),
        ("ಸುರೇಶ್ ಶರ್ಮಾ ಎಷ್ಟು ಬಾಕಿ ಉಳಿಸಿಕೊಂಡಿದ್ದಾರೆ?", "kn-IN"),
    ],
)
def test_phase8_five_language_balance_queries_and_def_p0_01(transcript: str, lang: str) -> None:
    rows = [
        {"id": 3, "name": "Suresh Sharma", "normalized_name": "suresh sharma", "phone": None, "preferred_language": lang, "balance_paise": 80000},
    ]
    res = parse_voice_transcript(transcript, lang, rows)
    assert res.intent == VoiceIntent.BALANCE_QUERY, transcript
    assert res.parsed.matched_customer_id == 3, transcript
    assert res.can_commit is False, transcript


@pytest.mark.parametrize(
    ("transcript", "lang", "expected_paise"),
    [
        ("Add ₹1,250 credit to Ramesh", "en-IN", 125000),
        ("Add five hundred credit to Ramesh", "en-IN", 50000),
        ("Add 2 thousand credit to Ramesh", "en-IN", 200000),
        ("Add 1 lakh credit to Ramesh", "en-IN", 10000000),
        ("Add 150.50 credit to Ramesh", "en-IN", 15050),
        ("रमेश के खाते में पाँच सौ रुपये जोड़ो", "hi-IN", 50000),
        ("రమేష్ ఖాతాలో ఐదు వందలు అప్పు వేయి", "te-IN", 50000),
        ("ரமேஷ் கணக்கில் ஐந்நூறு ரூபாய் கடன் சேர்", "ta-IN", 50000),
        ("ರಮೇಶ್ ಖಾತೆಗೆ ಐನೂರು ರೂಪಾಯಿ ಸಾಲ ಸೇರಿಸಿ", "kn-IN", 50000),
        ("ரமேஷ் ௫௦௦ ரூபாய் கடன் சேர்", "ta-IN", 50000),
        ("ರಮೇಶ್ ೫೦೦ ರೂಪಾಯಿ ಸಾಲ ಸೇರಿಸಿ", "kn-IN", 50000),
    ],
)
def test_phase8_indian_amount_recognition_formats(transcript: str, lang: str, expected_paise: int) -> None:
    rows = [
        {"id": 1, "name": "Ramesh", "normalized_name": "ramesh", "phone": None, "preferred_language": lang, "balance_paise": 0},
    ]
    res = parse_voice_transcript(transcript, lang, rows)
    assert res.intent == VoiceIntent.CREDIT, transcript
    assert res.parsed.amount_paise == expected_paise, transcript


@pytest.mark.parametrize(
    "transcript",
    [
        "Add 0 rupees credit to Ramesh",
        "Add -200 rupees credit to Ramesh",
        "Add 10.123 rupees credit to Ramesh",
        "Add 100 or 200 credit to Ramesh",
        "Ramesh 500",  # No transaction direction -> never infer CREDIT or PAYMENT
        "Add 500 credit to UnknownPerson",
    ],
)
def test_phase8_rejects_invalid_ambiguous_and_unknown_safely(transcript: str) -> None:
    rows = [
        {"id": 1, "name": "Ramesh", "normalized_name": "ramesh", "phone": None, "preferred_language": "en-IN", "balance_paise": 50000},
    ]
    res = parse_voice_transcript(transcript, "en-IN", rows)
    if "UnknownPerson" in transcript:
        assert res.parsed.matched_customer_id is None
    else:
        assert res.can_commit is False, transcript


def test_p18_5_fractional_paise_bool_and_multiplier_precision() -> None:
    """Reject fractional-paise and bool inputs before rounding while preserving multipliers and regional decimals."""
    from decimal import Decimal
    from backend.models import rupees_to_paise

    for bad_val in (
        "0.005",
        "10.123",
        "1.999",
        "1.000000000000000000000000000001",
        Decimal("1.000000000000000000000000000001"),
        Decimal("0.005"),
        Decimal("10.123"),
        True,
        False,
        12.34,
    ):
        try:
            rupees_to_paise(bad_val)  # type: ignore[arg-type]
        except ValueError:
            pass
        else:
            raise AssertionError(f"Expected ValueError for {bad_val!r}")

    assert rupees_to_paise("19.99") == 1999
    assert rupees_to_paise(Decimal("1.5") * Decimal(100000)) == 15000000
    assert rupees_to_paise(Decimal("1.234") * Decimal(1000)) == 123400

    rows = [
        {"id": 1, "name": "Ramesh", "normalized_name": "ramesh", "phone": None, "preferred_language": "en-IN", "balance_paise": 0},
    ]
    for bad_tx in (
        "Add 0.005 rupees credit to Ramesh",
        "Add 10.123 rupees credit to Ramesh",
        "Add 1.999 rupees credit to Ramesh",
        "Add 101 crore credit to Ramesh",
        "Suppose I add 500 credit to Ramesh",
        "What if I add 500 credit to Ramesh",
        'He said "add 500 credit to Ramesh"',
    ):
        res = parse_voice_transcript(bad_tx, "en-IN", rows)
        assert res.can_commit is False, bad_tx

    for ok_tx, lang, expected_paise in (
        ("Add 1.5 lakh credit to Ramesh", "en-IN", 15000000),
        ("Add 1 crore credit to Ramesh", "en-IN", 1000000000),
        ("Add 1.25 crore credit to Ramesh", "en-IN", 1250000000),
        ("Add one crore credit to Ramesh", "en-IN", 1000000000),
        ("रमेश के खाते में 150.50 रुपये जोड़ो", "hi-IN", 15050),
        ("రమేష్ ఖాతాలో 150.50 రూపాయలు అప్పు వేయి", "te-IN", 15050),
        ("ரமேஷ் கணக்கில் 150.50 ரூபாய் கடன் சேர்", "ta-IN", 15050),
        ("ರಮೇಶ್ ಖಾತೆಗೆ 150.50 ರೂಪಾಯಿ ಸಾಲ ಸೇರಿಸಿ", "kn-IN", 15050),
    ):
        res = parse_voice_transcript(ok_tx, lang, rows)
        assert res.intent == VoiceIntent.CREDIT, ok_tx
        assert res.parsed.amount_paise == expected_paise, ok_tx
        assert res.can_commit is True, ok_tx
