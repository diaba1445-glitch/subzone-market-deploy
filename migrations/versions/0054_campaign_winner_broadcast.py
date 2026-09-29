"""Add winner_broadcast_enabled to campaigns table.

Revision ID: 0054_campaign_winner_broadcast
Revises: 0053_campaign_draw_stage2_recovery

Modifies:
    - campaigns:
        - add winner_broadcast_enabled BOOLEAN NOT NULL DEFAULT FALSE
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0054_campaign_winner_broadcast"
down_revision = "0053_campaign_draw_stage2_recovery"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "campaigns" in existing_tables:
        cols = {col["name"] for col in inspector.get_columns("campaigns")}
        with op.batch_alter_table("campaigns") as batch_op:
            if "winner_broadcast_enabled" not in cols:
                batch_op.add_column(
                    sa.Column(
                        "winner_broadcast_enabled",
                        sa.Boolean(),
                        server_default=sa.false(),
                        nullable=False,
                    )
                )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "campaigns" in existing_tables:
        cols = {col["name"] for col in inspector.get_columns("campaigns")}
        with op.batch_alter_table("campaigns") as batch_op:
            if "winner_broadcast_enabled" in cols:
                batch_op.drop_column("winner_broadcast_enabled")
