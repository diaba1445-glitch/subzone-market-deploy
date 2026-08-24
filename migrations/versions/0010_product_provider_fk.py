"""Phase 2.0B -- Add provider_id to products table

Revision ID: 0010_product_provider_fk
Revises: 0009_supplier_providers

Changes to the products table:

1. Adds provider_id column (INTEGER NOT NULL DEFAULT 1, FK -> supplier_providers.id).
2. Backfills all existing products to provider_id=1 (InsightX).
3. Drops the old UNIQUE(supplier_product_id) constraint (global, cross-provider).
4. Adds the new UNIQUE(provider_id, supplier_product_id) constraint.
5. Recreates both supporting indexes.

Database strategy
-----------------
PostgreSQL:
  Uses ALTER TABLE ADD COLUMN / DROP CONSTRAINT / ADD CONSTRAINT.
  PostgreSQL enforces FK constraints and blocks DROP TABLE when dependent
  FK constraints exist on other tables (pricing_rules, checkout_sessions,
  orders). The RENAME TABLE workaround used for SQLite is NOT safe here.
  ALTER TABLE operates in-place, leaving all dependent constraints intact.

SQLite:
  SQLite does not support ALTER TABLE DROP CONSTRAINT or ADD CONSTRAINT.
  Uses CREATE TABLE / INSERT / DROP / RENAME.
  SQLite does not enforce FK constraints by default so DROP TABLE succeeds.

Safety:
  - Migration 0009 must have created and seeded supplier_providers.
  - Existing products are preserved; only provider_id is added (=1).
  - The idempotency guard (provider_id already exists -> return) prevents
    double-application on both engines.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0010_product_provider_fk"
down_revision = "0009_supplier_providers"
branch_labels = None
depends_on = None

_TABLE = "products"


def _is_postgresql(conn) -> bool:
    return conn.dialect.name == "postgresql"


# ---------------------------------------------------------------------------
# Upgrade
# ---------------------------------------------------------------------------

def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_cols = {col["name"] for col in inspector.get_columns(_TABLE)}
    if "provider_id" in existing_cols:
        return  # idempotency guard
    if _is_postgresql(conn):
        _upgrade_postgresql(inspector)
    else:
        _upgrade_sqlite(conn)


def _upgrade_postgresql(inspector) -> None:
    """ALTER TABLE approach: safe on PostgreSQL with FK-dependent child tables."""
    # 1. Add provider_id; server_default=1 backfills all existing rows.
    op.add_column(
        _TABLE,
        sa.Column("provider_id", sa.Integer(), nullable=False, server_default="1"),
    )

    # 2. Drop old UNIQUE(supplier_product_id).
    #    Original model used unique=True without a name; PostgreSQL auto-named
    #    it products_supplier_product_id_key. Resolve dynamically for safety.
    old_uq = _find_unique_constraint(inspector, _TABLE, {"supplier_product_id"})
    if old_uq:
        op.drop_constraint(old_uq, _TABLE, type_="unique")

    # 3. FK to supplier_providers.
    op.create_foreign_key(
        "fk_products_provider_id", _TABLE, "supplier_providers",
        ["provider_id"], ["id"],
    )

    # 4. New composite UNIQUE(provider_id, supplier_product_id).
    op.create_unique_constraint(
        "uq_products_provider_supplier", _TABLE,
        ["provider_id", "supplier_product_id"],
    )

    # 5. Indexes survive ALTER TABLE; create only if missing.
    existing_idx = {idx["name"] for idx in inspector.get_indexes(_TABLE)}
    if "ix_products_active_category" not in existing_idx:
        op.create_index("ix_products_active_category", _TABLE, ["is_active", "category_id"])
    if "ix_products_display_order" not in existing_idx:
        op.create_index("ix_products_display_order", _TABLE, ["display_order", "id"])


def _upgrade_sqlite(conn) -> None:
    """CREATE TABLE / INSERT / DROP / RENAME for SQLite."""
    conn.execute(sa.text(
        "CREATE TABLE products_new ("
        "    id INTEGER NOT NULL,"
        "    provider_id INTEGER NOT NULL DEFAULT 1,"
        "    supplier_product_id VARCHAR(255) NOT NULL,"
        "    name VARCHAR(255) NOT NULL,"
        "    description TEXT,"
        "    category_id INTEGER,"
        "    supplier_cost NUMERIC(12, 2) NOT NULL,"
        "    customer_price NUMERIC(12, 2) NOT NULL,"
        "    currency VARCHAR(3) NOT NULL,"
        "    availability BOOLEAN NOT NULL,"
        "    duration VARCHAR(120),"
        "    delivery_type VARCHAR(120),"
        "    product_metadata JSON NOT NULL,"
        "    is_active BOOLEAN NOT NULL,"
        "    last_synced_at TIMESTAMP WITH TIME ZONE,"
        "    created_at TIMESTAMP WITH TIME ZONE NOT NULL,"
        "    updated_at TIMESTAMP WITH TIME ZONE NOT NULL,"
        "    suggested_price NUMERIC(12, 2),"
        "    customer_price_override_egp NUMERIC(12, 2),"
        "    store_visible BOOLEAN NOT NULL DEFAULT true,"
        "    display_order INTEGER NOT NULL DEFAULT 0,"
        "    PRIMARY KEY (id),"
        "    UNIQUE (provider_id, supplier_product_id),"
        "    FOREIGN KEY (provider_id) REFERENCES supplier_providers (id),"
        "    FOREIGN KEY (category_id) REFERENCES categories (id) ON DELETE SET NULL"
        ")"
    ))
    conn.execute(sa.text(
        "INSERT INTO products_new ("
        "    id, provider_id, supplier_product_id, name, description,"
        "    category_id, supplier_cost, customer_price, currency,"
        "    availability, duration, delivery_type, product_metadata,"
        "    is_active, last_synced_at, created_at, updated_at,"
        "    suggested_price, customer_price_override_egp, store_visible, display_order"
        ") SELECT"
        "    id, 1 AS provider_id, supplier_product_id, name, description,"
        "    category_id, supplier_cost, customer_price, currency,"
        "    availability, duration, delivery_type, product_metadata,"
        "    is_active, last_synced_at, created_at, updated_at,"
        "    suggested_price, customer_price_override_egp, store_visible, display_order"
        " FROM products"
    ))
    conn.execute(sa.text("DROP TABLE products"))
    conn.execute(sa.text("ALTER TABLE products_new RENAME TO products"))
    op.create_index("ix_products_active_category", "products", ["is_active", "category_id"])
    op.create_index("ix_products_display_order", "products", ["display_order", "id"])


# ---------------------------------------------------------------------------
# Downgrade
# ---------------------------------------------------------------------------

def downgrade() -> None:
    """Reverses the migration by restoring UNIQUE(supplier_product_id).

    NOTE: will fail if two providers share the same supplier_product_id.
    Do not downgrade with live Provider B data.
    """
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_cols = {col["name"] for col in inspector.get_columns(_TABLE)}
    if "provider_id" not in existing_cols:
        return  # already at previous revision
    if _is_postgresql(conn):
        _downgrade_postgresql(inspector)
    else:
        _downgrade_sqlite(conn)


def _downgrade_postgresql(inspector) -> None:
    new_uq = _find_unique_constraint(inspector, _TABLE, {"provider_id", "supplier_product_id"})
    if new_uq:
        op.drop_constraint(new_uq, _TABLE, type_="unique")
    fk = _find_fk_constraint(inspector, _TABLE, "supplier_providers")
    if fk:
        op.drop_constraint(fk, _TABLE, type_="foreignkey")
    op.create_unique_constraint(
        "products_supplier_product_id_key", _TABLE, ["supplier_product_id"]
    )
    op.drop_column(_TABLE, "provider_id")


def _downgrade_sqlite(conn) -> None:
    conn.execute(sa.text(
        "CREATE TABLE products_old ("
        "    id INTEGER NOT NULL,"
        "    supplier_product_id VARCHAR(255) NOT NULL,"
        "    name VARCHAR(255) NOT NULL,"
        "    description TEXT,"
        "    category_id INTEGER,"
        "    supplier_cost NUMERIC(12, 2) NOT NULL,"
        "    customer_price NUMERIC(12, 2) NOT NULL,"
        "    currency VARCHAR(3) NOT NULL,"
        "    availability BOOLEAN NOT NULL,"
        "    duration VARCHAR(120),"
        "    delivery_type VARCHAR(120),"
        "    product_metadata JSON NOT NULL,"
        "    is_active BOOLEAN NOT NULL,"
        "    last_synced_at TIMESTAMP WITH TIME ZONE,"
        "    created_at TIMESTAMP WITH TIME ZONE NOT NULL,"
        "    updated_at TIMESTAMP WITH TIME ZONE NOT NULL,"
        "    suggested_price NUMERIC(12, 2),"
        "    customer_price_override_egp NUMERIC(12, 2),"
        "    store_visible BOOLEAN NOT NULL DEFAULT true,"
        "    display_order INTEGER NOT NULL DEFAULT 0,"
        "    PRIMARY KEY (id),"
        "    UNIQUE (supplier_product_id),"
        "    FOREIGN KEY (category_id) REFERENCES categories (id) ON DELETE SET NULL"
        ")"
    ))
    # Only InsightX products; other providers are dropped on downgrade.
    conn.execute(sa.text(
        "INSERT INTO products_old ("
        "    id, supplier_product_id, name, description,"
        "    category_id, supplier_cost, customer_price, currency,"
        "    availability, duration, delivery_type, product_metadata,"
        "    is_active, last_synced_at, created_at, updated_at,"
        "    suggested_price, customer_price_override_egp, store_visible, display_order"
        ") SELECT"
        "    id, supplier_product_id, name, description,"
        "    category_id, supplier_cost, customer_price, currency,"
        "    availability, duration, delivery_type, product_metadata,"
        "    is_active, last_synced_at, created_at, updated_at,"
        "    suggested_price, customer_price_override_egp, store_visible, display_order"
        " FROM products WHERE provider_id = 1"
    ))
    conn.execute(sa.text("DROP TABLE products"))
    conn.execute(sa.text("ALTER TABLE products_old RENAME TO products"))
    op.create_index("ix_products_active_category", "products", ["is_active", "category_id"])
    op.create_index("ix_products_display_order", "products", ["display_order", "id"])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _find_unique_constraint(inspector, table: str, columns: set) -> str | None:
    """Return the name of the unique constraint whose column set matches exactly."""
    for uq in inspector.get_unique_constraints(table):
        if set(uq["column_names"]) == columns:
            return uq["name"]
    return None


def _find_fk_constraint(inspector, table: str, referred_table: str) -> str | None:
    """Return the FK constraint name that references referred_table."""
    for fk in inspector.get_foreign_keys(table):
        if fk.get("referred_table") == referred_table:
            return fk.get("name")
    return None
