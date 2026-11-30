"""Transactional ledger and customer service using integer paise math."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Optional

from .database import Database, utc_now_iso
from .models import TransactionType, format_inr, normalize_name, paise_to_rupees_str
from .schemas import (
    CustomerCreate,
    CustomerDetailOut,
    CustomerOut,
    CustomerUpdate,
    DashboardSummary,
    DeleteCustomerOut,
    TransactionCreate,
    TransactionOut,
)


class NotFoundError(LookupError):
    """Raised when a requested customer or transaction does not exist."""


class DuplicateCustomerError(ValueError):
    """Raised when creating an identical duplicate customer account."""


class LedgerService:
    """Core accounting operations for VoiceKhata."""

    def __init__(self, db: Database) -> None:
        self.db = db

    @staticmethod
    def _row_to_customer_out(row: sqlite3.Row) -> CustomerOut:
        bal = int(row["balance_paise"])
        return CustomerOut(
            id=int(row["id"]),
            name=str(row["name"]),
            phone=row["phone"],
            preferred_language=str(row["preferred_language"]),
            reminder_consent=bool(row["reminder_consent"]),
            balance_paise=bal,
            balance_rupees=paise_to_rupees_str(bal),
            balance_display=format_inr(bal),
            notes=str(row["notes"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    @staticmethod
    def _row_to_tx_out(
        row: sqlite3.Row,
        customer_name: str,
        duplicate_prevented: bool = False,
    ) -> TransactionOut:
        amount = int(row["amount_paise"])
        bal_after = int(row["balance_after_paise"])
        return TransactionOut(
            id=int(row["id"]),
            client_tx_id=str(row["client_tx_id"]),
            customer_id=int(row["customer_id"]),
            customer_name=customer_name,
            tx_type=TransactionType(str(row["tx_type"])),
            amount_paise=amount,
            amount_rupees=paise_to_rupees_str(amount),
            amount_display=format_inr(amount),
            balance_after_paise=bal_after,
            balance_after_display=format_inr(bal_after),
            note=str(row["note"]),
            source=str(row["source"]),
            raw_transcript=row["raw_transcript"],
            language_hint=row["language_hint"],
            created_at=str(row["created_at"]),
            duplicate_prevented=duplicate_prevented,
        )

    def list_customers(
        self,
        query: Optional[str] = None,
        due_only: bool = False,
    ) -> list[CustomerOut]:
        """List customers ordered by outstanding balance descending, then name."""
        sql = "SELECT * FROM customers WHERE 1=1"
        params: list[object] = []

        if query and query.strip():
            norm = f"%{normalize_name(query)}%"
            sql += " AND (normalized_name LIKE ? OR COALESCE(phone, '') LIKE ?)"
            params.extend([norm, f"%{query.strip()}%"])

        if due_only:
            sql += " AND balance_paise > 0"

        sql += " ORDER BY balance_paise DESC, name ASC"

        with self.db.connection() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [self._row_to_customer_out(r) for r in rows]

    def get_all_customer_rows(self) -> list[sqlite3.Row]:
        """Return raw customer rows for voice parser candidate matching."""
        with self.db.connection() as conn:
            return conn.execute("SELECT * FROM customers ORDER BY name ASC").fetchall()

    def create_customer(self, payload: CustomerCreate) -> CustomerOut:
        """Create a new customer account with zero initial balance."""
        now = utc_now_iso()
        norm = normalize_name(payload.name)
        phone = payload.phone.strip() if payload.phone and payload.phone.strip() else None

        with self.db.transaction(immediate=True) as conn:
            existing_same_name = conn.execute(
                "SELECT id, name, phone FROM customers WHERE normalized_name = ?",
                (norm,),
            ).fetchall()
            for row in existing_same_name:
                existing_phone = (row["phone"] or "").strip() if row["phone"] else None
                if phone is None or existing_phone is None or existing_phone == phone:
                    raise DuplicateCustomerError(
                        f"Customer '{row['name']}' already exists. Open their khata or add a surname/different phone number."
                    )

            cur = conn.execute(
                """
                INSERT INTO customers (
                    name, normalized_name, phone, preferred_language,
                    reminder_consent, balance_paise, notes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?)
                """,
                (
                    payload.name,
                    norm,
                    phone,
                    payload.preferred_language,
                    1 if payload.reminder_consent else 0,
                    payload.notes.strip(),
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM customers WHERE id = ?",
                (cur.lastrowid,),
            ).fetchone()
            assert row is not None
            return self._row_to_customer_out(row)

    def update_customer(self, customer_id: int, payload: CustomerUpdate) -> CustomerOut:
        """Update customer profile fields without touching financial balance."""
        with self.db.transaction(immediate=True) as conn:
            existing = conn.execute(
                "SELECT * FROM customers WHERE id = ?",
                (customer_id,),
            ).fetchone()
            if existing is None:
                raise NotFoundError(f"Customer {customer_id} not found.")

            new_name = (
                " ".join(payload.name.strip().split())
                if payload.name is not None
                else str(existing["name"])
            )
            if not new_name:
                raise ValueError("Customer name cannot be empty.")

            new_phone = payload.phone.strip() if payload.phone is not None else existing["phone"]
            if new_phone == "":
                new_phone = None
            new_lang = (
                payload.preferred_language
                if payload.preferred_language is not None
                else str(existing["preferred_language"])
            )
            new_consent = (
                (1 if payload.reminder_consent else 0)
                if payload.reminder_consent is not None
                else int(existing["reminder_consent"])
            )
            new_notes = (
                payload.notes.strip()
                if payload.notes is not None
                else str(existing["notes"])
            )
            now = utc_now_iso()

            conn.execute(
                """
                UPDATE customers
                SET name = ?, normalized_name = ?, phone = ?,
                    preferred_language = ?, reminder_consent = ?, notes = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    new_name,
                    normalize_name(new_name),
                    new_phone,
                    new_lang,
                    new_consent,
                    new_notes,
                    now,
                    customer_id,
                ),
            )
            updated = conn.execute(
                "SELECT * FROM customers WHERE id = ?",
                (customer_id,),
            ).fetchone()
            assert updated is not None
            return self._row_to_customer_out(updated)

    def delete_customer(self, customer_id: int) -> DeleteCustomerOut:
        """Delete a customer khata and cascade their transactions/reminder logs."""
        with self.db.transaction(immediate=True) as conn:
            existing = conn.execute(
                "SELECT id, name, balance_paise FROM customers WHERE id = ?",
                (customer_id,),
            ).fetchone()
            if existing is None:
                raise NotFoundError(f"Customer {customer_id} not found.")

            bal = int(existing["balance_paise"])
            name = str(existing["name"])
            conn.execute("DELETE FROM customers WHERE id = ?", (customer_id,))
            return DeleteCustomerOut(
                deleted_id=customer_id,
                deleted_name=name,
                previous_balance_paise=bal,
                previous_balance_display=format_inr(bal),
            )

    def get_customer_detail(self, customer_id: int) -> CustomerDetailOut:
        """Return customer profile, full transaction history, and credit/payment totals."""
        with self.db.connection() as conn:
            cust_row = conn.execute(
                "SELECT * FROM customers WHERE id = ?",
                (customer_id,),
            ).fetchone()
            if cust_row is None:
                raise NotFoundError(f"Customer {customer_id} not found.")

            tx_rows = conn.execute(
                """
                SELECT * FROM transactions
                WHERE customer_id = ?
                ORDER BY created_at DESC, id DESC
                """,
                (customer_id,),
            ).fetchall()

            totals = conn.execute(
                """
                SELECT
                    COALESCE(SUM(CASE WHEN tx_type = 'CREDIT' THEN amount_paise ELSE 0 END), 0) AS total_credit,
                    COALESCE(SUM(CASE WHEN tx_type = 'PAYMENT' THEN amount_paise ELSE 0 END), 0) AS total_paid
                FROM transactions
                WHERE customer_id = ?
                """,
                (customer_id,),
            ).fetchone()

            total_credit = int(totals["total_credit"]) if totals else 0
            total_paid = int(totals["total_paid"]) if totals else 0
            cust_name = str(cust_row["name"])

            return CustomerDetailOut(
                customer=self._row_to_customer_out(cust_row),
                transactions=[self._row_to_tx_out(r, cust_name) for r in tx_rows],
                total_credit_paise=total_credit,
                total_credit_display=format_inr(total_credit),
                total_paid_paise=total_paid,
                total_paid_display=format_inr(total_paid),
            )

    def commit_transaction(self, payload: TransactionCreate) -> TransactionOut:
        """Atomically record a transaction and update customer balance.

        Idempotent on `client_tx_id`: repeating the same `client_tx_id` returns
        the original transaction without modifying the customer balance again.
        """
        assert payload.amount_paise is not None and payload.amount_paise > 0
        now = utc_now_iso()

        with self.db.transaction(immediate=True) as conn:
            existing_tx = conn.execute(
                """
                SELECT t.*, c.name AS customer_name
                FROM transactions t
                JOIN customers c ON c.id = t.customer_id
                WHERE t.client_tx_id = ?
                """,
                (payload.client_tx_id,),
            ).fetchone()
            if existing_tx is not None:
                return self._row_to_tx_out(
                    existing_tx,
                    customer_name=str(existing_tx["customer_name"]),
                    duplicate_prevented=True,
                )

            cust_row: sqlite3.Row | None = None
            if payload.customer_id is not None:
                cust_row = conn.execute(
                    "SELECT * FROM customers WHERE id = ?",
                    (payload.customer_id,),
                ).fetchone()
                if cust_row is None:
                    raise NotFoundError(f"Customer {payload.customer_id} not found.")
            else:
                cleaned_name = " ".join((payload.customer_name or "").strip().split())
                norm = normalize_name(cleaned_name)
                cust_row = conn.execute(
                    "SELECT * FROM customers WHERE normalized_name = ? LIMIT 1",
                    (norm,),
                ).fetchone()
                if cust_row is None:
                    phone = payload.customer_phone.strip() if payload.customer_phone else None
                    cur_cust = conn.execute(
                        """
                        INSERT INTO customers (
                            name, normalized_name, phone, preferred_language,
                            balance_paise, notes, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, 0, '', ?, ?)
                        """,
                        (cleaned_name, norm, phone, payload.preferred_language, now, now),
                    )
                    cust_row = conn.execute(
                        "SELECT * FROM customers WHERE id = ?",
                        (cur_cust.lastrowid,),
                    ).fetchone()
                    assert cust_row is not None

            customer_id = int(cust_row["id"])
            customer_name = str(cust_row["name"])
            current_bal = int(cust_row["balance_paise"])
            delta = (
                payload.amount_paise
                if payload.tx_type == TransactionType.CREDIT
                else -payload.amount_paise
            )
            new_bal = current_bal + delta

            cur_tx = conn.execute(
                """
                INSERT INTO transactions (
                    client_tx_id, customer_id, tx_type, amount_paise,
                    balance_after_paise, note, source, raw_transcript,
                    language_hint, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    payload.client_tx_id,
                    customer_id,
                    payload.tx_type.value,
                    payload.amount_paise,
                    new_bal,
                    payload.note.strip(),
                    payload.source,
                    payload.raw_transcript,
                    payload.language_hint,
                    now,
                ),
            )

            conn.execute(
                "UPDATE customers SET balance_paise = ?, updated_at = ? WHERE id = ?",
                (new_bal, now, customer_id),
            )

            inserted = conn.execute(
                "SELECT * FROM transactions WHERE id = ?",
                (cur_tx.lastrowid,),
            ).fetchone()
            assert inserted is not None
            return self._row_to_tx_out(inserted, customer_name=customer_name)

    def list_transactions(
        self,
        limit: int = 50,
        customer_id: Optional[int] = None,
    ) -> list[TransactionOut]:
        """List recent ledger transactions joined with customer names."""
        sql = """
            SELECT t.*, c.name AS customer_name
            FROM transactions t
            JOIN customers c ON c.id = t.customer_id
        """
        params: list[object] = []
        if customer_id is not None:
            sql += " WHERE t.customer_id = ?"
            params.append(customer_id)
        sql += " ORDER BY t.created_at DESC, t.id DESC LIMIT ?"
        params.append(limit)

        with self.db.connection() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [
                self._row_to_tx_out(r, customer_name=str(r["customer_name"]))
                for r in rows
            ]

    def get_shop_name(self, default_shop_name: str) -> str:
        """Return persisted shop name if set, else default."""
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT value FROM shop_settings WHERE key = 'shop_name'"
            ).fetchone()
            return str(row["value"]) if row else default_shop_name

    def set_shop_name(self, shop_name: str) -> str:
        """Persist updated shop name in SQLite."""
        now = utc_now_iso()
        with self.db.transaction(immediate=True) as conn:
            conn.execute(
                """
                INSERT INTO shop_settings (key, value, updated_at)
                VALUES ('shop_name', ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (shop_name, now),
            )
        return shop_name

    def get_dashboard_summary(self, shop_name: str) -> DashboardSummary:
        """Compute overall shop credit metrics and recent activity (IST day bounds)."""
        ist_tz = timezone(timedelta(hours=5, minutes=30))
        ist_now = datetime.now(ist_tz)
        ist_day_start_utc = ist_now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(
            timezone.utc
        )
        ist_day_end_utc = ist_day_start_utc + timedelta(days=1)
        today_start_iso = ist_day_start_utc.isoformat()
        today_end_iso = ist_day_end_utc.isoformat()

        with self.db.connection() as conn:
            resolved_shop = self.get_shop_name(shop_name)
            cust_stats = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_customers,
                    COALESCE(SUM(CASE WHEN balance_paise > 0 THEN 1 ELSE 0 END), 0) AS customers_with_dues,
                    COALESCE(SUM(CASE WHEN balance_paise > 0 THEN balance_paise ELSE 0 END), 0) AS total_receivable,
                    COALESCE(SUM(CASE WHEN balance_paise < 0 THEN -balance_paise ELSE 0 END), 0) AS total_advance
                FROM customers
                """
            ).fetchone()

            tx_stats = conn.execute(
                """
                SELECT
                    COALESCE(SUM(CASE WHEN tx_type = 'CREDIT' THEN amount_paise ELSE 0 END), 0) AS total_credit,
                    COALESCE(SUM(CASE WHEN tx_type = 'PAYMENT' THEN amount_paise ELSE 0 END), 0) AS total_paid
                FROM transactions
                """
            ).fetchone()

            today_stats = conn.execute(
                """
                SELECT
                    COUNT(*) AS today_count,
                    COALESCE(SUM(CASE WHEN tx_type = 'CREDIT' THEN amount_paise ELSE 0 END), 0) AS today_credit,
                    COALESCE(SUM(CASE WHEN tx_type = 'PAYMENT' THEN amount_paise ELSE 0 END), 0) AS today_paid
                FROM transactions
                WHERE created_at >= ? AND created_at < ?
                """,
                (today_start_iso, today_end_iso),
            ).fetchone()

            recent_rows = conn.execute(
                """
                SELECT t.*, c.name AS customer_name
                FROM transactions t
                JOIN customers c ON c.id = t.customer_id
                ORDER BY t.created_at DESC, t.id DESC
                LIMIT 10
                """
            ).fetchall()

            debtor_rows = conn.execute(
                """
                SELECT * FROM customers
                WHERE balance_paise > 0
                ORDER BY balance_paise DESC, name ASC
                LIMIT 5
                """
            ).fetchall()

            receivable = int(cust_stats["total_receivable"]) if cust_stats else 0
            advance = int(cust_stats["total_advance"]) if cust_stats else 0
            total_credit = int(tx_stats["total_credit"]) if tx_stats else 0
            total_paid = int(tx_stats["total_paid"]) if tx_stats else 0
            today_count = int(today_stats["today_count"]) if today_stats else 0
            today_credit = int(today_stats["today_credit"]) if today_stats else 0
            today_paid = int(today_stats["today_paid"]) if today_stats else 0

            return DashboardSummary(
                shop_name=resolved_shop,
                total_customers=int(cust_stats["total_customers"]) if cust_stats else 0,
                customers_with_dues=int(cust_stats["customers_with_dues"]) if cust_stats else 0,
                today_transactions_count=today_count,
                today_credit_paise=today_credit,
                today_credit_display=format_inr(today_credit),
                today_payments_paise=today_paid,
                today_payments_display=format_inr(today_paid),
                total_receivable_paise=receivable,
                total_receivable_display=format_inr(receivable),
                total_advance_paise=advance,
                total_advance_display=format_inr(advance),
                total_credit_issued_paise=total_credit,
                total_credit_issued_display=format_inr(total_credit),
                total_payments_collected_paise=total_paid,
                total_payments_collected_display=format_inr(total_paid),
                recent_transactions=[
                    self._row_to_tx_out(r, customer_name=str(r["customer_name"]))
                    for r in recent_rows
                ],
                top_debtors=[self._row_to_customer_out(r) for r in debtor_rows],
            )

    def get_counts(self) -> tuple[int, int]:
        """Return (customers_count, transactions_count) for health diagnostics."""
        with self.db.connection() as conn:
            c = conn.execute("SELECT COUNT(*) AS cnt FROM customers").fetchone()
            t = conn.execute("SELECT COUNT(*) AS cnt FROM transactions").fetchone()
            return (int(c["cnt"]) if c else 0, int(t["cnt"]) if t else 0)
