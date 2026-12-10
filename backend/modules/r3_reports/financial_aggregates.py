"""Database-backed integer-paise financial, trend, customer, and reminder aggregations."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional
from zoneinfo import ZoneInfo

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session, aliased

from backend.db.models import (
    Customer,
    LedgerTransaction,
    ReminderDeliveryAttempt,
    ReminderDeliveryLog,
)

from .date_ranges import ResolvedDateWindow


def _utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def begin_consistent_read_snapshot(session: Session) -> None:
    """Start a real database read snapshot (REPEATABLE READ on PG, explicit BEGIN + SELECT 1 on SQLite)."""
    dialect = session.get_bind().dialect.name
    conn = session.connection()
    if dialect == "postgresql":
        conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    elif dialect == "sqlite":
        raw = (
            getattr(conn.connection, "driver_connection", None)
            or getattr(conn.connection, "dbapi_connection", None)
            or conn.connection
        )
        if not getattr(raw, "in_transaction", False):
            conn.exec_driver_sql("BEGIN")
        # Acquire the SQLite read snapshot immediately before any concurrent writer commits
        conn.exec_driver_sql("SELECT 1")


def compute_ratio_pct(numerator: int, denominator: int) -> Optional[str]:
    """Exact Decimal percentage string (uncapped); returns None if denominator <= 0."""
    if denominator <= 0:
        return None
    pct = (Decimal(numerator) * Decimal(100)) / Decimal(denominator)
    return str(pct.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def compute_pct_change(current_val: int, previous_val: int) -> tuple[Optional[str], Optional[str]]:
    """Return (pct_change_str, unavailable_reason) using exact Decimal arithmetic."""
    if previous_val <= 0:
        return None, "Previous period baseline is zero or negative"
    pct = (Decimal(current_val - previous_val) * Decimal(100)) / Decimal(previous_val)
    return str(pct.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)), None


def classify_activity_bucket(
    *,
    last_tx_at: Optional[datetime],
    snapshot_as_of_utc: datetime,
) -> tuple[Optional[int], str]:
    if last_tx_at is None:
        return None, "NO_HISTORY"
    delta_days = max(0, (snapshot_as_of_utc - last_tx_at).days)
    if delta_days <= 7:
        return delta_days, "WITHIN_7_DAYS"
    if delta_days <= 30:
        return delta_days, "WITHIN_30_DAYS"
    return delta_days, "OVER_30_DAYS"


@dataclass(frozen=True)
class CustomerAggregateRow:
    customer_id: int
    customer_name: str
    phone: str
    is_archived: bool
    existed_in_period: bool
    opening_balance_paise: int
    gross_credit_paise: int
    gross_repayments_paise: int
    credit_reversals_paise: int
    payment_reversals_paise: int
    net_credit_paise: int
    net_repayments_paise: int
    net_movement_paise: int
    closing_balance_paise: int
    current_outstanding_paise: int
    period_tx_count: int
    total_credit_count: int
    total_payment_count: int
    total_reversal_count: int
    last_transaction_at: Optional[datetime]
    last_repayment_at: Optional[datetime]


def fetch_customer_aggregates(
    session: Session,
    *,
    shop_id: int,
    start_utc: datetime,
    effective_end_utc: datetime,
    snapshot_as_of_utc: datetime,
    search: Optional[str] = None,
    balance_status: Optional[str] = None,
    archived_filter: Optional[str] = None,
    min_balance_paise: Optional[int] = None,
    max_balance_paise: Optional[int] = None,
    sort_by: str = "closing_balance",
    limit: Optional[int] = None,
    offset: int = 0,
) -> list[CustomerAggregateRow]:
    """Compute per-customer aggregates in SQL with database-side filtering, sorting, and bounded limits."""
    target_tx = aliased(LedgerTransaction)

    signed_expr = case(
        (LedgerTransaction.tx_type == "CREDIT", LedgerTransaction.amount_paise),
        (LedgerTransaction.tx_type == "PAYMENT", -LedgerTransaction.amount_paise),
        (
            and_(LedgerTransaction.tx_type == "REVERSAL", target_tx.tx_type == "CREDIT"),
            -LedgerTransaction.amount_paise,
        ),
        (
            and_(LedgerTransaction.tx_type == "REVERSAL", target_tx.tx_type == "PAYMENT"),
            LedgerTransaction.amount_paise,
        ),
        else_=0,
    )

    snap_excl = snapshot_as_of_utc + timedelta(microseconds=1)
    in_period = and_(
        LedgerTransaction.created_at >= start_utc,
        LedgerTransaction.created_at < effective_end_utc,
    )
    up_to_snap = LedgerTransaction.created_at < snap_excl

    opening_expr = func.coalesce(
        func.sum(case((LedgerTransaction.created_at < start_utc, signed_expr), else_=0)), 0
    )
    current_expr = func.coalesce(
        func.sum(case((up_to_snap, signed_expr), else_=0)), 0
    )
    gross_credit_expr = func.coalesce(
        func.sum(case((and_(in_period, LedgerTransaction.tx_type == "CREDIT"), LedgerTransaction.amount_paise), else_=0)),
        0,
    )
    gross_pay_expr = func.coalesce(
        func.sum(case((and_(in_period, LedgerTransaction.tx_type == "PAYMENT"), LedgerTransaction.amount_paise), else_=0)),
        0,
    )
    credit_rev_expr = func.coalesce(
        func.sum(
            case(
                (and_(in_period, LedgerTransaction.tx_type == "REVERSAL", target_tx.tx_type == "CREDIT"), LedgerTransaction.amount_paise),
                else_=0,
            )
        ),
        0,
    )
    pay_rev_expr = func.coalesce(
        func.sum(
            case(
                (and_(in_period, LedgerTransaction.tx_type == "REVERSAL", target_tx.tx_type == "PAYMENT"), LedgerTransaction.amount_paise),
                else_=0,
            )
        ),
        0,
    )
    period_cnt_expr = func.coalesce(func.sum(case((in_period, 1), else_=0)), 0)
    credit_cnt_expr = func.coalesce(
        func.sum(case((and_(up_to_snap, LedgerTransaction.tx_type == "CREDIT"), 1), else_=0)), 0
    )
    pay_cnt_expr = func.coalesce(
        func.sum(case((and_(up_to_snap, LedgerTransaction.tx_type == "PAYMENT"), 1), else_=0)), 0
    )
    rev_cnt_expr = func.coalesce(
        func.sum(case((and_(up_to_snap, LedgerTransaction.tx_type == "REVERSAL"), 1), else_=0)), 0
    )
    last_tx_expr = func.max(case((up_to_snap, LedgerTransaction.created_at), else_=None))
    last_pay_expr = func.max(
        case((and_(up_to_snap, LedgerTransaction.tx_type == "PAYMENT"), LedgerTransaction.created_at), else_=None)
    )

    tx_agg = (
        select(
            LedgerTransaction.customer_id.label("cid"),
            opening_expr.label("opening_bal"),
            current_expr.label("current_bal"),
            gross_credit_expr.label("gross_credit"),
            gross_pay_expr.label("gross_pay"),
            credit_rev_expr.label("credit_rev"),
            pay_rev_expr.label("pay_rev"),
            period_cnt_expr.label("period_cnt"),
            credit_cnt_expr.label("credit_cnt"),
            pay_cnt_expr.label("pay_cnt"),
            rev_cnt_expr.label("rev_cnt"),
            last_tx_expr.label("last_tx_at"),
            last_pay_expr.label("last_pay_at"),
        )
        .select_from(LedgerTransaction)
        .outerjoin(
            target_tx,
            and_(
                target_tx.id == LedgerTransaction.reverses_tx_id,
                target_tx.shop_id == LedgerTransaction.shop_id,
            ),
        )
        .where(LedgerTransaction.shop_id == shop_id)
        .group_by(LedgerTransaction.customer_id)
        .subquery()
    )

    op_col = func.coalesce(tx_agg.c.opening_bal, 0)
    cur_col = func.coalesce(tx_agg.c.current_bal, 0)
    gc_col = func.coalesce(tx_agg.c.gross_credit, 0)
    gp_col = func.coalesce(tx_agg.c.gross_pay, 0)
    cr_col = func.coalesce(tx_agg.c.credit_rev, 0)
    pr_col = func.coalesce(tx_agg.c.pay_rev, 0)
    closing_col = op_col + (gc_col - cr_col) - (gp_col - pr_col)

    stmt = (
        select(
            Customer.id,
            Customer.name,
            Customer.phone,
            Customer.is_archived,
            Customer.created_at,
            op_col,
            cur_col,
            gc_col,
            gp_col,
            cr_col,
            pr_col,
            func.coalesce(tx_agg.c.period_cnt, 0),
            func.coalesce(tx_agg.c.credit_cnt, 0),
            func.coalesce(tx_agg.c.pay_cnt, 0),
            func.coalesce(tx_agg.c.rev_cnt, 0),
            tx_agg.c.last_tx_at,
            tx_agg.c.last_pay_at,
        )
        .select_from(Customer)
        .outerjoin(tx_agg, tx_agg.c.cid == Customer.id)
        .where(Customer.shop_id == shop_id)
    )

    if search and search.strip():
        like = f"%{search.strip()}%"
        stmt = stmt.where(or_(Customer.name.ilike(like), Customer.phone.ilike(like)))
    if balance_status:
        bs = balance_status.strip().lower()
        if bs == "outstanding":
            stmt = stmt.where(cur_col > 0)
        elif bs == "settled":
            stmt = stmt.where(cur_col == 0)
        elif bs == "negative":
            stmt = stmt.where(cur_col < 0)
    if archived_filter:
        af = archived_filter.strip().lower()
        if af == "active":
            stmt = stmt.where(Customer.is_archived.is_(False))
        elif af == "archived":
            stmt = stmt.where(Customer.is_archived.is_(True))
    if min_balance_paise is not None:
        stmt = stmt.where(cur_col >= min_balance_paise)
    if max_balance_paise is not None:
        stmt = stmt.where(cur_col <= max_balance_paise)

    if sort_by == "name":
        stmt = stmt.order_by(func.lower(Customer.name).asc(), Customer.id.asc())
    elif sort_by == "gross_credit":
        stmt = stmt.order_by(gc_col.desc(), func.lower(Customer.name).asc(), Customer.id.asc())
    elif sort_by == "gross_repayments":
        stmt = stmt.order_by(gp_col.desc(), func.lower(Customer.name).asc(), Customer.id.asc())
    elif sort_by == "current_outstanding":
        stmt = stmt.order_by(cur_col.desc(), func.lower(Customer.name).asc(), Customer.id.asc())
    else:
        stmt = stmt.order_by(closing_col.desc(), func.lower(Customer.name).asc(), Customer.id.asc())

    if limit is not None:
        stmt = stmt.limit(limit).offset(offset)

    results: list[CustomerAggregateRow] = []
    for row in session.execute(stmt).all():
        cust_created = _utc(row[4])
        op_b = int(row[5])
        cur_b = int(row[6])
        gc = int(row[7])
        gp = int(row[8])
        cr = int(row[9])
        pr = int(row[10])
        net_c = gc - cr
        net_p = gp - pr
        net_mov = net_c - net_p
        closing_b = op_b + net_mov
        results.append(
            CustomerAggregateRow(
                customer_id=int(row[0]),
                customer_name=str(row[1]),
                phone=str(row[2] or ""),
                is_archived=bool(row[3]),
                existed_in_period=(cust_created is None or cust_created < effective_end_utc),
                opening_balance_paise=op_b,
                gross_credit_paise=gc,
                gross_repayments_paise=gp,
                credit_reversals_paise=cr,
                payment_reversals_paise=pr,
                net_credit_paise=net_c,
                net_repayments_paise=net_p,
                net_movement_paise=net_mov,
                closing_balance_paise=closing_b,
                current_outstanding_paise=cur_b,
                period_tx_count=int(row[11]),
                total_credit_count=int(row[12]),
                total_payment_count=int(row[13]),
                total_reversal_count=int(row[14]),
                last_transaction_at=_utc(row[15]),
                last_repayment_at=_utc(row[16]),
            )
        )
    return results


def fetch_period_totals(
    session: Session,
    *,
    shop_id: int,
    start_utc: datetime,
    end_utc: datetime,
) -> tuple[int, int, int, int]:
    """Compute (gross_credit, gross_repayments, credit_reversals, payment_reversals) for a window."""
    target_tx = aliased(LedgerTransaction)
    stmt = (
        select(
            func.coalesce(
                func.sum(case((LedgerTransaction.tx_type == "CREDIT", LedgerTransaction.amount_paise), else_=0)), 0
            ),
            func.coalesce(
                func.sum(case((LedgerTransaction.tx_type == "PAYMENT", LedgerTransaction.amount_paise), else_=0)), 0
            ),
            func.coalesce(
                func.sum(
                    case(
                        (and_(LedgerTransaction.tx_type == "REVERSAL", target_tx.tx_type == "CREDIT"), LedgerTransaction.amount_paise),
                        else_=0,
                    )
                ),
                0,
            ),
            func.coalesce(
                func.sum(
                    case(
                        (and_(LedgerTransaction.tx_type == "REVERSAL", target_tx.tx_type == "PAYMENT"), LedgerTransaction.amount_paise),
                        else_=0,
                    )
                ),
                0,
            ),
        )
        .select_from(LedgerTransaction)
        .outerjoin(
            target_tx,
            and_(
                target_tx.id == LedgerTransaction.reverses_tx_id,
                target_tx.shop_id == LedgerTransaction.shop_id,
            ),
        )
        .where(
            LedgerTransaction.shop_id == shop_id,
            LedgerTransaction.created_at >= start_utc,
            LedgerTransaction.created_at < end_utc,
        )
    )
    row = session.execute(stmt).one()
    return int(row[0]), int(row[1]), int(row[2]), int(row[3])


def _bucket_bounds_for_window(window: ResolvedDateWindow) -> list[tuple[str, str, date, date]]:
    s = window.start_date
    e = window.end_date
    gran = window.granularity
    buckets: list[tuple[str, str, date, date]] = []
    if gran == "daily":
        cur = s
        while cur <= e:
            buckets.append((cur.isoformat(), cur.strftime("%d %b"), cur, cur))
            cur += timedelta(days=1)
    elif gran == "weekly":
        cur_mon = s - timedelta(days=s.weekday())
        while cur_mon <= e:
            b_start = max(s, cur_mon)
            b_end = min(e, cur_mon + timedelta(days=6))
            key = f"{b_start.isoformat()}"
            lbl = f"{b_start.strftime('%d %b')}–{b_end.strftime('%d %b')}"
            buckets.append((key, lbl, b_start, b_end))
            cur_mon += timedelta(days=7)
    else:
        yr, mo = s.year, s.month
        while date(yr, mo, 1) <= e:
            m_first = date(yr, mo, 1)
            next_m_first = date(yr + 1, 1, 1) if mo == 12 else date(yr, mo + 1, 1)
            m_last = next_m_first - timedelta(days=1)
            b_start = max(s, m_first)
            b_end = min(e, m_last)
            buckets.append((m_first.strftime("%Y-%m"), m_first.strftime("%b %Y"), b_start, b_end))
            yr, mo = next_m_first.year, next_m_first.month
    return buckets


def build_trend_buckets(
    session: Session,
    *,
    shop_id: int,
    window: ResolvedDateWindow,
    opening_balance_paise: int,
) -> list[dict]:
    """Generate ordered trend buckets using streamed cursor iteration (yield_per) with zero-activity fill."""
    tz = ZoneInfo(window.timezone_name)
    buckets = _bucket_bounds_for_window(window)
    date_to_idx: dict[date, int] = {}
    for idx, (_, _, b_s, b_e) in enumerate(buckets):
        cur = b_s
        while cur <= b_e:
            date_to_idx[cur] = idx
            cur += timedelta(days=1)

    acc = [
        {
            "gross_credit": 0,
            "gross_pay": 0,
            "credit_rev": 0,
            "pay_rev": 0,
            "tx_count": 0,
        }
        for _ in buckets
    ]

    target_tx = aliased(LedgerTransaction)
    stmt = (
        select(
            LedgerTransaction.tx_type,
            LedgerTransaction.amount_paise,
            LedgerTransaction.created_at,
            target_tx.tx_type,
        )
        .select_from(LedgerTransaction)
        .outerjoin(
            target_tx,
            and_(
                target_tx.id == LedgerTransaction.reverses_tx_id,
                target_tx.shop_id == LedgerTransaction.shop_id,
            ),
        )
        .where(
            LedgerTransaction.shop_id == shop_id,
            LedgerTransaction.created_at >= window.start_utc,
            LedgerTransaction.created_at < window.effective_end_utc,
        )
        .order_by(LedgerTransaction.created_at.asc(), LedgerTransaction.id.asc())
        .execution_options(yield_per=1000)
    )

    for tx_type, amount_paise, created_at, target_type in session.execute(stmt):
        dt_utc = _utc(created_at)
        assert dt_utc is not None
        local_d = dt_utc.astimezone(tz).date()
        b_idx = date_to_idx.get(local_d)
        if b_idx is None:
            continue
        amt = int(amount_paise)
        acc[b_idx]["tx_count"] += 1
        if tx_type == "CREDIT":
            acc[b_idx]["gross_credit"] += amt
        elif tx_type == "PAYMENT":
            acc[b_idx]["gross_pay"] += amt
        elif tx_type == "REVERSAL":
            if target_type == "CREDIT":
                acc[b_idx]["credit_rev"] += amt
            elif target_type == "PAYMENT":
                acc[b_idx]["pay_rev"] += amt

    running_bal = opening_balance_paise
    out: list[dict] = []
    for idx, (key, lbl, b_s, b_e) in enumerate(buckets):
        a = acc[idx]
        net_c = a["gross_credit"] - a["credit_rev"]
        net_p = a["gross_pay"] - a["pay_rev"]
        net_m = net_c - net_p
        running_bal += net_m
        out.append(
            {
                "bucket_key": key,
                "label": lbl,
                "start_date": b_s.isoformat(),
                "end_date": b_e.isoformat(),
                "gross_credit_paise": a["gross_credit"],
                "gross_repayments_paise": a["gross_pay"],
                "credit_reversals_paise": a["credit_rev"],
                "payment_reversals_paise": a["pay_rev"],
                "net_credit_paise": net_c,
                "net_repayments_paise": net_p,
                "net_movement_paise": net_m,
                "closing_balance_paise": running_bal,
                "transaction_count": a["tx_count"],
            }
        )
    return out


def fetch_reminder_analytics(
    session: Session,
    *,
    shop_id: int,
    start_utc: datetime,
    effective_end_utc: datetime,
    channel: Optional[str] = None,
    delivery_namespace: Optional[str] = None,
) -> tuple[list[dict], int, int]:
    """Aggregate logical ReminderDeliveryLog outcomes and ReminderDeliveryAttempt counts separately."""
    log_stmt = select(
        ReminderDeliveryLog.channel,
        ReminderDeliveryLog.delivery_namespace,
        func.count(ReminderDeliveryLog.id),
        func.coalesce(func.sum(case((ReminderDeliveryLog.status == "PENDING", 1), else_=0)), 0),
        func.coalesce(func.sum(case((ReminderDeliveryLog.status == "SIMULATED", 1), else_=0)), 0),
        func.coalesce(func.sum(case((ReminderDeliveryLog.status == "TEST_COMPLETED", 1), else_=0)), 0),
        func.coalesce(func.sum(case((ReminderDeliveryLog.status == "SKIPPED", 1), else_=0)), 0),
        func.coalesce(func.sum(case((ReminderDeliveryLog.status == "CANCELLED", 1), else_=0)), 0),
        func.coalesce(func.sum(case((ReminderDeliveryLog.status == "RETRY_PENDING", 1), else_=0)), 0),
        func.coalesce(func.sum(case((ReminderDeliveryLog.status.in_(("FAILED", "FAILED_PERMANENT")), 1), else_=0)), 0),
        func.coalesce(func.sum(case((ReminderDeliveryLog.status == "DELIVERY_UNKNOWN", 1), else_=0)), 0),
        func.coalesce(func.sum(case((ReminderDeliveryLog.status.in_(("PROVIDER_ACCEPTED", "SENT")), 1), else_=0)), 0),
        func.coalesce(func.sum(case((ReminderDeliveryLog.status.in_(("DELIVERED", "READ")), 1), else_=0)), 0),
    ).where(
        ReminderDeliveryLog.shop_id == shop_id,
        ReminderDeliveryLog.created_at >= start_utc,
        ReminderDeliveryLog.created_at < effective_end_utc,
    )
    att_stmt = select(
        ReminderDeliveryAttempt.channel,
        ReminderDeliveryAttempt.delivery_namespace,
        func.count(ReminderDeliveryAttempt.id),
    ).where(
        ReminderDeliveryAttempt.shop_id == shop_id,
        ReminderDeliveryAttempt.started_at >= start_utc,
        ReminderDeliveryAttempt.started_at < effective_end_utc,
    )
    if channel:
        ch = channel.strip().upper()
        log_stmt = log_stmt.where(ReminderDeliveryLog.channel == ch)
        att_stmt = att_stmt.where(ReminderDeliveryAttempt.channel == ch)
    if delivery_namespace:
        ns = delivery_namespace.strip().upper()
        log_stmt = log_stmt.where(ReminderDeliveryLog.delivery_namespace == ns)
        att_stmt = att_stmt.where(ReminderDeliveryAttempt.delivery_namespace == ns)

    log_rows = session.execute(
        log_stmt.group_by(ReminderDeliveryLog.channel, ReminderDeliveryLog.delivery_namespace)
    ).all()
    att_map = {
        (r[0], r[1]): int(r[2])
        for r in session.execute(
            att_stmt.group_by(ReminderDeliveryAttempt.channel, ReminderDeliveryAttempt.delivery_namespace)
        ).all()
    }

    breakdowns: list[dict] = []
    total_logical = 0
    total_attempts = 0
    seen_keys: set[tuple[str, str]] = set()
    for r in log_rows:
        key = (str(r[0]), str(r[1]))
        seen_keys.add(key)
        logical_cnt = int(r[2])
        att_cnt = att_map.get(key, 0)
        total_logical += logical_cnt
        total_attempts += att_cnt
        breakdowns.append(
            {
                "channel": key[0],
                "delivery_namespace": key[1],
                "logical_reminders_count": logical_cnt,
                "attempts_count": att_cnt,
                "pending_count": int(r[3]),
                "simulated_count": int(r[4]),
                "test_completed_count": int(r[5]),
                "skipped_count": int(r[6]),
                "cancelled_count": int(r[7]),
                "retry_pending_count": int(r[8]),
                "failed_permanent_count": int(r[9]),
                "delivery_unknown_count": int(r[10]),
                "provider_accepted_count": int(r[11]),
                "delivered_count": int(r[12]),
            }
        )
    for key, att_cnt in att_map.items():
        if key not in seen_keys:
            total_attempts += att_cnt
            breakdowns.append(
                {
                    "channel": key[0],
                    "delivery_namespace": key[1],
                    "logical_reminders_count": 0,
                    "attempts_count": att_cnt,
                    "pending_count": 0,
                    "simulated_count": 0,
                    "test_completed_count": 0,
                    "skipped_count": 0,
                    "cancelled_count": 0,
                    "retry_pending_count": 0,
                    "failed_permanent_count": 0,
                    "delivery_unknown_count": 0,
                    "provider_accepted_count": 0,
                    "delivered_count": 0,
                }
            )
    breakdowns.sort(key=lambda b: (b["delivery_namespace"], b["channel"]))
    return breakdowns, total_logical, total_attempts
