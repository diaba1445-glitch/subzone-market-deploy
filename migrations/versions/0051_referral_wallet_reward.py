"""Tier 1 referral wallet reward mechanism.

Revision ID: 0051_referral_wallet_reward
Revises: 0050_attempt_notification_settings
Create Date: 2026-09-28

Adds:
    referral_settings.tier1_wallet_amount (Numeric(12, 2), default 0.00)
    referral_settings.tier1_wallet_friend_amount (Numeric(12, 2), default 0.00)
    referrals.tier1_reward_status (String(30), default 'NONE')
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0051_referral_wallet_reward"
down_revision = "0050_attempt_notification_settings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "referral_settings" in existing_tables:
        cols = {c["name"] for c in inspector.get_columns("referral_settings")}
        with op.batch_alter_table("referral_settings") as batch_op:
            if "tier1_wallet_amount" not in cols:
                batch_op.add_column(
                    sa.Column("tier1_wallet_amount", sa.Numeric(12, 2), server_default="0.00", nullable=False),
                )
            if "tier1_wallet_friend_amount" not in cols:
                batch_op.add_column(
                    sa.Column("tier1_wallet_friend_amount", sa.Numeric(12, 2), server_default="0.00", nullable=False),
                )

    if "referrals" in existing_tables:
        ref_cols = {c["name"] for c in inspector.get_columns("referrals")}
        with op.batch_alter_table("referrals") as batch_op:
            if "tier1_reward_status" not in ref_cols:
                batch_op.add_column(
                    sa.Column("tier1_reward_status", sa.String(30), server_default="NONE", nullable=False),
                )
                batch_op.create_index("ix_referrals_tier1_reward_status", ["tier1_reward_status"])


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "referrals" in existing_tables:
        ref_cols = {c["name"] for c in inspector.get_columns("referrals")}
        indexes = {ix["name"] for ix in inspector.get_indexes("referrals")}
        with op.batch_alter_table("referrals") as batch_op:
            if "ix_referrals_tier1_reward_status" in indexes:
                batch_op.drop_index("ix_referrals_tier1_reward_status")
            if "tier1_reward_status" in ref_cols:
                batch_op.drop_column("tier1_reward_status")

    if "referral_settings" in existing_tables:
        cols = {c["name"] for c in inspector.get_columns("referral_settings")}
        with op.batch_alter_table("referral_settings") as batch_op:
            if "tier1_wallet_friend_amount" in cols:
                batch_op.drop_column("tier1_wallet_friend_amount")
            if "tier1_wallet_amount" in cols:
                batch_op.drop_column("tier1_wallet_amount")
