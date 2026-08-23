"""Phase 0.7 — Financial snapshot columns on orders

Revision ID: 0002_financial_snapshots
Revises: 0001_initial

Adds 7 first-class financial snapshot columns to the `orders` table.
These columns record the exact values used to price each order at creation time.
They must NEVER be recalculated from current supplier price, exchange rate, or
pricing rules. Historical orders must be read from these columns only.

Columns added:
    supplier_cost_usdt      — original USDT cost from supplier (None for EGP-native products)
    exchange_rate_snapshot  — USDT→EGP rate at order creation time
    supplier_cost_egp       — supplier_cost_usdt × exchange_rate (or original EGP cost)
    gateway_fee_egp         — estimated gateway fee applied at pricing time
    risk_reserve_egp        — risk reserve applied at pricing time
    customer_price_egp      — final per-unit customer price (equals Order.customer_price)
    profit_egp              — net profit per unit at order creation time

All columns are nullable (Decimal/NUMERIC 12,2) to preserve backwards
compatibility with orders created before this migration.
"""

from alembic import op
import sqlalchemy as sa

revision = "0002_financial_snapshots"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def _existing_columns(conn, table: str) -> set[str]:
    """Return the set of existing column names for a table.

    Uses SQLAlchemy's dialect-independent Inspector API so this works on
    both SQLite (local development) and PostgreSQL (production/Railway).
    The original implementation used ``PRAGMA table_info(...)`` which is
    SQLite-only and raises a SyntaxError on PostgreSQL.
    """
    inspector = sa.inspect(conn)
    return {col["name"] for col in inspector.get_columns(table)}


def upgrade() -> None:
    conn = op.get_bind()
    existing = _existing_columns(conn, "orders")
    columns_to_add = [
        ("supplier_cost_usdt",      sa.Numeric(12, 2)),
        ("exchange_rate_snapshot",  sa.Numeric(12, 2)),
        ("supplier_cost_egp",       sa.Numeric(12, 2)),
        ("gateway_fee_egp",         sa.Numeric(12, 2)),
        ("risk_reserve_egp",        sa.Numeric(12, 2)),
        ("customer_price_egp",      sa.Numeric(12, 2)),
        ("profit_egp",              sa.Numeric(12, 2)),
    ]
    # Only add columns that are not already present.
    # When 0001_initial created the schema from the updated models.py,
    # the columns are already present and no ALTER TABLE is needed.
    cols_to_apply = [(name, typ) for name, typ in columns_to_add if name not in existing]
    # Use op.add_column() directly — no batch context needed here.
    # batch_alter_table is a SQLite-specific workaround for table recreation;
    # it is only required when dropping or renaming columns on SQLite, not
    # when adding new ones. op.add_column() works on all dialects.
    for col_name, col_type in cols_to_apply:
        op.add_column("orders", sa.Column(col_name, col_type, nullable=True))



def downgrade() -> None:
    with op.batch_alter_table("orders") as batch_op:
        batch_op.drop_column("profit_egp")
        batch_op.drop_column("customer_price_egp")
        batch_op.drop_column("risk_reserve_egp")
        batch_op.drop_column("gateway_fee_egp")
        batch_op.drop_column("supplier_cost_egp")
        batch_op.drop_column("exchange_rate_snapshot")
        batch_op.drop_column("supplier_cost_usdt")
