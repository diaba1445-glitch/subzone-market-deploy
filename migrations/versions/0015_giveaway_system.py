"""Giveaway system: campaigns, tickets, participants, winners, attempts

Revision ID: 0015_giveaway_system
Revises: 0014_product_custom_name

Creates:
    giveaways              -- Giveaway campaigns with prize link and configuration
    giveaway_tickets       -- Pre-generated persistent ticket pool with winning flags
    giveaway_participants  -- Per-user-per-giveaway tracking and cooldown authority
    giveaway_winners       -- Immutable record of winners and order grants
    giveaway_attempts      -- History of valid user participation attempts

Constraints & Indexes:
    - giveaways: CheckConstraint on winner_count/ticket_count, status/date indexes
    - giveaway_tickets: uq_giveaway_tickets_gw_num(giveaway_id, number)
    - giveaway_participants: uq_giveaway_participants_gw_user(giveaway_id, user_id)
    - giveaway_winners: uq_giveaway_winners_gw_user(giveaway_id, user_id),
                        uq_giveaway_winners_ticket(ticket_id),
                        uq_giveaway_winners_order(order_id)
    - giveaway_attempts: composite indexes for cooldown lookups and analytics
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0015_giveaway_system"
down_revision = "0014_product_custom_name"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = inspector.get_table_names()

    # -----------------------------------------------------------------------
    # giveaways
    # -----------------------------------------------------------------------
    if "giveaways" not in existing_tables:
        op.create_table(
            "giveaways",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(255), nullable=False),
            sa.Column("product_id", sa.Integer(), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("winner_count", sa.Integer(), nullable=False),
            sa.Column("ticket_count", sa.Integer(), nullable=False),
            sa.Column("status", sa.String(20), server_default="DRAFT", nullable=False),
            sa.Column("starts_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_by", sa.BigInteger(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="RESTRICT"),
            sa.PrimaryKeyConstraint("id"),
            sa.CheckConstraint("winner_count >= 1 AND ticket_count >= 1 AND winner_count <= ticket_count", name="chk_giveaways_counts"),
        )
        op.create_index("ix_giveaways_status", "giveaways", ["status"])
        op.create_index("ix_giveaways_status_dates", "giveaways", ["status", "starts_at", "ends_at"])
        op.create_index("ix_giveaways_product_id", "giveaways", ["product_id"])

    # -----------------------------------------------------------------------
    # giveaway_tickets
    # -----------------------------------------------------------------------
    if "giveaway_tickets" not in existing_tables:
        op.create_table(
            "giveaway_tickets",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("giveaway_id", sa.Integer(), nullable=False),
            sa.Column("number", sa.Integer(), nullable=False),
            sa.Column("is_winner", sa.Boolean(), server_default="0", nullable=False),
            sa.Column("claimed_by_user_id", sa.Integer(), nullable=True),
            sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.ForeignKeyConstraint(["giveaway_id"], ["giveaways.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["claimed_by_user_id"], ["users.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("giveaway_id", "number", name="uq_giveaway_tickets_gw_num"),
        )
        op.create_index("ix_giveaway_tickets_winner_claimed", "giveaway_tickets", ["giveaway_id", "is_winner", "claimed_by_user_id"])
        op.create_index("ix_giveaway_tickets_claimed_user", "giveaway_tickets", ["claimed_by_user_id"])

    # -----------------------------------------------------------------------
    # giveaway_participants
    # -----------------------------------------------------------------------
    if "giveaway_participants" not in existing_tables:
        op.create_table(
            "giveaway_participants",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("giveaway_id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("last_attempted_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("is_winner", sa.Boolean(), server_default="0", nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.ForeignKeyConstraint(["giveaway_id"], ["giveaways.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("giveaway_id", "user_id", name="uq_giveaway_participants_gw_user"),
        )

    # -----------------------------------------------------------------------
    # giveaway_winners
    # -----------------------------------------------------------------------
    if "giveaway_winners" not in existing_tables:
        op.create_table(
            "giveaway_winners",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("giveaway_id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("ticket_id", sa.Integer(), nullable=False),
            sa.Column("product_id", sa.Integer(), nullable=False),
            sa.Column("order_id", sa.Integer(), nullable=True),
            sa.Column("fulfillment_status", sa.String(30), server_default="PENDING", nullable=False),
            sa.Column("won_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.ForeignKeyConstraint(["giveaway_id"], ["giveaways.id"], ondelete="RESTRICT"),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
            sa.ForeignKeyConstraint(["ticket_id"], ["giveaway_tickets.id"], ondelete="RESTRICT"),
            sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="RESTRICT"),
            sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("giveaway_id", "user_id", name="uq_giveaway_winners_gw_user"),
            sa.UniqueConstraint("ticket_id", name="uq_giveaway_winners_ticket"),
            sa.UniqueConstraint("order_id", name="uq_giveaway_winners_order"),
        )
        op.create_index("ix_giveaway_winners_gw_status", "giveaway_winners", ["giveaway_id", "fulfillment_status"])
        op.create_index("ix_giveaway_winners_user", "giveaway_winners", ["user_id"])

    # -----------------------------------------------------------------------
    # giveaway_attempts
    # -----------------------------------------------------------------------
    if "giveaway_attempts" not in existing_tables:
        op.create_table(
            "giveaway_attempts",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("giveaway_id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("ticket_number", sa.Integer(), nullable=False),
            sa.Column("result", sa.String(20), nullable=False),
            sa.Column("attempted_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.ForeignKeyConstraint(["giveaway_id"], ["giveaways.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_giveaway_attempts_gw_user_time", "giveaway_attempts", ["giveaway_id", "user_id", "attempted_at"])
        op.create_index("ix_giveaway_attempts_gw_result", "giveaway_attempts", ["giveaway_id", "result"])


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = inspector.get_table_names()

    # Drop in reverse dependency order
    if "giveaway_attempts" in existing_tables:
        op.drop_table("giveaway_attempts")
    if "giveaway_winners" in existing_tables:
        op.drop_table("giveaway_winners")
    if "giveaway_participants" in existing_tables:
        op.drop_table("giveaway_participants")
    if "giveaway_tickets" in existing_tables:
        op.drop_table("giveaway_tickets")
    if "giveaways" in existing_tables:
        op.drop_table("giveaways")
