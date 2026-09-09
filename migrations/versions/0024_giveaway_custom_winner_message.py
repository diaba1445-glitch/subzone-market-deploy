"""Giveaway custom winner message and optional product support.

Revision ID: 0024_giveaway_custom_winner_message
Revises: 0023_promocode_engine

Modifies:
    - giveaways:
        - make product_id nullable
        - add prize_type VARCHAR(30) DEFAULT 'PRODUCT' NOT NULL
        - add winner_message TEXT NULL
    - giveaway_winners:
        - make product_id nullable
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0024_giveaway_custom_winner_message"
down_revision = "0023_promocode_engine"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "giveaways" in existing_tables:
        gw_cols = {col["name"] for col in inspector.get_columns("giveaways")}
        with op.batch_alter_table("giveaways") as batch_op:
            if "prize_type" not in gw_cols:
                batch_op.add_column(
                    sa.Column("prize_type", sa.String(30), server_default="PRODUCT", nullable=False)
                )
            if "winner_message" not in gw_cols:
                batch_op.add_column(
                    sa.Column("winner_message", sa.Text(), nullable=True)
                )
            # Make product_id nullable
            batch_op.alter_column("product_id", existing_type=sa.Integer(), nullable=True)

    if "giveaway_winners" in existing_tables:
        with op.batch_alter_table("giveaway_winners") as batch_op:
            batch_op.alter_column("product_id", existing_type=sa.Integer(), nullable=True)


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "giveaway_winners" in existing_tables:
        with op.batch_alter_table("giveaway_winners") as batch_op:
            batch_op.alter_column("product_id", existing_type=sa.Integer(), nullable=False)

    if "giveaways" in existing_tables:
        gw_cols = {col["name"] for col in inspector.get_columns("giveaways")}
        with op.batch_alter_table("giveaways") as batch_op:
            if "winner_message" in gw_cols:
                batch_op.drop_column("winner_message")
            if "prize_type" in gw_cols:
                batch_op.drop_column("prize_type")
            batch_op.alter_column("product_id", existing_type=sa.Integer(), nullable=False)
