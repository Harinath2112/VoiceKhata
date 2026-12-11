"""Password hashing (scrypt), policy validation, recovery codes, and bounded concurrency."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import threading
import unicodedata
from typing import Optional

SCRYPT_PREFIX = "vk-scrypt"
SCRYPT_VERSION = "v1"
SCRYPT_N = 32768
SCRYPT_R = 8
SCRYPT_P = 3
SCRYPT_DKLEN = 64
SCRYPT_SALT_BYTES = 16
SCRYPT_MAXMEM = 64 * 1024 * 1024
MIN_PASSWORD_LENGTH = 15
MAX_PASSWORD_LENGTH = 128

_HASH_SEMAPHORE = threading.BoundedSemaphore(2)
_HASH_ACQUIRE_TIMEOUT_SECONDS = 3.0

_COMMON_PASSWORDS_LOWER = frozenset(
    {
        "123456789012345",
        "1234567890123456",
        "0123456789012345",
        "000000000000000",
        "111111111111111",
        "999999999999999",
        "aaaaaaaaaaaaaaa",
        "password1234567",
        "passwordpassword",
        "qwertyuiopasdfg",
        "qwerty123456789",
        "letmein12345678",
        "welcome12345678",
        "admin1234567890",
        "voicekhata12345",
        "voicekhatapassword",
        "srilakshmikiran",
        "kirana123456789",
        "iloveyou1234567",
        "changeme1234567",
    }
)

_DUMMY_HASH_LOCK = threading.Lock()
_DUMMY_HASH_CACHE: Optional[str] = None


class PasswordPolicyError(ValueError):
    """Raised when a password violates policy rules, with a stable machine error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class PasswordBusyError(RuntimeError):
    """Raised when concurrent scrypt hashing capacity is temporarily saturated."""


def normalize_password_unicode(password: str) -> str:
    """Apply consistent NFKC normalization without truncating or stripping user spaces."""
    if not isinstance(password, str):
        raise PasswordPolicyError("PASSWORD_INVALID", "Password must be a text string.")
    normalized = unicodedata.normalize("NFKC", password)
    if "\x00" in normalized or any(ord(ch) < 32 or ord(ch) == 127 for ch in normalized):
        raise PasswordPolicyError(
            "PASSWORD_INVALID_CHARS",
            "Password cannot contain control characters.",
        )
    return normalized


def validate_password_policy(
    password: str,
    confirm_password: str,
    *,
    phone: str = "",
    shop_name: str = "",
) -> str:
    """Validate password length, confirmation, Unicode rules, and local predictable-password checks."""
    norm_pw = normalize_password_unicode(password)
    norm_confirm = normalize_password_unicode(confirm_password)

    if len(norm_pw) < MIN_PASSWORD_LENGTH:
        raise PasswordPolicyError(
            "PASSWORD_TOO_SHORT",
            f"Password must be at least {MIN_PASSWORD_LENGTH} characters long.",
        )
    if len(norm_pw) > MAX_PASSWORD_LENGTH:
        raise PasswordPolicyError(
            "PASSWORD_TOO_LONG",
            f"Password must not exceed {MAX_PASSWORD_LENGTH} characters.",
        )
    if not hmac.compare_digest(norm_pw.encode("utf-8"), norm_confirm.encode("utf-8")):
        raise PasswordPolicyError(
            "PASSWORD_CONFIRMATION_MISMATCH",
            "Password and confirmation password do not match.",
        )

    compact = re.sub(r"[\s\-_\.]+", "", norm_pw).lower()
    if norm_pw.lower() in _COMMON_PASSWORDS_LOWER or compact in _COMMON_PASSWORDS_LOWER:
        raise PasswordPolicyError(
            "PASSWORD_TOO_COMMON",
            "Choose a less predictable password or passphrase.",
        )
    if len(set(norm_pw.lower())) <= 2:
        raise PasswordPolicyError(
            "PASSWORD_TOO_COMMON",
            "Password cannot consist of repeated characters.",
        )

    digits_only = re.sub(r"\D+", "", phone)
    if len(digits_only) >= 10 and digits_only[-10:] in re.sub(r"\D+", "", norm_pw):
        raise PasswordPolicyError(
            "PASSWORD_TOO_COMMON",
            "Password cannot contain your mobile number.",
        )

    clean_shop = re.sub(r"[\s\-_\.]+", "", shop_name).lower()
    if len(clean_shop) >= 4 and clean_shop in compact and len(compact) <= len(clean_shop) + 4:
        raise PasswordPolicyError(
            "PASSWORD_TOO_COMMON",
            "Password is too close to the shop name.",
        )

    return norm_pw


def _run_scrypt(pw_bytes: bytes, salt: bytes, *, n: int, r: int, p: int) -> bytes:
    if not _HASH_SEMAPHORE.acquire(timeout=_HASH_ACQUIRE_TIMEOUT_SECONDS):
        raise PasswordBusyError("Authentication service is temporarily busy. Please retry shortly.")
    try:
        return hashlib.scrypt(
            pw_bytes,
            salt=salt,
            n=n,
            r=r,
            p=p,
            maxmem=SCRYPT_MAXMEM,
            dklen=SCRYPT_DKLEN,
        )
    finally:
        _HASH_SEMAPHORE.release()


def hash_password(
    password: str,
    *,
    n: int = SCRYPT_N,
    r: int = SCRYPT_R,
    p: int = SCRYPT_P,
) -> str:
    """Hash a normalized password using scrypt with a unique 16-byte salt and versioned format."""
    norm_pw = normalize_password_unicode(password)
    if n < 1024 or (n & (n - 1)) != 0 or r < 1 or p < 1:
        raise ValueError("Invalid scrypt parameters.")
    if 128 * n * r > SCRYPT_MAXMEM:
        raise ValueError("Requested scrypt parameters exceed maxmem bound.")
    salt = secrets.token_bytes(SCRYPT_SALT_BYTES)
    derived = _run_scrypt(norm_pw.encode("utf-8"), salt, n=n, r=r, p=p)
    salt_b64 = base64.b64encode(salt).decode("ascii")
    derived_b64 = base64.b64encode(derived).decode("ascii")
    return f"{SCRYPT_PREFIX}${SCRYPT_VERSION}$n={n},r={r},p={p}${salt_b64}${derived_b64}"


def verify_password(
    password: str,
    encoded_hash: str,
    *,
    min_n: int = SCRYPT_N,
    min_r: int = SCRYPT_R,
    min_p: int = SCRYPT_P,
) -> bool:
    """Verify a password against a versioned scrypt hash with strict parameter bounds."""
    if not password or not encoded_hash or not isinstance(encoded_hash, str):
        return False
    parts = encoded_hash.split("$")
    if len(parts) != 5 or parts[0] != SCRYPT_PREFIX or parts[1] != SCRYPT_VERSION:
        return False
    m = re.fullmatch(r"n=(\d+),r=(\d+),p=(\d+)", parts[2])
    if not m:
        return False
    n, r, p = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if (
        n < min_n
        or n > 65536
        or (n & (n - 1)) != 0
        or r < min_r
        or r > 16
        or p < min_p
        or p > 8
    ):
        return False
    if 128 * n * r > SCRYPT_MAXMEM:
        return False
    try:
        salt = base64.b64decode(parts[3].encode("ascii"), validate=True)
        expected = base64.b64decode(parts[4].encode("ascii"), validate=True)
    except Exception:
        return False
    if len(salt) < SCRYPT_SALT_BYTES or len(expected) != SCRYPT_DKLEN:
        return False
    try:
        norm_pw = normalize_password_unicode(password)
    except PasswordPolicyError:
        return False
    actual = _run_scrypt(norm_pw.encode("utf-8"), salt, n=n, r=r, p=p)
    return hmac.compare_digest(actual, expected)


def verify_dummy_password(password: str, *, n: int = SCRYPT_N, r: int = SCRYPT_R, p: int = SCRYPT_P) -> None:
    """Execute bounded dummy scrypt verification to equalize nonexistent/passwordless login timing."""
    global _DUMMY_HASH_CACHE
    with _DUMMY_HASH_LOCK:
        if _DUMMY_HASH_CACHE is None:
            _DUMMY_HASH_CACHE = hash_password("voicekhata-dummy-timing-equalizer-2026", n=n, r=r, p=p)
        dummy_hash = _DUMMY_HASH_CACHE
    verify_password(password or "dummy", dummy_hash, min_n=n, min_r=r, min_p=p)


def generate_recovery_codes(count: int = 10) -> list[str]:
    """Generate independent single-use recovery codes with 128 bits of entropy each."""
    codes: list[str] = []
    for _ in range(count):
        raw_hex = secrets.token_hex(16).upper()
        groups = [raw_hex[i : i + 4] for i in range(0, 32, 4)]
        codes.append("-".join(groups))
    return codes


def normalize_recovery_code(raw_code: str) -> str:
    """Normalize a user-supplied recovery code (case-insensitive, ignoring hyphens/spaces)."""
    return re.sub(r"[\s\-]+", "", raw_code.strip()).upper()


def compute_recovery_code_digest(*, secret: str, user_id: int, code: str) -> str:
    """Compute a domain-separated HMAC-SHA256 digest bound to user_id and normalized recovery code."""
    norm = normalize_recovery_code(code)
    msg = f"recovery-code-v1|{user_id}|{norm}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def generate_high_entropy_secret() -> str:
    """Generate a 192-bit URL-safe secret for restricted registration grants or employee invitations."""
    return secrets.token_urlsafe(24)


def compute_registration_grant_digest(*, secret: str, phone: str, grant_code: str) -> str:
    """Compute a domain-separated HMAC-SHA256 digest for a phone-bound registration grant."""
    msg = f"reg-grant-v1|{phone}|{grant_code.strip()}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def compute_invite_secret_digest(
    *, secret: str, shop_id: int, phone: str, invite_secret: str
) -> str:
    """Compute a domain-separated HMAC-SHA256 digest bound to shop, phone, and invitation secret."""
    msg = f"emp-invite-v1|{shop_id}|{phone}|{invite_secret.strip()}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
