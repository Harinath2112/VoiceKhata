"""Add shop_context_version to auth_sessions for shop-switch confirmation invalidation.

Revision ID: 0004_shop_context_version
Revises: 0003_session_family
Create Date: 2026-12-09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004_shop_context_version"
down_revision = "0003_session_family"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("auth_sessions") as batch_op:
        batch_op.add_column(
            sa.Column(
                "shop_context_version",
                sa.Integer(),
                nullable=False,
                server_default="1",
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("auth_sessions") as batch_op:
        batch_op.drop_column("shop_context_version")
