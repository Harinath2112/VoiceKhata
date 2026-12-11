"""Domain models and money-formatting helpers for VoiceKhata.

All monetary values are represented strictly as integer paise (1 INR = 100 paise)
to avoid floating-point rounding bugs in financial calculations.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext
from enum import Enum
from typing import Optional


class TransactionType(str, Enum):
    """Supported ledger entry types."""

    CREDIT = "CREDIT"    # Customer took goods on credit (increases balance owed)
    PAYMENT = "PAYMENT"  # Customer paid money back (decreases balance owed)


class VoiceIntent(str, Enum):
    """Parsed intent from a merchant voice transcript."""

    CREDIT = "CREDIT"
    PAYMENT = "PAYMENT"
    BALANCE_QUERY = "BALANCE_QUERY"
    TRANSACTION_HISTORY = "TRANSACTION_HISTORY"
    DELETE_CUSTOMER = "DELETE_CUSTOMER"
    CREATE_CUSTOMER = "CREATE_CUSTOMER"
    SHOP_SUMMARY = "SHOP_SUMMARY"
    REMINDER_QUERY = "REMINDER_QUERY"
    CANCEL = "CANCEL"
    UNKNOWN = "UNKNOWN"


MAX_TRANSACTION_PAISE = 100_000_000_000  # ₹100,00,00,000.00 (10^11 paise)
MAX_CUSTOMER_BALANCE_PAISE = 1_000_000_000_000  # ₹1,000,00,00,000.00 (10^12 paise)
MAX_SAFE_JS_INTEGER = 9_007_199_254_740_991  # 2^53 - 1 exact JSON/IEEE-754 integer bound
_MAX_RUPEES_INPUT = Decimal(MAX_CUSTOMER_BALANCE_PAISE // 100)


def ensure_js_safe_aggregate(value: int, label: str = "Aggregate total") -> int:
    """Fail closed if an aggregate integer paise value cannot be represented exactly in JS JSON."""
    iv = int(value)
    if abs(iv) > MAX_SAFE_JS_INTEGER:
        raise ValueError(f"{label} exceeds exact JavaScript safe integer range ({MAX_SAFE_JS_INTEGER} paise).")
    return iv


def rupees_to_paise(value: Decimal | str | int) -> int:
    """Convert a rupee value (Decimal, str, or int) to integer paise safely.

    Rejects floats, non-finite values, scientific notation strings, and oversized
    inputs before decimal quantization to prevent overflow or precision loss.
    """
    if isinstance(value, (bool, float)):
        raise ValueError("Boolean and float amounts are not permitted; pass Decimal, str, or int.")
    if isinstance(value, str):
        raw = value.strip()
        if not raw or len(raw) > 64 or "e" in raw.lower():
            raise ValueError("Invalid or unsupported monetary amount format.")
        try:
            dec = Decimal(raw)
        except InvalidOperation as exc:
            raise ValueError(f"Invalid monetary amount: {value!r}") from exc
    else:
        try:
            dec = value if isinstance(value, Decimal) else Decimal(str(value).strip())
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"Invalid monetary amount: {value!r}") from exc

    if not dec.is_finite():
        raise ValueError("Monetary amount must be finite.")
    if abs(dec) > _MAX_RUPEES_INPUT:
        raise ValueError("Monetary amount exceeds supported limit.")

    sign, digits, exp = dec.as_tuple()
    if not isinstance(exp, int):
        raise ValueError("Monetary amount must be finite.")
    if exp < -2:
        extra_frac = digits[exp + 2 :] if len(digits) > (-exp - 2) else digits
        if any(d != 0 for d in extra_frac):
            raise ValueError("Monetary amount cannot have fractional paise (more than 2 decimal places).")
    with localcontext() as dec_ctx:
        dec_ctx.prec = max(64, len(digits) + 8)
        return int(dec.scaleb(2))


def paise_to_rupees_str(paise: int) -> str:
    """Format integer paise as an exact decimal rupee string without floats."""
    sign = "-" if paise < 0 else ""
    abs_paise = abs(paise)
    rupees, rem_paise = divmod(abs_paise, 100)
    if rem_paise == 0:
        return f"{sign}{rupees}"
    return f"{sign}{rupees}.{rem_paise:02d}"


def format_inr(paise: int) -> str:
    """Format integer paise with the Indian Rupee symbol (e.g., '₹1,250.50')."""
    sign = "-" if paise < 0 else ""
    abs_paise = abs(paise)
    rupees, rem_paise = divmod(abs_paise, 100)
    formatted_rupees = _format_indian_grouping(rupees)
    if rem_paise == 0:
        return f"{sign}₹{formatted_rupees}"
    return f"{sign}₹{formatted_rupees}.{rem_paise:02d}"


def _format_indian_grouping(number: int) -> str:
    """Apply Indian numbering system commas (e.g., 12,34,567)."""
    s = str(number)
    if len(s) <= 3:
        return s
    last_three = s[-3:]
    rest = s[:-3]
    groups = []
    while len(rest) > 2:
        groups.append(rest[-2:])
        rest = rest[:-2]
    if rest:
        groups.append(rest)
    return ",".join(reversed(groups)) + "," + last_three


def normalize_name(name: str) -> str:
    """Normalize a customer name for consistent search and matching."""
    return " ".join(name.strip().lower().split())


@dataclass(frozen=True)
class Customer:
    """Customer khata account."""

    id: int
    name: str
    normalized_name: str
    phone: Optional[str]
    preferred_language: str
    reminder_consent: bool
    balance_paise: int
    notes: str
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class Transaction:
    """Immutable ledger transaction entry."""

    id: int
    client_tx_id: str
    customer_id: int
    tx_type: TransactionType
    amount_paise: int
    balance_after_paise: int
    note: str
    source: str
    raw_transcript: Optional[str]
    language_hint: Optional[str]
    created_at: str


@dataclass(frozen=True)
class ReminderLog:
    """Simulated monthly reminder log entry."""

    id: int
    customer_id: int
    channel: str
    language: str
    balance_paise: int
    message_text: str
    is_simulated: bool
    created_at: str
