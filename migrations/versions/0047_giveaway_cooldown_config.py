"""Giveaway Cooldown System — Configurable Free and Bonus cooldowns.

Revision ID: 0047_giveaway_cooldown_config
Revises: 0046_payout_attempt_uniqueness
Create Date: 2026-09-20

Changes in this migration:
1. giveaways:
   - ADD cooldown_seconds (Integer, NOT NULL, server_default='3600')
   - ADD bonus_cooldown_seconds (Integer, NOT NULL, server_default='300')
2. giveaway_participants:
   - ADD last_free_attempt_at (DateTime(timezone=True), nullable=True)
   - ADD last_bonus_attempt_at (DateTime(timezone=True), nullable=True)
   - Backfill last_free_attempt_at = last_attempted_at for existing rows
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "0047_giveaway_cooldown_config"
down_revision = "0046_payout_attempt_uniqueness"
branch_labels = None
depends_on = None


def _column_exists(table_name: str, column_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    columns = [c["name"] for c in insp.get_columns(table_name)]
    return column_name in columns


def upgrade() -> None:
    # 1. giveaways.cooldown_seconds
    if not _column_exists("giveaways", "cooldown_seconds"):
        op.add_column(
            "giveaways",
            sa.Column(
                "cooldown_seconds",
                sa.Integer(),
                server_default="3600",
                nullable=False,
            ),
        )

    # 2. giveaways.bonus_cooldown_seconds
    if not _column_exists("giveaways", "bonus_cooldown_seconds"):
        op.add_column(
            "giveaways",
            sa.Column(
                "bonus_cooldown_seconds",
                sa.Integer(),
                server_default="300",
                nullable=False,
            ),
        )

    # 3. giveaway_participants.last_free_attempt_at
    if not _column_exists("giveaway_participants", "last_free_attempt_at"):
        op.add_column(
            "giveaway_participants",
            sa.Column(
                "last_free_attempt_at",
                sa.DateTime(timezone=True),
                nullable=True,
            ),
        )

    # 4. giveaway_participants.last_bonus_attempt_at
    if not _column_exists("giveaway_participants", "last_bonus_attempt_at"):
        op.add_column(
            "giveaway_participants",
            sa.Column(
                "last_bonus_attempt_at",
                sa.DateTime(timezone=True),
                nullable=True,
            ),
        )

    # 5. Backfill existing participants: last_free_attempt_at = last_attempted_at
    op.execute(
        sa.text(
            "UPDATE giveaway_participants "
            "SET last_free_attempt_at = last_attempted_at "
            "WHERE last_free_attempt_at IS NULL AND last_attempted_at IS NOT NULL"
        )
    )


def downgrade() -> None:
    if _column_exists("giveaway_participants", "last_bonus_attempt_at"):
        op.drop_column("giveaway_participants", "last_bonus_attempt_at")

    if _column_exists("giveaway_participants", "last_free_attempt_at"):
        op.drop_column("giveaway_participants", "last_free_attempt_at")

    if _column_exists("giveaways", "bonus_cooldown_seconds"):
        op.drop_column("giveaways", "bonus_cooldown_seconds")

    if _column_exists("giveaways", "cooldown_seconds"):
        op.drop_column("giveaways", "cooldown_seconds")
