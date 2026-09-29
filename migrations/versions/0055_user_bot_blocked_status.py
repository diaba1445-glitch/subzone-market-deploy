"""Add is_bot_blocked and blocked_at to users table.

Revision ID: 0055_user_bot_blocked_status
Revises: 0054_campaign_winner_broadcast

Modifies:
    - users:
        - add is_bot_blocked BOOLEAN NOT NULL DEFAULT FALSE
        - add blocked_at TIMESTAMP WITH TIME ZONE NULL
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0055_user_bot_blocked_status"
down_revision = "0054_campaign_winner_broadcast"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "users" in existing_tables:
        cols = {col["name"] for col in inspector.get_columns("users")}
        with op.batch_alter_table("users") as batch_op:
            if "is_bot_blocked" not in cols:
                batch_op.add_column(
                    sa.Column(
                        "is_bot_blocked",
                        sa.Boolean(),
                        server_default=sa.false(),
                        nullable=False,
                    )
                )
            if "blocked_at" not in cols:
                batch_op.add_column(
                    sa.Column(
                        "blocked_at",
                        sa.DateTime(timezone=True),
                        nullable=True,
                    )
                )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "users" in existing_tables:
        cols = {col["name"] for col in inspector.get_columns("users")}
        with op.batch_alter_table("users") as batch_op:
            if "blocked_at" in cols:
                batch_op.drop_column("blocked_at")
            if "is_bot_blocked" in cols:
                batch_op.drop_column("is_bot_blocked")
