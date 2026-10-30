"""Support-assisted product purchase inquiries.

Revision ID: 0062_support_assisted_purchases
Revises: 0061_cryptobot_support
Create Date: 2026-10-30
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0062_support_assisted_purchases"
down_revision = "0061_cryptobot_support"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    product_columns = {column["name"] for column in inspector.get_columns("products")}
    if "purchase_mode" not in product_columns:
        with op.batch_alter_table("products") as batch_op:
            batch_op.add_column(
                sa.Column("purchase_mode", sa.String(30), nullable=False, server_default="DIRECT")
            )

    if "support_purchase_inquiries" not in inspector.get_table_names():
        op.create_table(
            "support_purchase_inquiries",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=True),
            sa.Column("telegram_user_id", sa.BigInteger(), nullable=False),
            sa.Column("product_id", sa.Integer(), nullable=True),
            sa.Column("product_name", sa.String(255), nullable=False),
            sa.Column("quantity", sa.Integer(), server_default="1", nullable=False),
            sa.Column("status", sa.String(24), server_default="NEW", nullable=False),
            sa.Column("admin_note", sa.Text(), nullable=True),
            sa.Column("support_conversation_id", sa.Integer(), nullable=True),
            sa.Column("support_chat_id", sa.BigInteger(), nullable=True),
            sa.Column("support_message_id", sa.BigInteger(), nullable=True),
            sa.Column("handled_by_admin_id", sa.Integer(), nullable=True),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["support_conversation_id"], ["support_conversations.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["handled_by_admin_id"], ["admin_users.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "ix_support_purchase_inquiries_status_created",
            "support_purchase_inquiries",
            ["status", "created_at"],
        )
        op.create_index(
            "ix_support_purchase_inquiries_customer_created",
            "support_purchase_inquiries",
            ["telegram_user_id", "created_at"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    if "support_purchase_inquiries" in sa.inspect(bind).get_table_names():
        op.drop_index("ix_support_purchase_inquiries_customer_created", table_name="support_purchase_inquiries")
        op.drop_index("ix_support_purchase_inquiries_status_created", table_name="support_purchase_inquiries")
        op.drop_table("support_purchase_inquiries")
    if "purchase_mode" in {column["name"] for column in sa.inspect(bind).get_columns("products")}:
        with op.batch_alter_table("products") as batch_op:
            batch_op.drop_column("purchase_mode")
