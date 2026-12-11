"""Add password credentials, recovery codes, registration grants, and invitation secrets.

Revision ID: 0009_password_authentication
Revises: 0008_durable_auth_coordination
Create Date: 2026-12-11
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0009_password_authentication"
down_revision = "0008_durable_auth_coordination"
branch_labels = None
depends_on = None

PKBigInt = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(
            sa.Column("phone_verified", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch_op.add_column(sa.Column("password_hash", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("password_algo", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("password_updated_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(
            sa.Column("credential_version", sa.Integer(), nullable=False, server_default="1")
        )

    # Preserve existing OTP-verified users as phone_verified=True without creating default passwords
    op.execute("UPDATE users SET phone_verified = is_verified")

    with op.batch_alter_table("auth_sessions") as batch_op:
        batch_op.add_column(
            sa.Column("credential_version", sa.Integer(), nullable=False, server_default="1")
        )

    with op.batch_alter_table("employee_invitations") as batch_op:
        batch_op.add_column(sa.Column("invite_secret_digest", sa.String(length=128), nullable=True))

    with op.batch_alter_table("auth_rate_limit_events") as batch_op:
        batch_op.drop_constraint("ck_auth_rl_event_kind", type_="check")
        batch_op.create_check_constraint(
            "ck_auth_rl_event_kind",
            "event_kind IN ('OTP_ISSUED', 'OTP_COOLDOWN_REJECTED', 'PASSWORD_LOGIN_ATTEMPT', 'PASSWORD_RECOVERY_ATTEMPT', 'PASSWORD_CHANGE_ATTEMPT', 'PASSWORD_REGISTER_ATTEMPT', 'RECOVERY_CODES_REGENERATE_ATTEMPT', 'PASSWORD_ENROLL_ATTEMPT')",
        )

    op.create_table(
        "auth_recovery_codes",
        sa.Column("id", PKBigInt, primary_key=True, autoincrement=True),
        sa.Column("user_id", PKBigInt, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("batch_id", sa.String(length=64), nullable=False),
        sa.Column("code_digest", sa.String(length=128), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_auth_recovery_codes_user_active",
        "auth_recovery_codes",
        ["user_id", "used_at", "revoked_at"],
    )

    op.create_table(
        "auth_registration_grants",
        sa.Column("id", PKBigInt, primary_key=True, autoincrement=True),
        sa.Column("bound_phone", sa.String(length=20), nullable=False),
        sa.Column("grant_digest", sa.String(length=128), nullable=False, unique=True),
        sa.Column("issued_by", sa.String(length=120), nullable=False, server_default="operator-cli"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "consumed_by_user_id",
            PKBigInt,
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_auth_reg_grants_phone_active",
        "auth_registration_grants",
        ["bound_phone", "consumed_at", "revoked_at"],
    )


def downgrade() -> None:
    bind = op.get_bind()
    pw_cnt = bind.execute(sa.text("SELECT COUNT(*) FROM users WHERE password_hash IS NOT NULL")).scalar() or 0
    rec_cnt = bind.execute(sa.text("SELECT COUNT(*) FROM auth_recovery_codes")).scalar() or 0
    grant_cnt = bind.execute(sa.text("SELECT COUNT(*) FROM auth_registration_grants")).scalar() or 0
    inv_cnt = (
        bind.execute(
            sa.text("SELECT COUNT(*) FROM employee_invitations WHERE invite_secret_digest IS NOT NULL")
        ).scalar()
        or 0
    )
    rl_cnt = (
        bind.execute(
            sa.text(
                "SELECT COUNT(*) FROM auth_rate_limit_events "
                "WHERE event_kind NOT IN ('OTP_ISSUED', 'OTP_COOLDOWN_REJECTED')"
            )
        ).scalar()
        or 0
    )
    if pw_cnt or rec_cnt or grant_cnt or inv_cnt or rl_cnt:
        raise RuntimeError(
            "Refusing destructive downgrade of 0009_password_authentication: "
            "password credentials, recovery codes, registration grants, invitation secrets, or password rate-limit events exist."
        )

    op.drop_index("ix_auth_reg_grants_phone_active", table_name="auth_registration_grants")
    op.drop_table("auth_registration_grants")
    op.drop_index("ix_auth_recovery_codes_user_active", table_name="auth_recovery_codes")
    op.drop_table("auth_recovery_codes")

    with op.batch_alter_table("auth_rate_limit_events") as batch_op:
        batch_op.drop_constraint("ck_auth_rl_event_kind", type_="check")
        batch_op.create_check_constraint(
            "ck_auth_rl_event_kind",
            "event_kind IN ('OTP_ISSUED', 'OTP_COOLDOWN_REJECTED')",
        )

    with op.batch_alter_table("employee_invitations") as batch_op:
        batch_op.drop_column("invite_secret_digest")

    with op.batch_alter_table("auth_sessions") as batch_op:
        batch_op.drop_column("credential_version")

    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_column("credential_version")
        batch_op.drop_column("password_updated_at")
        batch_op.drop_column("password_algo")
        batch_op.drop_column("password_hash")
        batch_op.drop_column("phone_verified")
