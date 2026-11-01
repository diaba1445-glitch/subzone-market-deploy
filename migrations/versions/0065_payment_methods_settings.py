"""Add admin-managed payment method switches.

Revision ID: 0065_payment_methods_settings
Revises: 0064_own_stock_inventory
Create Date: 2026-11-01
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0065_payment_methods_settings"
down_revision = "0064_own_stock_inventory"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "payment_methods_settings" not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            "payment_methods_settings",
            sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
            sa.Column("sha7nawy_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("cryptobot_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_by", sa.String(255), nullable=False, server_default="system"),
        )


def downgrade() -> None:
    if "payment_methods_settings" in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table("payment_methods_settings")
