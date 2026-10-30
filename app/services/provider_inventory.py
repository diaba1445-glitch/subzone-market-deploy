"""Provider-reported inventory values for admin visibility."""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from ..models import Product, ProductRoutingRule, ResourceProduct


def _reported_stock(metadata: Any) -> int | None:
    if not isinstance(metadata, dict):
        return None
    raw = metadata.get("stock")
    if raw is None:
        return None
    if isinstance(raw, bool):
        return None
    try:
        return max(0, int(raw))
    except (TypeError, ValueError, OverflowError):
        return None


def provider_stock_by_product(
    db: Session,
    products: list[Product],
    *,
    source_stock_overrides: dict[int, int | None] | None = None,
) -> dict[int, int | None]:
    """Return provider catalog stock separately from balance-limited capacity.

    Direct products use the latest ResourceProduct raw payload written by catalog
    sync. Master products sum the reported stock of their enabled, active supplier
    routes when every route reports a finite count. ``None`` means the provider did
    not report a finite stock count (or no source data exists).
    """
    result: dict[int, int | None] = {
        product.id: None
        for product in products
        if product.fulfillment_source == "OWN_STOCK"
    }
    master_products = [product for product in products if product.is_master]
    source_products = [
        product
        for product in products
        if not product.is_master and product.fulfillment_source != "OWN_STOCK"
    ]

    # Master source products may not be on the current page, so include their
    # enabled child routes in the source lookup.
    route_rules = []
    if master_products:
        route_rules = list(
            db.scalars(
                select(ProductRoutingRule)
                .options(joinedload(ProductRoutingRule.child_product))
                .where(
                    ProductRoutingRule.master_product_id.in_([product.id for product in master_products]),
                    ProductRoutingRule.is_enabled.is_(True),
                )
            )
        )
        seen_ids = {product.id for product in source_products}
        for rule in route_rules:
            child = rule.child_product
            if (
                child is not None
                and child.is_active
                and child.purchase_mode == "DIRECT"
                and child.fulfillment_source != "OWN_STOCK"
                and child.id not in seen_ids
            ):
                source_products.append(child)
                seen_ids.add(child.id)

    resource_by_key: dict[tuple[int, str], ResourceProduct] = {}
    provider_ids = {product.provider_id for product in source_products}
    supplier_ids = {str(product.supplier_product_id) for product in source_products}
    if provider_ids and supplier_ids:
        resources = db.scalars(
            select(ResourceProduct).where(
                ResourceProduct.provider_id.in_(provider_ids),
                ResourceProduct.supplier_product_id.in_(supplier_ids),
            )
        )
        resource_by_key = {
            (resource.provider_id, str(resource.supplier_product_id)): resource
            for resource in resources
        }

    source_stock: dict[int, int | None] = {}
    for product in source_products:
        if source_stock_overrides is not None and product.id in source_stock_overrides:
            source_stock[product.id] = source_stock_overrides[product.id]
            continue
        resource = resource_by_key.get((product.provider_id, str(product.supplier_product_id)))
        if resource is not None:
            raw_metadata = resource.raw_metadata or {}
            if isinstance(raw_metadata, dict) and raw_metadata.get("_catalog_sync_missing"):
                source_stock[product.id] = 0
            else:
                source_stock[product.id] = _reported_stock(raw_metadata)
            continue

        product_metadata = product.product_metadata or {}
        supplier_raw = product_metadata.get("supplier_raw") if isinstance(product_metadata, dict) else None
        source_stock[product.id] = _reported_stock(supplier_raw)

    for product in products:
        if not product.is_master and product.fulfillment_source != "OWN_STOCK":
            result[product.id] = source_stock.get(product.id)

    rules_by_master: dict[int, list[ProductRoutingRule]] = {}
    for rule in route_rules:
        rules_by_master.setdefault(rule.master_product_id, []).append(rule)
    for product in master_products:
        child_stocks = [
            source_stock.get(rule.child_product_id)
            for rule in rules_by_master.get(product.id, [])
            if (
                rule.child_product is not None
                and rule.child_product.is_active
                and rule.child_product.purchase_mode == "DIRECT"
                and rule.child_product.fulfillment_source != "OWN_STOCK"
            )
        ]
        if child_stocks and all(stock is not None for stock in child_stocks):
            result[product.id] = sum(int(stock) for stock in child_stocks if stock is not None)
        else:
            result[product.id] = None

    return result
