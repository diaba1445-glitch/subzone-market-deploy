"""Phase 1 — Provider Funding Architecture: schema scaffolding.

Revision ID: 0042_provider_funding_arch
Revises: 0041_add_prodseller_provider
Create Date: 2026-09-20

Changes in this migration
--------------------------
1. ``supplier_providers`` — ADD COLUMN ``binance_uid``
       VARCHAR(50) NULL DEFAULT NULL
       Admin-configurable Binance Pay UID per provider.
       InsightX and ProdSeller may receive JIT payouts here.
       Reseller is excluded from BINANCE_JIT (USD, not USDT).

2. ``orders`` — ADD COLUMN ``funding_mode``
       VARCHAR(30) NOT NULL DEFAULT 'PROVIDER_WALLET'
       Captured at order creation from ProviderFundingSettings.
       IMMUTABLE after creation.  All historical orders default to
       PROVIDER_WALLET via server_default.

3. ``orders`` — ADD COLUMN ``funding_status``
       VARCHAR(30) NULL DEFAULT NULL
       Tracks the BINANCE_JIT provider-funding lifecycle (separate from
       order status).  NULL for all PROVIDER_WALLET orders.
       Populated in Phase 6.

4. ``provider_funding_settings`` — CREATE TABLE (singleton id=1)
       Stores the global funding mode and safety reserve.
       Follows the same singleton pattern as ``pricing_settings`` and
       ``promotions_settings``.

Migration safety
----------------
- All ADD COLUMN operations specify safe defaults to avoid lock escalation.
- Compatible with both SQLite (CI) and PostgreSQL (production).
- Idempotent: each column and table creation is guarded by an existence check.
- Reversible: downgrade drops the new table and removes the new columns.
- Historical orders are unaffected: server_default='PROVIDER_WALLET' applies
  to all pre-existing rows without a table scan.
- No data is moved or recomputed.

Rollback risk: LOW.
- All new columns are nullable or have safe server_defaults.
- No existing columns are altered.
- No data is deleted on upgrade.
- Downgrade removes only the new columns and the new table.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0042_provider_funding_arch"
down_revision = "0041_add_prodseller_provider"
branch_labels = None
depends_on = None

_SETTINGS_TABLE = "provider_funding_settings"
_PROVIDERS_TABLE = "supplier_providers"
_ORDERS_TABLE = "orders"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _column_exists(conn, table: str, column: str) -> bool:
    inspector = sa.inspect(conn)
    cols = {c["name"] for c in inspector.get_columns(table)}
    return column in cols


def _table_exists(conn, table: str) -> bool:
    inspector = sa.inspect(conn)
    return table in inspector.get_table_names()


# ---------------------------------------------------------------------------
# Upgrade
# ---------------------------------------------------------------------------


def upgrade() -> None:
    conn = op.get_bind()

    # ---- 1. supplier_providers.binance_uid --------------------------------
    if not _column_exists(conn, _PROVIDERS_TABLE, "binance_uid"):
        op.add_column(
            _PROVIDERS_TABLE,
            sa.Column("binance_uid", sa.String(50), nullable=True),
        )

    # ---- 2. orders.funding_mode -------------------------------------------
    if not _column_exists(conn, _ORDERS_TABLE, "funding_mode"):
        op.add_column(
            _ORDERS_TABLE,
            sa.Column(
                "funding_mode",
                sa.String(30),
                nullable=False,
                server_default="PROVIDER_WALLET",
            ),
        )

    # ---- 3. orders.funding_status -----------------------------------------
    if not _column_exists(conn, _ORDERS_TABLE, "funding_status"):
        op.add_column(
            _ORDERS_TABLE,
            sa.Column("funding_status", sa.String(30), nullable=True),
        )

    # ---- 4. provider_funding_settings table --------------------------------
    if not _table_exists(conn, _SETTINGS_TABLE):
        op.create_table(
            _SETTINGS_TABLE,
            sa.Column("id", sa.Integer, primary_key=True),
            # Active funding mode: PROVIDER_WALLET | BINANCE_JIT
            sa.Column(
                "funding_mode",
                sa.String(30),
                nullable=False,
                server_default="PROVIDER_WALLET",
            ),
            # Minimum USDT balance to keep in the Binance wallet above reservations.
            # Stored as NUMERIC(18, 8) — 8 decimal places matches USDT precision.
            sa.Column(
                "binance_safety_reserve_usdt",
                sa.Numeric(18, 8),
                nullable=False,
                server_default="10.00000000",
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column(
                "updated_by",
                sa.String(255),
                nullable=False,
                server_default="system",
            ),
        )


# ---------------------------------------------------------------------------
# Downgrade
# ---------------------------------------------------------------------------


def downgrade() -> None:
    conn = op.get_bind()

    # ---- 4. Drop provider_funding_settings ---------------------------------
    if _table_exists(conn, _SETTINGS_TABLE):
        op.drop_table(_SETTINGS_TABLE)

    # ---- 3. Drop orders.funding_status ------------------------------------
    if _column_exists(conn, _ORDERS_TABLE, "funding_status"):
        op.drop_column(_ORDERS_TABLE, "funding_status")

    # ---- 2. Drop orders.funding_mode --------------------------------------
    if _column_exists(conn, _ORDERS_TABLE, "funding_mode"):
        op.drop_column(_ORDERS_TABLE, "funding_mode")

    # ---- 1. Drop supplier_providers.binance_uid ---------------------------
    if _column_exists(conn, _PROVIDERS_TABLE, "binance_uid"):
        op.drop_column(_PROVIDERS_TABLE, "binance_uid")
