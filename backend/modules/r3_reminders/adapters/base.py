"""Base contracts and safety guards for external messaging provider adapters."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional, Protocol

import httpx

from ..config import PHASE_15_LIVE_DELIVERY_ENABLED


@dataclass(frozen=True)
class ProviderSendRequest:
    recipient_phone: str
    message_text: str
    idempotency_key: str
    template_name: str
    template_language: str
    template_variables: Mapping[str, str]
    sender_ref: str
    account_ref: str
    execution_mode: str
    live_enabled: bool
    dlt_entity_id: str = ""
    dlt_template_id: str = ""
    estimated_cost_paise: int = 0


@dataclass(frozen=True)
class ProviderSendResult:
    outcome: str  # ACCEPTED | TEST_COMPLETED | DELIVERY_UNKNOWN | RETRYABLE_FAILURE | PERMANENT_FAILURE | BLOCKED
    provider_name: str
    provider_message_id: Optional[str] = None
    http_status: Optional[int] = None
    outcome_code: str = ""
    error_summary: Optional[str] = None
    retryable: bool = False
    ambiguous_timeout: bool = False


class MessagingAdapter(Protocol):
    provider_name: str

    def build_request_payload(self, req: ProviderSendRequest) -> dict[str, Any]:
        ...

    def send(self, req: ProviderSendRequest) -> ProviderSendResult:
        ...


def check_adapter_safety_gate(
    *,
    provider_name: str,
    execution_mode: str,
    live_enabled: bool,
    has_mock_transport: bool,
    transport: Optional[httpx.BaseTransport] = None,
) -> Optional[ProviderSendResult]:
    """Fail-closed guard preventing accidental real network calls when live mode is disabled."""
    mode = (execution_mode or "SIMULATION").upper()
    if mode == "SIMULATION":
        return ProviderSendResult(
            outcome="BLOCKED",
            provider_name=provider_name,
            outcome_code="SIMULATION_MODE_NO_EXTERNAL_CALL",
            error_summary="External provider adapter cannot run in SIMULATION mode.",
        )
    if mode == "LIVE" and (not PHASE_15_LIVE_DELIVERY_ENABLED or not live_enabled):
        return ProviderSendResult(
            outcome="BLOCKED",
            provider_name=provider_name,
            outcome_code="LIVE_MODE_DISABLED",
            error_summary="Live external messaging is disabled.",
        )
    if mode == "TEST":
        is_offline_mock = isinstance(transport, httpx.MockTransport) or (
            transport is None and has_mock_transport
        )
        if not is_offline_mock:
            return ProviderSendResult(
                outcome="BLOCKED",
                provider_name=provider_name,
                outcome_code="TEST_REQUIRES_MOCK_TRANSPORT",
                error_summary="TEST mode requires an injected offline httpx.MockTransport; real transports are blocked.",
            )
    return None
