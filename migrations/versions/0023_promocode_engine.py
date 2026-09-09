"""Add Promo Code Engine tables and order linkage.

Revision ID: 0023_promocode_engine
Revises: 0022_referral_giveaway_linking

Adds:
    - promocodes table
    - promocode_usages table
    - checkout_sessions.promocode_id, checkout_sessions.discount_amount
    - orders.promocode_id, orders.discount_amount, orders.original_amount
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0023_promocode_engine"
down_revision = "0022_referral_giveaway_linking"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    # 1. Create promocodes table
    if "promocodes" not in existing_tables:
        op.create_table(
            "promocodes",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("code", sa.String(50), nullable=False),
            sa.Column("description", sa.String(255), nullable=True),
            sa.Column("discount_type", sa.String(20), nullable=False),  # PERCENTAGE, FIXED_AMOUNT
            sa.Column("discount_value", sa.Numeric(10, 2), nullable=False),
            sa.Column("max_discount_amount", sa.Numeric(10, 2), nullable=True),
            sa.Column("min_order_amount", sa.Numeric(10, 2), server_default="0.00", nullable=False),
            sa.Column("max_uses", sa.Integer(), nullable=True),
            sa.Column("max_uses_per_user", sa.Integer(), server_default="1", nullable=False),
            sa.Column("used_count", sa.Integer(), server_default="0", nullable=False),
            sa.Column("is_active", sa.Boolean(), server_default="1", nullable=False),
            sa.Column("allow_below_cost", sa.Boolean(), server_default="0", nullable=False),
            sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
            sa.Column("valid_until", sa.DateTime(timezone=True), nullable=True),
            sa.Column("applicable_product_id", sa.Integer(), sa.ForeignKey("products.id", ondelete="SET NULL"), nullable=True),
            sa.Column("applicable_category_id", sa.Integer(), sa.ForeignKey("categories.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("created_by", sa.String(100), server_default="system", nullable=False),
            sa.UniqueConstraint("code", name="uq_promocodes_code"),
        )
        op.create_index("ix_promocodes_code", "promocodes", ["code"])
        op.create_index("ix_promocodes_is_active", "promocodes", ["is_active"])

    # 2. Create promocode_usages table
    if "promocode_usages" not in existing_tables:
        op.create_table(
            "promocode_usages",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("promocode_id", sa.Integer(), sa.ForeignKey("promocodes.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("order_id", sa.Integer(), sa.ForeignKey("orders.id", ondelete="SET NULL"), nullable=True),
            sa.Column("discount_amount", sa.Numeric(10, 2), nullable=False),
            sa.Column("used_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("promocode_id", "order_id", name="uq_promocode_usages_promo_order"),
        )
        op.create_index("ix_promocode_usages_promocode_id", "promocode_usages", ["promocode_id"])
        op.create_index("ix_promocode_usages_user_id", "promocode_usages", ["user_id"])
        op.create_index("ix_promocode_usages_order_id", "promocode_usages", ["order_id"])

    # 3. Add columns to checkout_sessions
    if "checkout_sessions" in existing_tables:
        cols = {c["name"] for c in inspector.get_columns("checkout_sessions")}
        with op.batch_alter_table("checkout_sessions") as batch_op:
            if "promocode_id" not in cols:
                batch_op.add_column(
                    sa.Column("promocode_id", sa.Integer(), sa.ForeignKey("promocodes.id", ondelete="SET NULL", name="fk_checkout_sessions_promocode_id"), nullable=True),
                )
            if "discount_amount" not in cols:
                batch_op.add_column(
                    sa.Column("discount_amount", sa.Numeric(10, 2), server_default="0.00", nullable=False),
                )

    # 4. Add columns to orders
    if "orders" in existing_tables:
        cols = {c["name"] for c in inspector.get_columns("orders")}
        with op.batch_alter_table("orders") as batch_op:
            if "promocode_id" not in cols:
                batch_op.add_column(
                    sa.Column("promocode_id", sa.Integer(), sa.ForeignKey("promocodes.id", ondelete="SET NULL", name="fk_orders_promocode_id"), nullable=True),
                )
            if "discount_amount" not in cols:
                batch_op.add_column(
                    sa.Column("discount_amount", sa.Numeric(10, 2), server_default="0.00", nullable=False),
                )
            if "original_amount" not in cols:
                batch_op.add_column(
                    sa.Column("original_amount", sa.Numeric(10, 2), nullable=True),
                )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "orders" in existing_tables:
        cols = {c["name"] for c in inspector.get_columns("orders")}
        with op.batch_alter_table("orders") as batch_op:
            if "original_amount" in cols:
                batch_op.drop_column("original_amount")
            if "discount_amount" in cols:
                batch_op.drop_column("discount_amount")
            if "promocode_id" in cols:
                batch_op.drop_column("promocode_id")

    if "checkout_sessions" in existing_tables:
        cols = {c["name"] for c in inspector.get_columns("checkout_sessions")}
        with op.batch_alter_table("checkout_sessions") as batch_op:
            if "discount_amount" in cols:
                batch_op.drop_column("discount_amount")
            if "promocode_id" in cols:
                batch_op.drop_column("promocode_id")

    if "promocode_usages" in existing_tables:
        op.drop_table("promocode_usages")

    if "promocodes" in existing_tables:
        op.drop_table("promocodes")
