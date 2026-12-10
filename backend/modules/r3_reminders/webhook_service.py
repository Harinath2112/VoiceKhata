"""Authenticated webhook signature verification, strict tenant/namespace isolation, and state-machine reconciliation."""

from __future__ import annotations

import base64
import hashlib
import hmac
from dataclasses import dataclass
from typing import Any, Mapping, Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from backend.db.models import ReminderDeliveryLog, WebhookEventRecord, utc_now

from .sender_registry import sender_fingerprint

# Explicit permitted state transitions for webhook reconciliation.
# Simulation/mock-TEST/terminal states can never be transitioned by public webhooks.
_ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "PENDING": frozenset({"PROVIDER_ACCEPTED", "SENT", "DELIVERED", "FAILED_PERMANENT"}),
    "PROCESSING": frozenset({"PROVIDER_ACCEPTED", "SENT", "DELIVERED", "FAILED_PERMANENT"}),
    "RETRY_PENDING": frozenset({"PROVIDER_ACCEPTED", "SENT", "DELIVERED", "FAILED_PERMANENT"}),
    "DELIVERY_UNKNOWN": frozenset({"PROVIDER_ACCEPTED", "SENT", "DELIVERED", "READ", "FAILED_PERMANENT"}),
    "PROVIDER_ACCEPTED": frozenset({"SENT", "DELIVERED", "READ", "FAILED_PERMANENT"}),
    "SENT": frozenset({"DELIVERED", "READ", "FAILED_PERMANENT"}),
    "DELIVERED": frozenset({"READ"}),
    "READ": frozenset(),
    "FAILED": frozenset(),
    "FAILED_PERMANENT": frozenset(),
    "SIMULATED": frozenset(),
    "TEST_COMPLETED": frozenset(),
    "SKIPPED": frozenset(),
    "CANCELLED": frozenset(),
}


def verify_meta_signature(raw_body: bytes, signature_header: Optional[str], app_secret: str) -> bool:
    """Verify Meta X-Hub-Signature-256 over exact raw HTTP body bytes."""
    secret = (app_secret or "").strip()
    sig = (signature_header or "").strip()
    if not secret or not sig.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig)


def verify_twilio_signature(
    request_url: str,
    form_params: Mapping[str, str] | list[tuple[str, str]],
    signature_header: Optional[str],
    auth_token: str,
) -> bool:
    """Verify Twilio X-Twilio-Signature HMAC-SHA1 over canonical URL + sorted form parameters."""
    token = (auth_token or "").strip()
    sig = (signature_header or "").strip()
    if not token or not sig or not request_url:
        return False
    items = list(form_params.items()) if isinstance(form_params, Mapping) else list(form_params)
    concatenated = request_url + "".join(f"{k}{v}" for k, v in sorted(items, key=lambda kv: (kv[0], kv[1])))
    digest = hmac.new(token.encode("utf-8"), concatenated.encode("utf-8"), hashlib.sha1).digest()
    expected = base64.b64encode(digest).decode("ascii")
    return hmac.compare_digest(expected, sig)


def _map_meta_status(raw_status: str) -> Optional[str]:
    s = (raw_status or "").strip().lower()
    if s == "sent":
        return "SENT"
    if s == "delivered":
        return "DELIVERED"
    if s == "read":
        return "READ"
    if s == "failed":
        return "FAILED_PERMANENT"
    return None


def _map_twilio_status(raw_status: str) -> Optional[str]:
    s = (raw_status or "").strip().lower()
    if s in ("queued", "accepted"):
        return "PROVIDER_ACCEPTED"
    if s in ("sending", "sent"):
        return "SENT"
    if s == "delivered":
        return "DELIVERED"
    if s in ("undelivered", "failed", "canceled"):
        return "FAILED_PERMANENT"
    return None


@dataclass(frozen=True)
class WebhookProcessResult:
    processed: int
    duplicates: int
    unmatched: int
    ignored_stale: int


class WebhookService:
    """Idempotent, strictly scoped, state-machine-enforced webhook reconciliation."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        allow_test_namespace: bool = False,
    ) -> None:
        self.session_factory = session_factory
        # Public webhook routes use allow_test_namespace=False (LIVE only, disabled in Phase 15).
        # Internal synthetic test fixtures use allow_test_namespace=True (TEST only).
        self._allowed_namespaces = ("TEST",) if allow_test_namespace else ("LIVE",)

    def _sender_matches(
        self,
        stored_sender_ref: Optional[str],
        *,
        provider_name: str,
        provider_account_ref: str,
        callback_sender: str,
    ) -> bool:
        stored = (stored_sender_ref or "").strip()
        cb = (callback_sender or "").strip()
        if not stored or not cb:
            return False
        expected_fp = sender_fingerprint(provider_name, provider_account_ref, cb)
        if hmac.compare_digest(stored, expected_fp):
            return True
        return hmac.compare_digest(stored, cb)

    def _record_and_reconcile(
        self,
        session: Session,
        *,
        provider_name: str,
        event_id: str,
        provider_message_id: str,
        mapped_status: str,
        raw_status: str,
        provider_account_ref: str,
        provider_sender_ref: str,
        error_code: str = "",
    ) -> str:
        # Fail closed if mandatory provider account or sender identity is missing
        if not provider_account_ref or not provider_sender_ref:
            return "UNMATCHED"

        now = utc_now()
        stmt = select(ReminderDeliveryLog).where(
            ReminderDeliveryLog.provider_message_id == provider_message_id,
            ReminderDeliveryLog.provider_name == provider_name,
            ReminderDeliveryLog.provider_account_ref == provider_account_ref,
            ReminderDeliveryLog.delivery_namespace.in_(self._allowed_namespaces),
        )
        if session.get_bind().dialect.name == "postgresql":
            stmt = stmt.with_for_update()
        matches = [
            row
            for row in session.scalars(stmt).all()
            if self._sender_matches(
                row.provider_sender_ref,
                provider_name=provider_name,
                provider_account_ref=provider_account_ref,
                callback_sender=provider_sender_ref,
            )
        ]
        # Fail closed on missing or ambiguous (multi-row) matches
        if len(matches) != 1:
            return "UNMATCHED"
        log_row = matches[0]

        scoped_fingerprint = f"{provider_name}:{provider_account_ref}:{log_row.shop_id}:{event_id}"
        try:
            with session.begin_nested():
                evt = WebhookEventRecord(
                    provider_name=provider_name,
                    event_fingerprint=scoped_fingerprint,
                    provider_account_ref=provider_account_ref,
                    provider_message_id=provider_message_id,
                    shop_id=log_row.shop_id,
                    log_id=log_row.id,
                    event_type=raw_status or mapped_status,
                    status="RECEIVED",
                    received_at=now,
                )
                session.add(evt)
                session.flush()
        except IntegrityError:
            return "DUPLICATE"

        allowed = _ALLOWED_TRANSITIONS.get(log_row.status, frozenset())
        if mapped_status == "READ" and provider_name != "META_CLOUD_API":
            allowed = allowed - {"READ"}
        if mapped_status not in allowed:
            evt.status = "IGNORED_STALE"
            evt.processed_at = now
            return "IGNORED_STALE"

        log_row.status = mapped_status
        log_row.outcome_code = error_code or f"WEBHOOK_{mapped_status}"
        if mapped_status in ("DELIVERED", "READ"):
            log_row.delivered_at = log_row.delivered_at or now
            log_row.completed_at = log_row.completed_at or now
            log_row.error_message = None
        elif mapped_status == "FAILED_PERMANENT":
            log_row.completed_at = log_row.completed_at or now
            if error_code:
                log_row.error_message = f"Provider webhook failure: {error_code}"[:300]
        log_row.updated_at = now

        evt.status = "PROCESSED"
        evt.processed_at = now
        return "PROCESSED"

    def process_meta_payload(self, payload: Mapping[str, Any]) -> WebhookProcessResult:
        processed = duplicates = unmatched = ignored_stale = 0
        session = self.session_factory()
        try:
            if session.get_bind().dialect.name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            for entry in payload.get("entry") or []:
                waba_id = str(entry.get("id") or "").strip()
                for change in entry.get("changes") or []:
                    val = change.get("value") or {}
                    meta = val.get("metadata") or {}
                    phone_number_id = str(meta.get("phone_number_id") or "").strip()
                    for st in val.get("statuses") or []:
                        msg_id = str(st.get("id") or "").strip()
                        raw_status = str(st.get("status") or "").strip().lower()
                        ts = str(st.get("timestamp") or "").strip()
                        mapped = _map_meta_status(raw_status)
                        if not msg_id or not mapped:
                            continue
                        event_id = f"meta:{msg_id}:{raw_status}:{ts}"
                        errs = st.get("errors") or []
                        err_code = str(errs[0].get("code")) if errs and isinstance(errs[0], dict) else ""
                        outcome = self._record_and_reconcile(
                            session,
                            provider_name="META_CLOUD_API",
                            event_id=event_id,
                            provider_message_id=msg_id,
                            mapped_status=mapped,
                            raw_status=raw_status,
                            provider_account_ref=waba_id,
                            provider_sender_ref=phone_number_id,
                            error_code=err_code,
                        )
                        if outcome == "PROCESSED":
                            processed += 1
                        elif outcome == "DUPLICATE":
                            duplicates += 1
                        elif outcome == "UNMATCHED":
                            unmatched += 1
                        else:
                            ignored_stale += 1
            session.commit()
            return WebhookProcessResult(processed, duplicates, unmatched, ignored_stale)
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def process_twilio_form(self, form_params: Mapping[str, str]) -> WebhookProcessResult:
        msg_id = str(form_params.get("MessageSid") or form_params.get("SmsSid") or "").strip()
        raw_status = str(form_params.get("MessageStatus") or form_params.get("SmsStatus") or "").strip().lower()
        acct_sid = str(form_params.get("AccountSid") or "").strip()
        sender_ref = str(
            form_params.get("MessagingServiceSid") or form_params.get("From") or ""
        ).strip()
        err_code = str(form_params.get("ErrorCode") or "").strip()
        mapped = _map_twilio_status(raw_status)
        if not msg_id or not mapped:
            return WebhookProcessResult(0, 0, 0, 0)
        event_id = f"twilio:{msg_id}:{raw_status}:{err_code}"
        session = self.session_factory()
        try:
            if session.get_bind().dialect.name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            outcome = self._record_and_reconcile(
                session,
                provider_name="TWILIO_PROGRAMMABLE_SMS",
                event_id=event_id,
                provider_message_id=msg_id,
                mapped_status=mapped,
                raw_status=raw_status,
                provider_account_ref=acct_sid,
                provider_sender_ref=sender_ref,
                error_code=err_code,
            )
            session.commit()
            return WebhookProcessResult(
                processed=1 if outcome == "PROCESSED" else 0,
                duplicates=1 if outcome == "DUPLICATE" else 0,
                unmatched=1 if outcome == "UNMATCHED" else 0,
                ignored_stale=1 if outcome == "IGNORED_STALE" else 0,
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
