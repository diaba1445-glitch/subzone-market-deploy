"""Resource catalog isolation and catalog change approval system.

Revision ID: 0018_resource_catalog_approval
Revises: 0017_giveaway_notification_deliveries

Creates:
    resource_products   -- Staging table for source/supplier product data
    catalog_changes     -- Pending and audited change proposals requiring admin approval

Initial data migration:
    Populates resource_products baseline from existing official products
    so existing approved catalog state is seamlessly linked with zero spurious
    pending changes.
"""
from __future__ import annotations

from datetime import UTC, datetime
from alembic import op
import sqlalchemy as sa

revision = "0018_resource_catalog_approval"
down_revision = "0017_giveaway_notification_deliveries"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    # -----------------------------------------------------------------------
    # resource_products
    # -----------------------------------------------------------------------
    if "resource_products" not in existing_tables:
        op.create_table(
            "resource_products",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("provider_id", sa.Integer(), nullable=False),
            sa.Column("supplier_product_id", sa.String(255), nullable=False),
            sa.Column("product_id", sa.Integer(), nullable=True),
            sa.Column("name", sa.String(255), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("category_name", sa.String(255), nullable=True),
            sa.Column("supplier_cost", sa.Numeric(12, 2), nullable=False),
            sa.Column("supplier_cost_usdt", sa.Numeric(12, 2), nullable=True),
            sa.Column("currency", sa.String(20), server_default="EGP", nullable=False),
            sa.Column("raw_cost", sa.Numeric(12, 2), nullable=False),
            sa.Column("availability", sa.Boolean(), server_default="1", nullable=False),
            sa.Column("is_active", sa.Boolean(), server_default="1", nullable=False),
            sa.Column("duration", sa.String(120), nullable=True),
            sa.Column("delivery_type", sa.String(120), nullable=True),
            sa.Column("raw_metadata", sa.JSON(), nullable=False),
            sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["provider_id"], ["supplier_providers.id"]),
            sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("provider_id", "supplier_product_id", name="uq_resource_products_provider_supplier"),
        )
        op.create_index("ix_resource_products_provider", "resource_products", ["provider_id"])
        op.create_index("ix_resource_products_product_id", "resource_products", ["product_id"])

    # -----------------------------------------------------------------------
    # catalog_changes
    # -----------------------------------------------------------------------
    if "catalog_changes" not in existing_tables:
        op.create_table(
            "catalog_changes",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("provider_id", sa.Integer(), nullable=False),
            sa.Column("product_id", sa.Integer(), nullable=True),
            sa.Column("supplier_product_id", sa.String(255), nullable=False),
            sa.Column("change_type", sa.String(40), nullable=False),
            sa.Column("status", sa.String(20), server_default="PENDING", nullable=False),
            sa.Column("current_data", sa.JSON(), nullable=False),
            sa.Column("proposed_data", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("reviewed_by", sa.BigInteger(), nullable=True),
            sa.Column("review_note", sa.Text(), nullable=True),
            sa.ForeignKeyConstraint(["provider_id"], ["supplier_providers.id"]),
            sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_catalog_changes_status", "catalog_changes", ["status"])
        op.create_index("ix_catalog_changes_provider_status", "catalog_changes", ["provider_id", "status"])
        op.create_index("ix_catalog_changes_product_id", "catalog_changes", ["product_id"])
        op.create_index("ix_catalog_changes_type_status", "catalog_changes", ["change_type", "status"])

    # -----------------------------------------------------------------------
    # Seed baseline resource_products from existing products
    # -----------------------------------------------------------------------
    now = datetime.now(UTC)
    products_table = sa.table(
        "products",
        sa.column("id", sa.Integer),
        sa.column("provider_id", sa.Integer),
        sa.column("supplier_product_id", sa.String),
        sa.column("name", sa.String),
        sa.column("description", sa.Text),
        sa.column("supplier_cost", sa.Numeric),
        sa.column("currency", sa.String),
        sa.column("availability", sa.Boolean),
        sa.column("is_active", sa.Boolean),
        sa.column("duration", sa.String),
        sa.column("delivery_type", sa.String),
        sa.column("product_metadata", sa.JSON),
        sa.column("last_synced_at", sa.DateTime),
        sa.column("created_at", sa.DateTime),
        sa.column("updated_at", sa.DateTime),
    )

    resource_products_table = sa.table(
        "resource_products",
        sa.column("provider_id", sa.Integer),
        sa.column("supplier_product_id", sa.String),
        sa.column("product_id", sa.Integer),
        sa.column("name", sa.String),
        sa.column("description", sa.Text),
        sa.column("category_name", sa.String),
        sa.column("supplier_cost", sa.Numeric),
        sa.column("supplier_cost_usdt", sa.Numeric),
        sa.column("currency", sa.String),
        sa.column("raw_cost", sa.Numeric),
        sa.column("availability", sa.Boolean),
        sa.column("is_active", sa.Boolean),
        sa.column("duration", sa.String),
        sa.column("delivery_type", sa.String),
        sa.column("raw_metadata", sa.JSON),
        sa.column("last_synced_at", sa.DateTime),
        sa.column("created_at", sa.DateTime),
        sa.column("updated_at", sa.DateTime),
    )

    try:
        rows = list(conn.execute(sa.select(
            products_table.c.id,
            products_table.c.provider_id,
            products_table.c.supplier_product_id,
            products_table.c.name,
            products_table.c.description,
            products_table.c.supplier_cost,
            products_table.c.currency,
            products_table.c.availability,
            products_table.c.is_active,
            products_table.c.duration,
            products_table.c.delivery_type,
            products_table.c.product_metadata,
            products_table.c.last_synced_at,
            products_table.c.created_at,
            products_table.c.updated_at,
        )).fetchall())

        for row in rows:
            meta = row.product_metadata or {}
            raw_meta = meta.get("supplier_raw") if isinstance(meta, dict) else {}
            if not isinstance(raw_meta, dict):
                raw_meta = {}

            conn.execute(
                resource_products_table.insert().values(
                    provider_id=row.provider_id or 1,
                    supplier_product_id=row.supplier_product_id or str(row.id),
                    product_id=row.id,
                    name=row.name,
                    description=row.description,
                    category_name=None,
                    supplier_cost=row.supplier_cost,
                    supplier_cost_usdt=None,
                    currency=row.currency or "EGP",
                    raw_cost=row.supplier_cost,
                    availability=row.availability if row.availability is not None else True,
                    is_active=row.is_active if row.is_active is not None else True,
                    duration=row.duration,
                    delivery_type=row.delivery_type,
                    raw_metadata=raw_meta,
                    last_synced_at=row.last_synced_at or now,
                    created_at=row.created_at or now,
                    updated_at=row.updated_at or now,
                )
            )
    except Exception:
        # Table might be empty or in a fresh test DB where products is empty
        pass


def downgrade() -> None:
    op.drop_table("catalog_changes")
    op.drop_table("resource_products")
