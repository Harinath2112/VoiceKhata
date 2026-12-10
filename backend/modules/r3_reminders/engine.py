"""Persistent monthly reminder job enqueueing, claiming, retry, and execution engine."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from backend.db.models import (
    AuditEvent,
    Customer,
    CustomerConsent,
    LedgerTransaction,
    ReminderDeliveryAttempt,
    ReminderDeliveryLog,
    ReminderJob,
    Shop,
    utc_now,
)

from .eligibility import (
    ELIGIBLE,
    evaluate_customer_channel_eligibility,
)
from .providers import DeliveryOutcome, DeterministicSimulatedProvider, FailureInjector
from .scheduler import DEFAULT_CATCHUP_HOURS, compute_month_schedule_utc, evaluate_due_monthly_period
from .templates import TEMPLATE_VERSION, render_reminder_message

MAX_REMINDER_ATTEMPTS = 3
RETRY_BACKOFF_SECONDS = (60, 300, 900)
DEFAULT_LEASE_SECONDS = 120
SIMULATION_NAMESPACE = "SIMULATION"


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@dataclass(frozen=True)
class SchedulerTickSummary:
    shops_evaluated: int
    jobs_enqueued: int
    logs_enqueued: int
    logs_claimed: int
    logs_simulated: int
    logs_retried: int
    logs_skipped: int
    logs_cancelled: int
    logs_failed_permanent: int


class MonthlyReminderEngine:
    """Idempotent, concurrency-safe monthly reminder scheduler and simulation worker."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        now_fn: Callable[[], datetime] = utc_now,
        failure_injector: Optional[FailureInjector] = None,
    ) -> None:
        self.session_factory = session_factory
        self._now = now_fn
        self._sms_provider = DeterministicSimulatedProvider("SMS", failure_injector=failure_injector)
        self._wa_provider = DeterministicSimulatedProvider("WHATSAPP", failure_injector=failure_injector)

    def _compute_shop_balances(
        self, session: Session, *, shop_id: int, customer_ids: Optional[list[int]] = None
    ) -> dict[int, int]:
        stmt = select(LedgerTransaction).where(LedgerTransaction.shop_id == shop_id)
        if customer_ids is not None:
            if not customer_ids:
                return {}
            stmt = stmt.where(LedgerTransaction.customer_id.in_(customer_ids))
        txs = session.scalars(stmt).all()
        by_id = {t.id: t for t in txs}
        balances: dict[int, int] = {}
        for tx in txs:
            bal = balances.get(tx.customer_id, 0)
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
            balances[tx.customer_id] = bal
        return balances

    def _get_consents_map(
        self, session: Session, *, shop_id: int
    ) -> dict[tuple[int, str], CustomerConsent]:
        rows = session.scalars(
            select(CustomerConsent).where(CustomerConsent.shop_id == shop_id)
        ).all()
        return {(r.customer_id, r.channel): r for r in rows}

    def enqueue_shop_period(
        self,
        *,
        shop_id: int,
        billing_period: str,
        scheduled_at_utc: datetime,
        channels: tuple[str, ...] = ("SMS", "WHATSAPP"),
        customer_ids: Optional[list[int]] = None,
        require_shop_auto_enabled: bool = False,
        actor_user_id: Optional[int] = None,
        processing_origin: Optional[str] = None,
        delivery_namespace: str = SIMULATION_NAMESPACE,
    ) -> tuple[Optional[int], int]:
        """Idempotently create a monthly ReminderJob and PENDING ReminderDeliveryLog rows."""
        now = _ensure_utc(self._now())
        origin = processing_origin or ("SCHEDULED" if require_shop_auto_enabled else "MANUAL")
        session = self.session_factory()
        try:
            dialect = session.get_bind().dialect.name
            if dialect == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            shop = session.get(Shop, shop_id)
            if shop is None or shop.status != "ACTIVE":
                return None, 0
            if require_shop_auto_enabled and not bool(shop.auto_reminders_enabled):
                return None, 0

            job = session.scalar(
                select(ReminderJob).where(
                    ReminderJob.shop_id == shop_id,
                    ReminderJob.billing_period == billing_period,
                    ReminderJob.delivery_namespace == delivery_namespace,
                )
            )
            if job is None:
                job = ReminderJob(
                    shop_id=shop_id,
                    billing_period=billing_period,
                    delivery_namespace=delivery_namespace,
                    scheduled_at=_ensure_utc(scheduled_at_utc),
                    status="PENDING",
                    retry_count=0,
                    created_at=now,
                    updated_at=now,
                )
                session.add(job)
                try:
                    session.flush()
                except IntegrityError:
                    session.rollback()
                    job = session.scalar(
                        select(ReminderJob).where(
                            ReminderJob.shop_id == shop_id,
                            ReminderJob.billing_period == billing_period,
                            ReminderJob.delivery_namespace == delivery_namespace,
                        )
                    )
                    if job is None:
                        return None, 0

            cust_stmt = select(Customer).where(
                Customer.shop_id == shop_id,
                Customer.is_archived.is_(False),
            )
            if customer_ids:
                cust_stmt = cust_stmt.where(Customer.id.in_(customer_ids))
            customers = session.scalars(cust_stmt.order_by(Customer.id.asc())).all()
            if not customers:
                session.commit()
                return job.id, 0

            balances = self._compute_shop_balances(
                session, shop_id=shop_id, customer_ids=[c.id for c in customers]
            )
            consents = self._get_consents_map(session, shop_id=shop_id)
            existing_logs = {
                (l.customer_id, l.channel): l
                for l in session.scalars(
                    select(ReminderDeliveryLog).where(
                        ReminderDeliveryLog.shop_id == shop_id,
                        ReminderDeliveryLog.billing_period == billing_period,
                        ReminderDeliveryLog.delivery_namespace == delivery_namespace,
                    )
                ).all()
            }

            created_count = 0
            for c in customers:
                bal = balances.get(c.id, 0)
                for ch in channels:
                    norm_ch = ch.upper()
                    if norm_ch not in ("SMS", "WHATSAPP"):
                        continue
                    ex = existing_logs.get((c.id, norm_ch))
                    if ex is not None:
                        continue
                    elig = evaluate_customer_channel_eligibility(
                        shop=shop,
                        customer=c,
                        channel=norm_ch,
                        balance_paise=bal,
                        consent=consents.get((c.id, norm_ch)),
                        require_shop_auto_enabled=require_shop_auto_enabled,
                    )
                    if not elig.eligible:
                        continue
                    rendered = render_reminder_message(
                        channel=norm_ch,
                        customer_name=c.name,
                        shop_name=shop.name,
                        balance_paise=bal,
                        customer_language=c.preferred_language,
                        shop_default_language=shop.default_language,
                    )
                    log_row = ReminderDeliveryLog(
                        job_id=job.id,
                        shop_id=shop_id,
                        customer_id=c.id,
                        channel=norm_ch,
                        billing_period=billing_period,
                        delivery_namespace=delivery_namespace,
                        status="PENDING",
                        attempt_count=0,
                        eligibility_reason=ELIGIBLE,
                        planned_amount_paise=bal,
                        recipient_phone=elig.normalized_phone,
                        consent_granted_at=elig.consent_granted_at,
                        consent_revision=elig.consent_revision or 1,
                        processing_origin=origin,
                        message_language=rendered.language,
                        template_version=TEMPLATE_VERSION,
                        is_simulated=(delivery_namespace == SIMULATION_NAMESPACE),
                        message_text=rendered.text,
                        created_at=now,
                        updated_at=now,
                    )
                    session.add(log_row)
                    created_count += 1

            if created_count > 0:
                session.add(
                    AuditEvent(
                        shop_id=shop_id,
                        actor_user_id=actor_user_id,
                        action="REMINDER_JOB_ENQUEUED",
                        entity_type="reminder_job",
                        entity_id=str(job.id),
                        metadata_json=json.dumps(
                            {
                                "billing_period": billing_period,
                                "namespace": SIMULATION_NAMESPACE,
                                "logs_enqueued": created_count,
                                "source": "MANUAL" if actor_user_id else "SCHEDULER",
                            }
                        ),
                        created_at=now,
                    )
                )
            session.commit()
            return job.id, created_count
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def claim_due_logs(
        self,
        *,
        limit: int = 25,
        shop_id: Optional[int] = None,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
        billing_period: Optional[str] = None,
        channel: Optional[str] = None,
        customer_ids: Optional[list[int]] = None,
        delivery_namespace: Optional[str] = SIMULATION_NAMESPACE,
        processing_origin: Optional[str] = None,
    ) -> list[tuple[int, str]]:
        """Atomically claim due PENDING, RETRY_PENDING, or expired-lease PROCESSING logs."""
        now = _ensure_utc(self._now())
        lease_until = now + timedelta(seconds=max(10, int(lease_seconds)))
        session = self.session_factory()
        try:
            dialect = session.get_bind().dialect.name
            if dialect == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")

            due_cond = or_(
                and_(
                    ReminderDeliveryLog.status.in_(("PENDING", "RETRY_PENDING")),
                    or_(
                        ReminderDeliveryLog.next_retry_at.is_(None),
                        ReminderDeliveryLog.next_retry_at <= now,
                    ),
                ),
                and_(
                    ReminderDeliveryLog.status == "PROCESSING",
                    ReminderDeliveryLog.lease_expires_at.is_not(None),
                    ReminderDeliveryLog.lease_expires_at <= now,
                ),
            )
            stmt = select(ReminderDeliveryLog).where(due_cond)
            if delivery_namespace is not None:
                stmt = stmt.where(ReminderDeliveryLog.delivery_namespace == delivery_namespace)
            if shop_id is not None:
                stmt = stmt.where(ReminderDeliveryLog.shop_id == shop_id)
            if billing_period is not None:
                stmt = stmt.where(ReminderDeliveryLog.billing_period == billing_period)
            if channel is not None:
                stmt = stmt.where(ReminderDeliveryLog.channel == channel.upper())
            if customer_ids is not None:
                if not customer_ids:
                    return []
                stmt = stmt.where(ReminderDeliveryLog.customer_id.in_(customer_ids))
            if processing_origin is not None:
                stmt = stmt.where(ReminderDeliveryLog.processing_origin == processing_origin)
            stmt = stmt.order_by(
                ReminderDeliveryLog.attempt_count.asc(),
                ReminderDeliveryLog.id.asc(),
            ).limit(max(1, min(200, int(limit))))
            if dialect == "postgresql":
                stmt = stmt.with_for_update(skip_locked=True)

            rows = session.scalars(stmt).all()
            claimed: list[tuple[int, str]] = []
            for r in rows:
                tok = uuid.uuid4().hex
                r.status = "PROCESSING"
                r.claim_token = tok
                r.lease_expires_at = lease_until
                r.updated_at = now
                claimed.append((r.id, tok))
            session.commit()
            return claimed
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def process_claimed_log(
        self,
        *,
        log_id: int,
        claim_token: str,
        require_shop_auto_enabled: bool = False,
        actor_user_id: Optional[int] = None,
    ) -> str:
        """Revalidate eligibility, balance, consent & recipient, then simulate delivery."""
        now = _ensure_utc(self._now())
        session = self.session_factory()
        try:
            dialect = session.get_bind().dialect.name
            if dialect == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")

            log_stmt = select(ReminderDeliveryLog).where(ReminderDeliveryLog.id == log_id)
            if dialect == "postgresql":
                log_stmt = log_stmt.with_for_update()
            log_row = session.scalar(log_stmt)
            if (
                log_row is None
                or log_row.status != "PROCESSING"
                or log_row.claim_token != claim_token
            ):
                return "IGNORED"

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

            job_row = session.get(ReminderJob, log_row.job_id)
            if (
                require_shop_auto_enabled
                and job_row is not None
                and now > _ensure_utc(job_row.scheduled_at) + timedelta(hours=DEFAULT_CATCHUP_HOURS + 24)
            ):
                log_row.status = "CANCELLED"
                log_row.eligibility_reason = "OUTSIDE_SCHEDULE_WINDOW"
                log_row.claim_token = None
                log_row.lease_expires_at = None
                log_row.completed_at = now
                log_row.updated_at = now
                session.commit()
                return "CANCELLED"

            balances = self._compute_shop_balances(
                session, shop_id=log_row.shop_id, customer_ids=[cust.id]
            )
            current_bal = balances.get(cust.id, 0)
            consent = session.scalar(
                select(CustomerConsent).where(
                    CustomerConsent.shop_id == log_row.shop_id,
                    CustomerConsent.customer_id == cust.id,
                    CustomerConsent.channel == log_row.channel,
                )
            )
            elig = evaluate_customer_channel_eligibility(
                shop=shop,
                customer=cust,
                channel=log_row.channel,
                balance_paise=current_bal,
                consent=consent,
                require_shop_auto_enabled=require_shop_auto_enabled,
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

            rendered = render_reminder_message(
                channel=log_row.channel,
                customer_name=cust.name,
                shop_name=shop.name,
                balance_paise=current_bal,
                customer_language=cust.preferred_language,
                shop_default_language=shop.default_language,
            )
            next_attempt = int(log_row.attempt_count) + 1
            provider = self._wa_provider if log_row.channel == "WHATSAPP" else self._sms_provider
            outcome: DeliveryOutcome = provider.send(
                recipient_phone=elig.normalized_phone,
                message_text=rendered.text,
                idempotency_key=f"r3:{log_row.shop_id}:{log_row.billing_period}:{log_row.channel}:{cust.id}",
                template_id=rendered.template_id,
                template_variables=rendered.template_variables,
                attempt_number=next_attempt,
            )

            log_row.attempt_count = next_attempt
            log_row.last_attempt_at = now
            log_row.processed_amount_paise = current_bal
            log_row.message_language = rendered.language
            log_row.template_version = rendered.template_version
            log_row.message_text = rendered.text
            log_row.claim_token = None
            log_row.lease_expires_at = None
            log_row.is_simulated = True
            log_row.provider_name = f"SIMULATED_{log_row.channel}"
            log_row.provider_template_id = rendered.template_id
            log_row.outcome_code = outcome.error_code or ("SIMULATED_OK" if outcome.success else "SIMULATED_ERROR")
            log_row.updated_at = now

            session.add(
                ReminderDeliveryAttempt(
                    log_id=log_row.id,
                    shop_id=log_row.shop_id,
                    channel=log_row.channel,
                    delivery_namespace=log_row.delivery_namespace,
                    attempt_id=f"r3:{log_row.id}:{next_attempt}:{uuid.uuid4().hex[:8]}",
                    attempt_number=next_attempt,
                    provider_name=f"SIMULATED_{log_row.channel}",
                    started_at=now,
                    provider_ack_at=now if outcome.success else None,
                    completed_at=now,
                    status="ACCEPTED" if outcome.success else ("RETRYABLE_FAILURE" if outcome.retryable else "PERMANENT_FAILURE"),
                    outcome_code=log_row.outcome_code,
                    provider_message_id=outcome.provider_ref,
                    consent_revision_snapshot=log_row.consent_revision,
                    amount_snapshot_paise=current_bal,
                    retryable=bool(outcome.retryable),
                    estimated_cost_minor_units=0,
                    cost_currency="INR",
                    created_at=now,
                )
            )

            if outcome.success:
                log_row.status = "SIMULATED"
                log_row.provider_message_id = outcome.provider_ref
                log_row.error_message = None
                log_row.next_retry_at = None
                log_row.completed_at = now
                result_code = "SIMULATED"
            elif outcome.retryable and next_attempt < MAX_REMINDER_ATTEMPTS:
                delay_s = RETRY_BACKOFF_SECONDS[min(next_attempt - 1, len(RETRY_BACKOFF_SECONDS) - 1)]
                log_row.status = "RETRY_PENDING"
                log_row.next_retry_at = now + timedelta(seconds=delay_s)
                log_row.error_message = (outcome.error_message or outcome.error_code or "Retryable error")[:300]
                result_code = "RETRY_PENDING"
            else:
                log_row.status = "FAILED_PERMANENT"
                log_row.next_retry_at = None
                log_row.completed_at = now
                log_row.error_message = (outcome.error_message or outcome.error_code or "Delivery failed")[:300]
                result_code = "FAILED_PERMANENT"

            # Refresh parent job aggregate status
            job = session.get(ReminderJob, log_row.job_id)
            if job is not None:
                sib_statuses = session.scalars(
                    select(ReminderDeliveryLog.status).where(ReminderDeliveryLog.job_id == job.id)
                ).all()
                pending_set = {"PENDING", "PROCESSING", "RETRY_PENDING", "QUEUED"}
                if any(st in pending_set for st in sib_statuses):
                    job.status = "RUNNING"
                elif all(st in ("SIMULATED", "SKIPPED", "CANCELLED") for st in sib_statuses):
                    job.status = "COMPLETED"
                    job.completed_at = now
                elif any(st == "SIMULATED" for st in sib_statuses):
                    job.status = "PARTIAL"
                    job.completed_at = now
                else:
                    job.status = "FAILED"
                    job.completed_at = now
                job.updated_at = now

            session.add(
                AuditEvent(
                    shop_id=log_row.shop_id,
                    actor_user_id=actor_user_id,
                    action="REMINDER_LOG_PROCESSED",
                    entity_type="reminder_log",
                    entity_id=str(log_row.id),
                    metadata_json=json.dumps(
                        {
                            "channel": log_row.channel,
                            "status": result_code,
                            "attempt": next_attempt,
                            "simulated": True,
                        }
                    ),
                    created_at=now,
                )
            )
            session.commit()
            return result_code
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def run_scheduler_tick(
        self,
        *,
        batch_limit: int = 50,
        catchup_hours: int = DEFAULT_CATCHUP_HOURS,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
    ) -> SchedulerTickSummary:
        """One-shot bounded scheduler run: discover due shops, enqueue, claim, and process."""
        now = _ensure_utc(self._now())
        session = self.session_factory()
        try:
            shops = session.scalars(
                select(Shop).where(
                    Shop.status == "ACTIVE",
                    Shop.auto_reminders_enabled.is_(True),
                )
            ).all()
            due_shops: list[tuple[int, str, datetime]] = []
            for s in shops:
                period, sched_utc = evaluate_due_monthly_period(
                    now_utc=now,
                    tz_name=s.timezone,
                    time_hhmm=s.reminder_time_local,
                    catchup_hours=catchup_hours,
                )
                if period is not None and sched_utc is not None:
                    due_shops.append((s.id, period, sched_utc))
        finally:
            session.close()

        jobs_enq = 0
        logs_enq = 0
        for sid, period, sched_utc in due_shops:
            jid, cnt = self.enqueue_shop_period(
                shop_id=sid,
                billing_period=period,
                scheduled_at_utc=sched_utc,
                require_shop_auto_enabled=True,
            )
            if jid is not None and cnt > 0:
                jobs_enq += 1
                logs_enq += cnt

        claimed = self.claim_due_logs(limit=batch_limit, lease_seconds=lease_seconds)
        counts = {
            "SIMULATED": 0,
            "RETRY_PENDING": 0,
            "SKIPPED": 0,
            "CANCELLED": 0,
            "FAILED_PERMANENT": 0,
        }
        for log_id, tok in claimed:
            outcome = self.process_claimed_log(
                log_id=log_id,
                claim_token=tok,
                require_shop_auto_enabled=True,
            )
            if outcome in counts:
                counts[outcome] += 1

        return SchedulerTickSummary(
            shops_evaluated=len(shops),
            jobs_enqueued=jobs_enq,
            logs_enqueued=logs_enq,
            logs_claimed=len(claimed),
            logs_simulated=counts["SIMULATED"],
            logs_retried=counts["RETRY_PENDING"],
            logs_skipped=counts["SKIPPED"],
            logs_cancelled=counts["CANCELLED"],
            logs_failed_permanent=counts["FAILED_PERMANENT"],
        )
