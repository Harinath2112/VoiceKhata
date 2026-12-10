"""Meta WhatsApp Cloud API adapter (fixed official endpoint, offline-testable via httpx transport)."""

from __future__ import annotations

from typing import Any, Optional

import httpx

from .base import ProviderSendRequest, ProviderSendResult, check_adapter_safety_gate

META_GRAPH_ORIGIN = "https://graph.facebook.com"
META_GRAPH_VERSION = "v21.0"

_META_LANG_CODES = {
    "en-IN": "en_IN",
    "hi-IN": "hi",
    "te-IN": "te",
    "ta-IN": "ta",
    "kn-IN": "kn",
}


class MetaWhatsAppCloudAdapter:
    provider_name = "META_CLOUD_API"

    def __init__(
        self,
        *,
        access_token: str = "",
        timeout_seconds: float = 10.0,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        self._access_token = (access_token or "").strip()
        self._timeout = max(0.5, min(30.0, float(timeout_seconds)))
        self._transport = transport

    def endpoint_url(self, phone_number_id: str) -> str:
        clean_id = "".join(ch for ch in (phone_number_id or "") if ch.isalnum() or ch in ("_", "-"))
        return f"{META_GRAPH_ORIGIN}/{META_GRAPH_VERSION}/{clean_id}/messages"

    def build_request_payload(self, req: ProviderSendRequest) -> dict[str, Any]:
        lang_code = _META_LANG_CODES.get(req.template_language, "en_IN")
        params = [
            {"type": "text", "text": str(req.template_variables.get("customer_name", ""))},
            {"type": "text", "text": str(req.template_variables.get("amount_display", ""))},
            {"type": "text", "text": str(req.template_variables.get("shop_name", ""))},
        ]
        return {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": f"91{req.recipient_phone}",
            "type": "template",
            "template": {
                "name": req.template_name,
                "language": {"code": lang_code},
                "components": [{"type": "body", "parameters": params}],
            },
        }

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
        if not self._access_token or not req.sender_ref:
            return ProviderSendResult(
                outcome="PERMANENT_FAILURE",
                provider_name=self.provider_name,
                outcome_code="MISSING_WHATSAPP_CREDENTIALS",
                error_summary="WhatsApp access token or phone_number_id is missing.",
            )

        url = self.endpoint_url(req.sender_ref)
        payload = self.build_request_payload(req)
        headers = {
            "Authorization": f"Bearer {self._access_token}",
            "Content-Type": "application/json",
            "X-Idempotency-Key": req.idempotency_key,
        }
        try:
            with httpx.Client(
                timeout=self._timeout,
                follow_redirects=False,
                transport=self._transport,
            ) as client:
                resp = client.post(url, json=payload, headers=headers)
        except httpx.TimeoutException:
            return ProviderSendResult(
                outcome="DELIVERY_UNKNOWN",
                provider_name=self.provider_name,
                outcome_code="PROVIDER_TIMEOUT_AMBIGUOUS",
                error_summary="WhatsApp API request timed out; delivery state is unknown.",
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
            msg_id: Optional[str] = None
            try:
                body = resp.json()
                msgs = body.get("messages") or []
                if msgs and isinstance(msgs[0], dict):
                    msg_id = str(msgs[0].get("id") or "").strip() or None
            except Exception:
                msg_id = None
            if not msg_id:
                return ProviderSendResult(
                    outcome="DELIVERY_UNKNOWN",
                    provider_name=self.provider_name,
                    http_status=resp.status_code,
                    outcome_code="MISSING_PROVIDER_MESSAGE_ID",
                    error_summary="WhatsApp API returned 2xx without messages[0].id.",
                    ambiguous_timeout=True,
                )
            return ProviderSendResult(
                outcome="TEST_COMPLETED" if req.execution_mode == "TEST" else "ACCEPTED",
                provider_name=self.provider_name,
                provider_message_id=msg_id,
                http_status=resp.status_code,
                outcome_code="META_ACCEPTED",
            )

        if resp.status_code == 429 or resp.status_code >= 500:
            return ProviderSendResult(
                outcome="RETRYABLE_FAILURE",
                provider_name=self.provider_name,
                http_status=resp.status_code,
                outcome_code=f"META_HTTP_{resp.status_code}",
                error_summary=f"WhatsApp API transient error ({resp.status_code}).",
                retryable=True,
            )

        return ProviderSendResult(
            outcome="PERMANENT_FAILURE",
            provider_name=self.provider_name,
            http_status=resp.status_code,
            outcome_code=f"META_HTTP_{resp.status_code}",
            error_summary=f"WhatsApp API rejected request ({resp.status_code}).",
            retryable=False,
        )
