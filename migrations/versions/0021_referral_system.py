"""Referral System tables: settings, referrals, and chances.

Revision ID: 0021_referral_system
Revises: 0020_admin_telegram_login_ticket

Creates:
    referral_settings -- Singleton configuration table for referral rules, win rates, and prizes
    referrals        -- Tracks inviter-to-referee relations and conversion status
    referral_chances -- Tracks Silver (join) and Gold (purchase) lucky box attempts
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0021_referral_system"
down_revision = "0020_admin_telegram_login_ticket"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    # 1. Create referral_settings singleton table
    if "referral_settings" not in existing_tables:
        op.create_table(
            "referral_settings",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("tier1_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("tier1_win_rate_percent", sa.Numeric(5, 2), nullable=False, server_default="15.00"),
            sa.Column("tier1_daily_cap", sa.Integer(), nullable=False, server_default="3"),
            sa.Column("tier1_prize_text", sa.Text(), nullable=False, server_default="5% Discount Code: WELCOME5"),
            sa.Column("tier2_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("tier2_min_order_amount", sa.Numeric(12, 2), nullable=False, server_default="50.00"),
            sa.Column("tier2_win_rate_percent", sa.Numeric(5, 2), nullable=False, server_default="100.00"),
            sa.Column("tier2_product_id", sa.Integer(), nullable=True),
            sa.Column("tier2_reward_friend", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("anti_fraud_same_phone", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_by", sa.String(255), nullable=False, server_default="system"),
            sa.ForeignKeyConstraint(["tier2_product_id"], ["products.id"], ondelete="SET NULL"),
        )

    # 2. Create referrals table
    if "referrals" not in existing_tables:
        op.create_table(
            "referrals",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("referrer_id", sa.Integer(), nullable=False),
            sa.Column("referee_id", sa.Integer(), nullable=False),
            sa.Column("status", sa.String(30), nullable=False, server_default="PENDING"),
            sa.Column("qualifying_order_id", sa.Integer(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("converted_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["referrer_id"], ["users.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["referee_id"], ["users.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["qualifying_order_id"], ["orders.id"], ondelete="SET NULL"),
            sa.UniqueConstraint("referee_id", name="uq_referrals_referee_id"),
        )
        op.create_index("ix_referrals_referrer_id", "referrals", ["referrer_id"])
        op.create_index("ix_referrals_referee_id", "referrals", ["referee_id"])
        op.create_index("ix_referrals_status", "referrals", ["status"])

    # 3. Create referral_chances table
    if "referral_chances" not in existing_tables:
        op.create_table(
            "referral_chances",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("referral_id", sa.Integer(), nullable=False),
            sa.Column("tier", sa.String(20), nullable=False),
            sa.Column("status", sa.String(20), nullable=False, server_default="AVAILABLE"),
            sa.Column("result", sa.String(20), nullable=True),
            sa.Column("reward_order_id", sa.Integer(), nullable=True),
            sa.Column("reward_details", sa.Text(), nullable=True),
            sa.Column("claimed_box", sa.Integer(), nullable=True),
            sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["referral_id"], ["referrals.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["reward_order_id"], ["orders.id"], ondelete="SET NULL"),
        )
        op.create_index("ix_ref_chances_user_status", "referral_chances", ["user_id", "status"])
        op.create_index("ix_ref_chances_tier", "referral_chances", ["tier"])
        op.create_index("ix_ref_chances_created_at", "referral_chances", ["created_at"])


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "referral_chances" in existing_tables:
        op.drop_table("referral_chances")
    if "referrals" in existing_tables:
        op.drop_table("referrals")
    if "referral_settings" in existing_tables:
        op.drop_table("referral_settings")
