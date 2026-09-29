"""Add Stage 2 reliability tracking columns to campaign_draws.

Revision ID: 0053_campaign_draw_stage2_recovery
Revises: 0052_campaign_draw_pending_secret
Create Date: 2026-09-29

Adds three operational columns to ``campaign_draws``:

    stage2_attempts     INTEGER NOT NULL DEFAULT 0
        Incremented atomically in its own transaction BEFORE Stage 2 execution
        begins.  Survives a crash/rollback of the Stage 2 execution transaction,
        providing durable evidence of how many Stage 2 attempts have been made.

    stage2_started_at   TIMESTAMP WITH TIME ZONE NULL
        Set to UTC-now in the same atomic transaction as stage2_attempts.
        Used by the watchdog to detect draws that have been claimed but have
        not progressed (crash window = now - stage2_started_at).

    completed_at        TIMESTAMP WITH TIME ZONE NULL
        Set in the Stage 2 execution transaction when status → COMPLETED.
        Enables latency reporting and audit queries.

These columns are NEVER included in draw_metadata JSON or any API response.
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0053_campaign_draw_stage2_recovery"
down_revision = "0052_campaign_draw_pending_secret"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "campaign_draws" not in existing_tables:
        return

    cols = {c["name"] for c in inspector.get_columns("campaign_draws")}
    with op.batch_alter_table("campaign_draws") as batch_op:
        if "stage2_attempts" not in cols:
            batch_op.add_column(
                sa.Column(
                    "stage2_attempts",
                    sa.Integer,
                    nullable=False,
                    server_default="0",
                )
            )
        if "stage2_started_at" not in cols:
            batch_op.add_column(
                sa.Column("stage2_started_at", sa.DateTime(timezone=True), nullable=True)
            )
        if "completed_at" not in cols:
            batch_op.add_column(
                sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True)
            )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "campaign_draws" not in existing_tables:
        return

    cols = {c["name"] for c in inspector.get_columns("campaign_draws")}
    with op.batch_alter_table("campaign_draws") as batch_op:
        if "completed_at" in cols:
            batch_op.drop_column("completed_at")
        if "stage2_started_at" in cols:
            batch_op.drop_column("stage2_started_at")
        if "stage2_attempts" in cols:
            batch_op.drop_column("stage2_attempts")
