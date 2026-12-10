"""Provider-independent messaging abstraction and deterministic Phase 14 simulators."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Callable, Optional, Protocol


@dataclass(frozen=True)
class DeliveryOutcome:
    success: bool
    retryable: bool
    provider_ref: Optional[str]
    error_code: Optional[str]
    error_message: Optional[str]
    is_simulated: bool = True


class MessagingProvider(Protocol):
    channel: str

    def send(
        self,
        *,
        recipient_phone: str,
        message_text: str,
        idempotency_key: str,
        template_id: str,
        template_variables: dict[str, str],
    ) -> DeliveryOutcome: ...


FailureInjector = Callable[[str, str, int], Optional[DeliveryOutcome]]


class DeterministicSimulatedProvider:
    """Offline simulation provider for Phase 14. Never makes network calls."""

    def __init__(
        self,
        channel: str,
        *,
        failure_injector: Optional[FailureInjector] = None,
    ) -> None:
        self.channel = channel.upper()
        self._failure_injector = failure_injector

    def send(
        self,
        *,
        recipient_phone: str,
        message_text: str,
        idempotency_key: str,
        template_id: str,
        template_variables: dict[str, str],
        attempt_number: int = 1,
    ) -> DeliveryOutcome:
        if self._failure_injector is not None:
            injected = self._failure_injector(self.channel, recipient_phone, attempt_number)
            if injected is not None:
                return injected
        prefix = "sim_wa" if self.channel == "WHATSAPP" else "sim_sms"
        return DeliveryOutcome(
            success=True,
            retryable=False,
            provider_ref=f"{prefix}_{uuid.uuid4().hex[:14]}",
            error_code=None,
            error_message=None,
            is_simulated=True,
        )


def ensure_live_provider_disabled() -> None:
    """Fail-closed guard: real external delivery is unavailable in Phase 14."""
    raise RuntimeError(
        "Live SMS/WhatsApp delivery is disabled in Phase 14. Only SIMULATION mode is available."
    )
