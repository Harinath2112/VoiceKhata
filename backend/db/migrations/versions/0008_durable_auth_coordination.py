"""Add durable OTP rate-limit events and multi-worker refresh inflight locks.

Revision ID: 0008_durable_auth_coordination
Revises: 0007_messaging_providers
Create Date: 2026-12-11
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0008_durable_auth_coordination"
down_revision = "0007_messaging_providers"
branch_labels = None
depends_on = None

PKBigInt = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "auth_rate_limit_events",
        sa.Column("id", PKBigInt, primary_key=True, autoincrement=True),
        sa.Column("scope_type", sa.String(length=16), nullable=False),
        sa.Column("scope_key", sa.String(length=64), nullable=False),
        sa.Column("event_kind", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("scope_type IN ('PHONE', 'IP')", name="ck_auth_rl_scope_type"),
        sa.CheckConstraint(
            "event_kind IN ('OTP_ISSUED', 'OTP_COOLDOWN_REJECTED')",
            name="ck_auth_rl_event_kind",
        ),
    )
    op.create_index(
        "ix_auth_rate_limit_lookup",
        "auth_rate_limit_events",
        ["scope_type", "scope_key", "event_kind", "created_at"],
    )
    op.create_table(
        "auth_refresh_inflight",
        sa.Column("token_digest", sa.String(length=128), primary_key=True),
        sa.Column("worker_id", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("auth_refresh_inflight")
    op.drop_index("ix_auth_rate_limit_lookup", table_name="auth_rate_limit_events")
    op.drop_table("auth_rate_limit_events")
