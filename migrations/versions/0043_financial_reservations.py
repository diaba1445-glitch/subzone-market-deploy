"""Phase 2 -- Financial Reservation Ledger.

Revision ID: 0043_financial_reservations
Revises: 0042_provider_funding_arch
Create Date: 2026-09-20

Changes in this migration
--------------------------
1. ``jit_funding_lock`` -- CREATE TABLE (singleton id=1)
       Serialization lock row for atomic reservation decisions.
       SELECT FOR UPDATE on id=1 serializes all concurrent reservation
       creation transactions, preventing over-commitment of the pool.
       The singleton row is inserted by this migration.

2. ``financial_reservations`` -- CREATE TABLE
       Persistent ledger of JIT financial reservations.
       Fields: id, idempotency_key (UNIQUE), order_id, provider_id,
               product_id, amount_usdt NUMERIC(18,8), currency, funding_mode,
               status, expires_at, created_at, confirmed_at, released_at,
               release_reason.
       Indexes: (status, expires_at) for accounting, order_id, provider_id.

Migration safety
----------------
- Idempotent: table creation is guarded by _table_exists() checks.
- The jit_funding_lock singleton row is inserted only if absent.
- Compatible with both SQLite (CI) and PostgreSQL (production).
- Reversible: downgrade drops both tables.
- No existing tables or columns are modified.
- No existing data is touched.

Rollback risk: LOW.
- All new tables, no data migration.
- Downgrade removes only the new tables.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0043_financial_reservations"
down_revision = "0042_provider_funding_arch"
branch_labels = None
depends_on = None

_LOCK_TABLE = "jit_funding_lock"
_RESERVATIONS_TABLE = "financial_reservations"


def _table_exists(conn, table: str) -> bool:
    inspector = sa.inspect(conn)
    return table in inspector.get_table_names()


def upgrade() -> None:
    conn = op.get_bind()

    # ---- 1. jit_funding_lock (singleton serialization row) -----------------
    if not _table_exists(conn, _LOCK_TABLE):
        op.create_table(
            _LOCK_TABLE,
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column(
                "reservation_count",
                sa.Integer,
                nullable=False,
                server_default="0",
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
        )
        # Insert the singleton row so SELECT FOR UPDATE can find it immediately.
        conn.execute(
            sa.text(
                "INSERT INTO jit_funding_lock (id, reservation_count) "
                "VALUES (1, 0) ON CONFLICT (id) DO NOTHING"
            )
        )

    # ---- 2. financial_reservations -----------------------------------------
    if not _table_exists(conn, _RESERVATIONS_TABLE):
        op.create_table(
            _RESERVATIONS_TABLE,
            # Primary key -- BIGINT on PostgreSQL, INTEGER on SQLite
            sa.Column(
                "id",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                primary_key=True,
                autoincrement=True,
            ),
            # Idempotency -- UNIQUE at DB level
            sa.Column("idempotency_key", sa.String(255), nullable=False, unique=True),
            # Association
            sa.Column("order_id", sa.String(40), nullable=False),
            sa.Column(
                "provider_id",
                sa.Integer,
                sa.ForeignKey("supplier_providers.id", ondelete="RESTRICT"),
                nullable=False,
            ),
            sa.Column(
                "product_id",
                sa.Integer,
                sa.ForeignKey("products.id", ondelete="RESTRICT"),
                nullable=False,
            ),
            # Financial -- NUMERIC(18,8) for USDT precision
            sa.Column("amount_usdt", sa.Numeric(18, 8), nullable=False),
            sa.Column(
                "currency",
                sa.String(10),
                nullable=False,
                server_default="USDT",
            ),
            sa.Column(
                "funding_mode",
                sa.String(30),
                nullable=False,
                server_default="BINANCE_JIT",
            ),
            # Status
            sa.Column(
                "status",
                sa.String(30),
                nullable=False,
                server_default="PENDING",
            ),
            # TTL
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            # Timestamps
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("release_reason", sa.String(500), nullable=True),
        )

        # Indexes for accounting query performance
        op.create_index(
            "ix_fin_reservations_status_expires",
            _RESERVATIONS_TABLE,
            ["status", "expires_at"],
        )
        op.create_index(
            "ix_fin_reservations_order_id",
            _RESERVATIONS_TABLE,
            ["order_id"],
        )
        op.create_index(
            "ix_fin_reservations_provider_id",
            _RESERVATIONS_TABLE,
            ["provider_id"],
        )


def downgrade() -> None:
    conn = op.get_bind()

    if _table_exists(conn, _RESERVATIONS_TABLE):
        op.drop_index("ix_fin_reservations_provider_id", table_name=_RESERVATIONS_TABLE)
        op.drop_index("ix_fin_reservations_order_id", table_name=_RESERVATIONS_TABLE)
        op.drop_index("ix_fin_reservations_status_expires", table_name=_RESERVATIONS_TABLE)
        op.drop_table(_RESERVATIONS_TABLE)

    if _table_exists(conn, _LOCK_TABLE):
        op.drop_table(_LOCK_TABLE)
