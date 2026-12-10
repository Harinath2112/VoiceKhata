"""Twilio Programmable Messaging SMS adapter with India DLT metadata (offline-testable)."""

from __future__ import annotations

from typing import Any, Optional

import httpx

from .base import ProviderSendRequest, ProviderSendResult, check_adapter_safety_gate

TWILIO_API_ORIGIN = "https://api.twilio.com"
TWILIO_API_VERSION = "2010-04-01"


class TwilioSmsAdapter:
    provider_name = "TWILIO_PROGRAMMABLE_SMS"

    def __init__(
        self,
        *,
        account_sid: str = "",
        auth_token: str = "",
        timeout_seconds: float = 10.0,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        self._account_sid = (account_sid or "").strip()
        self._auth_token = (auth_token or "").strip()
        self._timeout = max(0.5, min(30.0, float(timeout_seconds)))
        self._transport = transport

    def endpoint_url(self, account_sid: str) -> str:
        clean_sid = "".join(ch for ch in (account_sid or "") if ch.isalnum())
        return f"{TWILIO_API_ORIGIN}/{TWILIO_API_VERSION}/Accounts/{clean_sid}/Messages.json"

    def build_request_payload(self, req: ProviderSendRequest) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "To": f"+91{req.recipient_phone}",
            "Body": req.message_text,
        }
        if req.sender_ref.startswith("MG"):
            payload["MessagingServiceSid"] = req.sender_ref
        else:
            payload["From"] = req.sender_ref
        if req.dlt_entity_id:
            payload["DltPEId"] = req.dlt_entity_id
        if req.dlt_template_id:
            payload["DltTemplateId"] = req.dlt_template_id
        return payload

    def send(self, req: ProviderSendRequest) -> ProviderSendResult:
        gate = check_adapter_safety_gate(
            provider_name=self.provider_name,
            execution_mode=req.execution_mode,
            live_enabled=req.live_enabled,
            has_mock_transport=isinstance(self._transport, httpx.MockTransport),
            transport=self._transport,
        )
        if gate is not None:
            return gate
        acct = req.account_ref or self._account_sid
        if not acct or not self._auth_token or not req.sender_ref:
            return ProviderSendResult(
                outcome="PERMANENT_FAILURE",
                provider_name=self.provider_name,
                outcome_code="MISSING_TWILIO_CREDENTIALS",
                error_summary="Twilio Account SID, Auth Token, or sender is missing.",
            )

        url = self.endpoint_url(acct)
        form_data = self.build_request_payload(req)
        headers = {"X-Idempotency-Key": req.idempotency_key}
        try:
            with httpx.Client(
                timeout=self._timeout,
                follow_redirects=False,
                transport=self._transport,
                auth=(acct, self._auth_token),
            ) as client:
                resp = client.post(url, data=form_data, headers=headers)
        except httpx.TimeoutException:
            return ProviderSendResult(
                outcome="DELIVERY_UNKNOWN",
                provider_name=self.provider_name,
                outcome_code="PROVIDER_TIMEOUT_AMBIGUOUS",
                error_summary="Twilio API request timed out; delivery state is unknown.",
                retryable=False,
                ambiguous_timeout=True,
            )
        except httpx.RequestError as exc:
            return ProviderSendResult(
                outcome="RETRYABLE_FAILURE",
                provider_name=self.provider_name,
                outcome_code="NETWORK_TRANSPORT_ERROR",
                error_summary=str(exc)[:240],
                retryable=True,
            )

        if 200 <= resp.status_code < 300:
            sid: Optional[str] = None
            try:
                body = resp.json()
                sid = str(body.get("sid") or "").strip() or None
            except Exception:
                sid = None
            if not sid:
                return ProviderSendResult(
                    outcome="DELIVERY_UNKNOWN",
                    provider_name=self.provider_name,
                    http_status=resp.status_code,
                    outcome_code="MISSING_PROVIDER_MESSAGE_ID",
                    error_summary="Twilio API returned 2xx without message sid.",
                    ambiguous_timeout=True,
                )
            return ProviderSendResult(
                outcome="TEST_COMPLETED" if req.execution_mode == "TEST" else "ACCEPTED",
                provider_name=self.provider_name,
                provider_message_id=sid,
                http_status=resp.status_code,
                outcome_code="TWILIO_ACCEPTED",
            )

        if resp.status_code == 429 or resp.status_code >= 500:
            return ProviderSendResult(
                outcome="RETRYABLE_FAILURE",
                provider_name=self.provider_name,
                http_status=resp.status_code,
                outcome_code=f"TWILIO_HTTP_{resp.status_code}",
                error_summary=f"Twilio API transient error ({resp.status_code}).",
                retryable=True,
            )

        return ProviderSendResult(
            outcome="PERMANENT_FAILURE",
            provider_name=self.provider_name,
            http_status=resp.status_code,
            outcome_code=f"TWILIO_HTTP_{resp.status_code}",
            error_summary=f"Twilio API rejected request ({resp.status_code}).",
            retryable=False,
        )
