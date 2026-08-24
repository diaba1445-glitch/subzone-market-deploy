"""Phase 2.0B — Add provider_id to products table

Revision ID: 0010_product_provider_fk
Revises: 0009_supplier_providers

Changes to the ``products`` table:

1. Adds ``provider_id`` column (INTEGER NOT NULL DEFAULT 1, FK → supplier_providers.id).
2. Backfills all existing products to provider_id=1 (InsightX).
3. Drops the old UNIQUE(supplier_product_id) constraint (global, cross-provider).
4. Adds the new UNIQUE(provider_id, supplier_product_id) constraint.
5. Recreates both supporting indexes.

SQLite constraint:
    SQLite does not support ALTER TABLE DROP CONSTRAINT or ALTER TABLE ADD
    CONSTRAINT UNIQUE. We use an explicit CREATE TABLE / INSERT / DROP /
    RENAME approach which is the authoritative SQLite migration strategy.
    The new table schema is written out in full to ensure correctness.

Safety:
    - Migration 0009 must have already created and seeded supplier_providers.
    - Existing 25 products are preserved; only provider_id is added (=1).
    - The old UNIQUE(supplier_product_id) is replaced; two providers can now
      have products with the same external ID as independent catalog entries.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0010_product_provider_fk"
down_revision = "0009_supplier_providers"
branch_labels = None
depends_on = None

_TABLE = "products"
_TABLE_NEW = "products_new"


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)

    # Guard: if provider_id already exists, this migration was already applied.
    existing_cols = {col["name"] for col in inspector.get_columns(_TABLE)}
    if "provider_id" in existing_cols:
        return

    # ----------------------------------------------------------------
    # Step 1: Create the new products table with the correct schema.
    # ----------------------------------------------------------------
    # We write the CREATE TABLE in full so we can:
    #   - Add provider_id NOT NULL DEFAULT 1
    #   - Replace UNIQUE(supplier_product_id) with UNIQUE(provider_id, supplier_product_id)
    #   - Preserve all other columns and FKs exactly.
    conn.execute(sa.text("""
        CREATE TABLE products_new (
            id INTEGER NOT NULL,
            provider_id INTEGER NOT NULL DEFAULT 1,
            supplier_product_id VARCHAR(255) NOT NULL,
            name VARCHAR(255) NOT NULL,
            description TEXT,
            category_id INTEGER,
            supplier_cost NUMERIC(12, 2) NOT NULL,
            customer_price NUMERIC(12, 2) NOT NULL,
            currency VARCHAR(3) NOT NULL,
            availability BOOLEAN NOT NULL,
            duration VARCHAR(120),
            delivery_type VARCHAR(120),
            product_metadata JSON NOT NULL,
            is_active BOOLEAN NOT NULL,
            last_synced_at TIMESTAMP WITH TIME ZONE,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
            suggested_price NUMERIC(12, 2),
            customer_price_override_egp NUMERIC(12, 2),
            store_visible BOOLEAN NOT NULL DEFAULT true,
            display_order INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (id),
            UNIQUE (provider_id, supplier_product_id),
            FOREIGN KEY (provider_id) REFERENCES supplier_providers (id),
            FOREIGN KEY (category_id) REFERENCES categories (id) ON DELETE SET NULL
        )
    """))

    # ----------------------------------------------------------------
    # Step 2: Copy all existing data. Backfill provider_id = 1 (InsightX).
    # ----------------------------------------------------------------
    conn.execute(sa.text("""
        INSERT INTO products_new (
            id, provider_id, supplier_product_id, name, description,
            category_id, supplier_cost, customer_price, currency,
            availability, duration, delivery_type, product_metadata,
            is_active, last_synced_at, created_at, updated_at,
            suggested_price, customer_price_override_egp,
            store_visible, display_order
        )
        SELECT
            id,
            1 AS provider_id,
            supplier_product_id,
            name,
            description,
            category_id,
            supplier_cost,
            customer_price,
            currency,
            availability,
            duration,
            delivery_type,
            product_metadata,
            is_active,
            last_synced_at,
            created_at,
            updated_at,
            suggested_price,
            customer_price_override_egp,
            store_visible,
            display_order
        FROM products
    """))

    # ----------------------------------------------------------------
    # Step 3: Drop old table, rename new table into place.
    # ----------------------------------------------------------------
    conn.execute(sa.text("DROP TABLE products"))
    conn.execute(sa.text("ALTER TABLE products_new RENAME TO products"))

    # ----------------------------------------------------------------
    # Step 4: Recreate supporting indexes (lost in the DROP/RENAME).
    # ----------------------------------------------------------------
    op.create_index(
        "ix_products_active_category",
        "products",
        ["is_active", "category_id"],
    )
    op.create_index(
        "ix_products_display_order",
        "products",
        ["display_order", "id"],
    )


def downgrade() -> None:
    """Reverses the migration by restoring UNIQUE(supplier_product_id).

    NOTE: downgrade removes the multi-provider composite UNIQUE and reverts
    to the global single-column UNIQUE. This will fail if two providers share
    the same supplier_product_id at downgrade time. The database is left in the
    pre-migration state otherwise.
    """
    conn = op.get_bind()
    inspector = sa.inspect(conn)

    existing_cols = {col["name"] for col in inspector.get_columns(_TABLE)}
    if "provider_id" not in existing_cols:
        return  # already at previous revision

    # Recreate original products table without provider_id and with global UNIQUE.
    conn.execute(sa.text("""
        CREATE TABLE products_old (
            id INTEGER NOT NULL,
            supplier_product_id VARCHAR(255) NOT NULL,
            name VARCHAR(255) NOT NULL,
            description TEXT,
            category_id INTEGER,
            supplier_cost NUMERIC(12, 2) NOT NULL,
            customer_price NUMERIC(12, 2) NOT NULL,
            currency VARCHAR(3) NOT NULL,
            availability BOOLEAN NOT NULL,
            duration VARCHAR(120),
            delivery_type VARCHAR(120),
            product_metadata JSON NOT NULL,
            is_active BOOLEAN NOT NULL,
            last_synced_at TIMESTAMP WITH TIME ZONE,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
            suggested_price NUMERIC(12, 2),
            customer_price_override_egp NUMERIC(12, 2),
            store_visible BOOLEAN NOT NULL DEFAULT true,
            display_order INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (id),
            UNIQUE (supplier_product_id),
            FOREIGN KEY (category_id) REFERENCES categories (id) ON DELETE SET NULL
        )
    """))

    # Only copy products from the InsightX provider (provider_id=1).
    # Products from other providers are dropped on downgrade — this is
    # expected and documented. Do not downgrade with live Provider B data.
    conn.execute(sa.text("""
        INSERT INTO products_old (
            id, supplier_product_id, name, description,
            category_id, supplier_cost, customer_price, currency,
            availability, duration, delivery_type, product_metadata,
            is_active, last_synced_at, created_at, updated_at,
            suggested_price, customer_price_override_egp,
            store_visible, display_order
        )
        SELECT
            id, supplier_product_id, name, description,
            category_id, supplier_cost, customer_price, currency,
            availability, duration, delivery_type, product_metadata,
            is_active, last_synced_at, created_at, updated_at,
            suggested_price, customer_price_override_egp,
            store_visible, display_order
        FROM products
        WHERE provider_id = 1
    """))

    conn.execute(sa.text("DROP TABLE products"))
    conn.execute(sa.text("ALTER TABLE products_old RENAME TO products"))

    op.create_index("ix_products_active_category", "products", ["is_active", "category_id"])
    op.create_index("ix_products_display_order", "products", ["display_order", "id"])
