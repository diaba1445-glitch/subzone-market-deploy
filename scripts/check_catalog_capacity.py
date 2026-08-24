"""
Diagnostic script to audit real-time InsightX supplier capacity and product availability.

Outputs a structured audit table containing:
- Product Name
- Supplier Product ID
- Supplier Cost (USDT)
- Supplier Stock
- Supplier Available Flag
- Current InsightX Balance (USDT)
- Balance Capacity (floor(balance / cost))
- Effective Available Quantity (min(balance_capacity, stock))
- Decision / Purchasable Status

Security: NEVER prints API keys or secrets.
"""

from __future__ import annotations

import os
import sys
from datetime import UTC, datetime
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import select

from app.config import Settings
from app.db import SessionLocal
from app.models import Product
from app.providers.insightx import InsightXProvider
from app.services.capacity import SupplierCapacityService


def check_catalog_capacity() -> None:
    settings = Settings()
    db = SessionLocal()
    try:
        print("=" * 90)
        print(f" SUBZONE SUPPLIER CAPACITY AUDIT — {datetime.now(UTC):%Y-%m-%d %H:%M:%S UTC}")
        print("=" * 90)

        provider = InsightXProvider(settings) if settings.supplier_is_configured() else None
        capacity_svc = SupplierCapacityService(db, settings, supplier_provider=provider)

        snapshot = capacity_svc.get_capacity_snapshot(force_refresh=True)
        balance_usdt = snapshot.balance_usdt if snapshot else Decimal("0")
        print(f"Supplier Configured: {settings.supplier_is_configured()}")
        print(f"Current InsightX Balance: {balance_usdt} USDT")
        print(f"Products in Supplier Snapshot: {len(snapshot.supplier_products) if snapshot else 0}")
        print("-" * 90)

        products = list(db.scalars(select(Product).order_by(Product.id.asc())))
        if not products:
            print("No products found in database.")
            return

        header = f"{'ID':<4} {'Product Name':<28} {'Supp ID':<10} {'Cost(USDT)':<10} {'Stock':<6} {'Avail':<6} {'BalCap':<7} {'EffQty':<7} {'Status':<12}"
        print(header)
        print("-" * 90)

        for p in products:
            cap = capacity_svc.get_product_capacity(p, live=False)
            cost_str = f"{cap.supplier_cost_usdt:.2f}" if cap.supplier_cost_usdt is not None else "N/A"
            supp_avail_str = "YES" if cap.supplier_available else "NO"
            status_str = "AVAILABLE" if cap.is_purchasable else f"OUT_OF_STOCK"
            
            p_name = p.name[:27]
            stock_str = str(cap.supplier_stock) if cap.supplier_stock is not None else "∞"
            print(
                f"{p.id:<4} {p_name:<28} {cap.supplier_product_id:<10} {cost_str:<10} "
                f"{stock_str:<6} {supp_avail_str:<6} {cap.balance_capacity:<7} "
                f"{cap.available_quantity:<7} {status_str:<12}"
            )
            if not cap.is_purchasable and cap.reason:
                print(f"     -> Reason: {cap.reason}")

        print("=" * 90)

    finally:
        db.close()


if __name__ == "__main__":
    check_catalog_capacity()
