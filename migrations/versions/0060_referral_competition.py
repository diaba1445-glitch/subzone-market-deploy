"""Create referral_competitions table.

Revision ID: 0060_referral_competition
Revises: 0059_preset_auto_broadcast
Create Date: 2026-10-06

Tables:
    - referral_competitions:
        - id: INTEGER primary key
        - name: VARCHAR(200) NOT NULL
        - description: TEXT
        - status: VARCHAR(30) NOT NULL DEFAULT 'SCHEDULED'
        - starts_at: TIMESTAMP WITH TIME ZONE NOT NULL
        - ends_at: TIMESTAMP WITH TIME ZONE NOT NULL
        - target_referrals: INTEGER NOT NULL
        - reward_type: VARCHAR(30) NOT NULL DEFAULT 'WALLET'
        - reward_config: JSON NOT NULL DEFAULT '{}'
        - announcement_mode: VARCHAR(30) NOT NULL DEFAULT 'MANUAL_DRAFT'
        - winner_user_id: INTEGER FK to users.id
        - winner_reached_at: TIMESTAMP WITH TIME ZONE
        - winner_referral_count: INTEGER
        - completed_at: TIMESTAMP WITH TIME ZONE
        - reward_status: VARCHAR(30) NOT NULL DEFAULT 'NONE'
        - reward_reference: JSON
        - announcement_status: VARCHAR(30) NOT NULL DEFAULT 'NONE'
        - created_by: INTEGER FK to admin_users.id
        - created_at: TIMESTAMP WITH TIME ZONE NOT NULL
        - updated_at: TIMESTAMP WITH TIME ZONE NOT NULL
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0060_referral_competition"
down_revision = "0059_preset_auto_broadcast"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "referral_competitions" not in existing_tables:
        op.create_table(
            "referral_competitions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(length=200), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("status", sa.String(length=30), server_default="SCHEDULED", nullable=False),
            sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("target_referrals", sa.Integer(), nullable=False),
            sa.Column("reward_type", sa.String(length=30), server_default="WALLET", nullable=False),
            sa.Column("reward_config", sa.JSON(), server_default="{}", nullable=False),
            sa.Column("announcement_mode", sa.String(length=30), server_default="MANUAL_DRAFT", nullable=False),
            sa.Column("winner_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("winner_reached_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("winner_referral_count", sa.Integer(), nullable=True),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("reward_status", sa.String(length=30), server_default="NONE", nullable=False),
            sa.Column("reward_reference", sa.JSON(), nullable=True),
            sa.Column("announcement_status", sa.String(length=30), server_default="NONE", nullable=False),
            sa.Column("created_by", sa.Integer(), sa.ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        )
        op.create_index(
            "ix_referral_competitions_status",
            "referral_competitions",
            ["status"],
            unique=False,
        )
        op.create_index(
            "ix_referral_competitions_dates",
            "referral_competitions",
            ["starts_at", "ends_at"],
            unique=False,
        )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "referral_competitions" in existing_tables:
        op.drop_index("ix_referral_competitions_dates", table_name="referral_competitions")
        op.drop_index("ix_referral_competitions_status", table_name="referral_competitions")
        op.drop_table("referral_competitions")
