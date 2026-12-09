"""Tenant-scoped business services for VoiceKhata Round 3 Phase 4."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import desc, select
from sqlalchemy.orm import Session, sessionmaker

from backend.auth.config import AuthConfig
from backend.auth.dependencies import ShopContext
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
    utc_now,
)
from backend.models import VoiceIntent, format_inr, normalize_name, rupees_to_paise
from backend.reminder_service import SIMULATION_NOTICE, ReminderService
from backend.schemas import CustomerOut as LegacyCustomerOut
from backend.schemas import DashboardSummary as LegacyDashboardSummary
from backend.schemas import TransactionOut as LegacyTransactionOut
from backend.voice_parser import parse_voice_transcript

from .confirmation import (
    ConfirmationTokenError,
    sign_confirmation_token,
    verify_confirmation_token,
    verify_confirmation_token_for_cancel,
)
from .schemas import (
    R3ConsentUpdate,
    R3CustomerCreate,
    R3CustomerDetailOut,
    R3CustomerOut,
    R3CustomerUpdate,
    R3DashboardSummaryOut,
    R3ReminderDispatchOut,
    R3ReminderDispatchRequest,
    R3ReminderLogOut,
    R3ReminderPreviewItemOut,
    R3ShopSettingsOut,
    R3ShopSettingsUpdate,
    R3TransactionCancelOut,
    R3TransactionCancelRequest,
    R3TransactionCommitRequest,
    R3TransactionOut,
    R3TransactionPreviewOut,
    R3TransactionPreviewRequest,
    R3VoiceParseOut,
    R3VoiceParseRequest,
)


class R3BusinessError(Exception):
    """Domain error with explicit HTTP status code."""

    def __init__(self, detail: str, status_code: int = 400) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _normalize_optional_phone(phone: Optional[str]) -> str:
    raw = (phone or "").strip()
    if not raw:
        return ""
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) != 10 or digits[0] not in {"6", "7", "8", "9"}:
        raise R3BusinessError(
            "Enter a valid 10-digit Indian mobile number or leave phone blank.",
            status_code=400,
        )
    return digits


def _ist_day_bounds(tz_name: str) -> tuple[datetime, datetime]:
    try:
        tz = ZoneInfo(tz_name or "Asia/Kolkata")
    except ZoneInfoNotFoundError:
        tz = ZoneInfo("Asia/Kolkata")
    local_now = utc_now().astimezone(tz)
    start_local = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    end_local = start_local + timedelta(days=1)
    return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)


def _current_billing_period(tz_name: str) -> str:
    try:
        tz = ZoneInfo(tz_name or "Asia/Kolkata")
    except ZoneInfoNotFoundError:
        tz = ZoneInfo("Asia/Kolkata")
    return utc_now().astimezone(tz).strftime("%Y-%m")


class R3BusinessService:
    """Enforces strict shop_id scoping across all Round 3 business operations."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        auth_config: AuthConfig,
        confirmation_ttl_seconds: int = 300,
    ) -> None:
        self.session_factory = session_factory
        self.auth_config = auth_config
        self.confirmation_ttl_seconds = confirmation_ttl_seconds

    def _log_audit(
        self,
        session: Session,
        *,
        shop_id: int,
        actor_user_id: int,
        action: str,
        entity_type: str,
        entity_id: str,
        metadata: Optional[dict] = None,
    ) -> None:
        session.add(
            AuditEvent(
                shop_id=shop_id,
                actor_user_id=actor_user_id,
                action=action,
                entity_type=entity_type,
                entity_id=entity_id,
                metadata_json=json.dumps(metadata or {}),
                created_at=utc_now(),
            )
        )

    def _compute_shop_balances(
        self,
        session: Session,
        *,
        shop_id: int,
        customer_ids: Optional[list[int]] = None,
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
        self,
        session: Session,
        *,
        shop_id: int,
        customer_ids: Optional[list[int]] = None,
    ) -> dict[int, tuple[bool, bool]]:
        stmt = select(CustomerConsent).where(CustomerConsent.shop_id == shop_id)
        if customer_ids is not None:
            if not customer_ids:
                return {}
            stmt = stmt.where(CustomerConsent.customer_id.in_(customer_ids))
        rows = session.scalars(stmt).all()
        result: dict[int, list[bool]] = {}
        for row in rows:
            flags = result.setdefault(row.customer_id, [False, False])
            if row.channel == "WHATSAPP":
                flags[0] = bool(row.is_consented)
            elif row.channel == "SMS":
                flags[1] = bool(row.is_consented)
        return {cid: (flags[0], flags[1]) for cid, flags in result.items()}

    def _to_customer_out(
        self,
        customer: Customer,
        *,
        balance_paise: int,
        whatsapp_opted_in: bool,
        sms_opted_in: bool,
    ) -> R3CustomerOut:
        return R3CustomerOut(
            id=customer.id,
            shop_id=customer.shop_id,
            name=customer.name,
            normalized_name=customer.normalized_name,
            phone=customer.phone,
            address=customer.address,
            preferred_language=customer.preferred_language,
            balance_paise=balance_paise,
            balance_display=format_inr(balance_paise),
            whatsapp_opted_in=whatsapp_opted_in,
            sms_opted_in=sms_opted_in,
            is_archived=bool(customer.is_archived),
            created_at=_ensure_utc(customer.created_at).isoformat(),
            updated_at=_ensure_utc(customer.updated_at).isoformat(),
        )

    def _to_tx_out(
        self,
        tx: LedgerTransaction,
        *,
        customer_name: str,
        duplicate_prevented: bool = False,
    ) -> R3TransactionOut:
        return R3TransactionOut(
            id=tx.id,
            shop_id=tx.shop_id,
            customer_id=tx.customer_id,
            customer_name=customer_name,
            tx_type=tx.tx_type,
            amount_paise=int(tx.amount_paise),
            amount_display=format_inr(int(tx.amount_paise)),
            note=tx.note,
            source=tx.source,
            raw_transcript=tx.raw_transcript,
            client_tx_id=tx.client_tx_id,
            reverses_tx_id=tx.reverses_tx_id,
            created_by_user_id=tx.created_by_user_id,
            created_at=_ensure_utc(tx.created_at).isoformat(),
            duplicate_prevented=duplicate_prevented,
        )

    def _get_scoped_customer(
        self, session: Session, *, shop_id: int, customer_id: int
    ) -> Customer:
        customer = session.scalar(
            select(Customer).where(
                Customer.id == customer_id,
                Customer.shop_id == shop_id,
            )
        )
        if customer is None:
            raise R3BusinessError("Customer not found.", status_code=404)
        return customer

    def get_dashboard_summary(self, ctx: ShopContext) -> R3DashboardSummaryOut:
        session = self.session_factory()
        try:
            customers = session.scalars(
                select(Customer).where(
                    Customer.shop_id == ctx.shop_id,
                    Customer.is_archived.is_(False),
                )
            ).all()
            all_shop_customers = {
                c.id: c
                for c in session.scalars(
                    select(Customer).where(Customer.shop_id == ctx.shop_id)
                ).all()
            }
            balances = self._compute_shop_balances(session, shop_id=ctx.shop_id)
            consents = self._get_consents_map(session, shop_id=ctx.shop_id)

            active_outs = [
                self._to_customer_out(
                    c,
                    balance_paise=balances.get(c.id, 0),
                    whatsapp_opted_in=consents.get(c.id, (False, False))[0],
                    sms_opted_in=consents.get(c.id, (False, False))[1],
                )
                for c in customers
            ]
            total_outstanding_paise = sum(c.balance_paise for c in active_outs)
            customers_with_dues_count = sum(1 for c in active_outs if c.balance_paise > 0)
            top_dues = sorted(
                [c for c in active_outs if c.balance_paise > 0],
                key=lambda item: (-item.balance_paise, item.name.lower()),
            )[:5]

            day_start, day_end = _ist_day_bounds(ctx.timezone)
            all_txs = session.scalars(
                select(LedgerTransaction)
                .where(LedgerTransaction.shop_id == ctx.shop_id)
                .order_by(desc(LedgerTransaction.created_at), desc(LedgerTransaction.id))
            ).all()

            total_credit_today = 0
            total_payments_today = 0
            tx_today_count = 0
            for tx in all_txs:
                created_utc = _ensure_utc(tx.created_at)
                if day_start <= created_utc < day_end:
                    tx_today_count += 1
                    if tx.tx_type == "CREDIT":
                        total_credit_today += int(tx.amount_paise)
                    elif tx.tx_type == "PAYMENT":
                        total_payments_today += int(tx.amount_paise)

            recent_txs = [
                self._to_tx_out(
                    tx,
                    customer_name=all_shop_customers[tx.customer_id].name
                    if tx.customer_id in all_shop_customers
                    else "Customer",
                )
                for tx in all_txs[:10]
            ]

            return R3DashboardSummaryOut(
                shop_id=ctx.shop_id,
                shop_name=ctx.shop_name,
                shop_location=ctx.shop_location,
                default_language=ctx.default_language,
                timezone=ctx.timezone,
                role=ctx.role,
                shop_context_version=ctx.shop_context_version,
                total_outstanding_paise=total_outstanding_paise,
                total_outstanding_display=format_inr(total_outstanding_paise),
                total_credit_today_paise=total_credit_today,
                total_credit_today_display=format_inr(total_credit_today),
                total_payments_today_paise=total_payments_today,
                total_payments_today_display=format_inr(total_payments_today),
                customers_count=len(active_outs),
                customers_with_dues_count=customers_with_dues_count,
                transactions_today_count=tx_today_count,
                top_dues=top_dues,
                recent_transactions=recent_txs,
            )
        finally:
            session.close()

    def list_customers(
        self,
        ctx: ShopContext,
        *,
        query: Optional[str] = None,
        due_only: bool = False,
        include_archived: bool = False,
    ) -> list[R3CustomerOut]:
        session = self.session_factory()
        try:
            stmt = select(Customer).where(Customer.shop_id == ctx.shop_id)
            if not include_archived:
                stmt = stmt.where(Customer.is_archived.is_(False))
            customers = session.scalars(stmt.order_by(Customer.name.asc(), Customer.id.asc())).all()
            cids = [c.id for c in customers]
            balances = self._compute_shop_balances(session, shop_id=ctx.shop_id, customer_ids=cids)
            consents = self._get_consents_map(session, shop_id=ctx.shop_id, customer_ids=cids)

            q_norm = (query or "").strip().lower()
            items: list[R3CustomerOut] = []
            for c in customers:
                bal = balances.get(c.id, 0)
                if due_only and bal <= 0:
                    continue
                if q_norm and q_norm not in c.name.lower() and q_norm not in c.phone.lower():
                    continue
                wa, sms = consents.get(c.id, (False, False))
                items.append(
                    self._to_customer_out(
                        c,
                        balance_paise=bal,
                        whatsapp_opted_in=wa,
                        sms_opted_in=sms,
                    )
                )
            return items
        finally:
            session.close()

    def create_customer(self, ctx: ShopContext, payload: R3CustomerCreate) -> R3CustomerOut:
        clean_name = " ".join(payload.name.strip().split())
        if not clean_name:
            raise R3BusinessError("Customer name is required.", status_code=400)
        clean_phone = _normalize_optional_phone(payload.phone)
        clean_address = payload.address.strip()

        now = utc_now()
        session = self.session_factory()
        try:
            customer = Customer(
                shop_id=ctx.shop_id,
                name=clean_name,
                normalized_name=normalize_name(clean_name),
                phone=clean_phone,
                address=clean_address,
                preferred_language=payload.preferred_language,
                is_archived=False,
                created_at=now,
                updated_at=now,
            )
            session.add(customer)
            session.flush()

            session.add_all(
                [
                    CustomerConsent(
                        shop_id=ctx.shop_id,
                        customer_id=customer.id,
                        channel="WHATSAPP",
                        is_consented=False,
                        updated_at=now,
                    ),
                    CustomerConsent(
                        shop_id=ctx.shop_id,
                        customer_id=customer.id,
                        channel="SMS",
                        is_consented=False,
                        updated_at=now,
                    ),
                ]
            )
            self._log_audit(
                session,
                shop_id=ctx.shop_id,
                actor_user_id=ctx.user_id,
                action="CUSTOMER_CREATED",
                entity_type="customer",
                entity_id=str(customer.id),
                metadata={"name": clean_name},
            )
            session.commit()
            return self._to_customer_out(
                customer,
                balance_paise=0,
                whatsapp_opted_in=False,
                sms_opted_in=False,
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def cancel_transaction(
        self, ctx: ShopContext, payload: R3TransactionCancelRequest
    ) -> R3TransactionCancelOut:
        try:
            verify_confirmation_token_for_cancel(
                secret=self.auth_config.auth_secret,
                token=payload.confirmation_token,
                expected_user_id=ctx.user_id,
                expected_session_id=ctx.session_id,
                expected_shop_id=ctx.shop_id,
                expected_shop_context_version=ctx.shop_context_version,
                expected_client_tx_id=payload.client_tx_id,
            )
        except ConfirmationTokenError as exc:
            raise R3BusinessError(str(exc), status_code=400) from exc

        token_digest = hashlib.sha256(payload.confirmation_token.encode("utf-8")).hexdigest()
        session = self.session_factory()
        try:
            existing_tx = session.scalar(
                select(LedgerTransaction).where(
                    LedgerTransaction.shop_id == ctx.shop_id,
                    LedgerTransaction.client_tx_id == payload.client_tx_id,
                )
            )
            if existing_tx is not None:
                raise R3BusinessError(
                    "Transaction has already been committed and cannot be cancelled.",
                    status_code=409,
                )
            already = session.scalar(
                select(AuditEvent).where(
                    AuditEvent.shop_id == ctx.shop_id,
                    AuditEvent.action == "CONFIRMATION_CANCELLED",
                    AuditEvent.entity_type == "confirmation_token",
                    AuditEvent.entity_id == token_digest,
                )
            )
            if already is None:
                self._log_audit(
                    session,
                    shop_id=ctx.shop_id,
                    actor_user_id=ctx.user_id,
                    action="CONFIRMATION_CANCELLED",
                    entity_type="confirmation_token",
                    entity_id=token_digest,
                    metadata={"client_tx_id": payload.client_tx_id},
                )
                session.commit()
            return R3TransactionCancelOut(
                cancelled=True,
                client_tx_id=payload.client_tx_id,
                message="Pending transaction confirmation cancelled.",
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def get_customer_detail(self, ctx: ShopContext, customer_id: int) -> R3CustomerDetailOut:
        session = self.session_factory()
        try:
            customer = self._get_scoped_customer(session, shop_id=ctx.shop_id, customer_id=customer_id)
            balances = self._compute_shop_balances(
                session, shop_id=ctx.shop_id, customer_ids=[customer.id]
            )
            consents = self._get_consents_map(
                session, shop_id=ctx.shop_id, customer_ids=[customer.id]
            )
            wa, sms = consents.get(customer.id, (False, False))
            txs = session.scalars(
                select(LedgerTransaction)
                .where(
                    LedgerTransaction.shop_id == ctx.shop_id,
                    LedgerTransaction.customer_id == customer.id,
                )
                .order_by(desc(LedgerTransaction.created_at), desc(LedgerTransaction.id))
            ).all()
            return R3CustomerDetailOut(
                customer=self._to_customer_out(
                    customer,
                    balance_paise=balances.get(customer.id, 0),
                    whatsapp_opted_in=wa,
                    sms_opted_in=sms,
                ),
                transactions=[self._to_tx_out(t, customer_name=customer.name) for t in txs],
            )
        finally:
            session.close()

    def update_customer(
        self, ctx: ShopContext, customer_id: int, payload: R3CustomerUpdate
    ) -> R3CustomerOut:
        session = self.session_factory()
        try:
            customer = self._get_scoped_customer(session, shop_id=ctx.shop_id, customer_id=customer_id)
            if payload.name is not None:
                clean_name = " ".join(payload.name.strip().split())
                if not clean_name:
                    raise R3BusinessError("Customer name cannot be empty.", status_code=400)
                customer.name = clean_name
                customer.normalized_name = normalize_name(clean_name)
            if payload.phone is not None:
                customer.phone = _normalize_optional_phone(payload.phone)
            if payload.address is not None:
                customer.address = payload.address.strip()
            if payload.preferred_language is not None:
                customer.preferred_language = payload.preferred_language
            customer.updated_at = utc_now()

            self._log_audit(
                session,
                shop_id=ctx.shop_id,
                actor_user_id=ctx.user_id,
                action="CUSTOMER_UPDATED",
                entity_type="customer",
                entity_id=str(customer.id),
            )
            session.commit()

            balances = self._compute_shop_balances(
                session, shop_id=ctx.shop_id, customer_ids=[customer.id]
            )
            consents = self._get_consents_map(
                session, shop_id=ctx.shop_id, customer_ids=[customer.id]
            )
            wa, sms = consents.get(customer.id, (False, False))
            return self._to_customer_out(
                customer,
                balance_paise=balances.get(customer.id, 0),
                whatsapp_opted_in=wa,
                sms_opted_in=sms,
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def cancel_transaction(
        self, ctx: ShopContext, payload: R3TransactionCancelRequest
    ) -> R3TransactionCancelOut:
        try:
            verify_confirmation_token_for_cancel(
                secret=self.auth_config.auth_secret,
                token=payload.confirmation_token,
                expected_user_id=ctx.user_id,
                expected_session_id=ctx.session_id,
                expected_shop_id=ctx.shop_id,
                expected_shop_context_version=ctx.shop_context_version,
                expected_client_tx_id=payload.client_tx_id,
            )
        except ConfirmationTokenError as exc:
            raise R3BusinessError(str(exc), status_code=400) from exc

        token_digest = hashlib.sha256(payload.confirmation_token.encode("utf-8")).hexdigest()
        session = self.session_factory()
        try:
            existing_tx = session.scalar(
                select(LedgerTransaction).where(
                    LedgerTransaction.shop_id == ctx.shop_id,
                    LedgerTransaction.client_tx_id == payload.client_tx_id,
                )
            )
            if existing_tx is not None:
                raise R3BusinessError(
                    "Transaction has already been committed and cannot be cancelled.",
                    status_code=409,
                )
            already = session.scalar(
                select(AuditEvent).where(
                    AuditEvent.shop_id == ctx.shop_id,
                    AuditEvent.action == "CONFIRMATION_CANCELLED",
                    AuditEvent.entity_type == "confirmation_token",
                    AuditEvent.entity_id == token_digest,
                )
            )
            if already is None:
                self._log_audit(
                    session,
                    shop_id=ctx.shop_id,
                    actor_user_id=ctx.user_id,
                    action="CONFIRMATION_CANCELLED",
                    entity_type="confirmation_token",
                    entity_id=token_digest,
                    metadata={"client_tx_id": payload.client_tx_id},
                )
                session.commit()
            return R3TransactionCancelOut(
                cancelled=True,
                client_tx_id=payload.client_tx_id,
                message="Pending transaction confirmation cancelled.",
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def archive_customer(self, ctx: ShopContext, customer_id: int) -> R3CustomerOut:
        session = self.session_factory()
        try:
            customer = self._get_scoped_customer(session, shop_id=ctx.shop_id, customer_id=customer_id)
            customer.is_archived = True
            customer.updated_at = utc_now()
            self._log_audit(
                session,
                shop_id=ctx.shop_id,
                actor_user_id=ctx.user_id,
                action="CUSTOMER_ARCHIVED",
                entity_type="customer",
                entity_id=str(customer.id),
            )
            session.commit()
            balances = self._compute_shop_balances(
                session, shop_id=ctx.shop_id, customer_ids=[customer.id]
            )
            consents = self._get_consents_map(
                session, shop_id=ctx.shop_id, customer_ids=[customer.id]
            )
            wa, sms = consents.get(customer.id, (False, False))
            return self._to_customer_out(
                customer,
                balance_paise=balances.get(customer.id, 0),
                whatsapp_opted_in=wa,
                sms_opted_in=sms,
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def cancel_transaction(
        self, ctx: ShopContext, payload: R3TransactionCancelRequest
    ) -> R3TransactionCancelOut:
        try:
            verify_confirmation_token_for_cancel(
                secret=self.auth_config.auth_secret,
                token=payload.confirmation_token,
                expected_user_id=ctx.user_id,
                expected_session_id=ctx.session_id,
                expected_shop_id=ctx.shop_id,
                expected_shop_context_version=ctx.shop_context_version,
                expected_client_tx_id=payload.client_tx_id,
            )
        except ConfirmationTokenError as exc:
            raise R3BusinessError(str(exc), status_code=400) from exc

        token_digest = hashlib.sha256(payload.confirmation_token.encode("utf-8")).hexdigest()
        session = self.session_factory()
        try:
            existing_tx = session.scalar(
                select(LedgerTransaction).where(
                    LedgerTransaction.shop_id == ctx.shop_id,
                    LedgerTransaction.client_tx_id == payload.client_tx_id,
                )
            )
            if existing_tx is not None:
                raise R3BusinessError(
                    "Transaction has already been committed and cannot be cancelled.",
                    status_code=409,
                )
            already = session.scalar(
                select(AuditEvent).where(
                    AuditEvent.shop_id == ctx.shop_id,
                    AuditEvent.action == "CONFIRMATION_CANCELLED",
                    AuditEvent.entity_type == "confirmation_token",
                    AuditEvent.entity_id == token_digest,
                )
            )
            if already is None:
                self._log_audit(
                    session,
                    shop_id=ctx.shop_id,
                    actor_user_id=ctx.user_id,
                    action="CONFIRMATION_CANCELLED",
                    entity_type="confirmation_token",
                    entity_id=token_digest,
                    metadata={"client_tx_id": payload.client_tx_id},
                )
                session.commit()
            return R3TransactionCancelOut(
                cancelled=True,
                client_tx_id=payload.client_tx_id,
                message="Pending transaction confirmation cancelled.",
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def update_consents(
        self, ctx: ShopContext, customer_id: int, payload: R3ConsentUpdate
    ) -> R3CustomerOut:
        now = utc_now()
        session = self.session_factory()
        try:
            customer = self._get_scoped_customer(session, shop_id=ctx.shop_id, customer_id=customer_id)
            existing = {
                c.channel: c
                for c in session.scalars(
                    select(CustomerConsent).where(
                        CustomerConsent.shop_id == ctx.shop_id,
                        CustomerConsent.customer_id == customer.id,
                    )
                ).all()
            }
            updates = {}
            if payload.whatsapp_opted_in is not None:
                updates["WHATSAPP"] = bool(payload.whatsapp_opted_in)
            if payload.sms_opted_in is not None:
                updates["SMS"] = bool(payload.sms_opted_in)

            for channel, opted in updates.items():
                row = existing.get(channel)
                if row is None:
                    row = CustomerConsent(
                        shop_id=ctx.shop_id,
                        customer_id=customer.id,
                        channel=channel,
                        is_consented=opted,
                        updated_at=now,
                    )
                    session.add(row)
                else:
                    row.is_consented = opted
                    row.updated_at = now

            if updates:
                self._log_audit(
                    session,
                    shop_id=ctx.shop_id,
                    actor_user_id=ctx.user_id,
                    action="CONSENT_UPDATED",
                    entity_type="customer",
                    entity_id=str(customer.id),
                    metadata=updates,
                )
            session.commit()

            balances = self._compute_shop_balances(
                session, shop_id=ctx.shop_id, customer_ids=[customer.id]
            )
            consents = self._get_consents_map(
                session, shop_id=ctx.shop_id, customer_ids=[customer.id]
            )
            wa, sms = consents.get(customer.id, (False, False))
            return self._to_customer_out(
                customer,
                balance_paise=balances.get(customer.id, 0),
                whatsapp_opted_in=wa,
                sms_opted_in=sms,
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def cancel_transaction(
        self, ctx: ShopContext, payload: R3TransactionCancelRequest
    ) -> R3TransactionCancelOut:
        try:
            verify_confirmation_token_for_cancel(
                secret=self.auth_config.auth_secret,
                token=payload.confirmation_token,
                expected_user_id=ctx.user_id,
                expected_session_id=ctx.session_id,
                expected_shop_id=ctx.shop_id,
                expected_shop_context_version=ctx.shop_context_version,
                expected_client_tx_id=payload.client_tx_id,
            )
        except ConfirmationTokenError as exc:
            raise R3BusinessError(str(exc), status_code=400) from exc

        token_digest = hashlib.sha256(payload.confirmation_token.encode("utf-8")).hexdigest()
        session = self.session_factory()
        try:
            existing_tx = session.scalar(
                select(LedgerTransaction).where(
                    LedgerTransaction.shop_id == ctx.shop_id,
                    LedgerTransaction.client_tx_id == payload.client_tx_id,
                )
            )
            if existing_tx is not None:
                raise R3BusinessError(
                    "Transaction has already been committed and cannot be cancelled.",
                    status_code=409,
                )
            already = session.scalar(
                select(AuditEvent).where(
                    AuditEvent.shop_id == ctx.shop_id,
                    AuditEvent.action == "CONFIRMATION_CANCELLED",
                    AuditEvent.entity_type == "confirmation_token",
                    AuditEvent.entity_id == token_digest,
                )
            )
            if already is None:
                self._log_audit(
                    session,
                    shop_id=ctx.shop_id,
                    actor_user_id=ctx.user_id,
                    action="CONFIRMATION_CANCELLED",
                    entity_type="confirmation_token",
                    entity_id=token_digest,
                    metadata={"client_tx_id": payload.client_tx_id},
                )
                session.commit()
            return R3TransactionCancelOut(
                cancelled=True,
                client_tx_id=payload.client_tx_id,
                message="Pending transaction confirmation cancelled.",
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def list_transactions(
        self,
        ctx: ShopContext,
        *,
        limit: int = 50,
        customer_id: Optional[int] = None,
    ) -> list[R3TransactionOut]:
        session = self.session_factory()
        try:
            stmt = select(LedgerTransaction).where(LedgerTransaction.shop_id == ctx.shop_id)
            if customer_id is not None:
                self._get_scoped_customer(session, shop_id=ctx.shop_id, customer_id=customer_id)
                stmt = stmt.where(LedgerTransaction.customer_id == customer_id)
            txs = session.scalars(
                stmt.order_by(desc(LedgerTransaction.created_at), desc(LedgerTransaction.id)).limit(limit)
            ).all()
            names = {
                c.id: c.name
                for c in session.scalars(
                    select(Customer).where(Customer.shop_id == ctx.shop_id)
                ).all()
            }
            return [
                self._to_tx_out(t, customer_name=names.get(t.customer_id, "Customer"))
                for t in txs
            ]
        finally:
            session.close()

    def preview_transaction(
        self, ctx: ShopContext, payload: R3TransactionPreviewRequest
    ) -> R3TransactionPreviewOut:
        if payload.amount_paise is not None:
            amount_paise = int(payload.amount_paise)
        elif payload.amount_rupees is not None:
            amount_paise = rupees_to_paise(payload.amount_rupees)
        else:
            raise R3BusinessError("Amount is required.", status_code=400)
        if amount_paise <= 0:
            raise R3BusinessError("Amount must be greater than zero.", status_code=400)

        client_tx_id = (payload.client_tx_id or "").strip() or f"tx-{uuid.uuid4().hex[:16]}"
        session = self.session_factory()
        try:
            customer = self._get_scoped_customer(
                session, shop_id=ctx.shop_id, customer_id=payload.customer_id
            )
            if customer.is_archived:
                raise R3BusinessError("Cannot record transaction for an archived customer.", status_code=400)

            balances = self._compute_shop_balances(
                session, shop_id=ctx.shop_id, customer_ids=[customer.id]
            )
            current_bal = balances.get(customer.id, 0)
            if payload.tx_type == "PAYMENT" and amount_paise > current_bal:
                raise R3BusinessError(
                    f"Repayment {format_inr(amount_paise)} exceeds outstanding balance {format_inr(current_bal)}.",
                    status_code=400,
                )

            projected = current_bal + amount_paise if payload.tx_type == "CREDIT" else current_bal - amount_paise
            token = sign_confirmation_token(
                secret=self.auth_config.auth_secret,
                user_id=ctx.user_id,
                session_id=ctx.session_id,
                shop_id=ctx.shop_id,
                shop_context_version=ctx.shop_context_version,
                customer_id=customer.id,
                tx_type=payload.tx_type,
                amount_paise=amount_paise,
                client_tx_id=client_tx_id,
                expected_balance_paise=current_bal,
                ttl_seconds=self.confirmation_ttl_seconds,
            )
            return R3TransactionPreviewOut(
                shop_id=ctx.shop_id,
                customer_id=customer.id,
                customer_name=customer.name,
                tx_type=payload.tx_type,
                amount_paise=amount_paise,
                amount_display=format_inr(amount_paise),
                current_balance_paise=current_bal,
                projected_balance_paise=projected,
                projected_balance_display=format_inr(projected),
                client_tx_id=client_tx_id,
                confirmation_token=token,
                expires_in_seconds=self.confirmation_ttl_seconds,
            )
        finally:
            session.close()

    def commit_transaction(
        self, ctx: ShopContext, payload: R3TransactionCommitRequest
    ) -> R3TransactionOut:
        try:
            token_data = verify_confirmation_token(
                secret=self.auth_config.auth_secret,
                token=payload.confirmation_token,
                expected_user_id=ctx.user_id,
                expected_session_id=ctx.session_id,
                expected_shop_id=ctx.shop_id,
                expected_shop_context_version=ctx.shop_context_version,
                expected_customer_id=payload.customer_id,
                expected_tx_type=payload.tx_type,
                expected_amount_paise=payload.amount_paise,
                expected_client_tx_id=payload.client_tx_id,
            )
        except ConfirmationTokenError as exc:
            raise R3BusinessError(str(exc), status_code=400) from exc

        session = self.session_factory()
        try:
            dialect_name = session.get_bind().dialect.name
            if dialect_name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")

            # Revalidate live session, user, shop, and membership state inside transaction lock
            auth_sess = session.get(AuthSession, ctx.session_id)
            if (
                auth_sess is None
                or auth_sess.user_id != ctx.user_id
                or auth_sess.revoked_at is not None
                or auth_sess.active_shop_id != ctx.shop_id
                or (auth_sess.shop_context_version or 1) != ctx.shop_context_version
            ):
                raise R3BusinessError(
                    "Confirmation is no longer valid for the current shop or session.",
                    status_code=409,
                )

            live_user = session.get(User, ctx.user_id)
            live_shop = session.get(Shop, ctx.shop_id)
            live_membership = session.scalar(
                select(ShopMembership).where(
                    ShopMembership.user_id == ctx.user_id,
                    ShopMembership.shop_id == ctx.shop_id,
                    ShopMembership.status == "ACTIVE",
                )
            )
            if (
                live_user is None
                or live_user.status != "ACTIVE"
                or not live_user.is_verified
                or live_shop is None
                or live_shop.status != "ACTIVE"
                or live_membership is None
            ):
                raise R3BusinessError(
                    "User, shop, or membership is no longer active.",
                    status_code=403,
                )

            token_digest = hashlib.sha256(payload.confirmation_token.encode("utf-8")).hexdigest()
            cancelled = session.scalar(
                select(AuditEvent).where(
                    AuditEvent.shop_id == ctx.shop_id,
                    AuditEvent.action == "CONFIRMATION_CANCELLED",
                    AuditEvent.entity_type == "confirmation_token",
                    AuditEvent.entity_id == token_digest,
                )
            )
            if cancelled is not None:
                raise R3BusinessError(
                    "This transaction confirmation was cancelled. Please preview again.",
                    status_code=409,
                )

            existing = session.scalar(
                select(LedgerTransaction).where(
                    LedgerTransaction.shop_id == ctx.shop_id,
                    LedgerTransaction.client_tx_id == payload.client_tx_id,
                )
            )
            if existing is not None:
                if (
                    existing.customer_id == payload.customer_id
                    and existing.tx_type == payload.tx_type
                    and int(existing.amount_paise) == payload.amount_paise
                ):
                    cust = self._get_scoped_customer(
                        session, shop_id=ctx.shop_id, customer_id=existing.customer_id
                    )
                    session.rollback()
                    return self._to_tx_out(
                        existing, customer_name=cust.name, duplicate_prevented=True
                    )
                raise R3BusinessError(
                    "Idempotency key conflict: client_tx_id already used for a different transaction.",
                    status_code=409,
                )

            stmt = select(Customer).where(
                Customer.id == payload.customer_id,
                Customer.shop_id == ctx.shop_id,
            )
            if dialect_name == "postgresql":
                stmt = stmt.with_for_update()
            customer = session.scalar(stmt)
            if customer is None:
                raise R3BusinessError("Customer not found.", status_code=404)
            if customer.is_archived:
                raise R3BusinessError("Cannot record transaction for an archived customer.", status_code=400)

            balances = self._compute_shop_balances(
                session, shop_id=ctx.shop_id, customer_ids=[customer.id]
            )
            current_bal = balances.get(customer.id, 0)
            if current_bal != token_data.expected_balance_paise:
                raise R3BusinessError(
                    "Customer balance changed since preview. Please preview again.",
                    status_code=409,
                )

            if payload.tx_type == "PAYMENT" and payload.amount_paise > current_bal:
                raise R3BusinessError(
                    f"Repayment {format_inr(payload.amount_paise)} exceeds outstanding balance {format_inr(current_bal)}.",
                    status_code=400,
                )

            tx = LedgerTransaction(
                shop_id=ctx.shop_id,
                customer_id=customer.id,
                created_by_user_id=ctx.user_id,
                tx_type=payload.tx_type,
                amount_paise=payload.amount_paise,
                note=payload.note.strip(),
                source=payload.source.strip().lower()
                if payload.source.strip().lower() in {"voice", "manual"}
                else "manual",
                raw_transcript=payload.raw_transcript.strip(),
                client_tx_id=payload.client_tx_id,
                created_at=utc_now(),
            )
            session.add(tx)
            session.flush()

            self._log_audit(
                session,
                shop_id=ctx.shop_id,
                actor_user_id=ctx.user_id,
                action="TRANSACTION_CREATED",
                entity_type="transaction",
                entity_id=str(tx.id),
                metadata={
                    "customer_id": customer.id,
                    "tx_type": tx.tx_type,
                    "amount_paise": int(tx.amount_paise),
                },
            )
            session.commit()
            return self._to_tx_out(tx, customer_name=customer.name, duplicate_prevented=False)
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def cancel_transaction(
        self, ctx: ShopContext, payload: R3TransactionCancelRequest
    ) -> R3TransactionCancelOut:
        try:
            verify_confirmation_token_for_cancel(
                secret=self.auth_config.auth_secret,
                token=payload.confirmation_token,
                expected_user_id=ctx.user_id,
                expected_session_id=ctx.session_id,
                expected_shop_id=ctx.shop_id,
                expected_shop_context_version=ctx.shop_context_version,
                expected_client_tx_id=payload.client_tx_id,
            )
        except ConfirmationTokenError as exc:
            raise R3BusinessError(str(exc), status_code=400) from exc

        token_digest = hashlib.sha256(payload.confirmation_token.encode("utf-8")).hexdigest()
        session = self.session_factory()
        try:
            existing_tx = session.scalar(
                select(LedgerTransaction).where(
                    LedgerTransaction.shop_id == ctx.shop_id,
                    LedgerTransaction.client_tx_id == payload.client_tx_id,
                )
            )
            if existing_tx is not None:
                raise R3BusinessError(
                    "Transaction has already been committed and cannot be cancelled.",
                    status_code=409,
                )
            already = session.scalar(
                select(AuditEvent).where(
                    AuditEvent.shop_id == ctx.shop_id,
                    AuditEvent.action == "CONFIRMATION_CANCELLED",
                    AuditEvent.entity_type == "confirmation_token",
                    AuditEvent.entity_id == token_digest,
                )
            )
            if already is None:
                self._log_audit(
                    session,
                    shop_id=ctx.shop_id,
                    actor_user_id=ctx.user_id,
                    action="CONFIRMATION_CANCELLED",
                    entity_type="confirmation_token",
                    entity_id=token_digest,
                    metadata={"client_tx_id": payload.client_tx_id},
                )
                session.commit()
            return R3TransactionCancelOut(
                cancelled=True,
                client_tx_id=payload.client_tx_id,
                message="Pending transaction confirmation cancelled.",
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def parse_voice(self, ctx: ShopContext, payload: R3VoiceParseRequest) -> R3VoiceParseOut:
        summary = self.get_dashboard_summary(ctx)
        session = self.session_factory()
        try:
            customers = session.scalars(
                select(Customer).where(
                    Customer.shop_id == ctx.shop_id,
                    Customer.is_archived.is_(False),
                )
            ).all()
            cids = [c.id for c in customers]
            balances = self._compute_shop_balances(session, shop_id=ctx.shop_id, customer_ids=cids)
            rows = [
                {
                    "id": c.id,
                    "name": c.name,
                    "normalized_name": c.normalized_name,
                    "phone": c.phone,
                    "preferred_language": c.preferred_language,
                    "balance_paise": balances.get(c.id, 0),
                }
                for c in customers
            ]

            legacy_summary = LegacyDashboardSummary(
                shop_name=summary.shop_name,
                total_customers=summary.customers_count,
                customers_with_dues=summary.customers_with_dues_count,
                today_transactions_count=summary.transactions_today_count,
                today_credit_paise=summary.total_credit_today_paise,
                today_credit_display=summary.total_credit_today_display,
                today_payments_paise=summary.total_payments_today_paise,
                today_payments_display=summary.total_payments_today_display,
                total_receivable_paise=summary.total_outstanding_paise,
                total_receivable_display=summary.total_outstanding_display,
                total_advance_paise=0,
                total_advance_display=format_inr(0),
                total_credit_issued_paise=summary.total_outstanding_paise,
                total_credit_issued_display=summary.total_outstanding_display,
                total_payments_collected_paise=summary.total_payments_today_paise,
                total_payments_collected_display=summary.total_payments_today_display,
                recent_transactions=[],
                top_debtors=[],
            )

            resp = parse_voice_transcript(
                transcript=payload.transcript,
                language=payload.language,
                customer_rows=rows,
                dashboard_summary=legacy_summary,
            )

            confirmation_token: Optional[str] = None
            client_tx_id: Optional[str] = None
            current_bal: Optional[int] = None
            projected_bal: Optional[int] = None
            can_commit = bool(resp.can_commit)
            assistant_reply = resp.tts_prompt
            spoken_reply = resp.tts_prompt
            confirmation_prompt: Optional[str] = resp.tts_prompt if resp.requires_confirmation else None
            history_txs: list[R3TransactionOut] = []

            matched_id = resp.parsed.matched_customer_id
            if matched_id is not None:
                current_bal = balances.get(matched_id, 0)

            if (
                can_commit
                and matched_id is not None
                and resp.intent in (VoiceIntent.CREDIT, VoiceIntent.PAYMENT)
                and resp.parsed.amount_paise is not None
                and resp.parsed.amount_paise > 0
            ):
                amount_paise = int(resp.parsed.amount_paise)
                tx_kind = "CREDIT" if resp.intent == VoiceIntent.CREDIT else "PAYMENT"
                bal = current_bal or 0
                if tx_kind == "PAYMENT" and amount_paise > bal:
                    can_commit = False
                    confirmation_prompt = None
                    matched_name = resp.parsed.customer_name or "Customer"
                    assistant_reply = (
                        f"Repayment {format_inr(amount_paise)} exceeds {matched_name}'s "
                        f"outstanding balance of {format_inr(bal)}."
                    )
                    spoken_reply = assistant_reply
                else:
                    projected_bal = bal + amount_paise if tx_kind == "CREDIT" else bal - amount_paise
                    client_tx_id = f"voice-{uuid.uuid4().hex[:16]}"
                    confirmation_token = sign_confirmation_token(
                        secret=self.auth_config.auth_secret,
                        user_id=ctx.user_id,
                        session_id=ctx.session_id,
                        shop_id=ctx.shop_id,
                        shop_context_version=ctx.shop_context_version,
                        customer_id=matched_id,
                        tx_type=tx_kind,
                        amount_paise=amount_paise,
                        client_tx_id=client_tx_id,
                        expected_balance_paise=bal,
                        ttl_seconds=self.confirmation_ttl_seconds,
                    )

            if resp.intent == VoiceIntent.TRANSACTION_HISTORY and matched_id is not None:
                txs = session.scalars(
                    select(LedgerTransaction)
                    .where(
                        LedgerTransaction.shop_id == ctx.shop_id,
                        LedgerTransaction.customer_id == matched_id,
                    )
                    .order_by(desc(LedgerTransaction.created_at), desc(LedgerTransaction.id))
                    .limit(5)
                ).all()
                matched_name = resp.parsed.customer_name or "Customer"
                history_txs = [self._to_tx_out(t, customer_name=matched_name) for t in txs]

            return R3VoiceParseOut(
                shop_id=ctx.shop_id,
                shop_context_version=ctx.shop_context_version,
                intent=resp.intent.value,
                confidence=resp.confidence,
                language_detected=resp.parsed.language_detected,
                transcript=resp.raw_transcript,
                parsed=resp.parsed.model_dump(mode="json"),
                assistant_reply=assistant_reply,
                spoken_reply=spoken_reply,
                can_commit=can_commit,
                confirmation_prompt=confirmation_prompt,
                confirmation_token=confirmation_token,
                client_tx_id=client_tx_id,
                current_balance_paise=current_bal,
                projected_balance_paise=projected_bal,
                history_transactions=history_txs,
            )
        finally:
            session.close()

    def get_reminder_previews(self, ctx: ShopContext) -> list[R3ReminderPreviewItemOut]:
        session = self.session_factory()
        try:
            customers = session.scalars(
                select(Customer).where(
                    Customer.shop_id == ctx.shop_id,
                    Customer.is_archived.is_(False),
                )
            ).all()
            cids = [c.id for c in customers]
            balances = self._compute_shop_balances(session, shop_id=ctx.shop_id, customer_ids=cids)
            consents = self._get_consents_map(session, shop_id=ctx.shop_id, customer_ids=cids)
            previews: list[R3ReminderPreviewItemOut] = []
            for c in customers:
                bal = balances.get(c.id, 0)
                if bal <= 0:
                    continue
                wa, sms = consents.get(c.id, (False, False))
                bal_disp = format_inr(bal)
                msg = ReminderService.render_message(
                    customer_name=c.name,
                    balance_display=bal_disp,
                    language=c.preferred_language,
                    shop_name=ctx.shop_name,
                )
                previews.append(
                    R3ReminderPreviewItemOut(
                        customer_id=c.id,
                        customer_name=c.name,
                        phone=c.phone,
                        preferred_language=c.preferred_language,
                        balance_paise=bal,
                        balance_display=bal_disp,
                        whatsapp_opted_in=wa,
                        sms_opted_in=sms,
                        eligible_whatsapp=bool(wa and c.phone),
                        eligible_sms=bool(sms and c.phone),
                        message_text=msg,
                    )
                )
            previews.sort(key=lambda p: (-p.balance_paise, p.customer_name.lower()))
            return previews
        finally:
            session.close()

    def dispatch_reminders(
        self, ctx: ShopContext, payload: R3ReminderDispatchRequest
    ) -> R3ReminderDispatchOut:
        billing_period = (payload.billing_period or "").strip() or _current_billing_period(ctx.timezone)
        now = utc_now()
        session = self.session_factory()
        try:
            if payload.customer_ids is not None:
                target_customers: list[Customer] = []
                for cid in payload.customer_ids:
                    cust = self._get_scoped_customer(session, shop_id=ctx.shop_id, customer_id=cid)
                    if cust.is_archived:
                        raise R3BusinessError("Archived customer cannot receive reminders.", status_code=400)
                    target_customers.append(cust)
            else:
                target_customers = list(
                    session.scalars(
                        select(Customer).where(
                            Customer.shop_id == ctx.shop_id,
                            Customer.is_archived.is_(False),
                        )
                    ).all()
                )

            cids = [c.id for c in target_customers]
            balances = self._compute_shop_balances(session, shop_id=ctx.shop_id, customer_ids=cids)
            consents = self._get_consents_map(session, shop_id=ctx.shop_id, customer_ids=cids)

            job = session.scalar(
                select(ReminderJob).where(
                    ReminderJob.shop_id == ctx.shop_id,
                    ReminderJob.billing_period == billing_period,
                )
            )
            if job is None:
                job = ReminderJob(
                    shop_id=ctx.shop_id,
                    billing_period=billing_period,
                    scheduled_at=now,
                    status="COMPLETED",
                    created_at=now,
                    completed_at=now,
                )
                session.add(job)
                session.flush()
            else:
                job.status = "COMPLETED"
                job.completed_at = now

            sent_count = 0
            skipped_count = 0
            items: list[dict] = []

            for c in target_customers:
                bal = balances.get(c.id, 0)
                if bal <= 0:
                    continue
                wa, sms = consents.get(c.id, (False, False))
                has_consent = wa if payload.channel == "WHATSAPP" else sms
                bal_disp = format_inr(bal)
                msg = ReminderService.render_message(
                    customer_name=c.name,
                    balance_display=bal_disp,
                    language=c.preferred_language,
                    shop_name=ctx.shop_name,
                )
                if not has_consent or not c.phone:
                    skipped_count += 1
                    status_str = "SKIPPED"
                else:
                    sent_count += 1
                    status_str = "SIMULATED"

                log_row = ReminderDeliveryLog(
                    job_id=job.id,
                    shop_id=ctx.shop_id,
                    customer_id=c.id,
                    billing_period=billing_period,
                    channel=payload.channel,
                    status=status_str,
                    is_simulated=True,
                    message_text=msg,
                    created_at=now,
                )
                session.add(log_row)
                items.append(
                    {
                        "customer_id": c.id,
                        "customer_name": c.name,
                        "balance_display": bal_disp,
                        "channel": payload.channel,
                        "status": status_str,
                        "message_text": msg,
                    }
                )

            self._log_audit(
                session,
                shop_id=ctx.shop_id,
                actor_user_id=ctx.user_id,
                action="REMINDER_DISPATCH_SIMULATED",
                entity_type="reminder_job",
                entity_id=str(job.id),
                metadata={
                    "billing_period": billing_period,
                    "channel": payload.channel,
                    "sent_count": sent_count,
                    "skipped_count": skipped_count,
                },
            )
            session.commit()

            return R3ReminderDispatchOut(
                job_id=job.id,
                shop_id=ctx.shop_id,
                billing_period=billing_period,
                channel=payload.channel,
                total_targeted=sent_count + skipped_count,
                sent_count=sent_count,
                skipped_count=skipped_count,
                is_simulated=True,
                simulation_notice=SIMULATION_NOTICE,
                items=items,
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def cancel_transaction(
        self, ctx: ShopContext, payload: R3TransactionCancelRequest
    ) -> R3TransactionCancelOut:
        try:
            verify_confirmation_token_for_cancel(
                secret=self.auth_config.auth_secret,
                token=payload.confirmation_token,
                expected_user_id=ctx.user_id,
                expected_session_id=ctx.session_id,
                expected_shop_id=ctx.shop_id,
                expected_shop_context_version=ctx.shop_context_version,
                expected_client_tx_id=payload.client_tx_id,
            )
        except ConfirmationTokenError as exc:
            raise R3BusinessError(str(exc), status_code=400) from exc

        token_digest = hashlib.sha256(payload.confirmation_token.encode("utf-8")).hexdigest()
        session = self.session_factory()
        try:
            existing_tx = session.scalar(
                select(LedgerTransaction).where(
                    LedgerTransaction.shop_id == ctx.shop_id,
                    LedgerTransaction.client_tx_id == payload.client_tx_id,
                )
            )
            if existing_tx is not None:
                raise R3BusinessError(
                    "Transaction has already been committed and cannot be cancelled.",
                    status_code=409,
                )
            already = session.scalar(
                select(AuditEvent).where(
                    AuditEvent.shop_id == ctx.shop_id,
                    AuditEvent.action == "CONFIRMATION_CANCELLED",
                    AuditEvent.entity_type == "confirmation_token",
                    AuditEvent.entity_id == token_digest,
                )
            )
            if already is None:
                self._log_audit(
                    session,
                    shop_id=ctx.shop_id,
                    actor_user_id=ctx.user_id,
                    action="CONFIRMATION_CANCELLED",
                    entity_type="confirmation_token",
                    entity_id=token_digest,
                    metadata={"client_tx_id": payload.client_tx_id},
                )
                session.commit()
            return R3TransactionCancelOut(
                cancelled=True,
                client_tx_id=payload.client_tx_id,
                message="Pending transaction confirmation cancelled.",
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def list_reminder_logs(self, ctx: ShopContext, *, limit: int = 50) -> list[R3ReminderLogOut]:
        session = self.session_factory()
        try:
            logs = session.scalars(
                select(ReminderDeliveryLog)
                .where(ReminderDeliveryLog.shop_id == ctx.shop_id)
                .order_by(desc(ReminderDeliveryLog.created_at), desc(ReminderDeliveryLog.id))
                .limit(limit)
            ).all()
            names = {
                c.id: c.name
                for c in session.scalars(
                    select(Customer).where(Customer.shop_id == ctx.shop_id)
                ).all()
            }
            return [
                R3ReminderLogOut(
                    id=row.id,
                    job_id=row.job_id,
                    shop_id=row.shop_id,
                    customer_id=row.customer_id,
                    customer_name=names.get(row.customer_id, "Customer"),
                    billing_period=row.billing_period,
                    channel=row.channel,
                    status=row.status,
                    is_simulated=bool(row.is_simulated),
                    message_text=row.message_text,
                    created_at=_ensure_utc(row.created_at).isoformat(),
                )
                for row in logs
            ]
        finally:
            session.close()

    def get_settings(self, ctx: ShopContext) -> R3ShopSettingsOut:
        return R3ShopSettingsOut(
            shop_id=ctx.shop_id,
            name=ctx.shop_name,
            location=ctx.shop_location,
            default_language=ctx.default_language,
            timezone=ctx.timezone,
            status="ACTIVE",
            role=ctx.role,
        )

    def update_settings(
        self, ctx: ShopContext, payload: R3ShopSettingsUpdate
    ) -> R3ShopSettingsOut:
        if ctx.role != "OWNER":
            raise R3BusinessError(
                "Only shop owners can update shop settings.",
                status_code=403,
            )
        session = self.session_factory()
        try:
            shop = session.get(Shop, ctx.shop_id)
            if shop is None or shop.status != "ACTIVE":
                raise R3BusinessError("Active shop not found.", status_code=404)
            if payload.name is not None:
                clean_name = " ".join(payload.name.strip().split())
                if len(clean_name) < 2:
                    raise R3BusinessError("Shop name must be at least 2 characters.", status_code=400)
                shop.name = clean_name
            if payload.location is not None:
                shop.location = payload.location.strip()
            if payload.default_language is not None:
                shop.default_language = payload.default_language
            if payload.timezone is not None:
                try:
                    ZoneInfo(payload.timezone)
                except ZoneInfoNotFoundError as exc:
                    raise R3BusinessError("Invalid timezone identifier.", status_code=400) from exc
                shop.timezone = payload.timezone

            self._log_audit(
                session,
                shop_id=ctx.shop_id,
                actor_user_id=ctx.user_id,
                action="SHOP_SETTINGS_UPDATED",
                entity_type="shop",
                entity_id=str(shop.id),
            )
            session.commit()
            return R3ShopSettingsOut(
                shop_id=shop.id,
                name=shop.name,
                location=shop.location,
                default_language=shop.default_language,
                timezone=shop.timezone,
                status=shop.status,
                role=ctx.role,
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()


    def cancel_transaction(
        self, ctx: ShopContext, payload: R3TransactionCancelRequest
    ) -> R3TransactionCancelOut:
        try:
            verify_confirmation_token_for_cancel(
                secret=self.auth_config.auth_secret,
                token=payload.confirmation_token,
                expected_user_id=ctx.user_id,
                expected_session_id=ctx.session_id,
                expected_shop_id=ctx.shop_id,
                expected_shop_context_version=ctx.shop_context_version,
                expected_client_tx_id=payload.client_tx_id,
            )
        except ConfirmationTokenError as exc:
            raise R3BusinessError(str(exc), status_code=400) from exc

        token_digest = hashlib.sha256(payload.confirmation_token.encode("utf-8")).hexdigest()
        session = self.session_factory()
        try:
            existing_tx = session.scalar(
                select(LedgerTransaction).where(
                    LedgerTransaction.shop_id == ctx.shop_id,
                    LedgerTransaction.client_tx_id == payload.client_tx_id,
                )
            )
            if existing_tx is not None:
                raise R3BusinessError(
                    "Transaction has already been committed and cannot be cancelled.",
                    status_code=409,
                )
            already = session.scalar(
                select(AuditEvent).where(
                    AuditEvent.shop_id == ctx.shop_id,
                    AuditEvent.action == "CONFIRMATION_CANCELLED",
                    AuditEvent.entity_type == "confirmation_token",
                    AuditEvent.entity_id == token_digest,
                )
            )
            if already is None:
                self._log_audit(
                    session,
                    shop_id=ctx.shop_id,
                    actor_user_id=ctx.user_id,
                    action="CONFIRMATION_CANCELLED",
                    entity_type="confirmation_token",
                    entity_id=token_digest,
                    metadata={"client_tx_id": payload.client_tx_id},
                )
                session.commit()
            return R3TransactionCancelOut(
                cancelled=True,
                client_tx_id=payload.client_tx_id,
                message="Pending transaction confirmation cancelled.",
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
