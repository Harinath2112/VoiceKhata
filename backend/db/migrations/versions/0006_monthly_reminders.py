"""Add Phase 14 monthly reminder shop settings, delivery namespace, retries, and leases.

Revision ID: 0006_monthly_reminders
Revises: 0005_employee_invitations
Create Date: 2026-12-10
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0006_monthly_reminders"
down_revision = "0005_employee_invitations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"

    op.add_column(
        "shops",
        sa.Column("auto_reminders_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "shops",
        sa.Column("reminder_time_local", sa.String(length=5), nullable=False, server_default="09:00"),
    )
    op.add_column(
        "shops",
        sa.Column("reminder_sms_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(
        "shops",
        sa.Column("reminder_whatsapp_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
    )

    if is_sqlite:
        op.execute(sa.text("PRAGMA foreign_keys=OFF"))

    with op.batch_alter_table("reminder_jobs") as batch_op:
        batch_op.add_column(
            sa.Column("delivery_namespace", sa.String(length=16), nullable=False, server_default="SIMULATION")
        )
        batch_op.drop_constraint("uq_reminder_jobs_shop_period", type_="unique")
        batch_op.create_unique_constraint(
            "uq_reminder_jobs_shop_period_ns",
            ["shop_id", "billing_period", "delivery_namespace"],
        )
        batch_op.create_check_constraint(
            "ck_reminder_jobs_namespace",
            "delivery_namespace IN ('SIMULATION', 'LIVE')",
        )

    with op.batch_alter_table("reminder_delivery_logs") as batch_op:
        batch_op.add_column(
            sa.Column("delivery_namespace", sa.String(length=16), nullable=False, server_default="SIMULATION")
        )
        batch_op.add_column(sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("eligibility_reason", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("planned_amount_paise", sa.BigInteger(), nullable=True))
        batch_op.add_column(sa.Column("processed_amount_paise", sa.BigInteger(), nullable=True))
        batch_op.add_column(sa.Column("recipient_phone", sa.String(length=24), nullable=True))
        batch_op.add_column(sa.Column("consent_granted_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(
            sa.Column("message_language", sa.String(length=16), nullable=False, server_default="en-IN")
        )
        batch_op.add_column(
            sa.Column("template_version", sa.String(length=32), nullable=False, server_default="v1")
        )
        batch_op.add_column(sa.Column("claim_token", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True))

        batch_op.drop_constraint("uq_reminder_logs_logical_delivery", type_="unique")
        batch_op.drop_constraint("ck_reminder_logs_status", type_="check")
        batch_op.drop_constraint("ck_reminder_logs_attempt_count", type_="check")

        batch_op.create_unique_constraint(
            "uq_reminder_logs_logical_ns",
            ["shop_id", "customer_id", "billing_period", "channel", "delivery_namespace"],
        )
        batch_op.create_check_constraint(
            "ck_reminder_logs_namespace",
            "delivery_namespace IN ('SIMULATION', 'LIVE')",
        )
        batch_op.create_check_constraint(
            "ck_reminder_logs_status",
            "status IN ('PENDING', 'PROCESSING', 'QUEUED', 'SIMULATED', 'RETRY_PENDING', 'SENT', 'DELIVERED', 'FAILED', 'FAILED_PERMANENT', 'SKIPPED', 'CANCELLED')",
        )
        batch_op.create_check_constraint("ck_reminder_logs_attempt_count", "attempt_count >= 0")

    op.create_index(
        "ix_reminder_logs_claim_due",
        "reminder_delivery_logs",
        ["status", "next_retry_at", "lease_expires_at"],
    )
    if is_sqlite:
        op.execute(sa.text("PRAGMA foreign_keys=ON"))


def downgrade() -> None:
    bind = op.get_bind()
    dup_logs = bind.execute(
        sa.text(
            "SELECT shop_id, customer_id, billing_period, channel, COUNT(*) AS cnt "
            "FROM reminder_delivery_logs "
            "GROUP BY shop_id, customer_id, billing_period, channel "
            "HAVING COUNT(*) > 1"
        )
    ).fetchall()
    if dup_logs:
        raise RuntimeError(
            "Cannot downgrade 0006_monthly_reminders: SIMULATION and LIVE reminder_delivery_logs "
            "coexist for the same (shop_id, customer_id, billing_period, channel)."
        )
    dup_jobs = bind.execute(
        sa.text(
            "SELECT shop_id, billing_period, COUNT(*) AS cnt "
            "FROM reminder_jobs "
            "GROUP BY shop_id, billing_period "
            "HAVING COUNT(*) > 1"
        )
    ).fetchall()
    if dup_jobs:
        raise RuntimeError(
            "Cannot downgrade 0006_monthly_reminders: SIMULATION and LIVE reminder_jobs "
            "coexist for the same (shop_id, billing_period)."
        )

    is_sqlite = bind.dialect.name == "sqlite"
    if is_sqlite:
        op.execute(sa.text("PRAGMA foreign_keys=OFF"))
    op.drop_index("ix_reminder_logs_claim_due", table_name="reminder_delivery_logs")

    with op.batch_alter_table("reminder_delivery_logs") as batch_op:
        batch_op.drop_constraint("ck_reminder_logs_attempt_count", type_="check")
        batch_op.drop_constraint("ck_reminder_logs_status", type_="check")
        batch_op.drop_constraint("ck_reminder_logs_namespace", type_="check")
        batch_op.drop_constraint("uq_reminder_logs_logical_ns", type_="unique")
        batch_op.create_unique_constraint(
            "uq_reminder_logs_logical_delivery",
            ["shop_id", "customer_id", "billing_period", "channel"],
        )
        batch_op.create_check_constraint(
            "ck_reminder_logs_status",
            "status IN ('QUEUED', 'SIMULATED', 'SENT', 'DELIVERED', 'FAILED', 'SKIPPED')",
        )
        batch_op.create_check_constraint("ck_reminder_logs_attempt_count", "attempt_count >= 1")
        for col in (
            "lease_expires_at",
            "claim_token",
            "template_version",
            "message_language",
            "consent_granted_at",
            "recipient_phone",
            "processed_amount_paise",
            "planned_amount_paise",
            "eligibility_reason",
            "completed_at",
            "next_retry_at",
            "delivery_namespace",
        ):
            batch_op.drop_column(col)

    with op.batch_alter_table("reminder_jobs") as batch_op:
        batch_op.drop_constraint("ck_reminder_jobs_namespace", type_="check")
        batch_op.drop_constraint("uq_reminder_jobs_shop_period_ns", type_="unique")
        batch_op.create_unique_constraint(
            "uq_reminder_jobs_shop_period",
            ["shop_id", "billing_period"],
        )
        batch_op.drop_column("delivery_namespace")

    with op.batch_alter_table("shops") as batch_op:
        batch_op.drop_column("reminder_whatsapp_enabled")
        batch_op.drop_column("reminder_sms_enabled")
        batch_op.drop_column("reminder_time_local")
        batch_op.drop_column("auto_reminders_enabled")
    if is_sqlite:
        op.execute(sa.text("PRAGMA foreign_keys=ON"))
