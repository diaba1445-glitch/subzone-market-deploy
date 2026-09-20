"""Phase 5 — Binance Payout Attempts.

Revision ID: 0045_binance_payout_attempts
Revises: 0044_binance_balance_snapshots
Create Date: 2026-09-20

Changes in this migration
--------------------------
1. ``financial_reservations`` — ADD COLUMN ``payout_locked`` (BOOLEAN, NOT NULL DEFAULT FALSE)
       Prevents TTL sweep of payout-owned reservations.
       Excluded from expiry sweep when True.
       Included in pool accounting regardless of expires_at when True.

2. ``binance_payout_attempts`` — CREATE TABLE
       Write-ahead financial ledger for Binance JIT payout attempts.
       Fields:
         id, order_id, reservation_id (FK), provider_id (FK),
         recipient_uid, receive_type, transfer_method, currency,
         transfer_amount_usdt, fee_buffer_usdt, reservation_amount_usdt,
         fee_estimate_usdt, actual_fee_usdt (nullable), total_debited_usdt (nullable),
         request_id (UNIQUE), merchant_send_id (UNIQUE),
         batch_name, remark (nullable),
         system_status, binance_batch_status (nullable), binance_item_status (nullable),
         initiated_at, accepted_at, confirmed_at, failed_at,
         last_queried_at, query_attempt_count,
         error_code (nullable), error_message (nullable),
         admin_resolved_by (nullable), admin_resolved_at (nullable),
         admin_resolution_note (nullable),
         created_at, updated_at.

   Indexes:
     ix_payout_attempts_order_id
     ix_payout_attempts_status_created
     ix_payout_attempts_reservation_id
     ix_payout_attempts_provider_id

   Unique constraints:
     uq_payout_attempts_request_id
     uq_payout_attempts_merchant_send_id

Migration safety
----------------
- Idempotent: all operations guarded by _table_exists() / _column_exists() checks.
- No existing tables or columns are modified (beyond adding payout_locked with DEFAULT FALSE).
- payout_locked column is nullable-safe: server_default=FALSE, no migration of existing rows needed.
- Reversible: downgrade drops the new table and the new column.
- Compatible with SQLite (CI) and PostgreSQL (production).

Rollback risk: LOW.
- New table, one new nullable-equivalent column with a safe default.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision      = "0045_binance_payout_attempts"
down_revision = "0044_binance_balance_snapshots"
branch_labels = None
depends_on    = None

_RESERVATION_TABLE = "financial_reservations"
_PAYOUT_TABLE      = "binance_payout_attempts"
_PAYOUT_LOCKED_COL = "payout_locked"


def _table_exists(conn, table: str) -> bool:
    inspector = sa.inspect(conn)
    return table in inspector.get_table_names()


def _column_exists(conn, table: str, column: str) -> bool:
    inspector = sa.inspect(conn)
    if table not in inspector.get_table_names():
        return False
    return any(c["name"] == column for c in inspector.get_columns(table))


def upgrade() -> None:
    conn = op.get_bind()

    # -------------------------------------------------------------------------
    # 1. Add payout_locked to financial_reservations
    # -------------------------------------------------------------------------
    if not _column_exists(conn, _RESERVATION_TABLE, _PAYOUT_LOCKED_COL):
        op.add_column(
            _RESERVATION_TABLE,
            sa.Column(
                _PAYOUT_LOCKED_COL,
                sa.Boolean,
                nullable=False,
                server_default=sa.false(),
            ),
        )

    # -------------------------------------------------------------------------
    # 2. Create binance_payout_attempts
    # -------------------------------------------------------------------------
    if _table_exists(conn, _PAYOUT_TABLE):
        return  # Idempotent — already applied

    op.create_table(
        _PAYOUT_TABLE,

        # Primary key
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer, "sqlite"),
            primary_key=True,
            autoincrement=True,
        ),

        # ---- Association ----
        sa.Column("order_id", sa.String(40), nullable=False),
        sa.Column(
            "reservation_id",
            sa.BigInteger().with_variant(sa.Integer, "sqlite"),
            sa.ForeignKey("financial_reservations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "provider_id",
            sa.Integer,
            sa.ForeignKey("supplier_providers.id", ondelete="RESTRICT"),
            nullable=False,
        ),

        # ---- Immutable payout parameters ----
        sa.Column("recipient_uid",   sa.String(50),  nullable=False),
        sa.Column("receive_type",    sa.String(20),  nullable=False, server_default="BINANCE_ID"),
        sa.Column("transfer_method", sa.String(30),  nullable=False, server_default="FUNDING_WALLET"),
        sa.Column("currency",        sa.String(10),  nullable=False, server_default="USDT"),

        # ---- Financial amounts ----
        sa.Column("transfer_amount_usdt",    sa.Numeric(18, 8), nullable=False),
        sa.Column("fee_buffer_usdt",         sa.Numeric(18, 8), nullable=False, server_default="0"),
        sa.Column("reservation_amount_usdt", sa.Numeric(18, 8), nullable=False),
        sa.Column("fee_estimate_usdt",       sa.Numeric(18, 8), nullable=False, server_default="0"),
        sa.Column("actual_fee_usdt",         sa.Numeric(18, 8), nullable=True),
        sa.Column("total_debited_usdt",      sa.Numeric(18, 8), nullable=True),

        # ---- Binance idempotency keys ----
        # Unique constraints added below
        sa.Column("request_id",       sa.String(32), nullable=False),
        sa.Column("merchant_send_id", sa.String(32), nullable=False),
        sa.Column("batch_name",       sa.String(32), nullable=False),
        sa.Column("remark",           sa.String(128), nullable=True),

        # Unique constraints (inline — compatible with SQLite and PostgreSQL)
        sa.UniqueConstraint("request_id",       name="uq_payout_attempts_request_id"),
        sa.UniqueConstraint("merchant_send_id", name="uq_payout_attempts_merchant_send_id"),

        # ---- State machine ----
        sa.Column("system_status",        sa.String(30), nullable=False, server_default="PENDING"),
        sa.Column("binance_batch_status", sa.String(30), nullable=True),
        sa.Column("binance_item_status",  sa.String(30), nullable=True),

        # ---- Lifecycle timestamps ----
        sa.Column("initiated_at",    sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_at",     sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_at",    sa.DateTime(timezone=True), nullable=True),
        sa.Column("failed_at",       sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_queried_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("query_attempt_count", sa.Integer, nullable=False, server_default="0"),

        # ---- Error diagnostics ----
        sa.Column("error_code",    sa.String(50),  nullable=True),
        sa.Column("error_message", sa.String(500), nullable=True),

        # ---- Admin resolution ----
        sa.Column("admin_resolved_by",    sa.String(255), nullable=True),
        sa.Column("admin_resolved_at",    sa.DateTime(timezone=True), nullable=True),
        sa.Column("admin_resolution_note", sa.String(500), nullable=True),

        # ---- Standard timestamps ----
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )

    # Indexes
    op.create_index(
        "ix_payout_attempts_order_id",
        _PAYOUT_TABLE,
        ["order_id"],
    )
    op.create_index(
        "ix_payout_attempts_status_created",
        _PAYOUT_TABLE,
        ["system_status", "created_at"],
    )
    op.create_index(
        "ix_payout_attempts_reservation_id",
        _PAYOUT_TABLE,
        ["reservation_id"],
    )
    op.create_index(
        "ix_payout_attempts_provider_id",
        _PAYOUT_TABLE,
        ["provider_id"],
    )



def downgrade() -> None:
    conn = op.get_bind()

    # Drop payout attempts table (inline unique constraints are dropped with the table)
    if _table_exists(conn, _PAYOUT_TABLE):
        op.drop_index("ix_payout_attempts_provider_id",    table_name=_PAYOUT_TABLE)
        op.drop_index("ix_payout_attempts_reservation_id", table_name=_PAYOUT_TABLE)
        op.drop_index("ix_payout_attempts_status_created", table_name=_PAYOUT_TABLE)
        op.drop_index("ix_payout_attempts_order_id",       table_name=_PAYOUT_TABLE)
        op.drop_table(_PAYOUT_TABLE)

    # Drop payout_locked column
    if _column_exists(conn, _RESERVATION_TABLE, _PAYOUT_LOCKED_COL):
        op.drop_column(_RESERVATION_TABLE, _PAYOUT_LOCKED_COL)


