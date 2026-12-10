"""Authenticated provider webhook endpoints for Meta WhatsApp and Twilio SMS."""

from __future__ import annotations

import hmac
import json
from typing import Optional
from urllib.parse import parse_qsl

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session, sessionmaker

from .config import get_messaging_provider_config
from .webhook_service import WebhookService, verify_meta_signature, verify_twilio_signature

MAX_WEBHOOK_STATUS_BATCH = 50


async def _read_bounded_body(request: Request, max_bytes: int) -> bytes:
    """Enforce max_bytes both via Content-Length and streaming before full buffering."""
    cl_header = request.headers.get("content-length")
    if cl_header is not None:
        try:
            if int(cl_header) > max_bytes:
                raise HTTPException(status_code=413, detail="Webhook payload too large")
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid Content-Length header")

    buf = bytearray()
    async for chunk in request.stream():
        if not chunk:
            continue
        if len(buf) + len(chunk) > max_bytes:
            raise HTTPException(status_code=413, detail="Webhook payload too large")
        buf.extend(chunk)
    return bytes(buf)


def create_r3_webhooks_router(*, session_factory: sessionmaker[Session]) -> APIRouter:
    router = APIRouter(prefix="/api/r3/webhooks", tags=["r3-webhooks"])

    @router.get("/whatsapp", response_class=PlainTextResponse)
    def whatsapp_webhook_verify(
        hub_mode: Optional[str] = Query(default=None, alias="hub.mode"),
        hub_verify_token: Optional[str] = Query(default=None, alias="hub.verify_token"),
        hub_challenge: Optional[str] = Query(default=None, alias="hub.challenge"),
    ) -> PlainTextResponse:
        cfg = get_messaging_provider_config()
        expected = (cfg.whatsapp_webhook_verify_token or "").strip()
        if not expected:
            raise HTTPException(status_code=503, detail="WhatsApp webhook verification is not configured.")
        if (
            hub_mode != "subscribe"
            or not hub_verify_token
            or not hub_challenge
            or not hmac.compare_digest(hub_verify_token, expected)
        ):
            raise HTTPException(status_code=403, detail="Webhook verification failed.")
        return PlainTextResponse(content=hub_challenge, status_code=200)

    @router.post("/whatsapp")
    async def whatsapp_webhook_receive(request: Request) -> dict[str, int]:
        cfg = get_messaging_provider_config()
        if not (cfg.whatsapp_app_secret or "").strip():
            raise HTTPException(status_code=503, detail="WhatsApp webhook secret is not configured.")
        ctype = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            raise HTTPException(status_code=415, detail="Unsupported Media Type")
        raw_body = await _read_bounded_body(request, cfg.max_webhook_body_bytes)
        sig = request.headers.get("x-hub-signature-256")
        if not verify_meta_signature(raw_body, sig, cfg.whatsapp_app_secret):
            raise HTTPException(status_code=401, detail="Invalid webhook signature")
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except Exception:
            raise HTTPException(status_code=400, detail="Malformed JSON webhook payload")
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Webhook JSON root must be an object")

        total_statuses = sum(
            len((chg.get("value") or {}).get("statuses") or [])
            for ent in (payload.get("entry") or [])
            if isinstance(ent, dict)
            for chg in (ent.get("changes") or [])
            if isinstance(chg, dict)
        )
        if total_statuses > MAX_WEBHOOK_STATUS_BATCH:
            raise HTTPException(status_code=400, detail="Webhook event batch exceeds maximum size")

        svc = WebhookService(session_factory)
        res = svc.process_meta_payload(payload)
        return {
            "processed": res.processed,
            "duplicates": res.duplicates,
            "unmatched": res.unmatched,
            "ignored_stale": res.ignored_stale,
        }

    @router.post("/twilio")
    async def twilio_webhook_receive(request: Request) -> dict[str, int]:
        cfg = get_messaging_provider_config()
        if not (cfg.twilio_auth_token or "").strip():
            raise HTTPException(status_code=503, detail="Twilio webhook secret is not configured.")
        ctype = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
        if ctype != "application/x-www-form-urlencoded":
            raise HTTPException(status_code=415, detail="Unsupported Media Type")
        raw_body = await _read_bounded_body(request, cfg.max_webhook_body_bytes)
        form_pairs = parse_qsl(raw_body.decode("utf-8"), keep_blank_values=True)
        form_dict = {k: v for k, v in form_pairs}
        sig = request.headers.get("x-twilio-signature")
        expected_url = cfg.twilio_webhook_public_url or str(request.url)
        if not verify_twilio_signature(expected_url, form_pairs, sig, cfg.twilio_auth_token):
            raise HTTPException(status_code=401, detail="Invalid webhook signature")
        svc = WebhookService(session_factory)
        res = svc.process_twilio_form(form_dict)
        return {
            "processed": res.processed,
            "duplicates": res.duplicates,
            "unmatched": res.unmatched,
            "ignored_stale": res.ignored_stale,
        }

    return router
