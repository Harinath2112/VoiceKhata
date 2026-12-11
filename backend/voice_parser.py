"""Deterministic multilingual voice transcript parser for VoiceKhata.

Supports English, Hinglish (Romanized + Devanagari), and Tenglish (Romanized +
Telugu script) without requiring any external LLM or API keys.

Important safety invariant: This parser NEVER writes to the database. It returns
a structured draft (`VoiceParseResponse`) requiring explicit merchant confirmation.
"""

from __future__ import annotations

import re
import sqlite3
import unicodedata
import uuid
from dataclasses import dataclass
from difflib import SequenceMatcher
from decimal import Decimal
from typing import TYPE_CHECKING, Iterable, Optional

from .models import (
    MAX_TRANSACTION_PAISE,
    TransactionType,
    VoiceIntent,
    format_inr,
    normalize_name,
    paise_to_rupees_str,
    rupees_to_paise,
)
from .schemas import CandidateCustomer, ParsedDraft, VoiceParseResponse

if TYPE_CHECKING:
    from .schemas import DashboardSummary

# Indic digit translation (Devanagari, Telugu, Tamil, Kannada -> ASCII)
_INDIC_DIGITS = str.maketrans(
    "०१२३४५६७८९౦౧౨౩౪౫౬౭౮౯௦௧௨௩௪௫௬௭௮௯೦೧೨೩೪೫೬೭೮೯",
    "0123456789012345678901234567890123456789",
)

# Direct script keyword replacements before phonetic transliteration
_SCRIPT_PHRASE_MAP: dict[str, str] = {
    # Hindi (Devanagari)
    "रुपये": "rupees",
    "रुपए": "rupees",
    "रुपया": "rupees",
    "रूपये": "rupees",
    "रूपए": "rupees",
    "रु": "rupees",
    "पैसे": "paise",
    "पैसा": "paisa",
    "लाख": "lakh",
    "पाँच": "panch",
    "पांच": "panch",
    "सौ": "sau",
    "हजार": "hazaar",
    "हज़ार": "hazaar",
    "पचास": "pachas",
    "बीस": "bees",
    "दस": "das",
    "एक": "ek",
    "खाते": "khate",
    "खाता": "khata",
    "अकाउंट": "account",
    "उधार": "udhar",
    "उधारी": "udhar",
    "ऐड": "add",
    "एड": "add",
    "क्रेडिट": "credit",
    "जोड़ो": "jodo",
    "जोड़": "jodo",
    "चढ़ा": "jodo",
    "लिखो": "likho",
    "लिख": "likh",
    "डालो": "dalo",
    "लिया": "liya",
    "लिए": "liye",
    "ली": "liya",
    "सामान": "samaan",
    "समान": "samaan",
    "माल": "goods",
    "चीज": "items",
    "चीजें": "items",
    "खरीदा": "purchased",
    "खरीदी": "purchased",
    "जमा": "jama",
    "पेमेंट": "payment",
    "माइनस": "minus",
    "घटाओ": "ghatao",
    "दिए": "diye",
    "दिये": "diye",
    "दिया": "diya",
    "किए": "kiye",
    "किये": "kiye",
    "किया": "kiya",
    "मिले": "mile",
    "मिला": "mila",
    "वापस": "wapas",
    "कम": "kam",
    "करो": "karo",
    "कर": "karo",
    "दो": "do",
    "में": "mein",
    "मे": "mein",
    "के": "ke",
    "का": "ka",
    "की": "ki",
    "को": "ko",
    "ने": "ne",
    "से": "se",
    "है": "hai",
    "हैं": "hain",
    "कितना": "kitna",
    "कितने": "kitne",
    "कितनी": "kitni",
    "बाकी": "baki",
    "बकाया": "baki",
    "बैलेंस": "balance",
    "बताओ": "batao",
    "दिखाओ": "show",
    "हटाओ": "hatao",
    "डिलीट": "delete",
    "नया": "new",
    "ग्राहक": "customer",
    "रिमाइंडर": "reminder",
    "रद्द": "cancel",
    "नहीं": "cancel",
    "नही": "cancel",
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
    "అప్పుగా": "appu",
    "అప్పు": "appu",
    "నమోదు": "add",
    "చెల్లించాడు": "kattadu",
    "చెల్లించింది": "kattindi",
    "ఉన్నాడు": "hai",
    "ఐదు": "aidu",
    "వందలు": "vandalu",
    "లక్ష": "lakh",
    # Tamil script
    "கடன்": "kadan",
    "ரூபாய்": "rupees",
    "ரூ": "rupees",
    "கணக்கில்": "account",
    "கணக்கு": "account",
    "சேர்க்கவும்": "add",
    "சேர்": "add",
    "செலுத்தினார்": "paid",
    "செலுத்தியது": "paid",
    "கொடுத்தார்": "paid",
    "கொடுத்தது": "paid",
    "எவ்வளவு": "evalavu",
    "பாக்கி": "baki",
    "வைத்துள்ளார்": "hai",
    "உள்ளது": "hai",
    "மொத்த": "total",
    "மொத்தம்": "total",
    "வரவு": "jama",
    "ஐந்நூறு": "ainooru",
    "நூறு": "nooru",
    "ஆயிரம்": "aayiram",
    "லட்சம்": "lakh",
    "இரண்டு": "irandu",
    "மூன்று": "moondru",
    "நான்கு": "naanku",
    "ஐந்து": "aindhu",
    "பத்து": "pathu",
    "இருபது": "irubathu",
    "ஐம்பது": "aimbathu",
    "ரத்து": "cancel",
    "வேண்டாம்": "cancel",
    # Kannada script
    "ಸಾಲ": "saala",
    "ರೂಪಾಯಿ": "rupees",
    "ರೂ": "rupees",
    "ಖಾತೆಗೆ": "khata",
    "ಖಾತೆ": "khata",
    "ಸೇರಿಸಿ": "add",
    "ಸೇರಿಸು": "add",
    "ಪಾವತಿಸಿದ್ದಾರೆ": "paid",
    "ಪಾವತಿಸಿದರು": "paid",
    "ಕೊಟ್ಟರು": "paid",
    "ಎಷ್ಟು": "eshtu",
    "ಬಾಕಿ": "baki",
    "ಉಳಿಸಿಕೊಂಡಿದ್ದಾರೆ": "hai",
    "ಇದೆ": "hai",
    "ಒಟ್ಟು": "total",
    "ಜಮಾ": "jama",
    "ಐನೂರು": "ainooru",
    "ನೂರು": "nooru",
    "ಸಾವಿರ": "saavira",
    "ಲಕ್ಷ": "lakh",
    "ಎರಡು": "eradu",
    "ಮೂರು": "mooru",
    "ನಾಲ್ಕು": "naalku",
    "ಐದು": "aidu",
    "ಹತ್ತು": "hattu",
    "ಇಪ್ಪತ್ತು": "ippattu",
    "ಐವತ್ತು": "aivattu",
    "ರದ್ದು": "cancel",
    "ಬೇಡ": "cancel",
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

_TAMIL_VOWELS = {"அ": "a", "ஆ": "aa", "இ": "i", "ஈ": "ee", "உ": "u", "ஊ": "oo", "எ": "e", "ஏ": "e", "ஐ": "ai", "ஒ": "o", "ஓ": "o"}
_TAMIL_MATRAS = {"ா": "a", "ி": "i", "ீ": "ee", "ு": "u", "ூ": "oo", "ெ": "e", "ே": "e", "ை": "ai", "ொ": "o", "ோ": "o", "்": ""}
_TAMIL_CONSONANTS = {
    "க": "k", "ங": "ng", "ச": "ch", "ஜ": "j", "ஞ": "ny", "ட": "t", "ண": "n", "த": "th",
    "ந": "n", "ன": "n", "ப": "p", "ம": "m", "ய": "y", "ர": "r", "ற": "r", "ல": "l",
    "ள": "l", "ழ": "zh", "வ": "v", "ஶ": "sh", "ஷ": "sh", "ஸ": "s", "ஹ": "h",
}

_KANNADA_VOWELS = {"ಅ": "a", "ಆ": "aa", "ಇ": "i", "ಈ": "ee", "ಉ": "u", "ಊ": "oo", "ಎ": "e", "ಏ": "e", "ಐ": "ai", "ಒ": "o", "ಓ": "o"}
_KANNADA_MATRAS = {"ಾ": "a", "ಿ": "i", "ೀ": "ee", "ು": "u", "ೂ": "oo", "ೆ": "e", "ೇ": "e", "ೈ": "ai", "ೊ": "o", "ೋ": "o", "್": ""}
_KANNADA_CONSONANTS = {
    "ಕ": "k", "ಖ": "kh", "ಗ": "g", "ಘ": "gh", "ಚ": "ch", "ಛ": "chh", "ಜ": "j", "ಝ": "jh",
    "ಟ": "t", "ಠ": "th", "ಡ": "d", "ಢ": "dh", "ಣ": "n", "ತ": "t", "ಥ": "th", "ದ": "d",
    "ಧ": "dh", "ನ": "n", "ಪ": "p", "ಫ": "ph", "ಬ": "b", "ಭ": "bh", "ಮ": "m", "ಯ": "y",
    "ರ": "r", "ಲ": "l", "ಳ": "l", "ವ": "v", "ಶ": "sh", "ಷ": "sh", "ಸ": "s", "ಹ": "h",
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
    "balance", "balances", "status", "check", "kitna", "kitne", "kitni", "baaki", "baki", "baakki",
    "entha", "enta", "evalavu", "eshtu", "batao", "cheppu", "cheppandi", "show", "dues", "pending",
    "owe", "owes", "owed", "owns", "remaining", "details",
}

_HISTORY_WORDS = {
    "transaction", "transactions", "history", "passbook", "statement", "entries",
}

_CREDIT_WORDS = {
    "add", "added", "credit", "udhar", "udhaar", "appu", "kadan", "saala",
    "due", "debit", "charge",
    "lend", "lent", "bought", "buy", "purchased", "purchase",
    "jodo", "jod", "likho", "likh", "daalo", "dalo",
    "cheyyi", "chey", "veyyi", "eyyi", "raayi", "rayi", "kottu",
}

_STRONG_CREDIT_WORDS = {
    "credit", "udhar", "udhaar", "appu", "kadan", "saala",
    "due", "debit", "charge",
    "lend", "lent", "bought", "buy", "purchased", "purchase",
    "jodo", "jod", "likho", "likh",
}

_PAYMENT_WORDS = {
    "paid", "pay", "payment", "received", "receive", "collect", "collected",
    "deduct", "deducted", "minus", "subtract", "reduce", "less", "settle", "settled",
    "jama", "diye", "diya", "mile", "mila", "wapas", "kam", "ghatao",
    "icchadu", "ichadu", "icchindi", "ichindi", "kattadu", "kattindi", "kattaru",
    "kottaru", "kottindi", "chelinchadu", "seluthinar", "kuduthar", "pavatisi", "pavati",
    "vachindi", "chesadu", "chesindi", "tagginchu", "teeyyi", "vasool",
}

_ITEM_NOUNS = {
    "product", "products", "item", "items", "groceries", "grocery",
    "goods", "things", "stuff", "ration", "vegetables", "milk",
    "samaan", "saman",
}

_TE_MARKERS = {
    "lo", "ni", "nunchi", "nuddi", "cheyyi", "chey", "veyyi", "eyyi", "raayi", "rayi",
    "icchadu", "ichadu", "icchindi", "ichindi", "kattadu", "kattindi",
    "vachindi", "chesadu", "chesindi", "tagginchu", "teeyyi", "teeseseyi", "teeseyi",
    "rupayalu", "entha", "cheppu", "cheppandi", "vaddu", "aapu", "apeyyi", "kosam",
    "motham", "kotha",
}

_HI_MARKERS = {
    "ke", "ka", "ki", "ko", "ne", "se", "mein", "karo", "jodo", "jod",
    "likho", "likh", "daalo", "dalo", "jama", "diye", "diya", "mile", "mila",
    "wapas", "kam", "ghatao", "rupaye", "khate", "udhar", "udhaar", "kitna",
    "kitne", "kitni", "batao", "ruko", "baaki", "liye", "liya", "liye", "hatao",
    "nikalo", "banao", "sabka", "kiye", "kiya", "hain", "samaan", "saman",
}

_TA_MARKERS = {
    "pannunga", "evalavu", "kadan", "seluthinar", "kuduthar", "la", "accountla",
}
_KN_MARKERS = {
    "maadi", "eshtu", "saala", "pavatisi", "pavati", "kottaru", "ge", "accountge",
}

_STOPWORDS = (
    _CANCEL_WORDS
    | _DELETE_WORDS
    | _REMINDER_WORDS
    | _SUMMARY_WORDS
    | _BALANCE_WORDS
    | _HISTORY_WORDS
    | _CREDIT_WORDS
    | _PAYMENT_WORDS
    | _ITEM_NOUNS
    | {
        "rupee", "rupees", "rs", "inr", "rupaye", "rupayalu", "paisa", "paise",
        "khata", "khate", "khaata", "khatas", "account", "accounts", "acct", "ledger",
        "bill", "amount", "money", "cash", "upi", "paytm", "phonepe", "gpay",
        "ke", "ka", "ki", "ko", "ne", "se", "mein", "me", "lo", "ni", "nunchi", "nuddi",
        "to", "from", "for", "in", "on", "at", "of", "the", "a", "an", "and", "or",
        "karo", "kar", "kiye", "kiya", "liya", "liye", "do", "does", "did", "de",
        "is", "are", "was", "were", "am", "be", "hai", "hain", "hu", "tha", "thi", "the",
        "tell", "say", "speak", "get", "find", "search", "open", "view", "see",
        "what", "whats", "how", "much", "many", "who", "whose", "which", "about",
        "my", "your", "his", "her", "their", "our", "i", "we", "you", "they", "he", "she",
        "this", "that", "there", "here", "s", "worth",
        "customer", "costomer", "customers", "costomers", "user", "person", "client",
        "new", "create", "make", "register", "named", "called", "banao", "kholo", "naya", "nayi", "kotha",
        "phone", "mobile", "number", "no", "clear", "today", "monthly", "send",
        "please", "pls", "kindly", "just", "only", "now", "hey", "hi", "hello",
        "bro", "bhai", "bhaiya", "ji", "garu", "anna", "akka", "sir", "madam",
        "gave", "give", "take", "took", "taken", "put", "entry", "record", "note",
        "mat", "kosam", "khatalo", "gurinchi", "voicekhata", "grahak",
        "la", "ge", "ku", "il", "pannunga", "maadi", "accountla", "accountge",
    }
)

_NUMBER_WORDS: dict[str, int] = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    "hundred": 100, "thousand": 1000, "lakh": 100000, "lakhs": 100000, "lac": 100000,
    "crore": 10000000, "crores": 10000000, "karod": 10000000, "koti": 10000000,
    # Hindi common spoken numbers
    "ek": 1, "do": 2, "teen": 3, "char": 4, "paanch": 5, "panch": 5,
    "das": 10, "bees": 20, "pachas": 50, "sau": 100, "hazaar": 1000, "hazar": 1000,
    # Telugu common spoken numbers (note: veyyi is handled carefully only with prefix)
    "oka": 1, "rendu": 2, "moodu": 3, "nalugu": 4, "aidu": 5,
    "padi": 10, "iravai": 20, "yaabhai": 50, "vanda": 100, "vandalu": 100,
    # Tamil common spoken numbers
    "irandu": 2, "moondru": 3, "naanku": 4, "aindhu": 5, "pathu": 10,
    "irubathu": 20, "aimbathu": 50, "nooru": 100, "ainooru": 500, "aayiram": 1000,
    # Kannada common spoken numbers
    "eradu": 2, "mooru": 3, "naalku": 4, "hattu": 10,
    "ippattu": 20, "aivattu": 50, "nooru_kn": 100, "ainooru": 500, "saavira": 1000,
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
    """Convert Devanagari, Telugu, Tamil, or Kannada script word into approximate Latin characters."""
    if not any(
        "\u0900" <= ch <= "\u097f"
        or "\u0c00" <= ch <= "\u0c7f"
        or "\u0b80" <= ch <= "\u0bff"
        or "\u0c80" <= ch <= "\u0cff"
        for ch in token
    ):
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
        elif ch in _TAMIL_VOWELS:
            out.append(_TAMIL_VOWELS[ch])
        elif ch in _TAMIL_CONSONANTS:
            out.append(_TAMIL_CONSONANTS[ch])
            if nxt not in _TAMIL_MATRAS and i < len(chars) - 1:
                out.append("a")
        elif ch in _TAMIL_MATRAS:
            out.append(_TAMIL_MATRAS[ch])
        elif ch in _KANNADA_VOWELS:
            out.append(_KANNADA_VOWELS[ch])
        elif ch in _KANNADA_CONSONANTS:
            out.append(_KANNADA_CONSONANTS[ch])
            if nxt not in _KANNADA_MATRAS and i < len(chars) - 1:
                out.append("a")
        elif ch in _KANNADA_MATRAS:
            out.append(_KANNADA_MATRAS[ch])
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _normalize_transcript(raw: str) -> tuple[str, str]:
    """Normalize script digits, Indic keywords, and punctuation.

    Returns (normalized_text, script_lang_hint).
    """
    text = unicodedata.normalize("NFC", raw).translate(_INDIC_DIGITS).strip()
    script_hint = ""
    if any("\u0c00" <= ch <= "\u0c7f" for ch in text):
        script_hint = "te-IN"
    elif any("\u0b80" <= ch <= "\u0bff" for ch in text):
        script_hint = "ta-IN"
    elif any("\u0c80" <= ch <= "\u0cff" for ch in text):
        script_hint = "kn-IN"
    elif any("\u0900" <= ch <= "\u097f" for ch in text):
        script_hint = "hi-IN"

    # Strip thousand commas and isolate currency/punctuation without breaking Indic combining marks
    text = re.sub(r"(?<=\d),(?=\d)", "", text)
    text = re.sub(r"/-", " ", text)
    text = re.sub(r"[₹]", " rs ", text)
    text = re.sub(r"(?<!\d)\.|(?<!\d)\.(?!\d)|\.(?!\d)", " ", text)
    text = re.sub(r"[,!?;:()\[\]{}\"'/\\।॥]+", " ", text)
    text = re.sub(r"\baccount[-]+(la|ge)\b", r"account \1", text, flags=re.IGNORECASE)

    mapped_tokens: list[str] = []
    for tok in text.split():
        if tok in _SCRIPT_PHRASE_MAP:
            mapped_tokens.extend(_SCRIPT_PHRASE_MAP[tok].split())
        else:
            mapped_tokens.append(_transliterate_indic_token(tok))

    joined = " ".join(mapped_tokens)
    joined = re.sub(r"\bkhatalo\b", "khata lo", joined, flags=re.IGNORECASE)
    joined = re.sub(r"(?<!\s)-(?!\d)|-(?!\d)", " ", joined)
    joined = re.sub(r"[^\w\s.-]", " ", joined)
    normalized = " ".join(tok for tok in joined.split() if tok)
    return normalized, script_hint


def _detect_language(tokens: list[str], default_lang: str, script_hint: str) -> str:
    """Infer whether transcript is en-IN, hi-IN, te-IN, ta-IN, or kn-IN."""
    if script_hint:
        return script_hint
    token_set = set(tokens)
    scores = {
        "te-IN": len(token_set & _TE_MARKERS),
        "hi-IN": len(token_set & _HI_MARKERS),
        "ta-IN": len(token_set & _TA_MARKERS),
        "kn-IN": len(token_set & _KN_MARKERS),
    }
    best_lang, best_hits = max(scores.items(), key=lambda kv: kv[1])
    if best_hits > 0:
        return best_lang
    return (
        default_lang
        if default_lang in {"en-IN", "hi-IN", "te-IN", "ta-IN", "kn-IN"}
        else "en-IN"
    )


def _extract_phone(normalized: str) -> tuple[Optional[str], str]:
    """Extract a 10-digit Indian mobile number before amount parsing."""
    match = re.search(r"\b(?:91\s*)?([6-9]\d{9})\b", normalized)
    if not match:
        return None, normalized
    digits = match.group(1)
    cleaned = (normalized[: match.start()] + " " + normalized[match.end() :]).strip()
    return f"+91 {digits[:5]} {digits[5:]}", " ".join(cleaned.split())


_AMOUNT_MULTIPLIERS: dict[str, int] = {
    "hundred": 100,
    "sau": 100,
    "vanda": 100,
    "vandalu": 100,
    "nooru": 100,
    "thousand": 1000,
    "hazaar": 1000,
    "hazar": 1000,
    "aayiram": 1000,
    "saavira": 1000,
    "lakh": 100000,
    "lakhs": 100000,
    "lac": 100000,
    "crore": 10000000,
    "crores": 10000000,
    "karod": 10000000,
    "koti": 10000000,
}


def _extract_amount_paise(normalized: str) -> tuple[Optional[int], bool, str]:
    """Extract numeric amount in paise, flag multiple amounts, and strip matched amount."""
    # Reject unsupported sub-paise decimal precision (e.g. 10.123) or negative numbers (-100)
    if re.search(r"\b\d+\.\d{3,}\b", normalized) or re.search(r"(?<!\w)-\d+(?:\.\d+)?\b", normalized):
        return None, False, normalized

    matches = list(re.finditer(r"\b(\d+(?:\.\d{1,2})?)\b", normalized))
    if matches:
        valid_paise: list[int] = []
        for m in matches:
            try:
                p = rupees_to_paise(m.group(1))
            except ValueError:
                return None, False, normalized
            if p > MAX_TRANSACTION_PAISE:
                return None, False, normalized
            if p > 0:
                valid_paise.append(p)
        if len(valid_paise) > 1:
            return None, True, normalized
        match = matches[0]
        base_str = match.group(1)
        end_pos = match.end()
        tail = normalized[end_pos:].lstrip()
        first_word = tail.split(" ", 1)[0].lower() if tail else ""
        try:
            base_dec = Decimal(base_str)
            if first_word in _AMOUNT_MULTIPLIERS:
                mult = _AMOUNT_MULTIPLIERS[first_word]
                paise = rupees_to_paise(base_dec * Decimal(mult))
                mult_offset = normalized.find(first_word, end_pos) + len(first_word)
                cleaned = (normalized[: match.start()] + " " + normalized[mult_offset:]).strip()
            else:
                paise = rupees_to_paise(base_dec)
                cleaned = (normalized[: match.start()] + " " + normalized[end_pos:]).strip()
        except ValueError:
            return None, False, normalized
        if paise <= 0 or paise > MAX_TRANSACTION_PAISE:
            return None, False, normalized
        cleaned = " ".join(cleaned.split())
        return paise, False, cleaned

    # Fallback: spoken number words when no numeric digits are present
    tokens = normalized.lower().split()
    total = 0
    current = 0
    matched_indices: set[int] = set()

    max_rupees = MAX_TRANSACTION_PAISE // 100
    for idx, tok in enumerate(tokens):
        if tok in _NUMBER_WORDS:
            val = _NUMBER_WORDS[tok]
            matched_indices.add(idx)
            if val >= 100:
                current = (current or 1) * val
                if current > max_rupees:
                    return None, False, normalized
                if val >= 1000:
                    total += current
                    if total > max_rupees:
                        return None, False, normalized
                    current = 0
            else:
                current += val
        elif total > 0 or current > 0:
            break

    total += current
    if total > 0:
        paise = total * 100
        if paise > MAX_TRANSACTION_PAISE:
            return None, False, normalized
        remaining = " ".join(t for i, t in enumerate(tokens) if i not in matched_indices)
        return paise, False, remaining

    return None, False, normalized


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


def _classify_intent(
    normalized: str,
    tokens: list[str],
    amount_paise: Optional[int],
    has_multiple_amounts: bool = False,
) -> tuple[VoiceIntent, Optional[str]]:
    """Determine intent deterministically and flag conflicting/ambiguous commands."""
    lower = normalized.lower()
    token_set = set(tokens)

    if any(p in lower for p in _CANCEL_PHRASES) or (token_set & _CANCEL_WORDS):
        return VoiceIntent.CANCEL, None

    if has_multiple_amounts:
        return (
            VoiceIntent.UNKNOWN,
            "multiple_amounts",
        )

    if any(
        p in lower
        for p in (
            "what if ",
            "suppose ",
            "if i ",
            "for example ",
            "he said ",
            "she said ",
            "they said ",
            "someone said ",
        )
    ):
        return VoiceIntent.UNKNOWN, "hypothetical_or_quoted"

    if amount_paise is None and any(p in lower for p in _CREATE_CUSTOMER_PHRASES):
        return VoiceIntent.CREATE_CUSTOMER, None

    delete_hits = len(token_set & _DELETE_WORDS)
    if delete_hits > 0:
        if amount_paise is None or (token_set & {"customer", "costomer", "khata", "account"}):
            return VoiceIntent.DELETE_CUSTOMER, None
        return VoiceIntent.PAYMENT, None

    if amount_paise is None and (token_set & _REMINDER_WORDS) and not (token_set & _CREDIT_WORDS):
        return VoiceIntent.REMINDER_QUERY, None

    # Ambiguous merchant-paid phrasing ("I paid Ramesh 100 rupees")
    if re.search(r"\bi\s+paid\b", lower):
        return VoiceIntent.UNKNOWN, "ambiguous_i_paid"

    payment_hits = len(token_set & _PAYMENT_WORDS)
    credit_hits = len(token_set & _CREDIT_WORDS)
    strong_payment_hits = len(token_set & _PAYMENT_WORDS)
    strong_credit_hits = len(token_set & _STRONG_CREDIT_WORDS)
    balance_hits = len(token_set & _BALANCE_WORDS)
    history_hits = len(token_set & _HISTORY_WORDS)
    summary_hits = len(token_set & _SUMMARY_WORDS)

    # Contextual handling for "took":
    # - "Ramesh took 100 rupees" / "took products worth 100" / "took 100 from me" -> CREDIT
    # - "I took 100 from Ramesh" -> PAYMENT
    if "took" in token_set or "take" in token_set:
        if re.search(r"\bfrom\s+(?:me|shop|store|us)\b", lower):
            credit_hits += 2
            strong_credit_hits += 1
        elif re.search(r"\bfrom\b", lower):
            payment_hits += 1
            strong_payment_hits += 1
        else:
            credit_hits += 2
            strong_credit_hits += 1

    # Contextual handling for Hindi "liya"/"liye":
    # - "Suresh ne 100 rupaye ka samaan liya" / "udhar liye" -> CREDIT
    # - "Maine Suresh se 100 rupaye liye" (without item noun/udhar) -> PAYMENT
    if "liya" in token_set or "liye" in token_set:
        if "se" in token_set and not (token_set & _ITEM_NOUNS) and "udhar" not in token_set:
            payment_hits += 1
            strong_payment_hits += 1
        else:
            credit_hits += 2
            strong_credit_hits += 1

    # Disambiguate English "gave"
    if "gave" in token_set:
        if re.search(r"\b(?:to|for)\b", lower):
            credit_hits += 1
            strong_credit_hits += 1
        else:
            payment_hits += 1
            strong_payment_hits += 1

    if "udhar" in token_set or "udhaar" in token_set:
        credit_hits += 2

    # Explicit conflict guard: strong credit AND strong payment verbs in the same command
    if strong_credit_hits > 0 and strong_payment_hits > 0:
        return VoiceIntent.UNKNOWN, "conflicting_intents"

    if history_hits > 0 and payment_hits == 0 and credit_hits == 0 and amount_paise is None:
        return VoiceIntent.TRANSACTION_HISTORY, None

    if balance_hits > 0 and amount_paise is None and payment_hits == 0:
        if summary_hits > 0:
            return VoiceIntent.SHOP_SUMMARY, None
        return VoiceIntent.BALANCE_QUERY, None

    if payment_hits > credit_hits:
        return VoiceIntent.PAYMENT, None
    if credit_hits > payment_hits:
        return VoiceIntent.CREDIT, None
    if credit_hits > 0 and payment_hits > 0:
        if token_set & {"payment", "paid", "jama", "received", "deduct", "minus"}:
            return VoiceIntent.PAYMENT, None
        return VoiceIntent.CREDIT, None

    if balance_hits > 0:
        return (VoiceIntent.SHOP_SUMMARY if summary_hits > 0 else VoiceIntent.BALANCE_QUERY), None

    if summary_hits > 0 and amount_paise is None:
        return VoiceIntent.SHOP_SUMMARY, None

    return VoiceIntent.UNKNOWN, None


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


def _extract_item_noun_note(tokens: list[str]) -> str:
    """Capture descriptive purchase item nouns (e.g. 'Groceries', 'Products') as note."""
    for tok in tokens:
        low = tok.lower()
        if low in _ITEM_NOUNS:
            return low.title()
    return ""


def _build_tts_prompt(
    intent: VoiceIntent,
    language: str,
    customer_name: Optional[str],
    amount_paise: Optional[int],
    amount_display: Optional[str],
    needs_disambiguation: bool,
    is_new_customer: bool,
    current_balance_paise: Optional[int] = None,
    projected_balance_paise: Optional[int] = None,
    matched_balance_display: Optional[str] = None,
    candidates: Optional[list[CandidateCustomer]] = None,
    dashboard_summary: Optional["DashboardSummary"] = None,
    conflict_reason: Optional[str] = None,
) -> str:
    """Create a natural, localized confirmation/response prompt for speechSynthesis."""
    amt_num = paise_to_rupees_str(amount_paise) if amount_paise is not None else None
    cur_num = paise_to_rupees_str(current_balance_paise) if current_balance_paise is not None else None
    proj_num = paise_to_rupees_str(projected_balance_paise) if projected_balance_paise is not None else None
    cur_disp = format_inr(current_balance_paise) if current_balance_paise is not None else matched_balance_display
    proj_disp = format_inr(projected_balance_paise) if projected_balance_paise is not None else None

    if intent == VoiceIntent.CANCEL:
        if language == "hi-IN":
            return "रद्द किया गया। खाते में कोई बदलाव नहीं हुआ।"
        if language == "te-IN":
            return "రద్దు చేయబడింది. ఖాతాలో ఎలాంటి మార్పు చేయలేదు."
        return "Cancelled. No changes were saved to the ledger."

    if conflict_reason == "multiple_amounts" or conflict_reason == "conflicting_intents":
        if language == "hi-IN":
            return "एक ही वाक्य में उधार और जमा या दो राशियाँ मिलीं। कृपया सही विवरण चुनें या दोबारा बोलें।"
        if language == "te-IN":
            return "ఒకే వాక్యంలో రెండు మొత్తాలు లేదా వేర్వేరు లావాదేవీలు ఉన్నాయి. దయచేసి సరిచేసి మళ్లీ చెప్పండి."
        return "Found conflicting credit and payment details in one command. Please clarify or edit manually."

    if conflict_reason == "ambiguous_i_paid":
        if language == "hi-IN":
            return "कृपया स्पष्ट करें: क्या ग्राहक ने पैसे जमा किए या आपने उधार दिया? नीचे विकल्प चुनें।"
        if language == "te-IN":
            return "దయచేసి స్పష్టం చేయండి: కస్టమర్ చెల్లించారా లేదా మీరు ఖాతాలో జత చేస్తున్నారా? క్రింద ఎంచుకోండి."
        return (
            f"Did {customer_name or 'the customer'} pay {amount_display or 'this amount'} "
            "or are you adding credit? Please choose Credit or Payment below."
        )

    if intent == VoiceIntent.SHOP_SUMMARY:
        if dashboard_summary is not None:
            tot_num = paise_to_rupees_str(dashboard_summary.total_receivable_paise)
            if language == "hi-IN":
                return (
                    f"{dashboard_summary.shop_name} का कुल बकाया {tot_num} रुपये है, "
                    f"{dashboard_summary.total_customers} में से {dashboard_summary.customers_with_dues} ग्राहकों पर।"
                )
            if language == "te-IN":
                return (
                    f"{dashboard_summary.shop_name} మొత్తం రావాల్సిన బాకీ {tot_num} రూపాయలు, "
                    f"{dashboard_summary.total_customers} మందిలో {dashboard_summary.customers_with_dues} కస్టమర్ల వద్ద ఉంది."
                )
            return (
                f"{dashboard_summary.shop_name} has {dashboard_summary.total_receivable_display} "
                f"total pending credit across {dashboard_summary.customers_with_dues} of "
                f"{dashboard_summary.total_customers} customers."
            )
        return "Here is your shop balance summary."

    if intent == VoiceIntent.REMINDER_QUERY:
        if dashboard_summary is not None:
            tot_num = paise_to_rupees_str(dashboard_summary.total_receivable_paise)
            if language == "hi-IN":
                return f"{dashboard_summary.customers_with_dues} ग्राहकों का कुल {tot_num} रुपये बकाया है। रिमाइंडर देखने के लिए रिमाइंडर टैब खोलें।"
            if language == "te-IN":
                return f"{dashboard_summary.customers_with_dues} కస్టమర్ల వద్ద మొత్తం {tot_num} రూపాయలు బాకీ ఉంది. రిమైండర్లు చూడటానికి రిమైండర్స్ ట్యాబ్ తెరవండి."
            return (
                f"You have {dashboard_summary.customers_with_dues} customers with pending dues "
                f"totaling {dashboard_summary.total_receivable_display}. Open Reminders to preview or copy messages."
            )
        return "Open the Reminders tab to preview monthly reminder messages."

    if intent == VoiceIntent.DELETE_CUSTOMER:
        if needs_disambiguation and customer_name:
            if language == "hi-IN":
                return f"{customer_name} नाम के एक से अधिक ग्राहक हैं। हटाने के लिए सही ग्राहक चुनें।"
            if language == "te-IN":
                return f"{customer_name} పేరుతో ఒకటి కంటే ఎక్కువ కస్టమర్లు ఉన్నారు. తొలగించాల్సిన కస్టమర్‌ను ఎంచుకోండి."
            return f"Multiple customers match {customer_name}. Please select which customer to remove."
        if customer_name and matched_balance_display is not None:
            if language == "hi-IN":
                return f"क्या {customer_name} (बकाया {cur_num} रुपये) को खाते से हटाना है?"
            if language == "te-IN":
                return f"{customer_name} (బాకీ {cur_num} రూపాయలు) ను ఖాతా నుండి తొలగించాలా?"
            return (
                f"Confirm removing customer {customer_name} (current balance {matched_balance_display})? "
                "This also deletes their history."
            )
        if customer_name:
            if language == "hi-IN":
                return f"{customer_name} नाम का कोई ग्राहक नहीं मिला।"
            if language == "te-IN":
                return f"{customer_name} పేరుతో కస్టమర్ కనబడలేదు."
            return f"Could not find an existing customer named {customer_name} to remove."
        return "Please tell me which customer you want to remove."

    if intent == VoiceIntent.CREATE_CUSTOMER:
        if customer_name and not is_new_customer and matched_balance_display is not None:
            if language == "hi-IN":
                return f"{customer_name} पहले से खाते में हैं, जिनका बकाया {cur_num} रुपये है।"
            if language == "te-IN":
                return f"{customer_name} ఇప్పటికే ఖాతాలో ఉన్నారు, ప్రస్తుత బాకీ {cur_num} రూపాయలు."
            return f"{customer_name} already exists with balance {matched_balance_display}."
        if customer_name:
            if language == "hi-IN":
                return f"क्या नया ग्राहक {customer_name} खाते में जोड़ें?"
            if language == "te-IN":
                return f"కొత్త కస్టమర్ {customer_name} ను ఖాతాలో చేర్చాలా?"
            return f"Confirm adding new customer {customer_name} to your khata?"
        return "Please tell me the new customer name."

    if intent == VoiceIntent.TRANSACTION_HISTORY:
        if needs_disambiguation and customer_name:
            if language == "hi-IN":
                return f"{customer_name} नाम के एक से अधिक ग्राहक हैं। लेनदेन देखने के लिए सही ग्राहक चुनें।"
            if language == "te-IN":
                return f"{customer_name} పేరుతో ఒకటి కంటే ఎక్కువ కస్టమర్లు ఉన్నారు. లావాదేవీలు చూడటానికి కస్టమర్‌ను ఎంచుకోండి."
            return f"Multiple customers match {customer_name}. Please select which customer's transactions to view."
        if customer_name and matched_balance_display is not None:
            if language == "hi-IN":
                return f"{customer_name} का पासबुक विवरण तैयार है। वर्तमान बकाया {cur_num} रुपये है।"
            if language == "te-IN":
                return f"{customer_name} ఖాతా వివరాలు సిద్ధంగా ఉన్నాయి. ప్రస్తుత బాకీ {cur_num} రూపాయలు."
            return f"Showing recent transactions for {customer_name}. Current balance is {matched_balance_display}."
        if customer_name:
            if language == "hi-IN":
                return f"{customer_name} का कोई खाता नहीं मिला।"
            if language == "te-IN":
                return f"{customer_name} ఖాతా కనబడలేదు."
            return f"Could not find an existing khata for {customer_name}."
        return "Please tell me which customer's transactions you want to see."

    if intent == VoiceIntent.BALANCE_QUERY:
        if needs_disambiguation and candidates:
            if language == "hi-IN":
                parts = [f"{c.name} का बकाया {paise_to_rupees_str(c.balance_paise)} रुपये" for c in candidates[:3]]
                return f"{len(candidates)} मिलते-जुलते ग्राहक मिले: " + ", ".join(parts) + "।"
            if language == "te-IN":
                parts = [f"{c.name} బాకీ {paise_to_rupees_str(c.balance_paise)} రూపాయలు" for c in candidates[:3]]
                return f"{len(candidates)} కస్టమర్లు ఉన్నారు: " + ", ".join(parts) + "."
            parts = [f"{c.name} owes {c.balance_display}" for c in candidates[:3]]
            return f"Found {len(candidates)} matching customers: " + ", ".join(parts) + "."
        if customer_name and matched_balance_display is not None:
            if language == "hi-IN":
                return f"{customer_name} का बकाया {cur_num} रुपये है।"
            if language == "te-IN":
                return f"{customer_name} చెల్లించాల్సిన మొత్తం {cur_num} రూపాయలు."
            return f"{customer_name}'s pending balance is {matched_balance_display}."
        if customer_name:
            if language == "hi-IN":
                return f"{customer_name} का कोई खाता नहीं मिला।"
            if language == "te-IN":
                return f"{customer_name} ఖాతా కనబడలేదు."
            return f"Could not find an existing khata for {customer_name}."
        return "Please tell me the customer name to check their balance."

    if needs_disambiguation and customer_name:
        if language == "hi-IN":
            return f"{customer_name} नाम के एक से अधिक ग्राहक हैं। पुष्टि करने से पहले सही ग्राहक चुनें।"
        if language == "te-IN":
            return f"{customer_name} పేరుతో పలువురు కస్టమర్లు ఉన్నారు. నిర్ధారించే ముందు సరైన కస్టమర్‌ను ఎంచుకోండి."
        return f"Multiple customers match {customer_name}. Please select the exact customer before confirming."

    if intent in {VoiceIntent.CREDIT, VoiceIntent.PAYMENT} and customer_name and amount_display:
        if is_new_customer:
            if language == "hi-IN":
                if intent == VoiceIntent.CREDIT:
                    return f"नया ग्राहक {customer_name}, {amt_num} रुपये उधार। पुष्टि करने के लिए हाँ और रद्द करने के लिए नहीं कहें।"
                return f"नया ग्राहक {customer_name}, {amt_num} रुपये जमा। पुष्टि करने के लिए हाँ और रद्द करने के लिए नहीं कहें।"
            if language == "te-IN":
                if intent == VoiceIntent.CREDIT:
                    return f"కొత్త కస్టమర్ {customer_name}, {amt_num} రూపాయలు బాకీ. నిర్ధారించడానికి అవును అని, రద్దు చేయడానికి వద్దు అని చెప్పండి."
                return f"కొత్త కస్టమర్ {customer_name}, {amt_num} రూపాయలు చెల్లింపు. నిర్ధారించడానికి అవును అని, రద్దు చేయడానికి వద్దు అని చెప్పండి."
            if intent == VoiceIntent.CREDIT:
                return f"New customer {customer_name}, {amount_display} credit. Say Okay to confirm or No to cancel."
            return f"New customer {customer_name}, {amount_display} payment. Say Okay to confirm or No to cancel."

        if current_balance_paise is not None and projected_balance_paise is not None:
            if language == "hi-IN":
                if intent == VoiceIntent.CREDIT:
                    return f"{customer_name} के खाते में वर्तमान बकाया {cur_num} रुपये है। {amt_num} रुपये जोड़ने पर कुल बकाया {proj_num} रुपये होगा। पुष्टि करने के लिए हाँ और रद्द करने के लिए नहीं कहें।"
                return f"{customer_name} के खाते में वर्तमान बकाया {cur_num} रुपये है। {amt_num} रुपये जमा करने पर शेष बकाया {proj_num} रुपये रहेगा। पुष्टि करने के लिए हाँ और रद्द करने के लिए नहीं कहें।"
            if language == "te-IN":
                if intent == VoiceIntent.CREDIT:
                    return f"{customer_name} ఖాతాలో ప్రస్తుతం {cur_num} రూపాయలు బాకీ ఉంది. మరో {amt_num} రూపాయలు జత చేస్తే మొత్తం {proj_num} రూపాయలు అవుతుంది. నిర్ధారించడానికి అవును అని, రద్దు చేయడానికి వద్దు అని చెప్పండి."
                return f"{customer_name} ఖాతాలో ప్రస్తుతం {cur_num} రూపాయలు బాకీ ఉంది. {amt_num} రూపాయలు చెల్లింపు నమోదు చేస్తే మిగిలిన బాకీ {proj_num} రూపాయలు అవుతుంది. నిర్ధారించడానికి అవును అని, రద్దు చేయడానికి వద్దు అని చెప్పండి."
            if intent == VoiceIntent.CREDIT:
                return f"{customer_name} owes {cur_disp}. Add {amount_display}, new balance {proj_disp}. Say Okay to confirm or No to cancel."
            return f"{customer_name} owes {cur_disp}. Record payment {amount_display}, new balance {proj_disp}. Say Okay to confirm or No to cancel."

    if intent in {VoiceIntent.CREDIT, VoiceIntent.PAYMENT} and customer_name and not amount_display:
        if language == "hi-IN":
            return f"{customer_name} के लिए सही राशि नहीं मिली। कृपया नीचे राशि दर्ज करें या दोबारा बोलें।"
        if language == "te-IN":
            return f"{customer_name} కోసం మొత్తం స్పష్టంగా వినిపించలేదు. దయచేసి క్రింద మొత్తం నమోదు చేయండి లేదా మళ్లీ చెప్పండి."
        return f"Missing amount for {customer_name}. Please enter the amount below or retry."

    if language == "hi-IN":
        return "पूरा विवरण समझ नहीं आया। कृपया नीचे सही जानकारी भरें या दोबारा बोलें।"
    if language == "te-IN":
        return "పూర్తి వివరాలు అర్థం కాలేదు. దయచేసి క్రింద వివరాలు సరిచేయండి లేదా మళ్లీ చెప్పండి."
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
    response_lang = (
        language
        if language in {"en-IN", "hi-IN", "te-IN", "ta-IN", "kn-IN"}
        else detected_lang
    )

    extracted_phone, text_no_phone = _extract_phone(normalized)
    amount_paise, has_multiple_amounts, text_no_amount = _extract_amount_paise(text_no_phone)
    intent, conflict_reason = _classify_intent(
        normalized, all_tokens, amount_paise, has_multiple_amounts
    )
    if '"' in transcript and intent in {VoiceIntent.CREDIT, VoiceIntent.PAYMENT, VoiceIntent.DELETE_CUSTOMER}:
        intent = VoiceIntent.UNKNOWN
        conflict_reason = "hypothetical_or_quoted"

    note = ""
    if intent in {VoiceIntent.CREDIT, VoiceIntent.PAYMENT}:
        note, text_no_amount = _extract_note(text_no_amount)
        if not note:
            note = _extract_item_noun_note(all_tokens)

    extracted_name = (
        None
        if intent in {VoiceIntent.CANCEL, VoiceIntent.SHOP_SUMMARY, VoiceIntent.REMINDER_QUERY}
        else _extract_customer_name(text_no_amount)
    )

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
    matched_balance_paise: Optional[int] = None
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
            matched_balance_paise = top.balance_paise
            matched_balance_display = top.balance_display
        else:
            is_new_customer = bool(extracted_name)
    else:
        is_new_customer = bool(extracted_name)

    tx_type: Optional[TransactionType] = None
    if intent == VoiceIntent.CREDIT:
        tx_type = TransactionType.CREDIT
    elif intent == VoiceIntent.PAYMENT:
        tx_type = TransactionType.PAYMENT

    current_balance_paise: Optional[int] = matched_balance_paise
    projected_balance_paise: Optional[int] = None
    if tx_type is not None:
        if current_balance_paise is None and is_new_customer and resolved_name:
            current_balance_paise = 0

        if current_balance_paise is not None and amount_paise is not None:
            projected_balance_paise = (
                current_balance_paise + amount_paise
                if tx_type == TransactionType.CREDIT
                else current_balance_paise - amount_paise
            )

    warnings: list[str] = []
    if conflict_reason == "multiple_amounts":
        warnings.append(
            "Multiple amounts detected in one command. Please speak one transaction at a time or edit manually."
        )
    elif conflict_reason == "conflicting_intents":
        warnings.append(
            "Conflicting credit and payment actions detected. Please clarify or choose Credit/Payment below."
        )
    elif conflict_reason == "ambiguous_i_paid":
        warnings.append(
            "Unclear direction ('I paid ...'). Choose Credit if adding udhaar, or Payment if customer paid you."
        )
    elif conflict_reason == "hypothetical_or_quoted":
        warnings.append(
            "Hypothetical or quoted command detected. Please speak a direct transaction command."
        )
    elif intent in {VoiceIntent.CREDIT, VoiceIntent.PAYMENT}:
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
            and conflict_reason is None
        )

    confidence = 0.0
    if intent in {VoiceIntent.CANCEL, VoiceIntent.SHOP_SUMMARY, VoiceIntent.REMINDER_QUERY}:
        confidence = 0.94
    elif intent == VoiceIntent.BALANCE_QUERY:
        confidence = 0.90 if matched_customer_id else (0.82 if candidates else 0.55)
    elif intent == VoiceIntent.TRANSACTION_HISTORY:
        confidence = 0.90 if matched_customer_id else (0.80 if candidates else 0.55)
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
        language=response_lang,
        customer_name=resolved_name,
        amount_paise=amount_paise,
        amount_display=amount_display,
        needs_disambiguation=needs_disambiguation,
        is_new_customer=is_new_customer,
        current_balance_paise=current_balance_paise,
        projected_balance_paise=projected_balance_paise,
        matched_balance_display=matched_balance_display,
        candidates=candidates,
        dashboard_summary=dashboard_summary,
        conflict_reason=conflict_reason,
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
            current_balance_paise=current_balance_paise,
            current_balance_display=(
                format_inr(current_balance_paise) if current_balance_paise is not None else None
            ),
            projected_balance_paise=projected_balance_paise,
            projected_balance_display=(
                format_inr(projected_balance_paise) if projected_balance_paise is not None else None
            ),
            note=note,
            language_detected=detected_lang,
            is_new_customer=is_new_customer,
        ),
        candidates=candidates,
        warnings=warnings,
        tts_prompt=tts_prompt,
        suggested_client_tx_id=f"vtx-{uuid.uuid4().hex[:16]}",
    )
