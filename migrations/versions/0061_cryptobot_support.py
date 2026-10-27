"""CryptoBot support: USD/EGP exchange rate settings, product manual USDT prices, and crypto payment snapshots.

Revision ID: 0061_cryptobot_support
Revises: 0060_referral_competition
Create Date: 2026-10-14

Changes:
    - pricing_settings:
        - manual_usd_to_egp_rate: NUMERIC(12, 2) NULL (admin pinned rate)
        - live_usd_to_egp_rate: NUMERIC(12, 2) NULL (external provider rate)
        - rate_mode: VARCHAR(20) NOT NULL DEFAULT 'MANUAL'
        - admin_spread_egp: NUMERIC(12, 2) NOT NULL DEFAULT 0.00
        - live_rate_updated_at: TIMESTAMP WITH TIME ZONE NULL
        - live_rate_source: VARCHAR(50) NULL
    - products:
        - manual_usdt_price: NUMERIC(12, 2) NULL (product-level USDT override)
    - payments:
        - wallet_number_last4: altered to nullable=True
        - crypto_amount: NUMERIC(12, 2) NULL (USDT charged)
        - crypto_currency: VARCHAR(10) NULL ('USDT')
        - exchange_rate_snapshot: NUMERIC(12, 2) NULL
        - rate_source: VARCHAR(32) NULL
        - amount & currency preserved as authoritative EGP values
    - wallet_deposits:
        - wallet_number_last4: altered to nullable=True
        - deposit_amount_crypto: NUMERIC(12, 2) NULL
        - crypto_asset: VARCHAR(10) NULL DEFAULT 'USDT'
        - exchange_rate_snapshot: NUMERIC(12, 2) NULL
        - rate_source: VARCHAR(32) NULL
        - amount & currency preserved as authoritative EGP values
        - chk_deposit_wallet_method check constraint updated to allow 'cryptobot'
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0061_cryptobot_support"
down_revision = "0060_referral_competition"
branch_labels = None
depends_on = None


def _add_missing(batch_op, table: str, *columns: sa.Column) -> None:
    # 0001 builds tables from the *current* models, so a fresh database already has these columns.
    existing = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}
    for col in columns:
        if col.name not in existing:
            batch_op.add_column(col)


def upgrade() -> None:
    # 1. pricing_settings
    with op.batch_alter_table("pricing_settings") as batch_op:
        _add_missing(
            batch_op,
            "pricing_settings",
            sa.Column("manual_usd_to_egp_rate", sa.Numeric(12, 2), nullable=True),
            sa.Column("live_usd_to_egp_rate", sa.Numeric(12, 2), nullable=True),
            sa.Column("rate_mode", sa.String(20), nullable=False, server_default="MANUAL"),
            sa.Column("admin_spread_egp", sa.Numeric(12, 2), nullable=False, server_default="0.00"),
            sa.Column("live_rate_updated_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("live_rate_source", sa.String(50), nullable=True),
        )

    # 2. products
    with op.batch_alter_table("products") as batch_op:
        _add_missing(
            batch_op,
            "products",
            sa.Column("manual_usdt_price", sa.Numeric(12, 2), nullable=True),
        )

    # 3. payments
    with op.batch_alter_table("payments") as batch_op:
        batch_op.alter_column("wallet_number_last4", type_=sa.String(4), nullable=True)
        _add_missing(
            batch_op,
            "payments",
            sa.Column("crypto_amount", sa.Numeric(12, 2), nullable=True),
            sa.Column("crypto_currency", sa.String(10), nullable=True),
            sa.Column("exchange_rate_snapshot", sa.Numeric(12, 2), nullable=True),
            sa.Column("rate_source", sa.String(32), nullable=True),
        )

    # 4. wallet_deposits
    with op.batch_alter_table("wallet_deposits") as batch_op:
        batch_op.alter_column("wallet_number_last4", type_=sa.String(4), nullable=True)
        _add_missing(
            batch_op,
            "wallet_deposits",
            sa.Column("deposit_amount_crypto", sa.Numeric(12, 2), nullable=True),
            sa.Column("crypto_asset", sa.String(10), nullable=True, server_default="USDT"),
            sa.Column("exchange_rate_snapshot", sa.Numeric(12, 2), nullable=True),
            sa.Column("rate_source", sa.String(32), nullable=True),
        )
        batch_op.drop_constraint("chk_deposit_wallet_method", type_="check")
        batch_op.create_check_constraint(
            "chk_deposit_wallet_method",
            "wallet_method IN ('vf_cash', 'or_cash', 'et_cash', 'cryptobot')",
        )


def downgrade() -> None:
    conn = op.get_bind()

    # Guarded downgrade check: verify no NULL wallet_number_last4 records exist in payments or wallet_deposits
    null_payments = conn.execute(sa.text("SELECT COUNT(*) FROM payments WHERE wallet_number_last4 IS NULL")).scalar() or 0
    null_deposits = conn.execute(sa.text("SELECT COUNT(*) FROM wallet_deposits WHERE wallet_number_last4 IS NULL")).scalar() or 0
    if null_payments > 0 or null_deposits > 0:
        raise RuntimeError(
            f"Cannot downgrade: found {null_payments} payment(s) and {null_deposits} wallet deposit(s) "
            "with NULL wallet_number_last4. Reverting to NOT NULL would violate data integrity. "
            "Archive or resolve these records before downgrading, or follow the Forward-Fix policy."
        )

    # Revert wallet_deposits
    with op.batch_alter_table("wallet_deposits") as batch_op:
        batch_op.drop_constraint("chk_deposit_wallet_method", type_="check")
        batch_op.create_check_constraint(
            "chk_deposit_wallet_method",
            "wallet_method IN ('vf_cash', 'or_cash', 'et_cash')",
        )
        batch_op.drop_column("rate_source")
        batch_op.drop_column("exchange_rate_snapshot")
        batch_op.drop_column("crypto_asset")
        batch_op.drop_column("deposit_amount_crypto")
        batch_op.alter_column("wallet_number_last4", type_=sa.String(4), nullable=False)

    # Revert payments
    with op.batch_alter_table("payments") as batch_op:
        batch_op.drop_column("rate_source")
        batch_op.drop_column("exchange_rate_snapshot")
        batch_op.drop_column("crypto_currency")
        batch_op.drop_column("crypto_amount")
        batch_op.alter_column("wallet_number_last4", type_=sa.String(4), nullable=False)

    # Revert products
    with op.batch_alter_table("products") as batch_op:
        batch_op.drop_column("manual_usdt_price")

    # Revert pricing_settings
    with op.batch_alter_table("pricing_settings") as batch_op:
        batch_op.drop_column("live_rate_source")
        batch_op.drop_column("live_rate_updated_at")
        batch_op.drop_column("admin_spread_egp")
        batch_op.drop_column("rate_mode")
        batch_op.drop_column("live_usd_to_egp_rate")
        batch_op.drop_column("manual_usd_to_egp_rate")
