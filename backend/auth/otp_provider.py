"""Provider-independent OTP delivery interface and development simulator."""

from __future__ import annotations

import json
import logging
import os
import time
from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

logger = logging.getLogger("voicekhata.otp")


@dataclass(frozen=True)
class OtpDeliveryResult:
    delivered: bool
    is_simulated: bool
    provider_name: str


class OtpDeliveryError(RuntimeError):
    """Raised when no valid OTP delivery provider is configured."""


class OtpDeliveryProvider(ABC):
    """Abstract interface for sending OTPs (allows swapping Fast2SMS/MSG91 later)."""

    @abstractmethod
    def send_otp(self, *, phone: str, otp: str, purpose: str) -> OtpDeliveryResult:
        """Deliver an OTP to `phone` for `purpose`."""


def prune_and_read_inbox(inbox_path: Path, now_ts: Optional[float] = None) -> list[dict[str, object]]:
    """Read dev OTP inbox, pruning all expired entries."""
    now = now_ts if now_ts is not None else time.time()
    if not inbox_path.is_file():
        return []
    try:
        raw = json.loads(inbox_path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return []
    except Exception:
        return []
    active = [
        item
        for item in raw
        if isinstance(item, dict) and float(item.get("expires_at", 0)) > now
    ]
    if len(active) != len(raw):
        inbox_path.write_text(json.dumps(active, indent=2), encoding="utf-8")
    return active


class SimulatedDevOtpProvider(OtpDeliveryProvider):
    """Development/test-only OTP simulator. Never permitted in production."""

    def __init__(
        self,
        *,
        expose_preview: bool = False,
        inbox_path: Optional[str | Path] = None,
        ttl_seconds: int = 300,
    ) -> None:
        self.expose_preview = expose_preview
        self.inbox_path = Path(inbox_path) if inbox_path else None
        self.ttl_seconds = ttl_seconds
        self._recent: deque[tuple[str, str, str]] = deque(maxlen=50)

    def send_otp(self, *, phone: str, otp: str, purpose: str) -> OtpDeliveryResult:
        self._recent.append((phone, purpose, otp))
        if self.expose_preview:
            logger.info("[DEV OTP SIMULATOR] phone=%s purpose=%s otp=%s", phone, purpose, otp)
        if self.inbox_path is not None:
            self._write_to_inbox(phone=phone, otp=otp, purpose=purpose)
        return OtpDeliveryResult(
            delivered=True,
            is_simulated=True,
            provider_name="dev_simulator",
        )

    def _write_to_inbox(self, *, phone: str, otp: str, purpose: str) -> None:
        assert self.inbox_path is not None
        self.inbox_path.parent.mkdir(parents=True, exist_ok=True)
        now = time.time()
        entries = prune_and_read_inbox(self.inbox_path, now_ts=now)
        entries.append(
            {
                "phone": phone,
                "purpose": purpose,
                "otp": otp,
                "expires_at": now + self.ttl_seconds,
            }
        )
        self.inbox_path.write_text(json.dumps(entries[-20:], indent=2), encoding="utf-8")
        try:
            os.chmod(self.inbox_path, 0o600)
        except OSError:
            pass

    def get_latest_for_test(self, phone: str, purpose: str | None = None) -> str | None:
        """In-process test helper to retrieve the latest simulated OTP."""
        for p, purp, code in reversed(self._recent):
            if p == phone and (purpose is None or purp == purpose):
                return code
        return None


class UnconfiguredProductionOtpProvider(OtpDeliveryProvider):
    """Fail-closed provider used in production until a real SMS/WhatsApp provider is wired."""

    def send_otp(self, *, phone: str, otp: str, purpose: str) -> OtpDeliveryResult:
        raise OtpDeliveryError(
            "No production OTP delivery provider is configured. Set up Fast2SMS/MSG91/WhatsApp."
        )
