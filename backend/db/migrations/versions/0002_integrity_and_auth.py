"""Phase 2 corrective integrity constraints and Phase 3 auth schema additions.

Revision ID: 0002_integrity_and_auth
Revises: 0001_round3_initial
Create Date: 2026-12-09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_integrity_and_auth"
down_revision = "0001_round3_initial"
branch_labels = None
depends_on = None

PKBigInt = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(sa.Column("terms_accepted_at", sa.DateTime(timezone=True), nullable=True))

    with op.batch_alter_table("otp_challenges") as batch_op:
        batch_op.add_column(sa.Column("payload_json", sa.Text(), nullable=True))

    with op.batch_alter_table("auth_sessions") as batch_op:
        batch_op.add_column(sa.Column("active_shop_id", PKBigInt, nullable=True))
        batch_op.create_foreign_key(
            "fk_auth_sessions_active_shop",
            "shops",
            ["active_shop_id"],
            ["id"],
            ondelete="RESTRICT",
        )

    with op.batch_alter_table("transactions") as batch_op:
        batch_op.create_check_constraint(
            "ck_transactions_integer_paise",
            "amount_paise = CAST(amount_paise AS BIGINT)",
        )
        batch_op.create_check_constraint(
            "ck_transactions_reversal_ref_consistency",
            "(tx_type = 'REVERSAL' AND reverses_tx_id IS NOT NULL) OR "
            "(tx_type IN ('CREDIT', 'PAYMENT') AND reverses_tx_id IS NULL)",
        )
        batch_op.create_check_constraint(
            "ck_transactions_no_self_reversal",
            "reverses_tx_id IS NULL OR reverses_tx_id != id",
        )

    with op.batch_alter_table("reminder_jobs") as batch_op:
        batch_op.create_unique_constraint(
            "uq_reminder_jobs_id_shop_period",
            ["id", "shop_id", "billing_period"],
        )

    with op.batch_alter_table("reminder_delivery_logs") as batch_op:
        batch_op.drop_constraint("fk_reminder_logs_job_shop", type_="foreignkey")
        batch_op.create_foreign_key(
            "fk_reminder_logs_job_shop_period",
            "reminder_jobs",
            ["job_id", "shop_id", "billing_period"],
            ["id", "shop_id", "billing_period"],
            ondelete="RESTRICT",
        )


def downgrade() -> None:
    with op.batch_alter_table("reminder_delivery_logs") as batch_op:
        batch_op.drop_constraint("fk_reminder_logs_job_shop_period", type_="foreignkey")
        batch_op.create_foreign_key(
            "fk_reminder_logs_job_shop",
            "reminder_jobs",
            ["job_id", "shop_id"],
            ["id", "shop_id"],
            ondelete="RESTRICT",
        )

    with op.batch_alter_table("reminder_jobs") as batch_op:
        batch_op.drop_constraint("uq_reminder_jobs_id_shop_period", type_="unique")

    with op.batch_alter_table("transactions") as batch_op:
        batch_op.drop_constraint("ck_transactions_no_self_reversal", type_="check")
        batch_op.drop_constraint("ck_transactions_reversal_ref_consistency", type_="check")
        batch_op.drop_constraint("ck_transactions_integer_paise", type_="check")

    with op.batch_alter_table("auth_sessions") as batch_op:
        batch_op.drop_constraint("fk_auth_sessions_active_shop", type_="foreignkey")
        batch_op.drop_column("active_shop_id")

    with op.batch_alter_table("otp_challenges") as batch_op:
        batch_op.drop_column("payload_json")

    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_column("terms_accepted_at")
