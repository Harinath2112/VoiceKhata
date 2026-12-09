"""Add session family_id and parent_session_id for scoped refresh replay revocation.

Revision ID: 0003_session_family
Revises: 0002_integrity_and_auth
Create Date: 2026-12-09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003_session_family"
down_revision = "0002_integrity_and_auth"
branch_labels = None
depends_on = None

PKBigInt = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    with op.batch_alter_table("auth_sessions") as batch_op:
        batch_op.add_column(
            sa.Column("family_id", sa.String(length=64), nullable=False, server_default="")
        )
        batch_op.add_column(sa.Column("parent_session_id", PKBigInt, nullable=True))
        batch_op.create_foreign_key(
            "fk_auth_sessions_parent",
            "auth_sessions",
            ["parent_session_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        batch_op.create_index("ix_auth_sessions_family_active", ["family_id", "revoked_at"])


def downgrade() -> None:
    with op.batch_alter_table("auth_sessions") as batch_op:
        batch_op.drop_index("ix_auth_sessions_family_active")
        batch_op.drop_constraint("fk_auth_sessions_parent", type_="foreignkey")
        batch_op.drop_column("parent_session_id")
        batch_op.drop_column("family_id")
