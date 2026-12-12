"""Manual SMS reminder preparation, composer handoff, catch-up, and user-reported sent workflow."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.auth.dependencies import ShopContext
from backend.auth.permissions import (
    PERM_REMINDER_DISPATCH,
    PERM_REMINDER_VIEW,
    has_shop_permission,
)
from backend.db.models import (
    AuditEvent,
    AuthSession,
    Customer,
    CustomerConsent,
    LedgerTransaction,
    ReminderDeliveryLog,
    ReminderJob,
    Shop,
    ShopMembership,
    User,
)
from backend.models import format_inr

from .eligibility import (
    ELIGIBLE,
    evaluate_customer_channel_eligibility,
    mask_phone_display,
    normalize_mobile_10,
)
from .scheduler import (
    compute_month_schedule_utc,
    current_shop_period,
    evaluate_monthly_catchup_period,
)
from .templates import build_sms_uri, render_reminder_message

MANUAL_SMS_NAMESPACE = "MANUAL_SMS"
MANUAL_OPEN_STATUSES = frozenset({"DUE", "PREPARED", "HANDOFF_REQUESTED"})
MANUAL_TERMINAL_STATUSES = frozenset({"USER_REPORTED_SENT", "SKIPPED", "CANCELLED", "EXPIRED"})
MANUAL_ALL_STATUSES = MANUAL_OPEN_STATUSES | MANUAL_TERMINAL_STATUSES | frozenset({"INELIGIBLE"})
_PERIOD_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


class ManualSmsError(ValueError):
    def __init__(self, detail: str, status_code: int = 400) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


@dataclass(frozen=True)
class ManualSmsActor:
    user: User
    shop: Shop
    membership: ShopMembership
    session_row: AuthSession
    now: datetime


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _validate_period(billing_period: Optional[str], tz_name: str, now: datetime) -> str:
    clean = (billing_period or "").strip()
    if not clean:
        return current_shop_period(now_utc=now, tz_name=tz_name)
    if not _PERIOD_RE.match(clean):
        raise ManualSmsError("billing_period must be in YYYY-MM format.", status_code=400)
    return clean


def _require_current_period(billing_period: Optional[str], tz_name: str, now: datetime) -> str:
    cur = current_shop_period(now_utc=now, tz_name=tz_name)
    clean = _validate_period(billing_period, tz_name, now)
    if clean != cur:
        raise ManualSmsError(
            f"Manual SMS preparation and catch-up are only allowed for the current billing period ({cur}).",
            status_code=409,
        )
    return cur


def _lock_customer(session: Session, *, shop_id: int, customer_id: int) -> Optional[Customer]:
    stmt = select(Customer).where(Customer.id == customer_id, Customer.shop_id == shop_id)
    if session.get_bind().dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    return session.scalar(stmt)


def _revalidate_actor_post_lock(
    actor: ManualSmsActor, *, now_fn: Callable[[], datetime]
) -> datetime:
    """Revalidate session expiry and actor state using a fresh timestamp after all locks."""
    now = now_fn()
    if (
        actor.session_row.revoked_at is not None
        or _ensure_utc(actor.session_row.expires_at) <= now
        or actor.user.status != "ACTIVE"
        or actor.shop.status != "ACTIVE"
        or actor.membership.status != "ACTIVE"
        or (actor.session_row.credential_version or 1) != (actor.user.credential_version or 1)
    ):
        raise ManualSmsError("Session or shop context expired while acquiring locks.", status_code=409)
    return now


def _validate_manual_message(text: str) -> str:
    cleaned = " ".join((text or "").replace("\r", " ").replace("\n", " ").split())
    if not cleaned:
        raise ManualSmsError("Reminder message cannot be empty.", status_code=400)
    if len(cleaned) > 480:
        raise ManualSmsError("Reminder message must be 480 characters or fewer.", status_code=400)
    return cleaned


def _lock_and_authorize_mutation(
    session: Session,
    ctx: ShopContext,
    *,
    permission: str,
    now_fn: Callable[[], datetime],
) -> ManualSmsActor:
    dialect_name = session.get_bind().dialect.name
    if dialect_name == "sqlite":
        session.connection().exec_driver_sql("BEGIN IMMEDIATE")

    sess_stmt = select(AuthSession).where(AuthSession.id == ctx.session_id)
    if dialect_name == "postgresql":
        sess_stmt = sess_stmt.with_for_update()
    auth_sess = session.scalar(sess_stmt)

    mem_stmt = select(ShopMembership).where(
        ShopMembership.user_id == ctx.user_id,
        ShopMembership.shop_id == ctx.shop_id,
        ShopMembership.status == "ACTIVE",
    )
    if dialect_name == "postgresql":
        mem_stmt = mem_stmt.with_for_update()
    membership = session.scalar(mem_stmt)

    shop_stmt = select(Shop).where(Shop.id == ctx.shop_id)
    if dialect_name == "postgresql":
        # Use FOR SHARE so concurrent transaction INSERTs (which take FOR KEY SHARE on shops)
        # cannot form a Shop<->Customer circular deadlock with _lock_customer().
        shop_stmt = shop_stmt.with_for_update(read=True)
    shop = session.scalar(shop_stmt)
    user = session.get(User, ctx.user_id)

    now = now_fn()
    if (
        auth_sess is None
        or auth_sess.user_id != ctx.user_id
        or auth_sess.revoked_at is not None
        or _ensure_utc(auth_sess.expires_at) <= now
        or auth_sess.active_shop_id != ctx.shop_id
        or (auth_sess.shop_context_version or 1) != ctx.shop_context_version
    ):
        raise ManualSmsError("Session or shop context is no longer valid.", status_code=409)
    if (
        user is None
        or user.status != "ACTIVE"
        or not (user.phone_verified or user.is_verified or user.password_hash)
        or shop is None
        or shop.status != "ACTIVE"
        or membership is None
        or not has_shop_permission(membership.role, permission)
    ):
        raise ManualSmsError("User, shop, or membership is not authorized.", status_code=403)
    if (auth_sess.credential_version or 1) != (user.credential_version or 1):
        raise ManualSmsError("Session credentials are no longer valid.", status_code=401)
    return ManualSmsActor(user=user, shop=shop, membership=membership, session_row=auth_sess, now=now)


def _compute_balances(session: Session, shop_id: int, customer_ids: Optional[list[int]] = None) -> dict[int, int]:
    stmt = (
        select(
            LedgerTransaction.customer_id,
            func.coalesce(
                func.sum(
                    case(
                        (LedgerTransaction.tx_type == "CREDIT", LedgerTransaction.amount_paise),
                        else_=-LedgerTransaction.amount_paise,
                    )
                ),
                0,
            ),
        )
        .where(LedgerTransaction.shop_id == shop_id)
        .group_by(LedgerTransaction.customer_id)
    )
    if customer_ids is not None:
        if not customer_ids:
            return {}
        stmt = stmt.where(LedgerTransaction.customer_id.in_(customer_ids))
    return {int(cid): int(bal) for cid, bal in session.execute(stmt).all()}


def _sms_consent_map(session: Session, shop_id: int, customer_ids: Optional[list[int]] = None) -> dict[int, CustomerConsent]:
    stmt = select(CustomerConsent).where(
        CustomerConsent.shop_id == shop_id,
        CustomerConsent.channel == "SMS",
    )
    if customer_ids is not None:
        if not customer_ids:
            return {}
        stmt = stmt.where(CustomerConsent.customer_id.in_(customer_ids))
    return {c.customer_id: c for c in session.scalars(stmt).all()}


def _log_audit(
    session: Session,
    *,
    shop_id: int,
    actor_user_id: int,
    action: str,
    entity_id: str,
    metadata: dict[str, Any],
    now: datetime,
) -> None:
    session.add(
        AuditEvent(
            shop_id=shop_id,
            actor_user_id=actor_user_id,
            action=action,
            entity_type="manual_sms_reminder",
            entity_id=entity_id,
            metadata_json=json.dumps(metadata, separators=(",", ":"), sort_keys=True),
            created_at=now,
        )
    )


def _get_or_create_manual_job(
    session: Session,
    *,
    shop_id: int,
    billing_period: str,
    scheduled_at_utc: datetime,
    now: datetime,
) -> ReminderJob:
    job = session.scalar(
        select(ReminderJob).where(
            ReminderJob.shop_id == shop_id,
            ReminderJob.billing_period == billing_period,
            ReminderJob.delivery_namespace == MANUAL_SMS_NAMESPACE,
        )
    )
    if job is not None:
        return job
    try:
        with session.begin_nested():
            job = ReminderJob(
                shop_id=shop_id,
                billing_period=billing_period,
                delivery_namespace=MANUAL_SMS_NAMESPACE,
                scheduled_at=scheduled_at_utc,
                status="PENDING",
                retry_count=0,
                created_at=now,
                updated_at=now,
            )
            session.add(job)
            session.flush()
            return job
    except IntegrityError:
        existing = session.scalar(
            select(ReminderJob).where(
                ReminderJob.shop_id == shop_id,
                ReminderJob.billing_period == billing_period,
                ReminderJob.delivery_namespace == MANUAL_SMS_NAMESPACE,
            )
        )
        if existing is None:
            raise
        return existing


def _serialize_item(
    *,
    shop: Shop,
    customer: Customer,
    cur_bal: int,
    consent: Optional[CustomerConsent],
    log: Optional[ReminderDeliveryLog],
    billing_period: str,
    include_sms_uri: bool = False,
) -> dict[str, Any]:
    el = evaluate_customer_channel_eligibility(
        shop=shop,
        customer=customer,
        channel="SMS",
        balance_paise=cur_bal,
        consent=consent,
        require_shop_auto_enabled=False,
    )
    rendered = render_reminder_message(
        channel="SMS",
        customer_name=customer.name,
        shop_name=shop.name,
        balance_paise=max(0, cur_bal),
        customer_language=customer.preferred_language,
        shop_default_language=shop.default_language,
    )
    status = log.status if log is not None else ("DUE" if el.eligible else "INELIGIBLE")
    msg_text = (log.message_text if (log is not None and log.message_text) else rendered.text) if (el.eligible or log is not None) else ""
    is_stale = False
    stale_reason: Optional[str] = None
    if log is not None and log.status in MANUAL_OPEN_STATUSES:
        if not el.eligible:
            is_stale = True
            stale_reason = el.reason
        elif log.planned_amount_paise is not None and int(log.planned_amount_paise) != int(cur_bal):
            is_stale = True
            stale_reason = "BALANCE_CHANGED"
        elif log.recipient_phone and normalize_mobile_10(log.recipient_phone) != el.normalized_phone:
            is_stale = True
            stale_reason = "RECIPIENT_CHANGED"
        elif (
            log.consent_revision is not None
            and consent is not None
            and int(log.consent_revision) != int(consent.consent_revision)
        ):
            is_stale = True
            stale_reason = "CONSENT_REVISION_CHANGED"

    sms_uri = build_sms_uri(el.normalized_phone, msg_text) if (include_sms_uri and el.eligible and not is_stale and msg_text) else None
    is_terminal = log is not None and log.status in MANUAL_TERMINAL_STATUSES
    return {
        "log_id": log.id if log is not None else None,
        "customer_id": customer.id,
        "customer_name": customer.name,
        "masked_phone": mask_phone_display(log.recipient_phone if (is_terminal and log.recipient_phone) else customer.phone),
        "billing_period": billing_period,
        "channel": "SMS",
        "delivery_namespace": MANUAL_SMS_NAMESPACE,
        "status": status,
        "eligible": el.eligible,
        "eligibility_reason": el.reason,
        "current_balance_paise": cur_bal,
        "current_balance_display": format_inr(cur_bal),
        "planned_amount_paise": log.planned_amount_paise if log is not None else (cur_bal if el.eligible else None),
        "reported_amount_paise": log.processed_amount_paise if log is not None else None,
        "reported_amount_display": format_inr(log.processed_amount_paise) if (log is not None and log.processed_amount_paise is not None) else None,
        "message_text": msg_text,
        "message_language": (log.message_language if (log is not None and log.message_language) else rendered.language),
        "consent_revision": consent.consent_revision if consent is not None else None,
        "prepared_at": log.prepared_at.isoformat() if (log is not None and log.prepared_at) else None,
        "handoff_requested_at": log.handoff_requested_at.isoformat() if (log is not None and log.handoff_requested_at) else None,
        "user_reported_sent_at": log.user_reported_sent_at.isoformat() if (log is not None and log.user_reported_sent_at) else None,
        "status_reason": log.status_reason if log is not None else None,
        "is_stale": is_stale,
        "stale_reason": stale_reason,
        "sms_uri": sms_uri,
        "updated_at": log.updated_at.isoformat() if log is not None else customer.updated_at.isoformat(),
    }


class ManualSmsReminderService:
    """Service coordinating free-hosting-safe manual SMS monthly reminders."""

    def __init__(self, session_factory: Callable[[], Session], now_fn: Callable[[], datetime] = _utc_now) -> None:
        self.session_factory = session_factory
        self.now_fn = now_fn

    def catchup_manual_reminders(
        self,
        ctx: ShopContext,
        *,
        billing_period: Optional[str] = None,
    ) -> dict[str, Any]:
        session = self.session_factory()
        try:
            actor = _lock_and_authorize_mutation(
                session, ctx, permission=PERM_REMINDER_DISPATCH, now_fn=self.now_fn
            )
            shop = actor.shop
            now = actor.now
            if shop.reminder_mode != MANUAL_SMS_NAMESPACE:
                raise ManualSmsError("Shop is not configured for MANUAL_SMS mode.", status_code=409)
            period = _require_current_period(billing_period, shop.timezone, now)
            yr, mo = int(period[:4]), int(period[5:7])
            _, sched_utc = compute_month_schedule_utc(yr, mo, tz_name=shop.timezone, time_hhmm=shop.reminder_time_local)
            _, catchup_sched = evaluate_monthly_catchup_period(
                now_utc=now,
                tz_name=shop.timezone,
                time_hhmm=shop.reminder_time_local,
                explicit_merchant_catchup=True,
            )
            effective_sched = catchup_sched or sched_utc

            # Expire open MANUAL_SMS logs from older periods (month rollover)
            cur_cal_period = current_shop_period(now_utc=now, tz_name=shop.timezone)
            old_open = session.scalars(
                select(ReminderDeliveryLog).where(
                    ReminderDeliveryLog.shop_id == shop.id,
                    ReminderDeliveryLog.delivery_namespace == MANUAL_SMS_NAMESPACE,
                    ReminderDeliveryLog.billing_period < cur_cal_period,
                    ReminderDeliveryLog.status.in_(tuple(MANUAL_OPEN_STATUSES)),
                )
            ).all()
            expired_count = 0
            for old_log in old_open:
                old_log.status = "EXPIRED"
                old_log.status_reason = "MONTH_ROLLOVER_EXPIRED"
                old_log.completed_at = now
                old_log.updated_at = now
                expired_count += 1

            customers = session.scalars(
                select(Customer).where(Customer.shop_id == shop.id).order_by(Customer.id)
            ).all()
            cust_ids = [c.id for c in customers]
            bal_map = _compute_balances(session, shop.id, cust_ids)
            consent_map = _sms_consent_map(session, shop.id, cust_ids)

            existing_logs = {
                l.customer_id: l
                for l in session.scalars(
                    select(ReminderDeliveryLog).where(
                        ReminderDeliveryLog.shop_id == shop.id,
                        ReminderDeliveryLog.billing_period == period,
                        ReminderDeliveryLog.channel == "SMS",
                        ReminderDeliveryLog.delivery_namespace == MANUAL_SMS_NAMESPACE,
                    )
                ).all()
            }

            created_due = 0
            marked_ineligible = 0

            # Revalidate any existing open logs in the target period
            for cust in customers:
                existing = existing_logs.get(cust.id)
                cur_bal = bal_map.get(cust.id, 0)
                consent = consent_map.get(cust.id)
                el = evaluate_customer_channel_eligibility(
                    shop=shop,
                    customer=cust,
                    channel="SMS",
                    balance_paise=cur_bal,
                    consent=consent,
                    require_shop_auto_enabled=False,
                )
                if existing is not None and existing.status in MANUAL_OPEN_STATUSES and not el.eligible:
                    existing.status = "INELIGIBLE"
                    existing.eligibility_reason = el.reason
                    existing.status_reason = el.reason
                    existing.updated_at = now
                    marked_ineligible += 1

            if shop.auto_reminders_enabled and shop.reminder_sms_enabled and now >= effective_sched:
                job = _get_or_create_manual_job(
                    session,
                    shop_id=shop.id,
                    billing_period=period,
                    scheduled_at_utc=effective_sched,
                    now=now,
                )
                for cust in customers:
                    if cust.id in existing_logs:
                        continue
                    cur_bal = bal_map.get(cust.id, 0)
                    consent = consent_map.get(cust.id)
                    el = evaluate_customer_channel_eligibility(
                        shop=shop,
                        customer=cust,
                        channel="SMS",
                        balance_paise=cur_bal,
                        consent=consent,
                        require_shop_auto_enabled=True,
                    )
                    if not el.eligible:
                        continue
                    rendered = render_reminder_message(
                        channel="SMS",
                        customer_name=cust.name,
                        shop_name=shop.name,
                        balance_paise=cur_bal,
                        customer_language=cust.preferred_language,
                        shop_default_language=shop.default_language,
                    )
                    log_row = ReminderDeliveryLog(
                        job_id=job.id,
                        shop_id=shop.id,
                        customer_id=cust.id,
                        channel="SMS",
                        billing_period=period,
                        delivery_namespace=MANUAL_SMS_NAMESPACE,
                        status="DUE",
                        eligibility_reason=ELIGIBLE,
                        planned_amount_paise=cur_bal,
                        recipient_phone=f"+91{el.normalized_phone}",
                        consent_granted_at=el.consent_granted_at,
                        consent_revision=el.consent_revision,
                        processing_origin="MANUAL",
                        message_language=rendered.language,
                        template_version=rendered.template_version,
                        is_simulated=False,
                        message_text=rendered.text,
                        created_at=now,
                        updated_at=now,
                    )
                    session.add(log_row)
                    created_due += 1

            _log_audit(
                session,
                shop_id=shop.id,
                actor_user_id=actor.user.id,
                action="MANUAL_SMS_CATCHUP",
                entity_id=period,
                metadata={
                    "billing_period": period,
                    "created_due": created_due,
                    "expired_count": expired_count,
                    "marked_ineligible": marked_ineligible,
                },
                now=now,
            )
            session.commit()
            return {
                "billing_period": period,
                "created_due_count": created_due,
                "expired_count": expired_count,
                "marked_ineligible_count": marked_ineligible,
                "auto_reminders_enabled": bool(shop.auto_reminders_enabled),
            }
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def list_manual_reminders(
        self,
        ctx: ShopContext,
        *,
        billing_period: Optional[str] = None,
        status: Optional[str] = None,
        q: Optional[str] = None,
    ) -> dict[str, Any]:
        if not has_shop_permission(ctx.role, PERM_REMINDER_VIEW):
            raise ManualSmsError("Role is not authorized to view reminders.", status_code=403)
        session = self.session_factory()
        try:
            shop = session.get(Shop, ctx.shop_id)
            if shop is None or shop.status != "ACTIVE":
                raise ManualSmsError("Shop not found.", status_code=404)
            now = self.now_fn()
            period = _validate_period(billing_period, shop.timezone, now)

            customers = session.scalars(
                select(Customer).where(Customer.shop_id == shop.id)
            ).all()
            cust_map = {c.id: c for c in customers}
            cust_ids = list(cust_map.keys())
            bal_map = _compute_balances(session, shop.id, cust_ids)
            consent_map = _sms_consent_map(session, shop.id, cust_ids)

            logs = session.scalars(
                select(ReminderDeliveryLog).where(
                    ReminderDeliveryLog.shop_id == shop.id,
                    ReminderDeliveryLog.billing_period == period,
                    ReminderDeliveryLog.channel == "SMS",
                    ReminderDeliveryLog.delivery_namespace == MANUAL_SMS_NAMESPACE,
                )
            ).all()
            log_by_cid = {l.customer_id: l for l in logs}

            items: list[dict[str, Any]] = []
            counts = {
                "due_count": 0,
                "prepared_count": 0,
                "handoff_requested_count": 0,
                "user_reported_sent_count": 0,
                "skipped_count": 0,
                "cancelled_count": 0,
                "ineligible_count": 0,
                "expired_count": 0,
                "eligible_count": 0,
                "total_eligible_amount_paise": 0,
            }

            for cust in customers:
                cur_bal = bal_map.get(cust.id, 0)
                consent = consent_map.get(cust.id)
                log = log_by_cid.get(cust.id)
                # Hide archived customers unless they already have a persisted reminder log for this period
                if cust.is_archived and log is None:
                    continue
                # Hide zero-balance customers without consent/phone unless they have a log, or include as INELIGIBLE
                item = _serialize_item(
                    shop=shop,
                    customer=cust,
                    cur_bal=cur_bal,
                    consent=consent,
                    log=log,
                    billing_period=period,
                    include_sms_uri=False,
                )
                st = item["status"]
                if st == "DUE":
                    counts["due_count"] += 1
                elif st == "PREPARED":
                    counts["prepared_count"] += 1
                elif st == "HANDOFF_REQUESTED":
                    counts["handoff_requested_count"] += 1
                elif st == "USER_REPORTED_SENT":
                    counts["user_reported_sent_count"] += 1
                elif st == "SKIPPED":
                    counts["skipped_count"] += 1
                elif st == "CANCELLED":
                    counts["cancelled_count"] += 1
                elif st == "INELIGIBLE":
                    counts["ineligible_count"] += 1
                elif st == "EXPIRED":
                    counts["expired_count"] += 1

                if item["eligible"]:
                    counts["eligible_count"] += 1
                    counts["total_eligible_amount_paise"] += max(0, cur_bal)

                items.append(item)

            clean_status = (status or "").strip().upper()
            clean_q = (q or "").strip().lower()
            filtered = items
            if clean_status:
                if clean_status not in MANUAL_ALL_STATUSES:
                    raise ManualSmsError("Invalid reminder status filter.", status_code=400)
                filtered = [i for i in filtered if i["status"] == clean_status]
            if clean_q:
                filtered = [
                    i
                    for i in filtered
                    if clean_q in i["customer_name"].lower() or clean_q in i["masked_phone"].lower()
                ]

            filtered.sort(key=lambda i: (0 if i["eligible"] else 1, -int(i["current_balance_paise"]), i["customer_name"].lower()))
            return {
                "shop_id": shop.id,
                "billing_period": period,
                "reminder_mode": shop.reminder_mode,
                **counts,
                "total_eligible_amount_display": format_inr(counts["total_eligible_amount_paise"]),
                "items": filtered,
            }
        finally:
            session.close()

    def prepare_manual_reminder(
        self,
        ctx: ShopContext,
        customer_id: int,
        *,
        billing_period: Optional[str] = None,
        custom_message: Optional[str] = None,
    ) -> dict[str, Any]:
        session = self.session_factory()
        try:
            actor = _lock_and_authorize_mutation(
                session, ctx, permission=PERM_REMINDER_DISPATCH, now_fn=self.now_fn
            )
            shop = actor.shop
            now = actor.now
            if shop.reminder_mode != MANUAL_SMS_NAMESPACE:
                raise ManualSmsError("Shop is not configured for MANUAL_SMS mode.", status_code=409)
            if not shop.auto_reminders_enabled or not shop.reminder_sms_enabled:
                raise ManualSmsError(
                    "Monthly SMS reminders are disabled in shop settings.",
                    status_code=409,
                )
            period = _require_current_period(billing_period, shop.timezone, now)
            yr, mo = int(period[:4]), int(period[5:7])
            _, sched_utc = compute_month_schedule_utc(yr, mo, tz_name=shop.timezone, time_hhmm=shop.reminder_time_local)

            cust = _lock_customer(session, shop_id=shop.id, customer_id=customer_id)
            if cust is None:
                raise ManualSmsError("Customer not found.", status_code=404)
            now = _revalidate_actor_post_lock(actor, now_fn=self.now_fn)
            period = _require_current_period(billing_period, shop.timezone, now)

            cur_bal = _compute_balances(session, shop.id, [cust.id]).get(cust.id, 0)
            consent = _sms_consent_map(session, shop.id, [cust.id]).get(cust.id)
            el = evaluate_customer_channel_eligibility(
                shop=shop,
                customer=cust,
                channel="SMS",
                balance_paise=cur_bal,
                consent=consent,
                require_shop_auto_enabled=False,
            )

            log = session.scalar(
                select(ReminderDeliveryLog).where(
                    ReminderDeliveryLog.shop_id == shop.id,
                    ReminderDeliveryLog.customer_id == cust.id,
                    ReminderDeliveryLog.billing_period == period,
                    ReminderDeliveryLog.channel == "SMS",
                    ReminderDeliveryLog.delivery_namespace == MANUAL_SMS_NAMESPACE,
                )
            )
            if log is not None and log.status in MANUAL_TERMINAL_STATUSES:
                raise ManualSmsError(
                    f"Reminder is already {log.status} for {period}.",
                    status_code=409,
                )
            if not el.eligible:
                if log is not None and log.status in MANUAL_OPEN_STATUSES:
                    log.status = "INELIGIBLE"
                    log.eligibility_reason = el.reason
                    log.status_reason = el.reason
                    log.updated_at = now
                    session.commit()
                raise ManualSmsError(
                    f"Customer is not eligible for SMS reminder ({el.reason}).",
                    status_code=409,
                )

            rendered = render_reminder_message(
                channel="SMS",
                customer_name=cust.name,
                shop_name=shop.name,
                balance_paise=cur_bal,
                customer_language=cust.preferred_language,
                shop_default_language=shop.default_language,
            )
            final_msg = _validate_manual_message(custom_message) if custom_message is not None else rendered.text

            job = _get_or_create_manual_job(
                session, shop_id=shop.id, billing_period=period, scheduled_at_utc=sched_utc, now=now
            )
            if log is None:
                log = ReminderDeliveryLog(
                    job_id=job.id,
                    shop_id=shop.id,
                    customer_id=cust.id,
                    channel="SMS",
                    billing_period=period,
                    delivery_namespace=MANUAL_SMS_NAMESPACE,
                    status="PREPARED",
                    processing_origin="MANUAL",
                    is_simulated=False,
                    created_at=now,
                    updated_at=now,
                )
                session.add(log)

            log.status = "PREPARED" if log.status != "HANDOFF_REQUESTED" else "HANDOFF_REQUESTED"
            log.eligibility_reason = ELIGIBLE
            log.planned_amount_paise = cur_bal
            log.recipient_phone = f"+91{el.normalized_phone}"
            log.consent_granted_at = el.consent_granted_at
            log.consent_revision = el.consent_revision
            log.message_language = rendered.language
            log.template_version = rendered.template_version
            log.message_text = final_msg
            log.prepared_at = now
            log.prepared_by_user_id = actor.user.id
            log.status_reason = None
            log.updated_at = now
            session.flush()

            _log_audit(
                session,
                shop_id=shop.id,
                actor_user_id=actor.user.id,
                action="MANUAL_SMS_PREPARED",
                entity_id=str(log.id),
                metadata={
                    "customer_id": cust.id,
                    "billing_period": period,
                    "planned_amount_paise": cur_bal,
                    "consent_revision": el.consent_revision,
                    "language": rendered.language,
                },
                now=now,
            )
            session.commit()
            return _serialize_item(
                shop=shop,
                customer=cust,
                cur_bal=cur_bal,
                consent=consent,
                log=log,
                billing_period=period,
                include_sms_uri=True,
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def _validate_prepared_for_action(
        self,
        session: Session,
        *,
        actor: ManualSmsActor,
        log_id: int,
        action_label: str,
        expected_balance_paise: Optional[int],
        expected_message_text: Optional[str],
    ) -> tuple[ReminderDeliveryLog, Customer, int, Optional[CustomerConsent], Any, datetime]:
        shop = actor.shop
        if shop.reminder_mode != MANUAL_SMS_NAMESPACE:
            raise ManualSmsError("Shop is not configured for MANUAL_SMS mode.", status_code=409)
        if not shop.auto_reminders_enabled or not shop.reminder_sms_enabled:
            raise ManualSmsError(
                "Monthly SMS reminders are disabled in shop settings.",
                status_code=409,
            )

        log = session.scalar(
            select(ReminderDeliveryLog).where(
                ReminderDeliveryLog.id == log_id,
                ReminderDeliveryLog.shop_id == shop.id,
                ReminderDeliveryLog.delivery_namespace == MANUAL_SMS_NAMESPACE,
            )
        )
        if log is None:
            raise ManualSmsError("Manual reminder not found.", status_code=404)
        if log.status in MANUAL_TERMINAL_STATUSES:
            raise ManualSmsError(f"Cannot {action_label} in status {log.status}.", status_code=409)
        if log.status not in ("PREPARED", "HANDOFF_REQUESTED"):
            raise ManualSmsError(
                f"Prepare the reminder before attempting {action_label}.",
                status_code=409,
            )

        cust = _lock_customer(session, shop_id=shop.id, customer_id=log.customer_id)
        if cust is None:
            raise ManualSmsError("Customer not found.", status_code=404)
        now = _revalidate_actor_post_lock(actor, now_fn=self.now_fn)

        cur_period = current_shop_period(now_utc=now, tz_name=shop.timezone)
        if log.billing_period != cur_period:
            log.status = "EXPIRED"
            log.status_reason = "MONTH_ROLLOVER_EXPIRED"
            log.completed_at = now
            log.updated_at = now
            session.commit()
            raise ManualSmsError("Reminder has expired after month rollover.", status_code=409)

        cur_bal = _compute_balances(session, shop.id, [cust.id]).get(cust.id, 0)
        consent = _sms_consent_map(session, shop.id, [cust.id]).get(cust.id)
        el = evaluate_customer_channel_eligibility(
            shop=shop,
            customer=cust,
            channel="SMS",
            balance_paise=cur_bal,
            consent=consent,
            require_shop_auto_enabled=False,
        )
        if not el.eligible:
            log.status = "INELIGIBLE"
            log.eligibility_reason = el.reason
            log.status_reason = el.reason
            log.updated_at = now
            session.commit()
            raise ManualSmsError(
                f"Customer is no longer eligible for {action_label} ({el.reason}).",
                status_code=409,
            )

        if expected_balance_paise is not None and int(expected_balance_paise) != int(cur_bal):
            raise ManualSmsError(
                "Customer balance changed since preparation. Please refresh and prepare again.",
                status_code=409,
            )
        if log.planned_amount_paise is not None and int(log.planned_amount_paise) != int(cur_bal):
            raise ManualSmsError(
                "Prepared balance is stale. Please refresh and prepare again.",
                status_code=409,
            )
        if log.recipient_phone and normalize_mobile_10(log.recipient_phone) != el.normalized_phone:
            raise ManualSmsError(
                "Customer phone number changed since preparation. Please prepare again.",
                status_code=409,
            )
        if (
            log.consent_revision is not None
            and consent is not None
            and int(log.consent_revision) != int(consent.consent_revision)
        ):
            raise ManualSmsError(
                "Customer SMS consent changed since preparation. Please prepare again.",
                status_code=409,
            )
        if expected_message_text is not None and expected_message_text != (log.message_text or ""):
            raise ManualSmsError(
                "Prepared message text is stale. Please refresh and prepare again.",
                status_code=409,
            )
        return log, cust, cur_bal, consent, el, now

    def authorize_manual_copy(
        self,
        ctx: ShopContext,
        log_id: int,
        *,
        expected_balance_paise: Optional[int] = None,
        expected_message_text: Optional[str] = None,
    ) -> dict[str, Any]:
        session = self.session_factory()
        try:
            actor = _lock_and_authorize_mutation(
                session, ctx, permission=PERM_REMINDER_DISPATCH, now_fn=self.now_fn
            )
            log, cust, cur_bal, consent, el, now = self._validate_prepared_for_action(
                session,
                actor=actor,
                log_id=log_id,
                action_label="copy message",
                expected_balance_paise=expected_balance_paise,
                expected_message_text=expected_message_text,
            )
            _log_audit(
                session,
                shop_id=actor.shop.id,
                actor_user_id=actor.user.id,
                action="MANUAL_SMS_COPY_AUTHORIZED",
                entity_id=str(log.id),
                metadata={
                    "customer_id": cust.id,
                    "billing_period": log.billing_period,
                    "planned_amount_paise": cur_bal,
                    "consent_revision": el.consent_revision,
                },
                now=now,
            )
            session.commit()
            return _serialize_item(
                shop=actor.shop,
                customer=cust,
                cur_bal=cur_bal,
                consent=consent,
                log=log,
                billing_period=log.billing_period,
                include_sms_uri=False,
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def request_manual_handoff(
        self,
        ctx: ShopContext,
        log_id: int,
        *,
        expected_balance_paise: Optional[int] = None,
        expected_message_text: Optional[str] = None,
    ) -> dict[str, Any]:
        session = self.session_factory()
        try:
            actor = _lock_and_authorize_mutation(
                session, ctx, permission=PERM_REMINDER_DISPATCH, now_fn=self.now_fn
            )
            shop = actor.shop
            log, cust, cur_bal, consent, el, now = self._validate_prepared_for_action(
                session,
                actor=actor,
                log_id=log_id,
                action_label="SMS handoff",
                expected_balance_paise=expected_balance_paise,
                expected_message_text=expected_message_text,
            )

            if log.status != "HANDOFF_REQUESTED":
                log.status = "HANDOFF_REQUESTED"
                log.handoff_requested_at = now
                log.handoff_by_user_id = actor.user.id
                log.planned_amount_paise = cur_bal
                log.recipient_phone = f"+91{el.normalized_phone}"
                log.consent_revision = el.consent_revision
                log.updated_at = now
                _log_audit(
                    session,
                    shop_id=shop.id,
                    actor_user_id=actor.user.id,
                    action="MANUAL_SMS_HANDOFF_REQUESTED",
                    entity_id=str(log.id),
                    metadata={
                        "customer_id": cust.id,
                        "billing_period": log.billing_period,
                        "planned_amount_paise": cur_bal,
                        "consent_revision": el.consent_revision,
                    },
                    now=now,
                )
                session.commit()

            return _serialize_item(
                shop=shop,
                customer=cust,
                cur_bal=cur_bal,
                consent=consent,
                log=log,
                billing_period=log.billing_period,
                include_sms_uri=True,
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def mark_manual_sent(self, ctx: ShopContext, log_id: int) -> dict[str, Any]:
        session = self.session_factory()
        try:
            actor = _lock_and_authorize_mutation(
                session, ctx, permission=PERM_REMINDER_DISPATCH, now_fn=self.now_fn
            )
            shop = actor.shop
            now = actor.now

            log = session.scalar(
                select(ReminderDeliveryLog).where(
                    ReminderDeliveryLog.id == log_id,
                    ReminderDeliveryLog.shop_id == shop.id,
                    ReminderDeliveryLog.delivery_namespace == MANUAL_SMS_NAMESPACE,
                )
            )
            if log is None:
                raise ManualSmsError("Manual reminder not found.", status_code=404)

            cust = _lock_customer(session, shop_id=shop.id, customer_id=log.customer_id)
            if cust is None:
                raise ManualSmsError("Customer not found.", status_code=404)
            now = _revalidate_actor_post_lock(actor, now_fn=self.now_fn)
            cur_bal = _compute_balances(session, shop.id, [cust.id]).get(cust.id, 0)
            consent = _sms_consent_map(session, shop.id, [cust.id]).get(cust.id)

            if log.status == "USER_REPORTED_SENT":
                return _serialize_item(
                    shop=shop,
                    customer=cust,
                    cur_bal=cur_bal,
                    consent=consent,
                    log=log,
                    billing_period=log.billing_period,
                    include_sms_uri=False,
                )

            if log.status not in ("PREPARED", "HANDOFF_REQUESTED"):
                raise ManualSmsError(
                    f"Cannot mark reminder as sent from status {log.status}. Prepare the message first.",
                    status_code=409,
                )
            cur_period = current_shop_period(now_utc=now, tz_name=shop.timezone)
            if log.billing_period != cur_period and log.status == "PREPARED":
                log.status = "EXPIRED"
                log.status_reason = "MONTH_ROLLOVER_EXPIRED"
                log.completed_at = now
                log.updated_at = now
                session.commit()
                raise ManualSmsError("Prepared reminder expired after month rollover.", status_code=409)

            log.status = "USER_REPORTED_SENT"
            log.user_reported_sent_at = now
            log.reported_sent_by_user_id = actor.user.id
            log.processed_amount_paise = log.planned_amount_paise if log.planned_amount_paise is not None else cur_bal
            log.completed_at = now
            log.updated_at = now

            _log_audit(
                session,
                shop_id=shop.id,
                actor_user_id=actor.user.id,
                action="MANUAL_SMS_USER_REPORTED_SENT",
                entity_id=str(log.id),
                metadata={
                    "customer_id": cust.id,
                    "billing_period": log.billing_period,
                    "reported_amount_paise": log.processed_amount_paise,
                    "consent_revision": log.consent_revision,
                },
                now=now,
            )
            session.commit()
            return _serialize_item(
                shop=shop,
                customer=cust,
                cur_bal=cur_bal,
                consent=consent,
                log=log,
                billing_period=log.billing_period,
                include_sms_uri=False,
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def skip_or_cancel_manual_reminder(
        self,
        ctx: ShopContext,
        log_id: int,
        *,
        action: str = "SKIP",
        reason: str = "",
    ) -> dict[str, Any]:
        target_status = "CANCELLED" if action.strip().upper() == "CANCEL" else "SKIPPED"
        clean_reason = " ".join((reason or "").strip().split())[:120] or (
            "MERCHANT_CANCELLED" if target_status == "CANCELLED" else "MERCHANT_SKIPPED"
        )
        session = self.session_factory()
        try:
            actor = _lock_and_authorize_mutation(
                session, ctx, permission=PERM_REMINDER_DISPATCH, now_fn=self.now_fn
            )
            shop = actor.shop
            now = actor.now

            log = session.scalar(
                select(ReminderDeliveryLog).where(
                    ReminderDeliveryLog.id == log_id,
                    ReminderDeliveryLog.shop_id == shop.id,
                    ReminderDeliveryLog.delivery_namespace == MANUAL_SMS_NAMESPACE,
                )
            )
            if log is None:
                raise ManualSmsError("Manual reminder not found.", status_code=404)

            cust = _lock_customer(session, shop_id=shop.id, customer_id=log.customer_id)
            if cust is None:
                raise ManualSmsError("Customer not found.", status_code=404)
            now = _revalidate_actor_post_lock(actor, now_fn=self.now_fn)
            cur_bal = _compute_balances(session, shop.id, [cust.id]).get(cust.id, 0)
            consent = _sms_consent_map(session, shop.id, [cust.id]).get(cust.id)

            if log.status == target_status:
                return _serialize_item(
                    shop=shop,
                    customer=cust,
                    cur_bal=cur_bal,
                    consent=consent,
                    log=log,
                    billing_period=log.billing_period,
                    include_sms_uri=False,
                )
            if log.status in MANUAL_TERMINAL_STATUSES:
                raise ManualSmsError(f"Reminder is already {log.status}.", status_code=409)

            log.status = target_status
            log.status_reason = clean_reason
            log.completed_at = now
            log.updated_at = now

            _log_audit(
                session,
                shop_id=shop.id,
                actor_user_id=actor.user.id,
                action=f"MANUAL_SMS_{target_status}",
                entity_id=str(log.id),
                metadata={
                    "customer_id": cust.id,
                    "billing_period": log.billing_period,
                    "reason": clean_reason,
                },
                now=now,
            )
            session.commit()
            return _serialize_item(
                shop=shop,
                customer=cust,
                cur_bal=cur_bal,
                consent=consent,
                log=log,
                billing_period=log.billing_period,
                include_sms_uri=False,
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
