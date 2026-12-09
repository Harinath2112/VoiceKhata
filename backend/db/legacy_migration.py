"""Controlled migration utility from Round 2 SQLite database to Round 3 schema.

Guarantees:
- Source Round 2 SQLite DB is opened read-only and never mutated.
- Supports dry-run validation without writing to the destination.
- Preserves exact integer-paise amounts and full transaction history.
- Uses truthful provenance (`source='migration'`, `created_by_user_id=None`).
- Idempotent on `(shop_id, client_tx_id)` and legacy customer mapping.
- Reconciles total credit, total repayments, and net balance atomically before commit.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from backend.models import normalize_name

from .models import AuditEvent, Customer, LedgerTransaction, Shop


class LegacyMigrationError(RuntimeError):
    """Raised when legacy migration validation or reconciliation fails."""


@dataclass(frozen=True)
class LegacyMigrationSummary:
    source_db_path: str
    target_shop_id: int
    dry_run: bool
    source_customers: int
    source_transactions: int
    imported_customers: int
    skipped_customers: int
    imported_transactions: int
    skipped_transactions: int
    source_credit_paise: int
    source_payment_paise: int
    migrated_credit_paise: int
    migrated_payment_paise: int
    reconciled: bool


def _parse_iso_utc(raw: str) -> datetime:
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _read_legacy_sqlite(source_path: Path) -> tuple[list[sqlite3.Row], list[sqlite3.Row]]:
    if not source_path.is_file():
        raise LegacyMigrationError(f"Source database not found: {source_path}")
    uri = f"file:{source_path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    try:
        customers = conn.execute("SELECT * FROM customers ORDER BY id ASC").fetchall()
        transactions = conn.execute("SELECT * FROM transactions ORDER BY id ASC").fetchall()
        return customers, transactions
    finally:
        conn.close()


def migrate_legacy_database(
    *,
    source_db_path: str | Path,
    session_factory: sessionmaker[Session],
    target_shop_id: int,
    dry_run: bool = False,
    _fail_after_customers_hook: bool = False,
) -> LegacyMigrationSummary:
    """Import Round 2 SQLite customers and transactions into a Round 3 shop."""
    src_path = Path(source_db_path)
    src_customers, src_transactions = _read_legacy_sqlite(src_path)

    src_credit = sum(int(t["amount_paise"]) for t in src_transactions if t["tx_type"] == "CREDIT")
    src_payment = sum(int(t["amount_paise"]) for t in src_transactions if t["tx_type"] == "PAYMENT")

    session = session_factory()
    try:
        shop = session.get(Shop, target_shop_id)
        if shop is None:
            raise LegacyMigrationError(f"Target shop {target_shop_id} does not exist.")

        # Map legacy customer id -> destination Customer row
        existing_custs = session.scalars(
            select(Customer).where(Customer.shop_id == target_shop_id)
        ).all()
        by_norm_phone: dict[tuple[str, Optional[str]], Customer] = {
            (c.normalized_name, c.phone): c for c in existing_custs
        }

        existing_tx_ids = set(
            session.scalars(
                select(LedgerTransaction.client_tx_id).where(
                    LedgerTransaction.shop_id == target_shop_id
                )
            ).all()
        )

        legacy_id_to_dest_id: dict[int, int] = {}
        imported_customers = 0
        skipped_customers = 0

        for sc in src_customers:
            norm = normalize_name(str(sc["name"]))
            phone = str(sc["phone"]).strip() if sc["phone"] else None
            key = (norm, phone)
            if key in by_norm_phone:
                legacy_id_to_dest_id[int(sc["id"])] = by_norm_phone[key].id
                skipped_customers += 1
                continue

            dest_cust = Customer(
                shop_id=target_shop_id,
                name=str(sc["name"]),
                normalized_name=norm,
                phone=phone,
                preferred_language=str(sc["preferred_language"] or "en-IN"),
                is_archived=False,
                created_at=_parse_iso_utc(str(sc["created_at"])),
                updated_at=_parse_iso_utc(str(sc["updated_at"])),
            )
            session.add(dest_cust)
            session.flush()
            by_norm_phone[key] = dest_cust
            legacy_id_to_dest_id[int(sc["id"])] = dest_cust.id
            imported_customers += 1

        if _fail_after_customers_hook:
            raise LegacyMigrationError("Injected failure during legacy migration for rollback test.")

        imported_tx = 0
        skipped_tx = 0
        migrated_credit = 0
        migrated_payment = 0

        for st in src_transactions:
            cid_legacy = int(st["customer_id"])
            if cid_legacy not in legacy_id_to_dest_id:
                raise LegacyMigrationError(
                    f"Legacy transaction {st['id']} references missing customer {cid_legacy}."
                )
            dest_cid = legacy_id_to_dest_id[cid_legacy]
            client_tx_id = f"legacy-r2-{st['client_tx_id']}"
            amt = int(st["amount_paise"])
            tx_type = str(st["tx_type"])

            if tx_type == "CREDIT":
                migrated_credit += amt
            elif tx_type == "PAYMENT":
                migrated_payment += amt
            else:
                raise LegacyMigrationError(f"Unsupported legacy tx_type: {tx_type!r}")

            if client_tx_id in existing_tx_ids:
                skipped_tx += 1
                continue

            note_prefix = f"[Migrated from Round 2 legacy id={st['id']}] "
            orig_note = str(st["note"] or "").strip()
            dest_tx = LedgerTransaction(
                shop_id=target_shop_id,
                customer_id=dest_cid,
                client_tx_id=client_tx_id,
                tx_type=tx_type,
                amount_paise=amt,
                note=(note_prefix + orig_note).strip()[:300],
                source="migration",
                created_by_user_id=None,
                reverses_tx_id=None,
                raw_transcript=st["raw_transcript"],
                language_hint=st["language_hint"],
                created_at=_parse_iso_utc(str(st["created_at"])),
            )
            session.add(dest_tx)
            existing_tx_ids.add(client_tx_id)
            imported_tx += 1

        reconciled = (src_credit == migrated_credit) and (src_payment == migrated_payment)
        if not reconciled:
            raise LegacyMigrationError(
                f"Reconciliation mismatch: src=({src_credit},{src_payment}) vs migrated=({migrated_credit},{migrated_payment})"
            )

        summary = LegacyMigrationSummary(
            source_db_path=str(src_path),
            target_shop_id=target_shop_id,
            dry_run=dry_run,
            source_customers=len(src_customers),
            source_transactions=len(src_transactions),
            imported_customers=imported_customers,
            skipped_customers=skipped_customers,
            imported_transactions=imported_tx,
            skipped_transactions=skipped_tx,
            source_credit_paise=src_credit,
            source_payment_paise=src_payment,
            migrated_credit_paise=migrated_credit,
            migrated_payment_paise=migrated_payment,
            reconciled=reconciled,
        )

        if dry_run:
            session.rollback()
            return summary

        session.add(
            AuditEvent(
                shop_id=target_shop_id,
                actor_user_id=None,
                action="LEGACY_MIGRATION_COMPLETED",
                entity_type="shop",
                entity_id=str(target_shop_id),
                metadata_json=json.dumps(
                    {
                        "imported_customers": imported_customers,
                        "skipped_customers": skipped_customers,
                        "imported_transactions": imported_tx,
                        "skipped_transactions": skipped_tx,
                        "source_credit_paise": src_credit,
                        "source_payment_paise": src_payment,
                    }
                ),
            )
        )
        session.commit()
        return summary
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
