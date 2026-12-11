"""Phase 16 read-only Financial Reports, Analytics, and Export service."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable, Optional

from sqlalchemy import and_, desc, func, or_, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, aliased, sessionmaker

from backend.auth.dependencies import ShopContext
from backend.auth.permissions import (
    PERM_REPORT_EXPORT,
    PERM_REPORT_VIEW,
    has_shop_permission,
)
from backend.db.models import (
    AuthSession,
    Customer,
    LedgerTransaction,
    Shop,
    ShopMembership,
    User,
    utc_now,
)
from backend.models import ensure_js_safe_aggregate
from backend.modules.r3_reminders.config import get_messaging_provider_config
from backend.modules.r3_reminders.eligibility import mask_phone_display

from .date_ranges import ReportDateError, ResolvedDateWindow, resolve_report_window
from .exports import (
    MAX_EXPORT_ROWS,
    ReportExportLimitError,
    build_csv_bytes,
    paise_to_decimal_str,
    safe_export_filename,
)
from .financial_aggregates import (
    CustomerAggregateRow,
    begin_consistent_read_snapshot,
    build_trend_buckets,
    classify_activity_bucket,
    compute_pct_change,
    compute_ratio_pct,
    fetch_customer_aggregates,
    fetch_period_totals,
    fetch_reminder_analytics,
)
from .schemas import (
    BalanceBandOut,
    ComparisonMetricOut,
    CustomerRankingItemOut,
    CustomerRankingsOut,
    CustomerReportItemOut,
    OverviewMetricsOut,
    ReminderChannelNamespaceBreakdownOut,
    ReportMetadataOut,
    ReportsBalanceDistributionOut,
    ReportsComparisonOut,
    ReportsCustomersOut,
    ReportsOverviewOut,
    ReportsRemindersOut,
    ReportsTransactionsOut,
    ReportsTrendsOut,
    TransactionReportItemOut,
    TrendBucketOut,
)


class R3ReportError(Exception):
    def __init__(self, detail: str, *, status_code: int = 400) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def _utc_iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    return dt.isoformat()


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class R3ReportsService:
    """Authoritative, read-only, shop-scoped financial reporting service."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        now_fn: Callable[[], datetime] = utc_now,
    ) -> None:
        self.session_factory = session_factory
        self._now = now_fn

    def _load_shop_and_window(
        self,
        session: Session,
        ctx: ShopContext,
        *,
        permission: str = PERM_REPORT_VIEW,
        preset: str = "this_month",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        granularity: Optional[str] = None,
    ) -> tuple[Shop, ResolvedDateWindow]:
        """Revalidate user, session, shop context, membership, and live role inside the reporting transaction."""
        now = _as_utc(self._now())
        user = session.get(User, ctx.user_id)
        if user is None or user.status != "ACTIVE":
            raise R3ReportError("Authenticated user is no longer active.", status_code=401)

        auth_sess = session.get(AuthSession, ctx.session_id)
        if (
            auth_sess is None
            or auth_sess.user_id != ctx.user_id
            or auth_sess.revoked_at is not None
            or _as_utc(auth_sess.expires_at) <= now
        ):
            raise R3ReportError("Authentication session has expired or been revoked.", status_code=401)
        if auth_sess.active_shop_id != ctx.shop_id or int(auth_sess.shop_context_version) != int(ctx.shop_context_version):
            raise R3ReportError("Active shop context changed. Refresh and retry.", status_code=409)

        membership = session.scalar(
            select(ShopMembership).where(
                ShopMembership.user_id == ctx.user_id,
                ShopMembership.shop_id == ctx.shop_id,
                ShopMembership.status == "ACTIVE",
            )
        )
        if membership is None:
            raise R3ReportError("Shop membership is no longer active.", status_code=403)
        if not has_shop_permission(membership.role, permission):
            raise R3ReportError(
                f"Role '{membership.role}' is not authorized for '{permission}'.",
                status_code=403,
            )

        shop = session.get(Shop, ctx.shop_id)
        if shop is None or shop.status != "ACTIVE":
            raise R3ReportError("Active shop not found.", status_code=404)

        try:
            win = resolve_report_window(
                preset=preset,
                start_date_str=start_date,
                end_date_str=end_date,
                granularity=granularity,
                timezone_name=shop.timezone or "Asia/Kolkata",
                now_utc=now,
            )
        except ReportDateError as exc:
            raise R3ReportError(exc.detail, status_code=exc.status_code) from exc
        return shop, win

    def _metadata(self, report_type: str, shop: Shop, win: ResolvedDateWindow) -> ReportMetadataOut:
        return ReportMetadataOut(
            report_type=report_type,
            shop_id=shop.id,
            shop_name=shop.name,
            timezone=win.timezone_name,
            preset=win.preset,
            start_date=win.start_date.isoformat(),
            end_date=win.end_date.isoformat(),
            start_utc=win.start_utc.isoformat(),
            effective_end_utc=win.effective_end_utc.isoformat(),
            report_as_of_utc=win.snapshot_as_of_utc.isoformat(),
            is_partial_current_period=win.is_partial_current_period,
            granularity=win.granularity,
        )

    def _build_comparison(
        self,
        session: Session,
        *,
        report_type: str,
        shop: Shop,
        win: ResolvedDateWindow,
        cur_gc: int,
        cur_gp: int,
        cur_net_c: int,
        cur_net_p: int,
        cur_closing: int,
        cur_opening: int,
    ) -> ReportsComparisonOut:
        p_gc, p_gp, p_cr, p_pr = fetch_period_totals(
            session,
            shop_id=shop.id,
            start_utc=win.prev_start_utc,
            end_utc=win.prev_end_utc_exclusive,
        )
        p_net_c = p_gc - p_cr
        p_net_p = p_gp - p_pr
        if win.prev_end_utc_exclusive == win.start_utc:
            p_closing = cur_opening
        else:
            aggs_prev = self._safe_fetch_aggs(
                session,
                shop_id=shop.id,
                start_utc=win.prev_start_utc,
                effective_end_utc=win.prev_end_utc_exclusive,
                snapshot_as_of_utc=win.prev_end_utc_exclusive,
            )
            p_closing = sum(a.closing_balance_paise for a in aggs_prev)

        pairs = [
            ("gross_credit", cur_gc, p_gc),
            ("gross_repayments", cur_gp, p_gp),
            ("net_credit", cur_net_c, p_net_c),
            ("net_repayments", cur_net_p, p_net_p),
            ("closing_balance", cur_closing, p_closing),
        ]
        metrics: list[ComparisonMetricOut] = []
        for name, cur_v, prev_v in pairs:
            pct, reason = compute_pct_change(cur_v, prev_v)
            metrics.append(
                ComparisonMetricOut(
                    metric=name,
                    current_paise=cur_v,
                    previous_paise=prev_v,
                    diff_paise=cur_v - prev_v,
                    pct_change=pct,
                    pct_unavailable_reason=reason,
                )
            )
        return ReportsComparisonOut(
            metadata=self._metadata(report_type, shop, win),
            previous_start_date=win.prev_start_date.isoformat(),
            previous_end_date=win.prev_end_date.isoformat(),
            unequal_duration=win.comparison_unequal_duration,
            comparison_note=win.comparison_note,
            metrics=metrics,
        )

    def get_overview(
        self,
        ctx: ShopContext,
        *,
        preset: str = "this_month",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        granularity: Optional[str] = None,
    ) -> ReportsOverviewOut:
        session = self.session_factory()
        try:
            begin_consistent_read_snapshot(session)
            shop, win = self._load_shop_and_window(
                session,
                ctx,
                permission=PERM_REPORT_VIEW,
                preset=preset,
                start_date=start_date,
                end_date=end_date,
                granularity=granularity,
            )
            aggs = self._safe_fetch_aggs(
                session,
                shop_id=shop.id,
                start_utc=win.start_utc,
                effective_end_utc=win.effective_end_utc,
                snapshot_as_of_utc=win.snapshot_as_of_utc,
            )
            cur_out = sum(a.current_outstanding_paise for a in aggs)
            open_b = sum(a.opening_balance_paise for a in aggs)
            gc = sum(a.gross_credit_paise for a in aggs)
            gp = sum(a.gross_repayments_paise for a in aggs)
            cr = sum(a.credit_reversals_paise for a in aggs)
            pr = sum(a.payment_reversals_paise for a in aggs)
            net_c = gc - cr
            net_p = gp - pr
            net_m = net_c - net_p
            close_b = open_b + net_m
            tx_cnt = sum(a.period_tx_count for a in aggs)

            active_cnt = sum(1 for a in aggs if not a.is_archived)
            out_cust_cnt = sum(1 for a in aggs if a.current_outstanding_paise > 0)
            settled_cnt = sum(1 for a in aggs if a.current_outstanding_paise == 0)
            arch_out_cnt = sum(1 for a in aggs if a.is_archived and a.current_outstanding_paise > 0)

            comp = self._build_comparison(
                session,
                report_type="comparison",
                shop=shop,
                win=win,
                cur_gc=gc,
                cur_gp=gp,
                cur_net_c=net_c,
                cur_net_p=net_p,
                cur_closing=close_b,
                cur_opening=open_b,
            )
            try:
                for val, lbl in (
                    (cur_out, "Current outstanding"),
                    (open_b, "Opening balance"),
                    (close_b, "Closing balance"),
                    (gc, "Gross credit"),
                    (gp, "Gross repayments"),
                    (net_c, "Net credit"),
                    (net_p, "Net repayments"),
                    (net_m, "Net movement"),
                ):
                    ensure_js_safe_aggregate(val, lbl)
                for m in comp.metrics:
                    ensure_js_safe_aggregate(m.current_paise, f"Comparison current {m.metric}")
                    ensure_js_safe_aggregate(m.previous_paise, f"Comparison previous {m.metric}")
                    ensure_js_safe_aggregate(m.diff_paise, f"Comparison diff {m.metric}")
            except ValueError as exc:
                raise R3ReportError(str(exc), status_code=422) from exc

            return ReportsOverviewOut(
                metadata=self._metadata("overview", shop, win),
                metrics=OverviewMetricsOut(
                    current_outstanding_paise=cur_out,
                    opening_balance_paise=open_b,
                    closing_balance_paise=close_b,
                    gross_credit_paise=gc,
                    gross_repayments_paise=gp,
                    credit_reversals_paise=cr,
                    payment_reversals_paise=pr,
                    net_credit_paise=net_c,
                    net_repayments_paise=net_p,
                    net_balance_movement_paise=net_m,
                    transaction_count=tx_cnt,
                    active_customers_count=active_cnt,
                    customers_with_outstanding_count=out_cust_cnt,
                    settled_customers_count=settled_cnt,
                    archived_with_outstanding_count=arch_out_cnt,
                    collection_to_credit_ratio_pct=compute_ratio_pct(gp, gc),
                ),
                comparison=comp,
            )
        finally:
            session.close()

    def get_comparison(
        self,
        ctx: ShopContext,
        *,
        preset: str = "this_month",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        granularity: Optional[str] = None,
    ) -> ReportsComparisonOut:
        return self.get_overview(
            ctx, preset=preset, start_date=start_date, end_date=end_date, granularity=granularity
        ).comparison

    def get_trends(
        self,
        ctx: ShopContext,
        *,
        preset: str = "this_month",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        granularity: Optional[str] = None,
    ) -> ReportsTrendsOut:
        session = self.session_factory()
        try:
            begin_consistent_read_snapshot(session)
            shop, win = self._load_shop_and_window(
                session,
                ctx,
                permission=PERM_REPORT_VIEW,
                preset=preset,
                start_date=start_date,
                end_date=end_date,
                granularity=granularity,
            )
            aggs = self._safe_fetch_aggs(
                session,
                shop_id=shop.id,
                start_utc=win.start_utc,
                effective_end_utc=win.effective_end_utc,
                snapshot_as_of_utc=win.snapshot_as_of_utc,
            )
            opening_b = sum(a.opening_balance_paise for a in aggs)
            try:
                ensure_js_safe_aggregate(opening_b, "Trends opening balance")
                raw_buckets = build_trend_buckets(
                    session, shop_id=shop.id, window=win, opening_balance_paise=opening_b
                )
                buckets = [TrendBucketOut(**b) for b in raw_buckets]
                for b in buckets:
                    for val, lbl in (
                        (b.gross_credit_paise, "Trend gross credit"),
                        (b.gross_repayments_paise, "Trend gross repayments"),
                        (b.credit_reversals_paise, "Trend credit reversals"),
                        (b.payment_reversals_paise, "Trend payment reversals"),
                        (b.net_credit_paise, "Trend net credit"),
                        (b.net_repayments_paise, "Trend net repayments"),
                        (b.net_movement_paise, "Trend net movement"),
                        (b.closing_balance_paise, "Trend closing balance"),
                    ):
                        ensure_js_safe_aggregate(val, lbl)
            except ValueError as exc:
                raise R3ReportError(str(exc), status_code=422) from exc
            return ReportsTrendsOut(
                metadata=self._metadata("trends", shop, win),
                buckets=buckets,
            )
        finally:
            session.close()

    def _safe_fetch_aggs(self, session: Session, **kwargs) -> list[CustomerAggregateRow]:
        try:
            return fetch_customer_aggregates(session, **kwargs)
        except OperationalError as exc:
            if "overflow" in str(exc).lower():
                raise R3ReportError(
                    "Aggregate total exceeds exact database/JavaScript integer range.",
                    status_code=422,
                ) from exc
            raise

    def _to_customer_item(
        self, a: CustomerAggregateRow, snapshot_as_of_utc: datetime
    ) -> CustomerReportItemOut:
        try:
            for val, lbl in (
                (a.opening_balance_paise, "Customer opening balance"),
                (a.gross_credit_paise, "Customer gross credit"),
                (a.gross_repayments_paise, "Customer gross repayments"),
                (a.credit_reversals_paise, "Customer credit reversals"),
                (a.payment_reversals_paise, "Customer payment reversals"),
                (a.net_movement_paise, "Customer net movement"),
                (a.closing_balance_paise, "Customer closing balance"),
                (a.current_outstanding_paise, "Customer current outstanding"),
            ):
                ensure_js_safe_aggregate(val, lbl)
        except ValueError as exc:
            raise R3ReportError(str(exc), status_code=422) from exc
        days_tx, bucket = classify_activity_bucket(
            last_tx_at=a.last_transaction_at,
            snapshot_as_of_utc=snapshot_as_of_utc,
        )
        days_pay = (
            max(0, (snapshot_as_of_utc - a.last_repayment_at).days)
            if a.last_repayment_at is not None
            else None
        )
        return CustomerReportItemOut(
            customer_id=a.customer_id,
            customer_name=a.customer_name,
            masked_phone=mask_phone_display(a.phone),
            is_archived=a.is_archived,
            existed_in_period=a.existed_in_period,
            opening_balance_paise=a.opening_balance_paise,
            gross_credit_paise=a.gross_credit_paise,
            gross_repayments_paise=a.gross_repayments_paise,
            credit_reversals_paise=a.credit_reversals_paise,
            payment_reversals_paise=a.payment_reversals_paise,
            net_movement_paise=a.net_movement_paise,
            closing_balance_paise=a.closing_balance_paise,
            current_outstanding_paise=a.current_outstanding_paise,
            period_tx_count=a.period_tx_count,
            total_credit_count=a.total_credit_count,
            total_payment_count=a.total_payment_count,
            total_reversal_count=a.total_reversal_count,
            last_transaction_at=_utc_iso(a.last_transaction_at),
            last_repayment_at=_utc_iso(a.last_repayment_at),
            days_since_last_transaction=days_tx,
            days_since_last_repayment=days_pay,
            activity_bucket=bucket,
        )

    def get_customers_report(
        self,
        ctx: ShopContext,
        *,
        preset: str = "this_month",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        granularity: Optional[str] = None,
        search: Optional[str] = None,
        balance_status: Optional[str] = None,
        archived_filter: Optional[str] = None,
        min_balance_paise: Optional[int] = None,
        max_balance_paise: Optional[int] = None,
        sort_by: str = "closing_balance",
        limit: int = 50,
        offset: int = 0,
    ) -> ReportsCustomersOut:
        session = self.session_factory()
        try:
            begin_consistent_read_snapshot(session)
            shop, win = self._load_shop_and_window(
                session,
                ctx,
                permission=PERM_REPORT_VIEW,
                preset=preset,
                start_date=start_date,
                end_date=end_date,
                granularity=granularity,
            )
            filtered = self._safe_fetch_aggs(
                session,
                shop_id=shop.id,
                start_utc=win.start_utc,
                effective_end_utc=win.effective_end_utc,
                snapshot_as_of_utc=win.snapshot_as_of_utc,
                search=search,
                balance_status=balance_status,
                archived_filter=archived_filter,
                min_balance_paise=min_balance_paise,
                max_balance_paise=max_balance_paise,
                sort_by=sort_by,
            )
            total = len(filtered)
            page = filtered[offset : offset + limit]
            return ReportsCustomersOut(
                metadata=self._metadata("customers", shop, win),
                total_count=total,
                limit=limit,
                offset=offset,
                items=[self._to_customer_item(a, win.snapshot_as_of_utc) for a in page],
            )
        finally:
            session.close()

    def get_single_customer_report(
        self,
        ctx: ShopContext,
        customer_id: int,
        *,
        preset: str = "this_month",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        granularity: Optional[str] = None,
    ) -> CustomerReportItemOut:
        session = self.session_factory()
        try:
            begin_consistent_read_snapshot(session)
            shop, win = self._load_shop_and_window(
                session,
                ctx,
                permission=PERM_REPORT_VIEW,
                preset=preset,
                start_date=start_date,
                end_date=end_date,
                granularity=granularity,
            )
            cust = session.scalar(
                select(Customer).where(Customer.id == customer_id, Customer.shop_id == shop.id)
            )
            if cust is None:
                raise R3ReportError("Customer not found in this shop.", status_code=404)
            aggs = self._safe_fetch_aggs(
                session,
                shop_id=shop.id,
                start_utc=win.start_utc,
                effective_end_utc=win.effective_end_utc,
                snapshot_as_of_utc=win.snapshot_as_of_utc,
            )
            found = next((a for a in aggs if a.customer_id == customer_id), None)
            if found is None:
                raise R3ReportError("Customer not found in this shop.", status_code=404)
            return self._to_customer_item(found, win.snapshot_as_of_utc)
        finally:
            session.close()

    def _build_ranking(
        self,
        rows: list[CustomerAggregateRow],
        value_fn: Callable[[CustomerAggregateRow], int],
        *,
        metric_unit: str = "PAISE",
        top_n: int = 10,
    ) -> list[CustomerRankingItemOut]:
        positive = [r for r in rows if value_fn(r) > 0]
        positive.sort(key=lambda r: (-value_fn(r), r.customer_name.lower(), r.customer_id))
        # Compute tie counts across ALL eligible positive records BEFORE top_n truncation
        counts: dict[int, int] = {}
        for r in positive:
            v = value_fn(r)
            counts[v] = counts.get(v, 0) + 1
        top = positive[:top_n]
        out: list[CustomerRankingItemOut] = []
        last_val: Optional[int] = None
        rank = 0
        for idx, r in enumerate(top, start=1):
            v = value_fn(r)
            if v != last_val:
                rank = idx
                last_val = v
            out.append(
                CustomerRankingItemOut(
                    rank=rank,
                    is_tied=counts[v] > 1,
                    customer_id=r.customer_id,
                    customer_name=r.customer_name,
                    is_archived=r.is_archived,
                    value_paise=v if metric_unit == "PAISE" else 0,
                    metric_value=v,
                    metric_unit=metric_unit,
                    tx_count=r.period_tx_count,
                    last_transaction_at=_utc_iso(r.last_transaction_at),
                )
            )
        return out

    def get_balance_distribution(
        self,
        ctx: ShopContext,
        *,
        preset: str = "this_month",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        granularity: Optional[str] = None,
    ) -> ReportsBalanceDistributionOut:
        session = self.session_factory()
        try:
            begin_consistent_read_snapshot(session)
            shop, win = self._load_shop_and_window(
                session,
                ctx,
                permission=PERM_REPORT_VIEW,
                preset=preset,
                start_date=start_date,
                end_date=end_date,
                granularity=granularity,
            )
            aggs = self._safe_fetch_aggs(
                session,
                shop_id=shop.id,
                start_utc=win.start_utc,
                effective_end_utc=win.effective_end_utc,
                snapshot_as_of_utc=win.snapshot_as_of_utc,
            )
            band_defs = [
                ("NEGATIVE", "Negative (Legacy Advance)", lambda b: b < 0),
                ("ZERO", "₹0 (Settled)", lambda b: b == 0),
                ("UP_TO_1000", "₹0.01 – ₹1,000", lambda b: 1 <= b <= 100_000),
                ("1000_TO_5000", "₹1,000.01 – ₹5,000", lambda b: 100_001 <= b <= 500_000),
                ("5000_TO_10000", "₹5,000.01 – ₹10,000", lambda b: 500_001 <= b <= 1_000_000),
                ("ABOVE_10000", "Above ₹10,000", lambda b: b > 1_000_000),
            ]
            total_cust = len(aggs)
            total_pos_out = sum(max(0, a.current_outstanding_paise) for a in aggs)
            try:
                ensure_js_safe_aggregate(total_pos_out, "Total positive outstanding")
            except ValueError as exc:
                raise R3ReportError(str(exc), status_code=422) from exc
            bands: list[BalanceBandOut] = []
            for key, lbl, pred in band_defs:
                matched = [a for a in aggs if pred(a.current_outstanding_paise)]
                if key == "NEGATIVE" and not matched:
                    continue
                band_amt = sum(a.current_outstanding_paise for a in matched)
                try:
                    ensure_js_safe_aggregate(band_amt, f"Balance band {key}")
                except ValueError as exc:
                    raise R3ReportError(str(exc), status_code=422) from exc
                bands.append(
                    BalanceBandOut(
                        band_key=key,
                        label=lbl,
                        customer_count=len(matched),
                        total_outstanding_paise=band_amt,
                        pct_of_customers=compute_ratio_pct(len(matched), total_cust) or "0.00",
                        pct_of_positive_outstanding=(
                            compute_ratio_pct(band_amt, total_pos_out) if band_amt >= 0 else None
                        ),
                    )
                )

            rankings = CustomerRankingsOut(
                highest_outstanding=self._build_ranking(
                    aggs, lambda a: a.current_outstanding_paise, metric_unit="PAISE"
                ),
                highest_gross_credit=self._build_ranking(
                    aggs, lambda a: a.gross_credit_paise, metric_unit="PAISE"
                ),
                highest_gross_repayments=self._build_ranking(
                    aggs, lambda a: a.gross_repayments_paise, metric_unit="PAISE"
                ),
                most_active=self._build_ranking(
                    aggs, lambda a: a.period_tx_count, metric_unit="COUNT"
                ),
            )
            return ReportsBalanceDistributionOut(
                metadata=self._metadata("balance_distribution", shop, win),
                total_customers=total_cust,
                total_positive_outstanding_paise=total_pos_out,
                bands=bands,
                rankings=rankings,
            )
        finally:
            session.close()

    def _query_transactions(
        self,
        session: Session,
        *,
        shop_id: int,
        win: ResolvedDateWindow,
        customer_id: Optional[int] = None,
        tx_type: Optional[str] = None,
        source: Optional[str] = None,
        search: Optional[str] = None,
        limit: Optional[int] = 50,
        offset: int = 0,
    ) -> tuple[int, list[TransactionReportItemOut]]:
        if customer_id is not None:
            cust = session.scalar(
                select(Customer).where(Customer.id == customer_id, Customer.shop_id == shop_id)
            )
            if cust is None:
                raise R3ReportError("Customer not found in this shop.", status_code=404)

        target_tx = aliased(LedgerTransaction)
        filters = [
            LedgerTransaction.shop_id == shop_id,
            LedgerTransaction.created_at >= win.start_utc,
            LedgerTransaction.created_at < win.effective_end_utc,
        ]
        if customer_id is not None:
            filters.append(LedgerTransaction.customer_id == customer_id)
        if tx_type:
            clean_t = tx_type.strip().upper()
            if clean_t not in ("CREDIT", "PAYMENT", "REVERSAL"):
                raise R3ReportError(f"Unsupported tx_type filter '{tx_type}'.")
            filters.append(LedgerTransaction.tx_type == clean_t)
        if source:
            filters.append(LedgerTransaction.source == source.strip().upper())
        if search and search.strip():
            like = f"%{search.strip()}%"
            filters.append(or_(LedgerTransaction.note.ilike(like), Customer.name.ilike(like)))

        total = int(
            session.scalar(
                select(func.count(LedgerTransaction.id))
                .select_from(LedgerTransaction)
                .join(Customer, and_(Customer.id == LedgerTransaction.customer_id, Customer.shop_id == LedgerTransaction.shop_id))
                .where(*filters)
            )
            or 0
        )

        stmt = (
            select(
                LedgerTransaction.id,
                LedgerTransaction.client_tx_id,
                LedgerTransaction.customer_id,
                Customer.name,
                LedgerTransaction.tx_type,
                LedgerTransaction.amount_paise,
                LedgerTransaction.reverses_tx_id,
                target_tx.tx_type,
                LedgerTransaction.source,
                LedgerTransaction.note,
                LedgerTransaction.created_by_user_id,
                LedgerTransaction.created_at,
            )
            .select_from(LedgerTransaction)
            .join(Customer, and_(Customer.id == LedgerTransaction.customer_id, Customer.shop_id == LedgerTransaction.shop_id))
            .outerjoin(
                target_tx,
                and_(target_tx.id == LedgerTransaction.reverses_tx_id, target_tx.shop_id == LedgerTransaction.shop_id),
            )
            .where(*filters)
            .order_by(desc(LedgerTransaction.created_at), desc(LedgerTransaction.id))
        )
        if limit is not None:
            stmt = stmt.limit(limit).offset(offset)

        items: list[TransactionReportItemOut] = []
        for r in session.execute(stmt).all():
            t_kind = str(r[4])
            amt = int(r[5])
            rev_target_type = str(r[7]) if r[7] else None
            if t_kind == "CREDIT":
                signed = amt
            elif t_kind == "PAYMENT":
                signed = -amt
            elif t_kind == "REVERSAL" and rev_target_type == "CREDIT":
                signed = -amt
            elif t_kind == "REVERSAL" and rev_target_type == "PAYMENT":
                signed = amt
            else:
                signed = 0
            items.append(
                TransactionReportItemOut(
                    tx_id=int(r[0]),
                    client_tx_id=str(r[1]),
                    customer_id=int(r[2]),
                    customer_name=str(r[3]),
                    tx_type=t_kind,
                    amount_paise=amt,
                    signed_effect_paise=signed,
                    reverses_tx_id=int(r[6]) if r[6] is not None else None,
                    reverses_tx_type=rev_target_type,
                    source=str(r[8]),
                    note=str(r[9] or ""),
                    created_by_user_id=int(r[10]) if r[10] is not None else None,
                    created_at=r[11].isoformat(),
                )
            )
        return total, items

    def get_transactions_report(
        self,
        ctx: ShopContext,
        *,
        preset: str = "this_month",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        granularity: Optional[str] = None,
        customer_id: Optional[int] = None,
        tx_type: Optional[str] = None,
        source: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> ReportsTransactionsOut:
        session = self.session_factory()
        try:
            begin_consistent_read_snapshot(session)
            shop, win = self._load_shop_and_window(
                session,
                ctx,
                permission=PERM_REPORT_VIEW,
                preset=preset,
                start_date=start_date,
                end_date=end_date,
                granularity=granularity,
            )
            total, items = self._query_transactions(
                session,
                shop_id=shop.id,
                win=win,
                customer_id=customer_id,
                tx_type=tx_type,
                source=source,
                search=search,
                limit=limit,
                offset=offset,
            )
            try:
                for it in items:
                    ensure_js_safe_aggregate(it.amount_paise, "Transaction amount")
                    ensure_js_safe_aggregate(it.signed_effect_paise, "Transaction signed effect")
            except ValueError as exc:
                raise R3ReportError(str(exc), status_code=422) from exc
            return ReportsTransactionsOut(
                metadata=self._metadata("transactions", shop, win),
                total_count=total,
                limit=limit,
                offset=offset,
                items=items,
            )
        finally:
            session.close()

    def get_reminders_report(
        self,
        ctx: ShopContext,
        *,
        preset: str = "this_month",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        granularity: Optional[str] = None,
        channel: Optional[str] = None,
        delivery_namespace: Optional[str] = None,
    ) -> ReportsRemindersOut:
        session = self.session_factory()
        try:
            begin_consistent_read_snapshot(session)
            shop, win = self._load_shop_and_window(
                session,
                ctx,
                permission=PERM_REPORT_VIEW,
                preset=preset,
                start_date=start_date,
                end_date=end_date,
                granularity=granularity,
            )
            breakdowns, total_logical, total_attempts = fetch_reminder_analytics(
                session,
                shop_id=shop.id,
                start_utc=win.start_utc,
                effective_end_utc=win.effective_end_utc,
                channel=channel,
                delivery_namespace=delivery_namespace,
            )
            cfg = get_messaging_provider_config()
            return ReportsRemindersOut(
                metadata=self._metadata("reminders", shop, win),
                live_enabled=bool(cfg.is_live_allowed),
                total_logical_reminders=total_logical,
                total_attempts=total_attempts,
                breakdowns=[ReminderChannelNamespaceBreakdownOut(**b) for b in breakdowns],
            )
        finally:
            session.close()

    def export_csv(
        self,
        ctx: ShopContext,
        *,
        report_type: str,
        preset: str = "this_month",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        granularity: Optional[str] = None,
        customer_id: Optional[int] = None,
        tx_type: Optional[str] = None,
        source: Optional[str] = None,
        search: Optional[str] = None,
        balance_status: Optional[str] = None,
        archived_filter: Optional[str] = None,
        channel: Optional[str] = None,
        delivery_namespace: Optional[str] = None,
    ) -> tuple[str, bytes]:
        rt = (report_type or "").strip().lower()
        session = self.session_factory()
        try:
            begin_consistent_read_snapshot(session)
            shop, win = self._load_shop_and_window(
                session,
                ctx,
                permission=PERM_REPORT_EXPORT,
                preset=preset,
                start_date=start_date,
                end_date=end_date,
                granularity=granularity,
            )
            filename = safe_export_filename(rt, shop.id, win.start_date.isoformat(), win.end_date.isoformat())
            period_label = f"{win.start_date.isoformat()}..{win.end_date.isoformat()}"
            as_of_iso = win.snapshot_as_of_utc.isoformat()

            if rt in ("balances", "customer_activity"):
                # Bounded SQL fetch: limit=MAX_EXPORT_ROWS + 1 prevents materializing >10,000 rows
                filtered = self._safe_fetch_aggs(
                    session,
                    shop_id=shop.id,
                    start_utc=win.start_utc,
                    effective_end_utc=win.effective_end_utc,
                    snapshot_as_of_utc=win.snapshot_as_of_utc,
                    search=search,
                    balance_status=balance_status,
                    archived_filter=archived_filter,
                    limit=MAX_EXPORT_ROWS + 1,
                    offset=0,
                )
                if len(filtered) > MAX_EXPORT_ROWS:
                    raise R3ReportError(
                        f"Export exceeds maximum {MAX_EXPORT_ROWS} matching rows. Narrow your filters.",
                        status_code=400,
                    )
                headers = [
                    "Customer ID",
                    "Customer Name",
                    "Masked Phone",
                    "Status",
                    "Opening Balance (INR)",
                    "Opening Balance (Paise)",
                    "Gross Credit (INR)",
                    "Gross Repayments (INR)",
                    "Credit Reversals (INR)",
                    "Payment Reversals (INR)",
                    "Net Movement (INR)",
                    "Closing Balance (INR)",
                    "Current Outstanding (INR)",
                    "Period Tx Count",
                    "Period",
                    "Report As Of (UTC)",
                ]
                rows = [
                    [
                        a.customer_id,
                        a.customer_name,
                        mask_phone_display(a.phone),
                        "Archived" if a.is_archived else "Active",
                        paise_to_decimal_str(a.opening_balance_paise),
                        a.opening_balance_paise,
                        paise_to_decimal_str(a.gross_credit_paise),
                        paise_to_decimal_str(a.gross_repayments_paise),
                        paise_to_decimal_str(a.credit_reversals_paise),
                        paise_to_decimal_str(a.payment_reversals_paise),
                        paise_to_decimal_str(a.net_movement_paise),
                        paise_to_decimal_str(a.closing_balance_paise),
                        paise_to_decimal_str(a.current_outstanding_paise),
                        a.period_tx_count,
                        period_label,
                        as_of_iso,
                    ]
                    for a in filtered
                ]
                num_cols = frozenset({0, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13})
                return filename, build_csv_bytes(headers, rows, numeric_columns=num_cols)

            if rt == "transactions":
                total, items = self._query_transactions(
                    session,
                    shop_id=shop.id,
                    win=win,
                    customer_id=customer_id,
                    tx_type=tx_type,
                    source=source,
                    search=search,
                    limit=MAX_EXPORT_ROWS + 1,
                    offset=0,
                )
                if total > MAX_EXPORT_ROWS or len(items) > MAX_EXPORT_ROWS:
                    raise R3ReportError(
                        f"Export contains {total} rows, exceeding maximum {MAX_EXPORT_ROWS}. Narrow your date range or filters.",
                        status_code=400,
                    )
                headers = [
                    "Tx ID",
                    "Client Tx Ref",
                    "Customer ID",
                    "Customer Name",
                    "Type",
                    "Amount (INR)",
                    "Signed Effect (INR)",
                    "Signed Effect (Paise)",
                    "Reverses Tx ID",
                    "Source",
                    "Note",
                    "Timestamp (UTC)",
                    "Period",
                    "Report As Of (UTC)",
                ]
                rows = [
                    [
                        t.tx_id,
                        t.client_tx_id,
                        t.customer_id,
                        t.customer_name,
                        t.tx_type,
                        paise_to_decimal_str(t.amount_paise),
                        paise_to_decimal_str(t.signed_effect_paise),
                        t.signed_effect_paise,
                        t.reverses_tx_id if t.reverses_tx_id is not None else "",
                        t.source,
                        t.note,
                        t.created_at,
                        period_label,
                        as_of_iso,
                    ]
                    for t in items
                ]
                num_cols = frozenset({0, 2, 5, 6, 7, 8})
                return filename, build_csv_bytes(headers, rows, numeric_columns=num_cols)

            if rt == "trends":
                aggs = self._safe_fetch_aggs(
                    session,
                    shop_id=shop.id,
                    start_utc=win.start_utc,
                    effective_end_utc=win.effective_end_utc,
                    snapshot_as_of_utc=win.snapshot_as_of_utc,
                )
                open_b = sum(a.opening_balance_paise for a in aggs)
                buckets = build_trend_buckets(session, shop_id=shop.id, window=win, opening_balance_paise=open_b)
                headers = [
                    "Bucket",
                    "Start Date",
                    "End Date",
                    "Gross Credit (INR)",
                    "Gross Repayments (INR)",
                    "Credit Reversals (INR)",
                    "Payment Reversals (INR)",
                    "Net Credit (INR)",
                    "Net Repayments (INR)",
                    "Net Movement (INR)",
                    "Closing Balance (INR)",
                    "Tx Count",
                    "Period",
                    "Report As Of (UTC)",
                ]
                rows = [
                    [
                        b["bucket_key"],
                        b["start_date"],
                        b["end_date"],
                        paise_to_decimal_str(b["gross_credit_paise"]),
                        paise_to_decimal_str(b["gross_repayments_paise"]),
                        paise_to_decimal_str(b["credit_reversals_paise"]),
                        paise_to_decimal_str(b["payment_reversals_paise"]),
                        paise_to_decimal_str(b["net_credit_paise"]),
                        paise_to_decimal_str(b["net_repayments_paise"]),
                        paise_to_decimal_str(b["net_movement_paise"]),
                        paise_to_decimal_str(b["closing_balance_paise"]),
                        b["transaction_count"],
                        period_label,
                        as_of_iso,
                    ]
                    for b in buckets
                ]
                num_cols = frozenset({3, 4, 5, 6, 7, 8, 9, 10, 11})
                return filename, build_csv_bytes(headers, rows, numeric_columns=num_cols)

            if rt == "reminders":
                breakdowns, _, _ = fetch_reminder_analytics(
                    session,
                    shop_id=shop.id,
                    start_utc=win.start_utc,
                    effective_end_utc=win.effective_end_utc,
                    channel=channel,
                    delivery_namespace=delivery_namespace,
                )
                headers = [
                    "Channel",
                    "Namespace",
                    "Logical Reminders",
                    "Attempts",
                    "Simulated",
                    "Test Completed",
                    "Skipped",
                    "Cancelled",
                    "Retry Pending",
                    "Failed Permanent",
                    "Delivery Unknown",
                    "Provider Accepted",
                    "Delivered",
                    "Period",
                    "Report As Of (UTC)",
                ]
                rows = [
                    [
                        b["channel"],
                        b["delivery_namespace"],
                        b["logical_reminders_count"],
                        b["attempts_count"],
                        b["simulated_count"],
                        b["test_completed_count"],
                        b["skipped_count"],
                        b["cancelled_count"],
                        b["retry_pending_count"],
                        b["failed_permanent_count"],
                        b["delivery_unknown_count"],
                        b["provider_accepted_count"],
                        b["delivered_count"],
                        period_label,
                        as_of_iso,
                    ]
                    for b in breakdowns
                ]
                num_cols = frozenset(range(2, 13))
                return filename, build_csv_bytes(headers, rows, numeric_columns=num_cols)

            if rt == "overview":
                aggs = self._safe_fetch_aggs(
                    session,
                    shop_id=shop.id,
                    start_utc=win.start_utc,
                    effective_end_utc=win.effective_end_utc,
                    snapshot_as_of_utc=win.snapshot_as_of_utc,
                )
                cur_out = sum(a.current_outstanding_paise for a in aggs)
                open_b = sum(a.opening_balance_paise for a in aggs)
                gc = sum(a.gross_credit_paise for a in aggs)
                gp = sum(a.gross_repayments_paise for a in aggs)
                cr = sum(a.credit_reversals_paise for a in aggs)
                pr = sum(a.payment_reversals_paise for a in aggs)
                net_c = gc - cr
                net_p = gp - pr
                net_m = net_c - net_p
                close_b = open_b + net_m
                headers = ["Metric", "Amount (INR)", "Amount (Paise)", "Period", "Report As Of (UTC)"]
                rows = [
                    ["Opening Balance", paise_to_decimal_str(open_b), open_b, period_label, as_of_iso],
                    ["Gross Credit Issued", paise_to_decimal_str(gc), gc, period_label, as_of_iso],
                    ["Gross Repayments Collected", paise_to_decimal_str(gp), gp, period_label, as_of_iso],
                    ["Credit Reversals", paise_to_decimal_str(cr), cr, period_label, as_of_iso],
                    ["Payment Reversals", paise_to_decimal_str(pr), pr, period_label, as_of_iso],
                    ["Net Credit", paise_to_decimal_str(net_c), net_c, period_label, as_of_iso],
                    ["Net Repayments", paise_to_decimal_str(net_p), net_p, period_label, as_of_iso],
                    ["Net Balance Movement", paise_to_decimal_str(net_m), net_m, period_label, as_of_iso],
                    ["Closing Balance", paise_to_decimal_str(close_b), close_b, period_label, as_of_iso],
                    ["Current Shop Outstanding", paise_to_decimal_str(cur_out), cur_out, period_label, as_of_iso],
                ]
                return filename, build_csv_bytes(headers, rows, numeric_columns=frozenset({1, 2}))

            raise R3ReportError(f"Unsupported report export type '{report_type}'.")
        except ReportExportLimitError as exc:
            raise R3ReportError(str(exc), status_code=400) from exc
        finally:
            session.close()
