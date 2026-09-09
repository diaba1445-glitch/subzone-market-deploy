"""Add giveaway reward action to promocodes and allow promocode-issued chances.

Revision ID: 0026_promocode_giveaway_reward
Revises: 0025_giveaway_auto_broadcast

Modifies:
    - promocodes:
        - add reward_type VARCHAR(30) DEFAULT 'DISCOUNT' NOT NULL
        - add giveaway_id INTEGER NULL FK giveaways.id
        - add giveaway_chance_count INTEGER DEFAULT 1 NOT NULL
    - referral_chances:
        - make referral_id nullable
        - add promocode_id INTEGER NULL FK promocodes.id
    - promocode_usages:
        - add reward_details VARCHAR(255) NULL
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0026_promocode_giveaway_reward"
down_revision = "0025_giveaway_auto_broadcast"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    # 1. Update promocodes table
    if "promocodes" in existing_tables:
        cols = {c["name"] for c in inspector.get_columns("promocodes")}
        with op.batch_alter_table("promocodes") as batch_op:
            if "reward_type" not in cols:
                batch_op.add_column(
                    sa.Column("reward_type", sa.String(30), server_default="DISCOUNT", nullable=False)
                )
            if "giveaway_id" not in cols:
                batch_op.add_column(
                    sa.Column("giveaway_id", sa.Integer(), sa.ForeignKey("giveaways.id", ondelete="SET NULL", name="fk_promocodes_giveaway_id"), nullable=True)
                )
            if "giveaway_chance_count" not in cols:
                batch_op.add_column(
                    sa.Column("giveaway_chance_count", sa.Integer(), server_default="1", nullable=False)
                )

    # 2. Update referral_chances table
    if "referral_chances" in existing_tables:
        chances_cols = {c["name"] for c in inspector.get_columns("referral_chances")}
        with op.batch_alter_table("referral_chances") as batch_op:
            # Make referral_id nullable so chances can be granted by promo codes
            if "referral_id" in chances_cols:
                batch_op.alter_column("referral_id", existing_type=sa.Integer(), nullable=True)
            if "promocode_id" not in chances_cols:
                batch_op.add_column(
                    sa.Column("promocode_id", sa.Integer(), sa.ForeignKey("promocodes.id", ondelete="SET NULL", name="fk_referral_chances_promocode_id"), nullable=True)
                )

    # 3. Update promocode_usages table
    if "promocode_usages" in existing_tables:
        usage_cols = {c["name"] for c in inspector.get_columns("promocode_usages")}
        with op.batch_alter_table("promocode_usages") as batch_op:
            if "reward_details" not in usage_cols:
                batch_op.add_column(
                    sa.Column("reward_details", sa.String(255), nullable=True)
                )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "promocode_usages" in existing_tables:
        usage_cols = {c["name"] for c in inspector.get_columns("promocode_usages")}
        with op.batch_alter_table("promocode_usages") as batch_op:
            if "reward_details" in usage_cols:
                batch_op.drop_column("reward_details")

    if "referral_chances" in existing_tables:
        chances_cols = {c["name"] for c in inspector.get_columns("referral_chances")}
        with op.batch_alter_table("referral_chances") as batch_op:
            if "promocode_id" in chances_cols:
                batch_op.drop_column("promocode_id")
            if "referral_id" in chances_cols:
                batch_op.alter_column("referral_id", existing_type=sa.Integer(), nullable=False)

    if "promocodes" in existing_tables:
        cols = {c["name"] for c in inspector.get_columns("promocodes")}
        with op.batch_alter_table("promocodes") as batch_op:
            if "giveaway_chance_count" in cols:
                batch_op.drop_column("giveaway_chance_count")
            if "giveaway_id" in cols:
                batch_op.drop_column("giveaway_id")
            if "reward_type" in cols:
                batch_op.drop_column("reward_type")
