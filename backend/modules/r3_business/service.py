"""Tenant-scoped business services for VoiceKhata Round 3 Phase 4."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from difflib import SequenceMatcher
from types import SimpleNamespace
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import desc, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from backend.auth.config import AuthConfig
from backend.auth.dependencies import ShopContext
from backend.auth.permissions import (
    PERM_CONSENT_UPDATE,
    PERM_CUSTOMER_ARCHIVE,
    PERM_CUSTOMER_CREATE,
    PERM_CUSTOMER_RESTORE,
    PERM_CUSTOMER_UPDATE,
    PERM_CUSTOMER_VIEW,
    PERM_DASHBOARD_VIEW,
    PERM_REMINDER_DISPATCH,
    PERM_REMINDER_VIEW,
    PERM_SETTINGS_UPDATE,
    PERM_SETTINGS_VIEW,
    PERM_TRANSACTION_REVERSE,
    PERM_TRANSACTION_VIEW,
    PERM_TRANSACTION_WRITE,
    PERM_VOICE_USE,
    assert_shop_permission,
    has_shop_permission,
)
from backend.db.models import (
    AuditEvent,
    AuthSession,
    Customer,
    CustomerConsent,
    LedgerTransaction,
    ReminderDeliveryAttempt,
    ReminderDeliveryLog,
    ReminderJob,
    Shop,
    ShopMembership,
    User,
    utc_now,
)
from backend.models import (
    MAX_CUSTOMER_BALANCE_PAISE,
    MAX_TRANSACTION_PAISE,
    VoiceIntent,
    ensure_js_safe_aggregate,
    format_inr,
    normalize_name,
    rupees_to_paise,
)
from backend.reminder_service import SIMULATION_NOTICE, ReminderService
from backend.schemas import CustomerOut as LegacyCustomerOut
from backend.schemas import DashboardSummary as LegacyDashboardSummary
from backend.schemas import TransactionOut as LegacyTransactionOut
from backend.voice_parser import parse_voice_transcript

from .confirmation import (
    ConfirmationTokenError,
    hash_reversal_reason,
    sign_confirmation_token,
    sign_disambiguation_token,
    verify_confirmation_token,
    verify_confirmation_token_for_cancel,
    verify_disambiguation_token,
)
from .conversation_context import (
    ConversationContextError,
    VerifiedConversationContext,
    sign_conversation_context,
    verify_conversation_context,
)
from .query_engine import (
    ParsedFinancialQuery,
    build_clarification_result,
    build_guidance_result,
    classify_financial_query,
    format_query_summary_messages,
    is_explicit_query,
    localize_period_label,
    resolve_contextual_mutation,
    resolve_shop_date_range,
)
from backend.modules.r3_reminders.eligibility import (
    evaluate_customer_channel_eligibility,
    mask_phone_display,
)
from backend.modules.r3_reminders.engine import (
    MAX_REMINDER_ATTEMPTS,
    SIMULATION_NAMESPACE,
    MonthlyReminderEngine,
)
from backend.modules.r3_reminders.scheduler import (
    DEFAULT_CATCHUP_HOURS,
    compute_month_schedule_utc,
    compute_next_scheduled_run,
    parse_reminder_time,
)
from backend.modules.r3_reminders.templates import render_reminder_message
from backend.modules.r3_reminders.manual_sms import ManualSmsError, ManualSmsReminderService

from .speech_responses import build_spoken_response, format_spoken_amount
from .schemas import (
    R3ConsentUpdate,
    R3ConversationContextSummary,
    R3CustomerCreate,
    R3CustomerDetailOut,
    R3CustomerDirectoryOut,
    R3CustomerDirectorySummaryOut,
    R3CustomerFinancialSummaryOut,
    R3CustomerOut,
    R3CustomerUpdate,
    R3DashboardSummaryOut,
    R3DuplicateWarningOut,
    R3QueryCustomerItem,
    R3QueryComparisonSummary,
    R3QueryDateRangeSummary,
    R3ReminderDispatchOut,
    R3ReminderDispatchRequest,
    R3ReminderLogOut,
    R3ReminderMonthlySummaryOut,
    R3ReminderPreviewItemOut,
    R3ReminderSettingsOut,
    R3ReminderSettingsUpdate,
    R3ReversalCommitRequest,
    R3ReversalPreviewOut,
    R3ReversalPreviewRequest,
    R3ShopSettingsOut,
    R3ShopSettingsUpdate,
    R3StructuredQueryResult,
    R3TransactionCancelOut,
    R3TransactionCancelRequest,
    R3TransactionCommitRequest,
    R3TransactionDetailOut,
    R3VoiceCustomerCommitOut,
    R3VoiceCustomerCommitRequest,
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

    def _compute_last_tx_dates(
        self, session: Session, *, shop_id: int, customer_ids: Optional[list[int]] = None
    ) -> dict[int, datetime]:
        stmt = (
            select(LedgerTransaction.customer_id, func.max(LedgerTransaction.created_at))
            .where(LedgerTransaction.shop_id == shop_id)
            .group_by(LedgerTransaction.customer_id)
        )
        if customer_ids is not None:
            if not customer_ids:
                return {}
            stmt = stmt.where(LedgerTransaction.customer_id.in_(customer_ids))
        rows = session.execute(stmt).all()
        return {int(cid): _ensure_utc(dt) for cid, dt in rows if dt is not None}

    def _to_customer_out(
        self,
        customer: Customer,
        *,
        balance_paise: int,
        whatsapp_opted_in: bool,
        sms_opted_in: bool,
        last_tx_at: Optional[datetime] = None,
    ) -> R3CustomerOut:
        clean_phone = customer.phone or ""
        return R3CustomerOut(
            id=customer.id,
            shop_id=customer.shop_id,
            name=customer.name,
            normalized_name=customer.normalized_name,
            phone=clean_phone,
            address=customer.address or "",
            preferred_language=customer.preferred_language or "en-IN",
            balance_paise=balance_paise,
            balance_display=format_inr(balance_paise),
            whatsapp_opted_in=whatsapp_opted_in,
            sms_opted_in=sms_opted_in,
            messaging_eligible=bool(clean_phone) and (whatsapp_opted_in or sms_opted_in),
            is_archived=bool(customer.is_archived),
            last_tx_at=_ensure_utc(last_tx_at).isoformat() if last_tx_at is not None else None,
            created_at=_ensure_utc(customer.created_at).isoformat(),
            updated_at=_ensure_utc(customer.updated_at).isoformat(),
        )

    def _get_reversal_map(
        self, session: Session, *, shop_id: int, customer_id: Optional[int] = None
    ) -> dict[int, int]:
        stmt = select(LedgerTransaction.reverses_tx_id, LedgerTransaction.id).where(
            LedgerTransaction.shop_id == shop_id,
            LedgerTransaction.tx_type == "REVERSAL",
            LedgerTransaction.reverses_tx_id.is_not(None),
        )
        if customer_id is not None:
            stmt = stmt.where(LedgerTransaction.customer_id == customer_id)
        return {int(orig_id): int(rev_id) for orig_id, rev_id in session.execute(stmt).all()}

    def _to_tx_out(
        self,
        tx: LedgerTransaction,
        *,
        customer_name: str,
        created_by_name: str = "",
        running_balance_paise: Optional[int] = None,
        is_reversed: bool = False,
        reversed_by_tx_id: Optional[int] = None,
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
            note=tx.note or "",
            source=tx.source or "MANUAL",
            raw_transcript=tx.raw_transcript or "",
            client_tx_id=tx.client_tx_id,
            reverses_tx_id=tx.reverses_tx_id,
            created_by_user_id=tx.created_by_user_id,
            created_by_name=created_by_name,
            running_balance_paise=running_balance_paise,
            running_balance_display=(
                format_inr(running_balance_paise) if running_balance_paise is not None else ""
            ),
            is_reversed=is_reversed,
            reversed_by_tx_id=reversed_by_tx_id,
            created_at=_ensure_utc(tx.created_at).isoformat(),
            duplicate_prevented=duplicate_prevented,
        )

    def _get_user_names(self, session: Session, user_ids: list[Optional[int]]) -> dict[int, str]:
        clean_ids = sorted({uid for uid in user_ids if uid is not None})
        if not clean_ids:
            return {}
        rows = session.scalars(select(User).where(User.id.in_(clean_ids))).all()
        return {u.id: u.display_name for u in rows}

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
            total_outstanding_paise = sum(balances.values())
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

            actor_names = self._get_user_names(
                session, [tx.created_by_user_id for tx in all_txs[:10]]
            )
            recent_txs = [
                self._to_tx_out(
                    tx,
                    customer_name=all_shop_customers[tx.customer_id].name
                    if tx.customer_id in all_shop_customers
                    else "Customer",
                    created_by_name=actor_names.get(tx.created_by_user_id, "")
                    if tx.created_by_user_id is not None
                    else "",
                )
                for tx in all_txs[:10]
            ]

            try:
                ensure_js_safe_aggregate(total_outstanding_paise, "Total outstanding")
                ensure_js_safe_aggregate(total_credit_today, "Total credit today")
                ensure_js_safe_aggregate(total_payments_today, "Total payments today")
            except ValueError as exc:
                raise R3BusinessError(str(exc), status_code=422) from exc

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

    def _find_duplicate_warnings(
        self,
        session: Session,
        *,
        shop_id: int,
        name: str,
        phone: str,
        exclude_customer_id: Optional[int] = None,
        balances: Optional[dict[int, int]] = None,
    ) -> list[R3DuplicateWarningOut]:
        norm_q = normalize_name(name) if name.strip() else ""
        clean_phone = _normalize_optional_phone(phone) if phone.strip() else ""
        if not norm_q and not clean_phone:
            return []

        customers = session.scalars(
            select(Customer).where(Customer.shop_id == shop_id)
        ).all()
        bal_map = (
            balances
            if balances is not None
            else self._compute_shop_balances(
                session, shop_id=shop_id, customer_ids=[c.id for c in customers]
            )
        )
        warnings: list[R3DuplicateWarningOut] = []
        for c in customers:
            if exclude_customer_id is not None and c.id == exclude_customer_id:
                continue
            reason: Optional[str] = None
            if clean_phone and (c.phone or "") == clean_phone:
                reason = "EXACT_PHONE"
            elif norm_q and c.normalized_name == norm_q:
                reason = "EXACT_NAME"
            elif norm_q and c.normalized_name:
                ratio = SequenceMatcher(None, norm_q, c.normalized_name).ratio()
                if ratio >= 0.82 or (
                    len(norm_q) >= 4
                    and len(c.normalized_name) >= 4
                    and (norm_q in c.normalized_name or c.normalized_name in norm_q)
                ):
                    reason = "SIMILAR_NAME"
            if reason is not None:
                bal = bal_map.get(c.id, 0)
                warnings.append(
                    R3DuplicateWarningOut(
                        customer_id=c.id,
                        name=c.name,
                        phone=c.phone or "",
                        balance_paise=bal,
                        balance_display=format_inr(bal),
                        is_archived=bool(c.is_archived),
                        match_reason=reason,  # type: ignore[arg-type]
                    )
                )
        return warnings

    def check_duplicate_customers(
        self,
        ctx: ShopContext,
        *,
        name: str = "",
        phone: str = "",
        exclude_customer_id: Optional[int] = None,
    ) -> list[R3DuplicateWarningOut]:
        assert_shop_permission(ctx, PERM_CUSTOMER_VIEW)
        session = self.session_factory()
        try:
            return self._find_duplicate_warnings(
                session,
                shop_id=ctx.shop_id,
                name=name,
                phone=phone,
                exclude_customer_id=exclude_customer_id,
            )
        finally:
            session.close()

    def list_customer_directory(
        self,
        ctx: ShopContext,
        *,
        query: Optional[str] = None,
        status_filter: str = "active",
        balance_filter: str = "all",
        sort_by: str = "name_asc",
        page: int = 1,
        page_size: int = 25,
    ) -> R3CustomerDirectoryOut:
        assert_shop_permission(ctx, PERM_CUSTOMER_VIEW)
        safe_page = max(1, page)
        safe_page_size = max(1, min(100, page_size))

        session = self.session_factory()
        try:
            customers = session.scalars(
                select(Customer).where(Customer.shop_id == ctx.shop_id)
            ).all()
            cids = [c.id for c in customers]
            balances = self._compute_shop_balances(session, shop_id=ctx.shop_id, customer_ids=cids)
            consents = self._get_consents_map(session, shop_id=ctx.shop_id, customer_ids=cids)
            last_tx_map = self._compute_last_tx_dates(session, shop_id=ctx.shop_id, customer_ids=cids)

            total_active = 0
            total_archived = 0
            outstanding_count = 0
            settled_count = 0
            active_outstanding_paise = 0
            archived_outstanding_paise = 0

            all_outs: list[R3CustomerOut] = []
            for c in customers:
                bal = balances.get(c.id, 0)
                if c.is_archived:
                    total_archived += 1
                    if bal > 0:
                        archived_outstanding_paise += bal
                else:
                    total_active += 1
                    if bal > 0:
                        outstanding_count += 1
                        active_outstanding_paise += bal
                    else:
                        settled_count += 1

                wa, sms = consents.get(c.id, (False, False))
                all_outs.append(
                    self._to_customer_out(
                        c,
                        balance_paise=bal,
                        whatsapp_opted_in=wa,
                        sms_opted_in=sms,
                        last_tx_at=last_tx_map.get(c.id),
                    )
                )

            q_raw = (query or "").strip()
            q_casefold = q_raw.casefold()
            q_norm = normalize_name(q_raw) if q_raw else ""
            q_digits = re.sub(r"\D", "", q_raw)

            filtered: list[R3CustomerOut] = []
            for item in all_outs:
                if status_filter == "active" and item.is_archived:
                    continue
                if status_filter == "archived" and not item.is_archived:
                    continue
                if balance_filter == "outstanding" and item.balance_paise <= 0:
                    continue
                if balance_filter == "settled" and item.balance_paise != 0:
                    continue
                if q_raw:
                    phone_digits = re.sub(r"\D", "", item.phone or "")
                    name_match = q_casefold in item.name.casefold() or (
                        bool(q_norm) and q_norm in item.normalized_name
                    )
                    phone_match = bool(q_digits) and q_digits in phone_digits
                    if not (name_match or phone_match):
                        continue
                filtered.append(item)

            if sort_by == "balance_desc":
                filtered.sort(key=lambda x: (-x.balance_paise, x.name.casefold(), x.id))
            elif sort_by == "latest_activity":
                filtered.sort(
                    key=lambda x: (x.last_tx_at or x.created_at, x.id),
                    reverse=True,
                )
            elif sort_by == "newest":
                filtered.sort(key=lambda x: (x.created_at, x.id), reverse=True)
            else:
                filtered.sort(key=lambda x: (x.name.casefold(), x.id))

            total_count = len(filtered)
            total_pages = max(1, (total_count + safe_page_size - 1) // safe_page_size)
            clamped_page = min(safe_page, total_pages)
            start = (clamped_page - 1) * safe_page_size
            paged = filtered[start : start + safe_page_size]

            total_outstanding = active_outstanding_paise + archived_outstanding_paise
            try:
                ensure_js_safe_aggregate(total_outstanding, "Total outstanding")
                ensure_js_safe_aggregate(archived_outstanding_paise, "Archived outstanding")
            except ValueError as exc:
                raise R3BusinessError(str(exc), status_code=422) from exc
            return R3CustomerDirectoryOut(
                items=paged,
                total_count=total_count,
                page=clamped_page,
                page_size=safe_page_size,
                total_pages=total_pages,
                summary=R3CustomerDirectorySummaryOut(
                    total_active_customers=total_active,
                    total_archived_customers=total_archived,
                    outstanding_customers_count=outstanding_count,
                    settled_customers_count=settled_count,
                    total_outstanding_paise=total_outstanding,
                    total_outstanding_display=format_inr(total_outstanding),
                    archived_outstanding_paise=archived_outstanding_paise,
                    archived_outstanding_display=format_inr(archived_outstanding_paise),
                ),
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
        assert_shop_permission(ctx, PERM_CUSTOMER_VIEW)
        session = self.session_factory()
        try:
            stmt = select(Customer).where(Customer.shop_id == ctx.shop_id)
            if not include_archived:
                stmt = stmt.where(Customer.is_archived.is_(False))
            customers = session.scalars(stmt.order_by(Customer.name.asc(), Customer.id.asc())).all()
            cids = [c.id for c in customers]
            balances = self._compute_shop_balances(session, shop_id=ctx.shop_id, customer_ids=cids)
            consents = self._get_consents_map(session, shop_id=ctx.shop_id, customer_ids=cids)
            last_tx_map = self._compute_last_tx_dates(session, shop_id=ctx.shop_id, customer_ids=cids)

            q_raw = (query or "").strip()
            q_norm = q_raw.casefold()
            q_digits = re.sub(r"\D", "", q_raw)
            items: list[R3CustomerOut] = []
            for c in customers:
                bal = balances.get(c.id, 0)
                if due_only and bal <= 0:
                    continue
                if q_raw:
                    phone_digits = re.sub(r"\D", "", c.phone or "")
                    if (
                        q_norm not in c.name.casefold()
                        and q_norm not in c.normalized_name
                        and not (q_digits and q_digits in phone_digits)
                    ):
                        continue
                wa, sms = consents.get(c.id, (False, False))
                items.append(
                    self._to_customer_out(
                        c,
                        balance_paise=bal,
                        whatsapp_opted_in=wa,
                        sms_opted_in=sms,
                        last_tx_at=last_tx_map.get(c.id),
                    )
                )
            return items
        finally:
            session.close()

    def create_customer(self, ctx: ShopContext, payload: R3CustomerCreate) -> R3CustomerOut:
        assert_shop_permission(ctx, PERM_CUSTOMER_CREATE)
        clean_name = " ".join(payload.name.strip().split())
        if not clean_name:
            raise R3BusinessError("Customer name is required.", status_code=400)
        clean_phone = _normalize_optional_phone(payload.phone)
        clean_address = payload.address.strip()
        wa_consent = bool(payload.whatsapp_opted_in)
        sms_consent = bool(payload.sms_opted_in)
        if wa_consent or sms_consent:
            assert_shop_permission(ctx, PERM_CONSENT_UPDATE)
            if not clean_phone:
                raise R3BusinessError(
                    "A valid mobile number is required to enable SMS or WhatsApp consent.",
                    status_code=400,
                )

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
                        is_consented=wa_consent,
                        consented_at=now if wa_consent else None,
                        consent_source="manual",
                        consent_revision=1,
                        consent_purpose="MONTHLY_BALANCE_REMINDER",
                        consent_recipient_phone=(clean_phone or "") if wa_consent else "",
                        actor_user_id=ctx.user_id,
                        notice_version="v1",
                        updated_at=now,
                    ),
                    CustomerConsent(
                        shop_id=ctx.shop_id,
                        customer_id=customer.id,
                        channel="SMS",
                        is_consented=sms_consent,
                        consented_at=now if sms_consent else None,
                        consent_source="manual",
                        consent_revision=1,
                        consent_purpose="MONTHLY_BALANCE_REMINDER",
                        consent_recipient_phone=(clean_phone or "") if sms_consent else "",
                        actor_user_id=ctx.user_id,
                        notice_version="v1",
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
                whatsapp_opted_in=wa_consent,
                sms_opted_in=sms_consent,
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def commit_voice_customer(
        self, ctx: ShopContext, payload: R3VoiceCustomerCommitRequest
    ) -> R3VoiceCustomerCommitOut:
        assert_shop_permission(ctx, PERM_CUSTOMER_CREATE)
        clean_name = " ".join(payload.name.strip().split())
        if not clean_name:
            raise R3BusinessError("Customer name is required.", status_code=400)

        try:
            token_data = verify_confirmation_token(
                secret=self.auth_config.auth_secret,
                token=payload.confirmation_token,
                expected_user_id=ctx.user_id,
                expected_session_id=ctx.session_id,
                expected_shop_id=ctx.shop_id,
                expected_shop_context_version=ctx.shop_context_version,
                expected_customer_id=0,
                expected_tx_type="CREATE_CUSTOMER",
                expected_amount_paise=0,
                expected_client_tx_id=payload.client_tx_id,
                expected_reason_hash=hash_reversal_reason(clean_name),
            )
        except ConfirmationTokenError as exc:
            raise R3BusinessError(str(exc), status_code=400) from exc

        session = self.session_factory()
        try:
            dialect_name = session.get_bind().dialect.name
            if dialect_name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")

            # Lock order: AuthSession -> ShopMembership -> Shop (aligned with team/session ops)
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
            live_membership = session.scalar(mem_stmt)

            shop_stmt = select(Shop).where(Shop.id == ctx.shop_id)
            if dialect_name == "postgresql":
                shop_stmt = shop_stmt.with_for_update()
            live_shop = session.scalar(shop_stmt)
            live_user = session.get(User, ctx.user_id)

            # Capture authoritative server timestamp AFTER acquiring all required locks
            now = utc_now()
            if (
                auth_sess is None
                or auth_sess.user_id != ctx.user_id
                or auth_sess.revoked_at is not None
                or _ensure_utc(auth_sess.expires_at) <= now
                or auth_sess.active_shop_id != ctx.shop_id
                or (auth_sess.shop_context_version or 1) != ctx.shop_context_version
            ):
                raise R3BusinessError(
                    "Confirmation is no longer valid for the current shop or session.",
                    status_code=409,
                )
            if (
                live_user is None
                or live_user.status != "ACTIVE"
                or not (live_user.phone_verified or live_user.is_verified or live_user.password_hash)
                or live_shop is None
                or live_shop.status != "ACTIVE"
                or live_membership is None
                or not has_shop_permission(live_membership.role, PERM_CUSTOMER_CREATE)
            ):
                raise R3BusinessError(
                    "User, shop, or membership is no longer authorized.",
                    status_code=403,
                )
            if (auth_sess.credential_version or 1) != (live_user.credential_version or 1):
                raise R3BusinessError(
                    "Session credentials are no longer valid. Please sign in again.",
                    status_code=401,
                )

            # Re-verify signed confirmation token after all locks using authoritative server clock
            try:
                token_data = verify_confirmation_token(
                    secret=self.auth_config.auth_secret,
                    token=payload.confirmation_token,
                    expected_user_id=ctx.user_id,
                    expected_session_id=ctx.session_id,
                    expected_shop_id=ctx.shop_id,
                    expected_shop_context_version=ctx.shop_context_version,
                    expected_customer_id=0,
                    expected_tx_type="CREATE_CUSTOMER",
                    expected_amount_paise=0,
                    expected_client_tx_id=payload.client_tx_id,
                    expected_reason_hash=hash_reversal_reason(clean_name),
                    now_ts=int(now.timestamp()),
                )
            except ConfirmationTokenError as exc:
                raise R3BusinessError(str(exc), status_code=400) from exc

            revocation_id = hashlib.sha256(
                f"{ctx.shop_id}:{token_data.jti}:{token_data.client_tx_id}".encode("utf-8")
            ).hexdigest()
            cancelled_event = session.scalar(
                select(AuditEvent).where(
                    AuditEvent.shop_id == ctx.shop_id,
                    AuditEvent.action == "CONFIRMATION_CANCELLED",
                    AuditEvent.entity_type == "confirmation_token",
                    AuditEvent.entity_id == revocation_id,
                )
            )
            if cancelled_event is not None:
                raise R3BusinessError(
                    "This confirmation was cancelled and cannot be executed.",
                    status_code=409,
                )

            existing_commit = session.scalar(
                select(AuditEvent).where(
                    AuditEvent.shop_id == ctx.shop_id,
                    AuditEvent.action == "VOICE_CUSTOMER_CREATED",
                    AuditEvent.entity_type == "voice_customer_commit",
                    AuditEvent.entity_id == payload.client_tx_id,
                )
            )
            if existing_commit is not None:
                meta = json.loads(existing_commit.metadata_json or "{}")
                if meta.get("normalized_name") != normalize_name(clean_name):
                    raise R3BusinessError(
                        "client_tx_id was already used for a different customer.",
                        status_code=409,
                    )
                existing_cust = session.scalar(
                    select(Customer).where(
                        Customer.shop_id == ctx.shop_id,
                        Customer.id == int(meta["customer_id"]),
                    )
                )
                if existing_cust is None:
                    raise R3BusinessError("Committed customer record not found.", status_code=404)
                cur_bal = self._compute_shop_balances(
                    session, shop_id=ctx.shop_id, customer_ids=[existing_cust.id]
                ).get(existing_cust.id, 0)
                consents = self._get_consents_map(
                    session, shop_id=ctx.shop_id, customer_ids=[existing_cust.id]
                )
                wa_opted, sms_opted = consents.get(existing_cust.id, (False, False))
                return R3VoiceCustomerCommitOut(
                    customer=self._to_customer_out(
                        existing_cust,
                        balance_paise=cur_bal,
                        whatsapp_opted_in=wa_opted,
                        sms_opted_in=sms_opted,
                    ),
                    duplicate_prevented=True,
                )

            dup_cust = session.scalar(
                select(Customer).where(
                    Customer.shop_id == ctx.shop_id,
                    Customer.normalized_name == normalize_name(clean_name),
                    Customer.is_archived.is_(False),
                )
            )
            if dup_cust is not None:
                raise R3BusinessError(
                    f"Customer '{dup_cust.name}' already exists in this shop.",
                    status_code=409,
                )

            now = utc_now()
            customer = Customer(
                shop_id=ctx.shop_id,
                name=clean_name,
                normalized_name=normalize_name(clean_name),
                phone="",
                address="",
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
                        consented_at=None,
                        consent_source="voice",
                        consent_revision=1,
                        consent_purpose="MONTHLY_BALANCE_REMINDER",
                        consent_recipient_phone="",
                        actor_user_id=ctx.user_id,
                        notice_version="v1",
                        updated_at=now,
                    ),
                    CustomerConsent(
                        shop_id=ctx.shop_id,
                        customer_id=customer.id,
                        channel="SMS",
                        is_consented=False,
                        consented_at=None,
                        consent_source="voice",
                        consent_revision=1,
                        consent_purpose="MONTHLY_BALANCE_REMINDER",
                        consent_recipient_phone="",
                        actor_user_id=ctx.user_id,
                        notice_version="v1",
                        updated_at=now,
                    ),
                ]
            )
            self._log_audit(
                session,
                shop_id=ctx.shop_id,
                actor_user_id=ctx.user_id,
                action="VOICE_CUSTOMER_CREATED",
                entity_type="voice_customer_commit",
                entity_id=payload.client_tx_id,
                metadata={
                    "customer_id": customer.id,
                    "name": clean_name,
                    "normalized_name": normalize_name(clean_name),
                    "raw_transcript": (payload.raw_transcript or "")[:200],
                },
            )
            session.commit()
            return R3VoiceCustomerCommitOut(
                customer=self._to_customer_out(
                    customer, balance_paise=0, whatsapp_opted_in=False, sms_opted_in=False
                ),
                duplicate_prevented=False,
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def get_customer_detail(
        self,
        ctx: ShopContext,
        customer_id: int,
        *,
        tx_type: Optional[str] = None,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        note_q: Optional[str] = None,
        page: int = 1,
        page_size: int = 25,
    ) -> R3CustomerDetailOut:
        assert_shop_permission(ctx, PERM_CUSTOMER_VIEW)
        assert_shop_permission(ctx, PERM_TRANSACTION_VIEW)
        safe_page = max(1, page)
        safe_page_size = max(1, min(100, page_size))

        session = self.session_factory()
        try:
            customer = self._get_scoped_customer(session, shop_id=ctx.shop_id, customer_id=customer_id)
            consents = self._get_consents_map(
                session, shop_id=ctx.shop_id, customer_ids=[customer.id]
            )
            wa, sms = consents.get(customer.id, (False, False))
            chrono_txs = session.scalars(
                select(LedgerTransaction)
                .where(
                    LedgerTransaction.shop_id == ctx.shop_id,
                    LedgerTransaction.customer_id == customer.id,
                )
                .order_by(LedgerTransaction.created_at.asc(), LedgerTransaction.id.asc())
            ).all()

            tx_by_id = {t.id: t for t in chrono_txs}
            running = 0
            total_credit_paise = 0
            total_payment_paise = 0
            last_credit_at: Optional[str] = None
            last_payment_at: Optional[str] = None
            last_tx_dt: Optional[datetime] = None
            running_map: dict[int, int] = {}

            for t in chrono_txs:
                amt = int(t.amount_paise)
                ts_iso = _ensure_utc(t.created_at).isoformat()
                last_tx_dt = _ensure_utc(t.created_at)
                if t.tx_type == "CREDIT":
                    running += amt
                    total_credit_paise += amt
                    last_credit_at = ts_iso
                elif t.tx_type == "PAYMENT":
                    running -= amt
                    total_payment_paise += amt
                    last_payment_at = ts_iso
                elif t.tx_type == "REVERSAL" and t.reverses_tx_id in tx_by_id:
                    orig = tx_by_id[t.reverses_tx_id]
                    if orig.tx_type == "CREDIT":
                        running -= amt
                        total_credit_paise -= amt
                    elif orig.tx_type == "PAYMENT":
                        running += amt
                        total_payment_paise -= amt
                running_map[t.id] = running

            try:
                shop_tz = ZoneInfo(ctx.timezone)
            except ZoneInfoNotFoundError:
                shop_tz = ZoneInfo("Asia/Kolkata")

            note_norm = (note_q or "").strip().casefold()
            tx_filter = (tx_type or "all").strip().upper()
            filtered_desc: list[LedgerTransaction] = []
            for t in reversed(chrono_txs):
                if tx_filter in ("CREDIT", "PAYMENT", "REVERSAL") and t.tx_type != tx_filter:
                    continue
                if note_norm and note_norm not in (t.note or "").casefold() and note_norm not in (t.raw_transcript or "").casefold():
                    continue
                if date_from or date_to:
                    local_date_str = _ensure_utc(t.created_at).astimezone(shop_tz).date().isoformat()
                    if date_from and local_date_str < date_from:
                        continue
                    if date_to and local_date_str > date_to:
                        continue
                filtered_desc.append(t)

            total_tx = len(filtered_desc)
            total_pages = max(1, (total_tx + safe_page_size - 1) // safe_page_size)
            clamped_page = min(safe_page, total_pages)
            start = (clamped_page - 1) * safe_page_size
            paged_txs = filtered_desc[start : start + safe_page_size]

            actor_names = self._get_user_names(
                session, [t.created_by_user_id for t in paged_txs]
            )
            reversal_map = self._get_reversal_map(
                session, shop_id=ctx.shop_id, customer_id=customer.id
            )
            dup_warnings = self._find_duplicate_warnings(
                session,
                shop_id=ctx.shop_id,
                name=customer.name,
                phone=customer.phone or "",
                exclude_customer_id=customer.id,
            )

            return R3CustomerDetailOut(
                customer=self._to_customer_out(
                    customer,
                    balance_paise=running,
                    whatsapp_opted_in=wa,
                    sms_opted_in=sms,
                    last_tx_at=last_tx_dt,
                ),
                transactions=[
                    self._to_tx_out(
                        t,
                        customer_name=customer.name,
                        created_by_name=actor_names.get(t.created_by_user_id, "")
                        if t.created_by_user_id is not None
                        else "",
                        running_balance_paise=running_map.get(t.id),
                        is_reversed=t.id in reversal_map,
                        reversed_by_tx_id=reversal_map.get(t.id),
                    )
                    for t in paged_txs
                ],
                financial_summary=R3CustomerFinancialSummaryOut(
                    total_credit_paise=total_credit_paise,
                    total_credit_display=format_inr(total_credit_paise),
                    total_payment_paise=total_payment_paise,
                    total_payment_display=format_inr(total_payment_paise),
                    current_balance_paise=running,
                    current_balance_display=format_inr(running),
                    transaction_count=len(chrono_txs),
                    last_credit_at=last_credit_at,
                    last_payment_at=last_payment_at,
                    last_tx_at=last_tx_dt.isoformat() if last_tx_dt is not None else None,
                ),
                total_transactions=total_tx,
                page=clamped_page,
                page_size=safe_page_size,
                total_pages=total_pages,
                duplicate_warnings=dup_warnings,
            )
        finally:
            session.close()

    def update_customer(
        self, ctx: ShopContext, customer_id: int, payload: R3CustomerUpdate
    ) -> R3CustomerOut:
        assert_shop_permission(ctx, PERM_CUSTOMER_UPDATE)
        session = self.session_factory()
        try:
            dialect_name = session.get_bind().dialect.name
            if dialect_name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            mem_stmt = select(ShopMembership).where(
                ShopMembership.user_id == ctx.user_id,
                ShopMembership.shop_id == ctx.shop_id,
                ShopMembership.status == "ACTIVE",
            )
            if dialect_name == "postgresql":
                mem_stmt = mem_stmt.with_for_update()
            if session.scalar(mem_stmt) is None:
                raise R3BusinessError("Membership is no longer active.", status_code=403)
            cust_stmt = select(Customer).where(
                Customer.id == customer_id,
                Customer.shop_id == ctx.shop_id,
            )
            if dialect_name == "postgresql":
                cust_stmt = cust_stmt.with_for_update()
            customer = session.scalar(cust_stmt)
            if customer is None:
                raise R3BusinessError("Customer not found in this shop.", status_code=404)
            if payload.name is not None:
                clean_name = " ".join(payload.name.strip().split())
                if not clean_name:
                    raise R3BusinessError("Customer name cannot be empty.", status_code=400)
                customer.name = clean_name
                customer.normalized_name = normalize_name(clean_name)
            now = utc_now()
            if payload.phone is not None:
                prev_phone = customer.phone or ""
                next_phone = _normalize_optional_phone(payload.phone)
                customer.phone = next_phone
                if next_phone != prev_phone:
                    active_consents = session.scalars(
                        select(CustomerConsent).where(
                            CustomerConsent.shop_id == ctx.shop_id,
                            CustomerConsent.customer_id == customer.id,
                            CustomerConsent.is_consented.is_(True),
                        )
                    ).all()
                    if active_consents:
                        for c_row in active_consents:
                            c_row.is_consented = False
                            c_row.revoked_at = now
                            c_row.consent_revision = int(c_row.consent_revision or 1) + 1
                            c_row.consent_recipient_phone = ""
                            c_row.actor_user_id = ctx.user_id
                            c_row.updated_at = now
                        pl_stmt = select(ReminderDeliveryLog).where(
                            ReminderDeliveryLog.shop_id == ctx.shop_id,
                            ReminderDeliveryLog.customer_id == customer.id,
                            ReminderDeliveryLog.status.in_(("PENDING", "RETRY_PENDING")),
                        )
                        if dialect_name == "postgresql":
                            pl_stmt = pl_stmt.with_for_update()
                        for pl in session.scalars(pl_stmt).all():
                            pl.status = "CANCELLED"
                            pl.eligibility_reason = "PHONE_CHANGED_AFTER_CONSENT"
                            pl.claim_token = None
                            pl.lease_expires_at = None
                            pl.completed_at = now
                            pl.updated_at = now
                            pl.eligibility_reason = "PHONE_CHANGED_AFTER_CONSENT"
                            pl.claim_token = None
                            pl.lease_expires_at = None
                            pl.completed_at = now
                            pl.updated_at = now
                        self._log_audit(
                            session,
                            shop_id=ctx.shop_id,
                            actor_user_id=ctx.user_id,
                            action="CONSENT_REVOKED_ON_PHONE_CHANGE",
                            entity_type="customer",
                            entity_id=str(customer.id),
                            metadata={"had_prev_phone": bool(prev_phone), "has_next_phone": bool(next_phone)},
                        )
            if payload.address is not None:
                customer.address = payload.address.strip()
            if payload.preferred_language is not None:
                customer.preferred_language = payload.preferred_language
            customer.updated_at = now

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

    def archive_customer(self, ctx: ShopContext, customer_id: int) -> R3CustomerOut:
        assert_shop_permission(ctx, PERM_CUSTOMER_ARCHIVE)
        session = self.session_factory()
        try:
            dialect_name = session.get_bind().dialect.name
            if dialect_name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            mem_stmt = select(ShopMembership).where(
                ShopMembership.user_id == ctx.user_id,
                ShopMembership.shop_id == ctx.shop_id,
                ShopMembership.status == "ACTIVE",
            )
            if dialect_name == "postgresql":
                mem_stmt = mem_stmt.with_for_update()
            if session.scalar(mem_stmt) is None:
                raise R3BusinessError("Membership is no longer active.", status_code=403)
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

    def restore_customer(self, ctx: ShopContext, customer_id: int) -> R3CustomerOut:
        assert_shop_permission(ctx, PERM_CUSTOMER_RESTORE)
        session = self.session_factory()
        try:
            dialect_name = session.get_bind().dialect.name
            if dialect_name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            mem_stmt = select(ShopMembership).where(
                ShopMembership.user_id == ctx.user_id,
                ShopMembership.shop_id == ctx.shop_id,
                ShopMembership.status == "ACTIVE",
            )
            if dialect_name == "postgresql":
                mem_stmt = mem_stmt.with_for_update()
            if session.scalar(mem_stmt) is None:
                raise R3BusinessError("Membership is no longer active.", status_code=403)
            customer = self._get_scoped_customer(session, shop_id=ctx.shop_id, customer_id=customer_id)
            customer.is_archived = False
            customer.updated_at = utc_now()
            self._log_audit(
                session,
                shop_id=ctx.shop_id,
                actor_user_id=ctx.user_id,
                action="CUSTOMER_RESTORED",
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

    def update_consents(
        self, ctx: ShopContext, customer_id: int, payload: R3ConsentUpdate
    ) -> R3CustomerOut:
        assert_shop_permission(ctx, PERM_CONSENT_UPDATE)
        now = utc_now()
        session = self.session_factory()
        try:
            dialect_name = session.get_bind().dialect.name
            if dialect_name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            mem_stmt = select(ShopMembership).where(
                ShopMembership.user_id == ctx.user_id,
                ShopMembership.shop_id == ctx.shop_id,
                ShopMembership.status == "ACTIVE",
            )
            if dialect_name == "postgresql":
                mem_stmt = mem_stmt.with_for_update()
            if session.scalar(mem_stmt) is None:
                raise R3BusinessError("Membership is no longer active.", status_code=403)
            cust_stmt = select(Customer).where(
                Customer.id == customer_id,
                Customer.shop_id == ctx.shop_id,
            )
            if dialect_name == "postgresql":
                cust_stmt = cust_stmt.with_for_update()
            customer = session.scalar(cust_stmt)
            if customer is None:
                raise R3BusinessError("Customer not found in this shop.", status_code=404)
            if payload.whatsapp_opted_in is True or payload.sms_opted_in is True:
                if not (customer.phone or "").strip():
                    raise R3BusinessError(
                        "A valid mobile number is required to enable SMS or WhatsApp consent.",
                        status_code=400,
                    )
                if payload.expected_phone is None or not (payload.expected_phone or "").strip():
                    raise R3BusinessError(
                        "Confirm the customer's current mobile number (expected_phone) before enabling SMS or WhatsApp consent.",
                        status_code=400,
                    )
            if payload.expected_phone is not None:
                expected_norm = _normalize_optional_phone(payload.expected_phone)
                if expected_norm != (customer.phone or ""):
                    raise R3BusinessError(
                        "Customer mobile number changed. Refresh and confirm consent for the current number.",
                        status_code=409,
                    )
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
                        consented_at=now if opted else None,
                        revoked_at=None if opted else now,
                        consent_source="manual",
                        consent_revision=1,
                        consent_purpose="MONTHLY_BALANCE_REMINDER",
                        consent_recipient_phone=(customer.phone or "") if opted else "",
                        actor_user_id=ctx.user_id,
                        notice_version="v1",
                        updated_at=now,
                    )
                    session.add(row)
                else:
                    row.is_consented = opted
                    row.consent_revision = int(row.consent_revision or 1) + 1
                    row.consent_purpose = "MONTHLY_BALANCE_REMINDER"
                    row.consent_recipient_phone = (customer.phone or "") if opted else ""
                    row.actor_user_id = ctx.user_id
                    row.notice_version = "v1"
                    if opted:
                        row.consented_at = now
                        row.revoked_at = None
                    else:
                        row.revoked_at = now
                    row.updated_at = now
                if not opted:
                    pl_stmt = select(ReminderDeliveryLog).where(
                        ReminderDeliveryLog.shop_id == ctx.shop_id,
                        ReminderDeliveryLog.customer_id == customer.id,
                        ReminderDeliveryLog.channel == channel,
                        ReminderDeliveryLog.status.in_(("PENDING", "RETRY_PENDING")),
                    )
                    if dialect_name == "postgresql":
                        pl_stmt = pl_stmt.with_for_update()
                    for pl in session.scalars(pl_stmt).all():
                        pl.status = "CANCELLED"
                        pl.eligibility_reason = "CONSENT_WITHDRAWN"
                        pl.claim_token = None
                        pl.lease_expires_at = None
                        pl.completed_at = now
                        pl.updated_at = now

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
            actor_names = self._get_user_names(
                session, [t.created_by_user_id for t in txs]
            )
            reversal_map = self._get_reversal_map(
                session, shop_id=ctx.shop_id, customer_id=customer_id
            )
            return [
                self._to_tx_out(
                    t,
                    customer_name=names.get(t.customer_id, "Customer"),
                    created_by_name=actor_names.get(t.created_by_user_id, "")
                    if t.created_by_user_id is not None
                    else "",
                    is_reversed=t.id in reversal_map,
                    reversed_by_tx_id=reversal_map.get(t.id),
                )
                for t in txs
            ]
        finally:
            session.close()

    def get_transaction_detail(self, ctx: ShopContext, transaction_id: int) -> R3TransactionDetailOut:
        assert_shop_permission(ctx, PERM_TRANSACTION_VIEW)
        session = self.session_factory()
        try:
            tx = session.scalar(
                select(LedgerTransaction).where(
                    LedgerTransaction.id == transaction_id,
                    LedgerTransaction.shop_id == ctx.shop_id,
                )
            )
            if tx is None:
                raise R3BusinessError("Transaction not found in this shop.", status_code=404)
            customer = self._get_scoped_customer(
                session, shop_id=ctx.shop_id, customer_id=tx.customer_id
            )
            chrono_txs = session.scalars(
                select(LedgerTransaction)
                .where(
                    LedgerTransaction.shop_id == ctx.shop_id,
                    LedgerTransaction.customer_id == customer.id,
                )
                .order_by(LedgerTransaction.created_at.asc(), LedgerTransaction.id.asc())
            ).all()
            tx_by_id = {t.id: t for t in chrono_txs}
            running = 0
            prev_bal: Optional[int] = None
            after_bal: Optional[int] = None
            for t in chrono_txs:
                before = running
                amt = int(t.amount_paise)
                if t.tx_type == "CREDIT":
                    running += amt
                elif t.tx_type == "PAYMENT":
                    running -= amt
                elif t.tx_type == "REVERSAL" and t.reverses_tx_id in tx_by_id:
                    orig = tx_by_id[t.reverses_tx_id]
                    if orig.tx_type == "CREDIT":
                        running -= amt
                    elif orig.tx_type == "PAYMENT":
                        running += amt
                if t.id == tx.id:
                    prev_bal = before
                    after_bal = running
                    break

            reversal_map = self._get_reversal_map(
                session, shop_id=ctx.shop_id, customer_id=customer.id
            )
            actor_names = self._get_user_names(session, [tx.created_by_user_id])
            actor_name = (
                actor_names.get(tx.created_by_user_id, "")
                if tx.created_by_user_id is not None
                else ""
            )
            reversal_reason = ""
            if tx.tx_type == "REVERSAL" and tx.note.startswith("Reversal: "):
                reversal_reason = tx.note[len("Reversal: ") :].strip()
            return R3TransactionDetailOut(
                transaction=self._to_tx_out(
                    tx,
                    customer_name=customer.name,
                    created_by_name=actor_name,
                    running_balance_paise=after_bal,
                    is_reversed=tx.id in reversal_map,
                    reversed_by_tx_id=reversal_map.get(tx.id),
                ),
                previous_balance_paise=prev_bal,
                previous_balance_display=format_inr(prev_bal) if prev_bal is not None else "",
                balance_after_paise=after_bal,
                balance_after_display=format_inr(after_bal) if after_bal is not None else "",
                original_tx_id=tx.reverses_tx_id,
                reversed_by_tx_id=reversal_map.get(tx.id),
                is_reversed=tx.id in reversal_map,
                reversal_reason=reversal_reason,
                receipt_reference=f"VK-{ctx.shop_id}-{tx.id}",
                receipt_disclaimer=(
                    "VoiceKhata digital khata acknowledgement. This is a shop ledger record, "
                    "not a bank transfer or payment gateway receipt."
                ),
            )
        finally:
            session.close()

    def preview_reversal(
        self, ctx: ShopContext, transaction_id: int, payload: R3ReversalPreviewRequest
    ) -> R3ReversalPreviewOut:
        assert_shop_permission(ctx, PERM_TRANSACTION_REVERSE)
        clean_reason = " ".join(payload.reason.strip().split())
        if len(clean_reason) < 3:
            raise R3BusinessError("A reversal reason of at least 3 characters is required.", status_code=400)

        session = self.session_factory()
        try:
            orig = session.scalar(
                select(LedgerTransaction).where(
                    LedgerTransaction.id == transaction_id,
                    LedgerTransaction.shop_id == ctx.shop_id,
                )
            )
            if orig is None:
                raise R3BusinessError("Transaction not found in this shop.", status_code=404)
            if orig.tx_type == "REVERSAL" or orig.tx_type not in ("CREDIT", "PAYMENT"):
                raise R3BusinessError("Reversal of a reversal is not allowed.", status_code=400)

            existing_rev = session.scalar(
                select(LedgerTransaction).where(
                    LedgerTransaction.shop_id == ctx.shop_id,
                    LedgerTransaction.reverses_tx_id == orig.id,
                )
            )
            if existing_rev is not None:
                raise R3BusinessError("This transaction has already been reversed.", status_code=409)

            customer = self._get_scoped_customer(
                session, shop_id=ctx.shop_id, customer_id=orig.customer_id
            )
            if customer.is_archived:
                raise R3BusinessError(
                    "Customer is archived. Restore the customer before reversing a transaction.",
                    status_code=400,
                )

            balances = self._compute_shop_balances(
                session, shop_id=ctx.shop_id, customer_ids=[customer.id]
            )
            current_bal = balances.get(customer.id, 0)
            amt = int(orig.amount_paise)
            if orig.tx_type == "CREDIT":
                if amt > current_bal:
                    raise R3BusinessError(
                        f"Cannot reverse credit of {format_inr(amt)} because {customer.name} only owes {format_inr(current_bal)}.",
                        status_code=400,
                    )
                projected_bal = current_bal - amt
            else:
                if current_bal + amt > MAX_CUSTOMER_BALANCE_PAISE:
                    raise R3BusinessError(
                        "Reversal would exceed the maximum supported customer balance limit.",
                        status_code=400,
                    )
                projected_bal = current_bal + amt

            client_tx_id = (payload.client_tx_id or "").strip() or f"rev-{uuid.uuid4().hex[:20]}"
            token = sign_confirmation_token(
                secret=self.auth_config.auth_secret,
                user_id=ctx.user_id,
                session_id=ctx.session_id,
                shop_id=ctx.shop_id,
                shop_context_version=ctx.shop_context_version,
                customer_id=customer.id,
                tx_type="REVERSAL",
                amount_paise=amt,
                client_tx_id=client_tx_id,
                expected_balance_paise=projected_bal,
                ttl_seconds=300,
                reverses_tx_id=orig.id,
                reason_hash=hash_reversal_reason(clean_reason),
            )
            self._log_audit(
                session,
                shop_id=ctx.shop_id,
                actor_user_id=ctx.user_id,
                action="REVERSAL_PREVIEWED",
                entity_type="transaction",
                entity_id=str(orig.id),
                metadata={
                    "customer_id": customer.id,
                    "amount_paise": amt,
                    "reason": clean_reason,
                    "client_tx_id": client_tx_id,
                },
            )
            session.commit()
            return R3ReversalPreviewOut(
                shop_id=ctx.shop_id,
                customer_id=customer.id,
                customer_name=customer.name,
                original_tx_id=orig.id,
                original_tx_type=orig.tx_type,  # type: ignore[arg-type]
                amount_paise=amt,
                amount_display=format_inr(amt),
                current_balance_paise=current_bal,
                projected_balance_paise=projected_bal,
                projected_balance_display=format_inr(projected_bal),
                reason=clean_reason,
                client_tx_id=client_tx_id,
                confirmation_token=token,
                expires_in_seconds=300,
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def commit_reversal(
        self, ctx: ShopContext, transaction_id: int, payload: R3ReversalCommitRequest
    ) -> R3TransactionOut:
        assert_shop_permission(ctx, PERM_TRANSACTION_REVERSE)
        clean_reason = " ".join(payload.reason.strip().split())
        if len(clean_reason) < 3:
            raise R3BusinessError("A reversal reason of at least 3 characters is required.", status_code=400)

        session = self.session_factory()
        try:
            dialect_name = session.get_bind().dialect.name
            if dialect_name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")

            # Canonical lock ordering: AuthSession -> ShopMembership -> Customer -> LedgerTransaction
            sess_stmt = select(AuthSession).where(AuthSession.id == ctx.session_id)
            if dialect_name == "postgresql":
                sess_stmt = sess_stmt.with_for_update()
            auth_session = session.scalar(sess_stmt)
            now = utc_now()
            if (
                auth_session is None
                or auth_session.user_id != ctx.user_id
                or auth_session.revoked_at is not None
                or _ensure_utc(auth_session.expires_at) <= now
                or auth_session.active_shop_id != ctx.shop_id
                or int(auth_session.shop_context_version) != ctx.shop_context_version
            ):
                raise R3BusinessError(
                    "Session or shop context changed. Please preview the reversal again.",
                    status_code=409,
                )

            mem_stmt = select(ShopMembership).where(
                ShopMembership.user_id == ctx.user_id,
                ShopMembership.shop_id == ctx.shop_id,
                ShopMembership.status == "ACTIVE",
            )
            if dialect_name == "postgresql":
                mem_stmt = mem_stmt.with_for_update()
            membership = session.scalar(mem_stmt)
            if membership is None:
                raise R3BusinessError("Shop membership is no longer active.", status_code=403)

            orig_stmt = select(LedgerTransaction).where(
                LedgerTransaction.id == transaction_id,
                LedgerTransaction.shop_id == ctx.shop_id,
            )
            if dialect_name == "postgresql":
                orig_stmt = orig_stmt.with_for_update()
            orig = session.scalar(orig_stmt)
            if orig is None:
                raise R3BusinessError("Transaction not found in this shop.", status_code=404)

            cust_stmt = select(Customer).where(
                Customer.id == orig.customer_id,
                Customer.shop_id == ctx.shop_id,
            )
            if dialect_name == "postgresql":
                cust_stmt = cust_stmt.with_for_update()
            customer = session.scalar(cust_stmt)
            if customer is None:
                raise R3BusinessError("Customer not found in this shop.", status_code=404)
            if customer.is_archived:
                raise R3BusinessError(
                    "Customer is archived. Restore the customer before reversing a transaction.",
                    status_code=400,
                )

            # Idempotency check BEFORE token/duplicate reversal errors so valid network retries succeed cleanly
            existing_idem = session.scalar(
                select(LedgerTransaction).where(
                    LedgerTransaction.shop_id == ctx.shop_id,
                    LedgerTransaction.client_tx_id == payload.client_tx_id,
                )
            )
            if existing_idem is not None:
                idem_reason_match = False
                rev_audit = session.scalar(
                    select(AuditEvent).where(
                        AuditEvent.shop_id == ctx.shop_id,
                        AuditEvent.action == "TRANSACTION_REVERSED",
                        AuditEvent.entity_type == "transaction",
                        AuditEvent.entity_id == str(existing_idem.id),
                    )
                )
                if rev_audit is not None:
                    try:
                        audit_meta = json.loads(rev_audit.metadata_json or "{}")
                        if "reason" in audit_meta:
                            idem_reason_match = hash_reversal_reason(
                                str(audit_meta["reason"])
                            ) == hash_reversal_reason(clean_reason)
                    except Exception:
                        idem_reason_match = False
                if (
                    existing_idem.tx_type != "REVERSAL"
                    or existing_idem.reverses_tx_id != orig.id
                    or existing_idem.customer_id != customer.id
                    or int(existing_idem.amount_paise) != int(orig.amount_paise)
                    or not idem_reason_match
                ):
                    raise R3BusinessError(
                        "Conflicting reversal request for existing client_tx_id.",
                        status_code=409,
                    )
                actor_names = self._get_user_names(session, [existing_idem.created_by_user_id])
                actor_name = (
                    actor_names.get(existing_idem.created_by_user_id, "")
                    if existing_idem.created_by_user_id is not None
                    else ""
                )
                return self._to_tx_out(
                    existing_idem,
                    customer_name=customer.name,
                    created_by_name=actor_name,
                    duplicate_prevented=True,
                )

            amt = int(orig.amount_paise)
            try:
                token_data = verify_confirmation_token(
                    secret=self.auth_config.auth_secret,
                    token=payload.confirmation_token,
                    expected_user_id=ctx.user_id,
                    expected_session_id=ctx.session_id,
                    expected_shop_id=ctx.shop_id,
                    expected_shop_context_version=ctx.shop_context_version,
                    expected_customer_id=customer.id,
                    expected_tx_type="REVERSAL",
                    expected_amount_paise=amt,
                    expected_client_tx_id=payload.client_tx_id,
                    expected_reverses_tx_id=orig.id,
                    expected_reason_hash=hash_reversal_reason(clean_reason),
                )
            except ConfirmationTokenError as exc:
                raise R3BusinessError(str(exc), status_code=400) from exc

            revocation_id = hashlib.sha256(
                f"{ctx.shop_id}:{token_data.jti}:{token_data.client_tx_id}".encode("utf-8")
            ).hexdigest()
            cancelled_event = session.scalar(
                select(AuditEvent).where(
                    AuditEvent.shop_id == ctx.shop_id,
                    AuditEvent.action == "CONFIRMATION_CANCELLED",
                    AuditEvent.entity_type == "confirmation_token",
                    AuditEvent.entity_id == revocation_id,
                )
            )
            if cancelled_event is not None:
                raise R3BusinessError(
                    "This reversal preview was cancelled and cannot be executed.",
                    status_code=409,
                )

            if orig.tx_type == "REVERSAL" or orig.tx_type not in ("CREDIT", "PAYMENT"):
                raise R3BusinessError("Reversal of a reversal is not allowed.", status_code=400)

            existing_rev = session.scalar(
                select(LedgerTransaction).where(
                    LedgerTransaction.shop_id == ctx.shop_id,
                    LedgerTransaction.reverses_tx_id == orig.id,
                )
            )
            if existing_rev is not None:
                raise R3BusinessError("This transaction has already been reversed.", status_code=409)

            balances = self._compute_shop_balances(
                session, shop_id=ctx.shop_id, customer_ids=[customer.id]
            )
            current_bal = balances.get(customer.id, 0)
            if orig.tx_type == "CREDIT" and amt > current_bal:
                raise R3BusinessError(
                    f"Cannot reverse credit of {format_inr(amt)} because {customer.name} only owes {format_inr(current_bal)}.",
                    status_code=400,
                )
            if orig.tx_type == "PAYMENT" and current_bal + amt > MAX_CUSTOMER_BALANCE_PAISE:
                raise R3BusinessError(
                    "Reversal would exceed the maximum supported customer balance limit.",
                    status_code=400,
                )

            rev_tx = LedgerTransaction(
                shop_id=ctx.shop_id,
                customer_id=customer.id,
                client_tx_id=payload.client_tx_id,
                tx_type="REVERSAL",
                amount_paise=amt,
                note=f"Reversal: {clean_reason}"[:300],
                source="manual",
                created_by_user_id=ctx.user_id,
                reverses_tx_id=orig.id,
                raw_transcript=None,
                language_hint=None,
                created_at=now,
            )
            session.add(rev_tx)
            try:
                session.flush()
            except IntegrityError as exc:
                raise R3BusinessError(
                    "This transaction has already been reversed or conflicts with an existing entry.",
                    status_code=409,
                ) from exc

            self._log_audit(
                session,
                shop_id=ctx.shop_id,
                actor_user_id=ctx.user_id,
                action="TRANSACTION_REVERSED",
                entity_type="transaction",
                entity_id=str(rev_tx.id),
                metadata={
                    "original_tx_id": orig.id,
                    "original_tx_type": orig.tx_type,
                    "customer_id": customer.id,
                    "amount_paise": amt,
                    "reason": clean_reason,
                    "client_tx_id": payload.client_tx_id,
                },
            )
            session.commit()
            actor_names = self._get_user_names(session, [ctx.user_id])
            return self._to_tx_out(
                rev_tx,
                customer_name=customer.name,
                created_by_name=actor_names.get(ctx.user_id, ""),
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def preview_transaction(
        self, ctx: ShopContext, payload: R3TransactionPreviewRequest
    ) -> R3TransactionPreviewOut:
        if payload.amount_paise is not None:
            amount_paise = int(payload.amount_paise)
        elif payload.amount_rupees is not None:
            raw_amt_str = str(payload.amount_rupees).strip()
            if "." in raw_amt_str and len(raw_amt_str.split(".", 1)[1]) > 2:
                raise R3BusinessError(
                    "Amount cannot have more than 2 decimal places.", status_code=400
                )
            try:
                amount_paise = rupees_to_paise(payload.amount_rupees)
            except ValueError as exc:
                raise R3BusinessError(str(exc), status_code=400) from exc
        else:
            raise R3BusinessError("Amount is required.", status_code=400)
        if amount_paise <= 0:
            raise R3BusinessError("Amount must be greater than zero.", status_code=400)
        if amount_paise > MAX_TRANSACTION_PAISE:
            raise R3BusinessError(
                f"Amount exceeds maximum supported transaction limit ({format_inr(MAX_TRANSACTION_PAISE)}).",
                status_code=400,
            )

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
            if payload.tx_type == "CREDIT" and current_bal + amount_paise > MAX_CUSTOMER_BALANCE_PAISE:
                raise R3BusinessError(
                    "Transaction would exceed the maximum supported customer balance limit.",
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

            # Lock order: AuthSession -> ShopMembership -> Customer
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
            live_membership = session.scalar(mem_stmt)

            stmt = select(Customer).where(
                Customer.id == payload.customer_id,
                Customer.shop_id == ctx.shop_id,
            )
            if dialect_name == "postgresql":
                stmt = stmt.with_for_update()
            customer = session.scalar(stmt)

            live_user = session.get(User, ctx.user_id)
            live_shop = session.get(Shop, ctx.shop_id)

            # Capture authoritative server timestamp AFTER acquiring all required locks
            now = utc_now()
            if (
                auth_sess is None
                or auth_sess.user_id != ctx.user_id
                or auth_sess.revoked_at is not None
                or _ensure_utc(auth_sess.expires_at) <= now
                or auth_sess.active_shop_id != ctx.shop_id
                or (auth_sess.shop_context_version or 1) != ctx.shop_context_version
            ):
                raise R3BusinessError(
                    "Confirmation is no longer valid for the current shop or session.",
                    status_code=409,
                )
            if (
                live_user is None
                or live_user.status != "ACTIVE"
                or not (live_user.phone_verified or live_user.is_verified or live_user.password_hash)
                or live_shop is None
                or live_shop.status != "ACTIVE"
                or live_membership is None
            ):
                raise R3BusinessError(
                    "User, shop, or membership is no longer active.",
                    status_code=403,
                )
            if (auth_sess.credential_version or 1) != (live_user.credential_version or 1):
                raise R3BusinessError(
                    "Session credentials are no longer valid. Please sign in again.",
                    status_code=401,
                )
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
                    now_ts=int(now.timestamp()),
                )
            except ConfirmationTokenError as exc:
                raise R3BusinessError(str(exc), status_code=400) from exc

            if customer is None:
                raise R3BusinessError("Customer not found.", status_code=404)
            if customer.is_archived:
                raise R3BusinessError("Cannot record transaction for an archived customer.", status_code=400)

            revocation_id = hashlib.sha256(
                f"{ctx.shop_id}:{token_data.jti}:{token_data.client_tx_id}".encode("utf-8")
            ).hexdigest()
            cancelled = session.scalar(
                select(AuditEvent).where(
                    AuditEvent.shop_id == ctx.shop_id,
                    AuditEvent.action == "CONFIRMATION_CANCELLED",
                    AuditEvent.entity_type == "confirmation_token",
                    AuditEvent.entity_id == revocation_id,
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
                    session.rollback()
                    return self._to_tx_out(
                        existing,
                        customer_name=customer.name,
                        created_by_name=self._get_user_names(
                            session, [existing.created_by_user_id]
                        ).get(existing.created_by_user_id, "")
                        if existing.created_by_user_id is not None
                        else "",
                        duplicate_prevented=True,
                    )
                raise R3BusinessError(
                    "Idempotency key conflict: client_tx_id already used for a different transaction.",
                    status_code=409,
                )

            balances = self._compute_shop_balances(
                session, shop_id=ctx.shop_id, customer_ids=[customer.id]
            )
            current_bal = balances.get(customer.id, 0)
            if current_bal != token_data.expected_balance_paise:
                raise R3BusinessError(
                    "Customer balance changed since preview. Please preview again.",
                    status_code=409,
                )

            if payload.amount_paise <= 0 or payload.amount_paise > MAX_TRANSACTION_PAISE:
                raise R3BusinessError(
                    f"Amount exceeds maximum supported transaction limit ({format_inr(MAX_TRANSACTION_PAISE)}).",
                    status_code=400,
                )
            if payload.tx_type == "PAYMENT" and payload.amount_paise > current_bal:
                raise R3BusinessError(
                    f"Repayment {format_inr(payload.amount_paise)} exceeds outstanding balance {format_inr(current_bal)}.",
                    status_code=400,
                )
            if payload.tx_type == "CREDIT" and current_bal + payload.amount_paise > MAX_CUSTOMER_BALANCE_PAISE:
                raise R3BusinessError(
                    "Transaction would exceed the maximum supported customer balance limit.",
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
            return self._to_tx_out(
                tx,
                customer_name=customer.name,
                created_by_name=live_user.display_name,
                duplicate_prevented=False,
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
            token_data = verify_confirmation_token_for_cancel(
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

        revocation_id = hashlib.sha256(
            f"{ctx.shop_id}:{token_data.jti}:{token_data.client_tx_id}".encode("utf-8")
        ).hexdigest()
        session = self.session_factory()
        try:
            dialect_name = session.get_bind().dialect.name
            if dialect_name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")

            # Lock order: AuthSession -> Customer (coordinated with select_shop/logout)
            sess_stmt = select(AuthSession).where(AuthSession.id == ctx.session_id)
            if dialect_name == "postgresql":
                sess_stmt = sess_stmt.with_for_update()
            auth_sess = session.scalar(sess_stmt)

            customer = None
            if token_data.tx_type != "CREATE_CUSTOMER":
                stmt = select(Customer).where(
                    Customer.id == token_data.customer_id,
                    Customer.shop_id == ctx.shop_id,
                )
                if dialect_name == "postgresql":
                    stmt = stmt.with_for_update()
                customer = session.scalar(stmt)

            live_user = session.get(User, ctx.user_id)
            live_shop = session.get(Shop, ctx.shop_id)
            live_membership = session.scalar(
                select(ShopMembership).where(
                    ShopMembership.user_id == ctx.user_id,
                    ShopMembership.shop_id == ctx.shop_id,
                    ShopMembership.status == "ACTIVE",
                )
            )
            # Capture authoritative server timestamp AFTER acquiring all required locks
            now = utc_now()
            if (
                auth_sess is None
                or auth_sess.user_id != ctx.user_id
                or auth_sess.revoked_at is not None
                or _ensure_utc(auth_sess.expires_at) <= now
                or auth_sess.active_shop_id != ctx.shop_id
                or (auth_sess.shop_context_version or 1) != ctx.shop_context_version
            ):
                raise R3BusinessError(
                    "Confirmation is no longer valid for the current shop or session.",
                    status_code=409,
                )
            if (
                live_user is None
                or live_user.status != "ACTIVE"
                or not (live_user.phone_verified or live_user.is_verified or live_user.password_hash)
                or live_shop is None
                or live_shop.status != "ACTIVE"
                or live_membership is None
            ):
                raise R3BusinessError(
                    "User, shop, or membership is no longer active.",
                    status_code=403,
                )
            if (auth_sess.credential_version or 1) != (live_user.credential_version or 1):
                raise R3BusinessError(
                    "Session credentials are no longer valid. Please sign in again.",
                    status_code=401,
                )
            try:
                token_data = verify_confirmation_token_for_cancel(
                    secret=self.auth_config.auth_secret,
                    token=payload.confirmation_token,
                    expected_user_id=ctx.user_id,
                    expected_session_id=ctx.session_id,
                    expected_shop_id=ctx.shop_id,
                    expected_shop_context_version=ctx.shop_context_version,
                    expected_client_tx_id=payload.client_tx_id,
                    now_ts=int(now.timestamp()),
                )
            except ConfirmationTokenError as exc:
                raise R3BusinessError(str(exc), status_code=400) from exc

            if token_data.tx_type == "CREATE_CUSTOMER":
                existing_cust_commit = session.scalar(
                    select(AuditEvent).where(
                        AuditEvent.shop_id == ctx.shop_id,
                        AuditEvent.action == "VOICE_CUSTOMER_CREATED",
                        AuditEvent.entity_type == "voice_customer_commit",
                        AuditEvent.entity_id == payload.client_tx_id,
                    )
                )
                if existing_cust_commit is not None:
                    raise R3BusinessError(
                        "Customer creation has already been committed and cannot be cancelled.",
                        status_code=409,
                    )
            else:
                if customer is None:
                    raise R3BusinessError("Customer not found.", status_code=404)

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
                    AuditEvent.entity_id == revocation_id,
                )
            )
            if already is None:
                self._log_audit(
                    session,
                    shop_id=ctx.shop_id,
                    actor_user_id=ctx.user_id,
                    action="CONFIRMATION_CANCELLED",
                    entity_type="confirmation_token",
                    entity_id=revocation_id,
                    metadata={"client_tx_id": payload.client_tx_id, "jti": token_data.jti},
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

    def _execute_financial_query(
        self,
        session: Session,
        *,
        ctx: ShopContext,
        transcript: str,
        language: str,
        selected_customer_id: Optional[int],
        context: Optional[VerifiedConversationContext] = None,
        context_expired: bool = False,
        allow_selected_for_ambiguous: bool = False,
        verified_candidate_ids: Optional[set[int]] = None,
        out_candidates: Optional[list[dict]] = None,
    ) -> R3StructuredQueryResult:
        assert_shop_permission(ctx, PERM_CUSTOMER_VIEW)
        assert_shop_permission(ctx, PERM_TRANSACTION_VIEW)

        all_customers = session.scalars(
            select(Customer).where(Customer.shop_id == ctx.shop_id)
        ).all()
        all_cids = [c.id for c in all_customers]
        balances = self._compute_shop_balances(session, shop_id=ctx.shop_id, customer_ids=all_cids)
        last_tx_map = self._compute_last_tx_dates(session, shop_id=ctx.shop_id, customer_ids=all_cids)

        active_customers = [c for c in all_customers if not c.is_archived]
        rows = [
            {
                "id": c.id,
                "name": c.name,
                "normalized_name": c.normalized_name,
                "phone": c.phone,
                "preferred_language": c.preferred_language,
                "balance_paise": balances.get(c.id, 0),
            }
            for c in active_customers
        ]

        parsed_q = classify_financial_query(
            transcript=transcript,
            language=language,
            customer_rows=rows,
            selected_customer_id=selected_customer_id,
            context=context,
            context_expired=context_expired,
            allow_selected_for_ambiguous=allow_selected_for_ambiguous,
            verified_candidate_ids=verified_candidate_ids,
        )
        lang = parsed_q.language

        def _to_q_item(c: Customer, note: str = "", last_pay: Optional[str] = None) -> R3QueryCustomerItem:
            bal = balances.get(c.id, 0)
            lt = last_tx_map.get(c.id)
            return R3QueryCustomerItem(
                customer_id=c.id,
                name=c.name,
                phone=c.phone or "",
                balance_paise=bal,
                balance_display=format_inr(bal),
                is_archived=bool(c.is_archived),
                last_tx_at=_ensure_utc(lt).isoformat() if lt is not None else None,
                last_payment_at=last_pay,
                note=note,
            )

        if parsed_q.intent == "APP_GUIDANCE":
            return build_guidance_result(lang, parsed_q.guidance_topic or "general")

        if parsed_q.intent == "CLARIFICATION_NEEDED":
            if out_candidates is not None and parsed_q.matched_candidates:
                out_candidates.extend(parsed_q.matched_candidates)
            return build_clarification_result(lang, parsed_q.clarification_reason or "unknown_customer")

        if parsed_q.intent == "UNSUPPORTED_QUERY":
            unsupported_msgs = {
                "en-IN": "Sorry, I can answer shop balance, customer due, ranking, date-range collection, or app guidance questions.",
                "hi-IN": "माफ कीजिए, मैं दुकान के बकाया, ग्राहक के हिसाब, रैंकिंग, तारीख के कलेक्शन या ऐप उपयोग से जुड़े सवालों के जवाब दे सकता हूँ।",
                "te-IN": "క్షమించండి, నేను దుకాణం బాకీ, కస్టమర్ బకాయి, ర్యాంకింగ్, తేదీ వసూలు లేదా యాప్ సహాయ ప్రశ్నలకు మాత్రమే సమాధానం చెప్పగలను.",
                "ta-IN": "மன்னிக்கவும், கடை நிலுவை, வாடிக்கையாளர் பாக்கி, தரவரிசை, தேதி வசூல் அல்லது செயலி உதவி கேள்விகளுக்கு மட்டுமே பதிலளிக்க முடியும்.",
                "kn-IN": "ಕ್ಷಮಿಸಿ, ನಾನು ಅಂಗಡಿ ಬಾಕಿ, ಗ್ರಾಹಕರ ಬಾಕಿ, ಶ್ರೇಣಿ, ದಿನಾಂಕದ ವಸೂಲಿ ಅಥವಾ ಆ್ಯಪ್ ಸಹಾಯ ಪ್ರಶ್ನೆಗಳಿಗೆ ಮಾತ್ರ ಉತ್ತರಿಸಬಲ್ಲೆ.",
            }
            msg = unsupported_msgs.get(lang, unsupported_msgs["en-IN"])
            return R3StructuredQueryResult(
                query_intent=parsed_q.intent,
                result_kind="unsupported",
                headline="Query not supported",
                text_reply=msg,
                spoken_reply=msg,
            )

        # Shop-wide totals (includes archived balances in total_outstanding_paise)
        total_outstanding = sum(balances.values())
        archived_count = sum(1 for c in all_customers if c.is_archived)
        active_count = len(active_customers)
        dues_count = sum(1 for c in active_customers if balances.get(c.id, 0) > 0)
        settled_count = sum(1 for c in active_customers if balances.get(c.id, 0) == 0)

        if parsed_q.intent == "TOTAL_OUTSTANDING":
            txt, spk = format_query_summary_messages(
                lang=lang, kind="TOTAL_OUTSTANDING", paise=total_outstanding
            )
            return R3StructuredQueryResult(
                query_intent="TOTAL_OUTSTANDING",
                result_kind="amount",
                headline="Total Outstanding Balance",
                text_reply=txt,
                spoken_reply=spk,
                amount_paise=total_outstanding,
                amount_display=format_inr(total_outstanding),
                total_matches=dues_count,
                displayed_count=dues_count,
                applied_filters={"includes_archived_debt": "true"},
            )

        if parsed_q.intent == "CUSTOMER_COUNTS":
            can_arch = has_shop_permission(ctx.role, PERM_CUSTOMER_ARCHIVE)
            parts = [
                f"Active customers: {active_count}",
                f"With dues: {dues_count}",
                f"Settled: {settled_count}",
            ]
            if can_arch:
                parts.append(f"Archived: {archived_count}")
            txt = " | ".join(parts)
            return R3StructuredQueryResult(
                query_intent="CUSTOMER_COUNTS",
                result_kind="count",
                headline="Customer Summary",
                text_reply=txt,
                spoken_reply=txt,
                count_value=active_count,
                total_matches=active_count,
                displayed_count=active_count,
                applied_filters={"archived_visible": str(can_arch).lower()},
            )

        if parsed_q.intent in ("SHOP_OVERVIEW", "SHOP_TOTALS"):
            all_txs = session.scalars(
                select(LedgerTransaction).where(LedgerTransaction.shop_id == ctx.shop_id)
            ).all()
            tx_by_id = {t.id: t for t in all_txs}
            gross_cr = sum(int(t.amount_paise) for t in all_txs if t.tx_type == "CREDIT")
            gross_pay = sum(int(t.amount_paise) for t in all_txs if t.tx_type == "PAYMENT")
            rev_cr = sum(
                int(t.amount_paise)
                for t in all_txs
                if t.tx_type == "REVERSAL" and t.reverses_tx_id in tx_by_id and tx_by_id[t.reverses_tx_id].tx_type == "CREDIT"
            )
            rev_pay = sum(
                int(t.amount_paise)
                for t in all_txs
                if t.tx_type == "REVERSAL" and t.reverses_tx_id in tx_by_id and tx_by_id[t.reverses_tx_id].tx_type == "PAYMENT"
            )
            net_cr = gross_cr - rev_cr
            net_pay = gross_pay - rev_pay
            txt = (
                f"Total outstanding: {format_inr(total_outstanding)} | "
                f"Net credits: {format_inr(net_cr)} (gross {format_inr(gross_cr)}) | "
                f"Net repayments: {format_inr(net_pay)} (gross {format_inr(gross_pay)})"
            )
            spk = (
                f"Total shop outstanding is {format_spoken_amount(total_outstanding, lang)}. "
                f"Net repayments are {format_spoken_amount(net_pay, lang)}."
            )
            return R3StructuredQueryResult(
                query_intent=parsed_q.intent,
                result_kind="amount",
                headline="Shop Financial Overview",
                text_reply=txt,
                spoken_reply=spk,
                amount_paise=total_outstanding,
                amount_display=format_inr(total_outstanding),
                count_value=active_count,
                applied_filters={
                    "gross_credit_paise": str(gross_cr),
                    "net_credit_paise": str(net_cr),
                    "gross_payment_paise": str(gross_pay),
                    "net_payment_paise": str(net_pay),
                },
            )

        # B. Rankings & thresholds (on active customers; archived flagged separately if queried)
        if parsed_q.intent in (
            "HIGHEST_DUE",
            "LOWEST_POSITIVE_DUE",
            "TOP_DEBTORS",
            "CUSTOMERS_ABOVE_AMOUNT",
            "CUSTOMERS_BELOW_AMOUNT",
            "CUSTOMERS_EXACT_AMOUNT",
            "CUSTOMERS_BETWEEN_AMOUNTS",
            "SETTLED_CUSTOMERS",
        ):
            if parsed_q.intent == "SETTLED_CUSTOMERS":
                matched = [c for c in active_customers if balances.get(c.id, 0) == 0]
                matched.sort(key=lambda c: (c.name.casefold(), c.id))
            elif parsed_q.intent == "LOWEST_POSITIVE_DUE":
                matched = [c for c in active_customers if balances.get(c.id, 0) > 0]
                matched.sort(key=lambda c: (balances.get(c.id, 0), c.name.casefold(), c.id))
            elif parsed_q.intent == "CUSTOMERS_ABOVE_AMOUNT":
                thr = parsed_q.amount_paise or 0
                matched = [c for c in active_customers if balances.get(c.id, 0) > thr]
                matched.sort(key=lambda c: (-balances.get(c.id, 0), c.name.casefold(), c.id))
            elif parsed_q.intent == "CUSTOMERS_BELOW_AMOUNT":
                thr = parsed_q.amount_paise or 0
                matched = [c for c in active_customers if 0 < balances.get(c.id, 0) < thr]
                matched.sort(key=lambda c: (-balances.get(c.id, 0), c.name.casefold(), c.id))
            elif parsed_q.intent == "CUSTOMERS_EXACT_AMOUNT":
                thr = parsed_q.amount_paise or 0
                matched = [c for c in active_customers if balances.get(c.id, 0) == thr]
                matched.sort(key=lambda c: (c.name.casefold(), c.id))
            elif parsed_q.intent == "CUSTOMERS_BETWEEN_AMOUNTS":
                lo = parsed_q.amount_paise or 0
                hi = parsed_q.amount_max_paise or lo
                matched = [c for c in active_customers if lo <= balances.get(c.id, 0) <= hi]
                matched.sort(key=lambda c: (-balances.get(c.id, 0), c.name.casefold(), c.id))
            else:
                matched = [c for c in active_customers if balances.get(c.id, 0) > 0]
                matched.sort(key=lambda c: (-balances.get(c.id, 0), c.name.casefold(), c.id))

            total_matches = len(matched)
            limited = matched[: parsed_q.limit]
            q_items = [_to_q_item(c) for c in limited]
            if not q_items:
                return R3StructuredQueryResult(
                    query_intent=parsed_q.intent,
                    result_kind="empty",
                    headline="No matching customers",
                    text_reply="No matching customers found.",
                    spoken_reply="No matching customers found.",
                    total_matches=0,
                    displayed_count=0,
                )
            if parsed_q.intent in ("HIGHEST_DUE", "LOWEST_POSITIVE_DUE"):
                top = q_items[0]
                is_tied = (
                    len(matched) > 1
                    and balances.get(matched[0].id, 0) == balances.get(matched[1].id, 0)
                )
                txt, spk = format_query_summary_messages(
                    lang=lang,
                    kind="HIGHEST_DUE",
                    paise=top.balance_paise,
                    customer_name=top.name,
                )
                if is_tied:
                    txt = f"{txt} (Tied with {sum(1 for m in matched if balances.get(m.id, 0) == top.balance_paise)} customers.)"
                return R3StructuredQueryResult(
                    query_intent=parsed_q.intent,
                    result_kind="ranking",
                    headline=top.name,
                    text_reply=txt,
                    spoken_reply=spk,
                    amount_paise=top.balance_paise,
                    amount_display=top.balance_display,
                    total_matches=total_matches,
                    displayed_count=len(q_items),
                    customer_ids=[x.customer_id for x in q_items],
                    customers=q_items,
                    has_tie=is_tied,
                    used_context=parsed_q.used_context,
                )
            txt, spk = format_query_summary_messages(
                lang=lang, kind="CUSTOMER_COUNT_LIST", count=total_matches
            )
            return R3StructuredQueryResult(
                query_intent=parsed_q.intent,
                result_kind="customers",
                headline=f"{total_matches} matching customers",
                text_reply=txt,
                spoken_reply=spk,
                count_value=total_matches,
                total_matches=total_matches,
                displayed_count=len(q_items),
                customer_ids=[x.customer_id for x in q_items],
                customers=q_items,
            )

        # C2. Deterministic period comparison
        if parsed_q.intent == "COMPARE_PERIODS":
            p1_code = parsed_q.compare_period_1 or "TODAY"
            p2_code = parsed_q.compare_period_2 or "YESTERDAY"
            s1_u, e1_u, p1_lbl, s1_iso, e1_iso = resolve_shop_date_range(
                period=p1_code, tz_name=ctx.timezone
            )
            s2_u, e2_u, p2_lbl, s2_iso, e2_iso = resolve_shop_date_range(
                period=p2_code, tz_name=ctx.timezone
            )
            all_txs = session.scalars(
                select(LedgerTransaction).where(LedgerTransaction.shop_id == ctx.shop_id)
            ).all()
            tx_by_id = {t.id: t for t in all_txs}

            def _net_for_window(w_start: datetime, w_end: datetime, focus_kind: str) -> int:
                win_txs = [t for t in all_txs if w_start <= _ensure_utc(t.created_at) < w_end]
                if focus_kind == "CREDIT":
                    gross = sum(int(t.amount_paise) for t in win_txs if t.tx_type == "CREDIT")
                    rev = sum(
                        int(t.amount_paise)
                        for t in win_txs
                        if t.tx_type == "REVERSAL" and t.reverses_tx_id in tx_by_id and tx_by_id[t.reverses_tx_id].tx_type == "CREDIT"
                    )
                    return gross - rev
                gross = sum(int(t.amount_paise) for t in win_txs if t.tx_type == "PAYMENT")
                rev = sum(
                    int(t.amount_paise)
                    for t in win_txs
                    if t.tx_type == "REVERSAL" and t.reverses_tx_id in tx_by_id and tx_by_id[t.reverses_tx_id].tx_type == "PAYMENT"
                )
                return gross - rev

            m_key = "net_credit" if parsed_q.focus == "CREDIT" else "net_payment"
            m_label = "Net Credit Issued" if m_key == "net_credit" else "Net Collections"
            amt1 = _net_for_window(s1_u, e1_u, "CREDIT" if m_key == "net_credit" else "PAYMENT")
            amt2 = _net_for_window(s2_u, e2_u, "CREDIT" if m_key == "net_credit" else "PAYMENT")
            diff = amt1 - amt2
            direction: Literal["higher", "lower", "equal"] = (
                "higher" if diff > 0 else "lower" if diff < 0 else "equal"
            )
            pct_disp: Optional[str] = None
            if amt2 > 0:
                pct = ((Decimal(diff) * Decimal(100)) / Decimal(amt2)).quantize(Decimal("0.01"))
                sign = "+" if pct > 0 else ""
                pct_disp = f"{sign}{pct}%"
            len1 = (date.fromisoformat(e1_iso) - date.fromisoformat(s1_iso)).days + 1
            len2 = (date.fromisoformat(e2_iso) - date.fromisoformat(s2_iso)).days + 1
            unequal = len1 != len2
            comp_note = (
                f"Note: {p1_lbl} ({s1_iso} to {e1_iso}, {len1}d) and {p2_lbl} ({s2_iso} to {e2_iso}, {len2}d) cover unequal durations."
                if unequal
                else None
            )
            l_p1 = localize_period_label(p1_lbl, lang)
            l_p2 = localize_period_label(p2_lbl, lang)
            diff_abs = abs(diff)
            pct_clause = f" ({pct_disp})" if pct_disp is not None else ""
            txt = (
                f"{m_label}: {l_p1} ({format_inr(amt1)}) vs {l_p2} ({format_inr(amt2)}). "
                f"Difference: {format_inr(diff_abs)} {direction}{pct_clause}."
            )
            spk = (
                f"{m_label} for {l_p1} is {format_spoken_amount(amt1, lang)}, compared to "
                f"{format_spoken_amount(amt2, lang)} for {l_p2}."
            )
            return R3StructuredQueryResult(
                query_intent="COMPARE_PERIODS",
                result_kind="comparison",
                headline=f"{l_p1} vs {l_p2}",
                text_reply=txt,
                spoken_reply=spk,
                amount_paise=diff,
                amount_display=format_inr(diff_abs),
                date_range_label=f"{l_p1} vs {l_p2}",
                used_context=parsed_q.used_context,
                comparison=R3QueryComparisonSummary(
                    metric_key=m_key,
                    metric_label=m_label,
                    first_period_label=l_p1,
                    first_start_date=s1_iso,
                    first_end_date=e1_iso,
                    first_amount_paise=amt1,
                    first_amount_display=format_inr(amt1),
                    second_period_label=l_p2,
                    second_start_date=s2_iso,
                    second_end_date=e2_iso,
                    second_amount_paise=amt2,
                    second_amount_display=format_inr(amt2),
                    difference_paise=diff,
                    difference_display=format_inr(diff_abs),
                    direction=direction,
                    percentage_change_display=pct_disp,
                    unequal_lengths=unequal,
                    comparison_note=comp_note,
                ),
            )

        # C. Date-based activity (shop-wide)
        if parsed_q.intent == "DATE_ACTIVITY":
            try:
                start_utc, end_utc, p_label, s_iso, e_iso = resolve_shop_date_range(
                    period=parsed_q.period or "TODAY",
                    tz_name=ctx.timezone,
                    n_days=parsed_q.n_days,
                    start_date_str=parsed_q.start_date,
                    end_date_str=parsed_q.end_date,
                )
            except ValueError as exc:
                return R3StructuredQueryResult(
                    query_intent="CLARIFICATION_NEEDED",
                    result_kind="clarification",
                    headline="Invalid date range",
                    text_reply=str(exc),
                    spoken_reply=str(exc),
                )

            all_txs = session.scalars(
                select(LedgerTransaction).where(LedgerTransaction.shop_id == ctx.shop_id)
            ).all()
            tx_by_id = {t.id: t for t in all_txs}
            period_txs = [
                t for t in all_txs if start_utc <= _ensure_utc(t.created_at) < end_utc
            ]
            gross_cr = sum(int(t.amount_paise) for t in period_txs if t.tx_type == "CREDIT")
            gross_pay = sum(int(t.amount_paise) for t in period_txs if t.tx_type == "PAYMENT")
            rev_cr = sum(
                int(t.amount_paise)
                for t in period_txs
                if t.tx_type == "REVERSAL" and t.reverses_tx_id in tx_by_id and tx_by_id[t.reverses_tx_id].tx_type == "CREDIT"
            )
            rev_pay = sum(
                int(t.amount_paise)
                for t in period_txs
                if t.tx_type == "REVERSAL" and t.reverses_tx_id in tx_by_id and tx_by_id[t.reverses_tx_id].tx_type == "PAYMENT"
            )
            net_cr = gross_cr - rev_cr
            net_pay = gross_pay - rev_pay
            focus_amt = net_pay if parsed_q.focus == "PAYMENT" else net_cr if parsed_q.focus == "CREDIT" else net_pay
            txt, spk = format_query_summary_messages(
                lang=lang, kind="DATE_PAYMENT", paise=focus_amt, period_label=p_label
            )
            if parsed_q.focus == "ALL":
                txt = f"{p_label}: Net credits {format_inr(net_cr)}, Net collections {format_inr(net_pay)} ({len(period_txs)} entries)."
                spk = (
                    f"For {p_label}, net credits are {format_spoken_amount(net_cr, lang)} "
                    f"and net collections are {format_spoken_amount(net_pay, lang)}."
                )
            elif parsed_q.focus == "CREDIT":
                txt = f"Net credits ({p_label}): {format_inr(net_cr)} (gross {format_inr(gross_cr)})."
                spk = f"Net credits for {p_label} are {format_spoken_amount(net_cr, lang)}."

            return R3StructuredQueryResult(
                query_intent="DATE_ACTIVITY",
                result_kind="date_summary",
                headline=f"{localize_period_label(p_label, lang)} Activity",
                text_reply=txt,
                spoken_reply=spk,
                amount_paise=focus_amt,
                amount_display=format_inr(focus_amt),
                date_range_label=f"{s_iso} to {e_iso}",
                used_context=parsed_q.used_context,
                applied_filters={"period": parsed_q.period or "TODAY", "focus": parsed_q.focus},
                date_summary=R3QueryDateRangeSummary(
                    period_label=p_label,
                    start_date=s_iso,
                    end_date=e_iso,
                    timezone=ctx.timezone,
                    gross_credit_paise=gross_cr,
                    gross_credit_display=format_inr(gross_cr),
                    gross_payment_paise=gross_pay,
                    gross_payment_display=format_inr(gross_pay),
                    net_credit_paise=net_cr,
                    net_credit_display=format_inr(net_cr),
                    net_payment_paise=net_pay,
                    net_payment_display=format_inr(net_pay),
                    tx_count=len(period_txs),
                ),
            )

        # E. Inactive / never repaid / recent repayers
        if parsed_q.intent in ("INACTIVE_DEBTORS", "NEVER_REPAID_DEBTORS", "RECENT_REPAYERS"):
            all_txs = session.scalars(
                select(LedgerTransaction)
                .where(LedgerTransaction.shop_id == ctx.shop_id)
                .order_by(desc(LedgerTransaction.created_at), desc(LedgerTransaction.id))
            ).all()
            rev_orig_ids = {
                int(t.reverses_tx_id)
                for t in all_txs
                if t.tx_type == "REVERSAL" and t.reverses_tx_id is not None
            }
            last_eff_pay: dict[int, datetime] = {}
            for t in all_txs:
                if t.tx_type == "PAYMENT" and t.id not in rev_orig_ids:
                    if t.customer_id not in last_eff_pay:
                        last_eff_pay[t.customer_id] = _ensure_utc(t.created_at)

            now_utc = utc_now()
            cutoff = now_utc - timedelta(days=parsed_q.n_days or 30)
            matched_items: list[R3QueryCustomerItem] = []
            for c in active_customers:
                bal = balances.get(c.id, 0)
                lp = last_eff_pay.get(c.id)
                lp_iso = lp.isoformat() if lp is not None else None
                if parsed_q.intent == "NEVER_REPAID_DEBTORS" and bal > 0 and lp is None:
                    matched_items.append(_to_q_item(c, note="No repayment recorded yet", last_pay=lp_iso))
                elif parsed_q.intent == "INACTIVE_DEBTORS" and bal > 0 and (lp is None or lp < cutoff):
                    matched_items.append(
                        _to_q_item(
                            c,
                            note=f"No effective repayment in last {parsed_q.n_days or 30} days (no due-date implied)",
                            last_pay=lp_iso,
                        )
                    )
                elif parsed_q.intent == "RECENT_REPAYERS" and lp is not None and lp >= cutoff:
                    matched_items.append(_to_q_item(c, note="Recent repayment", last_pay=lp_iso))

            matched_items.sort(key=lambda x: (-x.balance_paise, x.name.casefold()))
            limited = matched_items[: parsed_q.limit]
            txt, spk = format_query_summary_messages(
                lang=lang, kind="CUSTOMER_COUNT_LIST", count=len(matched_items)
            )
            return R3StructuredQueryResult(
                query_intent=parsed_q.intent,
                result_kind="customers" if limited else "empty",
                headline=f"{len(matched_items)} customers",
                text_reply=txt if limited else "No matching customers found.",
                spoken_reply=spk if limited else "No matching customers found.",
                count_value=len(matched_items),
                total_matches=len(matched_items),
                displayed_count=len(limited),
                customer_ids=[x.customer_id for x in limited],
                customers=limited,
            )

        # D. Individual customer enquiries
        cust = (
            next((c for c in active_customers if c.id == parsed_q.resolved_customer_id), None)
            if parsed_q.resolved_customer_id is not None
            else next((c for c in active_customers if c.name == parsed_q.customer_query), None)
        )
        if cust is None:
            return R3StructuredQueryResult(
                query_intent="CLARIFICATION_NEEDED",
                result_kind="clarification",
                headline="Customer not found",
                text_reply="Could not find that customer in this shop.",
                spoken_reply="Could not find that customer in this shop.",
            )

        cust_txs = session.scalars(
            select(LedgerTransaction)
            .where(
                LedgerTransaction.shop_id == ctx.shop_id,
                LedgerTransaction.customer_id == cust.id,
            )
            .order_by(LedgerTransaction.created_at.asc(), LedgerTransaction.id.asc())
        ).all()
        tx_by_id = {t.id: t for t in cust_txs}
        net_credit = sum(int(t.amount_paise) for t in cust_txs if t.tx_type == "CREDIT") - sum(
            int(t.amount_paise)
            for t in cust_txs
            if t.tx_type == "REVERSAL" and t.reverses_tx_id in tx_by_id and tx_by_id[t.reverses_tx_id].tx_type == "CREDIT"
        )
        net_pay = sum(int(t.amount_paise) for t in cust_txs if t.tx_type == "PAYMENT") - sum(
            int(t.amount_paise)
            for t in cust_txs
            if t.tx_type == "REVERSAL" and t.reverses_tx_id in tx_by_id and tx_by_id[t.reverses_tx_id].tx_type == "PAYMENT"
        )
        bal = balances.get(cust.id, 0)

        if parsed_q.intent == "CUSTOMER_TOTAL_CREDIT":
            txt = f"Net credit for {cust.name}: {format_inr(net_credit)}."
            spk = f"Net credit for {cust.name} is {format_spoken_amount(net_credit, lang)}."
            return R3StructuredQueryResult(
                query_intent=parsed_q.intent,
                result_kind="amount",
                headline=cust.name,
                text_reply=txt,
                spoken_reply=spk,
                amount_paise=net_credit,
                amount_display=format_inr(net_credit),
                customer_ids=[cust.id],
                customers=[_to_q_item(cust)],
                used_context=parsed_q.used_context,
            )
        if parsed_q.intent == "CUSTOMER_TOTAL_REPAID":
            txt = f"Net repayments from {cust.name}: {format_inr(net_pay)}."
            spk = f"Net repayments from {cust.name} are {format_spoken_amount(net_pay, lang)}."
            return R3StructuredQueryResult(
                query_intent=parsed_q.intent,
                result_kind="amount",
                headline=cust.name,
                text_reply=txt,
                spoken_reply=spk,
                amount_paise=net_pay,
                amount_display=format_inr(net_pay),
                customer_ids=[cust.id],
                customers=[_to_q_item(cust)],
                used_context=parsed_q.used_context,
            )
        if parsed_q.intent in ("CUSTOMER_HISTORY", "CUSTOMER_DATE_RANGE_TX", "CUSTOMER_LAST_CREDIT", "CUSTOMER_LAST_PAYMENT", "CUSTOMER_LAST_TX"):
            filtered = list(reversed(cust_txs))
            if parsed_q.intent == "CUSTOMER_LAST_CREDIT":
                filtered = [t for t in filtered if t.tx_type == "CREDIT"][:1]
            elif parsed_q.intent == "CUSTOMER_LAST_PAYMENT":
                filtered = [t for t in filtered if t.tx_type == "PAYMENT"][:1]
            elif parsed_q.intent == "CUSTOMER_LAST_TX":
                filtered = filtered[:1]
            elif parsed_q.intent == "CUSTOMER_DATE_RANGE_TX" and parsed_q.period:
                try:
                    s_u, e_u, _, _, _ = resolve_shop_date_range(
                        period=parsed_q.period,
                        tz_name=ctx.timezone,
                        n_days=parsed_q.n_days,
                        start_date_str=parsed_q.start_date,
                        end_date_str=parsed_q.end_date,
                    )
                except ValueError as exc:
                    return R3StructuredQueryResult(
                        query_intent="CLARIFICATION_NEEDED",
                        result_kind="clarification",
                        headline="Invalid Date Range",
                        text_reply=str(exc),
                        spoken_reply="Please specify a valid date range.",
                    )
                filtered = [t for t in filtered if s_u <= _ensure_utc(t.created_at) < e_u]
            limited_txs = filtered[: parsed_q.limit]
            tx_outs = [
                self._to_tx_out(t, customer_name=cust.name)
                for t in limited_txs
            ]
            txt = f"{cust.name}: {len(filtered)} transactions. Balance: {format_inr(bal)}."
            spk = build_spoken_response(
                "transaction_history",
                lang,
                customer_name=cust.name,
                balance_paise=bal,
                count=len(filtered),
            )
            return R3StructuredQueryResult(
                query_intent=parsed_q.intent,
                result_kind="transactions" if tx_outs else "empty",
                headline=f"{cust.name} Passbook",
                text_reply=txt,
                spoken_reply=spk,
                amount_paise=bal,
                amount_display=format_inr(bal),
                total_matches=len(filtered),
                displayed_count=len(tx_outs),
                customer_ids=[cust.id],
                customers=[_to_q_item(cust)],
                transactions=tx_outs,
                used_context=parsed_q.used_context,
            )

        if parsed_q.intent == "CUSTOMER_TX_COUNT":
            txt = f"{cust.name} has {len(cust_txs)} transactions. Current balance is {format_inr(bal)}."
            return R3StructuredQueryResult(
                query_intent=parsed_q.intent,
                result_kind="count",
                headline=cust.name,
                text_reply=txt,
                spoken_reply=txt,
                count_value=len(cust_txs),
                amount_paise=bal,
                amount_display=format_inr(bal),
                customer_ids=[cust.id],
                customers=[_to_q_item(cust)],
                used_context=parsed_q.used_context,
            )

        # Default: CUSTOMER_BALANCE / CUSTOMER_STATUS
        txt = f"{cust.name} currently owes {format_inr(bal)}." if bal > 0 else f"{cust.name} has no pending dues."
        spk = build_spoken_response(
            "customer_balance", lang, customer_name=cust.name, balance_paise=bal
        )
        return R3StructuredQueryResult(
            query_intent=parsed_q.intent,
            result_kind="customer_detail",
            headline=cust.name,
            text_reply=txt,
            spoken_reply=spk,
            amount_paise=bal,
            amount_display=format_inr(bal),
            customer_ids=[cust.id],
            customers=[_to_q_item(cust)],
            used_context=parsed_q.used_context,
        )

    def _build_next_context(
        self,
        *,
        ctx: ShopContext,
        prev_ctx: Optional[VerifiedConversationContext],
        clear_context: bool,
        language: str,
        customer_id: Optional[int] = None,
        customer_name: Optional[str] = None,
        intent: Optional[str] = None,
        metric: Optional[str] = None,
        period: Optional[str] = None,
        focus: Optional[str] = None,
        limit: Optional[int] = None,
        preserve_customer: bool = False,
    ) -> tuple[Optional[str], Optional[R3ConversationContextSummary]]:
        if clear_context:
            return None, None
        eff_cid = customer_id if customer_id is not None else (prev_ctx.customer_id if preserve_customer and prev_ctx else None)
        eff_cname = customer_name if customer_name is not None else (prev_ctx.customer_name if preserve_customer and prev_ctx and eff_cid == prev_ctx.customer_id else None)
        eff_intent = intent or (prev_ctx.last_intent if prev_ctx else None)
        eff_metric = metric or (prev_ctx.last_metric if prev_ctx else None)
        eff_period = period or (prev_ctx.last_period if prev_ctx else None)
        eff_focus = focus or (prev_ctx.last_focus if prev_ctx else None)
        eff_limit = limit or (prev_ctx.last_limit if prev_ctx else 10)
        if eff_cid is None and eff_intent is None:
            return None, None
        token, exp = sign_conversation_context(
            secret=self.auth_config.auth_secret,
            user_id=ctx.user_id,
            session_id=ctx.session_id,
            shop_id=ctx.shop_id,
            shop_context_version=ctx.shop_context_version,
            customer_id=eff_cid,
            customer_name=eff_cname,
            last_intent=eff_intent,
            last_metric=eff_metric,
            last_period=eff_period,
            last_focus=eff_focus,
            last_limit=eff_limit,
            language=language,
        )
        return token, R3ConversationContextSummary(
            active_customer_id=eff_cid,
            active_customer_name=eff_cname,
            last_intent=eff_intent,
            last_metric=eff_metric,
            last_period=eff_period,
            expires_at=exp,
        )

    def parse_voice(self, ctx: ShopContext, payload: R3VoiceParseRequest) -> R3VoiceParseOut:
        assert_shop_permission(ctx, PERM_VOICE_USE)
        summary = self.get_dashboard_summary(ctx)

        verified_ctx: Optional[VerifiedConversationContext] = None
        context_expired = False
        context_invalidated = False
        if payload.context_token and not payload.clear_context:
            try:
                verified_ctx = verify_conversation_context(
                    secret=self.auth_config.auth_secret,
                    token=payload.context_token,
                    expected_user_id=ctx.user_id,
                    expected_session_id=ctx.session_id,
                    expected_shop_id=ctx.shop_id,
                    expected_shop_context_version=ctx.shop_context_version,
                )
            except ConversationContextError as exc:
                verified_ctx = None
                if exc.expired:
                    context_expired = True
                else:
                    context_invalidated = True

        session = self.session_factory()
        try:
            _tr_low = payload.transcript.lower()
            _is_reminder_req = any(w in _tr_low for w in ("reminder", "reminders", "remind", "रिमाइंडर"))
            if is_explicit_query(payload.transcript) and not _is_reminder_req:
                query_verified_cand_ids: Optional[set[int]] = None
                query_allow_selected = False
                if payload.disambiguation_token is not None:
                    try:
                        disambig_payload = verify_disambiguation_token(
                            secret=self.auth_config.auth_secret,
                            token=payload.disambiguation_token,
                            expected_user_id=ctx.user_id,
                            expected_session_id=ctx.session_id,
                            expected_shop_id=ctx.shop_id,
                            expected_shop_context_version=ctx.shop_context_version,
                            expected_transcript=payload.transcript,
                            expected_language=payload.language,
                            expected_selected_customer_id=payload.selected_customer_id,
                        )
                        if (
                            payload.selected_customer_id is None
                            or payload.selected_customer_id not in disambig_payload.candidate_ids
                        ):
                            raise ConfirmationTokenError("Selected candidate is not in disambiguation scope.")
                    except ConfirmationTokenError:
                        clar_res = build_clarification_result(payload.language, "unknown_customer")
                        return R3VoiceParseOut(
                            shop_id=ctx.shop_id,
                            shop_context_version=ctx.shop_context_version,
                            intent="CLARIFICATION_NEEDED",
                            confidence=0.9,
                            language_detected=payload.language,
                            transcript=payload.transcript,
                            parsed={"query_intent": "CLARIFICATION_NEEDED", "matched_customer_id": None},
                            assistant_reply=clar_res.text_reply,
                            spoken_reply=clar_res.spoken_reply,
                            can_commit=False,
                            confirmation_prompt=None,
                            confirmation_token=None,
                            client_tx_id=None,
                            query_result=clar_res,
                            context_expired=context_expired,
                            context_invalidated=context_invalidated,
                        )
                    query_verified_cand_ids = set(disambig_payload.candidate_ids)
                    query_allow_selected = True
                matched_query_cands: list[dict] = []
                q_res = self._execute_financial_query(
                    session,
                    ctx=ctx,
                    transcript=payload.transcript,
                    language=payload.language,
                    selected_customer_id=payload.selected_customer_id,
                    context=verified_ctx,
                    context_expired=context_expired,
                    allow_selected_for_ambiguous=query_allow_selected,
                    verified_candidate_ids=query_verified_cand_ids,
                    out_candidates=matched_query_cands,
                )
                if query_allow_selected and (
                    q_res.query_intent == "CLARIFICATION_NEEDED"
                    or q_res.customer_ids != [payload.selected_customer_id]
                ):
                    clar_res = build_clarification_result(payload.language, "unknown_customer")
                    return R3VoiceParseOut(
                        shop_id=ctx.shop_id,
                        shop_context_version=ctx.shop_context_version,
                        intent="CLARIFICATION_NEEDED",
                        confidence=0.9,
                        language_detected=payload.language,
                        transcript=payload.transcript,
                        parsed={"query_intent": "CLARIFICATION_NEEDED", "matched_customer_id": None},
                        assistant_reply=clar_res.text_reply,
                        spoken_reply=clar_res.spoken_reply,
                        can_commit=False,
                        confirmation_prompt=None,
                        confirmation_token=None,
                        client_tx_id=None,
                        query_result=clar_res,
                        context_expired=context_expired,
                        context_invalidated=context_invalidated,
                    )
                try:
                    if q_res.amount_paise is not None:
                        ensure_js_safe_aggregate(q_res.amount_paise, "Query amount")
                    for qc in q_res.customers:
                        ensure_js_safe_aggregate(qc.balance_paise, "Query customer balance")
                    for qtx in q_res.transactions:
                        ensure_js_safe_aggregate(qtx.amount_paise, "Query transaction amount")
                    if q_res.date_summary is not None:
                        for fld in (
                            "total_credit_paise",
                            "total_repayments_paise",
                            "net_credit_paise",
                            "net_repayments_paise",
                            "credit_paise",
                            "repayments_paise",
                        ):
                            val = getattr(q_res.date_summary, fld, None)
                            if val is not None:
                                ensure_js_safe_aggregate(val, f"Query date {fld}")
                    if q_res.comparison is not None:
                        ensure_js_safe_aggregate(q_res.comparison.first_amount_paise, "Query comparison first")
                        ensure_js_safe_aggregate(q_res.comparison.second_amount_paise, "Query comparison second")
                        ensure_js_safe_aggregate(q_res.comparison.difference_paise, "Query comparison difference")
                except ValueError as exc:
                    raise R3BusinessError(str(exc), status_code=422) from exc
                next_cid: Optional[int] = None
                next_cname: Optional[str] = None
                preserve_cust = False
                if q_res.query_intent in ("HIGHEST_DUE", "LOWEST_POSITIVE_DUE") and not q_res.has_tie and q_res.customers:
                    next_cid = q_res.customers[0].customer_id
                    next_cname = q_res.customers[0].name
                elif q_res.query_intent.startswith("CUSTOMER_") and len(q_res.customer_ids) == 1 and q_res.customers:
                    next_cid = q_res.customer_ids[0]
                    next_cname = q_res.customers[0].name
                elif q_res.query_intent in ("DATE_ACTIVITY", "COMPARE_PERIODS", "APP_GUIDANCE"):
                    preserve_cust = True

                next_intent: Optional[str] = None if q_res.query_intent in ("CLARIFICATION_NEEDED", "UNSUPPORTED_QUERY") else q_res.query_intent
                next_period = q_res.applied_filters.get("period") if q_res.applied_filters else None
                next_focus = q_res.applied_filters.get("focus") if q_res.applied_filters else None
                next_limit = len(q_res.transactions) if q_res.query_intent == "CUSTOMER_HISTORY" and q_res.transactions else None

                next_ctx_tok, next_ctx_sum = self._build_next_context(
                    ctx=ctx,
                    prev_ctx=verified_ctx,
                    clear_context=payload.clear_context or (
                        q_res.query_intent == "CLARIFICATION_NEEDED"
                        and q_res.applied_filters.get("reason") == "context_expired"
                    ),
                    language=payload.language,
                    customer_id=next_cid,
                    customer_name=next_cname,
                    intent=next_intent,
                    period=next_period,
                    focus=next_focus,
                    limit=next_limit,
                    preserve_customer=preserve_cust,
                )
                query_parsed_cands: list[dict] = []
                query_disambig_token: Optional[str] = None
                if (
                    q_res.query_intent == "CLARIFICATION_NEEDED"
                    and q_res.applied_filters.get("reason") == "ambiguous_customer"
                    and matched_query_cands
                    and payload.disambiguation_token is None
                ):
                    for mc in matched_query_cands:
                        cid_m = int(mc["id"])
                        bal_m = int(mc.get("balance_paise", 0))
                        try:
                            ensure_js_safe_aggregate(bal_m, "Query candidate balance")
                        except ValueError as exc:
                            raise R3BusinessError(str(exc), status_code=422) from exc
                        bal_disp = format_inr(bal_m)
                        raw_phone = mc.get("phone")
                        query_parsed_cands.append(
                            {
                                "id": cid_m,
                                "name": str(mc["name"]),
                                "phone": mask_phone_display(raw_phone) if raw_phone else "",
                                "balance_paise": bal_m,
                                "balance_display": bal_disp,
                            }
                        )
                    query_disambig_token = sign_disambiguation_token(
                        secret=self.auth_config.auth_secret,
                        user_id=ctx.user_id,
                        session_id=ctx.session_id,
                        shop_id=ctx.shop_id,
                        shop_context_version=ctx.shop_context_version,
                        transcript=payload.transcript,
                        language=payload.language,
                        candidate_ids=[c["id"] for c in query_parsed_cands],
                    )

                parsed_query_dict: dict = {
                    "query_intent": q_res.query_intent,
                    "matched_customer_id": q_res.customer_ids[0] if len(q_res.customer_ids) == 1 else None,
                }
                if query_parsed_cands:
                    parsed_query_dict["candidate_customers"] = query_parsed_cands

                return R3VoiceParseOut(
                    shop_id=ctx.shop_id,
                    shop_context_version=ctx.shop_context_version,
                    intent=q_res.query_intent,
                    confidence=0.95,
                    language_detected=payload.language,
                    transcript=payload.transcript,
                    parsed=parsed_query_dict,
                    assistant_reply=q_res.text_reply,
                    spoken_reply=q_res.spoken_reply,
                    can_commit=False,
                    confirmation_prompt=None,
                    confirmation_token=None,
                    client_tx_id=None,
                    disambiguation_token=query_disambig_token,
                    current_balance_paise=q_res.amount_paise,
                    projected_balance_paise=None,
                    history_transactions=q_res.transactions,
                    query_result=q_res,
                    context_token=next_ctx_tok,
                    conversation_context=next_ctx_sum,
                    context_expired=context_expired,
                    context_invalidated=context_invalidated,
                    used_context=q_res.used_context,
                )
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

            ctx_mut_cust, ctx_mut_err = resolve_contextual_mutation(
                payload.transcript, rows, verified_ctx
            )
            if ctx_mut_err is not None:
                clar_reason = (
                    "context_expired"
                    if context_expired and ctx_mut_err == "missing_customer_context"
                    else ctx_mut_err
                )
                clar_res = build_clarification_result(payload.language, clar_reason)
                return R3VoiceParseOut(
                    shop_id=ctx.shop_id,
                    shop_context_version=ctx.shop_context_version,
                    intent="CLARIFICATION_NEEDED",
                    confidence=0.9,
                    language_detected=payload.language,
                    transcript=payload.transcript,
                    parsed={"query_intent": "CLARIFICATION_NEEDED", "matched_customer_id": None},
                    assistant_reply=clar_res.text_reply,
                    spoken_reply=clar_res.spoken_reply,
                    can_commit=False,
                    confirmation_prompt=None,
                    confirmation_token=None,
                    client_tx_id=None,
                    query_result=clar_res,
                    context_expired=context_expired,
                    context_invalidated=context_invalidated,
                )

            resp = parse_voice_transcript(
                transcript=payload.transcript,
                language=payload.language,
                customer_rows=rows,
                dashboard_summary=legacy_summary,
            )

            exact_cands = [c for c in resp.candidates if c.match_reason == "exact_match"]
            if len(exact_cands) > 1:
                resp.needs_disambiguation = True
                resp.can_commit = False
                resp.requires_confirmation = False
                resp.parsed.matched_customer_id = None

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
            reply_lang = payload.language
            matched_name = resp.parsed.customer_name or "Customer"
            used_mut_context = False

            if (
                ctx_mut_cust is not None
                and matched_id is None
                and not resp.needs_disambiguation
            ):
                matched_id = int(ctx_mut_cust["id"])
                matched_name = str(ctx_mut_cust["name"])
                resp.parsed.matched_customer_id = matched_id
                resp.parsed.customer_name = matched_name
                resp.parsed.is_new_customer = False
                used_mut_context = True
                if (
                    resp.intent in (VoiceIntent.CREDIT, VoiceIntent.PAYMENT)
                    and resp.requires_confirmation
                    and resp.parsed.amount_paise is not None
                    and resp.parsed.amount_paise > 0
                ):
                    can_commit = True

            # Explicit candidate selection via signed disambiguation_token must fail closed if
            # token is invalid/expired, shop context changed, or selected customer is no longer
            # an active candidate for this command (never silently fall back to another customer).
            disambiguation_failed_closed = False
            if payload.disambiguation_token is not None:
                try:
                    disambig_payload = verify_disambiguation_token(
                        secret=self.auth_config.auth_secret,
                        token=payload.disambiguation_token,
                        expected_user_id=ctx.user_id,
                        expected_session_id=ctx.session_id,
                        expected_shop_id=ctx.shop_id,
                        expected_shop_context_version=ctx.shop_context_version,
                        expected_transcript=payload.transcript,
                        expected_language=payload.language,
                        expected_selected_customer_id=payload.selected_customer_id,
                    )
                except ConfirmationTokenError:
                    disambiguation_failed_closed = True
                else:
                    selected_cust = next(
                        (c for c in customers if c.id == payload.selected_customer_id),
                        None,
                    )
                    cand_ids = {c.id for c in resp.candidates}
                    if (
                        selected_cust is None
                        or selected_cust.id not in disambig_payload.candidate_ids
                        or selected_cust.id not in cand_ids
                    ):
                        disambiguation_failed_closed = True
                    else:
                        matched_id = selected_cust.id
                        matched_name = selected_cust.name
                        resp.parsed.matched_customer_id = selected_cust.id
                        resp.parsed.customer_name = selected_cust.name
                        resp.needs_disambiguation = False
                        if (
                            resp.intent in (VoiceIntent.CREDIT, VoiceIntent.PAYMENT)
                            and resp.parsed.amount_paise is not None
                            and resp.parsed.amount_paise > 0
                        ):
                            can_commit = True
                        elif resp.intent in (VoiceIntent.CHECK_BALANCE, VoiceIntent.CUSTOMER_HISTORY):
                            can_commit = False

                if disambiguation_failed_closed:
                    matched_id = None
                    resp.parsed.matched_customer_id = None
                    resp.needs_disambiguation = False
                    can_commit = False
                    confirmation_prompt = None
                    confirmation_token = None
                    assistant_reply = build_spoken_response("unknown_customer", reply_lang, customer_name=matched_name)
                    spoken_reply = assistant_reply

            # Passive selected_customer_id (Customer Profile -> Voice Assistant):
            # Must belong to this active shop, never override a spoken name, and never resolve ambiguity.
            if (
                not disambiguation_failed_closed
                and payload.disambiguation_token is None
                and payload.selected_customer_id is not None
                and matched_id is None
                and not resp.needs_disambiguation
                and not (resp.parsed.customer_name or "").strip()
            ):
                selected_cust = next(
                    (c for c in customers if c.id == payload.selected_customer_id),
                    None,
                )
                if selected_cust is not None:
                    matched_id = selected_cust.id
                    matched_name = selected_cust.name
                    resp.parsed.matched_customer_id = selected_cust.id
                    resp.parsed.customer_name = selected_cust.name
                    if (
                        resp.intent in (VoiceIntent.CREDIT, VoiceIntent.PAYMENT)
                        and resp.parsed.amount_paise is not None
                        and resp.parsed.amount_paise > 0
                    ):
                        can_commit = True
                    elif resp.intent in (VoiceIntent.CHECK_BALANCE, VoiceIntent.CUSTOMER_HISTORY):
                        can_commit = False

            if matched_id is None and resp.intent in (VoiceIntent.CREDIT, VoiceIntent.PAYMENT):
                can_commit = False
                confirmation_prompt = None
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
                if amount_paise > MAX_TRANSACTION_PAISE or (
                    tx_kind == "CREDIT" and bal + amount_paise > MAX_CUSTOMER_BALANCE_PAISE
                ):
                    can_commit = False
                    confirmation_prompt = None
                    assistant_reply = build_spoken_response("missing_amount", reply_lang)
                    spoken_reply = assistant_reply
                elif tx_kind == "PAYMENT" and amount_paise > bal:
                    can_commit = False
                    confirmation_prompt = None
                    assistant_reply = build_spoken_response(
                        "overpayment",
                        reply_lang,
                        customer_name=matched_name,
                        amount_paise=amount_paise,
                        balance_paise=bal,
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
                    preview_event = "credit_preview" if tx_kind == "CREDIT" else "payment_preview"
                    spoken_reply = build_spoken_response(
                        preview_event,
                        reply_lang,
                        customer_name=matched_name,
                        amount_paise=amount_paise,
                        balance_paise=bal,
                    )
                    assistant_reply = spoken_reply
                    confirmation_prompt = spoken_reply
            elif resp.intent == VoiceIntent.CREATE_CUSTOMER:
                new_cust_name = " ".join((resp.parsed.customer_name or "").strip().split())
                if matched_id is not None:
                    can_commit = False
                    confirmation_prompt = None
                    confirmation_token = None
                    spoken_reply = build_spoken_response(
                        "customer_already_exists",
                        reply_lang,
                        customer_name=matched_name,
                    )
                    assistant_reply = spoken_reply
                elif not new_cust_name:
                    can_commit = False
                    confirmation_prompt = None
                    confirmation_token = None
                    spoken_reply = build_spoken_response("ambiguous_command", reply_lang)
                    assistant_reply = spoken_reply
                else:
                    can_commit = True
                    client_tx_id = f"cust-{uuid.uuid4().hex[:16]}"
                    confirmation_token = sign_confirmation_token(
                        secret=self.auth_config.auth_secret,
                        user_id=ctx.user_id,
                        session_id=ctx.session_id,
                        shop_id=ctx.shop_id,
                        shop_context_version=ctx.shop_context_version,
                        customer_id=0,
                        tx_type="CREATE_CUSTOMER",
                        amount_paise=0,
                        client_tx_id=client_tx_id,
                        expected_balance_paise=0,
                        ttl_seconds=self.confirmation_ttl_seconds,
                        reason_hash=hash_reversal_reason(new_cust_name),
                    )
                    spoken_reply = build_spoken_response(
                        "customer_create_preview",
                        reply_lang,
                        customer_name=new_cust_name,
                    )
                    assistant_reply = spoken_reply
                    confirmation_prompt = spoken_reply
            elif resp.intent == VoiceIntent.BALANCE_QUERY and matched_id is not None:
                spoken_reply = build_spoken_response(
                    "customer_balance",
                    reply_lang,
                    customer_name=matched_name,
                    balance_paise=current_bal or 0,
                )
                assistant_reply = spoken_reply
            elif resp.intent == VoiceIntent.SHOP_SUMMARY:
                spoken_reply = build_spoken_response(
                    "shop_summary",
                    reply_lang,
                    balance_paise=summary.total_outstanding_paise,
                    count=summary.customers_with_dues_count,
                )
                assistant_reply = spoken_reply
            elif resp.intent == VoiceIntent.REMINDER_QUERY:
                manual_view = self.list_manual_reminders(ctx)
                if matched_id is not None:
                    cust_item = next(
                        (it for it in manual_view["items"] if it["customer_id"] == matched_id),
                        None,
                    )
                    if cust_item and cust_item["eligible"]:
                        spoken_reply = (
                            f"{matched_name} is eligible for a manual SMS reminder of {cust_item['current_balance_display']}. "
                            f"Open the Reminders tab to prepare and send via your phone's SMS app."
                        )
                    else:
                        reason_txt = cust_item["eligibility_reason"] if cust_item else "NOT_ELIGIBLE"
                        spoken_reply = (
                            f"{matched_name} is not currently eligible for a manual SMS reminder ({reason_txt})."
                        )
                else:
                    pending_cnt = (
                        manual_view["due_count"]
                        + manual_view["prepared_count"]
                        + manual_view["handoff_requested_count"]
                    )
                    spoken_reply = (
                        f"{manual_view['eligible_count']} customers are eligible for manual SMS reminders "
                        f"({pending_cnt} pending, total {manual_view['total_eligible_amount_display']}). "
                        f"Open the Reminders tab to review and send."
                    )
                assistant_reply = spoken_reply
                can_commit = False
                confirmation_prompt = None
                confirmation_token = None
            elif resp.intent == VoiceIntent.TRANSACTION_HISTORY and matched_id is not None:
                txs = session.scalars(
                    select(LedgerTransaction)
                    .where(
                        LedgerTransaction.shop_id == ctx.shop_id,
                        LedgerTransaction.customer_id == matched_id,
                    )
                    .order_by(desc(LedgerTransaction.created_at), desc(LedgerTransaction.id))
                    .limit(5)
                ).all()
                history_txs = [self._to_tx_out(t, customer_name=matched_name) for t in txs]
                spoken_reply = build_spoken_response(
                    "transaction_history",
                    reply_lang,
                    customer_name=matched_name,
                    balance_paise=current_bal or 0,
                    count=len(history_txs),
                )
                assistant_reply = spoken_reply
            elif resp.needs_disambiguation:
                spoken_reply = build_spoken_response(
                    "multiple_customers",
                    reply_lang,
                    customer_name=matched_name,
                )
                assistant_reply = spoken_reply
            elif resp.intent in (VoiceIntent.CREDIT, VoiceIntent.PAYMENT) and matched_id is None:
                if resp.parsed.amount_paise is None:
                    spoken_reply = build_spoken_response("missing_amount", reply_lang)
                else:
                    spoken_reply = build_spoken_response(
                        "unknown_customer",
                        reply_lang,
                        customer_name=matched_name,
                    )
                assistant_reply = spoken_reply
            elif resp.intent in (VoiceIntent.CREDIT, VoiceIntent.PAYMENT) and (resp.parsed.amount_paise is None or resp.parsed.amount_paise <= 0):
                spoken_reply = build_spoken_response("missing_amount", reply_lang)
                assistant_reply = spoken_reply
            elif resp.intent == VoiceIntent.CANCEL:
                spoken_reply = build_spoken_response("cancelled", reply_lang)
                assistant_reply = spoken_reply
            elif resp.intent == VoiceIntent.UNKNOWN:
                spoken_reply = build_spoken_response("ambiguous_command", reply_lang)
                assistant_reply = spoken_reply

            next_ctx_tok, next_ctx_sum = self._build_next_context(
                ctx=ctx,
                prev_ctx=verified_ctx,
                clear_context=payload.clear_context,
                language=payload.language,
                customer_id=matched_id,
                customer_name=matched_name if matched_id is not None else None,
                preserve_customer=True,
            )
            parsed_payload = resp.parsed.model_dump(mode="json")
            disambig_token_out: Optional[str] = None
            if resp.needs_disambiguation and resp.candidates:
                masked_cands = []
                for cand in resp.candidates:
                    cand_dict = cand.model_dump(mode="json")
                    cand_dict["phone"] = mask_phone_display(cand.phone) if cand.phone else ""
                    masked_cands.append(cand_dict)
                parsed_payload["candidate_customers"] = masked_cands
                disambig_token_out = sign_disambiguation_token(
                    secret=self.auth_config.auth_secret,
                    user_id=ctx.user_id,
                    session_id=ctx.session_id,
                    shop_id=ctx.shop_id,
                    shop_context_version=ctx.shop_context_version,
                    transcript=payload.transcript,
                    language=payload.language,
                    candidate_ids=[c.id for c in resp.candidates],
                )

            return R3VoiceParseOut(
                shop_id=ctx.shop_id,
                shop_context_version=ctx.shop_context_version,
                intent=resp.intent.value,
                confidence=resp.confidence,
                language_detected=resp.parsed.language_detected,
                transcript=resp.raw_transcript,
                parsed=parsed_payload,
                assistant_reply=assistant_reply,
                spoken_reply=spoken_reply,
                can_commit=can_commit,
                confirmation_prompt=confirmation_prompt,
                confirmation_token=confirmation_token,
                disambiguation_token=disambig_token_out,
                client_tx_id=client_tx_id,
                current_balance_paise=current_bal,
                projected_balance_paise=projected_bal,
                history_transactions=history_txs,
                context_token=next_ctx_tok,
                conversation_context=next_ctx_sum,
                context_expired=context_expired,
                context_invalidated=context_invalidated,
                used_context=used_mut_context,
            )
        finally:
            session.close()

    def get_reminder_settings(self, ctx: ShopContext) -> R3ReminderSettingsOut:
        assert_shop_permission(ctx, PERM_REMINDER_VIEW)
        session = self.session_factory()
        try:
            shop = session.get(Shop, ctx.shop_id)
            if shop is None:
                raise R3BusinessError("Shop not found.", status_code=404)
            next_period, next_utc = compute_next_scheduled_run(
                tz_name=shop.timezone,
                time_hhmm=shop.reminder_time_local,
            )
            return R3ReminderSettingsOut(
                shop_id=shop.id,
                auto_reminders_enabled=bool(shop.auto_reminders_enabled),
                reminder_time_local=shop.reminder_time_local,
                timezone=shop.timezone,
                reminder_sms_enabled=bool(shop.reminder_sms_enabled),
                reminder_whatsapp_enabled=bool(shop.reminder_whatsapp_enabled),
                reminder_mode=shop.reminder_mode or "MANUAL_SMS",
                next_scheduled_period=next_period,
                next_scheduled_at_utc=next_utc.isoformat(),
                simulation_mode=True,
                catchup_hours=DEFAULT_CATCHUP_HOURS,
            )
        finally:
            session.close()

    def update_reminder_settings(
        self, ctx: ShopContext, payload: R3ReminderSettingsUpdate
    ) -> R3ReminderSettingsOut:
        assert_shop_permission(ctx, PERM_SETTINGS_UPDATE)
        assert_shop_permission(ctx, PERM_REMINDER_DISPATCH)
        if payload.reminder_time_local is not None:
            try:
                parse_reminder_time(payload.reminder_time_local)
            except ValueError as exc:
                raise R3BusinessError(str(exc), status_code=400) from exc
        if payload.timezone is not None:
            try:
                ZoneInfo(payload.timezone.strip())
            except ZoneInfoNotFoundError as exc:
                raise R3BusinessError("Invalid shop timezone.", status_code=400) from exc
        session = self.session_factory()
        try:
            shop = session.get(Shop, ctx.shop_id)
            if shop is None:
                raise R3BusinessError("Shop not found.", status_code=404)
            if payload.auto_reminders_enabled is not None:
                shop.auto_reminders_enabled = bool(payload.auto_reminders_enabled)
            if payload.reminder_time_local is not None:
                shop.reminder_time_local = payload.reminder_time_local.strip()
            if payload.timezone is not None:
                shop.timezone = payload.timezone.strip()
            if payload.reminder_sms_enabled is not None:
                shop.reminder_sms_enabled = bool(payload.reminder_sms_enabled)
            if payload.reminder_whatsapp_enabled is not None:
                shop.reminder_whatsapp_enabled = bool(payload.reminder_whatsapp_enabled)
            if payload.reminder_mode is not None:
                shop.reminder_mode = payload.reminder_mode
            shop.updated_at = utc_now()
            self._log_audit(
                session,
                shop_id=ctx.shop_id,
                actor_user_id=ctx.user_id,
                action="REMINDER_SETTINGS_UPDATED",
                entity_type="shop",
                entity_id=str(shop.id),
                metadata={
                    "auto_reminders_enabled": shop.auto_reminders_enabled,
                    "reminder_time_local": shop.reminder_time_local,
                    "reminder_sms_enabled": shop.reminder_sms_enabled,
                    "reminder_whatsapp_enabled": shop.reminder_whatsapp_enabled,
                    "reminder_mode": shop.reminder_mode,
                },
            )
            session.commit()
            next_period, next_utc = compute_next_scheduled_run(
                tz_name=shop.timezone,
                time_hhmm=shop.reminder_time_local,
            )
            return R3ReminderSettingsOut(
                shop_id=shop.id,
                auto_reminders_enabled=bool(shop.auto_reminders_enabled),
                reminder_time_local=shop.reminder_time_local,
                timezone=shop.timezone,
                reminder_sms_enabled=bool(shop.reminder_sms_enabled),
                reminder_whatsapp_enabled=bool(shop.reminder_whatsapp_enabled),
                reminder_mode=shop.reminder_mode or "MANUAL_SMS",
                next_scheduled_period=next_period,
                next_scheduled_at_utc=next_utc.isoformat(),
                simulation_mode=True,
                catchup_hours=DEFAULT_CATCHUP_HOURS,
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def _manual_sms_svc(self) -> ManualSmsReminderService:
        return ManualSmsReminderService(self.session_factory, now_fn=utc_now)

    def list_manual_reminders(
        self,
        ctx: ShopContext,
        *,
        billing_period: Optional[str] = None,
        status: Optional[str] = None,
        q: Optional[str] = None,
    ) -> dict:
        try:
            return self._manual_sms_svc().list_manual_reminders(
                ctx, billing_period=billing_period, status=status, q=q
            )
        except ManualSmsError as exc:
            raise R3BusinessError(exc.detail, status_code=exc.status_code) from exc

    def catchup_manual_reminders(
        self, ctx: ShopContext, *, billing_period: Optional[str] = None
    ) -> dict:
        try:
            return self._manual_sms_svc().catchup_manual_reminders(
                ctx, billing_period=billing_period
            )
        except ManualSmsError as exc:
            raise R3BusinessError(exc.detail, status_code=exc.status_code) from exc

    def prepare_manual_reminder(
        self,
        ctx: ShopContext,
        customer_id: int,
        *,
        billing_period: Optional[str] = None,
        custom_message: Optional[str] = None,
    ) -> dict:
        try:
            return self._manual_sms_svc().prepare_manual_reminder(
                ctx, customer_id, billing_period=billing_period, custom_message=custom_message
            )
        except ManualSmsError as exc:
            raise R3BusinessError(exc.detail, status_code=exc.status_code) from exc

    def authorize_manual_copy(
        self,
        ctx: ShopContext,
        log_id: int,
        *,
        expected_balance_paise: Optional[int] = None,
        expected_message_text: Optional[str] = None,
    ) -> dict:
        try:
            return self._manual_sms_svc().authorize_manual_copy(
                ctx,
                log_id,
                expected_balance_paise=expected_balance_paise,
                expected_message_text=expected_message_text,
            )
        except ManualSmsError as exc:
            raise R3BusinessError(exc.detail, status_code=exc.status_code) from exc

    def request_manual_handoff(
        self,
        ctx: ShopContext,
        log_id: int,
        *,
        expected_balance_paise: Optional[int] = None,
        expected_message_text: Optional[str] = None,
    ) -> dict:
        try:
            return self._manual_sms_svc().request_manual_handoff(
                ctx,
                log_id,
                expected_balance_paise=expected_balance_paise,
                expected_message_text=expected_message_text,
            )
        except ManualSmsError as exc:
            raise R3BusinessError(exc.detail, status_code=exc.status_code) from exc

    def mark_manual_sent(self, ctx: ShopContext, log_id: int) -> dict:
        try:
            return self._manual_sms_svc().mark_manual_sent(ctx, log_id)
        except ManualSmsError as exc:
            raise R3BusinessError(exc.detail, status_code=exc.status_code) from exc

    def skip_or_cancel_manual_reminder(
        self, ctx: ShopContext, log_id: int, *, action: str = "SKIP", reason: str = ""
    ) -> dict:
        try:
            return self._manual_sms_svc().skip_or_cancel_manual_reminder(
                ctx, log_id, action=action, reason=reason
            )
        except ManualSmsError as exc:
            raise R3BusinessError(exc.detail, status_code=exc.status_code) from exc

    def get_reminder_monthly_summary(
        self, ctx: ShopContext, *, billing_period: Optional[str] = None
    ) -> R3ReminderMonthlySummaryOut:
        assert_shop_permission(ctx, PERM_REMINDER_VIEW)
        period = (billing_period or "").strip() or _current_billing_period(ctx.timezone)
        previews = self.get_reminder_previews(ctx)
        elig_custs = [p for p in previews if p.eligible_sms or p.eligible_whatsapp]
        elig_sms = sum(1 for p in previews if p.eligible_sms)
        elig_wa = sum(1 for p in previews if p.eligible_whatsapp)
        total_bal = sum(p.balance_paise for p in elig_custs)

        session = self.session_factory()
        try:
            logs = session.scalars(
                select(ReminderDeliveryLog).where(
                    ReminderDeliveryLog.shop_id == ctx.shop_id,
                    ReminderDeliveryLog.billing_period == period,
                    ReminderDeliveryLog.delivery_namespace == SIMULATION_NAMESPACE,
                )
            ).all()
            sim_c = sum(1 for l in logs if l.status == "SIMULATED")
            pend_c = sum(1 for l in logs if l.status in ("PENDING", "PROCESSING", "QUEUED"))
            retry_c = sum(1 for l in logs if l.status == "RETRY_PENDING")
            fail_c = sum(1 for l in logs if l.status in ("FAILED", "FAILED_PERMANENT"))
            skip_c = sum(1 for l in logs if l.status in ("SKIPPED", "CANCELLED"))
            return R3ReminderMonthlySummaryOut(
                billing_period=period,
                eligible_customers_count=len(elig_custs),
                eligible_sms_jobs_count=elig_sms,
                eligible_whatsapp_jobs_count=elig_wa,
                total_eligible_outstanding_paise=total_bal,
                total_eligible_outstanding_display=format_inr(total_bal),
                simulated_count=sim_c,
                pending_count=pend_c,
                retry_pending_count=retry_c,
                failed_count=fail_c,
                skipped_or_cancelled_count=skip_c,
                is_simulated=True,
            )
        finally:
            session.close()

    def get_reminder_previews(self, ctx: ShopContext) -> list[R3ReminderPreviewItemOut]:
        assert_shop_permission(ctx, PERM_REMINDER_VIEW)
        session = self.session_factory()
        try:
            shop = session.get(Shop, ctx.shop_id)
            if shop is None:
                raise R3BusinessError("Shop not found.", status_code=404)
            customers = session.scalars(
                select(Customer).where(
                    Customer.shop_id == ctx.shop_id,
                    Customer.is_archived.is_(False),
                )
            ).all()
            cids = [c.id for c in customers]
            balances = self._compute_shop_balances(session, shop_id=ctx.shop_id, customer_ids=cids)
            consent_rows = {
                (r.customer_id, r.channel): r
                for r in session.scalars(
                    select(CustomerConsent).where(CustomerConsent.shop_id == ctx.shop_id)
                ).all()
            }
            previews: list[R3ReminderPreviewItemOut] = []
            for c in customers:
                bal = balances.get(c.id, 0)
                if bal <= 0:
                    continue
                wa_c = consent_rows.get((c.id, "WHATSAPP"))
                sms_c = consent_rows.get((c.id, "SMS"))
                wa_el = evaluate_customer_channel_eligibility(
                    shop=shop, customer=c, channel="WHATSAPP", balance_paise=bal, consent=wa_c
                )
                sms_el = evaluate_customer_channel_eligibility(
                    shop=shop, customer=c, channel="SMS", balance_paise=bal, consent=sms_c
                )
                wa_msg = render_reminder_message(
                    channel="WHATSAPP",
                    customer_name=c.name,
                    shop_name=shop.name,
                    balance_paise=bal,
                    customer_language=c.preferred_language,
                    shop_default_language=shop.default_language,
                ).text
                sms_msg = render_reminder_message(
                    channel="SMS",
                    customer_name=c.name,
                    shop_name=shop.name,
                    balance_paise=bal,
                    customer_language=c.preferred_language,
                    shop_default_language=shop.default_language,
                ).text
                previews.append(
                    R3ReminderPreviewItemOut(
                        customer_id=c.id,
                        customer_name=c.name,
                        phone=c.phone or "",
                        masked_phone=mask_phone_display(c.phone),
                        preferred_language=c.preferred_language,
                        balance_paise=bal,
                        balance_display=format_inr(bal),
                        whatsapp_opted_in=bool(wa_c and wa_c.is_consented),
                        sms_opted_in=bool(sms_c and sms_c.is_consented),
                        eligible_whatsapp=wa_el.eligible,
                        eligible_sms=sms_el.eligible,
                        whatsapp_reason=wa_el.reason,
                        sms_reason=sms_el.reason,
                        message_text=wa_msg,
                        sms_message_text=sms_msg,
                    )
                )
            previews.sort(key=lambda p: (-p.balance_paise, p.customer_name.lower()))
            return previews
        finally:
            session.close()

    def dispatch_reminders(
        self, ctx: ShopContext, payload: R3ReminderDispatchRequest
    ) -> R3ReminderDispatchOut:
        assert_shop_permission(ctx, PERM_REMINDER_DISPATCH)
        billing_period = (payload.billing_period or "").strip() or _current_billing_period(ctx.timezone)
        if not re.match(r"^\d{4}-(0[1-9]|1[0-2])$", billing_period):
            raise R3BusinessError("billing_period must be in YYYY-MM format.", status_code=400)
        yr, mo = int(billing_period[:4]), int(billing_period[5:7])
        _, sched_utc = compute_month_schedule_utc(yr, mo, tz_name=ctx.timezone)

        session = self.session_factory()
        try:
            if payload.customer_ids is not None:
                for cid in payload.customer_ids:
                    cust = self._get_scoped_customer(session, shop_id=ctx.shop_id, customer_id=cid)
                    if cust.is_archived:
                        raise R3BusinessError("Archived customer cannot receive reminders.", status_code=400)
        finally:
            session.close()

        rem_engine = MonthlyReminderEngine(self.session_factory)
        job_id, _ = rem_engine.enqueue_shop_period(
            shop_id=ctx.shop_id,
            billing_period=billing_period,
            scheduled_at_utc=sched_utc,
            channels=(payload.channel,),
            customer_ids=payload.customer_ids,
            require_shop_auto_enabled=False,
            actor_user_id=ctx.user_id,
            processing_origin="MANUAL",
            delivery_namespace=SIMULATION_NAMESPACE,
        )
        claimed = rem_engine.claim_due_logs(
            limit=200,
            shop_id=ctx.shop_id,
            billing_period=billing_period,
            channel=payload.channel,
            customer_ids=payload.customer_ids,
            delivery_namespace=SIMULATION_NAMESPACE,
            processing_origin="MANUAL",
        )
        for log_id, tok in claimed:
            rem_engine.process_claimed_log(
                log_id=log_id,
                claim_token=tok,
                require_shop_auto_enabled=False,
                actor_user_id=ctx.user_id,
            )

        session = self.session_factory()
        try:
            logs_stmt = select(ReminderDeliveryLog).where(
                ReminderDeliveryLog.shop_id == ctx.shop_id,
                ReminderDeliveryLog.billing_period == billing_period,
                ReminderDeliveryLog.channel == payload.channel,
                ReminderDeliveryLog.delivery_namespace == SIMULATION_NAMESPACE,
            )
            if payload.customer_ids is not None:
                logs_stmt = logs_stmt.where(ReminderDeliveryLog.customer_id.in_(payload.customer_ids))
            logs = session.scalars(logs_stmt).all()
            names = {
                c.id: c.name
                for c in session.scalars(select(Customer).where(Customer.shop_id == ctx.shop_id)).all()
            }
            sent_count = sum(1 for l in logs if l.status == "SIMULATED")
            db_skipped = sum(1 for l in logs if l.status in ("SKIPPED", "CANCELLED"))
            logged_cids = {l.customer_id for l in logs}
            all_custs = session.scalars(
                select(Customer).where(
                    Customer.shop_id == ctx.shop_id,
                    Customer.is_archived.is_(False),
                )
            ).all()
            if payload.customer_ids is not None:
                id_set = set(payload.customer_ids)
                all_custs = [c for c in all_custs if c.id in id_set]
            bal_map = self._compute_shop_balances(
                session, shop_id=ctx.shop_id, customer_ids=[c.id for c in all_custs]
            )
            manual_skipped = sum(
                1 for c in all_custs if c.id not in logged_cids and bal_map.get(c.id, 0) > 0
            )
            skipped_count = db_skipped + manual_skipped
            items = [
                {
                    "customer_id": l.customer_id,
                    "customer_name": names.get(l.customer_id, "Customer"),
                    "balance_display": format_inr(l.processed_amount_paise or l.planned_amount_paise or 0),
                    "channel": l.channel,
                    "status": l.status,
                    "message_text": l.message_text,
                }
                for l in logs
            ]
            return R3ReminderDispatchOut(
                job_id=job_id or 0,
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
        finally:
            session.close()

    def retry_reminder_log(self, ctx: ShopContext, log_id: int) -> R3ReminderLogOut:
        assert_shop_permission(ctx, PERM_REMINDER_DISPATCH)
        session = self.session_factory()
        try:
            log_row = session.scalar(
                select(ReminderDeliveryLog).where(
                    ReminderDeliveryLog.id == log_id,
                    ReminderDeliveryLog.shop_id == ctx.shop_id,
                )
            )
            if log_row is None:
                raise R3BusinessError("Reminder log not found in this shop.", status_code=404)
            if log_row.delivery_namespace != SIMULATION_NAMESPACE:
                raise R3BusinessError(
                    "Simulation retry endpoint cannot process TEST or LIVE records.",
                    status_code=400,
                )
            if log_row.status in ("SIMULATED", "TEST_COMPLETED", "PROVIDER_ACCEPTED", "SENT", "DELIVERED", "READ"):
                raise R3BusinessError("Completed reminders cannot be retried.", status_code=400)
            if log_row.status == "DELIVERY_UNKNOWN":
                raise R3BusinessError(
                    "Ambiguous provider delivery cannot be blindly retried; wait for webhook reconciliation.",
                    status_code=409,
                )
            if log_row.status == "FAILED_PERMANENT" or log_row.attempt_count >= MAX_REMINDER_ATTEMPTS:
                raise R3BusinessError("Permanent failure cannot be retried.", status_code=400)
            if log_row.status not in ("RETRY_PENDING", "FAILED", "PENDING"):
                raise R3BusinessError("Reminder is not in a retryable state.", status_code=400)
            tok = uuid.uuid4().hex
            log_row.status = "PROCESSING"
            log_row.claim_token = tok
            log_row.lease_expires_at = utc_now() + timedelta(seconds=120)
            log_row.updated_at = utc_now()
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

        rem_engine = MonthlyReminderEngine(self.session_factory)
        rem_engine.process_claimed_log(
            log_id=log_id,
            claim_token=tok,
            require_shop_auto_enabled=False,
            actor_user_id=ctx.user_id,
        )
        rows = self.list_reminder_logs(ctx, limit=200)
        found = next((r for r in rows if r.id == log_id), None)
        if found is None:
            raise R3BusinessError("Reminder log not found after retry.", status_code=404)
        return found

    def list_reminder_logs(
        self,
        ctx: ShopContext,
        *,
        limit: int = 50,
        billing_period: Optional[str] = None,
        channel: Optional[str] = None,
        status_filter: Optional[str] = None,
        customer_id: Optional[int] = None,
    ) -> list[R3ReminderLogOut]:
        assert_shop_permission(ctx, PERM_REMINDER_VIEW)
        session = self.session_factory()
        try:
            stmt = select(ReminderDeliveryLog).where(ReminderDeliveryLog.shop_id == ctx.shop_id)
            if billing_period:
                stmt = stmt.where(ReminderDeliveryLog.billing_period == billing_period.strip())
            if channel:
                stmt = stmt.where(ReminderDeliveryLog.channel == channel.strip().upper())
            if status_filter:
                stmt = stmt.where(ReminderDeliveryLog.status == status_filter.strip().upper())
            if customer_id is not None:
                stmt = stmt.where(ReminderDeliveryLog.customer_id == customer_id)
            logs = session.scalars(
                stmt.order_by(desc(ReminderDeliveryLog.created_at), desc(ReminderDeliveryLog.id)).limit(limit)
            ).all()
            custs = {
                c.id: c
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
                    customer_name=custs[row.customer_id].name if row.customer_id in custs else "Customer",
                    masked_phone=mask_phone_display(
                        row.recipient_phone or (custs[row.customer_id].phone if row.customer_id in custs else "")
                    ),
                    billing_period=row.billing_period,
                    channel=row.channel,
                    delivery_namespace=row.delivery_namespace,
                    processing_origin=getattr(row, "processing_origin", "MANUAL") or "MANUAL",
                    consent_revision=int(getattr(row, "consent_revision", 1) or 1),
                    status=row.status,
                    attempt_count=int(row.attempt_count),
                    next_retry_at=_ensure_utc(row.next_retry_at).isoformat() if row.next_retry_at else None,
                    last_attempt_at=_ensure_utc(row.last_attempt_at).isoformat() if row.last_attempt_at else None,
                    completed_at=_ensure_utc(row.completed_at).isoformat() if row.completed_at else None,
                    error_message=row.error_message,
                    eligibility_reason=row.eligibility_reason,
                    planned_amount_paise=row.planned_amount_paise,
                    processed_amount_paise=row.processed_amount_paise,
                    message_language=row.message_language,
                    template_version=row.template_version,
                    provider_name=getattr(row, "provider_name", None),
                    provider_message_id=row.provider_message_id,
                    outcome_code=getattr(row, "outcome_code", None),
                    is_simulated=bool(row.is_simulated),
                    message_text=row.message_text,
                    created_at=_ensure_utc(row.created_at).isoformat(),
                )
                for row in logs
            ]
        finally:
            session.close()

    def get_reminder_provider_readiness(self, ctx: ShopContext) -> dict[str, Any]:
        assert_shop_permission(ctx, PERM_REMINDER_VIEW)
        from backend.modules.r3_reminders.config import validate_provider_readiness

        return validate_provider_readiness()

    def list_reminder_attempts(
        self,
        ctx: ShopContext,
        *,
        delivery_log_id: Optional[int] = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        assert_shop_permission(ctx, PERM_REMINDER_VIEW)
        session = self.session_factory()
        try:
            stmt = select(ReminderDeliveryAttempt).where(
                ReminderDeliveryAttempt.shop_id == ctx.shop_id
            )
            if delivery_log_id is not None:
                stmt = stmt.where(ReminderDeliveryAttempt.log_id == delivery_log_id)
            rows = session.scalars(
                stmt.order_by(desc(ReminderDeliveryAttempt.id)).limit(limit)
            ).all()
            return [
                {
                    "id": r.id,
                    "log_id": r.log_id,
                    "shop_id": r.shop_id,
                    "channel": r.channel,
                    "delivery_namespace": r.delivery_namespace,
                    "attempt_id": r.attempt_id,
                    "attempt_number": int(r.attempt_number),
                    "provider_name": r.provider_name,
                    "status": r.status,
                    "provider_message_id": r.provider_message_id,
                    "outcome_code": r.outcome_code,
                    "retryable": bool(r.retryable),
                    "started_at": _ensure_utc(r.started_at).isoformat(),
                    "completed_at": _ensure_utc(r.completed_at).isoformat() if r.completed_at else None,
                }
                for r in rows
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


