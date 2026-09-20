"""Phase 4 — Binance Balance Snapshots.

Revision ID: 0044_binance_balance_snapshots
Revises: 0043_financial_reservations
Create Date: 2026-09-20

Changes in this migration
--------------------------
1. ``binance_balance_snapshots`` — CREATE TABLE
       Persistent audit record of every Binance Pay balance API call.
       Fields: id, wallet_type, currency, balance_usdt (nullable),
               verified_at (nullable), is_trusted, error_code (nullable),
               error_message (nullable), created_at.

       balance_usdt is NULL on API failure.
       error_message is SANITIZED — never contains credentials or signatures.

Index: ``ix_binance_snapshots_created_at`` on (created_at DESC)
       for efficient lookups of the most-recent snapshot.

Migration safety
----------------
- Idempotent: table creation is guarded by _table_exists() check.
- No existing tables or columns are modified.
- No existing data is touched.
- Reversible: downgrade drops the table and index.
- Compatible with SQLite (CI) and PostgreSQL (production).

Rollback risk: LOW.
- All new tables, no data migration.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0044_binance_balance_snapshots"
down_revision = "0043_financial_reservations"
branch_labels = None
depends_on = None

_TABLE = "binance_balance_snapshots"


def _table_exists(conn, table: str) -> bool:
    inspector = sa.inspect(conn)
    return table in inspector.get_table_names()


def upgrade() -> None:
    conn = op.get_bind()

    if _table_exists(conn, _TABLE):
        return  # Idempotent — already applied

    op.create_table(
        _TABLE,
        # Primary key — BIGINT on PostgreSQL, INTEGER on SQLite
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer, "sqlite"),
            primary_key=True,
            autoincrement=True,
        ),
        # Wallet type queried (e.g. "FUNDING_WALLET")
        sa.Column(
            "wallet_type",
            sa.String(30),
            nullable=False,
            server_default="FUNDING_WALLET",
        ),
        # Currency queried and validated (e.g. "USDT")
        sa.Column(
            "currency",
            sa.String(10),
            nullable=False,
            server_default="USDT",
        ),
        # Verified balance. NUMERIC(18,8) for USDT precision. NULL on failure.
        sa.Column("balance_usdt", sa.Numeric(18, 8), nullable=True),
        # Timestamp of the successful API verification. NULL on failure.
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        # True = Binance API succeeded and balance is verified.
        # False = any API error occurred.
        sa.Column(
            "is_trusted",
            sa.Boolean,
            nullable=False,
            server_default=sa.false(),
        ),
        # Sanitized error code on failure (e.g. "400002", "429", "TIMEOUT").
        # NULL on success.
        sa.Column("error_code", sa.String(50), nullable=True),
        # Sanitized human-readable error message. No credentials or signatures.
        # NULL on success.
        sa.Column("error_message", sa.String(500), nullable=True),
        # Record creation timestamp
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )

    # Index for efficient most-recent-snapshot lookups
    op.create_index(
        "ix_binance_snapshots_created_at",
        _TABLE,
        ["created_at"],
    )


def downgrade() -> None:
    conn = op.get_bind()

    if not _table_exists(conn, _TABLE):
        return  # Idempotent

    op.drop_index("ix_binance_snapshots_created_at", table_name=_TABLE)
    op.drop_table(_TABLE)
