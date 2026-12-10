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
    transport: Optional[httpx.BaseTransport] = None,
) -> Optional[ProviderSendResult]:
    """Fail-closed unconditional allowlist: only TEST with an explicit httpx.MockTransport is permitted."""
    mode = (execution_mode or "").strip().upper()
    if mode != "TEST":
        if mode == "SIMULATION":
            code = "SIMULATION_MODE_NO_EXTERNAL_CALL"
        elif mode == "LIVE":
            code = "LIVE_MODE_DISABLED"
        else:
            code = "EXECUTION_MODE_BLOCKED"
        return ProviderSendResult(
            outcome="BLOCKED",
            provider_name=provider_name,
            outcome_code=code,
            error_summary=f"Execution mode '{mode or 'EMPTY'}' is blocked in Phase 15.",
        )
    if not isinstance(transport, httpx.MockTransport):
        return ProviderSendResult(
            outcome="BLOCKED",
            provider_name=provider_name,
            outcome_code="TEST_REQUIRES_MOCK_TRANSPORT",
            error_summary="TEST mode requires an injected offline httpx.MockTransport; real transports are blocked.",
        )
    return None
