"""Add employee_invitations table and JOIN_INVITE OTP purpose.

Revision ID: 0005_employee_invitations
Revises: 0004_shop_context_version
Create Date: 2026-12-09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005_employee_invitations"
down_revision = "0004_shop_context_version"
branch_labels = None
depends_on = None

PKBigInt = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    with op.batch_alter_table("otp_challenges") as batch_op:
        batch_op.drop_constraint("ck_otp_purpose", type_="check")
        batch_op.create_check_constraint(
            "ck_otp_purpose",
            "purpose IN ('REGISTER', 'LOGIN', 'RECOVERY', 'JOIN_INVITE')",
        )

    op.create_table(
        "employee_invitations",
        sa.Column("id", PKBigInt, primary_key=True, autoincrement=True),
        sa.Column("shop_id", PKBigInt, sa.ForeignKey("shops.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("invited_phone", sa.String(length=20), nullable=False),
        sa.Column("employee_name", sa.String(length=120), nullable=False),
        sa.Column("intended_role", sa.String(length=20), nullable=False, server_default="EMPLOYEE"),
        sa.Column(
            "invited_by_user_id",
            PKBigInt,
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "accepted_by_user_id",
            PKBigInt,
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="PENDING"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("intended_role IN ('EMPLOYEE')", name="ck_emp_invitations_role"),
        sa.CheckConstraint(
            "status IN ('PENDING', 'ACCEPTED', 'EXPIRED', 'REVOKED')",
            name="ck_emp_invitations_status",
        ),
    )
    op.create_index(
        "uq_emp_invitations_pending_shop_phone",
        "employee_invitations",
        ["shop_id", "invited_phone"],
        unique=True,
        sqlite_where=sa.text("status = 'PENDING'"),
        postgresql_where=sa.text("status = 'PENDING'"),
    )
    op.create_index(
        "ix_emp_invitations_phone_status",
        "employee_invitations",
        ["invited_phone", "status"],
    )


def downgrade() -> None:
    op.drop_index("ix_emp_invitations_phone_status", table_name="employee_invitations")
    op.drop_index("uq_emp_invitations_pending_shop_phone", table_name="employee_invitations")
    op.drop_table("employee_invitations")

    with op.batch_alter_table("otp_challenges") as batch_op:
        batch_op.drop_constraint("ck_otp_purpose", type_="check")
        batch_op.create_check_constraint(
            "ck_otp_purpose",
            "purpose IN ('REGISTER', 'LOGIN', 'RECOVERY')",
        )
