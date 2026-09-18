"""Add expires_at column to checkout_sessions.

Revision ID: 0040_checkout_session_expires_at
Revises: 0039_fix_deposit_idempotency_scope
Create Date: 2026-09-18

Problem
-------
The CheckoutSession ORM model defines an `expires_at` column (DateTime, NOT NULL)
but no migration ever created this column in the database.  The periodic
`checkout_session_purge` job therefore fails on every tick with:

    ProgrammingError: column "expires_at" does not exist

This migration adds the missing column safely:

  1. Add expires_at as nullable (required to avoid NOT NULL violation on existing rows).
  2. Backfill existing rows to NOW() in UTC — these rows pre-date the column and
     have no valid expiry, so they are immediately eligible for the purge job.
     This is safe: any active checkout session that arrived before this migration
     would already be stale (sessions are short-lived, typically < 30 minutes).
  3. Alter the column to NOT NULL to match the model definition.
  4. Create an index on expires_at to make the purge query efficient:
       SELECT id FROM checkout_sessions WHERE expires_at < NOW() LIMIT 500

Migration safety
----------------
- Idempotent: checks for column existence before adding.
- No destructive changes to existing data.
- No FK or constraint changes.
- Reversible: downgrade drops the column and index.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0040_checkout_session_expires_at"
down_revision = "0039_fix_deposit_idempotency_scope"
branch_labels = None
depends_on = None

_TABLE = "checkout_sessions"
_COL = "expires_at"
_INDEX = "ix_checkout_sessions_expires_at"


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_cols = {c["name"] for c in inspector.get_columns(_TABLE)}

    if _COL in existing_cols:
        # Already present — nothing to do (idempotent)
        return

    # Step 1: Add as nullable so existing rows don't violate NOT NULL.
    op.add_column(
        _TABLE,
        sa.Column(_COL, sa.DateTime(timezone=True), nullable=True),
    )

    # Step 2: Backfill existing rows.
    # Pre-migration checkout sessions have no known expiry.  They are stale by
    # definition so we set expires_at = NOW() making them immediately eligible
    # for the purge job (expires_at < NOW() will be true on the very next tick).
    conn.execute(
        sa.text(
            f"UPDATE {_TABLE} SET {_COL} = NOW() WHERE {_COL} IS NULL"
        )
    )

    # Step 3: Tighten to NOT NULL to match the ORM model.
    with op.batch_alter_table(_TABLE) as batch_op:
        batch_op.alter_column(
            _COL,
            existing_type=sa.DateTime(timezone=True),
            nullable=False,
        )

    # Step 4: Index for efficient purge queries.
    existing_indexes = {idx["name"] for idx in inspector.get_indexes(_TABLE)}
    if _INDEX not in existing_indexes:
        op.create_index(_INDEX, _TABLE, [_COL], unique=False)


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)

    # Drop index first (if it exists)
    existing_indexes = {idx["name"] for idx in inspector.get_indexes(_TABLE)}
    if _INDEX in existing_indexes:
        op.drop_index(_INDEX, table_name=_TABLE)

    # Drop column (if it exists)
    existing_cols = {c["name"] for c in inspector.get_columns(_TABLE)}
    if _COL in existing_cols:
        with op.batch_alter_table(_TABLE) as batch_op:
            batch_op.drop_column(_COL)
