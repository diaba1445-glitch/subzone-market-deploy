"""Add staff-managed own-stock fulfillment inventory.

Revision ID: 0064_own_stock_inventory
Revises: 0063_support_purchase_status
Create Date: 2026-10-30
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0064_own_stock_inventory"
down_revision = "0063_support_purchase_status"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    product_columns = {column["name"] for column in inspector.get_columns("products")}
    if "fulfillment_source" not in product_columns:
        with op.batch_alter_table("products") as batch_op:
            batch_op.add_column(
                sa.Column("fulfillment_source", sa.String(24), nullable=False, server_default="SUPPLIER")
            )
    if "own_stock_delivery_template" not in product_columns:
        with op.batch_alter_table("products") as batch_op:
            batch_op.add_column(sa.Column("own_stock_delivery_template", sa.Text(), nullable=True))

    order_columns = {column["name"] for column in inspector.get_columns("orders")}
    if "fulfillment_source" not in order_columns:
        with op.batch_alter_table("orders") as batch_op:
            batch_op.add_column(
                sa.Column("fulfillment_source", sa.String(24), nullable=False, server_default="SUPPLIER")
            )

    if "own_stock_items" not in inspector.get_table_names():
        op.create_table(
            "own_stock_items",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("product_id", sa.Integer(), nullable=False),
            sa.Column("delivery_value", sa.Text(), nullable=False),
            sa.Column("delivery_message", sa.Text(), nullable=True),
            sa.Column("status", sa.String(16), nullable=False, server_default="AVAILABLE"),
            sa.Column("reserved_checkout_session_id", sa.String(64), nullable=True),
            sa.Column("reserved_order_id", sa.Integer(), nullable=True),
            sa.Column("reserved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_by_admin_id", sa.Integer(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["reserved_checkout_session_id"], ["checkout_sessions.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["reserved_order_id"], ["orders.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["created_by_admin_id"], ["admin_users.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("product_id", "delivery_value", name="uq_own_stock_product_value"),
        )
        op.create_index("ix_own_stock_product_status", "own_stock_items", ["product_id", "status"])
        op.create_index("ix_own_stock_reserved_checkout", "own_stock_items", ["reserved_checkout_session_id"])
        op.create_index("ix_own_stock_reserved_order", "own_stock_items", ["reserved_order_id"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "own_stock_items" in inspector.get_table_names():
        op.drop_index("ix_own_stock_reserved_order", table_name="own_stock_items")
        op.drop_index("ix_own_stock_reserved_checkout", table_name="own_stock_items")
        op.drop_index("ix_own_stock_product_status", table_name="own_stock_items")
        op.drop_table("own_stock_items")

    order_columns = {column["name"] for column in sa.inspect(bind).get_columns("orders")}
    if "fulfillment_source" in order_columns:
        with op.batch_alter_table("orders") as batch_op:
            batch_op.drop_column("fulfillment_source")

    product_columns = {column["name"] for column in sa.inspect(bind).get_columns("products")}
    with op.batch_alter_table("products") as batch_op:
        if "own_stock_delivery_template" in product_columns:
            batch_op.drop_column("own_stock_delivery_template")
        if "fulfillment_source" in product_columns:
            batch_op.drop_column("fulfillment_source")
