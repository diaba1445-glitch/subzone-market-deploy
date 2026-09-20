"""Phase 5.1 — Payout attempt uniqueness index (PostgreSQL defense-in-depth).

Revision ID: 0046_payout_attempt_uniqueness
Revises: 0045_binance_payout_attempts
Create Date: 2026-09-20

Changes in this migration
--------------------------
1. ``binance_payout_attempts`` -- ADD PostgreSQL-only partial unique index:

       uq_payout_attempts_one_active_per_order
       ON binance_payout_attempts (order_id)
       WHERE system_status NOT IN ('SUCCESS', 'FAILED')

   Enforces at DB level: at most one non-terminal payout attempt per order_id.

   Non-terminal statuses covered: PENDING, UNKNOWN, PART_SUCCESS,
     MANUAL_REVIEW_REQUIRED
   Terminal statuses excluded (audit history preserved):
     SUCCESS, FAILED

   Application-level FOR UPDATE locking remains the PRIMARY guard.
   This index is a secondary safety net (IntegrityError if app guard bypassed).

   SQLite compatibility:
     SQLite does not support partial unique indexes.
     Index creation is skipped on SQLite; tests on SQLite do not verify
     the DB constraint (expected, documented).

Migration safety
----------------
- Idempotent: guarded by _index_exists() check.
- No data modifications.
- Reversible: downgrade drops the index (PostgreSQL only).
- Rollback risk: LOW.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision      = "0046_payout_attempt_uniqueness"
down_revision = "0045_binance_payout_attempts"
branch_labels = None
depends_on    = None

_PAYOUT_TABLE = "binance_payout_attempts"
_INDEX_NAME   = "uq_payout_attempts_one_active_per_order"


def _is_postgresql(conn) -> bool:
    return conn.dialect.name == "postgresql"


def _index_exists(conn, index_name: str) -> bool:
    try:
        inspector = sa.inspect(conn)
        indexes = inspector.get_indexes(_PAYOUT_TABLE)
        return any(ix.get("name") == index_name for ix in indexes)
    except Exception:
        return False


def upgrade() -> None:
    conn = op.get_bind()
    if not _is_postgresql(conn):
        return
    if _index_exists(conn, _INDEX_NAME):
        return
    op.execute(
        f"""
        CREATE UNIQUE INDEX {_INDEX_NAME}
        ON {_PAYOUT_TABLE} (order_id)
        WHERE system_status NOT IN ('SUCCESS', 'FAILED')
        """
    )


def downgrade() -> None:
    conn = op.get_bind()
    if not _is_postgresql(conn):
        return
    if not _index_exists(conn, _INDEX_NAME):
        return
    op.drop_index(_INDEX_NAME, table_name=_PAYOUT_TABLE)
