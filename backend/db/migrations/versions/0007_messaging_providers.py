"""Add Phase 15 consent revision, provider delivery attempts, webhook dedup, and quotas.

Revision ID: 0007_messaging_providers
Revises: 0006_monthly_reminders
Create Date: 2026-12-10
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007_messaging_providers"
down_revision = "0006_monthly_reminders"
branch_labels = None
depends_on = None

PKBigInt = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"

    # Direct column additions on customer_consents (no table drop needed)
    op.add_column(
        "customer_consents",
        sa.Column("consent_revision", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column(
        "customer_consents",
        sa.Column(
            "consent_purpose",
            sa.String(length=48),
            nullable=False,
            server_default="MONTHLY_BALANCE_REMINDER",
        ),
    )
    op.add_column(
        "customer_consents",
        sa.Column("consent_recipient_phone", sa.String(length=24), nullable=False, server_default=""),
    )
    op.add_column(
        "customer_consents",
        sa.Column("actor_user_id", PKBigInt, nullable=True),
    )
    op.add_column(
        "customer_consents",
        sa.Column("notice_version", sa.String(length=32), nullable=False, server_default="v1"),
    )

    # Direct column additions on reminder_delivery_logs
    op.add_column(
        "reminder_delivery_logs",
        sa.Column("consent_revision", sa.Integer(), nullable=True),
    )
    op.add_column(
        "reminder_delivery_logs",
        sa.Column("processing_origin", sa.String(length=16), nullable=False, server_default="MANUAL"),
    )
    op.add_column(
        "reminder_delivery_logs",
        sa.Column("provider_name", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "reminder_delivery_logs",
        sa.Column("provider_account_ref", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "reminder_delivery_logs",
        sa.Column("provider_sender_ref", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "reminder_delivery_logs",
        sa.Column("provider_template_id", sa.String(length=96), nullable=True),
    )
    op.add_column(
        "reminder_delivery_logs",
        sa.Column("provider_ack_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "reminder_delivery_logs",
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "reminder_delivery_logs",
        sa.Column("outcome_code", sa.String(length=64), nullable=True),
    )

    if is_sqlite:
        op.execute(sa.text("PRAGMA foreign_keys=OFF"))

    with op.batch_alter_table("reminder_jobs") as batch_op:
        batch_op.drop_constraint("ck_reminder_jobs_namespace", type_="check")
        batch_op.create_check_constraint(
            "ck_reminder_jobs_namespace",
            "delivery_namespace IN ('SIMULATION', 'TEST', 'LIVE')",
        )

    with op.batch_alter_table("reminder_delivery_logs") as batch_op:
        batch_op.drop_constraint("ck_reminder_logs_namespace", type_="check")
        batch_op.drop_constraint("ck_reminder_logs_status", type_="check")
        batch_op.create_check_constraint(
            "ck_reminder_logs_namespace",
            "delivery_namespace IN ('SIMULATION', 'TEST', 'LIVE')",
        )
        batch_op.create_check_constraint(
            "ck_reminder_logs_status",
            "status IN ('PENDING', 'PROCESSING', 'QUEUED', 'SIMULATED', 'TEST_COMPLETED', 'PROVIDER_ACCEPTED', 'SENT', 'DELIVERED', 'READ', 'RETRY_PENDING', 'DELIVERY_UNKNOWN', 'FAILED', 'FAILED_PERMANENT', 'SKIPPED', 'CANCELLED')",
        )

    if is_sqlite:
        op.execute(sa.text("PRAGMA foreign_keys=ON"))

    op.create_table(
        "reminder_delivery_attempts",
        sa.Column("id", PKBigInt, primary_key=True, autoincrement=True),
        sa.Column(
            "log_id",
            PKBigInt,
            sa.ForeignKey("reminder_delivery_logs.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("shop_id", PKBigInt, sa.ForeignKey("shops.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("delivery_namespace", sa.String(length=16), nullable=False, server_default="SIMULATION"),
        sa.Column("attempt_id", sa.String(length=64), nullable=False, unique=True),
        sa.Column("attempt_number", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("provider_name", sa.String(length=32), nullable=False),
        sa.Column("provider_account_ref", sa.String(length=64), nullable=True),
        sa.Column("provider_sender_ref", sa.String(length=64), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("provider_ack_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="STARTED"),
        sa.Column("outcome_code", sa.String(length=64), nullable=True),
        sa.Column("provider_message_id", sa.String(length=128), nullable=True),
        sa.Column("consent_revision_snapshot", sa.Integer(), nullable=True),
        sa.Column("amount_snapshot_paise", sa.BigInteger(), nullable=True),
        sa.Column("retryable", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("estimated_cost_minor_units", sa.BigInteger(), nullable=True),
        sa.Column("cost_currency", sa.String(length=8), nullable=False, server_default="INR"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_rem_attempts_log_num", "reminder_delivery_attempts", ["log_id", "attempt_number"])
    op.create_index(
        "ix_rem_attempts_provider_msg",
        "reminder_delivery_attempts",
        ["provider_name", "provider_message_id"],
    )

    op.create_table(
        "webhook_event_records",
        sa.Column("id", PKBigInt, primary_key=True, autoincrement=True),
        sa.Column("provider_name", sa.String(length=32), nullable=False),
        sa.Column("event_fingerprint", sa.String(length=128), nullable=False, unique=True),
        sa.Column("provider_account_ref", sa.String(length=64), nullable=True),
        sa.Column("provider_message_id", sa.String(length=128), nullable=True),
        sa.Column("shop_id", PKBigInt, nullable=True),
        sa.Column("log_id", PKBigInt, nullable=True),
        sa.Column("event_type", sa.String(length=48), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "shop_messaging_quotas",
        sa.Column("id", PKBigInt, primary_key=True, autoincrement=True),
        sa.Column(
            "shop_id",
            PKBigInt,
            sa.ForeignKey("shops.id", ondelete="RESTRICT"),
            nullable=False,
            unique=True,
        ),
        sa.Column("daily_limit", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("monthly_limit", sa.Integer(), nullable=False, server_default="1000"),
        sa.Column("daily_used", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("monthly_used", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("usage_date", sa.String(length=10), nullable=False, server_default=""),
        sa.Column("usage_month", sa.String(length=7), nullable=False, server_default=""),
        sa.Column("max_monthly_budget_paise", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("spent_monthly_paise", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    bind = op.get_bind()
    # Refuse unsafe downgrade if TEST namespace or new provider statuses exist
    unsafe_logs = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM reminder_delivery_logs "
            "WHERE delivery_namespace = 'TEST' "
            "OR status IN ('TEST_COMPLETED', 'PROVIDER_ACCEPTED', 'READ', 'DELIVERY_UNKNOWN')"
        )
    ).scalar_one()
    if unsafe_logs:
        raise RuntimeError(
            "Cannot downgrade 0007_messaging_providers: TEST namespace or provider delivery records exist."
        )

    op.drop_table("shop_messaging_quotas")
    op.drop_table("webhook_event_records")
    op.drop_index("ix_rem_attempts_provider_msg", table_name="reminder_delivery_attempts")
    op.drop_index("ix_rem_attempts_log_num", table_name="reminder_delivery_attempts")
    op.drop_table("reminder_delivery_attempts")

    is_sqlite = bind.dialect.name == "sqlite"
    if is_sqlite:
        op.execute(sa.text("PRAGMA foreign_keys=OFF"))

    with op.batch_alter_table("reminder_delivery_logs") as batch_op:
        batch_op.drop_constraint("ck_reminder_logs_status", type_="check")
        batch_op.drop_constraint("ck_reminder_logs_namespace", type_="check")
        batch_op.create_check_constraint(
            "ck_reminder_logs_namespace",
            "delivery_namespace IN ('SIMULATION', 'LIVE')",
        )
        batch_op.create_check_constraint(
            "ck_reminder_logs_status",
            "status IN ('PENDING', 'PROCESSING', 'QUEUED', 'SIMULATED', 'RETRY_PENDING', 'SENT', 'DELIVERED', 'FAILED', 'FAILED_PERMANENT', 'SKIPPED', 'CANCELLED')",
        )
        for col in (
            "outcome_code",
            "delivered_at",
            "provider_ack_at",
            "provider_template_id",
            "provider_sender_ref",
            "provider_account_ref",
            "provider_name",
            "processing_origin",
            "consent_revision",
        ):
            batch_op.drop_column(col)

    with op.batch_alter_table("reminder_jobs") as batch_op:
        batch_op.drop_constraint("ck_reminder_jobs_namespace", type_="check")
        batch_op.create_check_constraint(
            "ck_reminder_jobs_namespace",
            "delivery_namespace IN ('SIMULATION', 'LIVE')",
        )

    if is_sqlite:
        op.execute(sa.text("PRAGMA foreign_keys=ON"))

    for col in (
        "notice_version",
        "actor_user_id",
        "consent_recipient_phone",
        "consent_purpose",
        "consent_revision",
    ):
        op.drop_column("customer_consents", col)
