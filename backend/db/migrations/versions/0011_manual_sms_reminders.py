"""Add Phase 19.3/19.8 manual SMS reminder mode, states, and durable timestamps.

Revision ID: 0011_manual_sms_reminders
Revises: 0010_widen_rate_limit_event_kind
Create Date: 2026-12-11
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0011_manual_sms_reminders"
down_revision = "0010_widen_rate_limit_event_kind"
branch_labels = None
depends_on = None

PKBigInt = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    with op.batch_alter_table("shops") as batch_op:
        batch_op.add_column(
            sa.Column("reminder_mode", sa.String(length=24), nullable=False, server_default="MANUAL_SMS")
        )
        batch_op.create_check_constraint(
            "ck_shops_reminder_mode",
            "reminder_mode IN ('MANUAL_SMS', 'SIMULATION')",
        )

    with op.batch_alter_table("reminder_jobs") as batch_op:
        batch_op.drop_constraint("ck_reminder_jobs_namespace", type_="check")
        batch_op.create_check_constraint(
            "ck_reminder_jobs_namespace",
            "delivery_namespace IN ('MANUAL_SMS', 'SIMULATION', 'TEST', 'LIVE')",
        )

    with op.batch_alter_table("reminder_delivery_logs") as batch_op:
        batch_op.add_column(sa.Column("prepared_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("handoff_requested_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("user_reported_sent_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(
            sa.Column(
                "prepared_by_user_id",
                PKBigInt,
                sa.ForeignKey("users.id", ondelete="RESTRICT", name="fk_reminder_logs_prepared_by_user"),
                nullable=True,
            )
        )
        batch_op.add_column(
            sa.Column(
                "handoff_by_user_id",
                PKBigInt,
                sa.ForeignKey("users.id", ondelete="RESTRICT", name="fk_reminder_logs_handoff_by_user"),
                nullable=True,
            )
        )
        batch_op.add_column(
            sa.Column(
                "reported_sent_by_user_id",
                PKBigInt,
                sa.ForeignKey("users.id", ondelete="RESTRICT", name="fk_reminder_logs_reported_sent_by_user"),
                nullable=True,
            )
        )
        batch_op.add_column(sa.Column("status_reason", sa.String(length=120), nullable=True))
        batch_op.drop_constraint("ck_reminder_logs_namespace", type_="check")
        batch_op.create_check_constraint(
            "ck_reminder_logs_namespace",
            "delivery_namespace IN ('MANUAL_SMS', 'SIMULATION', 'TEST', 'LIVE')",
        )
        batch_op.drop_constraint("ck_reminder_logs_status", type_="check")
        batch_op.create_check_constraint(
            "ck_reminder_logs_status",
            "status IN ('PENDING', 'PROCESSING', 'QUEUED', 'SIMULATED', 'TEST_COMPLETED', 'PROVIDER_ACCEPTED', 'SENT', 'DELIVERED', 'READ', 'RETRY_PENDING', 'DELIVERY_UNKNOWN', 'FAILED', 'FAILED_PERMANENT', 'SKIPPED', 'CANCELLED', 'DUE', 'PREPARED', 'HANDOFF_REQUESTED', 'USER_REPORTED_SENT', 'INELIGIBLE', 'EXPIRED')",
        )


def downgrade() -> None:
    conn = op.get_bind()
    manual_jobs = conn.execute(
        sa.text("SELECT COUNT(*) FROM reminder_jobs WHERE delivery_namespace = 'MANUAL_SMS'")
    ).scalar()
    manual_logs = conn.execute(
        sa.text(
            "SELECT COUNT(*) FROM reminder_delivery_logs "
            "WHERE delivery_namespace = 'MANUAL_SMS' "
            "OR status IN ('DUE', 'PREPARED', 'HANDOFF_REQUESTED', 'USER_REPORTED_SENT', 'INELIGIBLE', 'EXPIRED')"
        )
    ).scalar()
    if int(manual_jobs or 0) > 0 or int(manual_logs or 0) > 0:
        raise RuntimeError(
            "Refusing destructive downgrade: MANUAL_SMS reminder jobs or logs exist."
        )

    with op.batch_alter_table("reminder_delivery_logs") as batch_op:
        batch_op.drop_constraint("ck_reminder_logs_status", type_="check")
        batch_op.create_check_constraint(
            "ck_reminder_logs_status",
            "status IN ('PENDING', 'PROCESSING', 'QUEUED', 'SIMULATED', 'TEST_COMPLETED', 'PROVIDER_ACCEPTED', 'SENT', 'DELIVERED', 'READ', 'RETRY_PENDING', 'DELIVERY_UNKNOWN', 'FAILED', 'FAILED_PERMANENT', 'SKIPPED', 'CANCELLED')",
        )
        batch_op.drop_constraint("ck_reminder_logs_namespace", type_="check")
        batch_op.create_check_constraint(
            "ck_reminder_logs_namespace",
            "delivery_namespace IN ('SIMULATION', 'TEST', 'LIVE')",
        )
        batch_op.drop_column("status_reason")
        batch_op.drop_column("reported_sent_by_user_id")
        batch_op.drop_column("handoff_by_user_id")
        batch_op.drop_column("prepared_by_user_id")
        batch_op.drop_column("user_reported_sent_at")
        batch_op.drop_column("handoff_requested_at")
        batch_op.drop_column("prepared_at")

    with op.batch_alter_table("reminder_jobs") as batch_op:
        batch_op.drop_constraint("ck_reminder_jobs_namespace", type_="check")
        batch_op.create_check_constraint(
            "ck_reminder_jobs_namespace",
            "delivery_namespace IN ('SIMULATION', 'TEST', 'LIVE')",
        )

    with op.batch_alter_table("shops") as batch_op:
        batch_op.drop_constraint("ck_shops_reminder_mode", type_="check")
        batch_op.drop_column("reminder_mode")
