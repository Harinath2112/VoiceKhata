"""SQLite persistence layer with WAL mode and atomic transaction support."""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from .models import normalize_name

DEFAULT_DB_PATH = "./data/voicekhata.db"


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Database:
    """Lightweight SQLite database manager for VoiceKhata."""

    def __init__(self, db_path: str | None = None) -> None:
        self.db_path = db_path or os.getenv("VOICEKHATA_DB_PATH", DEFAULT_DB_PATH)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._memory_conn: sqlite3.Connection | None = None
        if self.db_path == ":memory:":
            self._memory_conn = self._create_connection()

    def _create_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            self.db_path,
            check_same_thread=False,
            isolation_level=None,  # Explicit transaction control
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        if self.db_path != ":memory:":
            conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        return conn

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        """Yield a configured SQLite connection."""
        if self._memory_conn is not None:
            yield self._memory_conn
            return

        conn = self._create_connection()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self, immediate: bool = True) -> Iterator[sqlite3.Connection]:
        """Execute statements inside an explicit SQLite transaction."""
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
            try:
                yield conn
                if conn.in_transaction:
                    conn.execute("COMMIT")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise

    def init_schema(self) -> None:
        """Create tables and indexes if they do not exist."""
        with self.connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS customers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    normalized_name TEXT NOT NULL,
                    phone TEXT,
                    preferred_language TEXT NOT NULL DEFAULT 'en-IN',
                    reminder_consent INTEGER NOT NULL DEFAULT 1,
                    balance_paise INTEGER NOT NULL DEFAULT 0,
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_customers_normalized_name
                    ON customers(normalized_name);

                CREATE TABLE IF NOT EXISTS shop_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS transactions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    client_tx_id TEXT NOT NULL UNIQUE,
                    customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
                    tx_type TEXT NOT NULL CHECK(tx_type IN ('CREDIT', 'PAYMENT')),
                    amount_paise INTEGER NOT NULL CHECK(amount_paise > 0),
                    balance_after_paise INTEGER NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT 'manual',
                    raw_transcript TEXT,
                    language_hint TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_transactions_customer_created
                    ON transactions(customer_id, created_at DESC, id DESC);

                CREATE TABLE IF NOT EXISTS reminder_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
                    channel TEXT NOT NULL,
                    language TEXT NOT NULL,
                    balance_paise INTEGER NOT NULL,
                    message_text TEXT NOT NULL,
                    is_simulated INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );
                """
            )
            cols = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(customers)").fetchall()
            }
            if "reminder_consent" not in cols:
                conn.execute(
                    "ALTER TABLE customers ADD COLUMN reminder_consent INTEGER NOT NULL DEFAULT 1"
                )

    def seed_demo_data_if_empty(self) -> bool:
        """Populate realistic kirana shop demo records when database is empty."""
        with self.transaction(immediate=True) as conn:
            count_row = conn.execute("SELECT COUNT(*) AS cnt FROM customers").fetchone()
            if count_row is not None and count_row["cnt"] > 0:
                return False

            now = utc_now_iso()
            demo_customers = [
                ("Ramesh Kumar", "+91 98765 43210", "hi-IN", "Regular morning milk & groceries"),
                ("Ramesh Reddy", "+91 98480 11223", "te-IN", "Near temple lane"),
                ("Suresh Sharma", "+91 98111 22334", "hi-IN", "Monthly ration account"),
                ("Lakshmi Devi", "+91 99890 55441", "te-IN", "Vegetables & staples"),
                ("Priya Nair", "+91 97400 77889", "en-IN", "Settled monthly"),
            ]

            customer_ids: dict[str, int] = {}
            for name, phone, lang, notes in demo_customers:
                cur = conn.execute(
                    """
                    INSERT INTO customers (
                        name, normalized_name, phone, preferred_language,
                        balance_paise, notes, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, 0, ?, ?, ?)
                    """,
                    (name, normalize_name(name), phone, lang, notes, now, now),
                )
                customer_ids[name] = int(cur.lastrowid)

            # Seed transactions using integer paise so balances match passbook history
            demo_transactions = [
                ("seed-tx-001", "Ramesh Kumar", "CREDIT", 45000, "Rice 5kg and cooking oil", "seed", "hi-IN"),
                ("seed-tx-002", "Ramesh Kumar", "PAYMENT", 20000, "Cash payment", "seed", "hi-IN"),
                ("seed-tx-003", "Ramesh Reddy", "CREDIT", 82500, "Monthly groceries & dal", "seed", "te-IN"),
                ("seed-tx-004", "Suresh Sharma", "CREDIT", 125000, "Atta, sugar, tea powder", "seed", "hi-IN"),
                ("seed-tx-005", "Suresh Sharma", "PAYMENT", 50000, "UPI partial payment", "seed", "hi-IN"),
                ("seed-tx-006", "Lakshmi Devi", "CREDIT", 34000, "Vegetables & curd", "seed", "te-IN"),
                ("seed-tx-007", "Priya Nair", "CREDIT", 60000, "Snacks & beverages", "seed", "en-IN"),
                ("seed-tx-008", "Priya Nair", "PAYMENT", 60000, "Full settlement", "seed", "en-IN"),
            ]

            for client_tx_id, cust_name, tx_type, amount_paise, note, source, lang in demo_transactions:
                cid = customer_ids[cust_name]
                bal_row = conn.execute(
                    "SELECT balance_paise FROM customers WHERE id = ?",
                    (cid,),
                ).fetchone()
                current_bal = int(bal_row["balance_paise"])
                new_bal = current_bal + amount_paise if tx_type == "CREDIT" else current_bal - amount_paise
                conn.execute(
                    """
                    INSERT INTO transactions (
                        client_tx_id, customer_id, tx_type, amount_paise,
                        balance_after_paise, note, source, raw_transcript,
                        language_hint, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
                    """,
                    (client_tx_id, cid, tx_type, amount_paise, new_bal, note, source, lang, now),
                )
                conn.execute(
                    "UPDATE customers SET balance_paise = ?, updated_at = ? WHERE id = ?",
                    (new_bal, now, cid),
                )

            return True
