"""Link Referral system to active Giveaway campaigns.

Revision ID: 0022_referral_giveaway_linking
Revises: 0021_referral_system

Adds:
    referral_settings.tier1_reward_mode (GIVEAWAY / LUCKY_BOX)
    referral_settings.tier1_giveaway_id (FK to giveaways.id)
    referral_settings.tier1_reward_friend (bool, award chance to registering friend too)
    referral_chances.giveaway_id (FK to giveaways.id)
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0022_referral_giveaway_linking"
down_revision = "0021_referral_system"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "referral_settings" in existing_tables:
        cols = {c["name"] for c in inspector.get_columns("referral_settings")}
        with op.batch_alter_table("referral_settings") as batch_op:
            if "tier1_reward_mode" not in cols:
                batch_op.add_column(
                    sa.Column("tier1_reward_mode", sa.String(20), server_default="LUCKY_BOX", nullable=False),
                )
            if "tier1_giveaway_id" not in cols:
                batch_op.add_column(
                    sa.Column("tier1_giveaway_id", sa.Integer(), sa.ForeignKey("giveaways.id", ondelete="SET NULL", name="fk_referral_settings_giveaway_id"), nullable=True),
                )
            if "tier1_reward_friend" not in cols:
                batch_op.add_column(
                    sa.Column("tier1_reward_friend", sa.Boolean(), server_default="1", nullable=False),
                )

    if "referral_chances" in existing_tables:
        chances_cols = {c["name"] for c in inspector.get_columns("referral_chances")}
        with op.batch_alter_table("referral_chances") as batch_op:
            if "giveaway_id" not in chances_cols:
                batch_op.add_column(
                    sa.Column("giveaway_id", sa.Integer(), sa.ForeignKey("giveaways.id", ondelete="SET NULL", name="fk_referral_chances_giveaway_id"), nullable=True),
                )
                batch_op.create_index("ix_ref_chances_giveaway_id", ["giveaway_id"])


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "referral_chances" in existing_tables:
        chances_cols = {c["name"] for c in inspector.get_columns("referral_chances")}
        with op.batch_alter_table("referral_chances") as batch_op:
            if "giveaway_id" in chances_cols:
                batch_op.drop_index("ix_ref_chances_giveaway_id")
                batch_op.drop_column("giveaway_id")

    if "referral_settings" in existing_tables:
        cols = {c["name"] for c in inspector.get_columns("referral_settings")}
        with op.batch_alter_table("referral_settings") as batch_op:
            if "tier1_reward_friend" in cols:
                batch_op.drop_column("tier1_reward_friend")
            if "tier1_giveaway_id" in cols:
                batch_op.drop_column("tier1_giveaway_id")
            if "tier1_reward_mode" in cols:
                batch_op.drop_column("tier1_reward_mode")
