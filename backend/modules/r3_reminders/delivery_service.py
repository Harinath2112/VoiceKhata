"""Provider-backed reminder delivery service with durable pre-send attempt reservation."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from backend.db.models import (
    AuditEvent,
    Customer,
    CustomerConsent,
    LedgerTransaction,
    ReminderDeliveryAttempt,
    ReminderDeliveryLog,
    Shop,
    utc_now,
)

from .adapters.base import MessagingAdapter, ProviderSendRequest, ProviderSendResult
from .adapters.twilio_sms import TwilioSmsAdapter
from .adapters.whatsapp_cloud import MetaWhatsAppCloudAdapter
from .config import MessagingProviderConfig, get_messaging_provider_config, validate_provider_readiness
from .delivery_limits import check_and_reserve_quota
from .eligibility import evaluate_customer_channel_eligibility
from .engine import MAX_REMINDER_ATTEMPTS, RETRY_BACKOFF_SECONDS
from .sender_registry import resolve_shop_sender
from .template_registry import get_template_spec, validate_template_parameters
from .templates import TEMPLATE_VERSION, render_reminder_message


def _utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class ProviderDeliveryService:
    """Executes non-simulation TEST/LIVE provider deliveries with 2-phase durable attempt reservation."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        config: Optional[MessagingProviderConfig] = None,
        whatsapp_adapter: Optional[MessagingAdapter] = None,
        sms_adapter: Optional[MessagingAdapter] = None,
        now_fn: Callable[[], datetime] = utc_now,
    ) -> None:
        self.session_factory = session_factory
        self._config = config or get_messaging_provider_config()
        self._now = now_fn
        self._wa_adapter: MessagingAdapter = whatsapp_adapter or MetaWhatsAppCloudAdapter(
            access_token=self._config.whatsapp_access_token,
            timeout_seconds=self._config.request_timeout_seconds,
        )
        self._sms_adapter: MessagingAdapter = sms_adapter or TwilioSmsAdapter(
            account_sid=self._config.twilio_account_sid,
            auth_token=self._config.twilio_auth_token,
            timeout_seconds=self._config.request_timeout_seconds,
        )

    def get_readiness(self) -> dict[str, Any]:
        return validate_provider_readiness(self._config)

    def _compute_customer_balance(self, session: Session, *, shop_id: int, customer_id: int) -> int:
        txs = session.scalars(
            select(LedgerTransaction).where(
                LedgerTransaction.shop_id == shop_id,
                LedgerTransaction.customer_id == customer_id,
            )
        ).all()
        by_id = {t.id: t for t in txs}
        bal = 0
        for tx in txs:
            if tx.tx_type == "CREDIT":
                bal += int(tx.amount_paise)
            elif tx.tx_type == "PAYMENT":
                bal -= int(tx.amount_paise)
            elif tx.tx_type == "REVERSAL" and tx.reverses_tx_id is not None:
                target = by_id.get(tx.reverses_tx_id)
                if target is not None:
                    if target.tx_type == "CREDIT":
                        bal -= int(target.amount_paise)
                    elif target.tx_type == "PAYMENT":
                        bal += int(target.amount_paise)
        return bal

    def reconcile_expired_started_attempts(self, *, log_id: Optional[int] = None) -> int:
        """Mark crashed STARTED attempts (whose PROCESSING lease expired) as non-retryable DELIVERY_UNKNOWN."""
        now = _utc(self._now())
        session = self.session_factory()
        updated = 0
        try:
            if session.get_bind().dialect.name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            stmt = select(ReminderDeliveryLog).where(
                ReminderDeliveryLog.status == "PROCESSING",
                ReminderDeliveryLog.lease_expires_at.is_not(None),
                ReminderDeliveryLog.lease_expires_at <= now,
            )
            if log_id is not None:
                stmt = stmt.where(ReminderDeliveryLog.id == log_id)
            if session.get_bind().dialect.name == "postgresql":
                stmt = stmt.with_for_update()
            for row in session.scalars(stmt).all():
                started_att = session.scalar(
                    select(ReminderDeliveryAttempt)
                    .where(
                        ReminderDeliveryAttempt.log_id == row.id,
                        ReminderDeliveryAttempt.status == "STARTED",
                    )
                    .order_by(ReminderDeliveryAttempt.id.desc())
                )
                if started_att is None:
                    continue
                started_att.status = "DELIVERY_UNKNOWN"
                started_att.outcome_code = "WORKER_CRASH_UNCERTAIN"
                started_att.completed_at = now
                row.status = "DELIVERY_UNKNOWN"
                row.outcome_code = "WORKER_CRASH_UNCERTAIN"
                row.error_message = "Worker crashed after durable attempt reservation; delivery state unknown."
                row.claim_token = None
                row.lease_expires_at = None
                row.updated_at = now
                updated += 1
            session.commit()
            return updated
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def execute_provider_log(
        self,
        log_id: int,
        *,
        execution_mode: str = "TEST",
        require_approved_template: bool = False,
        template_status_override: Optional[str] = None,
        estimated_cost_paise: int = 50,
        actor_user_id: Optional[int] = None,
        expected_claim_token: Optional[str] = None,
    ) -> str:
        mode = (execution_mode or "").strip().upper()
        if mode != "TEST":
            return "BLOCKED_EXECUTION_MODE"

        now = _utc(self._now())
        attempt_claim_token = uuid.uuid4().hex
        attempt_id_pk: Optional[int] = None
        req: Optional[ProviderSendRequest] = None
        adapter: Optional[MessagingAdapter] = None
        current_bal = 0
        rendered_lang = "en-IN"
        rendered_text = ""
        spec_template_name = ""
        sender_account_ref = ""
        sender_fp = ""
        next_attempt = 1

        # --- Transaction 1: Validate, detect crashed STARTED attempts, reserve quota, and durably commit ---
        session = self.session_factory()
        try:
            dialect = session.get_bind().dialect.name
            if dialect == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")

            log_stmt = select(ReminderDeliveryLog).where(ReminderDeliveryLog.id == log_id)
            if dialect == "postgresql":
                log_stmt = log_stmt.with_for_update()
            log_row = session.scalar(log_stmt)
            if log_row is None:
                return "NOT_FOUND"
            if log_row.delivery_namespace != mode:
                return "NAMESPACE_MISMATCH"
            if expected_claim_token is not None and log_row.claim_token != expected_claim_token:
                return "STALE_CLAIM_TOKEN"

            # Detect unresolved STARTED attempts inline under the lock before any new attempt
            started_att = session.scalar(
                select(ReminderDeliveryAttempt)
                .where(
                    ReminderDeliveryAttempt.log_id == log_row.id,
                    ReminderDeliveryAttempt.status == "STARTED",
                )
                .order_by(ReminderDeliveryAttempt.id.desc())
            )
            if started_att is not None:
                if (
                    log_row.status == "PROCESSING"
                    and log_row.lease_expires_at is not None
                    and _utc(log_row.lease_expires_at) > now
                    and expected_claim_token is None
                ):
                    return "ALREADY_IN_PROGRESS"
                started_att.status = "DELIVERY_UNKNOWN"
                started_att.outcome_code = "WORKER_CRASH_UNCERTAIN"
                started_att.completed_at = now
                log_row.status = "DELIVERY_UNKNOWN"
                log_row.outcome_code = "WORKER_CRASH_UNCERTAIN"
                log_row.error_message = "Worker crashed after durable attempt reservation; delivery state unknown."
                log_row.claim_token = None
                log_row.lease_expires_at = None
                log_row.updated_at = now
                session.commit()
                return "DELIVERY_UNKNOWN"

            if log_row.status in (
                "SIMULATED",
                "TEST_COMPLETED",
                "PROVIDER_ACCEPTED",
                "SENT",
                "DELIVERED",
                "READ",
                "DELIVERY_UNKNOWN",
                "CANCELLED",
                "SKIPPED",
                "FAILED_PERMANENT",
            ):
                return "ALREADY_FINAL_OR_UNKNOWN"
            if (
                log_row.status == "PROCESSING"
                and log_row.lease_expires_at is not None
                and _utc(log_row.lease_expires_at) > now
                and expected_claim_token is None
            ):
                return "ALREADY_IN_PROGRESS"
            if log_row.status not in ("PENDING", "RETRY_PENDING", "PROCESSING"):
                return "INELIGIBLE_STATUS"
            if int(log_row.attempt_count) >= MAX_REMINDER_ATTEMPTS:
                return "ATTEMPTS_EXHAUSTED"
            if (
                log_row.status == "RETRY_PENDING"
                and log_row.next_retry_at is not None
                and _utc(log_row.next_retry_at) > now
            ):
                return "RETRY_NOT_DUE"

            shop = session.get(Shop, log_row.shop_id)
            cust = session.get(Customer, log_row.customer_id)
            if shop is None or cust is None or cust.shop_id != log_row.shop_id:
                log_row.status = "CANCELLED"
                log_row.eligibility_reason = "CUSTOMER_NOT_FOUND"
                log_row.claim_token = None
                log_row.lease_expires_at = None
                log_row.completed_at = now
                log_row.updated_at = now
                session.commit()
                return "CANCELLED"

            consent = session.scalar(
                select(CustomerConsent).where(
                    CustomerConsent.shop_id == log_row.shop_id,
                    CustomerConsent.customer_id == cust.id,
                    CustomerConsent.channel == log_row.channel,
                )
            )
            current_bal = self._compute_customer_balance(session, shop_id=log_row.shop_id, customer_id=cust.id)
            elig = evaluate_customer_channel_eligibility(
                shop=shop,
                customer=cust,
                channel=log_row.channel,
                balance_paise=current_bal,
                consent=consent,
                require_shop_auto_enabled=False,
                expected_phone_snapshot=log_row.recipient_phone,
                expected_consent_at=log_row.consent_granted_at,
                expected_consent_revision=log_row.consent_revision,
            )
            if not elig.eligible:
                final_status = "SKIPPED" if elig.reason == "NO_OUTSTANDING_BALANCE" else "CANCELLED"
                log_row.status = final_status
                log_row.eligibility_reason = elig.reason
                log_row.processed_amount_paise = current_bal
                log_row.claim_token = None
                log_row.lease_expires_at = None
                log_row.completed_at = now
                log_row.updated_at = now
                session.commit()
                return final_status

            sender = resolve_shop_sender(self._config, shop_id=shop.id, channel=log_row.channel)
            if sender is None:
                log_row.status = "FAILED_PERMANENT"
                log_row.outcome_code = "MISSING_SENDER_BINDING"
                log_row.error_message = "Shop sender binding is not configured."
                log_row.claim_token = None
                log_row.lease_expires_at = None
                log_row.completed_at = now
                log_row.updated_at = now
                session.commit()
                return "FAILED_PERMANENT"

            rendered = render_reminder_message(
                channel=log_row.channel,
                customer_name=cust.name,
                shop_name=shop.name,
                balance_paise=current_bal,
                customer_language=cust.preferred_language,
                shop_default_language=shop.default_language,
            )
            spec = get_template_spec(
                channel=log_row.channel,
                language=rendered.language,
                status_override=template_status_override or ("APPROVED" if mode == "TEST" else None),
                dlt_template_id=self._config.twilio_dlt_template_id if log_row.channel == "SMS" else "",
            )
            tpl_ok, tpl_reason = validate_template_parameters(
                spec,
                rendered.template_variables,
                require_approved=require_approved_template,
            )
            if not tpl_ok:
                log_row.status = "FAILED_PERMANENT"
                log_row.outcome_code = tpl_reason
                log_row.error_message = tpl_reason
                log_row.claim_token = None
                log_row.lease_expires_at = None
                log_row.completed_at = now
                log_row.updated_at = now
                session.commit()
                return "FAILED_PERMANENT"

            quota = check_and_reserve_quota(
                session,
                shop_id=shop.id,
                channel=log_row.channel,
                billing_period=log_row.billing_period,
                now_utc=now,
                estimated_cost_paise=estimated_cost_paise,
                daily_cap=self._config.daily_shop_cap,
                monthly_cap=self._config.monthly_shop_cap,
                monthly_budget_paise=self._config.monthly_budget_paise,
            )
            if not quota.allowed:
                log_row.status = "RETRY_PENDING" if quota.reason == "RATE_LIMIT_PER_MINUTE" else "CANCELLED"
                log_row.outcome_code = quota.reason
                log_row.error_message = f"Quota gate blocked send: {quota.reason}"
                log_row.claim_token = None
                log_row.lease_expires_at = None
                if log_row.status == "RETRY_PENDING":
                    log_row.next_retry_at = now + timedelta(seconds=60)
                else:
                    log_row.completed_at = now
                log_row.updated_at = now
                session.commit()
                return quota.reason

            adapter = self._wa_adapter if log_row.channel == "WHATSAPP" else self._sms_adapter
            next_attempt = int(log_row.attempt_count) + 1
            idem_key = f"r3:{log_row.delivery_namespace}:{log_row.shop_id}:{log_row.billing_period}:{log_row.channel}:{cust.id}"
            rendered_lang = rendered.language
            rendered_text = rendered.text
            spec_template_name = spec.provider_template_name
            sender_account_ref = sender.account_ref
            sender_fp = sender.sender_fingerprint

            log_row.status = "PROCESSING"
            log_row.claim_token = attempt_claim_token
            log_row.lease_expires_at = now + timedelta(seconds=120)
            log_row.attempt_count = next_attempt
            log_row.last_attempt_at = now
            log_row.processed_amount_paise = current_bal
            log_row.message_language = rendered_lang
            log_row.template_version = TEMPLATE_VERSION
            log_row.message_text = rendered_text
            log_row.is_simulated = False
            log_row.provider_name = adapter.provider_name
            log_row.provider_account_ref = sender_account_ref
            log_row.provider_sender_ref = sender_fp
            log_row.provider_template_id = spec_template_name
            log_row.updated_at = now

            attempt_row = ReminderDeliveryAttempt(
                log_id=log_row.id,
                shop_id=log_row.shop_id,
                channel=log_row.channel,
                delivery_namespace=log_row.delivery_namespace,
                attempt_id=f"{idem_key}:{next_attempt}",
                attempt_number=next_attempt,
                provider_name=adapter.provider_name,
                provider_account_ref=sender_account_ref,
                provider_sender_ref=sender_fp,
                started_at=now,
                status="STARTED",
                consent_revision_snapshot=log_row.consent_revision,
                amount_snapshot_paise=current_bal,
                retryable=False,
                estimated_cost_minor_units=estimated_cost_paise,
                cost_currency="INR",
                created_at=now,
            )
            session.add(attempt_row)
            session.flush()
            attempt_id_pk = attempt_row.id

            req = ProviderSendRequest(
                recipient_phone=elig.normalized_phone,
                message_text=rendered_text,
                idempotency_key=idem_key,
                template_name=spec_template_name,
                template_language=rendered_lang,
                template_variables=rendered.template_variables,
                sender_ref=sender.sender_ref,
                account_ref=sender_account_ref,
                execution_mode=mode,
                live_enabled=self._config.is_live_allowed,
                dlt_entity_id=self._config.twilio_dlt_entity_id,
                dlt_template_id=spec.dlt_template_id,
                estimated_cost_paise=estimated_cost_paise,
            )
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

        # --- Step 2: Execute external/mock transport with NO DB transaction open ---
        assert adapter is not None and req is not None and attempt_id_pk is not None
        try:
            res = adapter.send(req)
        except Exception as exc:
            res = ProviderSendResult(
                outcome="DELIVERY_UNKNOWN",
                provider_name=adapter.provider_name,
                outcome_code="ADAPTER_EXCEPTION_UNCERTAIN",
                error_summary=str(exc)[:240],
                retryable=False,
                ambiguous_timeout=True,
            )

        # --- Transaction 3: Validate claim token and persist final attempt + log outcome ---
        fin_now = _utc(self._now())
        session3 = self.session_factory()
        try:
            dialect3 = session3.get_bind().dialect.name
            if dialect3 == "sqlite":
                session3.connection().exec_driver_sql("BEGIN IMMEDIATE")

            log_stmt3 = select(ReminderDeliveryLog).where(ReminderDeliveryLog.id == log_id)
            if dialect3 == "postgresql":
                log_stmt3 = log_stmt3.with_for_update()
            log_row = session3.scalar(log_stmt3)
            attempt_row = session3.get(ReminderDeliveryAttempt, attempt_id_pk)
            if (
                log_row is None
                or attempt_row is None
                or log_row.claim_token != attempt_claim_token
                or attempt_row.status != "STARTED"
            ):
                session3.rollback()
                return "STALE_WORKER_IGNORED"

            log_row.provider_name = res.provider_name
            log_row.outcome_code = res.outcome_code
            log_row.claim_token = None
            log_row.lease_expires_at = None
            log_row.updated_at = fin_now

            if res.outcome in ("TEST_COMPLETED", "ACCEPTED"):
                log_row.status = "TEST_COMPLETED" if res.outcome == "TEST_COMPLETED" else "PROVIDER_ACCEPTED"
                log_row.provider_message_id = res.provider_message_id
                log_row.provider_ack_at = fin_now
                log_row.error_message = None
                log_row.next_retry_at = None
                if res.outcome == "TEST_COMPLETED":
                    log_row.completed_at = fin_now
            elif res.outcome == "DELIVERY_UNKNOWN":
                log_row.status = "DELIVERY_UNKNOWN"
                log_row.error_message = (res.error_summary or "Provider timeout; delivery state unknown.")[:300]
                log_row.next_retry_at = None
            elif res.retryable and next_attempt < MAX_REMINDER_ATTEMPTS:
                delay_s = RETRY_BACKOFF_SECONDS[min(next_attempt - 1, len(RETRY_BACKOFF_SECONDS) - 1)]
                log_row.status = "RETRY_PENDING"
                log_row.next_retry_at = fin_now + timedelta(seconds=delay_s)
                log_row.error_message = (res.error_summary or res.outcome_code or "Retryable provider error")[:300]
            else:
                log_row.status = "FAILED_PERMANENT"
                log_row.error_message = (res.error_summary or res.outcome_code or "Provider error")[:300]
                log_row.next_retry_at = None
                log_row.completed_at = fin_now

            attempt_row.provider_name = res.provider_name
            attempt_row.provider_ack_at = fin_now if res.outcome in ("TEST_COMPLETED", "ACCEPTED") else None
            attempt_row.completed_at = fin_now if res.outcome != "RETRYABLE_FAILURE" else None
            attempt_row.status = res.outcome
            attempt_row.outcome_code = res.outcome_code
            attempt_row.provider_message_id = res.provider_message_id
            attempt_row.retryable = bool(res.retryable)

            session3.add(
                AuditEvent(
                    shop_id=log_row.shop_id,
                    actor_user_id=actor_user_id,
                    action="REMINDER_PROVIDER_DISPATCH",
                    entity_type="reminder_log",
                    entity_id=str(log_row.id),
                    metadata_json=json.dumps(
                        {
                            "mode": mode,
                            "provider": res.provider_name,
                            "status": log_row.status,
                            "outcome_code": res.outcome_code,
                        }
                    ),
                    created_at=fin_now,
                )
            )
            session3.commit()
            return log_row.status
        except Exception:
            session3.rollback()
            raise
        finally:
            session3.close()
