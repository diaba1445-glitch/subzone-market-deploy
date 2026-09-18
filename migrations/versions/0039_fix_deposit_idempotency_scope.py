"""Fix wallet_deposits idempotency key scope: global → per-customer composite.

Revision ID: 0039_fix_deposit_idempotency_scope
Revises: 0038_wallet_deposits
Create Date: 2026-09-18

Bug fix — BUG-01:
  The original uq_deposit_idempotency constraint was table-wide on (client_idempotency_key).
  This caused Customer B to receive a 409 Conflict if they submitted a deposit with the same
  key string as Customer A (e.g. "dep-001").  Idempotency keys are semantically scoped to a
  single customer, so the correct uniqueness is (customer_id, client_idempotency_key).

Migration strategy:
  - Drop the old single-column unique index / constraint.
  - Create a new composite unique constraint on (customer_id, client_idempotency_key).
  - Idempotent: wraps table existence check; safe to re-run.
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0039_fix_deposit_idempotency_scope"
down_revision = "0038_wallet_deposits"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    is_postgres = conn.dialect.name == "postgresql"
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "wallet_deposits" not in existing_tables:
        # Table hasn't been created yet (fresh install will get the correct constraint
        # from 0038 which is already being applied — nothing to do here).
        return

    if is_postgres:
        # PostgreSQL: drop old constraint by name, create composite unique constraint.
        op.execute("ALTER TABLE wallet_deposits DROP CONSTRAINT IF EXISTS uq_deposit_idempotency;")
        op.execute(
            "ALTER TABLE wallet_deposits ADD CONSTRAINT uq_deposit_idempotency "
            "UNIQUE (customer_id, client_idempotency_key);"
        )
    else:
        # SQLite: drop the old index, create a new composite unique index.
        # SQLite does not support ALTER TABLE DROP CONSTRAINT — we drop by index name.
        op.execute("DROP INDEX IF EXISTS uq_deposit_idempotency;")
        op.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_deposit_idempotency "
            "ON wallet_deposits (customer_id, client_idempotency_key);"
        )


def downgrade() -> None:
    conn = op.get_bind()
    is_postgres = conn.dialect.name == "postgresql"
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "wallet_deposits" not in existing_tables:
        return

    if is_postgres:
        op.execute("ALTER TABLE wallet_deposits DROP CONSTRAINT IF EXISTS uq_deposit_idempotency;")
        op.execute(
            "ALTER TABLE wallet_deposits ADD CONSTRAINT uq_deposit_idempotency "
            "UNIQUE (client_idempotency_key);"
        )
    else:
        op.execute("DROP INDEX IF EXISTS uq_deposit_idempotency;")
        op.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_deposit_idempotency "
            "ON wallet_deposits (client_idempotency_key);"
        )
