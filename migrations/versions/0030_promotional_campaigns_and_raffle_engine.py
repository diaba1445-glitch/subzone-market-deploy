"""Create promotional campaigns and raffle engine tables.

Revision ID: 0030_promotional_campaigns_and_raffle_engine
Revises: 0029_auto_broadcast_drafts_and_presets

Modifies:
    - creates table campaigns
    - creates table campaign_rules
    - creates table campaign_prizes
    - creates table campaign_entries
    - creates table campaign_participants
    - creates table campaign_draw_snapshots
    - creates table campaign_draws
    - creates table campaign_winners
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0030_promotional_campaigns_and_raffle_engine"
down_revision = "0029_auto_broadcast_drafts_and_presets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    # 1. campaigns
    if "campaigns" not in existing_tables:
        op.create_table(
            "campaigns",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("title", sa.String(255), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("banner_image_url", sa.String(500), nullable=True),
            sa.Column("status", sa.String(20), server_default="DRAFT", nullable=False),
            sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("auto_draw_on_end", sa.Boolean(), server_default="1", nullable=False),
            sa.Column("allow_multiple_wins_per_user", sa.Boolean(), server_default="0", nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.CheckConstraint("starts_at < ends_at", name="chk_campaigns_dates"),
        )
        op.create_index("ix_campaigns_status", "campaigns", ["status"])
        op.create_index("ix_campaigns_dates", "campaigns", ["status", "starts_at", "ends_at"])

    # 2. campaign_rules
    if "campaign_rules" not in existing_tables:
        op.create_table(
            "campaign_rules",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("campaign_id", sa.Integer(), sa.ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False),
            sa.Column("rule_type", sa.String(30), nullable=False),
            sa.Column("min_order_amount", sa.Numeric(12, 2), nullable=True),
            sa.Column("tickets_awarded", sa.Integer(), server_default="1", nullable=False),
            sa.Column("max_tickets_per_user", sa.Integer(), nullable=True),
            sa.Column("is_active", sa.Boolean(), server_default="1", nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.CheckConstraint("tickets_awarded >= 1", name="chk_campaign_rules_tickets"),
        )
        op.create_index("ix_campaign_rules_campaign_id", "campaign_rules", ["campaign_id"])
        op.create_index("ix_campaign_rules_type", "campaign_rules", ["rule_type"])

    # 3. campaign_prizes
    if "campaign_prizes" not in existing_tables:
        op.create_table(
            "campaign_prizes",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("campaign_id", sa.Integer(), sa.ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False),
            sa.Column("rank", sa.Integer(), server_default="1", nullable=False),
            sa.Column("prize_type", sa.String(20), server_default="PRODUCT", nullable=False),
            sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id", ondelete="SET NULL"), nullable=True),
            sa.Column("prize_title", sa.String(255), nullable=False),
            sa.Column("prize_description", sa.Text(), nullable=True),
            sa.Column("prize_image_url", sa.String(500), nullable=True),
            sa.Column("winner_count", sa.Integer(), server_default="1", nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.CheckConstraint("winner_count >= 1", name="chk_campaign_prizes_winner_count"),
            sa.CheckConstraint("rank >= 1", name="chk_campaign_prizes_rank"),
        )
        op.create_index("ix_campaign_prizes_campaign_rank", "campaign_prizes", ["campaign_id", "rank"])

    # 4. campaign_entries
    if "campaign_entries" not in existing_tables:
        op.create_table(
            "campaign_entries",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("campaign_id", sa.Integer(), sa.ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("rule_id", sa.Integer(), sa.ForeignKey("campaign_rules.id", ondelete="SET NULL"), nullable=True),
            sa.Column("tickets_count", sa.Integer(), nullable=False),
            sa.Column("source_type", sa.String(30), nullable=False),
            sa.Column("source_id", sa.String(100), nullable=False),
            sa.Column("reason", sa.String(255), nullable=True),
            sa.Column("status", sa.String(20), server_default="ACTIVE", nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("void_reason", sa.String(255), nullable=True),
            sa.UniqueConstraint("campaign_id", "source_type", "source_id", "rule_id", name="uq_campaign_entries_source_rule"),
            sa.CheckConstraint("tickets_count >= 1", name="chk_campaign_entries_tickets"),
        )
        op.create_index("ix_campaign_entries_campaign_user", "campaign_entries", ["campaign_id", "user_id"])
        op.create_index("ix_campaign_entries_status", "campaign_entries", ["status"])
        op.create_index("ix_campaign_entries_source", "campaign_entries", ["source_type", "source_id"])

    # 5. campaign_participants
    if "campaign_participants" not in existing_tables:
        op.create_table(
            "campaign_participants",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("campaign_id", sa.Integer(), sa.ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("total_tickets", sa.Integer(), server_default="0", nullable=False),
            sa.Column("last_ticket_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("campaign_id", "user_id", name="uq_campaign_participants_user"),
            sa.CheckConstraint("total_tickets >= 0", name="chk_campaign_participants_tickets"),
        )
        op.create_index("ix_campaign_participants_tickets", "campaign_participants", ["campaign_id", "total_tickets"])

    # 6. campaign_draw_snapshots
    if "campaign_draw_snapshots" not in existing_tables:
        op.create_table(
            "campaign_draw_snapshots",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("campaign_id", sa.Integer(), sa.ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False),
            sa.Column("total_eligible_participants", sa.Integer(), nullable=False),
            sa.Column("total_active_tickets", sa.Integer(), nullable=False),
            sa.Column("snapshot_hash", sa.String(64), nullable=False),
            sa.Column("snapshot_data", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("campaign_id", name="uq_campaign_draw_snapshots_campaign"),
        )

    # 7. campaign_draws
    if "campaign_draws" not in existing_tables:
        op.create_table(
            "campaign_draws",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("campaign_id", sa.Integer(), sa.ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False),
            sa.Column("snapshot_id", sa.Integer(), sa.ForeignKey("campaign_draw_snapshots.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("status", sa.String(20), server_default="DRAWING", nullable=False),
            sa.Column("algorithm_version", sa.String(30), server_default="CSPRNG-SHA256-V1", nullable=False),
            sa.Column("commit_hash", sa.String(64), nullable=False),
            sa.Column("revealed_secret", sa.String(64), nullable=True),
            sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("triggered_by", sa.String(100), server_default="SYSTEM", nullable=False),
            sa.Column("draw_metadata", sa.JSON(), server_default="{}", nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("campaign_id", name="uq_campaign_draws_campaign"),
        )
        op.create_index("ix_campaign_draws_status", "campaign_draws", ["status"])

    # 8. campaign_winners
    if "campaign_winners" not in existing_tables:
        op.create_table(
            "campaign_winners",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("draw_id", sa.Integer(), sa.ForeignKey("campaign_draws.id", ondelete="CASCADE"), nullable=False),
            sa.Column("campaign_id", sa.Integer(), sa.ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("prize_id", sa.Integer(), sa.ForeignKey("campaign_prizes.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("winning_ticket_number", sa.Integer(), nullable=False),
            sa.Column("claim_reference", sa.String(32), nullable=False),
            sa.Column("fulfillment_status", sa.String(30), server_default="PENDING_CLAIM", nullable=False),
            sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("admin_notes", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("draw_id", "prize_id", "winning_ticket_number", name="uq_campaign_winners_draw_ticket"),
        )
        op.create_index("ix_campaign_winners_campaign", "campaign_winners", ["campaign_id"])
        op.create_index("ix_campaign_winners_user", "campaign_winners", ["user_id"])
        op.create_index("ix_campaign_winners_status", "campaign_winners", ["fulfillment_status"])
        op.create_index("ix_campaign_winners_claim_ref", "campaign_winners", ["claim_reference"], unique=True)


def downgrade() -> None:
    op.drop_table("campaign_winners")
    op.drop_table("campaign_draws")
    op.drop_table("campaign_draw_snapshots")
    op.drop_table("campaign_participants")
    op.drop_table("campaign_entries")
    op.drop_table("campaign_prizes")
    op.drop_table("campaign_rules")
    op.drop_table("campaigns")
