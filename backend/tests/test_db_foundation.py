"""Comprehensive automated tests for Phase 2 database foundation, migrations, and legacy import."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

from backend.database import Database as LegacyDatabase
from backend.db.config import get_database_config, redact_database_url
from backend.db.dev_seed import seed_development_data
from backend.db.legacy_migration import LegacyMigrationError, migrate_legacy_database
from backend.db.models import (
    Customer,
    CustomerConsent,
    LedgerTransaction,
    OtpChallenge,
    ReminderDeliveryLog,
    ReminderJob,
    Shop,
    ShopMembership,
    User,
)
from backend.db.session import create_db_engine, create_session_factory, session_scope


def _alembic_cfg(db_url: str) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def _migrated_session_factory(tmp_path: Path, name: str = "r3.db"):
    db_file = tmp_path / name
    cfg = get_database_config(env="test", sqlite_path=str(db_file), seed_demo=False)
    command.upgrade(_alembic_cfg(cfg.database_url), "head")
    engine = create_db_engine(cfg)
    return cfg, engine, create_session_factory(engine)


def test_database_config_validation_and_secret_redaction(tmp_path: Path):
    with pytest.raises(ValueError):
        get_database_config(env="production", database_url="")

    with pytest.raises(ValueError):
        get_database_config(env="production", database_url="sqlite:///./local.db")

    prod_cfg = get_database_config(
        env="production",
        database_url="postgres://user:supersecret@db.neon.tech:5432/voicekhata",
        seed_demo=True,
    )
    assert prod_cfg.is_postgresql is True
    assert prod_cfg.is_sqlite is False
    assert prod_cfg.seed_demo_allowed is False
    assert prod_cfg.database_url.startswith("postgresql+psycopg://")
    assert "supersecret" not in prod_cfg.redacted_url()
    assert "***@" in prod_cfg.redacted_url()
    assert redact_database_url("sqlite:///./test.db") == "sqlite:///./test.db"

    dev_cfg = get_database_config(env="development", sqlite_path=str(tmp_path / "dev.db"))
    assert dev_cfg.is_sqlite is True


def test_sqlite_foreign_keys_and_session_rollback(tmp_path: Path):
    _, engine, factory = _migrated_session_factory(tmp_path)
    with engine.connect() as conn:
        fk_on = conn.execute(text("PRAGMA foreign_keys")).scalar_one()
        assert fk_on == 1

    with pytest.raises(RuntimeError):
        with session_scope(factory) as session:
            session.add(User(phone="+919999900001", display_name="Rollback User"))
            raise RuntimeError("boom")

    with session_scope(factory) as session:
        assert session.scalars(select(User)).all() == []


def test_alembic_upgrade_repeat_downgrade_reupgrade(tmp_path: Path):
    db_file = tmp_path / "alembic_cycle.db"
    cfg = get_database_config(env="test", sqlite_path=str(db_file))
    acfg = _alembic_cfg(cfg.database_url)

    command.upgrade(acfg, "head")
    command.upgrade(acfg, "head")  # idempotent repeat
    engine = create_db_engine(cfg)
    tables = set(inspect(engine).get_table_names())
    assert {
        "users",
        "otp_challenges",
        "auth_sessions",
        "shops",
        "shop_memberships",
        "customers",
        "customer_consents",
        "transactions",
        "reminder_jobs",
        "reminder_delivery_logs",
        "audit_events",
    }.issubset(tables)

    command.downgrade(acfg, "base")
    engine.dispose()
    engine2 = create_db_engine(cfg)
    assert set(inspect(engine2).get_table_names()) == {"alembic_version"}

    command.upgrade(acfg, "head")
    engine2.dispose()
    engine3 = create_db_engine(cfg)
    assert "transactions" in set(inspect(engine3).get_table_names())


def test_users_memberships_and_cross_shop_customers(tmp_path: Path):
    _, _, factory = _migrated_session_factory(tmp_path)
    with session_scope(factory) as session:
        u1 = User(phone="+919876543210", display_name="Owner A", is_verified=True)
        session.add(u1)
        session.flush()

        s1 = Shop(name="Shop A")
        s2 = Shop(name="Shop B")
        session.add_all([s1, s2])
        session.flush()

        session.add(ShopMembership(shop_id=s1.id, user_id=u1.id, role="OWNER"))
        session.flush()

    # Duplicate phone rejected
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(User(phone="+919876543210", display_name="Dup Phone"))

    # Duplicate (shop_id, user_id) membership rejected
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(ShopMembership(shop_id=1, user_id=1, role="EMPLOYEE"))

    # Identical customer names across different shops allowed
    with session_scope(factory) as session:
        session.add_all(
            [
                Customer(shop_id=1, name="Ramesh", normalized_name="ramesh"),
                Customer(shop_id=2, name="Ramesh", normalized_name="ramesh"),
            ]
        )


def test_transaction_constraints_cross_shop_reversal_and_restricted_delete(tmp_path: Path):
    _, _, factory = _migrated_session_factory(tmp_path)
    with session_scope(factory) as session:
        u = User(phone="+919800000001", display_name="Owner")
        s1 = Shop(name="Shop 1")
        s2 = Shop(name="Shop 2")
        session.add_all([u, s1, s2])
        session.flush()
        c1 = Customer(shop_id=s1.id, name="Cust 1", normalized_name="cust 1")
        c2 = Customer(shop_id=s2.id, name="Cust 2", normalized_name="cust 2")
        session.add_all([c1, c2])
        session.flush()

        # Valid credit in Shop 1 and same client_tx_id in Shop 2 (independent per shop)
        tx1 = LedgerTransaction(
            shop_id=s1.id,
            customer_id=c1.id,
            client_tx_id="tx-001",
            tx_type="CREDIT",
            amount_paise=10000,
            source="manual",
            created_by_user_id=u.id,
        )
        tx2 = LedgerTransaction(
            shop_id=s2.id,
            customer_id=c2.id,
            client_tx_id="tx-001",
            tx_type="CREDIT",
            amount_paise=20000,
            source="manual",
            created_by_user_id=u.id,
        )
        session.add_all([tx1, tx2])

    # Non-positive amount rejected
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(
                LedgerTransaction(
                    shop_id=1,
                    customer_id=1,
                    client_tx_id="tx-zero",
                    tx_type="CREDIT",
                    amount_paise=0,
                    source="manual",
                )
            )

    # Invalid tx_type rejected
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(
                LedgerTransaction(
                    shop_id=1,
                    customer_id=1,
                    client_tx_id="tx-badtype",
                    tx_type="BONUS",
                    amount_paise=500,
                    source="manual",
                )
            )

    # Duplicate client_tx_id within same shop rejected
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(
                LedgerTransaction(
                    shop_id=1,
                    customer_id=1,
                    client_tx_id="tx-001",
                    tx_type="PAYMENT",
                    amount_paise=500,
                    source="manual",
                )
            )

    # Cross-shop customer reference rejected by composite FK
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(
                LedgerTransaction(
                    shop_id=1,
                    customer_id=2,  # belongs to shop 2!
                    client_tx_id="tx-cross-shop",
                    tx_type="CREDIT",
                    amount_paise=500,
                    source="manual",
                )
            )

    # Cross-shop reversal reference rejected by composite FK
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(
                LedgerTransaction(
                    shop_id=1,
                    customer_id=1,
                    client_tx_id="tx-bad-rev",
                    tx_type="REVERSAL",
                    amount_paise=20000,
                    reverses_tx_id=2,  # belongs to shop 2!
                    source="manual",
                )
            )

    # Valid reversal succeeds, and second reversal of same tx is blocked
    with session_scope(factory) as session:
        session.add(
            LedgerTransaction(
                shop_id=1,
                customer_id=1,
                client_tx_id="tx-rev-1",
                tx_type="REVERSAL",
                amount_paise=10000,
                reverses_tx_id=1,
                source="manual",
            )
        )
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(
                LedgerTransaction(
                    shop_id=1,
                    customer_id=1,
                    client_tx_id="tx-rev-2",
                    tx_type="REVERSAL",
                    amount_paise=10000,
                    reverses_tx_id=1,
                    source="manual",
                )
            )

    # Restricted deletion of customer with financial history
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            cust = session.get(Customer, 1)
            session.delete(cust)


def test_reminders_uniqueness_and_independent_consents(tmp_path: Path):
    _, _, factory = _migrated_session_factory(tmp_path)
    now = datetime.now(timezone.utc)
    with session_scope(factory) as session:
        s = Shop(name="Reminder Shop")
        session.add(s)
        session.flush()
        c = Customer(shop_id=s.id, name="Anita", normalized_name="anita", phone="+919800000010")
        session.add(c)
        session.flush()

        wa = CustomerConsent(shop_id=s.id, customer_id=c.id, channel="WHATSAPP", is_consented=True)
        sms = CustomerConsent(shop_id=s.id, customer_id=c.id, channel="SMS")
        session.add_all([wa, sms])
        session.flush()
        assert sms.is_consented is False

        job = ReminderJob(shop_id=s.id, billing_period="2026-12", scheduled_at=now)
        session.add(job)
        session.flush()

        session.add(
            ReminderDeliveryLog(
                job_id=job.id,
                shop_id=s.id,
                customer_id=c.id,
                channel="WHATSAPP",
                billing_period="2026-12",
                status="SIMULATED",
                is_simulated=True,
                message_text="Test",
            )
        )

    # Duplicate monthly job for same shop + period rejected
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(ReminderJob(shop_id=1, billing_period="2026-12", scheduled_at=now))

    # Duplicate logical delivery (shop, customer, period, channel) rejected
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(
                ReminderDeliveryLog(
                    job_id=1,
                    shop_id=1,
                    customer_id=1,
                    channel="WHATSAPP",
                    billing_period="2026-12",
                    status="SIMULATED",
                )
            )


def test_legacy_migration_reconciliation_idempotency_and_rollback(tmp_path: Path):
    # Create disposable Round 2 legacy database
    legacy_path = tmp_path / "legacy_r2.db"
    legacy_db = LegacyDatabase(str(legacy_path))
    legacy_db.init_schema()
    legacy_db.seed_demo_data_if_empty()

    _, _, factory = _migrated_session_factory(tmp_path, "r3_dest.db")
    with session_scope(factory) as session:
        shop = Shop(name="Migrated Shop")
        session.add(shop)
        session.flush()
        shop_id = shop.id

    # Dry run makes zero writes
    dry_summary = migrate_legacy_database(
        source_db_path=legacy_path,
        session_factory=factory,
        target_shop_id=shop_id,
        dry_run=True,
    )
    assert dry_summary.reconciled is True
    assert dry_summary.source_customers == 5
    assert dry_summary.source_transactions == 8
    with session_scope(factory) as session:
        assert session.scalars(select(Customer)).all() == []

    # Rollback on failure leaves destination clean
    with pytest.raises(LegacyMigrationError):
        migrate_legacy_database(
            source_db_path=legacy_path,
            session_factory=factory,
            target_shop_id=shop_id,
            _fail_after_customers_hook=True,
        )
    with session_scope(factory) as session:
        assert session.scalars(select(Customer)).all() == []

    # Actual import + reconciliation
    summary = migrate_legacy_database(
        source_db_path=legacy_path,
        session_factory=factory,
        target_shop_id=shop_id,
        dry_run=False,
    )
    assert summary.imported_customers == 5
    assert summary.imported_transactions == 8
    assert summary.source_credit_paise == 346500
    assert summary.source_payment_paise == 130000
    assert summary.reconciled is True

    # Repeat import skips duplicates cleanly
    repeat = migrate_legacy_database(
        source_db_path=legacy_path,
        session_factory=factory,
        target_shop_id=shop_id,
        dry_run=False,
    )
    assert repeat.imported_customers == 0
    assert repeat.imported_transactions == 0
    assert repeat.skipped_customers == 5
    assert repeat.skipped_transactions == 8


def test_dev_seed_multi_shop_and_production_guard(tmp_path: Path):
    prod_cfg = get_database_config(
        env="production",
        database_url="postgresql+psycopg://u:p@localhost/db",
        seed_demo=True,
    )
    assert prod_cfg.seed_demo_allowed is False

    cfg, _, factory = _migrated_session_factory(tmp_path, "seed_test.db")
    cfg_seed = get_database_config(env="development", sqlite_path=str(tmp_path / "seed_test.db"), seed_demo=True)
    assert seed_development_data(config=cfg_seed, session_factory=factory) is True
    assert seed_development_data(config=cfg_seed, session_factory=factory) is False  # idempotent
    with session_scope(factory) as session:
        shops = session.scalars(select(Shop)).all()
        assert len(shops) == 2


def test_phase2_corrective_integrity_constraints(tmp_path: Path):
    # Legacy DB targeting refused
    with pytest.raises(ValueError):
        get_database_config(env="development", sqlite_path=str(tmp_path / "voicekhata.db"))

    _, _, factory = _migrated_session_factory(tmp_path, "corrective.db")
    now = datetime.now(timezone.utc)
    with session_scope(factory) as session:
        s = Shop(name="Integrity Shop")
        session.add(s)
        session.flush()
        c = Customer(shop_id=s.id, name="Test Cust", normalized_name="test cust")
        session.add(c)
        session.flush()
        tx = LedgerTransaction(
            shop_id=s.id,
            customer_id=c.id,
            client_tx_id="base-tx",
            tx_type="CREDIT",
            amount_paise=1000,
            source="manual",
        )
        session.add(tx)
        session.flush()
        job = ReminderJob(shop_id=s.id, billing_period="2026-12", scheduled_at=now)
        session.add(job)

    # Fractional paise rejected at SQLite level
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.execute(
                text(
                    "INSERT INTO transactions (shop_id, customer_id, client_tx_id, tx_type, amount_paise, note, source, created_at) "
                    "VALUES (1, 1, 'frac-1', 'CREDIT', 12.5, '', 'manual', :ts)"
                ),
                {"ts": now.isoformat()},
            )

    # CREDIT with reverses_tx_id rejected
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(
                LedgerTransaction(
                    shop_id=1,
                    customer_id=1,
                    client_tx_id="bad-credit-rev",
                    tx_type="CREDIT",
                    amount_paise=500,
                    reverses_tx_id=1,
                    source="manual",
                )
            )

    # REVERSAL without reverses_tx_id rejected
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(
                LedgerTransaction(
                    shop_id=1,
                    customer_id=1,
                    client_tx_id="bad-rev-null",
                    tx_type="REVERSAL",
                    amount_paise=500,
                    reverses_tx_id=None,
                    source="manual",
                )
            )

    # Self-reversal rejected
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.execute(
                text(
                    "INSERT INTO transactions (id, shop_id, customer_id, client_tx_id, tx_type, amount_paise, note, source, reverses_tx_id, created_at) "
                    "VALUES (99, 1, 1, 'self-rev', 'REVERSAL', 500, '', 'manual', 99, :ts)"
                ),
                {"ts": now.isoformat()},
            )

    # Reminder delivery billing_period mismatch with parent job rejected
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(
                ReminderDeliveryLog(
                    job_id=1,
                    shop_id=1,
                    customer_id=1,
                    channel="SMS",
                    billing_period="2026-11",  # parent job is 2026-12!
                    status="SIMULATED",
                )
            )
