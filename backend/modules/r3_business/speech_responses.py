"""Deterministic 5-language natural spoken response and amount formatter for Round 3."""

from __future__ import annotations

from typing import Optional

SUPPORTED_SPEECH_LANGUAGES = ("en-IN", "hi-IN", "te-IN", "ta-IN", "kn-IN")

_ONES = (
    "",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
)
_TENS = (
    "",
    "",
    "twenty",
    "thirty",
    "forty",
    "fifty",
    "sixty",
    "seventy",
    "eighty",
    "ninety",
)


def _int_to_english_words(n: int) -> str:
    """Convert non-negative integer into Indian-grouped English words (up to crores)."""
    if n == 0:
        return "zero"

    def _below_1000(num: int) -> str:
        parts: list[str] = []
        if num >= 100:
            parts.append(f"{_ONES[num // 100]} hundred")
            num %= 100
            if num > 0:
                parts.append("and")
        if num >= 20:
            tens_word = _TENS[num // 10]
            ones_word = _ONES[num % 10]
            parts.append(f"{tens_word} {ones_word}".strip())
        elif num > 0:
            parts.append(_ONES[num])
        return " ".join(parts)

    segments: list[str] = []
    crores = n // 10_000_000
    n %= 10_000_000
    lakhs = n // 100_000
    n %= 100_000
    thousands = n // 1_000
    remainder = n % 1_000

    if crores:
        segments.append(f"{_below_1000(crores)} crore")
    if lakhs:
        segments.append(f"{_below_1000(lakhs)} lakh")
    if thousands:
        segments.append(f"{_below_1000(thousands)} thousand")
    if remainder:
        if segments and remainder < 100:
            segments.append(f"and {_below_1000(remainder)}")
        else:
            segments.append(_below_1000(remainder))

    return " ".join(segments)


def normalize_speech_language(language: Optional[str]) -> str:
    cleaned = (language or "en-IN").strip()
    if cleaned in SUPPORTED_SPEECH_LANGUAGES:
        return cleaned
    low = cleaned.lower()
    if low.startswith("hi"):
        return "hi-IN"
    if low.startswith("te"):
        return "te-IN"
    if low.startswith("ta"):
        return "ta-IN"
    if low.startswith("kn"):
        return "kn-IN"
    return "en-IN"


def format_spoken_amount(paise: int, language: str = "en-IN") -> str:
    """Format integer paise into natural spoken text without currency symbols."""
    lang = normalize_speech_language(language)
    raw_paise = int(paise)
    is_negative = raw_paise < 0
    safe_paise = abs(raw_paise)
    rupees = safe_paise // 100
    rem_paise = safe_paise % 100

    prefix = ""
    if is_negative:
        prefix = {
            "en-IN": "minus ",
            "hi-IN": "माइनस ",
            "te-IN": "మైనస్ ",
            "ta-IN": "மைனஸ் ",
            "kn-IN": "ಮೈನಸ್ ",
        }.get(lang, "minus ")

    if lang == "en-IN":
        rupee_words = _int_to_english_words(rupees)
        rupee_unit = "rupee" if rupees == 1 else "rupees"
        if rem_paise == 0:
            return f"{prefix}{rupee_words} {rupee_unit}"
        paise_words = _int_to_english_words(rem_paise)
        paise_unit = "paisa" if rem_paise == 1 else "paise"
        if rupees == 0:
            return f"{prefix}{paise_words} {paise_unit}"
        return f"{prefix}{rupee_words} {rupee_unit} and {paise_words} {paise_unit}"

    if lang == "hi-IN":
        if rem_paise == 0:
            return f"{prefix}{rupees} रुपये"
        if rupees == 0:
            return f"{prefix}{rem_paise} पैसे"
        return f"{prefix}{rupees} रुपये और {rem_paise} पैसे"

    if lang == "te-IN":
        if rem_paise == 0:
            return f"{prefix}{rupees} రూపాయలు"
        if rupees == 0:
            return f"{prefix}{rem_paise} పైసలు"
        return f"{prefix}{rupees} రూపాయలు {rem_paise} పైసలు"

    if lang == "ta-IN":
        if rem_paise == 0:
            return f"{prefix}{rupees} ரூபாய்"
        if rupees == 0:
            return f"{prefix}{rem_paise} பைசா"
        return f"{prefix}{rupees} ரூபாய் {rem_paise} பைசா"

    # kn-IN
    if rem_paise == 0:
        return f"{prefix}{rupees} ರೂಪಾಯಿ"
    if rupees == 0:
        return f"{prefix}{rem_paise} ಪೈಸೆ"
    return f"{prefix}{rupees} ರೂಪಾಯಿ {rem_paise} ಪೈಸೆ"


def build_spoken_response(
    event: str,
    language: str = "en-IN",
    *,
    customer_name: str = "",
    amount_paise: int = 0,
    balance_paise: int = 0,
    count: int = 0,
) -> str:
    """Generate deterministic, shopkeeper-friendly spoken responses in all 5 languages."""
    lang = normalize_speech_language(language)
    amt = format_spoken_amount(amount_paise, lang)
    bal = format_spoken_amount(balance_paise, lang)
    name = customer_name.strip() or "Customer"

    templates: dict[str, dict[str, str]] = {
        "en-IN": {
            "credit_preview": f"Shall I add {amt} credit to {name}'s account?",
            "payment_preview": f"Shall I record a payment of {amt} from {name}?",
            "customer_create_preview": f"Shall I create a new customer named {name}?",
            "customer_already_exists": f"Customer {name} already exists in this shop.",
            "customer_created": f"Customer {name} has been added.",
            "credit_saved": f"Added {amt} credit to {name}'s account. Current balance is {bal}.",
            "payment_saved": f"The payment of {amt} from {name} has been recorded. Current balance is {bal}.",
            "cancelled": "The transaction has been cancelled.",
            "customer_balance": (
                f"{name} currently owes {bal}."
                if balance_paise > 0
                else f"{name} has no pending dues."
            ),
            "shop_summary": f"Total shop outstanding balance is {bal} across {count} customers.",
            "transaction_history": f"{name} has {count} recent transactions. Current balance is {bal}.",
            "unknown_customer": f"Could not find customer {name} in this shop. Please check the name or add the customer first.",
            "multiple_customers": f"Found multiple customers matching {name}. Please select the exact customer on screen.",
            "missing_amount": "Please specify a valid rupee amount.",
            "invalid_amount": "Please enter a valid positive rupee amount.",
            "overpayment": f"Payment of {amt} exceeds {name}'s outstanding balance of {bal}.",
            "ambiguous_command": "Command was unclear. Please repeat or edit the text.",
            "unsupported_command": "This command is not supported. Try recording credit, payment, or checking a balance.",
            "expired_confirmation": "This confirmation has expired or was cancelled. Please try again.",
            "duplicate_prevented": "This transaction was already recorded.",
            "network_error": "Unable to reach the server. Please check your connection and try again.",
        },
        "hi-IN": {
            "credit_preview": f"क्या मैं {name} के खाते में {amt} उधार जोड़ दूँ?",
            "payment_preview": f"क्या मैं {name} से {amt} का भुगतान दर्ज करूँ?",
            "customer_create_preview": f"क्या मैं {name} नाम का नया ग्राहक जोड़ दूँ?",
            "customer_already_exists": f"ग्राहक {name} इस दुकान में पहले से मौजूद है।",
            "customer_created": f"ग्राहक {name} को जोड़ दिया गया है।",
            "credit_saved": f"{name} के खाते में {amt} उधार जोड़ दिया गया है। अब बाकी {bal} है।",
            "payment_saved": f"{name} का {amt} का भुगतान दर्ज हो गया है। अब बाकी {bal} है।",
            "cancelled": "लेन-देन रद्द कर दिया गया है।",
            "customer_balance": (
                f"{name} का अभी {bal} उधार बाकी है।"
                if balance_paise > 0
                else f"{name} पर कोई बकाया नहीं है।"
            ),
            "shop_summary": f"दुकान का कुल बकाया {bal} है।",
            "transaction_history": f"{name} के {count} हाल के लेन-देन मिले। वर्तमान बकाया {bal} है।",
            "unknown_customer": f"इस दुकान में ग्राहक {name} नहीं मिला। कृपया नाम जांचें।",
            "multiple_customers": f"{name} नाम से एक से अधिक ग्राहक मिले। कृपया स्क्रीन पर सही ग्राहक चुनें।",
            "missing_amount": "कृपया सही राशि बताएं।",
            "invalid_amount": "कृपया शून्य से अधिक मान्य राशि बोलें।",
            "overpayment": f"{amt} का भुगतान {name} के बकाया {bal} से अधिक है।",
            "ambiguous_command": "आदेश स्पष्ट नहीं था। कृपया दोबारा बोलें या टेक्स्ट बदलें।",
            "unsupported_command": "यह आदेश समर्थित नहीं है। उधार, भुगतान या बकाया पूछें।",
            "expired_confirmation": "यह पुष्टि समाप्त या रद्द हो चुकी है। कृपया फिर से प्रयास करें।",
            "duplicate_prevented": "यह लेन-देन पहले ही दर्ज किया जा चुका है।",
            "network_error": "सर्वर से संपर्क नहीं हो पा रहा है। कृपया नेटवर्क जांचें।",
        },
        "te-IN": {
            "credit_preview": f"{name} ఖాతాలో {amt} అప్పుగా నమోదు చేయాలా?",
            "payment_preview": f"{name} చెల్లించిన {amt} నమోదు చేయాలా?",
            "customer_create_preview": f"{name} అనే కొత్త కస్టమర్‌ను జోడించాలా?",
            "customer_already_exists": f"కస్టమర్ {name} ఇప్పటికే ఈ దుకాణంలో ఉన్నారు.",
            "customer_created": f"కస్టమర్ {name} జోడించబడ్డారు.",
            "credit_saved": f"{name} ఖాతాలో {amt} అప్పు నమోదు చేశాను. ప్రస్తుత బాకీ {bal}.",
            "payment_saved": f"{amt} చెల్లింపు నమోదు చేశాను. ప్రస్తుత బాకీ {bal}.",
            "cancelled": "లావాదేవీ రద్దు చేయబడింది.",
            "customer_balance": (
                f"{name} ప్రస్తుతం {bal} బాకీ ఉన్నాడు."
                if balance_paise > 0
                else f"{name} పై ఎలాంటి బాకీ లేదు."
            ),
            "shop_summary": f"దుకాణం మొత్తం బాకీ {bal}.",
            "transaction_history": f"{name} కు ఇటీవలి {count} లావాదేవీలు ఉన్నాయి. ప్రస్తుత బాకీ {bal}.",
            "unknown_customer": f"ఈ దుకాణంలో {name} కస్టమర్ కనుగొనబడలేదు. దయచేసి పేరు సరిచూడండి.",
            "multiple_customers": f"{name} పేరుతో ఒకరి కంటే ఎక్కువ కస్టమర్లు ఉన్నారు. దయచేసి స్క్రీన్‌పై ఎంచుకోండి.",
            "missing_amount": "దయచేసి సరైన మొత్తాన్ని చెప్పండి.",
            "invalid_amount": "దయచేసి సున్నా కంటే ఎక్కువ సరైన మొత్తాన్ని చెప్పండి.",
            "overpayment": f"{amt} చెల్లింపు {name} బాకీ {bal} కంటే ఎక్కువగా ఉంది.",
            "ambiguous_command": "ఆదేశం స్పష్టంగా లేదు. దయచేసి మళ్లీ చెప్పండి లేదా సవరించండి.",
            "unsupported_command": "ఈ ఆదేశానికి మద్దతు లేదు. అప్పు, చెల్లింపు లేదా బాకీ అడగండి.",
            "expired_confirmation": "ఈ నిర్ధారణ గడువు ముగిసింది లేదా రద్దు చేయబడింది. మళ్లీ ప్రయత్నించండి.",
            "duplicate_prevented": "ఈ లావాదేవీ ఇప్పటికే నమోదు చేయబడింది.",
            "network_error": "సర్వర్‌కు కనెక్ట్ కాలేకపోయాము. ఇంటర్నెట్ తనిఖీ చేయండి.",
        },
        "ta-IN": {
            "credit_preview": f"{name} கணக்கில் {amt} கடன் சேர்க்கலாமா?",
            "payment_preview": f"{name} செலுத்திய {amt} பதிவு செய்யலாமா?",
            "customer_create_preview": f"{name} என்ற புதிய வாடிக்கையாளரைச் சேர்க்கலாமா?",
            "customer_already_exists": f"வாடிக்கையாளர் {name} ஏற்கனவே இந்தக் கடையில் உள்ளார்.",
            "customer_created": f"வாடிக்கையாளர் {name} சேர்க்கப்பட்டார்.",
            "credit_saved": f"{name} கணக்கில் {amt} கடன் சேர்க்கப்பட்டது. தற்போதைய பாக்கி {bal}.",
            "payment_saved": f"{amt} செலுத்தியது பதிவு செய்யப்பட்டது. தற்போதைய பாக்கி {bal}.",
            "cancelled": "பரிவர்த்தனை ரத்து செய்யப்பட்டது.",
            "customer_balance": (
                f"{name} தற்போது {bal} பாக்கி வைத்துள்ளார்."
                if balance_paise > 0
                else f"{name} கணக்கில் பாக்கி இல்லை."
            ),
            "shop_summary": f"கடையின் மொத்த பாக்கி {bal}.",
            "transaction_history": f"{name} கணக்கில் {count} சமீபத்திய பரிவர்த்தனைகள் உள்ளன. பாக்கி {bal}.",
            "unknown_customer": f"இந்தக் கடையில் வாடிக்கையாளர் {name} கிடைக்கவில்லை. பெயரைச் சரிபார்க்கவும்.",
            "multiple_customers": f"{name} என்ற பெயரில் பலர் உள்ளனர். திரையில் சரியான வாடிக்கையாளரைத் தேர்ந்தெடுக்கவும்.",
            "missing_amount": "தயவுசெய்து சரியான தொகையைச் சொல்லுங்கள்.",
            "invalid_amount": "பூஜ்யத்தை விட அதிகமான சரியான தொகையைச் சொல்லுங்கள்.",
            "overpayment": f"{amt} தொகை {name} பாக்கி {bal} விட அதிகமாக உள்ளது.",
            "ambiguous_command": "கட்டளை தெளிவாக இல்லை. மீண்டும் பேசவும் அல்லது திருத்தவும்.",
            "unsupported_command": "இந்தக் கட்டளை ஆதரிக்கப்படவில்லை. கடன், வரவு அல்லது பாக்கி கேளுங்கள்.",
            "expired_confirmation": "இந்த உறுதிப்படுத்தல் காலாவதியானது அல்லது ரத்து செய்யப்பட்டது. மீண்டும் முயற்சிக்கவும்.",
            "duplicate_prevented": "இந்தப் பரிவர்த்தனை ஏற்கனவே பதிவு செய்யப்பட்டுள்ளது.",
            "network_error": "சேவையகத்துடன் இணைக்க முடியவில்லை. இணையத்தைச் சரிபார்க்கவும்.",
        },
        "kn-IN": {
            "credit_preview": f"{name} ಖಾತೆಗೆ {amt} ಸಾಲ ಸೇರಿಸಬೇಕೇ?",
            "payment_preview": f"{name} ಪಾವತಿಸಿದ {amt} ದಾಖಲಿಸಬೇಕೇ?",
            "customer_create_preview": f"{name} ಎಂಬ ಹೊಸ ಗ್ರಾಹಕರನ್ನು ಸೇರಿಸಬೇಕೇ?",
            "customer_already_exists": f"ಗ್ರಾಹಕ {name} ಈಗಾಗಲೇ ಈ ಅಂಗಡಿಯಲ್ಲಿ ಇದ್ದಾರೆ.",
            "customer_created": f"ಗ್ರಾಹಕ {name} ಅವರನ್ನು ಸೇರಿಸಲಾಗಿದೆ.",
            "credit_saved": f"{name} ಖಾತೆಗೆ {amt} ಸಾಲ ಸೇರಿಸಲಾಗಿದೆ. ಪ್ರಸ್ತುತ ಬಾಕಿ {bal}.",
            "payment_saved": f"{amt} ಪಾವತಿಯನ್ನು ದಾಖಲಿಸಲಾಗಿದೆ. ಪ್ರಸ್ತುತ ಬಾಕಿ {bal}.",
            "cancelled": "ವ್ಯವಹಾರವನ್ನು ರದ್ದುಗೊಳಿಸಲಾಗಿದೆ.",
            "customer_balance": (
                f"{name} ಪ್ರಸ್ತುತ {bal} ಬಾಕಿ ಉಳಿಸಿಕೊಂಡಿದ್ದಾರೆ."
                if balance_paise > 0
                else f"{name} ಅವರಿಗೆ ಯಾವುದೇ ಬಾಕಿ ಇಲ್ಲ."
            ),
            "shop_summary": f"ಅಂಗಡಿಯ ಒಟ್ಟು ಬಾಕಿ {bal}.",
            "transaction_history": f"{name} ಅವರ ಇತ್ತೀಚಿನ {count} ವಹಿವಾಟುಗಳು ಇವೆ. ಪ್ರಸ್ತುತ ಬಾಕಿ {bal}.",
            "unknown_customer": f"ಈ ಅಂಗಡಿಯಲ್ಲಿ ಗ್ರಾಹಕ {name} ಕಂಡುಬಂದಿಲ್ಲ. ದಯವಿಟ್ಟು ಹೆಸರನ್ನು ಪರಿಶೀಲಿಸಿ.",
            "multiple_customers": f"{name} ಹೆಸರಿನಲ್ಲಿ ಒಂದಕ್ಕಿಂತ ಹೆಚ್ಚು ಗ್ರಾಹಕರಿದ್ದಾರೆ. ದಯವಿಟ್ಟು ಪರದೆಯ ಮೇಲೆ ಆಯ್ಕೆಮಾಡಿ.",
            "missing_amount": "ದಯವಿಟ್ಟು ಸರಿಯಾದ ಮೊತ್ತವನ್ನು ತಿಳಿಸಿ.",
            "invalid_amount": "ದಯವಿಟ್ಟು ಸೊನ್ನೆಗಿಂತ ಹೆಚ್ಚಿನ ಮಾನ್ಯ ಮೊತ್ತವನ್ನು ತಿಳಿಸಿ.",
            "overpayment": f"{amt} ಪಾವತಿಯು {name} ಬಾಕಿ {bal} ಗಿಂತ ಹೆಚ್ಚಾಗಿದೆ.",
            "ambiguous_command": "ಆದೇಶ ಸ್ಪಷ್ಟವಾಗಿಲ್ಲ. ದಯವಿಟ್ಟು ಮತ್ತೆ ಹೇಳಿ ಅಥವಾ ತಿದ್ದುಪಡಿ ಮಾಡಿ.",
            "unsupported_command": "ಈ ಆದೇಶಕ್ಕೆ ಬೆಂಬಲವಿಲ್ಲ. ಸಾಲ, ಪಾವತಿ ಅಥವಾ ಬಾಕಿ ಕೇಳಿ.",
            "expired_confirmation": "ಈ ದೃಢೀಕರಣ ಅವಧಿ ಮುಗಿದಿದೆ ಅಥವಾ ರದ್ದಾಗಿದೆ. ಮತ್ತೆ ಪ್ರಯತ್ನಿಸಿ.",
            "duplicate_prevented": "ಈ ವಹಿವಾಟು ಈಗಾಗಲೇ ದಾಖಲಾಗಿದೆ.",
            "network_error": "ಸರ್ವರ್‌ಗೆ ಸಂಪರ್ಕಿಸಲು ಸಾಧ್ಯವಾಗಲಿಲ್ಲ. ಇಂಟರ್ನೆಟ್ ಪರಿಶೀಲಿಸಿ.",
        },
    }

    lang_map = templates.get(lang, templates["en-IN"])
    return lang_map.get(event, templates["en-IN"].get(event, ""))
