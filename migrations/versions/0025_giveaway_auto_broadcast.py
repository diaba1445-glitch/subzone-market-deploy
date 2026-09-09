"""Add auto_broadcast_winners to giveaways table.

Revision ID: 0025_giveaway_auto_broadcast
Revises: 0024_giveaway_custom_winner_message

Modifies:
    - giveaways:
        - add auto_broadcast_winners BOOLEAN DEFAULT 1 NOT NULL
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0025_giveaway_auto_broadcast"
down_revision = "0024_giveaway_custom_winner_message"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "giveaways" in existing_tables:
        gw_cols = {col["name"] for col in inspector.get_columns("giveaways")}
        with op.batch_alter_table("giveaways") as batch_op:
            if "auto_broadcast_winners" not in gw_cols:
                batch_op.add_column(
                    sa.Column("auto_broadcast_winners", sa.Boolean(), server_default="1", nullable=False)
                )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "giveaways" in existing_tables:
        gw_cols = {col["name"] for col in inspector.get_columns("giveaways")}
        with op.batch_alter_table("giveaways") as batch_op:
            if "auto_broadcast_winners" in gw_cols:
                batch_op.drop_column("auto_broadcast_winners")
