"""Deterministic 5-language financial query NLU and execution engine for Phase 12.

Strictly read-only: never mutates ledger rows or issues financial confirmation tokens.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Literal, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend.models import format_inr, normalize_name, rupees_to_paise

from .schemas import (
    R3QueryCustomerItem,
    R3QueryDateRangeSummary,
    R3StructuredQueryResult,
    R3TransactionOut,
)
from .speech_responses import format_spoken_amount, normalize_speech_language

QueryIntentType = Literal[
    "SHOP_OVERVIEW",
    "TOTAL_OUTSTANDING",
    "CUSTOMER_COUNTS",
    "SHOP_TOTALS",
    "HIGHEST_DUE",
    "LOWEST_POSITIVE_DUE",
    "TOP_DEBTORS",
    "CUSTOMERS_ABOVE_AMOUNT",
    "CUSTOMERS_BELOW_AMOUNT",
    "CUSTOMERS_EXACT_AMOUNT",
    "CUSTOMERS_BETWEEN_AMOUNTS",
    "SETTLED_CUSTOMERS",
    "DATE_ACTIVITY",
    "CUSTOMER_BALANCE",
    "CUSTOMER_TOTAL_CREDIT",
    "CUSTOMER_TOTAL_REPAID",
    "CUSTOMER_LAST_CREDIT",
    "CUSTOMER_LAST_PAYMENT",
    "CUSTOMER_LAST_TX",
    "CUSTOMER_TX_COUNT",
    "CUSTOMER_HISTORY",
    "CUSTOMER_STATUS",
    "CUSTOMER_DATE_RANGE_TX",
    "INACTIVE_DEBTORS",
    "NEVER_REPAID_DEBTORS",
    "RECENT_REPAYERS",
    "APP_GUIDANCE",
    "CLARIFICATION_NEEDED",
    "UNSUPPORTED_QUERY",
]

_PERIOD_WEEK_START_MON = 0  # Monday = 0


@dataclass(frozen=True)
class ParsedFinancialQuery:
    intent: QueryIntentType
    language: str
    customer_query: Optional[str] = None
    amount_paise: Optional[int] = None
    amount_max_paise: Optional[int] = None
    limit: int = 5
    period: Optional[str] = None
    n_days: Optional[int] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    focus: Literal["ALL", "CREDIT", "PAYMENT"] = "ALL"
    guidance_topic: Optional[str] = None
    clarification_reason: Optional[str] = None


_QUERY_STARTERS = (
    "?",
    "who ",
    "how much",
    "how many",
    "how to ",
    "how do i ",
    "what happens ",
    "which ",
    "what ",
    "show ",
    "list ",
    "tell ",
    "find ",
    "did ",
    "does ",
    "has ",
    "have ",
    "is ",
    "are ",
    "kitna",
    "kitne",
    "kiska",
    "kiske",
    "kaun",
    "kab ",
    "kya ",
    "batao",
    "dikhao",
    "kaise ",
    "कितना",
    "कितने",
    "किसका",
    "किसके",
    "कौन",
    "कब",
    "क्या",
    "बताओ",
    "दिखाओ",
    "कैसे",
    "entha",
    "evaru",
    "evariki",
    "epudu",
    "chupinchu",
    "cheppu",
    "ela ",
    "ఎంత",
    "ఎవరు",
    "ఎవరికి",
    "చూపించు",
    "చెప్పు",
    "evvalavu",
    "yaar",
    "yaarukku",
    "kaattu",
    "eppadi",
    "எவ்வளவு",
    "யாருக்கு",
    "யார்",
    "காட்டு",
    "eshtu",
    "yaaru",
    "yaarige",
    "torisi",
    "hege",
    "ಎಷ್ಟು",
    "ಯಾರು",
    "ಯಾರಿಗೆ",
    "ತೋರಿಸಿ",
)

_COLLECTION_QUERY_WORDS = (
    "collect",
    "collected",
    "received",
    "vasool",
    "vasooli",
    "sangrahiside",
    "sangraha",
    "वसूल",
    "వసూలు",
    "வசூல்",
    "ಸಂಗ್ರಹ",
)

_HIGHEST_WORDS = (
    "most",
    "highest",
    "maximum",
    "max ",
    "top ",
    "sabse zyada",
    "sabse jyada",
    "सबसे ज्यादा",
    "सबसे अधिक",
    "ekkuva",
    "అత్యధిక",
    "ఎక్కువ",
    "adhiga",
    "athiga",
    "அதிக",
    "hecchu",
    "ಹೆಚ್ಚು",
)

_LOWEST_WORDS = (
    "lowest",
    "smallest",
    "minimum",
    "least",
    "sabse kam",
    "सबसे कम",
    "takkuva",
    "తక్కువ",
    "kuraintha",
    "குறைந்த",
    "kadime",
    "ಕಡಿಮೆ",
)

_QUESTION_ENDINGS = (
    "kya",
    "क्या",
    "ichada",
    "icchada",
    "kattada",
    "ఇచ్చాడా",
    "కట్టాడా",
    "koduththara",
    "koduthara",
    "kattinara",
    "கொடுத்தாரா",
    "கட்டினாரா",
    "kottara",
    "kattidara",
    "ಕೊಟ್ಟರಾ",
    "ಕಟ್ಟಿದರಾ",
)


def is_explicit_query(transcript: str) -> bool:
    """Return True when the utterance is clearly an enquiry or app-guidance question."""
    raw = (transcript or "").strip()
    if not raw:
        return False
    low = raw.casefold()
    if "?" in low:
        return True
    if any(low.startswith(p.strip()) or f" {p.strip()}" in low for p in _QUERY_STARTERS if p != "?"):
        return True
    if any(w in low for w in _COLLECTION_QUERY_WORDS):
        return True
    if any(w in low for w in _HIGHEST_WORDS + _LOWEST_WORDS):
        return True
    stripped_no_q = low.rstrip("?.! ").strip()
    if any(stripped_no_q.endswith(end) for end in _QUESTION_ENDINGS):
        return True
    if re.search(
        r"\b(today|yesterday|this week|last week|this month|last month|last \d+ days|"
        r"settled|zero balance|no balance|never paid|no repayment|inactive|archived|"
        r"total outstanding|total customers|how to)\b",
        low,
    ):
        return True
    return False


def _extract_amounts_paise(text: str) -> tuple[list[int], bool]:
    """Extract valid non-negative rupee amounts in order; flag malformed/negative numbers."""
    cleaned = re.sub(r"(\d),(\d)", r"\1\2", text)
    # Detect negative amounts, >2 decimal places, multiple dots, or trailing dot
    if re.search(
        r"(?:^|[\s(])-\s*(?:₹|rs\.?|inr)?\s*\d"
        r"|(?:₹|rs\.?|inr)\s*-\s*\d"
        r"|\b\d+\.\d{3,}\b"
        r"|\b\d+\.\d*\.\d*"
        r"|\b\d+\.(?!\d)",
        cleaned,
        flags=re.IGNORECASE,
    ):
        return [], True
    matches = re.findall(r"(?:₹|rs\.?|inr)?\s*(\d+(?:\.\d{1,2})?)", cleaned, flags=re.IGNORECASE)
    out: list[int] = []
    for m in matches:
        try:
            p = rupees_to_paise(Decimal(m))
            if p >= 0:
                out.append(p)
        except Exception:
            return [], True
    return out, False


def _extract_explicit_dates(text: str) -> tuple[Optional[str], Optional[str]]:
    iso_dates = re.findall(r"\b(\d{4}-\d{2}-\d{2})\b", text)
    if len(iso_dates) >= 2:
        return iso_dates[0], iso_dates[1]
    if len(iso_dates) == 1:
        return iso_dates[0], iso_dates[0]
    dmy_dates = re.findall(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", text)
    if dmy_dates:
        parsed: list[str] = []
        for dd, mm, yyyy in dmy_dates[:2]:
            try:
                parsed.append(date(int(yyyy), int(mm), int(dd)).isoformat())
            except ValueError:
                return None, None
        if len(parsed) >= 2:
            return parsed[0], parsed[1]
        return parsed[0], parsed[0]
    return None, None


def _detect_period(low: str) -> tuple[Optional[str], Optional[int], Optional[str], Optional[str]]:
    s_date, e_date = _extract_explicit_dates(low)
    if s_date and e_date:
        return "EXPLICIT_RANGE", None, s_date, e_date
    m_days = re.search(r"\b(?:last|past|within)\s+(\d{1,3})\s+days?\b", low)
    if m_days:
        n = max(1, min(365, int(m_days.group(1))))
        return "LAST_N_DAYS", n, None, None
    if any(k in low for k in ("yesterday", "kal ", "कल", "ninna", "నిన్న", "netru", "நேற்று", "ninne", "ನಿನ್ನೆ")):
        return "YESTERDAY", None, None, None
    if any(k in low for k in ("last week", "pichle hafte", "पिछले हफ्ते", "gatha vaaram")):
        return "LAST_WEEK", None, None, None
    if any(k in low for k in ("this week", "is hafte", "इस हफ्ते", "ee vaaram")):
        return "THIS_WEEK", None, None, None
    if any(k in low for k in ("last month", "pichle mahine", "पिछले महीने", "gatha nela")):
        return "LAST_MONTH", None, None, None
    if any(k in low for k in ("this month", "is mahine", "इस महीने", "ee nela")):
        return "THIS_MONTH", None, None, None
    if any(
        k in low
        for k in (
            "today",
            "aaj",
            "आज",
            "eeroju",
            "eroju",
            "ఈరోజు",
            "indru",
            "இன்று",
            "indu",
            "ಇಂದು",
        )
    ):
        return "TODAY", None, None, None
    return None, None, None, None


_CONTEXTUAL_CUSTOMER_REFS = (
    "this customer",
    "selected customer",
    "current customer",
    "his ",
    "her ",
    "their ",
    "is grahak",
    "इस ग्राहक",
    "ee customer",
    "ఈ కస్టమర్",
    "intha customer",
    "இந்த வாடிக்கையாளர்",
    "ee grahaka",
    "ಈ ಗ್ರಾಹಕ",
)

_GENERIC_CUSTOMER_QUERY_STOPWORDS = frozenset(
    {
        "what",
        "is",
        "the",
        "a",
        "an",
        "my",
        "check",
        "show",
        "tell",
        "me",
        "give",
        "get",
        "how",
        "much",
        "many",
        "balance",
        "due",
        "pending",
        "owe",
        "owes",
        "passbook",
        "history",
        "transaction",
        "transactions",
        "statement",
        "last",
        "latest",
        "recent",
        "payment",
        "repayment",
        "credit",
        "count",
        "total",
        "repaid",
        "paid",
        "so",
        "far",
        "status",
        "customer",
        "details",
        "of",
        "for",
        "please",
        "today",
        "yesterday",
        "this",
        "week",
        "month",
        "archived",
        "active",
    }
)


def _uses_contextual_customer_reference(low: str) -> bool:
    return any(ref in low for ref in _CONTEXTUAL_CUSTOMER_REFS)


def _is_generic_selected_customer_query(low: str) -> bool:
    """True only when the query omits a customer name (no unrecognized name tokens)."""
    tokens = re.findall(r"[a-zA-Z0-9\u0900-\u0d7f]+", low)
    if not tokens:
        return False
    return all(tok in _GENERIC_CUSTOMER_QUERY_STOPWORDS for tok in tokens)


def _match_customer_in_text(
    transcript: str, customer_rows: list[dict], selected_customer_id: Optional[int]
) -> tuple[Optional[int], Optional[str], list[dict]]:
    """Match a customer from transcript; only fall back to selected_customer_id when omitted or contextual."""
    norm_text = normalize_name(transcript)
    low = transcript.casefold()
    exact_matches: list[dict] = []
    for c in customer_rows:
        cname = str(c.get("name", ""))
        cnorm = str(c.get("normalized_name") or normalize_name(cname))
        if not cnorm:
            continue
        if re.search(rf"(?<!\w){re.escape(cnorm)}(?!\w)", norm_text) or (
            cname.strip()
            and re.search(rf"(?:^|\s){re.escape(cname.strip().casefold())}(?=$|[\s?.!,':;])", low)
        ):
            exact_matches.append(c)
    if len(exact_matches) == 1:
        return int(exact_matches[0]["id"]), str(exact_matches[0]["name"]), exact_matches
    if len(exact_matches) > 1:
        return None, None, exact_matches

    if selected_customer_id is not None and (
        _uses_contextual_customer_reference(low) or _is_generic_selected_customer_query(low)
    ):
        sel = next((c for c in customer_rows if int(c["id"]) == selected_customer_id), None)
        if sel is not None:
            return int(sel["id"]), str(sel["name"]), [sel]
    return None, None, []


def classify_financial_query(
    transcript: str,
    language: str,
    customer_rows: list[dict],
    selected_customer_id: Optional[int] = None,
) -> ParsedFinancialQuery:
    """Deterministically classify a financial enquiry or guidance question."""
    lang = normalize_speech_language(language)
    raw = (transcript or "").strip()
    low = raw.casefold()

    # Reject raw SQL / injection-like input cleanly
    if re.search(r"(;\s*(?:drop|delete|insert|update|select)|--|/\*|\bunion\s+select\b)", low):
        return ParsedFinancialQuery(intent="UNSUPPORTED_QUERY", language=lang)

    # F. Application guidance
    if any(k in low for k in ("how to", "how do i", "what happens", "kaise ", "कैसे", "ela ", "eppadi", "hege")):
        topic = "general"
        if "add" in low and "customer" in low:
            topic = "add_customer"
        elif any(w in low for w in ("credit", "udhaar", "udhar", "baaki")):
            topic = "record_credit"
        elif any(w in low for w in ("repayment", "payment", "pay")):
            topic = "record_payment"
        elif any(w in low for w in ("balance", "owe")):
            topic = "check_balance"
        elif any(w in low for w in ("correct", "reverse", "mistake", "wrong")):
            topic = "correct_tx"
        elif "language" in low:
            topic = "change_language"
        elif any(w in low for w in ("speak", "voice", "mute", "audio", "spoken")):
            topic = "toggle_spoken"
        return ParsedFinancialQuery(intent="APP_GUIDANCE", language=lang, guidance_topic=topic)

    period, n_days, s_date, e_date = _detect_period(low)

    # Check explicit "Did Ramesh pay 500?" or 5-language verification questions -> clarification
    stripped_no_q = low.rstrip("?.! ").strip()
    is_yes_no_question = bool(re.match(r"^(?:did|kya|क्या)\b", low)) or any(
        stripped_no_q.endswith(end) for end in _QUESTION_ENDINGS
    )
    if is_yes_no_question and not any(
        w in low for w in ("how much", "kitna", "entha", "evvalavu", "eshtu")
    ):
        return ParsedFinancialQuery(
            intent="CLARIFICATION_NEEDED",
            language=lang,
            clarification_reason="ambiguous_question_or_command",
        )

    cust_id, cust_name, cust_matches = _match_customer_in_text(
        raw, customer_rows, selected_customer_id
    )
    if len(cust_matches) > 1:
        return ParsedFinancialQuery(
            intent="CLARIFICATION_NEEDED",
            language=lang,
            clarification_reason="ambiguous_customer",
        )

    # E. Inactivity / never repaid / recent repayers
    if any(k in low for k in ("never paid", "never made a repayment", "no repayment ever")):
        return ParsedFinancialQuery(intent="NEVER_REPAID_DEBTORS", language=lang, limit=10)
    if any(
        k in low
        for k in ("not paid in", "no repayment in", "no payment in", "inactive", "pending for")
    ):
        return ParsedFinancialQuery(
            intent="INACTIVE_DEBTORS",
            language=lang,
            n_days=n_days or 30,
            limit=10,
        )
    if any(k in low for k in ("recent repayment", "recently paid", "paid recently")):
        return ParsedFinancialQuery(
            intent="RECENT_REPAYERS",
            language=lang,
            n_days=n_days or 7,
            limit=10,
        )

    # B. Customer rankings & thresholds
    amounts, has_malformed_amount = _extract_amounts_paise(raw)
    is_threshold_query = any(
        k in low
        for k in (
            "between",
            "more than",
            "above",
            "greater than",
            "over ",
            "kanna ekkuva",
            "se zyada",
            "से ज्यादा",
            "less than",
            "below",
            "under ",
            "kanna takkuva",
            "se kam",
            "से कम",
            "exactly",
            "equal to",
            "barabar",
        )
    )
    if is_threshold_query and has_malformed_amount:
        return ParsedFinancialQuery(
            intent="CLARIFICATION_NEEDED",
            language=lang,
            clarification_reason="invalid_amount",
        )
    if any(k in low for k in ("between", "and")) and len(amounts) >= 2:
        lo, hi = min(amounts[0], amounts[1]), max(amounts[0], amounts[1])
        return ParsedFinancialQuery(
            intent="CUSTOMERS_BETWEEN_AMOUNTS",
            language=lang,
            amount_paise=lo,
            amount_max_paise=hi,
            limit=10,
        )
    if any(k in low for k in ("more than", "above", "greater than", "over ", "kanna ekkuva", "se zyada", "से ज्यादा")) and amounts:
        return ParsedFinancialQuery(
            intent="CUSTOMERS_ABOVE_AMOUNT",
            language=lang,
            amount_paise=amounts[0],
            limit=10,
        )
    if any(k in low for k in ("less than", "below", "under ", "kanna takkuva", "se kam", "से कम")) and amounts:
        return ParsedFinancialQuery(
            intent="CUSTOMERS_BELOW_AMOUNT",
            language=lang,
            amount_paise=amounts[0],
            limit=10,
        )
    if any(k in low for k in ("exactly", "equal to", "barabar")) and amounts:
        return ParsedFinancialQuery(
            intent="CUSTOMERS_EXACT_AMOUNT",
            language=lang,
            amount_paise=amounts[0],
            limit=10,
        )
    if any(k in low for k in ("settled", "no balance", "zero balance", "no pending", "cleared")):
        return ParsedFinancialQuery(intent="SETTLED_CUSTOMERS", language=lang, limit=10)
    m_top = re.search(r"\btop\s+(\d{1,2})\b", low)
    if m_top:
        return ParsedFinancialQuery(
            intent="TOP_DEBTORS",
            language=lang,
            limit=max(1, min(10, int(m_top.group(1)))),
        )
    if any(w in low for w in _LOWEST_WORDS):
        return ParsedFinancialQuery(intent="LOWEST_POSITIVE_DUE", language=lang, limit=1)
    if any(w in low for w in _HIGHEST_WORDS):
        return ParsedFinancialQuery(intent="HIGHEST_DUE", language=lang, limit=1)

    # D. Individual customer enquiries (when customer matched)
    if cust_id is not None:
        if period is not None:
            return ParsedFinancialQuery(
                intent="CUSTOMER_DATE_RANGE_TX",
                language=lang,
                customer_query=cust_name,
                period=period,
                n_days=n_days,
                start_date=s_date,
                end_date=e_date,
                limit=10,
            )
        if any(k in low for k in ("last credit", "latest credit", "recent credit")):
            return ParsedFinancialQuery(intent="CUSTOMER_LAST_CREDIT", language=lang, customer_query=cust_name)
        if any(k in low for k in ("last payment", "last repayment", "latest payment", "latest repayment")):
            return ParsedFinancialQuery(intent="CUSTOMER_LAST_PAYMENT", language=lang, customer_query=cust_name)
        if any(k in low for k in ("last transaction", "latest transaction")):
            return ParsedFinancialQuery(intent="CUSTOMER_LAST_TX", language=lang, customer_query=cust_name)
        if any(k in low for k in ("how many transactions", "transaction count")):
            return ParsedFinancialQuery(intent="CUSTOMER_TX_COUNT", language=lang, customer_query=cust_name)
        if any(k in low for k in ("status", "archived", "active")):
            return ParsedFinancialQuery(intent="CUSTOMER_STATUS", language=lang, customer_query=cust_name)
        if any(k in low for k in ("total credit", "did i give", "credit did i give")):
            return ParsedFinancialQuery(intent="CUSTOMER_TOTAL_CREDIT", language=lang, customer_query=cust_name)
        if any(k in low for k in ("total repaid", "total payment", "paid so far", "how much did .* pay")):
            return ParsedFinancialQuery(intent="CUSTOMER_TOTAL_REPAID", language=lang, customer_query=cust_name)
        if any(k in low for k in ("history", "transactions", "passbook", "statement")):
            return ParsedFinancialQuery(intent="CUSTOMER_HISTORY", language=lang, customer_query=cust_name, limit=10)
        return ParsedFinancialQuery(intent="CUSTOMER_BALANCE", language=lang, customer_query=cust_name)

    # C. Date-based activity (shop-wide)
    if period is not None:
        focus: Literal["ALL", "CREDIT", "PAYMENT"] = "ALL"
        if any(w in low for w in _COLLECTION_QUERY_WORDS + ("repayment", "payment", "paid")):
            focus = "PAYMENT"
        elif any(w in low for w in ("credit", "udhaar", "udhar", "baaki", "gave", "lent")):
            focus = "CREDIT"
        return ParsedFinancialQuery(
            intent="DATE_ACTIVITY",
            language=lang,
            period=period,
            n_days=n_days,
            start_date=s_date,
            end_date=e_date,
            focus=focus,
        )

    # A. Shop overview & counts
    if any(k in low for k in ("how many customers", "customer count", "total customers", "active customers", "archived customers")):
        return ParsedFinancialQuery(intent="CUSTOMER_COUNTS", language=lang)
    if any(k in low for k in ("total credit", "total repayment", "total collected", "shop summary", "overview")):
        return ParsedFinancialQuery(intent="SHOP_OVERVIEW", language=lang)
    if any(k in low for k in ("total outstanding", "total due", "total pending", "how much is owed", "kitna baaki")):
        return ParsedFinancialQuery(intent="TOTAL_OUTSTANDING", language=lang)

    if any(
        w in low
        for w in (
            "balance",
            "owe",
            "passbook",
            "history",
            "transactions",
            "last payment",
            "last credit",
            "last transaction",
            "did i give",
            "paid so far",
        )
    ):
        return ParsedFinancialQuery(
            intent="CLARIFICATION_NEEDED",
            language=lang,
            clarification_reason="unknown_customer",
        )

    return ParsedFinancialQuery(intent="UNSUPPORTED_QUERY", language=lang)


def resolve_shop_date_range(
    *,
    period: str,
    tz_name: str,
    n_days: Optional[int] = None,
    start_date_str: Optional[str] = None,
    end_date_str: Optional[str] = None,
    now_utc: Optional[datetime] = None,
) -> tuple[datetime, datetime, str, str, str]:
    """Resolve shop-timezone UTC boundaries with Monday week-start."""
    try:
        tz = ZoneInfo(tz_name or "Asia/Kolkata")
    except ZoneInfoNotFoundError:
        tz = ZoneInfo("Asia/Kolkata")

    ref_utc = now_utc or datetime.now(timezone.utc)
    today_local = ref_utc.astimezone(tz).date()

    if period == "TODAY":
        start_d, end_d = today_local, today_local
        label = "Today"
    elif period == "YESTERDAY":
        y = today_local - timedelta(days=1)
        start_d, end_d = y, y
        label = "Yesterday"
    elif period == "THIS_WEEK":
        start_d = today_local - timedelta(days=today_local.weekday())
        end_d = today_local
        label = "This Week"
    elif period == "LAST_WEEK":
        this_mon = today_local - timedelta(days=today_local.weekday())
        start_d = this_mon - timedelta(days=7)
        end_d = this_mon - timedelta(days=1)
        label = "Last Week"
    elif period == "THIS_MONTH":
        start_d = today_local.replace(day=1)
        end_d = today_local
        label = "This Month"
    elif period == "LAST_MONTH":
        first_this = today_local.replace(day=1)
        end_d = first_this - timedelta(days=1)
        start_d = end_d.replace(day=1)
        label = "Last Month"
    elif period == "LAST_N_DAYS":
        days = max(1, min(365, n_days or 7))
        start_d = today_local - timedelta(days=days - 1)
        end_d = today_local
        label = f"Last {days} Days"
    else:
        s_d = date.fromisoformat(start_date_str) if start_date_str else today_local
        e_d = date.fromisoformat(end_date_str) if end_date_str else s_d
        if s_d > e_d:
            raise ValueError("Start date cannot be after end date.")
        start_d, end_d = s_d, e_d
        label = f"{start_d.isoformat()} to {end_d.isoformat()}"

    start_utc = datetime.combine(start_d, time.min, tzinfo=tz).astimezone(timezone.utc)
    end_utc = datetime.combine(end_d + timedelta(days=1), time.min, tzinfo=tz).astimezone(
        timezone.utc
    )
    return start_utc, end_utc, label, start_d.isoformat(), end_d.isoformat()


def _localized_amount_reply(label_map: dict[str, str], lang: str, paise: int) -> tuple[str, str]:
    amt_disp = format_inr(paise)
    amt_spoken = format_spoken_amount(paise, lang)
    text = label_map.get(lang, label_map["en-IN"]).format(amount=amt_disp)
    spoken = label_map.get(lang, label_map["en-IN"]).format(amount=amt_spoken).replace("₹", "")
    return text, spoken


def build_guidance_result(lang: str, topic: str) -> R3StructuredQueryResult:
    steps_map = {
        "add_customer": [
            "Open the Customers tab and tap Add Customer.",
            "Enter the customer name (mobile number is optional) and save.",
        ],
        "record_credit": [
            "Open Voice Assistant or a customer passbook.",
            "Speak or enter the credit amount, review the preview, and confirm.",
        ],
        "record_payment": [
            "Open Voice Assistant or a customer passbook and choose Record Repayment.",
            "Enter the amount (up to the outstanding balance), preview, and confirm.",
        ],
        "check_balance": [
            "Ask 'How much does Ramesh owe?' or 'Total outstanding balance' in Voice Assistant.",
        ],
        "correct_tx": [
            "Owners can open a transaction's Details in the customer passbook and reverse it with a reason.",
            "Then preview and confirm a separate replacement entry if needed.",
        ],
        "change_language": [
            "Use the language selector in the header or Voice Assistant to switch among 5 languages.",
        ],
        "toggle_spoken": [
            "Use the Mute/Unmute Spoken Responses button in the Voice Assistant header.",
        ],
        "general": [
            "Ask about total outstanding, today's collections, top debtors, or any customer's balance.",
        ],
    }
    steps = steps_map.get(topic or "general", steps_map["general"])
    text_reply = " ".join(steps)
    return R3StructuredQueryResult(
        query_intent="APP_GUIDANCE",
        result_kind="guidance",
        headline="How to use VoiceKhata",
        text_reply=text_reply,
        spoken_reply=text_reply,
        guidance_steps=steps,
        applied_filters={"topic": topic or "general", "language": lang},
    )


def format_query_summary_messages(
    *,
    lang: str,
    kind: str,
    paise: int = 0,
    customer_name: str = "",
    count: int = 0,
    period_label: str = "",
) -> tuple[str, str]:
    """Return (text_reply, spoken_reply) localized in all 5 languages."""
    if kind == "TOTAL_OUTSTANDING":
        return _localized_amount_reply(
            {
                "en-IN": "Total shop outstanding balance is {amount}.",
                "hi-IN": "दुकान का कुल बकाया {amount} है।",
                "te-IN": "దుకాణం మొత్తం బాకీ {amount}.",
                "ta-IN": "கடையின் மொத்த பாக்கி {amount}.",
                "kn-IN": "ಅಂಗಡಿಯ ಒಟ್ಟು ಬಾಕಿ {amount}.",
            },
            lang,
            paise,
        )
    if kind == "HIGHEST_DUE":
        amt_d = format_inr(paise)
        amt_s = format_spoken_amount(paise, lang)
        tpl = {
            "en-IN": f"{customer_name} owes the most at {{amt}}.",
            "hi-IN": f"{customer_name} पर सबसे अधिक {{amt}} बकाया है।",
            "te-IN": f"{customer_name} పై అత్యధికంగా {{amt}} బాకీ ఉంది.",
            "ta-IN": f"{customer_name} அதிகபட்சமாக {{amt}} பாக்கி வைத்துள்ளார்.",
            "kn-IN": f"{customer_name} ಅತಿ ಹೆಚ್ಚು {{amt}} ಬಾಕಿ ಉಳಿಸಿಕೊಂಡಿದ್ದಾರೆ.",
        }.get(lang, f"{customer_name} owes the most at {{amt}}.")
        return tpl.format(amt=amt_d), tpl.format(amt=amt_s)
    if kind == "DATE_PAYMENT":
        amt_d = format_inr(paise)
        amt_s = format_spoken_amount(paise, lang)
        tpl = {
            "en-IN": f"Net collections ({period_label}): {{amt}}.",
            "hi-IN": f"{period_label} की कुल शुद्ध वसूली {{amt}} है।",
            "te-IN": f"{period_label} నికర వసూలు {{amt}}.",
            "ta-IN": f"{period_label} நிகர வசூல் {{amt}}.",
            "kn-IN": f"{period_label} ನಿವ್ವಳ ಸಂಗ್ರಹ {{amt}}.",
        }.get(lang, f"Net collections ({period_label}): {{amt}}.")
        return tpl.format(amt=amt_d), tpl.format(amt=amt_s)
    if kind == "CUSTOMER_COUNT_LIST":
        tpl = {
            "en-IN": f"Found {count} matching customers.",
            "hi-IN": f"{count} ग्राहक मिले।",
            "te-IN": f"{count} కస్టమర్లు కనిపించారు.",
            "ta-IN": f"{count} வாடிக்கையாளர்கள் உள்ளனர்.",
            "kn-IN": f"{count} ಗ್ರಾಹಕರು ಕಂಡುಬಂದಿದ್ದಾರೆ.",
        }.get(lang, f"Found {count} matching customers.")
        return tpl, tpl
    return f"Found {count} results.", f"Found {count} results."
