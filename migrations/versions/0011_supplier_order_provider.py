"""Phase 2.0C — Add provider_id to supplier_orders table

Revision ID: 0011_supplier_order_provider
Revises: 0010_product_provider_fk

Adds ``provider_id`` (INTEGER NOT NULL DEFAULT 1) to ``supplier_orders``.

This column records which supplier provider API was used to place and must
poll each order. In Phase 2, all new supplier orders default to provider_id=1
(InsightX) to preserve existing fulfillment behavior.

Phase 3 will make FulfillmentService use this column to route polling to the
correct provider API. Until then, the default ensures backward compatibility.

Migration is safe because:
    - supplier_orders has 0 rows at the time of this migration.
    - Adding a column with DEFAULT 1 is additive and non-destructive.

SQLite note:
    SQLite allows ADD COLUMN when the column has a DEFAULT value. We use
    the simple op.add_column() path (no table recreation needed).
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0011_supplier_order_provider"
down_revision = "0010_product_provider_fk"
branch_labels = None
depends_on = None

_TABLE = "supplier_orders"
_COLUMN = "provider_id"


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_cols = {col["name"] for col in inspector.get_columns(_TABLE)}

    if _COLUMN not in existing_cols:
        op.add_column(
            _TABLE,
            sa.Column(
                _COLUMN,
                sa.Integer(),
                nullable=False,
                server_default="1",
            ),
        )
        # Backfill any existing rows to InsightX (provider_id=1).
        # In practice, supplier_orders had 0 rows during this migration.
        conn.execute(
            sa.text(f"UPDATE {_TABLE} SET {_COLUMN} = 1 WHERE {_COLUMN} IS NULL")
        )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_cols = {col["name"] for col in inspector.get_columns(_TABLE)}

    if _COLUMN in existing_cols:
        # SQLite does not support DROP COLUMN in all versions.
        # Use batch_alter_table for compatibility.
        with op.batch_alter_table(_TABLE) as batch_op:
            batch_op.drop_column(_COLUMN)
