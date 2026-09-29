"""Add CampaignDraw.pending_secret for Stage 1 → Stage 2 secret hand-off.

Revision ID: 0052_campaign_draw_pending_secret
Revises: 0051_referral_wallet_reward
Create Date: 2026-09-29

Adds:
    campaign_draws.pending_secret (VARCHAR(64), nullable=True, default NULL)

Semantic lifecycle:
    BEFORE Stage 1 commit : NULL
    AFTER  Stage 1 commit : 64-char cryptographically random hex secret
                            (used to derive commit_hash; NOT yet revealed)
    AFTER  Stage 2 commit : NULL  (cleared atomically with revealed_secret write)

Security invariants:
    - pending_secret MUST NOT appear in any customer or admin API response.
    - pending_secret MUST NOT appear in any log, exception message, or draw_metadata JSON.
    - pending_secret MUST NOT be included in any serialised campaign/draw object.
    - All serialisers must use explicit allow-lists; this column must never be
      accidentally included via model-level serialisation.
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0052_campaign_draw_pending_secret"
down_revision = "0051_referral_wallet_reward"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "campaign_draws" in existing_tables:
        cols = {c["name"] for c in inspector.get_columns("campaign_draws")}
        with op.batch_alter_table("campaign_draws") as batch_op:
            if "pending_secret" not in cols:
                batch_op.add_column(
                    sa.Column("pending_secret", sa.String(64), nullable=True)
                )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "campaign_draws" in existing_tables:
        cols = {c["name"] for c in inspector.get_columns("campaign_draws")}
        with op.batch_alter_table("campaign_draws") as batch_op:
            if "pending_secret" in cols:
                batch_op.drop_column("pending_secret")
