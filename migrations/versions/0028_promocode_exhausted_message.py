"""Add exhausted_message column to promocodes table.

Revision ID: 0028_promocode_exhausted_message
Revises: 0027_promocode_product_and_message_rewards

Modifies:
    - promocodes:
        - add exhausted_message TEXT NULL
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0028_promocode_exhausted_message"
down_revision = "0027_promocode_product_and_message_rewards"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "promocodes" in existing_tables:
        cols = {c["name"] for c in inspector.get_columns("promocodes")}
        with op.batch_alter_table("promocodes") as batch_op:
            if "exhausted_message" not in cols:
                batch_op.add_column(
                    sa.Column("exhausted_message", sa.Text(), nullable=True)
                )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "promocodes" in existing_tables:
        cols = {c["name"] for c in inspector.get_columns("promocodes")}
        with op.batch_alter_table("promocodes") as batch_op:
            if "exhausted_message" in cols:
                batch_op.drop_column("exhausted_message")
