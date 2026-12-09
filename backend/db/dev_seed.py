"""Explicit development-only multi-shop synthetic data seeder for Round 3."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from backend.models import normalize_name

from .config import DatabaseConfig
from .models import (
    Customer,
    CustomerConsent,
    LedgerTransaction,
    Shop,
    ShopMembership,
    User,
)


def seed_development_data(
    *,
    config: DatabaseConfig,
    session_factory: sessionmaker[Session],
) -> bool:
    """Seed two isolated synthetic shops for multi-tenant development/testing.

    Never executes in production (`VOICEKHATA_ENV=production`) or when
    `seed_demo_allowed` is False.
    """
    if config.env == "production" or not config.seed_demo_allowed:
        return False

    session = session_factory()
    try:
        existing = session.scalar(select(Shop.id).limit(1))
        if existing is not None:
            return False

        owner1 = User(
            phone="+919876500001",
            display_name="Lakshmi Narayana (Dev Owner 1)",
            preferred_language="te-IN",
            is_verified=True,
        )
        emp1 = User(
            phone="+919876500002",
            display_name="Ravi Teja (Dev Employee 1)",
            preferred_language="en-IN",
            is_verified=True,
        )
        owner2 = User(
            phone="+919876500003",
            display_name="Mahesh Gupta (Dev Owner 2)",
            preferred_language="hi-IN",
            is_verified=True,
        )
        session.add_all([owner1, emp1, owner2])
        session.flush()

        shop1 = Shop(
            name="Sri Lakshmi Kirana Store (Dev)",
            location="Hyderabad",
            default_language="te-IN",
            timezone="Asia/Kolkata",
        )
        shop2 = Shop(
            name="Annapurna General Store (Dev)",
            location="Bengaluru",
            default_language="hi-IN",
            timezone="Asia/Kolkata",
        )
        session.add_all([shop1, shop2])
        session.flush()

        session.add_all(
            [
                ShopMembership(shop_id=shop1.id, user_id=owner1.id, role="OWNER", status="ACTIVE"),
                ShopMembership(shop_id=shop1.id, user_id=emp1.id, role="EMPLOYEE", status="ACTIVE"),
                ShopMembership(shop_id=shop2.id, user_id=owner2.id, role="OWNER", status="ACTIVE"),
            ]
        )

        c1 = Customer(
            shop_id=shop1.id,
            name="Ramesh Reddy",
            normalized_name=normalize_name("Ramesh Reddy"),
            phone="+919848011223",
            preferred_language="te-IN",
        )
        c2 = Customer(
            shop_id=shop2.id,
            name="Ramesh Reddy",
            normalized_name=normalize_name("Ramesh Reddy"),
            phone="+919900011223",
            preferred_language="kn-IN",
        )
        session.add_all([c1, c2])
        session.flush()

        # Default consents remain False unless explicitly granted
        session.add_all(
            [
                CustomerConsent(
                    shop_id=shop1.id,
                    customer_id=c1.id,
                    channel="WHATSAPP",
                    is_consented=False,
                    consent_source="dev_seed",
                ),
                CustomerConsent(
                    shop_id=shop1.id,
                    customer_id=c1.id,
                    channel="SMS",
                    is_consented=False,
                    consent_source="dev_seed",
                ),
            ]
        )

        session.add_all(
            [
                LedgerTransaction(
                    shop_id=shop1.id,
                    customer_id=c1.id,
                    client_tx_id="dev-seed-s1-001",
                    tx_type="CREDIT",
                    amount_paise=50000,
                    note="Monthly rice & dal",
                    source="manual",
                    created_by_user_id=owner1.id,
                ),
                LedgerTransaction(
                    shop_id=shop2.id,
                    customer_id=c2.id,
                    client_tx_id="dev-seed-s2-001",
                    tx_type="CREDIT",
                    amount_paise=25000,
                    note="Groceries",
                    source="manual",
                    created_by_user_id=owner2.id,
                ),
            ]
        )
        session.commit()
        return True
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
