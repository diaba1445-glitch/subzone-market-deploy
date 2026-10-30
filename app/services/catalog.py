from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import AuditLog, CatalogChange, Category, PricingRule, Product, Provider, ResourceProduct
from ..pricing import (
    GATEWAY_FEE_ESTIMATED,
    GATEWAY_FEE_UNKNOWN,
    PriceBreakdown,
    calculate_price,
    calculate_profit,
    is_gateway_fee_configured,
    money,
)
from ..providers.base import ProviderContractError, ProviderNotConfigured, SupplierProvider
from .pricing_settings_service import EffectivePricing, PricingSettingsService

if TYPE_CHECKING:
    from .capacity import ProductCapacity

_catalog_sync_lock = threading.Lock()


class CatalogSyncLockedError(RuntimeError):
    """Raised when a catalog sync is requested while another sync is already in progress."""
    pass


@dataclass(frozen=True)
class CatalogSyncResult:
    fetched: int
    updated: int
    saleable: int
    unavailable: int
    markup_value: Decimal
    markup_type: str
    min_profit_egp: Decimal
    gateway_fee_percent: Decimal
    risk_reserve_egp: Decimal
    duration_seconds: float = 0.0
    # Which provider was synced in this run.
    provider_slug: str = "insightx"

    def __int__(self) -> int:
        return self.updated

    def __eq__(self, other: Any) -> bool:
        if isinstance(other, int):
            return self.updated == other
        return super().__eq__(other)


def slugify(value: str) -> str:
    value = re.sub(r"[^a-zA-Z0-9]+", "-", value.lower()).strip("-")
    return value or "uncategorized"


# ---------------------------------------------------------------------------
# Override resolution — single source of truth for customer selling price
# ---------------------------------------------------------------------------

def resolve_final_price(product: Product) -> Decimal:
    """Return the effective customer selling price for a product.

    Resolution order:
      1. customer_price_override_egp (non-NULL)  → admin-defined price
      2. suggested_price (non-NULL)               → pricing-engine calculated price
      3. customer_price                           → legacy fallback

    This function is the SINGLE SOURCE OF TRUTH for the selling price. It is
    called by both the catalog sync and the checkout/order services.
    """
    if product.customer_price_override_egp is not None:
        return money(product.customer_price_override_egp)
    if product.suggested_price is not None:
        return money(product.suggested_price)
    return money(product.customer_price)


# ---------------------------------------------------------------------------
# Presentation reordering — stable availability partition over canonical order
# ---------------------------------------------------------------------------

def reorder_by_availability(
    products: list[Product],
    capacities: dict[int, ProductCapacity] | None = None,
) -> list[Product]:
    """Reorder products placing available items first while preserving relative mixed-catalog order.

    This is a stable, presentation-level partition over the existing canonical catalog order:
      1. Available (in-stock / purchasable) products first, in their relative canonical order.
      2. Unavailable (out-of-stock) products second, in their relative canonical order.

    Requirements:
      - O(N) time complexity.
      - Pure function: does NOT mutate the input list, does NOT mutate Product objects, does NOT write to DB.
      - Does NOT modify canonical `display_order`.
      - Preserves object identity and relative order within both groups.

    Availability resolution:
      - If `capacities` dict is supplied:
        - If `product.id in capacities`: available iff `capacities[product.id].available_quantity > 0`
          and `product.store_visible` and `product.is_active` and (for direct purchases) `product.availability`.
        - If `product.id not in capacities`: fails closed (treated as unavailable).
      - If `capacities` is None:
        - Direct purchases require `product.store_visible`, `product.is_active`, and `product.availability`.
        - `SUPPORT_ASSISTED` products use staff-controlled `support_purchase_status` instead of supplier availability.
    """
    if not products:
        return []

    def _is_available(product: Product) -> bool:
        if not product.store_visible or not product.is_active:
            return False
        if getattr(product, "purchase_mode", "DIRECT") == "SUPPORT_ASSISTED":
            manually_available = getattr(product, "support_purchase_status", "AVAILABLE") == "AVAILABLE"
            if capacities is not None:
                cap = capacities.get(product.id)
                return manually_available and cap is not None and cap.available_quantity > 0
            return manually_available
        if not product.availability:
            return False
        if capacities is not None:
            cap = capacities.get(product.id)
            if cap is None:
                return False
            return cap.available_quantity > 0
        return True

    available: list[Product] = []
    unavailable: list[Product] = []

    for product in products:
        if _is_available(product):
            available.append(product)
        else:
            unavailable.append(product)

    return available + unavailable


class CatalogService:
    def __init__(
        self,
        db: Session,
        supplier: SupplierProvider | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.db = db
        self.supplier = supplier
        self.settings = settings or Settings()

    @staticmethod
    def reorder_by_availability(
        products: list[Product],
        capacities: dict[int, ProductCapacity] | None = None,
    ) -> list[Product]:
        return reorder_by_availability(products, capacities)

    # ------------------------------------------------------------------
    # Effective pricing — always resolved from DB first
    # ------------------------------------------------------------------

    def _get_effective_pricing(self) -> EffectivePricing:
        return PricingSettingsService(self.db).get_effective(self.settings)

    def _gateway_fee_type(self, effective: EffectivePricing) -> str:
        return (
            GATEWAY_FEE_ESTIMATED
            if is_gateway_fee_configured(float(effective.gateway_fee_percent), self.settings.gateway_fee_fail_closed)
            else GATEWAY_FEE_UNKNOWN
        )

    # ------------------------------------------------------------------
    # Read helpers
    # ------------------------------------------------------------------

    def list_categories(self) -> list[Category]:
        return list(self.db.scalars(select(Category).where(Category.is_active.is_(True)).order_by(Category.name)))

    def list_products(self, category_id: int | None = None) -> list[Product]:
        query = select(Product).where(
            Product.is_active.is_(True),
            Product.store_visible.is_(True),
        ).order_by(Product.display_order.asc(), Product.id.asc())
        if category_id is not None:
            query = query.where(Product.category_id == category_id)
        return list(self.db.scalars(query))

    def list_reorderable_products(self, category_id: int | None = None) -> list[Product]:
        query = select(Product).where(
            Product.is_active.is_(True),
            Product.store_visible.is_(True),
        ).order_by(Product.display_order.asc(), Product.id.asc())
        if category_id is not None:
            query = query.where(Product.category_id == category_id)
        return list(self.db.scalars(query))

    def reorder_product(
        self,
        product_id: int,
        new_position: int,
        admin_telegram_id: int | None = None,
        provider_id: int | None = None,
    ) -> tuple[Product, list[Product]]:
        """Move a product to 1-based `new_position` among visible products.

        If `provider_id` is specified, reordering is scoped to products of that provider,
        preserving the relative display order slots of that provider.
        If `provider_id` is None, all visible products are reordered globally with gap=10.

        Returns (target_product, updated_products_list).
        """
        target = self.db.get(Product, product_id)
        if target is None:
            raise ValueError(f"Product {product_id} not found")

        if not target.store_visible or not target.is_active:
            raise ValueError("Only visible products can be reordered")

        # Load visible products in current display order (optionally scoped to provider_id)
        query = (
            select(Product)
            .where(Product.is_active.is_(True), Product.store_visible.is_(True))
        )
        if provider_id is not None:
            query = query.where(Product.provider_id == provider_id)

        products = list(
            self.db.scalars(
                query.order_by(Product.display_order.asc(), Product.id.asc())
            )
        )

        old_idx = None
        for idx, p in enumerate(products):
            if p.id == target.id:
                old_idx = idx
                break

        if old_idx is None:
            raise ValueError("Target product is not in visible products list")

        # Remove from current position
        products.pop(old_idx)

        # Clamp new_position between 1 and len(products) + 1
        target_idx = max(0, min(len(products), new_position - 1))
        products.insert(target_idx, target)

        if provider_id is None:
            # Global reordering: Renumber all visible products with gap of 10
            for idx, prod in enumerate(products):
                prod.display_order = (idx + 1) * 10
        else:
            # Provider-scoped reordering:
            # Check if existing orders are distinct and sorted
            existing_orders = [p.display_order for p in products]
            distinct_orders = sorted(set(existing_orders))
            if len(distinct_orders) == len(products):
                for idx, prod in enumerate(products):
                    prod.display_order = distinct_orders[idx]
            else:
                # Re-space this provider's display orders with gap of 10
                min_order = min((p.display_order for p in products if p.display_order > 0), default=0)
                if min_order <= 0:
                    base = (provider_id or 1) * 1000
                else:
                    base = min_order
                for idx, prod in enumerate(products):
                    prod.display_order = base + ((idx + 1) * 10)

        audit = AuditLog(
            actor_type="admin",
            actor_id=str(admin_telegram_id) if admin_telegram_id is not None else "system",
            event_type="PRODUCT_REORDERED",
            details={
                "product_id": target.id,
                "product_name": target.name,
                "provider_id": provider_id,
                "old_position": old_idx + 1,
                "new_position": target_idx + 1,
                "total_visible_products": len(products),
            },
        )
        self.db.add(audit)
        self.db.commit()
        return target, products

    def get_product(self, product_id: int) -> Product | None:
        return self.db.get(Product, product_id)

    # ------------------------------------------------------------------
    # Pricing breakdown helper (stateless, no DB write)
    # ------------------------------------------------------------------

    def _compute_breakdown(
        self,
        cost: Decimal,
        cost_usdt: Decimal | None,
        rate: Decimal | None,
        effective: EffectivePricing,
        gateway_fee_type: str,
        gateway_minimum: Decimal,
        rule: PricingRule | None = None,
    ) -> PriceBreakdown:
        # Product-level PricingRule takes precedence over global settings
        if rule is not None:
            rule_type = rule.markup_type
            rule_value = rule.markup_value
            fee_p = rule.payment_fee_percent
            reserve = rule.risk_reserve
            min_profit = rule.minimum_profit
        else:
            rule_type = effective.markup_type
            rule_value = effective.markup_value
            fee_p = effective.gateway_fee_percent
            reserve = effective.risk_reserve
            min_profit = effective.min_profit

        return calculate_price(
            supplier_cost=cost,
            markup_type=rule_type,
            markup_value=rule_value,
            payment_fee_percent=fee_p,
            risk_reserve=reserve,
            gateway_minimum=gateway_minimum,
            min_profit=min_profit,
            gateway_fee_type=gateway_fee_type,
            supplier_cost_usdt=cost_usdt,
            exchange_rate=rate,
        )

    # ------------------------------------------------------------------
    # Catalog sync
    # ------------------------------------------------------------------

    def _ensure_provider_row(self, provider_row: Provider | None) -> Provider:
        """Return the given provider_row, or auto-get/create the InsightX row.

        This is a backward-compatibility bridge so that existing callers that
        do not pass a provider_row continue to work as InsightX-only.
        """
        if provider_row is not None:
            return provider_row

        # Look up InsightX. If not present (e.g. fresh test DB), create it.
        row = self.db.scalar(select(Provider).where(Provider.slug == "insightx"))
        if row is None:
            row = Provider(
                id=1,
                slug="insightx",
                name="InsightX Store",
                is_active=True,
            )
            self.db.add(row)
            self.db.flush()
        return row

    def sync(self, provider_row: Provider | None = None) -> CatalogSyncResult:
        """Synchronize one provider's catalog from its supplier API.

        Args:
            provider_row: The Provider DB row to sync. When None, defaults
                to the InsightX provider (backward-compatible behavior).

        Returns:
            CatalogSyncResult describing what changed.

        Raises:
            CatalogSyncLockedError: If another sync is already running.
            ProviderContractError: If the supplier API returns unexpected data.
        """
        if not _catalog_sync_lock.acquire(blocking=False):
            raise CatalogSyncLockedError("Catalog sync is already running. Please wait for it to finish.")
        start_time = time.monotonic()
        try:
            effective = self._get_effective_pricing()
            gateway_fee_type = self._gateway_fee_type(effective)
            gateway_minimum = Decimal(str(self.settings.gateway_minimum_price_egp))

            prov = self._ensure_provider_row(provider_row)

            if self.supplier is None:
                if prov.slug == "insightx":
                    if not self.settings.supplier_is_configured():
                        raise ProviderNotConfigured("InsightX API key/base URL are not configured")
                    from ..providers.insightx import InsightXProvider
                    self.supplier = InsightXProvider(self.settings)
                elif prov.slug == "reseller":
                    if not self.settings.reseller_is_configured():
                        raise ProviderNotConfigured("Reseller API key/base URL are not configured")
                    from ..providers.reseller import ResellerAPIProvider
                    self.supplier = ResellerAPIProvider(self.settings)
                elif prov.slug in ("prodseller", "proseller"):
                    if not self.settings.prodseller_is_configured():
                        raise ProviderNotConfigured("ProdSeller API key/base URL are not configured")
                    from ..providers.prodseller import ProdSellerProvider
                    self.supplier = ProdSellerProvider(self.settings)
                else:
                    from ..providers.registry import get_supplier_provider
                    try:
                        self.supplier = get_supplier_provider(prov, self.settings)
                    except Exception as exc:
                        raise ProviderNotConfigured(f"No configured supplier for provider slug: {prov.slug!r}") from exc

            raw_products = self.supplier.get_products()
            fetched_count = len(raw_products)
            updated_count = 0
            saleable_count = 0
            unavailable_count = 0
            seen_supplier_ids: set[str] = set()

            for raw in raw_products:
                supplier_id = raw.get("supplier_product_id") or raw.get("id") or raw.get("product_id")
                name = raw.get("name") or raw.get("title")
                cost_value = raw.get("supplier_cost")
                if cost_value is None:
                    cost_value = raw.get("price_usdt") or raw.get("base_price_usdt") or raw.get("price") or raw.get("cost")
                if supplier_id is None or not name or cost_value is None:
                    raise ProviderContractError(f"[{prov.slug}] product needs id, name, and supplier cost fields")
                supplier_id = str(supplier_id)
                seen_supplier_ids.add(supplier_id)
                source_currency = str(raw.get("currency") or self.settings.default_currency).upper()
                source_cost = money(cost_value)

                # ---- Currency conversion per provider ----
                # InsightX: USDT prices converted via insightx_usdt_to_customer_rate.
                # ProdSeller: USDT prices converted via prodseller_usdt_to_customer_rate (or fallback to insightx_usdt_to_customer_rate).
                # Reseller API: RESELLER_NATIVE prices converted via reseller_api_unit_price_egp_rate.
                # If the required rate is 0 (unconfigured), the product is synced
                # but marked unavailable (fail-closed — same pattern as gateway fee).
                cost_usdt: Decimal | None = None
                rate: Decimal | None = None

                if source_currency == self.settings.default_currency:
                    cost = source_cost
                elif source_currency == "USDT":
                    effective_rate: Decimal | None = None
                    if prov.slug in ("prodseller", "proseller"):
                        if self.settings.prodseller_usdt_to_customer_rate > 0:
                            effective_rate = Decimal(str(self.settings.prodseller_usdt_to_customer_rate))
                        elif self.settings.insightx_usdt_to_customer_rate > 0:
                            effective_rate = Decimal(str(self.settings.insightx_usdt_to_customer_rate))
                    elif self.settings.insightx_usdt_to_customer_rate > 0:
                        effective_rate = Decimal(str(self.settings.insightx_usdt_to_customer_rate))

                    if effective_rate is not None and effective_rate > Decimal("0"):
                        cost = money(source_cost * effective_rate)
                        cost_usdt = source_cost
                        rate = effective_rate
                    elif prov.slug in ("prodseller", "proseller"):
                        # Rate not configured — fail-closed: sync product but mark unavailable.
                        cost = source_cost
                        cost_usdt = source_cost
                        rate = None
                        raw = {**raw, "availability": False, "_rate_unconfigured": True}
                    else:
                        # InsightX-specific: provide the exact env var name for actionability.
                        raise ProviderContractError(
                            f"Supplier price currency {source_currency} differs from customer currency "
                            f"{self.settings.default_currency}; "
                            "configure INSIGHTX_USDT_TO_CUSTOMER_RATE before catalog sync"
                        )
                elif source_currency == "RESELLER_NATIVE":
                    # Reseller API price — requires reseller_api_unit_price_egp_rate.
                    if self.settings.reseller_api_unit_price_egp_rate > 0:
                        rate_decimal = Decimal(str(self.settings.reseller_api_unit_price_egp_rate))
                        cost = money(source_cost * rate_decimal)
                        cost_usdt = source_cost
                        rate = rate_decimal
                    else:
                        # Rate not configured — sync the product but mark unavailable.
                        # The product becomes available once the admin configures
                        # RESELLER_API_UNIT_PRICE_EGP_RATE and re-runs sync.
                        cost = source_cost  # raw price stored as-is (informational)
                        cost_usdt = None
                        rate = None
                        # Force unavailable — overridden below, but set the flag now
                        # so that the pricing path below still runs (for suggested_price).
                        raw = {**raw, "availability": False, "_rate_unconfigured": True}
                else:
                    raise ProviderContractError(
                        f"[{prov.slug}] price currency {source_currency} differs from customer currency "
                        f"{self.settings.default_currency}; configure the appropriate exchange rate"
                    )


                category_name = str(raw.get("category") or raw.get("category_name") or "Digital Products")

                # ---- 1. Resource Product Staging (Source Data Layer) ----
                # Upsert into ResourceProduct table. This tracks the latest supplier/resource
                # state without touching the official customer-facing catalog.
                rp = self.db.scalar(
                    select(ResourceProduct).where(
                        ResourceProduct.provider_id == prov.id,
                        ResourceProduct.supplier_product_id == supplier_id,
                    )
                )
                available = bool(raw.get("availability", raw.get("available", True)))
                if raw.get("stock") is not None:
                    available = bool(available) and int(raw["stock"]) > 0
                if raw.get("_rate_unconfigured"):
                    available = False

                is_active_flag = bool(raw.get("is_active", True))
                now_utc = datetime.now(UTC)

                if rp is None:
                    rp = ResourceProduct(
                        provider_id=prov.id,
                        supplier_product_id=supplier_id,
                        name=str(name),
                        description=str(raw.get("description")) if raw.get("description") is not None else None,
                        category_name=category_name,
                        supplier_cost=cost,
                        supplier_cost_usdt=cost_usdt,
                        currency=source_currency,
                        raw_cost=source_cost,
                        availability=available,
                        is_active=is_active_flag,
                        duration=str(raw.get("duration")) if raw.get("duration") is not None else None,
                        delivery_type=str(raw.get("delivery_type")) if raw.get("delivery_type") is not None else None,
                        raw_metadata=raw,
                        last_synced_at=now_utc,
                    )
                    self.db.add(rp)
                    self.db.flush()
                else:
                    rp.name = str(name)
                    rp.description = str(raw.get("description")) if raw.get("description") is not None else None
                    rp.category_name = category_name
                    rp.supplier_cost = cost
                    rp.supplier_cost_usdt = cost_usdt
                    rp.currency = source_currency
                    rp.raw_cost = source_cost
                    rp.availability = available
                    rp.is_active = is_active_flag
                    rp.duration = str(raw.get("duration")) if raw.get("duration") is not None else None
                    rp.delivery_type = str(raw.get("delivery_type")) if raw.get("delivery_type") is not None else None
                    rp.raw_metadata = raw
                    rp.last_synced_at = now_utc

                # ---- 2. Official Product Lookup ----
                product = self.db.scalar(
                    select(Product).where(
                        Product.provider_id == prov.id,
                        Product.supplier_product_id == supplier_id,
                    )
                )
                if product is not None and rp.product_id != product.id:
                    rp.product_id = product.id

                # Pricing calculation from pricing engine
                rule = None
                if product is not None:
                    rule = self.db.scalar(
                        select(PricingRule).where(
                            PricingRule.is_active.is_(True),
                            (PricingRule.product_id == product.id) | (PricingRule.category_id == product.category_id),
                        ).order_by(PricingRule.product_id.desc())
                    )
                if rule is None and effective.markup_value <= 0:
                    raise ProviderContractError("Pricing is not configured; refusing to sell at supplier cost")

                breakdown = self._compute_breakdown(
                    cost, cost_usdt, rate, effective, gateway_fee_type, gateway_minimum, rule
                )
                proposed_suggested = breakdown.customer_price
                proposed_available = available and (gateway_fee_type != GATEWAY_FEE_UNKNOWN) and breakdown.is_profitable

                # ---- 3. Change Detection & Staging in CatalogChange ----
                if product is None:
                    # New Product: do NOT create official Product. Stage for admin review.
                    pending_new = self.db.scalar(
                        select(CatalogChange).where(
                            CatalogChange.provider_id == prov.id,
                            CatalogChange.supplier_product_id == supplier_id,
                            CatalogChange.change_type == "NEW_PRODUCT",
                            CatalogChange.status == "PENDING",
                        )
                    )
                    proposed_data = {
                        "name": str(raw.get("display_name") or name),
                        "description": str(raw.get("description")) if raw.get("description") is not None else None,
                        "category_name": category_name,
                        "supplier_cost": str(cost),
                        "supplier_cost_usdt": str(cost_usdt) if cost_usdt is not None else None,
                        "customer_price": str(proposed_suggested),
                        "suggested_price": str(proposed_suggested),
                        "currency": self.settings.default_currency,
                        "availability": proposed_available,
                        "product_type": raw.get("reseller_product_type") or raw.get("product_type"),
                        "hidden_from_store": bool(raw.get("hidden_from_store")),
                        "duration": str(raw.get("duration")) if raw.get("duration") is not None else None,
                        "delivery_type": str(raw.get("delivery_type")) if raw.get("delivery_type") is not None else None,
                        "product_metadata": {
                            "supplier_raw": raw,
                            "supplier_currency": source_currency,
                            "supplier_source_cost": str(source_cost),
                            "supplier_source_cost_usdt": str(cost_usdt) if cost_usdt is not None else None,
                            "exchange_rate_at_sync": str(rate) if rate is not None else None,
                            "gateway_fee_type_at_sync": gateway_fee_type,
                            "provider_slug": prov.slug,
                        },
                    }
                    if pending_new is None:
                        pending_new = CatalogChange(
                            provider_id=prov.id,
                            supplier_product_id=supplier_id,
                            change_type="NEW_PRODUCT",
                            status="PENDING",
                            current_data={},
                            proposed_data=proposed_data,
                        )
                        self.db.add(pending_new)
                    else:
                        pending_new.proposed_data = proposed_data
                        pending_new.updated_at = now_utc
                else:
                    # Existing Product: Detect price, metadata, or disablement changes.
                    # Official Product remains UNTOUCHED until admin approves.
                    cost_changed = (product.supplier_cost != cost)
                    suggested_changed = (
                        (product.suggested_price is not None and product.suggested_price != proposed_suggested)
                        or (product.suggested_price is None and product.customer_price != proposed_suggested)
                    )

                    if cost_changed or suggested_changed:
                        pending_price = self.db.scalar(
                            select(CatalogChange).where(
                                CatalogChange.provider_id == prov.id,
                                CatalogChange.supplier_product_id == supplier_id,
                                CatalogChange.change_type == "PRICE_CHANGE",
                                CatalogChange.status == "PENDING",
                            )
                        )
                        proposed_price = {
                            "supplier_cost": str(cost),
                            "customer_price": str(proposed_suggested),
                            "suggested_price": str(proposed_suggested),
                            "currency": self.settings.default_currency,
                            "availability": proposed_available,
                        }
                        current_price = {
                            "supplier_cost": str(product.supplier_cost),
                            "customer_price": str(product.customer_price),
                            "suggested_price": str(product.suggested_price) if product.suggested_price is not None else None,
                            "currency": product.currency,
                        }
                        if pending_price is None:
                            pending_price = CatalogChange(
                                provider_id=prov.id,
                                product_id=product.id,
                                supplier_product_id=supplier_id,
                                change_type="PRICE_CHANGE",
                                status="PENDING",
                                current_data=current_price,
                                proposed_data=proposed_price,
                            )
                            self.db.add(pending_price)
                        else:
                            pending_price.proposed_data = proposed_price
                            pending_price.updated_at = now_utc

                    # Metadata check
                    raw_display_name = str(raw.get("display_name") or name)
                    raw_description = str(raw.get("description")) if raw.get("description") is not None else None
                    raw_duration = str(raw.get("duration")) if raw.get("duration") is not None else None
                    raw_delivery = str(raw.get("delivery_type")) if raw.get("delivery_type") is not None else None

                    meta_changed = (
                        product.name != raw_display_name
                        or product.description != raw_description
                        or product.duration != raw_duration
                        or product.delivery_type != raw_delivery
                    )
                    if meta_changed:
                        pending_update = self.db.scalar(
                            select(CatalogChange).where(
                                CatalogChange.provider_id == prov.id,
                                CatalogChange.supplier_product_id == supplier_id,
                                CatalogChange.change_type == "PRODUCT_UPDATE",
                                CatalogChange.status == "PENDING",
                            )
                        )
                        proposed_meta = {
                            "name": raw_display_name,
                            "description": raw_description,
                            "duration": raw_duration,
                            "delivery_type": raw_delivery,
                        }
                        current_meta = {
                            "name": product.name,
                            "description": product.description,
                            "duration": product.duration,
                            "delivery_type": product.delivery_type,
                        }
                        if pending_update is None:
                            pending_update = CatalogChange(
                                provider_id=prov.id,
                                product_id=product.id,
                                supplier_product_id=supplier_id,
                                change_type="PRODUCT_UPDATE",
                                status="PENDING",
                                current_data=current_meta,
                                proposed_data=proposed_meta,
                            )
                            self.db.add(pending_update)
                        else:
                            pending_update.proposed_data = proposed_meta
                            pending_update.updated_at = now_utc

                    # Disable check
                    if not is_active_flag and product.is_active:
                        pending_dis = self.db.scalar(
                            select(CatalogChange).where(
                                CatalogChange.provider_id == prov.id,
                                CatalogChange.supplier_product_id == supplier_id,
                                CatalogChange.change_type == "PRODUCT_DISABLE",
                                CatalogChange.status == "PENDING",
                            )
                        )
                        if pending_dis is None:
                            pending_dis = CatalogChange(
                                provider_id=prov.id,
                                product_id=product.id,
                                supplier_product_id=supplier_id,
                                change_type="PRODUCT_DISABLE",
                                status="PENDING",
                                current_data={"is_active": True},
                                proposed_data={"is_active": False},
                            )
                            self.db.add(pending_dis)

                updated_count += 1
                if proposed_available:
                    saleable_count += 1
                else:
                    unavailable_count += 1

            # Products omitted from a successfully fetched non-empty catalog are no
            # longer available from this provider. Keep the resource row so a later
            # sync can restore availability if the provider lists the product again.
            if seen_supplier_ids:
                missing_resources = db.scalars(
                    select(ResourceProduct).where(
                        ResourceProduct.provider_id == prov.id,
                        ResourceProduct.availability.is_(True),
                        ResourceProduct.supplier_product_id.not_in(seen_supplier_ids),
                    )
                )
                for resource in missing_resources:
                    resource.availability = False
                    missing_metadata = dict(resource.raw_metadata) if isinstance(resource.raw_metadata, dict) else {}
                    missing_metadata["_catalog_sync_missing"] = True
                    resource.raw_metadata = missing_metadata

            # GAP-11: Always stamp the Provider row with the sync time so the admin
            # dashboard shows an accurate "last synced" timestamp even when
            # zero products changed.
            prov.last_synced_at = datetime.now(UTC)
            self.db.commit()
            duration = time.monotonic() - start_time
            return CatalogSyncResult(
                fetched=fetched_count,
                updated=updated_count,
                saleable=saleable_count,
                unavailable=unavailable_count,
                markup_value=effective.markup_value,
                markup_type=effective.markup_type,
                min_profit_egp=effective.min_profit,
                gateway_fee_percent=effective.gateway_fee_percent,
                risk_reserve_egp=effective.risk_reserve,
                duration_seconds=round(duration, 2),
                provider_slug=prov.slug,
            )
        finally:
            _catalog_sync_lock.release()

    # ------------------------------------------------------------------
    # Admin override management
    # ------------------------------------------------------------------

    def _validate_override_price(
        self,
        override_price: Decimal,
        supplier_cost: Decimal,
        effective: EffectivePricing,
        gateway_fee_type: str,
        gateway_minimum: Decimal,
        rule: PricingRule | None = None,
    ) -> PriceBreakdown | None:
        """Validate an override price against profitability and gateway floor.

        Returns PriceBreakdown if the override is safe, None otherwise.
        """
        fee_p = rule.payment_fee_percent if rule else effective.gateway_fee_percent
        reserve = rule.risk_reserve if rule else effective.risk_reserve
        min_profit = rule.minimum_profit if rule else effective.min_profit

        if override_price < gateway_minimum:
            return None

        gateway_fee_egp = money(override_price * fee_p / Decimal("100"))
        profit = calculate_profit(override_price, supplier_cost, gateway_fee_egp, reserve)
        if profit < min_profit:
            return None

        return PriceBreakdown(
            supplier_cost=supplier_cost,
            supplier_cost_usdt=None,
            exchange_rate=None,
            payment_fee=gateway_fee_egp,
            gateway_fee_type=gateway_fee_type,
            risk_reserve=reserve,
            desired_margin=override_price - supplier_cost - gateway_fee_egp - reserve,
            minimum_profitable_price=supplier_cost + gateway_fee_egp + reserve + min_profit,
            customer_price=override_price,
            gateway_minimum=gateway_minimum,
            actual_profit=profit,
            is_profitable=True,
            min_profit_required=min_profit,
        )

    def set_price_override(self, product_id: int, override_price: Decimal) -> tuple[Product, PriceBreakdown]:
        """Set an admin price override for a product.

        Validates using the current effective pricing settings (DB or .env).
        Raises ValueError if the override is unprofitable or below gateway minimum.
        """
        product = self.db.get(Product, product_id)
        if product is None:
            raise ValueError(f"Product {product_id} not found")

        effective = self._get_effective_pricing()
        gateway_fee_type = self._gateway_fee_type(effective)
        gateway_minimum = Decimal(str(self.settings.gateway_minimum_price_egp))

        if gateway_fee_type == GATEWAY_FEE_UNKNOWN:
            raise ValueError("Cannot set price override: payment gateway fee is not configured")

        rule = self.db.scalar(
            select(PricingRule).where(
                PricingRule.is_active.is_(True),
                PricingRule.product_id == product_id,
            )
        )

        breakdown = self._validate_override_price(
            override_price=money(override_price),
            supplier_cost=product.supplier_cost,
            effective=effective,
            gateway_fee_type=gateway_fee_type,
            gateway_minimum=gateway_minimum,
            rule=rule,
        )
        if breakdown is None:
            min_p = effective.min_profit
            raise ValueError(
                f"Override price {override_price} EGP is unprofitable or below the gateway minimum. "
                f"Minimum gateway price: {gateway_minimum} EGP. "
                f"Minimum required profit: {min_p} EGP. "
                f"Supplier cost: {product.supplier_cost} EGP."
            )

        product.customer_price_override_egp = money(override_price)
        product.customer_price = money(override_price)
        self.db.commit()
        return product, breakdown

    def clear_price_override(self, product_id: int) -> Product:
        """Clear an admin price override, reverting to the calculated (suggested) price."""
        product = self.db.get(Product, product_id)
        if product is None:
            raise ValueError(f"Product {product_id} not found")

        product.customer_price_override_egp = None
        if product.suggested_price is not None:
            product.customer_price = money(product.suggested_price)
        self.db.commit()
        return product

    def get_price_breakdown_for_admin(self, product_id: int) -> dict:
        """Return a complete admin pricing breakdown for a product.

        ADMIN-ONLY — never expose supplier cost or profit to customers.
        """
        product = self.db.get(Product, product_id)
        if product is None:
            raise ValueError(f"Product {product_id} not found")

        effective = self._get_effective_pricing()
        gateway_fee_type = self._gateway_fee_type(effective)
        fee_percent = effective.gateway_fee_percent
        reserve = effective.risk_reserve
        min_profit = effective.min_profit
        gateway_minimum = Decimal(str(self.settings.gateway_minimum_price_egp))

        final_price = resolve_final_price(product)
        gateway_fee = money(final_price * fee_percent / Decimal("100"))
        profit = calculate_profit(final_price, product.supplier_cost, gateway_fee, reserve)
        margin_pct = (profit / product.supplier_cost * 100) if product.supplier_cost > 0 else Decimal("0")

        return {
            "product_id": product.id,
            "product_name": product.name,
            "supplier_cost_egp": product.supplier_cost,
            "suggested_price_egp": product.suggested_price,
            "override_price_egp": product.customer_price_override_egp,
            "final_customer_price_egp": final_price,
            "estimated_gateway_fee_egp": gateway_fee,
            "gateway_fee_type": gateway_fee_type,
            "risk_reserve_egp": reserve,
            "expected_profit_egp": profit,
            "profit_margin_pct": money(margin_pct),
            "min_profit_required_egp": min_profit,
            "is_profitable": profit >= min_profit,
            "override_active": product.customer_price_override_egp is not None,
            "store_visible": product.store_visible,
            "supplier_available": product.availability,
            "manual_usdt_price": product.manual_usdt_price,
        }

    def set_product_visibility(
        self, product_id: int, visible: bool, admin_telegram_id: int | None = None
    ) -> tuple[Product, bool]:
        """Set manual store visibility for a product and emit an AuditLog entry.

        Returns (product, changed) where changed is False if visibility was already matching.
        """
        product = self.db.get(Product, product_id)
        if product is None:
            raise ValueError(f"Product {product_id} not found")

        previous_visibility = product.store_visible
        if previous_visibility == visible:
            return product, False

        product.store_visible = visible
        audit = AuditLog(
            actor_type="admin",
            actor_id=str(admin_telegram_id) if admin_telegram_id is not None else "system",
            event_type="PRODUCT_SHOWN" if visible else "PRODUCT_HIDDEN",
            details={
                "product_id": product.id,
                "product_name": product.name,
                "previous_visibility": previous_visibility,
                "new_visibility": visible,
            },
        )
        self.db.add(audit)
        self.db.commit()
        return product, True

    # ------------------------------------------------------------------
    # Product Rename / Custom Name Overrides
    # ------------------------------------------------------------------

    def rename_product(
        self,
        product_id: int,
        new_name: str,
        admin_telegram_id: int | None = None,
    ) -> Product:
        """Set an admin custom presentation name for a product.

        Validation rules:
        - Must be a non-empty string.
        - Whitespace-only input is rejected with ValueError.
        - Leading/trailing whitespace is stripped; internal whitespace and unicode/emoji are preserved.
        - Maximum length is 255 characters.
        - Never modifies canonical supplier `product.name`.
        - Atomically writes AuditLog with event_type="PRODUCT_NAME_UPDATED".
        """
        if not isinstance(new_name, str):
            raise ValueError("Product name must be a string")
        clean_name = new_name.strip()
        if not clean_name:
            raise ValueError("Product name cannot be empty or whitespace-only")
        if len(clean_name) > 255:
            raise ValueError(f"Product name exceeds maximum length of 255 characters (got {len(clean_name)})")

        product = self.db.get(Product, product_id)
        if product is None:
            raise ValueError(f"Product {product_id} not found")

        old_custom_name = product.custom_name
        product.custom_name = clean_name

        audit = AuditLog(
            actor_type="admin",
            actor_id=str(admin_telegram_id) if admin_telegram_id is not None else "system",
            event_type="PRODUCT_NAME_UPDATED",
            details={
                "product_id": product.id,
                "default_name": product.name,
                "old_custom_name": old_custom_name,
                "new_custom_name": clean_name,
            },
        )
        self.db.add(audit)
        self.db.commit()
        return product

    def reset_product_name(
        self,
        product_id: int,
        admin_telegram_id: int | None = None,
    ) -> Product:
        """Reset a product's custom presentation name back to canonical default (NULL).

        Invariants:
        - Sets `product.custom_name = None`.
        - Does NOT copy `product.name` into `custom_name`.
        - `product.display_name` immediately evaluates to canonical `product.name`.
        - Atomically writes AuditLog with event_type="PRODUCT_NAME_RESET".
        """
        product = self.db.get(Product, product_id)
        if product is None:
            raise ValueError(f"Product {product_id} not found")

        old_custom_name = product.custom_name
        product.custom_name = None

        audit = AuditLog(
            actor_type="admin",
            actor_id=str(admin_telegram_id) if admin_telegram_id is not None else "system",
            event_type="PRODUCT_NAME_RESET",
            details={
                "product_id": product.id,
                "default_name": product.name,
                "old_custom_name": old_custom_name,
            },
        )
        self.db.add(audit)
        self.db.commit()
        return product

    # ------------------------------------------------------------------
    # Deprecated — use set_price_override() for new code
    # ------------------------------------------------------------------

    def set_manual_price(self, product_id: int, price: Decimal) -> Product:
        product = self.db.get(Product, product_id)
        if product is None:
            raise ValueError("Product not found")
        product.customer_price = money(price)
        product.product_metadata = {**(product.product_metadata or {}), "manual_price_override": True}
        self.db.commit()
        return product
