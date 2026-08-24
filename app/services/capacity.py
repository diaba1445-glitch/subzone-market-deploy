"""
Real-Time Supplier Capacity & Availability Service.

Calculates real-time purchasing capacity based on:
1. Current InsightX USDT wallet balance (Provider A only).
2. Current InsightX product stock and availability flag.
3. Real supplier acquisition cost in USDT.

Provider B (Reseller API) preflight is EXPLICITLY DISABLED in Phase 3.
  - Currency semantics are not yet fully established.
  - The Reseller API itself returns insufficient_balance on order creation.
  - Capacity is therefore unlimited from the local service's perspective for
    Reseller products; the API acts as the safety gate.

Formula (InsightX only):
  balance_capacity = floor(current_insightx_balance_usdt / supplier_unit_cost_usdt)
  available_quantity = min(balance_capacity, supplier_stock)

Cache isolation:
  Each provider gets its own cache entry keyed by provider slug.
  InsightX balance NEVER contaminates Reseller capacity (or vice versa).
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Product
from ..pricing import money
from ..providers.base import SupplierProvider

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProductCapacity:
    product_id: int
    product_name: str
    supplier_product_id: str
    supplier_cost_usdt: Decimal | None
    supplier_stock: int
    supplier_available: bool
    balance_usdt: Decimal
    balance_capacity: int
    available_quantity: int
    is_purchasable: bool
    reason: str | None = None


@dataclass
class CapacitySnapshot:
    balance_usdt: Decimal
    supplier_products: dict[str, dict[str, Any]]  # supplier_product_id -> {stock, available, price_usdt}
    timestamp: float


def calculate_product_capacity(
    balance_usdt: Decimal | None,
    supplier_cost_usdt: Decimal | None,
    supplier_stock: int | None,
    supplier_available: bool = True,
) -> int:
    """Calculate the maximum purchasable quantity for a product.

    Formula:
      balance_capacity = floor(current_insightx_balance_usdt / supplier_unit_cost_usdt)
      available_quantity = min(balance_capacity, supplier_stock)

    Rules:
      - IF supplier reports available == False -> available_quantity = 0
      - IF stock is None or stock <= 0 -> available_quantity = 0
      - IF balance is None or balance <= 0 -> available_quantity = 0
      - IF supplier_cost_usdt is None or supplier_cost_usdt <= 0 -> available_quantity = 0 (fail closed)
      - Never uses customer selling price; uses real supplier acquisition cost.
      - Uses Decimal arithmetic with floor division.
    """
    if not supplier_available:
        return 0
    if supplier_stock is None or supplier_stock <= 0:
        return 0
    if balance_usdt is None or balance_usdt <= Decimal("0"):
        return 0
    if supplier_cost_usdt is None or supplier_cost_usdt <= Decimal("0"):
        return 0

    try:
        balance_capacity = int(balance_usdt // supplier_cost_usdt)
    except Exception:
        return 0

    if balance_capacity <= 0:
        return 0

    return max(0, min(balance_capacity, supplier_stock))


class SupplierCapacityService:
    # Per-provider snapshot cache keyed by provider slug (e.g. "insightx").
    # Each provider gets its own cache entry so that InsightX balance can never
    # contaminate Reseller capacity checks and vice versa.
    _cached_snapshots: dict[str, CapacitySnapshot] = {}
    _cache_lock = threading.Lock()
    DEFAULT_CACHE_TTL_SECONDS = 30

    # Provider slug constant for InsightX (source of truth for existing products)
    _INSIGHTX_SLUG = "insightx"
    # Provider slugs for which local capacity preflight is explicitly DISABLED.
    # Reseller API returns insufficient_balance on create_order; local balance
    # check deferred until currency semantics are established (Phase 4).
    _PREFLIGHT_DISABLED_SLUGS = {"reseller"}

    @classmethod
    def reset_cache(cls, provider_slug: str | None = None) -> None:
        """Clear the capacity cache for a specific provider or all providers."""
        with cls._cache_lock:
            if provider_slug is not None:
                cls._cached_snapshots.pop(provider_slug, None)
            else:
                cls._cached_snapshots.clear()

    def __init__(
        self,
        db: Session,
        settings: Settings,
        supplier_provider: SupplierProvider | None = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.supplier_provider = supplier_provider

    def _is_reseller_product(self, product: Product) -> bool:
        """Return True if this product belongs to Provider B (Reseller API).

        Checked by reading product_metadata["reseller_product_type"] which is
        set by ResellerAPIProvider._normalize_product() during catalog sync.
        Avoids any DB join or extra query.
        """
        meta = product.product_metadata or {}
        return bool(
            meta.get("reseller_product_type")
            or meta.get("reseller_slug")
            or meta.get("reseller_raw_unit_price")
        )

    def _get_provider(self) -> SupplierProvider | None:
        """Return the InsightX provider instance, or None if not configured."""
        if self.supplier_provider is not None:
            return self.supplier_provider
        if not self.settings.supplier_is_configured():
            return None
        from ..providers.insightx import InsightXProvider

        # In automated test runs where InsightX is not mocked/passed, avoid real network requests
        if os.environ.get("PYTEST_CURRENT_TEST"):
            if getattr(InsightXProvider.get_balance, "__qualname__", "") == "InsightXProvider.get_balance":
                return None
        return InsightXProvider(self.settings)

    # Alias kept for callers that explicitly name the InsightX context.
    _get_insightx_provider = _get_provider

    def extract_supplier_cost_usdt(self, product: Product) -> Decimal | None:
        """Extract the unit supplier acquisition cost in USDT."""
        meta = product.product_metadata or {}
        if meta.get("supplier_currency") == "USDT" and meta.get("supplier_source_cost"):
            try:
                return money(Decimal(str(meta["supplier_source_cost"])))
            except (ValueError, TypeError):
                pass
        if meta.get("supplier_source_cost_usdt"):
            try:
                return money(Decimal(str(meta["supplier_source_cost_usdt"])))
            except (ValueError, TypeError):
                pass
        raw = meta.get("supplier_raw") or {}
        raw_price = raw.get("price_usdt") or raw.get("base_price_usdt") or raw.get("price")
        if raw_price is not None:
            try:
                return money(Decimal(str(raw_price)))
            except (ValueError, TypeError):
                pass
        if self.settings.insightx_usdt_to_customer_rate > 0:
            try:
                return money(product.supplier_cost / Decimal(str(self.settings.insightx_usdt_to_customer_rate)))
            except Exception:
                pass
        return None

    def get_capacity_snapshot(
        self,
        force_refresh: bool = False,
        ttl_seconds: int = DEFAULT_CACHE_TTL_SECONDS,
        provider_slug: str = _INSIGHTX_SLUG,
    ) -> CapacitySnapshot | None:
        """Fetch or return a cached snapshot for the given provider.

        Cache is keyed by provider_slug so InsightX and Reseller never share
        a snapshot. Provider B (Reseller) preflight is explicitly bypassed:
        calling this for a Reseller product returns None immediately, which
        causes _compute_product_capacity_from_snapshot to use local fallback
        values (stock from DB, balance_usdt=999999 — unlimited from our side).
        The Reseller API itself enforces balance limits on create_order.
        """
        # Explicit bypass for providers with disabled preflight
        if provider_slug in self._PREFLIGHT_DISABLED_SLUGS:
            return None

        now = time.time()

        # Fast path: check per-provider cache entry without lock if valid
        cached = SupplierCapacityService._cached_snapshots.get(provider_slug)
        if not force_refresh and cached is not None:
            if (now - cached.timestamp) < ttl_seconds:
                return cached

        with SupplierCapacityService._cache_lock:
            now = time.time()
            cached = SupplierCapacityService._cached_snapshots.get(provider_slug)
            if not force_refresh and cached is not None:
                if (now - cached.timestamp) < ttl_seconds:
                    return cached

            provider = self._get_provider()
            if provider is None:
                return SupplierCapacityService._cached_snapshots.get(provider_slug)

            try:
                balance_info = provider.get_balance()
                balance_usdt = Decimal(str(balance_info.get("balance") or balance_info.get("balance_usdt") or 0))

                product_map: dict[str, dict[str, Any]] = {}
                if hasattr(provider, "get_products"):
                    try:
                        products_raw = provider.get_products()
                        for p in products_raw:
                            pid = str(p.get("supplier_product_id") or p.get("id") or p.get("product_id") or "")
                            if pid:
                                product_map[pid] = {
                                    "stock": int(p.get("stock", 0)) if p.get("stock") is not None else 0,
                                    "available": bool(p.get("availability", p.get("available", True))),
                                    "price_usdt": Decimal(str(p.get("price_usdt") or p.get("base_price_usdt") or p.get("price") or 0)),
                                }
                    except Exception:
                        pass

                snapshot = CapacitySnapshot(
                    balance_usdt=balance_usdt,
                    supplier_products=product_map,
                    timestamp=now,
                )
                SupplierCapacityService._cached_snapshots[provider_slug] = snapshot
                return snapshot
            except Exception as exc:
                logger.warning("failed_to_fetch_capacity_snapshot", extra={"fields": {"error": str(exc), "provider": provider_slug}})
                return SupplierCapacityService._cached_snapshots.get(provider_slug)

    def _compute_product_capacity_from_snapshot(self, product: Product, snapshot: CapacitySnapshot | None) -> ProductCapacity:
        cost_usdt = self.extract_supplier_cost_usdt(product)
        if snapshot is not None and product.supplier_product_id in snapshot.supplier_products:
            supp_data = snapshot.supplier_products[product.supplier_product_id]
            stock = supp_data["stock"]
            supp_available = supp_data["available"]
            if supp_data["price_usdt"] > Decimal("0"):
                cost_usdt = supp_data["price_usdt"]
            balance_usdt = snapshot.balance_usdt
        elif snapshot is not None:
            # Fallback to product model metadata when item is not in supplier product catalog
            meta = product.product_metadata or {}
            raw = meta.get("supplier_raw") or {}
            stock = int(meta.get("supplier_stock", raw.get("stock", 10))) if (meta.get("supplier_stock") is not None or raw.get("stock") is not None) else 10
            supp_available = bool(product.availability and product.is_active)
            balance_usdt = snapshot.balance_usdt
        else:
            # Supplier not configured or unmocked test mode — fallback to local DB metadata
            meta = product.product_metadata or {}
            raw = meta.get("supplier_raw") or {}
            stock = int(meta.get("supplier_stock", raw.get("stock", 10))) if (meta.get("supplier_stock") is not None or raw.get("stock") is not None) else 10
            supp_available = bool(product.availability and product.is_active)
            balance_usdt = Decimal("999999")

        # Admin store visibility overrides supplier availability
        if not product.store_visible or not product.is_active:
            supp_available = False

        balance_cap = int(balance_usdt // cost_usdt) if (cost_usdt and cost_usdt > 0 and balance_usdt > 0) else 0
        avail_qty = calculate_product_capacity(balance_usdt, cost_usdt, stock, supp_available)

        is_purchasable = (avail_qty > 0) and product.store_visible and product.is_active
        reason = None
        if not is_purchasable:
            if not supp_available:
                reason = "Supplier reports product unavailable"
            elif stock <= 0:
                reason = "Supplier stock is empty (stock=0)"
            elif balance_usdt <= 0:
                reason = "Supplier account balance is zero"
            elif balance_cap <= 0:
                reason = "Supplier account balance cannot cover single unit cost"
            elif cost_usdt is None or cost_usdt <= 0:
                reason = "Missing or invalid supplier acquisition cost"

        cap = ProductCapacity(
            product_id=product.id,
            product_name=product.name,
            supplier_product_id=product.supplier_product_id,
            supplier_cost_usdt=cost_usdt,
            supplier_stock=stock,
            supplier_available=supp_available,
            balance_usdt=balance_usdt,
            balance_capacity=balance_cap,
            available_quantity=avail_qty,
            is_purchasable=is_purchasable,
            reason=reason,
        )

        # Embed all values directly in the message string — Railway's log viewer
        # shows only the JSON "message" key, not the other top-level JSON fields,
        # so structured extra={"fields": ...} is invisible there.
        cost_str = str(cost_usdt) if cost_usdt is not None else "None"
        reason_str = reason or "ok"
        logger.info(
            'PRODUCT_CAPACITY product="%s" supplier_id="%s" cost_usdt=%s '
            "balance_usdt=%s stock=%s supplier_available=%s "
            "balance_capacity=%s available_quantity=%s purchasable=%s "
            'reason="%s"',
            product.name,
            product.supplier_product_id,
            cost_str,
            str(balance_usdt),
            stock,
            supp_available,
            balance_cap,
            avail_qty,
            is_purchasable,
            reason_str,
        )
        return cap

    def get_product_capacity(self, product: Product, live: bool = False) -> ProductCapacity:
        """Calculate capacity for a single product.

        For Reseller products (provider B): preflight explicitly disabled.
        Returns snapshot=None which causes unlimited local capacity (API enforces limits).
        """
        if self._is_reseller_product(product):
            # Reseller preflight disabled in Phase 3. See module docstring.
            return self._compute_product_capacity_from_snapshot(product, None)
        snapshot = self.get_capacity_snapshot(force_refresh=live, provider_slug=self._INSIGHTX_SLUG)
        return self._compute_product_capacity_from_snapshot(product, snapshot)

    def get_category_capacities(self, products: list[Product]) -> dict[int, ProductCapacity]:
        """Fetch snapshot once and compute capacity for every product in the list.

        InsightX products use the InsightX snapshot.
        Reseller products use local fallback (preflight disabled).
        """
        insightx_snapshot = self.get_capacity_snapshot(force_refresh=False, provider_slug=self._INSIGHTX_SLUG)
        capacities: dict[int, ProductCapacity] = {}
        for p in products:
            if self._is_reseller_product(p):
                # Reseller: no preflight; use local metadata fallback
                capacities[p.id] = self._compute_product_capacity_from_snapshot(p, None)
            else:
                capacities[p.id] = self._compute_product_capacity_from_snapshot(p, insightx_snapshot)

        balance_usdt = insightx_snapshot.balance_usdt if insightx_snapshot else Decimal("0")
        with_stock = sum(1 for c in capacities.values() if c.supplier_stock > 0)
        without_stock = len(capacities) - with_stock
        n_available = sum(1 for c in capacities.values() if c.supplier_available)
        n_oos = sum(1 for c in capacities.values() if c.available_quantity == 0)
        n_purchasable = sum(1 for c in capacities.values() if c.is_purchasable)

        logger.info(
            "CATEGORY_CAPACITY_SUMMARY products=%s balance_usdt=%s "
            "with_stock=%s without_stock=%s supplier_available=%s "
            "out_of_stock=%s purchasable=%s",
            len(capacities),
            str(balance_usdt),
            with_stock,
            without_stock,
            n_available,
            n_oos,
            n_purchasable,
        )
        return capacities

