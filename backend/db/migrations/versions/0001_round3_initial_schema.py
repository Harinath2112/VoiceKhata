"""Round 3 initial multi-tenant PostgreSQL/SQLite schema.

Revision ID: 0001_round3_initial
Revises: None
Create Date: 2026-12-09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0001_round3_initial"
down_revision = None
branch_labels = None
depends_on = None

PKBigInt = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", PKBigInt, autoincrement=True, nullable=False),
        sa.Column("phone", sa.String(length=20), nullable=False),
        sa.Column("display_name", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("preferred_language", sa.String(length=16), nullable=False, server_default="en-IN"),
        sa.Column("is_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="ACTIVE"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('ACTIVE', 'SUSPENDED', 'DISABLED')", name="ck_users_status"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("phone"),
    )

    op.create_table(
        "otp_challenges",
        sa.Column("id", PKBigInt, autoincrement=True, nullable=False),
        sa.Column("phone", sa.String(length=20), nullable=False),
        sa.Column("otp_digest", sa.String(length=128), nullable=False),
        sa.Column("purpose", sa.String(length=24), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("failed_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("purpose IN ('REGISTER', 'LOGIN', 'RECOVERY')", name="ck_otp_purpose"),
        sa.CheckConstraint("failed_attempts >= 0", name="ck_otp_failed_attempts"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_otp_challenges_phone_created", "otp_challenges", ["phone", "created_at"])

    op.create_table(
        "auth_sessions",
        sa.Column("id", PKBigInt, autoincrement=True, nullable=False),
        sa.Column("user_id", PKBigInt, nullable=False),
        sa.Column("refresh_token_digest", sa.String(length=128), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("refresh_token_digest"),
    )
    op.create_index("ix_auth_sessions_user_active", "auth_sessions", ["user_id", "revoked_at"])

    op.create_table(
        "shops",
        sa.Column("id", PKBigInt, autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("location", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("default_language", sa.String(length=16), nullable=False, server_default="en-IN"),
        sa.Column("timezone", sa.String(length=64), nullable=False, server_default="Asia/Kolkata"),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="ACTIVE"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('ACTIVE', 'ARCHIVED', 'SUSPENDED')", name="ck_shops_status"),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_table(
        "shop_memberships",
        sa.Column("id", PKBigInt, autoincrement=True, nullable=False),
        sa.Column("shop_id", PKBigInt, nullable=False),
        sa.Column("user_id", PKBigInt, nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="ACTIVE"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("role IN ('OWNER', 'EMPLOYEE')", name="ck_shop_memberships_role"),
        sa.CheckConstraint("status IN ('ACTIVE', 'INVITED', 'REVOKED')", name="ck_shop_memberships_status"),
        sa.ForeignKeyConstraint(["shop_id"], ["shops.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("shop_id", "user_id", name="uq_shop_memberships_shop_user"),
    )
    op.create_index("ix_shop_memberships_user_shop", "shop_memberships", ["user_id", "shop_id"])

    op.create_table(
        "customers",
        sa.Column("id", PKBigInt, autoincrement=True, nullable=False),
        sa.Column("shop_id", PKBigInt, nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("normalized_name", sa.String(length=120), nullable=False),
        sa.Column("phone", sa.String(length=20), nullable=True),
        sa.Column("address", sa.String(length=300), nullable=True),
        sa.Column("preferred_language", sa.String(length=16), nullable=False, server_default="en-IN"),
        sa.Column("is_archived", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["shop_id"], ["shops.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "shop_id", name="uq_customers_id_shop"),
    )
    op.create_index("ix_customers_shop_active", "customers", ["shop_id", "is_archived"])
    op.create_index("ix_customers_shop_norm_name", "customers", ["shop_id", "normalized_name"])
    op.create_index("ix_customers_shop_phone", "customers", ["shop_id", "phone"])

    op.create_table(
        "customer_consents",
        sa.Column("id", PKBigInt, autoincrement=True, nullable=False),
        sa.Column("shop_id", PKBigInt, nullable=False),
        sa.Column("customer_id", PKBigInt, nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("is_consented", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("consented_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consent_source", sa.String(length=32), nullable=False, server_default="manual"),
        sa.Column("metadata_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("channel IN ('WHATSAPP', 'SMS')", name="ck_customer_consents_channel"),
        sa.ForeignKeyConstraint(
            ["customer_id", "shop_id"],
            ["customers.id", "customers.shop_id"],
            ondelete="RESTRICT",
            name="fk_customer_consents_customer_shop",
        ),
        sa.ForeignKeyConstraint(["shop_id"], ["shops.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("shop_id", "customer_id", "channel", name="uq_customer_consents_shop_cust_chan"),
    )

    op.create_table(
        "transactions",
        sa.Column("id", PKBigInt, autoincrement=True, nullable=False),
        sa.Column("shop_id", PKBigInt, nullable=False),
        sa.Column("customer_id", PKBigInt, nullable=False),
        sa.Column("client_tx_id", sa.String(length=128), nullable=False),
        sa.Column("tx_type", sa.String(length=16), nullable=False),
        sa.Column("amount_paise", sa.BigInteger(), nullable=False),
        sa.Column("note", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("source", sa.String(length=24), nullable=False, server_default="manual"),
        sa.Column("created_by_user_id", PKBigInt, nullable=True),
        sa.Column("reverses_tx_id", PKBigInt, nullable=True),
        sa.Column("raw_transcript", sa.String(length=500), nullable=True),
        sa.Column("language_hint", sa.String(length=16), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("amount_paise > 0", name="ck_transactions_positive_amount"),
        sa.CheckConstraint("tx_type IN ('CREDIT', 'PAYMENT', 'REVERSAL')", name="ck_transactions_type"),
        sa.CheckConstraint(
            "source IN ('voice', 'typed', 'manual', 'migration', 'system')",
            name="ck_transactions_source",
        ),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["customer_id", "shop_id"],
            ["customers.id", "customers.shop_id"],
            ondelete="RESTRICT",
            name="fk_transactions_customer_shop",
        ),
        sa.ForeignKeyConstraint(
            ["reverses_tx_id", "shop_id", "customer_id"],
            ["transactions.id", "transactions.shop_id", "transactions.customer_id"],
            ondelete="RESTRICT",
            name="fk_transactions_reversal_same_shop_customer",
        ),
        sa.ForeignKeyConstraint(["shop_id"], ["shops.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "shop_id", "customer_id", name="uq_transactions_id_shop_customer"),
        sa.UniqueConstraint("shop_id", "client_tx_id", name="uq_transactions_shop_client_tx"),
    )
    op.create_index("ix_transactions_shop_created", "transactions", ["shop_id", "created_at"])
    op.create_index(
        "ix_transactions_shop_customer_created",
        "transactions",
        ["shop_id", "customer_id", "created_at"],
    )
    op.create_index(
        "uq_transactions_single_reversal",
        "transactions",
        ["shop_id", "reverses_tx_id"],
        unique=True,
        sqlite_where=sa.text("reverses_tx_id IS NOT NULL"),
        postgresql_where=sa.text("reverses_tx_id IS NOT NULL"),
    )

    op.create_table(
        "reminder_jobs",
        sa.Column("id", PKBigInt, autoincrement=True, nullable=False),
        sa.Column("shop_id", PKBigInt, nullable=False),
        sa.Column("billing_period", sa.String(length=7), nullable=False),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="PENDING"),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("retry_count >= 0", name="ck_reminder_jobs_retry_count"),
        sa.CheckConstraint(
            "status IN ('PENDING', 'RUNNING', 'COMPLETED', 'PARTIAL', 'FAILED')",
            name="ck_reminder_jobs_status",
        ),
        sa.ForeignKeyConstraint(["shop_id"], ["shops.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "shop_id", name="uq_reminder_jobs_id_shop"),
        sa.UniqueConstraint("shop_id", "billing_period", name="uq_reminder_jobs_shop_period"),
    )
    op.create_index("ix_reminder_jobs_status_scheduled", "reminder_jobs", ["status", "scheduled_at"])

    op.create_table(
        "reminder_delivery_logs",
        sa.Column("id", PKBigInt, autoincrement=True, nullable=False),
        sa.Column("job_id", PKBigInt, nullable=False),
        sa.Column("shop_id", PKBigInt, nullable=False),
        sa.Column("customer_id", PKBigInt, nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("billing_period", sa.String(length=7), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="QUEUED"),
        sa.Column("provider_message_id", sa.String(length=128), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("is_simulated", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("message_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("attempt_count >= 1", name="ck_reminder_logs_attempt_count"),
        sa.CheckConstraint("channel IN ('WHATSAPP', 'SMS')", name="ck_reminder_logs_channel"),
        sa.CheckConstraint(
            "status IN ('QUEUED', 'SIMULATED', 'SENT', 'DELIVERED', 'FAILED', 'SKIPPED')",
            name="ck_reminder_logs_status",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id", "shop_id"],
            ["customers.id", "customers.shop_id"],
            ondelete="RESTRICT",
            name="fk_reminder_logs_customer_shop",
        ),
        sa.ForeignKeyConstraint(
            ["job_id", "shop_id"],
            ["reminder_jobs.id", "reminder_jobs.shop_id"],
            ondelete="RESTRICT",
            name="fk_reminder_logs_job_shop",
        ),
        sa.ForeignKeyConstraint(["shop_id"], ["shops.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "shop_id",
            "customer_id",
            "billing_period",
            "channel",
            name="uq_reminder_logs_logical_delivery",
        ),
    )
    op.create_index(
        "ix_reminder_logs_shop_period_channel",
        "reminder_delivery_logs",
        ["shop_id", "billing_period", "channel"],
    )

    op.create_table(
        "audit_events",
        sa.Column("id", PKBigInt, autoincrement=True, nullable=False),
        sa.Column("shop_id", PKBigInt, nullable=True),
        sa.Column("actor_user_id", PKBigInt, nullable=True),
        sa.Column("action", sa.String(length=80), nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("entity_id", sa.String(length=64), nullable=False),
        sa.Column("metadata_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["shop_id"], ["shops.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_audit_events_shop_created", "audit_events", ["shop_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_audit_events_shop_created", table_name="audit_events")
    op.drop_table("audit_events")

    op.drop_index("ix_reminder_logs_shop_period_channel", table_name="reminder_delivery_logs")
    op.drop_table("reminder_delivery_logs")

    op.drop_index("ix_reminder_jobs_status_scheduled", table_name="reminder_jobs")
    op.drop_table("reminder_jobs")

    op.drop_index("uq_transactions_single_reversal", table_name="transactions")
    op.drop_index("ix_transactions_shop_customer_created", table_name="transactions")
    op.drop_index("ix_transactions_shop_created", table_name="transactions")
    op.drop_table("transactions")

    op.drop_table("customer_consents")

    op.drop_index("ix_customers_shop_phone", table_name="customers")
    op.drop_index("ix_customers_shop_norm_name", table_name="customers")
    op.drop_index("ix_customers_shop_active", table_name="customers")
    op.drop_table("customers")

    op.drop_index("ix_shop_memberships_user_shop", table_name="shop_memberships")
    op.drop_table("shop_memberships")

    op.drop_table("shops")

    op.drop_index("ix_auth_sessions_user_active", table_name="auth_sessions")
    op.drop_table("auth_sessions")

    op.drop_index("ix_otp_challenges_phone_created", table_name="otp_challenges")
    op.drop_table("otp_challenges")

    op.drop_table("users")
