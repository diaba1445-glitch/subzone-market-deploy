"""Phase 4 — team_invite input collection columns

Revision ID: 0012_team_invite_inputs
Revises: 0011_supplier_order_provider

Adds four columns to support team_invite product checkout and input correction:

checkout_sessions:
  collected_inputs     JSON NOT NULL DEFAULT '{}'
  pending_input_field  VARCHAR(60) NULL

orders:
  collected_inputs           JSON NOT NULL DEFAULT '{}'
  awaiting_input_correction  BOOLEAN NOT NULL DEFAULT false

Security note:
  collected_inputs may hold customer email / username.
  NEVER log or expose these values in application code.

Migration is safe because:
  - All new columns have safe defaults for existing rows.
  - No destructive changes.
  - SQLite supports ADD COLUMN for columns with defaults.
  - Reversible: downgrade drops the four columns via batch_alter_table.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0012_team_invite_inputs"
down_revision = "0011_supplier_order_provider"
branch_labels = None
depends_on = None

_CHECKOUT_SESSIONS = "checkout_sessions"
_ORDERS = "orders"

_NEW_CHECKOUT_COLS = [
    ("collected_inputs", sa.JSON(), False, sa.text("'{}'")  ),
    ("pending_input_field", sa.String(60), True, None),
]

_NEW_ORDER_COLS = [
    ("collected_inputs", sa.JSON(), False, sa.text("'{}'")  ),
    ("awaiting_input_correction", sa.Boolean(), False, sa.text("false")),
]


def _add_columns(table: str, col_specs: list) -> None:
    """Add columns that do not already exist (idempotent)."""
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing = {c["name"] for c in inspector.get_columns(table)}
    for col_name, col_type, nullable, server_default in col_specs:
        if col_name in existing:
            continue
        kwargs: dict = {"nullable": nullable}
        if server_default is not None:
            kwargs["server_default"] = server_default
        op.add_column(table, sa.Column(col_name, col_type, **kwargs))


def upgrade() -> None:
    _add_columns(_CHECKOUT_SESSIONS, _NEW_CHECKOUT_COLS)
    _add_columns(_ORDERS, _NEW_ORDER_COLS)


def downgrade() -> None:
    checkout_drop = [name for name, *_ in _NEW_CHECKOUT_COLS]
    order_drop = [name for name, *_ in _NEW_ORDER_COLS]

    conn = op.get_bind()
    inspector = sa.inspect(conn)

    existing_checkout = {c["name"] for c in inspector.get_columns(_CHECKOUT_SESSIONS)}
    cols_to_drop_checkout = [c for c in checkout_drop if c in existing_checkout]
    if cols_to_drop_checkout:
        with op.batch_alter_table(_CHECKOUT_SESSIONS) as batch_op:
            for col in cols_to_drop_checkout:
                batch_op.drop_column(col)

    existing_orders = {c["name"] for c in inspector.get_columns(_ORDERS)}
    cols_to_drop_orders = [c for c in order_drop if c in existing_orders]
    if cols_to_drop_orders:
        with op.batch_alter_table(_ORDERS) as batch_op:
            for col in cols_to_drop_orders:
                batch_op.drop_column(col)
