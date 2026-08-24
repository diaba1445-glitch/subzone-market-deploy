"""Phase 2.0A — Supplier providers registry table

Revision ID: 0009_supplier_providers
Revises: 0008_support_forum_topics

Creates the ``supplier_providers`` table which is the provider identity
registry for the multi-provider catalog. Seeds the InsightX provider row
(id=1, slug='insightx') so that existing products can be backfilled to it
in migration 0010.

This migration is additive-only and makes no changes to existing tables.
"""
from __future__ import annotations

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0009_supplier_providers"
down_revision = "0008_support_forum_topics"
branch_labels = None
depends_on = None

_TABLE = "supplier_providers"


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)

    if _TABLE not in inspector.get_table_names():
        op.create_table(
            _TABLE,
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("slug", sa.String(60), nullable=False),
            sa.Column("name", sa.String(255), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("slug", name="uq_supplier_providers_slug"),
        )
        op.create_index("ix_supplier_providers_slug", _TABLE, ["slug"], unique=True)

    # Seed the InsightX provider row with a fixed id=1 so that migration 0010
    # can safely backfill all existing products to provider_id=1.
    # ON CONFLICT (id) DO NOTHING is idempotent on both PostgreSQL and SQLite.
    now = datetime.now(UTC).isoformat()
    conn.execute(
        sa.text(
            "INSERT INTO supplier_providers (id, slug, name, is_active, created_at) "
            "VALUES (1, 'insightx', 'InsightX Store', true, :now) "
            "ON CONFLICT (id) DO NOTHING"
        ),
        {"now": now},
    )

    # Seed the Reseller API provider row with id=2.
    conn.execute(
        sa.text(
            "INSERT INTO supplier_providers (id, slug, name, is_active, created_at) "
            "VALUES (2, 'reseller', 'Reseller API', true, :now) "
            "ON CONFLICT (id) DO NOTHING"
        ),
        {"now": now},
    )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if _TABLE in inspector.get_table_names():
        existing_indexes = [idx["name"] for idx in inspector.get_indexes(_TABLE)]
        if "ix_supplier_providers_slug" in existing_indexes:
            op.drop_index("ix_supplier_providers_slug", table_name=_TABLE)
        op.drop_table(_TABLE)
