"""Add a staff-controlled availability status for support-assisted products.

Revision ID: 0063_support_purchase_status
Revises: 0062_support_assisted_purchases
Create Date: 2026-10-30
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0063_support_purchase_status"
down_revision = "0062_support_assisted_purchases"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    columns = {column["name"] for column in sa.inspect(bind).get_columns("products")}
    if "support_purchase_status" not in columns:
        with op.batch_alter_table("products") as batch_op:
            batch_op.add_column(
                sa.Column(
                    "support_purchase_status",
                    sa.String(24),
                    nullable=False,
                    server_default="AVAILABLE",
                )
            )


def downgrade() -> None:
    bind = op.get_bind()
    columns = {column["name"] for column in sa.inspect(bind).get_columns("products")}
    if "support_purchase_status" in columns:
        with op.batch_alter_table("products") as batch_op:
            batch_op.drop_column("support_purchase_status")
