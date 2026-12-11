"""Deterministic 5-language financial query NLU and execution engine for Phase 12.

Strictly read-only: never mutates ledger rows or issues financial confirmation tokens.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Literal, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend.models import format_inr, normalize_name, rupees_to_paise
from backend.voice_parser import _CustomerRecord, _score_customer, _transliterate_indic_token

from .conversation_context import VerifiedConversationContext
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
    "COMPARE_PERIODS",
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
    compare_period_1: Optional[str] = None
    compare_period_2: Optional[str] = None
    used_context: bool = False
    resolved_customer_id: Optional[int] = None
    matched_candidates: tuple[dict, ...] = field(default_factory=tuple)


_QUERY_STARTERS = (
    "?",
    "who ",
    "how much",
    "how many",
    "how to ",
    "how do i ",
    "what about ",
    "how about ",
    "what happens ",
    "compare ",
    "when ",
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


_PRONOUN_REF_PATTERNS = (
    re.compile(
        r"\b(he|him|his|she|her|hers|they|them|their|this customer|that customer|"
        r"the same customer|same customer|previous customer|selected customer|current customer)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(usne|uska|uski|uske|unhone|unka|unki|unke|unhe|use|wo|woh|vah|is grahak|us grahak|yeh grahak|"
        r"athanu|atanu|aayana|aame|tanu|vaaru|ee customer|aa customer|ade customer|"
        r"avar|avan|aval|avanga|intha customer|antha customer|athe customer|"
        r"avaru|avanu|avalu|ee grahaka|aa grahaka|ade grahaka)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:उसने|उसका|उसकी|उसके|उन्होंने|उनका|उनकी|उन्हें|उसे|वह|इस ग्राहक|उस ग्राहक|"
        r"అతను|అతని|ఆమె|ఆయన|వారు|ఈ కస్టమర్|ఆ కస్టమర్|"
        r"அவர்|அவன்|அவள்|அவர்கள்|இந்த வாடிக்கையாளர்|அந்த வாடிக்கையாளர்|"
        r"ಅವರು|ಅವನು|ಅವಳು|ಈ ಗ್ರಾಹಕ|ಆ ಗ್ರಾಹಕ)"
    ),
)

_COMPARE_TRIGGERS = (
    "compare",
    "comparison",
    "versus",
    " vs ",
    "which period",
    "how much more",
    "percentage difference",
    "percent difference",
    "तुलना",
    "పోలిక",
    "ஒப்பீடு",
    "ಹೋಲಿಕೆ",
)

_AMBIGUOUS_REPEAT_PATTERNS = re.compile(
    r"^(?:do it again|same amount|add another one|another one|repeat that|repeat|same again|"
    r"pay him|pay her|credit him|credit her|add credit to him|add credit to her|"
    r"yes|yeah|yep|okay|ok|sure|confirm|haan|ha|avunu|aama|haudu|no|nahi|vaddu|vendaam|beda|"
    r"reverse (?:his|her|their|this|that) (?:last )?(?:tx|transaction|entry|credit|payment)|"
    r"undo (?:his|her|their|this|that) (?:last )?(?:tx|transaction|entry)|"
    r"phir se karo|dobara karo|same|malli cheyyi|meendum seyyi|matte maadu)[?.!\s]*$",
    re.IGNORECASE,
)

_HYPOTHETICAL_OR_QUOTED_RE = re.compile(
    r"(?:\b(?:what if|suppose|assuming|imagine|if he|if she|if they|if i|agar|okavela|oruvelai|ondavela)\b"
    r"|अगर|ఒకవేళ|ஒருவேளை|ಒಂದುವೇಳೆ|[\"“”].+[\"“”])",
    re.IGNORECASE,
)


def has_pronoun_reference(transcript: str) -> bool:
    """Return True when transcript contains an explicit pronoun or contextual customer reference."""
    raw = (transcript or "").strip()
    if not raw:
        return False
    return any(p.search(raw) for p in _PRONOUN_REF_PATTERNS)


def _looks_like_explicit_mutation_with_date(low: str) -> bool:
    """Guard explicit commands like 'Record 500 rupees payment from Ramesh today' from date-query hijacking."""
    if "?" in low or any(low.startswith(p.strip()) for p in _QUERY_STARTERS if p != "?"):
        return False
    has_action = bool(
        re.search(
            r"\b(add|record|credit|udhaar|udhar|baaki|payment|repayment|paid|gave|give|received|jodo|likho|kattindi|kottaru)\b",
            low,
        )
    )
    has_amount = bool(re.search(r"\d+", low))
    return has_action and has_amount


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
    if low.startswith(("and ", "now show ", "also ", "only ", "include settled", "top ")):
        return True
    if any(w in low for w in _COMPARE_TRIGGERS):
        return True
    if any(w in low for w in _COLLECTION_QUERY_WORDS):
        return True
    if any(w in low for w in _HIGHEST_WORDS + _LOWEST_WORDS):
        return True
    stripped_no_q = low.rstrip("?.! ").strip()
    if any(stripped_no_q.endswith(end) for end in _QUESTION_ENDINGS):
        return True
    if _AMBIGUOUS_REPEAT_PATTERNS.match(raw) or _HYPOTHETICAL_OR_QUOTED_RE.search(raw):
        return True
    if has_pronoun_reference(raw) and not re.search(r"\d+", low):
        return True
    if re.search(
        r"\b(today|yesterday|this week|last week|this month|last month|last \d+ days|"
        r"settled|zero balance|no balance|never paid|no repayment|inactive|archived|"
        r"total outstanding|total customers|how to|last payment|last credit|last transaction|passbook|history)\b",
        low,
    ):
        if _looks_like_explicit_mutation_with_date(low) and not re.search(
            r"\b(settled|zero balance|no balance|never paid|no repayment|inactive|archived|total outstanding|total customers|how to|last payment|last credit|last transaction|passbook|history)\b",
            low,
        ):
            return False
        return True
    return False


def _extract_amounts_paise(text: str) -> tuple[list[int], bool]:
    """Extract valid non-negative rupee amounts in order; flag malformed/negative numbers."""
    cleaned = re.sub(r"(\d),(\d)", r"\1\2", text)
    # Detect negative amounts (symbol or word), >2 decimal places, multiple dots, or trailing dot
    if re.search(
        r"(?:^|[\s(])-\s*(?:₹|rs\.?|inr)?\s*\d"
        r"|(?:₹|rs\.?|inr)\s*-\s*\d"
        r"|\b(?:negative|minus)\s+(?:₹|rs\.?|inr)?\s*\d"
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
        "pay",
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


_NON_NAME_QUERY_TOKENS = _GENERIC_CUSTOMER_QUERY_STOPWORDS | frozenset(
    {
        "he", "him", "his", "she", "her", "hers", "they", "them", "their",
        "this", "that", "same", "previous", "selected", "current", "did", "does", "do",
        "when", "where", "who", "which", "why", "and", "or", "about", "in", "on", "at", "to", "from",
        "compare", "comparison", "with", "versus", "vs", "period", "periods", "had", "has", "have",
        "higher", "lower", "more", "less", "difference", "percent", "percentage", "instead",
        "rupees", "rupee", "rupaye", "rupayalu", "rubai", "rupayi", "rs", "inr", "paise",
        "udhaar", "udhar", "baaki", "baakki", "owed", "collect", "collected", "received", "vasool",
        "kal", "aaj", "ninna", "netru", "ninne", "days", "day", "next", "top", "only",
        "above", "below", "between", "settled", "include", "now", "also", "then", "yet",
        "usne", "uska", "uski", "uske", "unhone", "unka", "unki", "unke", "unhe", "use", "wo", "woh", "vah",
        "is", "grahak", "us", "yeh", "athanu", "atanu", "aayana", "aame", "tanu", "vaaru", "ee", "aa", "ade",
        "avar", "avan", "aval", "avanga", "intha", "antha", "athe", "avaru", "avanu", "avalu", "grahaka",
        "ka", "ki", "ke", "ne", "ko", "se", "gurinchi", "pathi", "bagge", "kanna", "ekkuva", "takkuva",
        "kitna", "kitne", "entha", "evvalavu", "eshtu", "kab", "epudu", "eppo", "yaavaga", "aakhri", "baar",
        "diye", "diya", "ichada", "koduthaar", "kottaru", "unnadu", "vaithullaar", "ulisikondiddare",
        "cheppu", "chupinchu", "batao", "dikhao", "torisi", "kaattu", "kya", "hai", "hain", "tha", "the",
        "aachu", "chesadu", "chesanu", "sangrahiside", "hana", "panam", "kadaisiya", "koneya", "sala",
        "उसने", "उसका", "उसकी", "उसके", "उन्होंने", "उनका", "उनकी", "उन्हें", "उसे", "वह", "इस", "उस", "ग्राहक",
        "कितना", "कितने", "कब", "क्या", "है", "बकाया", "रुपये", "दिए", "बताओ", "कल", "आज",
        "అతను", "అతని", "ఆమె", "ఆయన", "వారు", "ఈ", "ఆ", "కస్టమర్", "ఎంత", "బాకీ", "నిన్న", "ఈరోజు",
        "அவர்", "அவன்", "அவள்", "அவர்கள்", "இந்த", "அந்த", "வாடிக்கையாளர்", "எவ்வளவு", "பாக்கி", "நேற்று", "இன்று",
        "ಅವರು", "ಅವನು", "ಅವಳು", "ಈ", "ಆ", "ಗ್ರಾಹಕ", "ಎಷ್ಟು", "ಬಾಕಿ", "ನಿನ್ನೆ", "ಇಂದು",
    }
)


_CONTEXTUAL_MUTATION_ACTION_TOKENS = frozenset(
    {
        "add",
        "record",
        "create",
        "enter",
        "credit",
        "payment",
        "repayment",
        "paid",
        "pay",
        "gave",
        "give",
        "received",
        "udhaar",
        "udhar",
        "baaki",
        "entry",
        "note",
        "jodo",
        "likho",
        "jama",
        "cheyi",
        "seyyi",
        "maadu",
    }
)


def _uses_contextual_customer_reference(low: str) -> bool:
    return has_pronoun_reference(low)


def _has_unmatched_customer_name(raw: str, *, extra_allowed: frozenset[str] = frozenset()) -> bool:
    """True if utterance contains a non-stopword token that could be an unknown customer name."""
    allowed = _NON_NAME_QUERY_TOKENS | extra_allowed
    tokens = re.findall(r"[A-Za-z\u0900-\u0d7f]+", raw.casefold())
    return any(tok not in allowed for tok in tokens)


def _is_generic_selected_customer_query(low: str) -> bool:
    """True only when the query omits a customer name (no unrecognized name tokens)."""
    tokens = re.findall(r"[a-zA-Z0-9\u0900-\u0d7f]+", low)
    if not tokens:
        return False
    return all(tok in _GENERIC_CUSTOMER_QUERY_STOPWORDS for tok in tokens)


def _match_customer_in_text(
    transcript: str,
    customer_rows: list[dict],
    selected_customer_id: Optional[int],
    *,
    context_customer_id: Optional[int] = None,
    allow_selected_for_ambiguous: bool = False,
    verified_candidate_ids: Optional[set[int]] = None,
) -> tuple[Optional[int], Optional[str], list[dict], bool]:
    """Match customer from transcript; return (id, name, matches, used_context)."""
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
    if len(exact_matches) == 0 and any("\u0900" <= ch <= "\u0cff" for ch in transcript):
        translit_tokens = [
            _transliterate_indic_token(re.sub(r"[,!?;:.\"'()\[\]{}।॥]+", "", tok))
            for tok in transcript.split()
        ]
        translit_text = normalize_name(" ".join(t for t in translit_tokens if t))
        if translit_text:
            for c in customer_rows:
                cname = str(c.get("name", ""))
                cnorm = str(c.get("normalized_name") or normalize_name(cname))
                if not cnorm:
                    continue
                if re.search(rf"(?<!\w){re.escape(cnorm)}(?!\w)", translit_text):
                    exact_matches.append(c)
        if len(exact_matches) == 0 and translit_tokens:
            _indic_query_stops = {
                "ka", "ki", "ke", "ko", "se", "me", "mein", "hai", "hain",
                "baki", "baaki", "bakaya", "bakaaya", "kitna", "kitne", "entha",
                "endi", "undi", "evvalavu", "pakki", "paakki", "eshtu", "khata",
                "khate", "udhar", "udhaar", "rupaye", "rupees", "paisa", "paise",
            }
            clean_toks = [
                normalize_name(t)
                for t in translit_tokens
                if len(normalize_name(t)) >= 3 and normalize_name(t) not in _indic_query_stops
            ]
            grams = list(clean_toks) + [
                f"{clean_toks[i]} {clean_toks[i + 1]}" for i in range(len(clean_toks) - 1)
            ]
            scored_indic: list[tuple[float, dict]] = []
            for c in customer_rows:
                cname = str(c.get("name", ""))
                cnorm = str(c.get("normalized_name") or normalize_name(cname))
                if not cnorm:
                    continue
                rec = _CustomerRecord(
                    id=int(c["id"]),
                    name=cname,
                    normalized_name=cnorm,
                    phone=c.get("phone"),
                    preferred_language=str(c.get("preferred_language") or "en-IN"),
                    balance_paise=int(c.get("balance_paise", 0)),
                )
                best = max((_score_customer(g, rec)[0] for g in grams), default=0.0)
                if best >= 0.76:
                    scored_indic.append((best, c))
            if scored_indic:
                scored_indic.sort(key=lambda x: -x[0])
                top_s = scored_indic[0][0]
                exact_matches = [c for s, c in scored_indic if (top_s - s) <= 0.05]

    if len(exact_matches) == 1:
        if allow_selected_for_ambiguous and selected_customer_id is not None:
            if int(exact_matches[0]["id"]) != selected_customer_id or (
                verified_candidate_ids is not None
                and int(exact_matches[0]["id"]) not in verified_candidate_ids
            ):
                return None, None, [], False
        return int(exact_matches[0]["id"]), str(exact_matches[0]["name"]), exact_matches, False
    if len(exact_matches) > 1:
        if allow_selected_for_ambiguous and selected_customer_id is not None:
            sel = next((c for c in exact_matches if int(c["id"]) == selected_customer_id), None)
            if sel is not None and (
                verified_candidate_ids is None or int(sel["id"]) in verified_candidate_ids
            ):
                return int(sel["id"]), str(sel["name"]), [sel], False
        return None, None, exact_matches, False

    # Never fall back to context or selected customer if an explicit unknown name is present
    if _has_unmatched_customer_name(transcript):
        return None, None, [], False

    if has_pronoun_reference(transcript) and context_customer_id is not None:
        ctx_cust = next((c for c in customer_rows if int(c["id"]) == context_customer_id), None)
        if ctx_cust is not None:
            return int(ctx_cust["id"]), str(ctx_cust["name"]), [ctx_cust], True

    if selected_customer_id is not None and (
        _uses_contextual_customer_reference(low) or _is_generic_selected_customer_query(low)
    ):
        sel = next((c for c in customer_rows if int(c["id"]) == selected_customer_id), None)
        if sel is not None:
            return int(sel["id"]), str(sel["name"]), [sel], False
    return None, None, [], False


def _extract_comparison_periods(low: str, context_period: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """Extract two compatible periods for deterministic financial comparison."""
    found: list[str] = []
    checks = (
        ("TODAY", ("today", "aaj", "आज", "eeroju", "eroju", "ఈరోజు", "indru", "இன்று", "indu", "ಇಂದು")),
        ("YESTERDAY", ("yesterday", "kal ", "कल", "ninna", "నిన్న", "netru", "நேற்று", "ninne", "ನಿನ್ನೆ")),
        ("THIS_WEEK", ("this week", "is hafte", "इस हफ्ते", "ee vaaram")),
        ("LAST_WEEK", ("last week", "pichle hafte", "पिछले हफ्ते", "gatha vaaram")),
        ("THIS_MONTH", ("this month", "is mahine", "इस महीने", "ee nela")),
        ("LAST_MONTH", ("last month", "pichle mahine", "पिछले महीने", "gatha nela")),
    )
    positions: list[tuple[int, str]] = []
    for p_code, keys in checks:
        for k in keys:
            idx = low.find(k)
            if idx >= 0:
                positions.append((idx, p_code))
                break
    positions.sort(key=lambda x: x[0])
    for _, p_code in positions:
        if p_code not in found:
            found.append(p_code)
    if len(found) >= 2:
        return found[0], found[1]
    if len(found) == 1 and context_period and context_period != found[0] and context_period in {
        "TODAY", "YESTERDAY", "THIS_WEEK", "LAST_WEEK", "THIS_MONTH", "LAST_MONTH"
    }:
        return context_period, found[0]
    if any(k in low for k in ("which period", "how much more", "percentage difference", "percent difference")):
        if context_period == "THIS_WEEK":
            return "THIS_WEEK", "LAST_WEEK"
        if context_period == "THIS_MONTH":
            return "THIS_MONTH", "LAST_MONTH"
        return "TODAY", "YESTERDAY"
    return None, None


def _is_short_follow_up(low: str) -> bool:
    return bool(
        re.match(r"^(?:what about|how about|and|now show|now|what of)\b", low)
        or re.search(r"\b(?:ka|ki|gurinchi|pathi|bagge)\s*[?.!]*$", low)
    )


def resolve_contextual_mutation(
    transcript: str,
    customer_rows: list[dict],
    context: Optional[VerifiedConversationContext],
) -> tuple[Optional[dict], Optional[str]]:
    """If utterance is a pronoun-based credit/payment command, return (resolved_customer_row, error_reason).

    Rejects ambiguous repeats ('Do it again', 'Same amount', 'Pay him'), conflicting multi-op commands,
    malformed/negative amounts, unknown named customers, and contextual reversals.
    """
    raw = (transcript or "").strip()
    low = raw.casefold()
    if _AMBIGUOUS_REPEAT_PATTERNS.match(raw):
        return None, "ambiguous_mutation"
    if any(w in low for w in ("reverse", "undo", "cancel last")) and has_pronoun_reference(raw):
        return None, "contextual_reversal_not_supported"
    if not has_pronoun_reference(raw):
        return None, None
    amounts, has_malformed = _extract_amounts_paise(raw)
    if has_malformed:
        return None, "invalid_amount"
    if _has_unmatched_customer_name(raw, extra_allowed=_CONTEXTUAL_MUTATION_ACTION_TOKENS):
        return None, "unknown_customer"
    if context is None or context.customer_id is None:
        return None, "missing_customer_context"
    cust = next((c for c in customer_rows if int(c["id"]) == context.customer_id), None)
    if cust is None:
        return None, "missing_customer_context"
    if not amounts or amounts[0] <= 0:
        return None, "missing_amount"
    has_credit_kw = bool(re.search(r"\b(credit|udhaar|udhar|baaki)\b", low))
    has_pay_kw = bool(re.search(r"\b(payment|repayment|paid|pay|received|jama)\b", low))
    if len(amounts) != 1 or (has_credit_kw and has_pay_kw):
        return None, "ambiguous_mutation"
    return cust, None


def _replace_word_numbers(low: str) -> str:
    word_nums = {
        "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
        "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
    }
    out = low
    for w, d in word_nums.items():
        out = re.sub(rf"\b{w}\b", d, out)
    return out


def classify_financial_query(
    transcript: str,
    language: str,
    customer_rows: list[dict],
    selected_customer_id: Optional[int] = None,
    *,
    context: Optional[VerifiedConversationContext] = None,
    context_expired: bool = False,
    allow_selected_for_ambiguous: bool = False,
    verified_candidate_ids: Optional[set[int]] = None,
) -> ParsedFinancialQuery:
    """Deterministically classify a financial enquiry or guidance question with optional context."""
    lang = normalize_speech_language(language)
    raw = (transcript or "").strip()
    low = _replace_word_numbers(raw.casefold())

    # Reject raw SQL / injection-like input cleanly
    if re.search(r"(;\s*(?:drop|delete|insert|update|select)|--|/\*|\bunion\s+select\b)", low):
        return ParsedFinancialQuery(intent="UNSUPPORTED_QUERY", language=lang)

    if _AMBIGUOUS_REPEAT_PATTERNS.match(raw) or _HYPOTHETICAL_OR_QUOTED_RE.search(raw):
        return ParsedFinancialQuery(
            intent="CLARIFICATION_NEEDED",
            language=lang,
            clarification_reason="ambiguous_question_or_command",
        )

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

    # Period comparison queries (deterministic backend calculation)
    if any(k in low for k in _COMPARE_TRIGGERS):
        p1, p2 = _extract_comparison_periods(low, context.last_period if context else None)
        if p1 and p2 and p1 != p2:
            focus: Literal["ALL", "CREDIT", "PAYMENT"] = "PAYMENT"
            if any(w in low for w in ("credit", "udhaar", "udhar", "baaki", "gave", "lent")):
                focus = "CREDIT"
            elif context and context.last_focus in ("PAYMENT", "CREDIT"):
                focus = context.last_focus  # type: ignore[assignment]
            return ParsedFinancialQuery(
                intent="COMPARE_PERIODS",
                language=lang,
                compare_period_1=p1,
                compare_period_2=p2,
                focus=focus,
                used_context=bool(context and (p1 == context.last_period or p2 == context.last_period)),
            )
        return ParsedFinancialQuery(
            intent="CLARIFICATION_NEEDED",
            language=lang,
            clarification_reason="invalid_comparison_periods",
        )

    # Check explicit "Did Ramesh pay 500?" or 5-language verification questions -> clarification
    stripped_no_q = low.rstrip("?.! ").strip()
    is_yes_no_question = bool(re.match(r"^(?:did|kya|क्या)\b", low)) or any(
        stripped_no_q.endswith(end) for end in _QUESTION_ENDINGS
    )
    if is_yes_no_question and not any(
        w in low for w in ("how much", "kitna", "entha", "evvalavu", "eshtu", "when", "kab", "epudu", "eppo", "yaavaga")
    ):
        return ParsedFinancialQuery(
            intent="CLARIFICATION_NEEDED",
            language=lang,
            clarification_reason="ambiguous_question_or_command",
        )

    cust_id, cust_name, cust_matches, used_cust_ctx = _match_customer_in_text(
        raw,
        customer_rows,
        selected_customer_id,
        context_customer_id=context.customer_id if context else None,
        allow_selected_for_ambiguous=allow_selected_for_ambiguous,
        verified_candidate_ids=verified_candidate_ids,
    )
    if len(cust_matches) > 1:
        return ParsedFinancialQuery(
            intent="CLARIFICATION_NEEDED",
            language=lang,
            clarification_reason="ambiguous_customer",
            matched_candidates=tuple(cust_matches),
        )

    # If user used a pronoun/contextual reference and context expired or was missing -> clarify
    if cust_id is None and has_pronoun_reference(raw) and not _has_unmatched_customer_name(raw):
        return ParsedFinancialQuery(
            intent="CLARIFICATION_NEEDED",
            language=lang,
            clarification_reason="context_expired" if context_expired else "unknown_customer",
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
            used_context=bool(context and "instead" in low),
        )
    if any(w in low for w in _LOWEST_WORDS):
        return ParsedFinancialQuery(intent="LOWEST_POSITIVE_DUE", language=lang, limit=1)
    if any(w in low for w in _HIGHEST_WORDS):
        return ParsedFinancialQuery(intent="HIGHEST_DUE", language=lang, limit=1)

    # D. Individual customer enquiries (when customer matched)
    if cust_id is not None:
        m_hist_lim = re.search(r"\blast\s+(\d{1,2})\s+transactions?\b", low)
        hist_lim = max(1, min(20, int(m_hist_lim.group(1)))) if m_hist_lim else 10
        if period is not None:
            return ParsedFinancialQuery(
                intent="CUSTOMER_DATE_RANGE_TX",
                language=lang,
                customer_query=cust_name,
                resolved_customer_id=cust_id,
                period=period,
                n_days=n_days,
                start_date=s_date,
                end_date=e_date,
                limit=hist_lim,
                used_context=used_cust_ctx,
            )
        if any(k in low for k in ("last credit", "latest credit", "recent credit")):
            return ParsedFinancialQuery(
                intent="CUSTOMER_LAST_CREDIT",
                language=lang,
                customer_query=cust_name,
                resolved_customer_id=cust_id,
                used_context=used_cust_ctx,
            )
        if any(
            k in low
            for k in (
                "last payment", "last repayment", "latest payment", "latest repayment",
                "last pay", "aakhri baar", "eppudu chesadu", "kadaisiya", "koneya sala",
            )
        ):
            return ParsedFinancialQuery(
                intent="CUSTOMER_LAST_PAYMENT",
                language=lang,
                customer_query=cust_name,
                resolved_customer_id=cust_id,
                used_context=used_cust_ctx,
            )
        if any(k in low for k in ("last transaction", "latest transaction")):
            return ParsedFinancialQuery(
                intent="CUSTOMER_LAST_TX",
                language=lang,
                customer_query=cust_name,
                resolved_customer_id=cust_id,
                used_context=used_cust_ctx,
            )
        if any(k in low for k in ("how many transactions", "transaction count")):
            return ParsedFinancialQuery(
                intent="CUSTOMER_TX_COUNT",
                language=lang,
                customer_query=cust_name,
                resolved_customer_id=cust_id,
                used_context=used_cust_ctx,
            )
        if any(k in low for k in ("status", "archived", "active")):
            return ParsedFinancialQuery(
                intent="CUSTOMER_STATUS",
                language=lang,
                customer_query=cust_name,
                resolved_customer_id=cust_id,
                used_context=used_cust_ctx,
            )
        if any(k in low for k in ("total credit", "did i give", "credit did i give")):
            return ParsedFinancialQuery(
                intent="CUSTOMER_TOTAL_CREDIT",
                language=lang,
                customer_query=cust_name,
                resolved_customer_id=cust_id,
                used_context=used_cust_ctx,
            )
        if any(k in low for k in ("total repaid", "total payment", "paid so far")) or re.search(
            r"how much did .* pay", low
        ):
            return ParsedFinancialQuery(
                intent="CUSTOMER_TOTAL_REPAID",
                language=lang,
                customer_query=cust_name,
                resolved_customer_id=cust_id,
                used_context=used_cust_ctx,
            )
        if any(k in low for k in ("history", "transactions", "passbook", "statement")):
            return ParsedFinancialQuery(
                intent="CUSTOMER_HISTORY",
                language=lang,
                customer_query=cust_name,
                resolved_customer_id=cust_id,
                limit=hist_lim,
                used_context=used_cust_ctx,
            )
        # Explicit customer override follow-up ("What about Suresh?", "Now show Lakshmi's") -> reuse metric!
        if (
            not used_cust_ctx
            and context is not None
            and context.last_intent
            in {
                "CUSTOMER_BALANCE",
                "CUSTOMER_LAST_PAYMENT",
                "CUSTOMER_LAST_CREDIT",
                "CUSTOMER_LAST_TX",
                "CUSTOMER_HISTORY",
                "CUSTOMER_TX_COUNT",
                "CUSTOMER_TOTAL_CREDIT",
                "CUSTOMER_TOTAL_REPAID",
                "CUSTOMER_STATUS",
            }
            and (_is_short_follow_up(low) or len(raw.split()) <= 4)
        ):
            return ParsedFinancialQuery(
                intent=context.last_intent,  # type: ignore[arg-type]
                language=lang,
                customer_query=cust_name,
                resolved_customer_id=cust_id,
                limit=context.last_limit,
                used_context=True,
            )
        return ParsedFinancialQuery(
            intent="CUSTOMER_BALANCE",
            language=lang,
            customer_query=cust_name,
            resolved_customer_id=cust_id,
            used_context=used_cust_ctx,
        )

    # C. Date-based activity (shop-wide) + Date continuity from context
    if period is not None:
        focus_val: Literal["ALL", "CREDIT", "PAYMENT"] = "ALL"
        used_date_ctx = False
        if any(w in low for w in _COLLECTION_QUERY_WORDS + ("repayment", "payment", "paid")):
            focus_val = "PAYMENT"
        elif any(w in low for w in ("credit", "udhaar", "udhar", "baaki", "gave", "lent")):
            focus_val = "CREDIT"
        elif context is not None and _is_short_follow_up(low):
            if context.last_intent == "DATE_ACTIVITY" and context.last_focus in ("ALL", "CREDIT", "PAYMENT"):
                focus_val = context.last_focus  # type: ignore[assignment]
                used_date_ctx = True
            elif context.last_intent in ("APP_GUIDANCE", "CUSTOMER_COUNTS", "SETTLED_CUSTOMERS"):
                return ParsedFinancialQuery(
                    intent="CLARIFICATION_NEEDED",
                    language=lang,
                    clarification_reason="incompatible_followup",
                )
        elif context_expired and _is_short_follow_up(low):
            return ParsedFinancialQuery(
                intent="CLARIFICATION_NEEDED",
                language=lang,
                clarification_reason="context_expired",
            )
        return ParsedFinancialQuery(
            intent="DATE_ACTIVITY",
            language=lang,
            period=period,
            n_days=n_days,
            start_date=s_date,
            end_date=e_date,
            focus=focus_val,
            used_context=used_date_ctx,
        )

    # A. Shop overview & counts
    if any(k in low for k in ("how many customers", "customer count", "total customers", "active customers", "archived customers")):
        return ParsedFinancialQuery(intent="CUSTOMER_COUNTS", language=lang)
    if any(k in low for k in ("total credit", "total repayment", "total collected", "shop summary", "overview")):
        return ParsedFinancialQuery(intent="SHOP_OVERVIEW", language=lang)
    if any(k in low for k in ("total outstanding", "total due", "total pending", "how much is owed", "kitna baaki")):
        return ParsedFinancialQuery(intent="TOTAL_OUTSTANDING", language=lang)

    if _is_short_follow_up(low) or any(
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


def localize_period_label(label: str, lang: str) -> str:
    """Return a localized period label for display and spoken replies."""
    l = normalize_speech_language(lang)
    mapping = {
        "Today": {
            "en-IN": "Today",
            "hi-IN": "आज",
            "te-IN": "ఈరోజు",
            "ta-IN": "இன்று",
            "kn-IN": "ಇಂದು",
        },
        "Yesterday": {
            "en-IN": "Yesterday",
            "hi-IN": "कल",
            "te-IN": "నిన్న",
            "ta-IN": "நேற்று",
            "kn-IN": "ನಿನ್ನೆ",
        },
        "This Week": {
            "en-IN": "This Week",
            "hi-IN": "इस सप्ताह",
            "te-IN": "ఈ వారం",
            "ta-IN": "இந்த வாரம்",
            "kn-IN": "ಈ ವಾರ",
        },
        "Last Week": {
            "en-IN": "Last Week",
            "hi-IN": "पिछला सप्ताह",
            "te-IN": "గత వారం",
            "ta-IN": "கடந்த வாரம்",
            "kn-IN": "ಕಳೆದ ವಾರ",
        },
        "This Month": {
            "en-IN": "This Month",
            "hi-IN": "इस महीने",
            "te-IN": "ఈ నెల",
            "ta-IN": "இந்த மாதம்",
            "kn-IN": "ಈ ತಿಂಗಳು",
        },
        "Last Month": {
            "en-IN": "Last Month",
            "hi-IN": "पिछला महीना",
            "te-IN": "గత నెల",
            "ta-IN": "கடந்த மாதம்",
            "kn-IN": "ಕಳೆದ ತಿಂಗಳು",
        },
    }
    return mapping.get(label, {}).get(l, label)


def build_clarification_result(lang: str, reason: str) -> R3StructuredQueryResult:
    """Return a localized clarification response without any executable confirmation token."""
    l = normalize_speech_language(lang)
    msgs: dict[str, dict[str, str]] = {
        "context_expired": {
            "en-IN": "Your previous customer context has expired. Please name the customer again.",
            "hi-IN": "आपका पिछला ग्राहक संदर्भ समाप्त हो गया है। कृपया ग्राहक का नाम फिर से बताएं।",
            "te-IN": "మీ మునుపటి కస్టమర్ సందర్భం గడువు ముగిసింది. దయచేసి కస్టమర్ పేరు మళ్ళీ చెప్పండి.",
            "ta-IN": "முந்தைய வாடிக்கையாளர் சூழல் காலாவதியானது. தயவுசெய்து வாடிக்கையாளர் பெயரை மீண்டும் கூறவும்.",
            "kn-IN": "ನಿಮ್ಮ ಹಿಂದಿನ ಗ್ರಾಹಕರ ಸಂದರ್ಭ ಅವಧಿ ಮುಗಿದಿದೆ. ದಯವಿಟ್ಟು ಗ್ರಾಹಕರ ಹೆಸರನ್ನು ಮತ್ತೆ ಹೇಳಿ.",
        },
        "unknown_customer": {
            "en-IN": "Please specify which customer you mean.",
            "hi-IN": "कृपया स्पष्ट करें कि आप किस ग्राहक के बारे में पूछ रहे हैं।",
            "te-IN": "దయచేసి మీరు ఏ కస్టమర్ గురించి అడుగుతున్నారో చెప్పండి.",
            "ta-IN": "நீங்கள் எந்த வாடிக்கையாளரைப் பற்றி கேட்கிறீர்கள் என்பதைத் தெரிவிக்கவும்.",
            "kn-IN": "ನೀವು ಯಾವ ಗ್ರಾಹಕರ ಬಗ್ಗೆ ಕೇಳುತ್ತಿದ್ದೀರಿ ಎಂದು ದಯವಿಟ್ಟು ಸ್ಪಷ್ಟಪಡಿಸಿ.",
        },
        "ambiguous_customer": {
            "en-IN": "Multiple customers match that name. Please specify the full customer name.",
            "hi-IN": "इस नाम के कई ग्राहक मिले हैं। कृपया पूरा नाम बताएं।",
            "te-IN": "ఈ పేరుతో ఒకటి కంటే ఎక్కువ మంది కస్టమర్లు ఉన్నారు. దయచేసి పూర్తి పేరు చెప్పండి.",
            "ta-IN": "இந்த பெயரில் பல வாடிக்கையாளர்கள் உள்ளனர். முழு பெயரைக் கூறவும்.",
            "kn-IN": "ಈ ಹೆಸರಿನಲ್ಲಿ ಹಲವು ಗ್ರಾಹಕರು ಇದ್ದಾರೆ. ದಯವಿಟ್ಟು ಪೂರ್ಣ ಹೆಸರನ್ನು ಹೇಳಿ.",
        },
        "tied_top_customer": {
            "en-IN": "Multiple customers share the top balance. Please name the customer you want to check.",
            "hi-IN": "कई ग्राहकों का बकाया बराबर है। कृपया ग्राहक का नाम बताएं।",
            "te-IN": "అత్యధిక బాకీలో ఒకరి కంటే ఎక్కువ మంది ఉన్నారు. దయచేసి కస్టమర్ పేరు చెప్పండి.",
            "ta-IN": "அதிக பாக்கியில் பல வாடிக்கையாளர்கள் உள்ளனர். வாடிக்கையாளர் பெயரைக் கூறவும்.",
            "kn-IN": "ಅತಿ ಹೆಚ್ಚು ಬಾಕಿಯಲ್ಲಿ ಹಲವು ಗ್ರಾಹಕರು ಸಮನಾಗಿದ್ದಾರೆ. ದಯವಿಟ್ಟು ಗ್ರಾಹಕರ ಹೆಸರು ಹೇಳಿ.",
        },
        "invalid_amount": {
            "en-IN": "Please enter or speak a valid positive amount in rupees.",
            "hi-IN": "कृपया रुपये में एक सही सकारात्मक राशि बताएं।",
            "te-IN": "దయచేసి రూపాయలలో సరైన మొత్తాన్ని చెప్పండి.",
            "ta-IN": "தயவுசெய்து ரூபாயில் சரியான தொகையைக் கூறவும்.",
            "kn-IN": "ದಯವಿಟ್ಟು ರೂಪಾಯಿಗಳಲ್ಲಿ ಸರಿಯಾದ ಮೊತ್ತವನ್ನು ಹೇಳಿ.",
        },
        "ambiguous_question_or_command": {
            "en-IN": "Please confirm whether you want to check a balance or record a specific amount.",
            "hi-IN": "कृपया स्पष्ट करें कि आप बकाया देखना चाहते हैं या कोई राशि दर्ज करना चाहते हैं।",
            "te-IN": "మీరు బాకీ చూడాలనుకుంటున్నారా లేదా కొత్త ఎంట్రీ నమోదు చేయాలనుకుంటున్నారా స్పష్టం చేయండి.",
            "ta-IN": "நீங்கள் பாக்கியை பார்க்க விரும்புகிறீர்களா அல்லது புதிய பதிவை சேர்க்க விரும்புகிறீர்களா என்பதைத் தெரிவிக்கவும்.",
            "kn-IN": "ನೀವು ಬಾಕಿ ಪರಿಶೀಲಿಸಲು ಬಯಸುತ್ತೀರಾ ಅಥವಾ ಹೊಸ ಮೊತ್ತವನ್ನು ದಾಖಲಿಸಲು ಬಯಸುತ್ತೀರಾ ಎಂದು ಸ್ಪಷ್ಟಪಡಿಸಿ.",
        },
    }
    text = msgs.get(reason, msgs["unknown_customer"]).get(l, msgs["unknown_customer"]["en-IN"])
    headlines = {
        "en-IN": "Clarification Needed",
        "hi-IN": "स्पष्टीकरण आवश्यक",
        "te-IN": "స్పష్టత అవసరం",
        "ta-IN": "விளக்கம் தேவை",
        "kn-IN": "ಸ್ಪಷ್ಟೀಕರಣ ಅಗತ್ಯವಿದೆ",
    }
    return R3StructuredQueryResult(
        query_intent="CLARIFICATION_NEEDED",
        result_kind="clarification",
        headline=headlines.get(l, headlines["en-IN"]),
        text_reply=text,
        spoken_reply=text,
        applied_filters={"reason": reason, "language": l},
    )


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
