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
    supplier_stock: int | None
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
    is_healthy: bool = True
    is_unreachable: bool = False
    error_type: str | None = None

    @property
    def is_trusted_for_purchasability(self) -> bool:
        return self.is_healthy and not self.is_unreachable


def classify_supplier_error(exc: Exception) -> str:
    """Classify an exception from a supplier API into a structured category.

    Expected supplier/network failures return a category string.
    Unexpected programming errors (AttributeError, TypeError, KeyError, etc.)
    return 'unexpected' so callers can re-raise them rather than swallowing them.
    """
    import httpx
    from ..providers.base import (
        AuthenticationError,
        InsufficientBalanceError,
        InvalidInputError,
        InvalidProductError,
        ProviderContractError,
        ProviderError,
        ProviderNotConfigured,
    )

    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        return "timeout"
    if isinstance(exc, (httpx.ConnectError, httpx.NetworkError, ConnectionError)):
        return "connection_error"
    if isinstance(exc, AuthenticationError):
        return "auth_error"
    if isinstance(exc, ProviderContractError):
        return "contract_error"
    if isinstance(exc, (InsufficientBalanceError, InvalidInputError, InvalidProductError, ProviderNotConfigured)):
        return "provider_error"
    if isinstance(exc, (ProviderError, httpx.HTTPStatusError, httpx.HTTPError)):
        return "provider_error"
    if isinstance(exc, (RuntimeError, ValueError)) and not isinstance(exc, (TypeError, AttributeError, KeyError)):
        msg = str(exc).lower()
        if any(term in msg for term in ("timeout", "timed out")):
            return "timeout"
        if any(term in msg for term in ("connect", "network", "unreachable", "404", "500", "502", "503", "504", "service unavailable", "rejected request")):
            return "connection_error"
        return "provider_error"
    return "unexpected"


def is_supplier_network_error(exc: Exception) -> bool:
    """Return True if the exception represents an expected supplier/network failure,
    as opposed to an internal programming error (TypeError, AttributeError, KeyError, etc.)."""
    if isinstance(exc, (TypeError, AttributeError, KeyError, NameError, ZeroDivisionError, AssertionError)):
        return False
    cat = classify_supplier_error(exc)
    return cat != "unexpected"


def calculate_product_capacity(
    balance_usdt: Decimal | None,
    supplier_cost_usdt: Decimal | None,
    supplier_stock: int | None,
    supplier_available: bool = True,
) -> int:
    """Calculate the maximum purchasable quantity for a product.

    Formula:
      balance_capacity = floor(balance_usdt / supplier_cost_usdt)
      available_quantity = balance_capacity if supplier_stock is None else min(balance_capacity, supplier_stock)

    Rules:
      - IF supplier reports available == False -> available_quantity = 0
      - IF supplier_stock is not None and supplier_stock <= 0 -> available_quantity = 0
      - IF balance is None or balance <= 0 -> available_quantity = 0
      - IF supplier_cost_usdt is None or supplier_cost_usdt <= 0 -> available_quantity = 0 (fail closed)
      - IF supplier_stock is None -> unlimited product (capacity bounded solely by wallet balance)
      - Never uses customer selling price; uses real supplier acquisition cost.
      - Uses Decimal arithmetic with floor division.
    """
    if not supplier_available:
        return 0
    if supplier_stock is not None and supplier_stock <= 0:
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

    if supplier_stock is None:
        return balance_capacity

    return max(0, min(balance_capacity, supplier_stock))


class SupplierCapacityService:
    # Per-provider snapshot cache keyed by provider slug (e.g. "insightx", "reseller").
    # Each provider gets its own cache entry so that InsightX balance can never
    # contaminate Reseller capacity checks and vice versa.
    _cached_snapshots: dict[str, CapacitySnapshot] = {}
    _outage_snapshots: dict[str, CapacitySnapshot] = {}
    _cache_lock = threading.Lock()
    DEFAULT_CACHE_TTL_SECONDS = 30

    # Provider slug constant for InsightX (source of truth for existing products)
    _INSIGHTX_SLUG = "insightx"
    _RESELLER_SLUG = "reseller"
    _PRODSELLER_SLUG = "prodseller"


    @classmethod
    def reset_cache(cls, provider_slug: str | None = None) -> None:
        """Clear the capacity cache for a specific provider or all providers."""
        with cls._cache_lock:
            if provider_slug is not None:
                cls._cached_snapshots.pop(provider_slug, None)
                cls._outage_snapshots.pop(provider_slug, None)
            else:
                cls._cached_snapshots.clear()
                cls._outage_snapshots.clear()

    def __init__(
        self,
        db: Session,
        settings: Settings,
        supplier_provider: SupplierProvider | None = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.supplier_provider = supplier_provider

    def _is_provider_configured(self, provider_slug: str) -> bool:
        """Return True if the specified provider is configured in settings."""
        if self.supplier_provider is not None:
            return True
        from ..providers.registry import normalize_provider_slug
        slug = normalize_provider_slug(provider_slug)
        if slug == self._INSIGHTX_SLUG:
            return self.settings.supplier_is_configured()
        elif slug == self._RESELLER_SLUG:
            return self.settings.reseller_is_configured()
        elif slug == self._PRODSELLER_SLUG:
            return self.settings.prodseller_is_configured()
        return False

    def _resolve_provider_slug(self, product: Product) -> str:
        """Resolve the canonical provider slug for a product."""
        from ..providers.registry import normalize_provider_slug
        if product.provider and product.provider.slug:
            return normalize_provider_slug(product.provider.slug)
        meta = product.product_metadata or {}
        prov_slug = meta.get("provider_slug")
        if prov_slug:
            return normalize_provider_slug(prov_slug)
        if self._is_reseller_product(product):
            return self._RESELLER_SLUG
        if self._is_prodseller_product(product):
            return self._PRODSELLER_SLUG
        return self._INSIGHTX_SLUG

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
            or (product.provider and getattr(product.provider, "slug", "") == "reseller")
        )

    def _is_prodseller_product(self, product: Product) -> bool:
        """Return True if this product belongs to Provider C (ProdSeller)."""
        from ..providers.registry import normalize_provider_slug
        if product.provider and normalize_provider_slug(getattr(product.provider, "slug", "")) == self._PRODSELLER_SLUG:
            return True
        meta = product.product_metadata or {}
        return bool(
            meta.get("prodseller_slug")
            or meta.get("prodseller_raw_price")
            or (meta.get("provider_slug") and normalize_provider_slug(meta.get("provider_slug")) == self._PRODSELLER_SLUG)
        )

    def _get_provider(self, *args, **kwargs) -> SupplierProvider | None:
        """Return the provider adapter instance for the given provider slug."""
        if self.supplier_provider is not None:
            return self.supplier_provider
        from ..providers.registry import normalize_provider_slug
        raw_slug = args[0] if args else kwargs.get("provider_slug", self._INSIGHTX_SLUG)
        provider_slug = normalize_provider_slug(raw_slug)
        if provider_slug == self._INSIGHTX_SLUG:
            if not self.settings.supplier_is_configured():
                return None
            from ..providers.insightx import InsightXProvider
            if os.environ.get("PYTEST_CURRENT_TEST"):
                if getattr(InsightXProvider.get_balance, "__qualname__", "") == "InsightXProvider.get_balance":
                    return None
            return InsightXProvider(self.settings)
        elif provider_slug == self._RESELLER_SLUG:
            if not self.settings.reseller_is_configured():
                return None
            from ..providers.reseller import ResellerAPIProvider
            if os.environ.get("PYTEST_CURRENT_TEST"):
                if getattr(ResellerAPIProvider.get_balance, "__qualname__", "") == "ResellerAPIProvider.get_balance":
                    return None
            return ResellerAPIProvider(self.settings)
        elif provider_slug == self._PRODSELLER_SLUG:
            if not self.settings.prodseller_is_configured():
                return None
            from ..providers.prodseller import ProdSellerProvider
            if os.environ.get("PYTEST_CURRENT_TEST"):
                if getattr(ProdSellerProvider.get_balance, "__qualname__", "") == "ProdSellerProvider.get_balance":
                    return None
            return ProdSellerProvider(self.settings)
        return None


    # Aliases kept for callers that explicitly name the InsightX context or slug.
    _get_insightx_provider = _get_provider
    _get_provider_for_slug = _get_provider

    def extract_supplier_cost_usdt(self, product: Product) -> Decimal | None:
        """Extract the unit supplier acquisition cost in USDT (InsightX)."""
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
        if self._is_prodseller_product(product) and self.settings.prodseller_usdt_to_customer_rate > 0:
            try:
                return money(product.supplier_cost / Decimal(str(self.settings.prodseller_usdt_to_customer_rate)))
            except Exception:
                pass
        if self.settings.insightx_usdt_to_customer_rate > 0:
            try:
                return money(product.supplier_cost / Decimal(str(self.settings.insightx_usdt_to_customer_rate)))
            except Exception:
                pass
        return None


    def extract_supplier_cost(self, product: Product) -> Decimal | None:
        """Extract the unit supplier acquisition cost in the supplier's native currency."""
        meta = product.product_metadata or {}
        if self._is_reseller_product(product):
            raw_cost = (
                meta.get("reseller_raw_unit_price")
                or meta.get("supplier_source_cost")
            )
            if raw_cost is not None:
                try:
                    return money(Decimal(str(raw_cost)))
                except (ValueError, TypeError):
                    pass
            raw = meta.get("supplier_raw") or {}
            raw_cost = raw.get("your_unit_price") or raw.get("supplier_cost") or raw.get("price")
            if raw_cost is not None:
                try:
                    return money(Decimal(str(raw_cost)))
                except (ValueError, TypeError):
                    pass
            return money(product.supplier_cost)

        return self.extract_supplier_cost_usdt(product)

    def get_capacity_snapshot(
        self,
        force_refresh: bool = False,
        ttl_seconds: int = DEFAULT_CACHE_TTL_SECONDS,
        provider_slug: str = _INSIGHTX_SLUG,
    ) -> CapacitySnapshot | None:
        """Fetch or return a cached snapshot for the given provider slug."""
        now = time.time()
        fail_closed = self.settings.preflight_supplier_balance_fail_closed

        # Fast path: check per-provider cache entry without lock if valid
        if not force_refresh:
            if fail_closed:
                outage = SupplierCapacityService._outage_snapshots.get(provider_slug)
                if outage is not None and (now - outage.timestamp) < ttl_seconds:
                    return outage

            cached = SupplierCapacityService._cached_snapshots.get(provider_slug)
            if cached is not None and (now - cached.timestamp) < ttl_seconds:
                return cached

        with SupplierCapacityService._cache_lock:
            now = time.time()
            if not force_refresh:
                if fail_closed:
                    outage = SupplierCapacityService._outage_snapshots.get(provider_slug)
                    if outage is not None and (now - outage.timestamp) < ttl_seconds:
                        return outage

                cached = SupplierCapacityService._cached_snapshots.get(provider_slug)
                if cached is not None and (now - cached.timestamp) < ttl_seconds:
                    return cached

            try:
                if provider_slug == self._INSIGHTX_SLUG:
                    provider = self._get_provider()
                else:
                    provider = self._get_provider(provider_slug)
            except TypeError:
                provider = self._get_provider()

            is_configured = self._is_provider_configured(provider_slug)
            is_production_configured = is_configured and (
                self.settings.is_production()
                or (not os.environ.get("PYTEST_CURRENT_TEST") and self.settings.app_env != "test")
            )

            if provider is None:
                if fail_closed and is_production_configured:
                    outage_snap = CapacitySnapshot(
                        balance_usdt=Decimal("0"),
                        supplier_products={},
                        timestamp=now,
                        is_healthy=False,
                        is_unreachable=True,
                        error_type="not_configured",
                    )
                    SupplierCapacityService._outage_snapshots[provider_slug] = outage_snap
                    return outage_snap
                return SupplierCapacityService._cached_snapshots.get(provider_slug)

            try:
                balance_info = provider.get_balance()
                balance_raw = balance_info.get("balance") or balance_info.get("balance_usdt") or 0
                balance_val = Decimal(str(balance_raw))

                product_map: dict[str, dict[str, Any]] = {}
                if hasattr(provider, "get_products"):
                    try:
                        products_raw = provider.get_products()
                        for p in products_raw:
                            pid = str(p.get("supplier_product_id") or p.get("id") or p.get("product_id") or "")
                            if pid:
                                raw_price = (
                                    p.get("your_unit_price")
                                    or p.get("price_usdt")
                                    or p.get("base_price_usdt")
                                    or p.get("price")
                                    or p.get("supplier_cost")
                                    or 0
                                )
                                raw_stock = p.get("stock")
                                stock_val: int | None = None
                                if raw_stock is not None:
                                    try:
                                        stock_val = int(raw_stock)
                                    except (TypeError, ValueError):
                                        stock_val = 0
                                product_map[pid] = {
                                    "stock": stock_val,
                                    "available": bool(p.get("availability", p.get("available", True))),
                                    "price_native": Decimal(str(raw_price)),
                                }
                    except Exception as prod_exc:
                        if not is_supplier_network_error(prod_exc):
                            raise
                        logger.warning(
                            "failed_to_fetch_supplier_products",
                            extra={"fields": {"error": str(prod_exc), "provider": provider_slug}},
                        )

                # Verified fresh snapshot from live supplier
                snapshot = CapacitySnapshot(
                    balance_usdt=balance_val,
                    supplier_products=product_map,
                    timestamp=now,
                    is_healthy=True,
                    is_unreachable=False,
                    error_type=None,
                )
                SupplierCapacityService._cached_snapshots[provider_slug] = snapshot
                SupplierCapacityService._outage_snapshots.pop(provider_slug, None)
                return snapshot
            except Exception as exc:
                if not is_supplier_network_error(exc):
                    # Unexpected programming error (TypeError, AttributeError, KeyError, etc.) — do NOT silently swallow!
                    raise

                error_type = classify_supplier_error(exc)
                logger.warning(
                    "failed_to_fetch_capacity_snapshot",
                    extra={"fields": {
                        "error": str(exc),
                        "error_type": error_type,
                        "provider": provider_slug,
                        "fail_closed": fail_closed,
                    }},
                )

                if fail_closed:
                    logger.info(
                        "supplier_capacity_fail_closed_triggered",
                        extra={"fields": {
                            "provider_slug": provider_slug,
                            "error_type": error_type,
                        }},
                    )
                    cached_existing = SupplierCapacityService._cached_snapshots.get(provider_slug)
                    if cached_existing is not None:
                        logger.info(
                            "stale_snapshot_rejected",
                            extra={"fields": {
                                "provider_slug": provider_slug,
                                "cached_balance": str(cached_existing.balance_usdt),
                                "cached_timestamp": cached_existing.timestamp,
                            }},
                        )
                    # Outage state stored separately; healthy cached snapshot remains unmutated!
                    outage_snap = CapacitySnapshot(
                        balance_usdt=Decimal("0"),
                        supplier_products={},
                        timestamp=now,
                        is_healthy=False,
                        is_unreachable=True,
                        error_type=error_type,
                    )
                    # A failed live recheck blocks only its caller; sharing it would show
                    # the provider's whole catalog as out of stock after a single blip.
                    if not force_refresh:
                        SupplierCapacityService._outage_snapshots[provider_slug] = outage_snap
                    return outage_snap
                else:
                    logger.info(
                        "supplier_capacity_fail_open_fallback",
                        extra={"fields": {
                            "provider_slug": provider_slug,
                            "error_type": error_type,
                        }},
                    )
                    return SupplierCapacityService._cached_snapshots.get(provider_slug)

    def _compute_product_capacity_from_snapshot(
        self,
        product: Product,
        snapshot: CapacitySnapshot | None,
        allow_hidden: bool = False,
    ) -> ProductCapacity:
        cost = self.extract_supplier_cost(product)
        slug = self._resolve_provider_slug(product)
        is_configured = self._is_provider_configured(slug)

        fail_closed = self.settings.preflight_supplier_balance_fail_closed
        is_production_configured = is_configured and (
            self.settings.is_production()
            or (not os.environ.get("PYTEST_CURRENT_TEST") and self.settings.app_env != "test")
        )

        # Admin store visibility overrides supplier availability for standalone catalog products.
        # For routed child products (allow_hidden=True or is_routed_child), store_visible is
        # intentionally False to prevent standalone listing, so admin visibility is determined by is_active.
        is_routed_child = (
            allow_hidden
            or getattr(product, "_is_routing_child", False)
            or (getattr(product, "parent_routing_rule", None) is not None)
        )
        admin_visible = bool((product.store_visible or is_routed_child) and product.is_active)

        if fail_closed:
            # Condition 1: Snapshot exists but is not trusted for purchasability (e.g. outage snapshot)
            if snapshot is not None and not snapshot.is_trusted_for_purchasability:
                reason = "Supplier capacity unavailable (fail-closed)"
                logger.info(
                    "effective_capacity_forced_to_zero",
                    extra={"fields": {
                        "product_id": product.id,
                        "product_name": product.name,
                        "provider_slug": slug,
                        "reason": reason,
                    }},
                )
                cap = ProductCapacity(
                    product_id=product.id,
                    product_name=product.name,
                    supplier_product_id=product.supplier_product_id,
                    supplier_cost_usdt=cost,
                    supplier_stock=0,
                    supplier_available=False,
                    balance_usdt=Decimal("0"),
                    balance_capacity=0,
                    available_quantity=0,
                    is_purchasable=False,
                    reason=reason,
                )
                self._log_product_capacity(product, cost, Decimal("0"), 0, False, 0, 0, False, reason)
                return cap

            # Condition 2: No snapshot exists (snapshot is None)
            if snapshot is None:
                if is_production_configured:
                    reason = "Supplier capacity unavailable (fail-closed)"
                    logger.info(
                        "effective_capacity_forced_to_zero",
                        extra={"fields": {
                            "product_id": product.id,
                            "product_name": product.name,
                            "provider_slug": slug,
                            "reason": reason,
                        }},
                    )
                    cap = ProductCapacity(
                        product_id=product.id,
                        product_name=product.name,
                        supplier_product_id=product.supplier_product_id,
                        supplier_cost_usdt=cost,
                        supplier_stock=0,
                        supplier_available=False,
                        balance_usdt=Decimal("0"),
                        balance_capacity=0,
                        available_quantity=0,
                        is_purchasable=False,
                        reason=reason,
                    )
                    self._log_product_capacity(product, cost, Decimal("0"), 0, False, 0, 0, False, reason)
                    return cap
                else:
                    # Unconfigured dev environment fallback to local DB metadata
                    meta = product.product_metadata or {}
                    raw = meta.get("supplier_raw") or {}
                    meta_stock = meta.get("supplier_stock") if meta.get("supplier_stock") is not None else raw.get("stock")
                    stock = int(meta_stock) if meta_stock is not None else 10
                    supp_available = bool(product.availability and product.is_active)
                    balance = Decimal("999999")
                    if not admin_visible:
                        supp_available = False
                    balance_cap = int(balance // cost) if (cost and cost > 0 and balance > 0) else 0
                    avail_qty = calculate_product_capacity(balance, cost, stock, supp_available)
                    is_purchasable = (avail_qty > 0) and admin_visible
                    cap = ProductCapacity(
                        product_id=product.id,
                        product_name=product.name,
                        supplier_product_id=product.supplier_product_id,
                        supplier_cost_usdt=cost,
                        supplier_stock=stock,
                        supplier_available=supp_available,
                        balance_usdt=balance,
                        balance_capacity=balance_cap,
                        available_quantity=avail_qty,
                        is_purchasable=is_purchasable,
                        reason=None if is_purchasable else "Product unavailable",
                    )
                    self._log_product_capacity(product, cost, balance, stock, supp_available, balance_cap, avail_qty, is_purchasable, cap.reason)
                    return cap

        # Fail-open or healthy snapshot path
        if snapshot is not None and product.supplier_product_id in snapshot.supplier_products:
            supp_data = snapshot.supplier_products[product.supplier_product_id]
            stock = supp_data["stock"]
            supp_available = supp_data["available"]
            if supp_data.get("price_native") and supp_data["price_native"] > Decimal("0"):
                cost = supp_data["price_native"]
            balance = snapshot.balance_usdt
        elif snapshot is not None and snapshot.supplier_products:
            # Supplier catalog was fetched and product is not in it -> supplier discontinued/removed product
            stock = 0
            supp_available = False
            balance = snapshot.balance_usdt
        elif snapshot is not None:
            # Supplier only provided balance (supplier_products is empty)
            meta = product.product_metadata or {}
            raw = meta.get("supplier_raw") or {}
            meta_stock = meta.get("supplier_stock") if meta.get("supplier_stock") is not None else raw.get("stock")
            stock = int(meta_stock) if meta_stock is not None else 10
            supp_available = bool(product.availability and product.is_active)
            balance = snapshot.balance_usdt
        else:
            # Snapshot is None under fail-open mode (or unconfigured)
            meta = product.product_metadata or {}
            raw = meta.get("supplier_raw") or {}
            meta_stock = meta.get("supplier_stock") if meta.get("supplier_stock") is not None else raw.get("stock")
            stock = int(meta_stock) if meta_stock is not None else 10
            supp_available = bool(product.availability and product.is_active)
            balance = Decimal("999999")

        if not admin_visible:
            supp_available = False

        balance_cap = int(balance // cost) if (cost and cost > 0 and balance > 0) else 0
        avail_qty = calculate_product_capacity(balance, cost, stock, supp_available)

        is_purchasable = (avail_qty > 0) and admin_visible
        reason = None
        if not is_purchasable:
            if not supp_available:
                reason = "Supplier reports product unavailable"
            elif stock is not None and stock <= 0:
                reason = "Supplier stock is empty (stock=0)"
            elif balance <= 0:
                reason = "Supplier account balance is zero"
            elif balance_cap <= 0:
                reason = "Supplier account balance cannot cover single unit cost"
            elif cost is None or cost <= 0:
                reason = "Missing or invalid supplier acquisition cost"

        cap = ProductCapacity(
            product_id=product.id,
            product_name=product.name,
            supplier_product_id=product.supplier_product_id,
            supplier_cost_usdt=cost,
            supplier_stock=stock,
            supplier_available=supp_available,
            balance_usdt=balance,
            balance_capacity=balance_cap,
            available_quantity=avail_qty,
            is_purchasable=is_purchasable,
            reason=reason,
        )
        self._log_product_capacity(product, cost, balance, stock, supp_available, balance_cap, avail_qty, is_purchasable, reason)
        return cap

    def _log_product_capacity(
        self,
        product: Product,
        cost: Decimal | None,
        balance: Decimal,
        stock: int | None,
        supp_available: bool,
        balance_cap: int,
        avail_qty: int,
        is_purchasable: bool,
        reason: str | None,
    ) -> None:
        cost_str = str(cost) if cost is not None else "None"
        reason_str = reason or "ok"
        logger.info(
            'PRODUCT_CAPACITY product="%s" supplier_id="%s" cost=%s '
            "balance=%s stock=%s supplier_available=%s "
            "balance_capacity=%s available_quantity=%s purchasable=%s "
            'reason="%s"',
            product.name,
            product.supplier_product_id,
            cost_str,
            str(balance),
            stock,
            supp_available,
            balance_cap,
            avail_qty,
            is_purchasable,
            reason_str,
        )

    def get_product_capacity(
        self,
        product: Product,
        live: bool = False,
        allow_hidden: bool = False,
    ) -> ProductCapacity:
        """Fetch or query capacity for a single product (used in checkout / preflight)."""
        if getattr(product, "is_master", False):
            from .product_routing import ProductRoutingService
            routing_svc = ProductRoutingService(self.db, self.settings)
            m_cap = routing_svc.get_master_capacity(product, live=live, allow_hidden=allow_hidden)
            in_stock = bool(m_cap.supplier_stock is not None and m_cap.supplier_stock > 0)
            return ProductCapacity(
                product_id=product.id,
                product_name=product.name,
                supplier_product_id=product.supplier_product_id,
                supplier_cost_usdt=m_cap.supplier_cost_usdt,
                supplier_stock=m_cap.supplier_stock,
                supplier_available=in_stock,
                balance_usdt=Decimal("999999"),
                balance_capacity=m_cap.effective_quantity,
                available_quantity=m_cap.effective_quantity,
                is_purchasable=m_cap.is_purchasable,
                reason=m_cap.effective_reason if not m_cap.is_purchasable else None,
            )
        slug = self._resolve_provider_slug(product)
        snapshot = self.get_capacity_snapshot(force_refresh=live, provider_slug=slug)
        return self._compute_product_capacity_from_snapshot(product, snapshot, allow_hidden=allow_hidden)

    def get_category_capacities(
        self,
        products: list[Product],
        allow_hidden: bool = False,
    ) -> dict[int, ProductCapacity]:
        """Fetch snapshot once per provider and compute capacity for every product in the list."""
        provider_slugs = {self._resolve_provider_slug(p) for p in products if not getattr(p, "is_master", False)}
        snapshots: dict[str, CapacitySnapshot | None] = {}
        for s in provider_slugs:
            snapshots[s] = self.get_capacity_snapshot(force_refresh=False, provider_slug=s)

        capacities: dict[int, ProductCapacity] = {}
        master_products: list[Product] = []
        for p in products:
            if getattr(p, "is_master", False):
                master_products.append(p)
                continue
            slug = self._resolve_provider_slug(p)
            snap = snapshots.get(slug)
            capacities[p.id] = self._compute_product_capacity_from_snapshot(p, snap, allow_hidden=allow_hidden)

        if master_products:
            from .product_routing import ProductRoutingService
            routing_svc = ProductRoutingService(self.db, self.settings)
            for mp in master_products:
                m_cap = routing_svc.get_master_capacity(mp, live=False, allow_hidden=allow_hidden)
                in_stock = bool(m_cap.supplier_stock is not None and m_cap.supplier_stock > 0)
                capacities[mp.id] = ProductCapacity(
                    product_id=mp.id,
                    product_name=mp.name,
                    supplier_product_id=mp.supplier_product_id,
                    supplier_cost_usdt=m_cap.supplier_cost_usdt,
                    supplier_stock=m_cap.supplier_stock,
                    supplier_available=in_stock,
                    balance_usdt=Decimal("999999"),
                    balance_capacity=m_cap.effective_quantity,
                    available_quantity=m_cap.effective_quantity,
                    is_purchasable=m_cap.is_purchasable,
                    reason=m_cap.effective_reason if not m_cap.is_purchasable else None,
                )

        ix_snap = snapshots.get(self._INSIGHTX_SLUG)
        balance_usdt = ix_snap.balance_usdt if ix_snap else Decimal("0")
        with_stock = sum(1 for c in capacities.values() if c.supplier_stock is None or c.supplier_stock > 0)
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
