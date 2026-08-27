"""Product custom name override column

Revision ID: 0014_product_custom_name
Revises: 0013_promotions_settings

Adds nullable `custom_name` column to the `products` table:

    custom_name — optional admin-defined presentation override for the product name.
                  NULL or whitespace-only → product presentation uses canonical `name` (supplier title).
                  Non-NULL string         → product presentation uses `custom_name`.

Design invariants:
  - Setting a custom_name NEVER overwrites canonical supplier `name`.
  - Clearing / resetting a custom_name (SET NULL) immediately reverts display_name to canonical `name`.
  - Catalog sync updates `name` from supplier while leaving existing `custom_name` intact.
  - Historical Order snapshots are NOT mutated by any product rename.
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0014_product_custom_name"
down_revision = "0013_promotions_settings"
branch_labels = None
depends_on = None

_TABLE = "products"
_COL_NAME = "custom_name"


def _existing_columns(conn) -> set[str]:
    """Return the set of column names already on the products table."""
    inspector = sa.inspect(conn)
    return {c["name"] for c in inspector.get_columns(_TABLE)}


def upgrade() -> None:
    conn = op.get_bind()
    existing = _existing_columns(conn)
    if _COL_NAME not in existing:
        op.add_column(_TABLE, sa.Column(_COL_NAME, sa.String(255), nullable=True))


def downgrade() -> None:
    conn = op.get_bind()
    existing = _existing_columns(conn)
    if _COL_NAME in existing:
        op.drop_column(_TABLE, _COL_NAME)
