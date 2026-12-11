"""Normalized SQLAlchemy 2.x ORM models for VoiceKhata Round 3.

Monetary convention:
- All money is stored strictly as integer paise (`BIGINT`, 1 INR = 100 paise).
- `CREDIT` increases customer outstanding balance (`+amount_paise`).
- `PAYMENT` decreases customer outstanding balance (`-amount_paise`).
- `REVERSAL` points to `reverses_tx_id` (same shop and same customer enforced by
  composite foreign key) and negates the effect of the referenced transaction.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# BigInteger on PostgreSQL, INTEGER on SQLite (required for SQLite AUTOINCREMENT)
PKBigInt = BigInteger().with_variant(Integer(), "sqlite")


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    """Base class for all Round 3 ORM models."""


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(PKBigInt, primary_key=True, autoincrement=True)
    phone: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    preferred_language: Mapped[str] = mapped_column(String(16), nullable=False, default="en-IN")
    is_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    phone_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    password_hash: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    password_algo: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    password_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    credential_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="ACTIVE")
    terms_accepted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    __table_args__ = (
        CheckConstraint("status IN ('ACTIVE', 'SUSPENDED', 'DISABLED')", name="ck_users_status"),
    )


class OtpChallenge(Base):
    __tablename__ = "otp_challenges"

    id: Mapped[int] = mapped_column(PKBigInt, primary_key=True, autoincrement=True)
    phone: Mapped[str] = mapped_column(String(20), nullable=False)
    otp_digest: Mapped[str] = mapped_column(String(128), nullable=False)
    purpose: Mapped[str] = mapped_column(String(24), nullable=False)
    payload_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    failed_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    __table_args__ = (
        CheckConstraint(
            "purpose IN ('REGISTER', 'LOGIN', 'RECOVERY', 'JOIN_INVITE')",
            name="ck_otp_purpose",
        ),
        CheckConstraint("failed_attempts >= 0", name="ck_otp_failed_attempts"),
        Index("ix_otp_challenges_phone_created", "phone", "created_at"),
    )


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    id: Mapped[int] = mapped_column(PKBigInt, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        PKBigInt, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    refresh_token_digest: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    family_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    parent_session_id: Mapped[Optional[int]] = mapped_column(
        PKBigInt, ForeignKey("auth_sessions.id", ondelete="RESTRICT"), nullable=True
    )
    active_shop_id: Mapped[Optional[int]] = mapped_column(
        PKBigInt, ForeignKey("shops.id", ondelete="RESTRICT"), nullable=True
    )
    shop_context_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    credential_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    last_used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    __table_args__ = (
        Index("ix_auth_sessions_user_active", "user_id", "revoked_at"),
        Index("ix_auth_sessions_family_active", "family_id", "revoked_at"),
    )


class AuthRateLimitEvent(Base):
    __tablename__ = "auth_rate_limit_events"

    id: Mapped[int] = mapped_column(PKBigInt, primary_key=True, autoincrement=True)
    scope_type: Mapped[str] = mapped_column(String(16), nullable=False)
    scope_key: Mapped[str] = mapped_column(String(64), nullable=False)
    event_kind: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    __table_args__ = (
        CheckConstraint("scope_type IN ('PHONE', 'IP')", name="ck_auth_rl_scope_type"),
        CheckConstraint(
            "event_kind IN ('OTP_ISSUED', 'OTP_COOLDOWN_REJECTED', 'PASSWORD_LOGIN_ATTEMPT', 'PASSWORD_RECOVERY_ATTEMPT', 'PASSWORD_CHANGE_ATTEMPT', 'PASSWORD_REGISTER_ATTEMPT', 'RECOVERY_CODES_REGENERATE_ATTEMPT', 'PASSWORD_ENROLL_ATTEMPT')",
            name="ck_auth_rl_event_kind",
        ),
        Index(
            "ix_auth_rate_limit_lookup",
            "scope_type",
            "scope_key",
            "event_kind",
            "created_at",
        ),
    )


class AuthRefreshInflight(Base):
    __tablename__ = "auth_refresh_inflight"

    token_digest: Mapped[str] = mapped_column(String(128), primary_key=True)
    worker_id: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AuthRecoveryCode(Base):
    __tablename__ = "auth_recovery_codes"

    id: Mapped[int] = mapped_column(PKBigInt, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        PKBigInt, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    batch_id: Mapped[str] = mapped_column(String(64), nullable=False)
    code_digest: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_auth_recovery_codes_user_active", "user_id", "used_at", "revoked_at"),
    )


class AuthRegistrationGrant(Base):
    __tablename__ = "auth_registration_grants"

    id: Mapped[int] = mapped_column(PKBigInt, primary_key=True, autoincrement=True)
    bound_phone: Mapped[str] = mapped_column(String(20), nullable=False)
    grant_digest: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    issued_by: Mapped[str] = mapped_column(String(120), nullable=False, default="operator-cli")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    consumed_by_user_id: Mapped[Optional[int]] = mapped_column(
        PKBigInt, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    __table_args__ = (
        Index("ix_auth_reg_grants_phone_active", "bound_phone", "consumed_at", "revoked_at"),
    )


class Shop(Base):
    __tablename__ = "shops"

    id: Mapped[int] = mapped_column(PKBigInt, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    location: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    default_language: Mapped[str] = mapped_column(String(16), nullable=False, default="en-IN")
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="Asia/Kolkata")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="ACTIVE")
    auto_reminders_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reminder_time_local: Mapped[str] = mapped_column(String(5), nullable=False, default="09:00")
    reminder_sms_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    reminder_whatsapp_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    reminder_mode: Mapped[str] = mapped_column(String(24), nullable=False, default="MANUAL_SMS")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    __table_args__ = (
        CheckConstraint("status IN ('ACTIVE', 'ARCHIVED', 'SUSPENDED')", name="ck_shops_status"),
        CheckConstraint("reminder_mode IN ('MANUAL_SMS', 'SIMULATION')", name="ck_shops_reminder_mode"),
    )


class ShopMembership(Base):
    __tablename__ = "shop_memberships"

    id: Mapped[int] = mapped_column(PKBigInt, primary_key=True, autoincrement=True)
    shop_id: Mapped[int] = mapped_column(
        PKBigInt, ForeignKey("shops.id", ondelete="RESTRICT"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        PKBigInt, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="ACTIVE")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    __table_args__ = (
        UniqueConstraint("shop_id", "user_id", name="uq_shop_memberships_shop_user"),
        CheckConstraint("role IN ('OWNER', 'EMPLOYEE')", name="ck_shop_memberships_role"),
        CheckConstraint("status IN ('ACTIVE', 'INVITED', 'REVOKED')", name="ck_shop_memberships_status"),
        Index("ix_shop_memberships_user_shop", "user_id", "shop_id"),
    )


class Customer(Base):
    __tablename__ = "customers"

    id: Mapped[int] = mapped_column(PKBigInt, primary_key=True, autoincrement=True)
    shop_id: Mapped[int] = mapped_column(
        PKBigInt, ForeignKey("shops.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(120), nullable=False)
    phone: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    address: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    preferred_language: Mapped[str] = mapped_column(String(16), nullable=False, default="en-IN")
    is_archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    __table_args__ = (
        UniqueConstraint("id", "shop_id", name="uq_customers_id_shop"),
        Index("ix_customers_shop_active", "shop_id", "is_archived"),
        Index("ix_customers_shop_norm_name", "shop_id", "normalized_name"),
        Index("ix_customers_shop_phone", "shop_id", "phone"),
    )


class CustomerConsent(Base):
    __tablename__ = "customer_consents"

    id: Mapped[int] = mapped_column(PKBigInt, primary_key=True, autoincrement=True)
    shop_id: Mapped[int] = mapped_column(
        PKBigInt, ForeignKey("shops.id", ondelete="RESTRICT"), nullable=False
    )
    customer_id: Mapped[int] = mapped_column(PKBigInt, nullable=False)
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    is_consented: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    consented_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    consent_source: Mapped[str] = mapped_column(String(32), nullable=False, default="manual")
    consent_revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    consent_purpose: Mapped[str] = mapped_column(String(48), nullable=False, default="MONTHLY_BALANCE_REMINDER")
    consent_recipient_phone: Mapped[str] = mapped_column(String(24), nullable=False, default="")
    actor_user_id: Mapped[Optional[int]] = mapped_column(
        PKBigInt, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    notice_version: Mapped[str] = mapped_column(String(32), nullable=False, default="v1")
    metadata_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["customer_id", "shop_id"],
            ["customers.id", "customers.shop_id"],
            ondelete="RESTRICT",
            name="fk_customer_consents_customer_shop",
        ),
        UniqueConstraint("shop_id", "customer_id", "channel", name="uq_customer_consents_shop_cust_chan"),
        CheckConstraint("channel IN ('WHATSAPP', 'SMS')", name="ck_customer_consents_channel"),
    )


class LedgerTransaction(Base):
    __tablename__ = "transactions"

    id: Mapped[int] = mapped_column(PKBigInt, primary_key=True, autoincrement=True)
    shop_id: Mapped[int] = mapped_column(
        PKBigInt, ForeignKey("shops.id", ondelete="RESTRICT"), nullable=False
    )
    customer_id: Mapped[int] = mapped_column(PKBigInt, nullable=False)
    client_tx_id: Mapped[str] = mapped_column(String(128), nullable=False)
    tx_type: Mapped[str] = mapped_column(String(16), nullable=False)
    amount_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    note: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    source: Mapped[str] = mapped_column(String(24), nullable=False, default="manual")
    created_by_user_id: Mapped[Optional[int]] = mapped_column(
        PKBigInt, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    reverses_tx_id: Mapped[Optional[int]] = mapped_column(PKBigInt, nullable=True)
    raw_transcript: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    language_hint: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    __table_args__ = (
        ForeignKeyConstraint(
            ["customer_id", "shop_id"],
            ["customers.id", "customers.shop_id"],
            ondelete="RESTRICT",
            name="fk_transactions_customer_shop",
        ),
        ForeignKeyConstraint(
            ["reverses_tx_id", "shop_id", "customer_id"],
            ["transactions.id", "transactions.shop_id", "transactions.customer_id"],
            ondelete="RESTRICT",
            name="fk_transactions_reversal_same_shop_customer",
        ),
        UniqueConstraint("shop_id", "client_tx_id", name="uq_transactions_shop_client_tx"),
        UniqueConstraint("id", "shop_id", "customer_id", name="uq_transactions_id_shop_customer"),
        CheckConstraint("amount_paise > 0", name="ck_transactions_positive_amount"),
        CheckConstraint("amount_paise = CAST(amount_paise AS BIGINT)", name="ck_transactions_integer_paise"),
        CheckConstraint("tx_type IN ('CREDIT', 'PAYMENT', 'REVERSAL')", name="ck_transactions_type"),
        CheckConstraint(
            "(tx_type = 'REVERSAL' AND reverses_tx_id IS NOT NULL) OR "
            "(tx_type IN ('CREDIT', 'PAYMENT') AND reverses_tx_id IS NULL)",
            name="ck_transactions_reversal_ref_consistency",
        ),
        CheckConstraint(
            "reverses_tx_id IS NULL OR reverses_tx_id != id",
            name="ck_transactions_no_self_reversal",
        ),
        CheckConstraint(
            "source IN ('voice', 'typed', 'manual', 'migration', 'system')",
            name="ck_transactions_source",
        ),
        Index("ix_transactions_shop_customer_created", "shop_id", "customer_id", "created_at"),
        Index("ix_transactions_shop_created", "shop_id", "created_at"),
        Index(
            "uq_transactions_single_reversal",
            "shop_id",
            "reverses_tx_id",
            unique=True,
            sqlite_where=text("reverses_tx_id IS NOT NULL"),
            postgresql_where=text("reverses_tx_id IS NOT NULL"),
        ),
    )


class ReminderJob(Base):
    __tablename__ = "reminder_jobs"

    id: Mapped[int] = mapped_column(PKBigInt, primary_key=True, autoincrement=True)
    shop_id: Mapped[int] = mapped_column(
        PKBigInt, ForeignKey("shops.id", ondelete="RESTRICT"), nullable=False
    )
    billing_period: Mapped[str] = mapped_column(String(7), nullable=False)  # YYYY-MM (shop local)
    delivery_namespace: Mapped[str] = mapped_column(String(16), nullable=False, default="SIMULATION")
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PENDING")
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    __table_args__ = (
        UniqueConstraint("shop_id", "billing_period", "delivery_namespace", name="uq_reminder_jobs_shop_period_ns"),
        UniqueConstraint("id", "shop_id", name="uq_reminder_jobs_id_shop"),
        UniqueConstraint("id", "shop_id", "billing_period", name="uq_reminder_jobs_id_shop_period"),
        CheckConstraint(
            "delivery_namespace IN ('MANUAL_SMS', 'SIMULATION', 'TEST', 'LIVE')",
            name="ck_reminder_jobs_namespace",
        ),
        CheckConstraint(
            "status IN ('PENDING', 'RUNNING', 'COMPLETED', 'PARTIAL', 'FAILED')",
            name="ck_reminder_jobs_status",
        ),
        CheckConstraint("retry_count >= 0", name="ck_reminder_jobs_retry_count"),
        Index("ix_reminder_jobs_status_scheduled", "status", "scheduled_at"),
    )


class ReminderDeliveryLog(Base):
    __tablename__ = "reminder_delivery_logs"

    id: Mapped[int] = mapped_column(PKBigInt, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(PKBigInt, nullable=False)
    shop_id: Mapped[int] = mapped_column(
        PKBigInt, ForeignKey("shops.id", ondelete="RESTRICT"), nullable=False
    )
    customer_id: Mapped[int] = mapped_column(PKBigInt, nullable=False)
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    billing_period: Mapped[str] = mapped_column(String(7), nullable=False)
    delivery_namespace: Mapped[str] = mapped_column(String(16), nullable=False, default="SIMULATION")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PENDING")
    provider_message_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_retry_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_attempt_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    eligibility_reason: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    planned_amount_paise: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    processed_amount_paise: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    recipient_phone: Mapped[Optional[str]] = mapped_column(String(24), nullable=True)
    consent_granted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    consent_revision: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    processing_origin: Mapped[str] = mapped_column(String(16), nullable=False, default="MANUAL")
    provider_name: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    provider_account_ref: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    provider_sender_ref: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    provider_template_id: Mapped[Optional[str]] = mapped_column(String(96), nullable=True)
    provider_ack_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    delivered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    outcome_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    message_language: Mapped[str] = mapped_column(String(16), nullable=False, default="en-IN")
    template_version: Mapped[str] = mapped_column(String(32), nullable=False, default="v1")
    claim_token: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    lease_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    is_simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    message_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    prepared_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    handoff_requested_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    user_reported_sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    prepared_by_user_id: Mapped[Optional[int]] = mapped_column(
        PKBigInt, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    handoff_by_user_id: Mapped[Optional[int]] = mapped_column(
        PKBigInt, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    reported_sent_by_user_id: Mapped[Optional[int]] = mapped_column(
        PKBigInt, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    status_reason: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["job_id", "shop_id", "billing_period"],
            ["reminder_jobs.id", "reminder_jobs.shop_id", "reminder_jobs.billing_period"],
            ondelete="RESTRICT",
            name="fk_reminder_logs_job_shop_period",
        ),
        ForeignKeyConstraint(
            ["customer_id", "shop_id"],
            ["customers.id", "customers.shop_id"],
            ondelete="RESTRICT",
            name="fk_reminder_logs_customer_shop",
        ),
        UniqueConstraint(
            "shop_id",
            "customer_id",
            "billing_period",
            "channel",
            "delivery_namespace",
            name="uq_reminder_logs_logical_ns",
        ),
        CheckConstraint("channel IN ('WHATSAPP', 'SMS')", name="ck_reminder_logs_channel"),
        CheckConstraint(
            "delivery_namespace IN ('MANUAL_SMS', 'SIMULATION', 'TEST', 'LIVE')",
            name="ck_reminder_logs_namespace",
        ),
        CheckConstraint(
            "status IN ('PENDING', 'PROCESSING', 'QUEUED', 'SIMULATED', 'TEST_COMPLETED', 'PROVIDER_ACCEPTED', 'SENT', 'DELIVERED', 'READ', 'RETRY_PENDING', 'DELIVERY_UNKNOWN', 'FAILED', 'FAILED_PERMANENT', 'SKIPPED', 'CANCELLED', 'DUE', 'PREPARED', 'HANDOFF_REQUESTED', 'USER_REPORTED_SENT', 'INELIGIBLE', 'EXPIRED')",
            name="ck_reminder_logs_status",
        ),
        CheckConstraint("attempt_count >= 0", name="ck_reminder_logs_attempt_count"),
        Index("ix_reminder_logs_shop_period_channel", "shop_id", "billing_period", "channel"),
        Index("ix_reminder_logs_claim_due", "status", "next_retry_at", "lease_expires_at"),
    )


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(PKBigInt, primary_key=True, autoincrement=True)
    shop_id: Mapped[Optional[int]] = mapped_column(
        PKBigInt, ForeignKey("shops.id", ondelete="RESTRICT"), nullable=True
    )
    actor_user_id: Mapped[Optional[int]] = mapped_column(
        PKBigInt, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    metadata_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    __table_args__ = (
        Index("ix_audit_events_shop_created", "shop_id", "created_at"),
    )


class EmployeeInvitation(Base):
    __tablename__ = "employee_invitations"

    id: Mapped[int] = mapped_column(PKBigInt, primary_key=True, autoincrement=True)
    shop_id: Mapped[int] = mapped_column(
        PKBigInt, ForeignKey("shops.id", ondelete="RESTRICT"), nullable=False
    )
    invited_phone: Mapped[str] = mapped_column(String(20), nullable=False)
    employee_name: Mapped[str] = mapped_column(String(120), nullable=False)
    intended_role: Mapped[str] = mapped_column(String(20), nullable=False, default="EMPLOYEE")
    invited_by_user_id: Mapped[int] = mapped_column(
        PKBigInt, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    invite_secret_digest: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    accepted_by_user_id: Mapped[Optional[int]] = mapped_column(
        PKBigInt, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PENDING")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    __table_args__ = (
        CheckConstraint("intended_role IN ('EMPLOYEE')", name="ck_emp_invitations_role"),
        CheckConstraint(
            "status IN ('PENDING', 'ACCEPTED', 'EXPIRED', 'REVOKED')",
            name="ck_emp_invitations_status",
        ),
        Index(
            "uq_emp_invitations_pending_shop_phone",
            "shop_id",
            "invited_phone",
            unique=True,
            sqlite_where=text("status = 'PENDING'"),
            postgresql_where=text("status = 'PENDING'"),
        ),
        Index("ix_emp_invitations_phone_status", "invited_phone", "status"),
    )


class ReminderDeliveryAttempt(Base):
    __tablename__ = "reminder_delivery_attempts"

    id: Mapped[int] = mapped_column(PKBigInt, primary_key=True, autoincrement=True)
    log_id: Mapped[int] = mapped_column(
        PKBigInt, ForeignKey("reminder_delivery_logs.id", ondelete="RESTRICT"), nullable=False
    )
    shop_id: Mapped[int] = mapped_column(
        PKBigInt, ForeignKey("shops.id", ondelete="RESTRICT"), nullable=False
    )
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    delivery_namespace: Mapped[str] = mapped_column(String(16), nullable=False, default="SIMULATION")
    attempt_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    provider_name: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_account_ref: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    provider_sender_ref: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    provider_ack_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="STARTED")
    outcome_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    provider_message_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    consent_revision_snapshot: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    amount_snapshot_paise: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    retryable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    estimated_cost_minor_units: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    cost_currency: Mapped[str] = mapped_column(String(8), nullable=False, default="INR")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    __table_args__ = (
        Index("ix_rem_attempts_log_num", "log_id", "attempt_number"),
        Index("ix_rem_attempts_provider_msg", "provider_name", "provider_message_id"),
    )


class WebhookEventRecord(Base):
    __tablename__ = "webhook_event_records"

    id: Mapped[int] = mapped_column(PKBigInt, primary_key=True, autoincrement=True)
    provider_name: Mapped[str] = mapped_column(String(32), nullable=False)
    event_fingerprint: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    provider_account_ref: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    provider_message_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    shop_id: Mapped[Optional[int]] = mapped_column(PKBigInt, nullable=True)
    log_id: Mapped[Optional[int]] = mapped_column(PKBigInt, nullable=True)
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class ShopMessagingQuota(Base):
    __tablename__ = "shop_messaging_quotas"

    id: Mapped[int] = mapped_column(PKBigInt, primary_key=True, autoincrement=True)
    shop_id: Mapped[int] = mapped_column(
        PKBigInt, ForeignKey("shops.id", ondelete="RESTRICT"), nullable=False, unique=True
    )
    daily_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    monthly_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=1000)
    daily_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    monthly_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    usage_date: Mapped[str] = mapped_column(String(10), nullable=False, default="")
    usage_month: Mapped[str] = mapped_column(String(7), nullable=False, default="")
    max_monthly_budget_paise: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    spent_monthly_paise: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )
