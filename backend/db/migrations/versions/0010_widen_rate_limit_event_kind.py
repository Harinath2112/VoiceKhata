"""Widen auth_rate_limit_events.event_kind from String(32) to String(64).

Revision ID: 0010_widen_rate_limit_event_kind
Revises: 0009_password_authentication
Create Date: 2026-12-11
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0010_widen_rate_limit_event_kind"
down_revision = "0009_password_authentication"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("auth_rate_limit_events") as batch_op:
        batch_op.alter_column(
            "event_kind",
            existing_type=sa.String(length=32),
            type_=sa.String(length=64),
            existing_nullable=False,
        )


def downgrade() -> None:
    conn = op.get_bind()
    max_len = conn.execute(
        sa.text("SELECT COALESCE(MAX(LENGTH(event_kind)), 0) FROM auth_rate_limit_events")
    ).scalar()
    if int(max_len or 0) > 32:
        raise RuntimeError(
            "Refusing downgrade: auth_rate_limit_events contains event_kind values exceeding 32 characters."
        )
    with op.batch_alter_table("auth_rate_limit_events") as batch_op:
        batch_op.alter_column(
            "event_kind",
            existing_type=sa.String(length=64),
            type_=sa.String(length=32),
            existing_nullable=False,
        )
