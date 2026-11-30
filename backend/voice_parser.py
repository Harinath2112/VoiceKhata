"""Deterministic multilingual voice transcript parser for VoiceKhata.

Supports English, Hinglish (Romanized + Devanagari), and Tenglish (Romanized +
Telugu script) without requiring any external LLM or API keys.

Important safety invariant: This parser NEVER writes to the database. It returns
a structured draft (`VoiceParseResponse`) requiring explicit merchant confirmation.
"""

from __future__ import annotations

import re
import sqlite3
import uuid
from dataclasses import dataclass
from difflib import SequenceMatcher
from decimal import Decimal
from typing import TYPE_CHECKING, Iterable, Optional

from .models import TransactionType, VoiceIntent, format_inr, normalize_name, paise_to_rupees_str, rupees_to_paise
from .schemas import CandidateCustomer, ParsedDraft, VoiceParseResponse

if TYPE_CHECKING:
    from .schemas import DashboardSummary

# Indic digit translation (Devanagari & Telugu -> ASCII)
_INDIC_DIGITS = str.maketrans("०१२३४५६७८९౦౧౨౩౪౫౬౭౮౯", "01234567890123456789")

# Direct script keyword replacements before phonetic transliteration
_SCRIPT_PHRASE_MAP: dict[str, str] = {
    # Hindi (Devanagari)
    "रुपये": "rupees",
    "रुपए": "rupees",
    "रुपया": "rupees",
    "खाते": "khate",
    "खाता": "khata",
    "अकाउंट": "account",
    "उधार": "udhar",
    "जोड़ो": "jodo",
    "जोड़ो": "jodo",
    "लिखो": "likho",
    "डालो": "dalo",
    "जमा": "jama",
    "दिए": "diye",
    "दिया": "diya",
    "मिले": "mile",
    "वापस": "wapas",
    "कम": "kam",
    "करो": "karo",
    "में": "mein",
    "के": "ke",
    "का": "ka",
    "की": "ki",
    "को": "ko",
    "ने": "ne",
    "से": "se",
    "कितना": "kitna",
    "बाकी": "baki",
    "बैलेंस": "balance",
    "बताओ": "batao",
    "हटाओ": "hatao",
    "डिलीट": "delete",
    "नया": "new",
    "रिमाइंडर": "reminder",
    "रद्द": "cancel",
    "रुको": "ruko",
    # Telugu script
    "రూపాయలు": "rupayalu",
    "రూపాయి": "rupees",
    "ఖాతాలో": "khata lo",
    "ఖాతా": "khata",
    "అకౌంట్": "account",
    "యాడ్": "add",
    "చెయ్యి": "cheyyi",
    "చేయి": "cheyyi",
    "వెయ్యి": "veyyi",
    "రాయి": "raayi",
    "ఇచ్చాడు": "icchadu",
    "ఇచ్చింది": "icchindi",
    "కట్టాడు": "kattadu",
    "కట్టింది": "kattindi",
    "వచ్చింది": "vachindi",
    "తగ్గించు": "tagginchu",
    "మైనస్": "minus",
    "లో": "lo",
    "కి": "ki",
    "ని": "ni",
    "నుంచి": "nunchi",
    "ఎంత": "entha",
    "బాకీ": "baki",
    "బ్యాలెన్స్": "balance",
    "చెప్పు": "cheppu",
    "చెప్పండి": "cheppu",
    "కస్టమర్": "customer",
    "డిలీట్": "delete",
    "తీసేయ్": "teeseseyi",
    "తీసేయి": "teeseseyi",
    "తొలగించు": "delete",
    "కొత్త": "new",
    "వద్దు": "vaddu",
    "ఆపు": "aapu",
}

# Lightweight phonetic maps for remaining Indic script words (e.g. customer names)
_DEVANAGARI_VOWELS = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo",
    "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "ऋ": "ri",
}
_DEVANAGARI_MATRAS = {
    "ा": "a", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo",
    "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ृ": "ri",
    "ं": "n", "ँ": "n", "ः": "h", "्": "",
}
_DEVANAGARI_CONSONANTS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "व": "v",
    "श": "sh", "ष": "sh", "स": "s", "ह": "h",
    "क़": "q", "ख़": "kh", "ग़": "g", "ज़": "z", "फ़": "f", "ड़": "d", "ढ़": "dh",
}

_TELUGU_VOWELS = {
    "అ": "a", "ఆ": "aa", "ఇ": "i", "ఈ": "ee", "ఉ": "u", "ఊ": "oo",
    "ఎ": "e", "ఏ": "e", "ఐ": "ai", "ఒ": "o", "ఓ": "o", "ఔ": "au",
}
_TELUGU_MATRAS = {
    "ా": "a", "ి": "i", "ీ": "ee", "ు": "u", "ూ": "oo",
    "ె": "e", "ే": "e", "ై": "ai", "ొ": "o", "ో": "o", "ౌ": "au",
    "ం": "m", "ః": "h", "్": "",
}
_TELUGU_CONSONANTS = {
    "క": "k", "ఖ": "kh", "గ": "g", "ఘ": "gh", "ఙ": "n",
    "చ": "ch", "ఛ": "chh", "జ": "j", "ఝ": "jh", "ఞ": "n",
    "ట": "t", "ఠ": "th", "డ": "d", "ఢ": "dh", "ణ": "n",
    "త": "t", "థ": "th", "ద": "d", "ధ": "dh", "న": "n",
    "ప": "p", "ఫ": "ph", "బ": "b", "భ": "bh", "మ": "m",
    "య": "y", "ర": "r", "ల": "l", "ళ": "l", "వ": "v",
    "శ": "sh", "ష": "sh", "స": "s", "హ": "h",
}

_CANCEL_WORDS = {
    "cancel", "stop", "abort", "nevermind", "discard",
    "ruko", "chhodo", "vaddu", "aapu", "apeyyi",
}
_CANCEL_PHRASES = ("mat karo", "cancel karo", "cancel cheyyi", "cancel chey")

_DELETE_WORDS = {
    "remove", "delete", "erase", "drop",
    "hatao", "hata", "nikalo", "nikal", "mitao",
    "teeseseyi", "teeseyi",
}

_REMINDER_WORDS = {
    "reminder", "reminders", "remind", "notify",
}

_SUMMARY_WORDS = {
    "all", "total", "overall", "summary", "shop", "store",
    "sab", "sabka", "poora", "kul", "motham", "anthaa", "antha",
}

_BALANCE_WORDS = {
    "balance", "balances", "status", "check", "kitna", "baaki", "baki",
    "entha", "enta", "batao", "cheppu", "cheppandi", "show", "dues", "pending",
    "owe", "owes", "owed", "remaining", "details", "history", "passbook",
}

_CREDIT_WORDS = {
    "add", "added", "credit", "udhar", "udhaar", "due", "debit", "charge",
    "lend", "lent", "jodo", "jod", "likho", "likh", "daalo", "dalo",
    "cheyyi", "chey", "veyyi", "eyyi", "raayi", "rayi", "kottu",
}

_PAYMENT_WORDS = {
    "paid", "pay", "payment", "received", "receive", "collect", "collected",
    "deduct", "deducted", "minus", "subtract", "reduce", "less", "settle", "settled",
    "jama", "diye", "diya", "mile", "mila", "wapas", "kam", "ghatao",
    "icchadu", "ichadu", "icchindi", "ichindi", "kattadu", "kattindi",
    "vachindi", "chesadu", "chesindi", "tagginchu", "teeyyi", "vasool",
}

_TE_MARKERS = {
    "lo", "ni", "nunchi", "nuddi", "cheyyi", "chey", "veyyi", "eyyi", "raayi", "rayi",
    "icchadu", "ichadu", "icchindi", "ichindi", "kattadu", "kattindi",
    "vachindi", "chesadu", "chesindi", "tagginchu", "teeyyi", "teeseseyi", "teeseyi",
    "rupayalu", "entha", "cheppu", "cheppandi", "vaddu", "aapu", "apeyyi", "kosam",
    "motham", "kotha",
}

_HI_MARKERS = {
    "ke", "ka", "ki", "ko", "ne", "se", "mein", "me", "karo", "jodo", "jod",
    "likho", "likh", "daalo", "dalo", "jama", "diye", "diya", "mile", "mila",
    "wapas", "kam", "ghatao", "rupaye", "khate", "udhar", "udhaar", "kitna",
    "batao", "ruko", "baaki", "liye", "hatao", "nikalo", "banao", "sabka",
}

_STOPWORDS = (
    _CANCEL_WORDS
    | _DELETE_WORDS
    | _REMINDER_WORDS
    | _SUMMARY_WORDS
    | _BALANCE_WORDS
    | _CREDIT_WORDS
    | _PAYMENT_WORDS
    | {
        "rupee", "rupees", "rs", "inr", "rupaye", "rupayalu", "paisa", "paise",
        "khata", "khate", "khaata", "khatas", "account", "accounts", "acct", "ledger",
        "bill", "amount", "money", "cash", "upi", "paytm", "phonepe", "gpay",
        "ke", "ka", "ki", "ko", "ne", "se", "mein", "me", "lo", "ni", "nunchi", "nuddi",
        "to", "from", "for", "in", "on", "at", "of", "the", "a", "an", "and", "or",
        "karo", "do", "does", "did", "de", "is", "are", "was", "were", "am", "be",
        "tell", "say", "speak", "get", "find", "search", "open", "view", "see",
        "what", "whats", "how", "much", "many", "who", "whose", "which", "about",
        "my", "your", "his", "her", "their", "our", "this", "that", "there", "here",
        "customer", "costomer", "customers", "costomers", "user", "person", "client",
        "new", "create", "make", "register", "banao", "kholo", "naya", "nayi", "kotha",
        "phone", "mobile", "number", "no", "clear", "today", "monthly", "send",
        "please", "pls", "kindly", "just", "only", "now", "hey", "hi", "hello",
        "bro", "bhai", "bhaiya", "ji", "garu", "anna", "akka", "sir", "madam",
        "gave", "give", "take", "took", "put", "entry", "record", "note", "item",
        "mat", "liye", "kosam", "khatalo", "gurinchi", "voicekhata", "grahak",
    }
)

_NUMBER_WORDS: dict[str, int] = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    "hundred": 100, "thousand": 1000,
    # Hindi common spoken numbers
    "ek": 1, "do": 2, "teen": 3, "char": 4, "paanch": 5, "panch": 5,
    "das": 10, "bees": 20, "pachas": 50, "sau": 100, "hazaar": 1000, "hazar": 1000,
    # Telugu common spoken numbers (note: veyyi is handled carefully only with prefix)
    "oka": 1, "rendu": 2, "moodu": 3, "nalugu": 4, "aidu": 5,
    "padi": 10, "iravai": 20, "yaabhai": 50, "vanda": 100, "vandalu": 100,
}


@dataclass(frozen=True)
class _CustomerRecord:
    id: int
    name: str
    normalized_name: str
    phone: Optional[str]
    preferred_language: str
    balance_paise: int


def _transliterate_indic_token(token: str) -> str:
    """Convert Devanagari or Telugu script word into approximate Latin characters."""
    if not any("\u0900" <= ch <= "\u097f" or "\u0c00" <= ch <= "\u0c7f" for ch in token):
        return token

    out: list[str] = []
    chars = list(token)
    i = 0
    while i < len(chars):
        ch = chars[i]
        nxt = chars[i + 1] if i + 1 < len(chars) else ""

        if ch in _DEVANAGARI_VOWELS:
            out.append(_DEVANAGARI_VOWELS[ch])
        elif ch in _DEVANAGARI_CONSONANTS:
            out.append(_DEVANAGARI_CONSONANTS[ch])
            if nxt not in _DEVANAGARI_MATRAS and i < len(chars) - 1:
                out.append("a")
        elif ch in _DEVANAGARI_MATRAS:
            out.append(_DEVANAGARI_MATRAS[ch])
        elif ch in _TELUGU_VOWELS:
            out.append(_TELUGU_VOWELS[ch])
        elif ch in _TELUGU_CONSONANTS:
            out.append(_TELUGU_CONSONANTS[ch])
            if nxt not in _TELUGU_MATRAS and i < len(chars) - 1:
                out.append("a")
        elif ch in _TELUGU_MATRAS:
            out.append(_TELUGU_MATRAS[ch])
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _normalize_transcript(raw: str) -> tuple[str, str]:
    """Normalize script digits, Indic keywords, and punctuation.

    Returns (normalized_text, script_lang_hint).
    """
    text = raw.translate(_INDIC_DIGITS).strip()
    script_hint = ""
    if any("\u0c00" <= ch <= "\u0c7f" for ch in text):
        script_hint = "te-IN"
    elif any("\u0900" <= ch <= "\u097f" for ch in text):
        script_hint = "hi-IN"

    # Strip thousand commas and isolate currency/punctuation without breaking Indic combining marks
    text = re.sub(r"(?<=\d),(?=\d)", "", text)
    text = re.sub(r"[₹]", " rs ", text)
    text = re.sub(r"(?<!\d)\.|(?<!\d)\.(?!\d)|\.(?!\d)", " ", text)
    text = re.sub(r"[,!?;:()\[\]{}\"'/\\]+", " ", text)

    mapped_tokens: list[str] = []
    for tok in text.split():
        if tok in _SCRIPT_PHRASE_MAP:
            mapped_tokens.extend(_SCRIPT_PHRASE_MAP[tok].split())
        else:
            mapped_tokens.append(_transliterate_indic_token(tok))

    joined = " ".join(mapped_tokens)
    joined = re.sub(r"\bkhatalo\b", "khata lo", joined, flags=re.IGNORECASE)
    joined = re.sub(r"[^\w\s.]", " ", joined)
    normalized = " ".join(tok for tok in joined.split() if tok)
    return normalized, script_hint


def _detect_language(tokens: list[str], default_lang: str, script_hint: str) -> str:
    """Infer whether transcript is en-IN, hi-IN, or te-IN."""
    if script_hint:
        return script_hint
    token_set = set(tokens)
    te_hits = len(token_set & _TE_MARKERS)
    hi_hits = len(token_set & _HI_MARKERS)
    if te_hits > hi_hits and te_hits > 0:
        return "te-IN"
    if hi_hits > te_hits and hi_hits > 0:
        return "hi-IN"
    return default_lang if default_lang in {"en-IN", "hi-IN", "te-IN"} else "en-IN"


def _extract_phone(normalized: str) -> tuple[Optional[str], str]:
    """Extract a 10-digit Indian mobile number before amount parsing."""
    match = re.search(r"\b(?:91\s*)?([6-9]\d{9})\b", normalized)
    if not match:
        return None, normalized
    digits = match.group(1)
    cleaned = (normalized[: match.start()] + " " + normalized[match.end() :]).strip()
    return f"+91 {digits[:5]} {digits[5:]}", " ".join(cleaned.split())


def _extract_amount_paise(normalized: str) -> tuple[Optional[int], str]:
    """Extract numeric amount in paise and return (amount_paise, text_without_amount)."""
    # Look for decimal or integer numbers (including comma-grouped in raw, already stripped)
    match = re.search(r"\b(\d+(?:\.\d{1,2})?)\b", normalized)
    if match:
        num_str = match.group(1)
        paise = rupees_to_paise(Decimal(num_str))
        cleaned = (normalized[: match.start()] + " " + normalized[match.end() :]).strip()
        cleaned = " ".join(cleaned.split())
        return (paise if paise > 0 else None), cleaned

    # Fallback: spoken number words when no numeric digits are present
    tokens = normalized.lower().split()
    total = 0
    current = 0
    matched_indices: set[int] = set()

    for idx, tok in enumerate(tokens):
        if tok in _NUMBER_WORDS:
            val = _NUMBER_WORDS[tok]
            matched_indices.add(idx)
            if val >= 100:
                current = (current or 1) * val
                if val >= 1000:
                    total += current
                    current = 0
            else:
                current += val
        elif total > 0 or current > 0:
            break

    total += current
    if total > 0:
        remaining = " ".join(t for i, t in enumerate(tokens) if i not in matched_indices)
        return total * 100, remaining

    return None, normalized


def _extract_note(text: str) -> tuple[str, str]:
    """Extract optional item/reason note after 'for ...', 'ke liye ...', 'kosam ...'."""
    patterns = [
        r"\b(?:ke\s+liye|kosam|for)\s+([a-z0-9\s]{2,40})$",
    ]
    for pat in patterns:
        m = re.search(pat, text, flags=re.IGNORECASE)
        if m:
            candidate_note = " ".join(m.group(1).strip().split())
            note_tokens = set(candidate_note.lower().split())
            if note_tokens & _STOPWORDS:
                continue
            stripped = (text[: m.start()] + " " + text[m.end() :]).strip()
            stripped = " ".join(stripped.split())
            # Do not steal a customer name after "for" if no other name token remains
            remaining_name_tokens = [
                tok
                for tok in stripped.split()
                if tok.lower() not in _STOPWORDS
                and tok.lower() not in _NUMBER_WORDS
                and not tok.isdigit()
            ]
            if not remaining_name_tokens:
                continue
            return candidate_note.title(), stripped
    return "", text


_CREATE_CUSTOMER_PHRASES = (
    "new customer",
    "new costomer",
    "add customer",
    "add new customer",
    "create customer",
    "new khata",
    "create khata",
    "naya customer",
    "naya khata",
    "kotha customer",
    "kotha khata",
    "register customer",
)


def _classify_intent(normalized: str, tokens: list[str], amount_paise: Optional[int]) -> VoiceIntent:
    """Determine intent deterministically from normalized tokens and phrase order."""
    lower = normalized.lower()
    token_set = set(tokens)

    if any(p in lower for p in _CANCEL_PHRASES) or (token_set & _CANCEL_WORDS):
        return VoiceIntent.CANCEL

    if amount_paise is None and any(p in lower for p in _CREATE_CUSTOMER_PHRASES):
        return VoiceIntent.CREATE_CUSTOMER

    delete_hits = len(token_set & _DELETE_WORDS)
    if delete_hits > 0:
        # "remove 100 from Suresh" is PAYMENT; "remove customer Suresh" / "remove Suresh" is DELETE_CUSTOMER
        if amount_paise is None or (token_set & {"customer", "costomer", "khata", "account"}):
            return VoiceIntent.DELETE_CUSTOMER
        return VoiceIntent.PAYMENT

    if amount_paise is None and (token_set & _REMINDER_WORDS) and not (token_set & _CREDIT_WORDS):
        return VoiceIntent.REMINDER_QUERY

    payment_hits = len(token_set & _PAYMENT_WORDS)
    credit_hits = len(token_set & _CREDIT_WORDS)
    balance_hits = len(token_set & _BALANCE_WORDS)
    summary_hits = len(token_set & _SUMMARY_WORDS)

    # Disambiguate English "gave"
    if "gave" in token_set:
        if re.search(r"\b(?:to|for)\b", lower):
            credit_hits += 1
        else:
            payment_hits += 1

    # "do" in Hindi ("udhar do") vs English
    if "udhar" in token_set or "udhaar" in token_set:
        credit_hits += 2

    if balance_hits > 0 and payment_hits == 0 and credit_hits == 0 and amount_paise is None:
        if summary_hits > 0:
            return VoiceIntent.SHOP_SUMMARY
        return VoiceIntent.BALANCE_QUERY

    if payment_hits > credit_hits:
        return VoiceIntent.PAYMENT
    if credit_hits > payment_hits:
        return VoiceIntent.CREDIT
    if credit_hits > 0 and payment_hits > 0:
        if token_set & {"payment", "paid", "jama", "received", "deduct", "minus"}:
            return VoiceIntent.PAYMENT
        return VoiceIntent.CREDIT

    if balance_hits > 0:
        return VoiceIntent.SHOP_SUMMARY if summary_hits > 0 else VoiceIntent.BALANCE_QUERY

    if summary_hits > 0 and amount_paise is None:
        return VoiceIntent.SHOP_SUMMARY

    return VoiceIntent.UNKNOWN


def _extract_customer_name(text_without_amount: str) -> Optional[str]:
    """Strip ledger keywords, verbs, and postpositions to isolate customer name."""
    raw_tokens = text_without_amount.split()
    kept: list[str] = []
    for tok in raw_tokens:
        low = tok.lower()
        if low in _STOPWORDS or low in _NUMBER_WORDS:
            continue
        if low.isdigit():
            continue
        kept.append(tok)

    if not kept:
        return None
    cleaned = " ".join(kept[:4])
    return cleaned.title()


def _score_customer(query_name: str, cust: _CustomerRecord) -> tuple[float, str]:
    """Compute similarity score between extracted name and existing customer."""
    q = normalize_name(query_name)
    c = cust.normalized_name
    if not q or not c:
        return 0.0, "empty"

    if q == c:
        return 1.0, "exact_match"

    c_tokens = c.split()
    q_tokens = q.split()

    if q_tokens == [c_tokens[0]]:
        return 0.90, "first_name_match"

    if all(qt in c_tokens for qt in q_tokens):
        return 0.88, "token_match"

    if c.startswith(q):
        return 0.85, "prefix_match"

    if q in c:
        return 0.78, "substring_match"

    seq_ratio = SequenceMatcher(None, q, c).ratio()
    first_ratio = SequenceMatcher(None, q_tokens[0], c_tokens[0]).ratio()
    best = max(seq_ratio, first_ratio * 0.92)
    return round(best, 3), "fuzzy_match"


def _build_tts_prompt(
    intent: VoiceIntent,
    language: str,
    customer_name: Optional[str],
    amount_display: Optional[str],
    needs_disambiguation: bool,
    is_new_customer: bool,
    matched_balance_display: Optional[str] = None,
    candidates: Optional[list[CandidateCustomer]] = None,
    dashboard_summary: Optional["DashboardSummary"] = None,
) -> str:
    """Create a clear, concise confirmation prompt for browser speechSynthesis."""
    if intent == VoiceIntent.CANCEL:
        return "Cancelled. No changes were saved to the ledger."

    if intent == VoiceIntent.SHOP_SUMMARY:
        if dashboard_summary is not None:
            return (
                f"{dashboard_summary.shop_name} has {dashboard_summary.total_receivable_display} "
                f"total pending credit across {dashboard_summary.customers_with_dues} of "
                f"{dashboard_summary.total_customers} customers."
            )
        return "Here is your shop balance summary."

    if intent == VoiceIntent.REMINDER_QUERY:
        if dashboard_summary is not None:
            return (
                f"You have {dashboard_summary.customers_with_dues} customers with pending dues "
                f"totaling {dashboard_summary.total_receivable_display}. Open Reminders to preview or copy messages."
            )
        return "Open the Reminders tab to preview monthly reminder messages."

    if intent == VoiceIntent.DELETE_CUSTOMER:
        if needs_disambiguation and customer_name:
            return f"Multiple customers match {customer_name}. Please select which customer to remove."
        if customer_name and matched_balance_display is not None:
            return (
                f"Confirm removing customer {customer_name} (current balance {matched_balance_display})? "
                "This also deletes their history."
            )
        if customer_name:
            return f"Could not find an existing customer named {customer_name} to remove."
        return "Please tell me which customer you want to remove."

    if intent == VoiceIntent.CREATE_CUSTOMER:
        if customer_name and not is_new_customer and matched_balance_display is not None:
            return f"{customer_name} already exists with balance {matched_balance_display}."
        if customer_name:
            return f"Confirm adding new customer {customer_name} to your khata?"
        return "Please tell me the new customer name."

    if intent == VoiceIntent.BALANCE_QUERY:
        if needs_disambiguation and candidates:
            parts = [f"{c.name} owes {c.balance_display}" for c in candidates[:3]]
            return f"Found {len(candidates)} matching customers: " + ", ".join(parts) + "."
        if customer_name and matched_balance_display is not None:
            return f"{customer_name} has an outstanding balance of {matched_balance_display}."
        if customer_name:
            return f"Could not find an existing khata for {customer_name}."
        if dashboard_summary is not None:
            return (
                f"Total pending credit across {dashboard_summary.customers_with_dues} customers is "
                f"{dashboard_summary.total_receivable_display}."
            )
        return "Please tell me the customer name to check their balance."

    if needs_disambiguation and customer_name:
        return f"Multiple customers match {customer_name}. Please select the exact customer before confirming."

    if intent in {VoiceIntent.CREDIT, VoiceIntent.PAYMENT} and customer_name and amount_display:
        action_en = "credit" if intent == VoiceIntent.CREDIT else "payment"
        new_tag = " (new customer)" if is_new_customer else ""
        if language == "hi-IN":
            action_hi = "udhar jodne" if intent == VoiceIntent.CREDIT else "jama karne"
            return f"{customer_name}{new_tag} ke khate mein {amount_display} {action_hi} ki pushti karein?"
        if language == "te-IN":
            action_te = "khata lo add cheyyadaniki" if intent == VoiceIntent.CREDIT else "payment record cheyyadaniki"
            return f"{customer_name}{new_tag} {action_te} {amount_display} confirm cheyyala?"
        return f"Confirm recording {amount_display} {action_en} for {customer_name}{new_tag}?"

    return "Could not understand all details. Please edit the fields manually or speak again."


def parse_voice_transcript(
    transcript: str,
    language: str,
    customer_rows: Iterable[sqlite3.Row],
    dashboard_summary: Optional["DashboardSummary"] = None,
) -> VoiceParseResponse:
    """Deterministically parse a voice transcript into a confirmation draft."""
    normalized, script_hint = _normalize_transcript(transcript)
    all_tokens = normalized.lower().split()
    detected_lang = _detect_language(all_tokens, language, script_hint)

    extracted_phone, text_no_phone = _extract_phone(normalized)
    amount_paise, text_no_amount = _extract_amount_paise(text_no_phone)
    intent = _classify_intent(normalized, all_tokens, amount_paise)

    note = ""
    if intent in {VoiceIntent.CREDIT, VoiceIntent.PAYMENT}:
        note, text_no_amount = _extract_note(text_no_amount)

    extracted_name = (
        None
        if intent in {VoiceIntent.CANCEL, VoiceIntent.SHOP_SUMMARY, VoiceIntent.REMINDER_QUERY}
        else _extract_customer_name(text_no_amount)
    )

    # If user asked for "balance" with no customer name, treat as shop summary
    if intent == VoiceIntent.BALANCE_QUERY and not extracted_name:
        intent = VoiceIntent.SHOP_SUMMARY

    records = [
        _CustomerRecord(
            id=int(r["id"]),
            name=str(r["name"]),
            normalized_name=str(r["normalized_name"]),
            phone=r["phone"],
            preferred_language=str(r["preferred_language"]),
            balance_paise=int(r["balance_paise"]),
        )
        for r in customer_rows
    ]

    candidates: list[CandidateCustomer] = []
    if extracted_name:
        scored: list[tuple[float, str, _CustomerRecord]] = []
        for rec in records:
            score, reason = _score_customer(extracted_name, rec)
            if score >= 0.65:
                scored.append((score, reason, rec))
        scored.sort(key=lambda item: (-item[0], item[2].name))
        for score, reason, rec in scored[:5]:
            candidates.append(
                CandidateCustomer(
                    id=rec.id,
                    name=rec.name,
                    phone=rec.phone,
                    preferred_language=rec.preferred_language,
                    balance_paise=rec.balance_paise,
                    balance_display=format_inr(rec.balance_paise),
                    match_score=score,
                    match_reason=reason,
                )
            )

    needs_disambiguation = False
    matched_customer_id: Optional[int] = None
    matched_balance_display: Optional[str] = None
    resolved_name = extracted_name
    is_new_customer = False

    if candidates:
        top = candidates[0]
        close_matches = [
            c for c in candidates if c.match_score >= 0.72 and (top.match_score - c.match_score) <= 0.12
        ]
        if len(close_matches) > 1 and top.match_reason != "exact_match":
            needs_disambiguation = True
        elif top.match_score >= 0.72:
            matched_customer_id = top.id
            resolved_name = top.name
            matched_balance_display = top.balance_display
        else:
            is_new_customer = bool(extracted_name)
    else:
        is_new_customer = bool(extracted_name)

    warnings: list[str] = []
    if intent in {VoiceIntent.CREDIT, VoiceIntent.PAYMENT}:
        if amount_paise is None:
            warnings.append("Missing transaction amount. Please enter amount manually.")
        if not resolved_name:
            warnings.append("Missing customer name. Please select or enter a customer.")
        if needs_disambiguation:
            warnings.append(
                f"Multiple customers match '{extracted_name}'. Pick the exact customer below."
            )
        elif is_new_customer and resolved_name:
            warnings.append(
                f"'{resolved_name}' is not in your customer list yet and will be created on confirmation."
            )
    elif intent == VoiceIntent.DELETE_CUSTOMER:
        if not resolved_name:
            warnings.append("Missing customer name. Please select which customer to remove.")
        elif needs_disambiguation:
            warnings.append(
                f"Multiple customers match '{extracted_name}'. Pick the exact customer to remove."
            )
        elif matched_customer_id is None:
            warnings.append(f"No existing customer found matching '{resolved_name}'.")
    elif intent == VoiceIntent.CREATE_CUSTOMER:
        if not resolved_name:
            warnings.append("Missing customer name. Enter the new customer's name below.")
        elif matched_customer_id is not None:
            warnings.append(f"'{resolved_name}' already exists in your customer list.")
    elif intent == VoiceIntent.UNKNOWN:
        warnings.append(
            "Could not tell the exact action. Choose Credit, Payment, or edit the fields below."
        )

    tx_type: Optional[TransactionType] = None
    if intent == VoiceIntent.CREDIT:
        tx_type = TransactionType.CREDIT
    elif intent == VoiceIntent.PAYMENT:
        tx_type = TransactionType.PAYMENT

    amount_rupees = paise_to_rupees_str(amount_paise) if amount_paise is not None else None
    amount_display = format_inr(amount_paise) if amount_paise is not None else None

    if intent == VoiceIntent.DELETE_CUSTOMER:
        can_commit = matched_customer_id is not None and not needs_disambiguation
    elif intent == VoiceIntent.CREATE_CUSTOMER:
        can_commit = bool(resolved_name) and matched_customer_id is None
    else:
        can_commit = (
            tx_type is not None
            and amount_paise is not None
            and amount_paise > 0
            and bool(resolved_name)
            and not needs_disambiguation
        )

    confidence = 0.0
    if intent in {VoiceIntent.CANCEL, VoiceIntent.SHOP_SUMMARY, VoiceIntent.REMINDER_QUERY}:
        confidence = 0.94
    elif intent == VoiceIntent.BALANCE_QUERY:
        confidence = 0.90 if matched_customer_id else (0.82 if candidates else 0.55)
    elif intent == VoiceIntent.DELETE_CUSTOMER:
        confidence = 0.90 if matched_customer_id else 0.55
    elif intent == VoiceIntent.CREATE_CUSTOMER:
        confidence = 0.88 if resolved_name else 0.45
    elif tx_type is not None:
        confidence = 0.45
        if amount_paise is not None:
            confidence += 0.25
        if matched_customer_id is not None:
            confidence += 0.25
        elif resolved_name:
            confidence += 0.15
        if needs_disambiguation:
            confidence -= 0.15
    confidence = round(max(0.0, min(0.99, confidence)), 2)

    tts_prompt = _build_tts_prompt(
        intent=intent,
        language=detected_lang,
        customer_name=resolved_name,
        amount_display=amount_display,
        needs_disambiguation=needs_disambiguation,
        is_new_customer=is_new_customer,
        matched_balance_display=matched_balance_display,
        candidates=candidates,
        dashboard_summary=dashboard_summary,
    )

    return VoiceParseResponse(
        raw_transcript=transcript,
        normalized_transcript=normalized,
        intent=intent,
        confidence=confidence,
        requires_confirmation=(
            intent
            in {
                VoiceIntent.CREDIT,
                VoiceIntent.PAYMENT,
                VoiceIntent.DELETE_CUSTOMER,
                VoiceIntent.CREATE_CUSTOMER,
                VoiceIntent.UNKNOWN,
            }
        ),
        needs_disambiguation=needs_disambiguation,
        can_commit=can_commit,
        parsed=ParsedDraft(
            intent=intent,
            tx_type=tx_type,
            customer_name=resolved_name,
            customer_phone=extracted_phone,
            matched_customer_id=matched_customer_id,
            amount_paise=amount_paise,
            amount_rupees=amount_rupees,
            amount_display=amount_display,
            note=note,
            language_detected=detected_lang,
            is_new_customer=is_new_customer,
        ),
        candidates=candidates,
        warnings=warnings,
        tts_prompt=tts_prompt,
        suggested_client_tx_id=f"vtx-{uuid.uuid4().hex[:16]}",
    )
