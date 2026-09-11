"""Add product and custom message reward options to promocodes.

Revision ID: 0027_promocode_product_and_message_rewards
Revises: 0026_promocode_giveaway_reward

Modifies:
    - promocodes:
        - add reward_product_id INTEGER NULL FK products.id
        - add reward_message TEXT NULL
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0027_promocode_product_and_message_rewards"
down_revision = "0026_promocode_giveaway_reward"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "promocodes" in existing_tables:
        cols = {c["name"] for c in inspector.get_columns("promocodes")}
        with op.batch_alter_table("promocodes") as batch_op:
            if "reward_product_id" not in cols:
                batch_op.add_column(
                    sa.Column(
                        "reward_product_id",
                        sa.Integer(),
                        sa.ForeignKey("products.id", ondelete="SET NULL", name="fk_promocodes_reward_product_id"),
                        nullable=True,
                    )
                )
            if "reward_message" not in cols:
                batch_op.add_column(
                    sa.Column("reward_message", sa.Text(), nullable=True)
                )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "promocodes" in existing_tables:
        cols = {c["name"] for c in inspector.get_columns("promocodes")}
        with op.batch_alter_table("promocodes") as batch_op:
            if "reward_message" in cols:
                batch_op.drop_column("reward_message")
            if "reward_product_id" in cols:
                batch_op.drop_column("reward_product_id")
