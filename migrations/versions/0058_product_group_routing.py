"""Phase 1: Product Grouping and Waterfall Failover Engine Foundation.

Revision ID: 0058_product_group_routing
Revises: 0057_new_user_welcome_system
Create Date: 2026-10-05

Modifies:
    - products:
        - add is_master: BOOLEAN NOT NULL DEFAULT FALSE
        - add index ix_products_is_master on (is_master)
Creates:
    - product_routing_rules:
        - master_product_id (FK -> products.id ON DELETE CASCADE)
        - child_product_id (FK -> products.id ON DELETE CASCADE)
        - priority: INTEGER NOT NULL DEFAULT 1
        - is_enabled: BOOLEAN NOT NULL DEFAULT TRUE
        - uq_routing_child_single_master: UNIQUE (child_product_id)
        - uq_routing_master_child: UNIQUE (master_product_id, child_product_id)
        - ck_routing_no_self_reference: CHECK (master_product_id != child_product_id)
        - ix_routing_master_priority on (master_product_id, priority)
        - ix_routing_child_product on (child_product_id)
    - order_fulfillment_allocations:
        - normalized multi-provider / split fulfillment tracking
        - order_id (FK -> orders.id ON DELETE CASCADE)
        - child_product_id (FK -> products.id ON DELETE RESTRICT)
        - provider_id (FK -> supplier_providers.id ON DELETE RESTRICT)
        - quantity, unit_cost, total_cost, supplier_order_id, status, delivery_result, failure_reason
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0058_product_group_routing"
down_revision = "0057_new_user_welcome_system"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    # 1. Add is_master column to products table
    if "products" in existing_tables:
        cols = {col["name"] for col in inspector.get_columns("products")}
        if "is_master" not in cols:
            op.add_column(
                "products",
                sa.Column(
                    "is_master",
                    sa.Boolean(),
                    server_default=sa.false(),
                    nullable=False,
                ),
            )
        indexes = {idx["name"] for idx in inspector.get_indexes("products")}
        if "ix_products_is_master" not in indexes:
            op.create_index("ix_products_is_master", "products", ["is_master"])

    # 2. Create product_routing_rules table
    if "product_routing_rules" not in existing_tables:
        op.create_table(
            "product_routing_rules",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
            sa.Column("master_product_id", sa.Integer(), sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
            sa.Column("child_product_id", sa.Integer(), sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
            sa.Column("priority", sa.Integer(), server_default="1", nullable=False),
            sa.Column("is_enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("child_product_id", name="uq_routing_child_single_master"),
            sa.UniqueConstraint("master_product_id", "child_product_id", name="uq_routing_master_child"),
            sa.CheckConstraint("master_product_id != child_product_id", name="ck_routing_no_self_reference"),
        )
        op.create_index("ix_routing_master_priority", "product_routing_rules", ["master_product_id", "priority"])
        op.create_index("ix_routing_child_product", "product_routing_rules", ["child_product_id"])

    # 3. Create order_fulfillment_allocations table
    if "order_fulfillment_allocations" not in existing_tables:
        op.create_table(
            "order_fulfillment_allocations",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
            sa.Column("order_id", sa.Integer(), sa.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False),
            sa.Column("child_product_id", sa.Integer(), sa.ForeignKey("products.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("provider_id", sa.Integer(), sa.ForeignKey("supplier_providers.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("quantity", sa.Integer(), nullable=False),
            sa.Column("unit_cost", sa.Numeric(12, 2), nullable=False),
            sa.Column("total_cost", sa.Numeric(12, 2), nullable=False),
            sa.Column("supplier_order_id", sa.String(255), nullable=True),
            sa.Column("status", sa.String(32), server_default="PENDING", nullable=False),
            sa.Column("delivery_result", sa.JSON(), nullable=True),
            sa.Column("failure_reason", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index("ix_fulfillment_allocations_order", "order_fulfillment_allocations", ["order_id"])
        op.create_index("ix_fulfillment_allocations_child", "order_fulfillment_allocations", ["child_product_id"])
        op.create_index("ix_fulfillment_allocations_provider", "order_fulfillment_allocations", ["provider_id"])
        op.create_index("ix_fulfillment_allocations_status", "order_fulfillment_allocations", ["status"])


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    # 1. Drop order_fulfillment_allocations
    if "order_fulfillment_allocations" in existing_tables:
        indexes = {idx["name"] for idx in inspector.get_indexes("order_fulfillment_allocations")}
        for idx_name in [
            "ix_fulfillment_allocations_status",
            "ix_fulfillment_allocations_provider",
            "ix_fulfillment_allocations_child",
            "ix_fulfillment_allocations_order",
        ]:
            if idx_name in indexes:
                op.drop_index(idx_name, table_name="order_fulfillment_allocations")
        op.drop_table("order_fulfillment_allocations")

    # 2. Drop product_routing_rules
    if "product_routing_rules" in existing_tables:
        indexes = {idx["name"] for idx in inspector.get_indexes("product_routing_rules")}
        for idx_name in [
            "ix_routing_child_product",
            "ix_routing_master_priority",
        ]:
            if idx_name in indexes:
                op.drop_index(idx_name, table_name="product_routing_rules")
        op.drop_table("product_routing_rules")

    # 3. Drop is_master from products
    if "products" in existing_tables:
        indexes = {idx["name"] for idx in inspector.get_indexes("products")}
        if "ix_products_is_master" in indexes:
            op.drop_index("ix_products_is_master", table_name="products")
        cols = {col["name"] for col in inspector.get_columns("products")}
        if "is_master" in cols:
            op.drop_column("products", "is_master")
