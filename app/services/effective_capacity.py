"""app/services/effective_capacity.py — Funding-Aware Effective Capacity Service.

Coordinates SupplierCapacityService (supplier/stock side) and FundingService
(financial side) to compute the true effective purchasable quantity:

    effective_stock = MIN(supplier_capacity, financial_capacity)

Design principles:
  - SupplierCapacityService is the ONLY authority on supplier/stock capacity.
    It is not replaced or bypassed by this service.
  - FundingService is the ONLY authority on financial capacity.
  - EffectiveCapacityService only READS — it NEVER creates financial reservations.
  - Supplier trust and financial trust are SEPARATE domains. An untrusted
    financial state does NOT inherit trust from a healthy supplier snapshot.
  - BINANCE_JIT: financial capacity = 0, is_trusted = False (Phase 3 boundary).
    This will be replaced in Phase 4 with real BinanceBalanceService calls.
  - PROVIDER_WALLET: financial capacity = floor(wallet_balance / unit_cost).
    Numerically equivalent to existing SupplierCapacityService result, but
    the two dimensions (supplier stock vs wallet balance) are kept semantically
    separate.
  - No Binance API calls are made by this service.
  - No financial_reservations rows are created by this service.

Reason codes (internal only, never exposed to customers):
  SUPPLIER_CAPACITY_ZERO      — supplier stock is zero or not available
  SUPPLIER_UNAVAILABLE        — supplier API unreachable / outage (fail-closed)
  FINANCIAL_CAPACITY_ZERO     — financial capacity is zero
  FUNDING_MODE_UNAVAILABLE    — BINANCE_JIT not eligible (no binance_uid etc.)
  FUNDING_CAPACITY_UNTRUSTED  — financial capacity is_trusted=False
  OK                          — purchasable
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..config import Settings
    from ..models import Product
    from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Reason codes — internal diagnostics, never exposed to customers
# ---------------------------------------------------------------------------

REASON_OK = "OK"
REASON_SUPPLIER_CAPACITY_ZERO = "SUPPLIER_CAPACITY_ZERO"
REASON_SUPPLIER_UNAVAILABLE = "SUPPLIER_UNAVAILABLE"
REASON_FINANCIAL_CAPACITY_ZERO = "FINANCIAL_CAPACITY_ZERO"
REASON_FUNDING_MODE_UNAVAILABLE = "FUNDING_MODE_UNAVAILABLE"
REASON_FUNDING_CAPACITY_UNTRUSTED = "FUNDING_CAPACITY_UNTRUSTED"


# ---------------------------------------------------------------------------
# Result dataclass
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EffectiveCapacity:
    """Full effective-capacity result for a product under the current funding mode.

    Supplier and financial dimensions are kept SEPARATE so that callers can
    distinguish the root cause of zero capacity.

    Customer-facing surface:
        effective_quantity → available_quantity shown to customers
        is_purchasable     → whether the product can be ordered right now

    Admin/diagnostic surface:
        supplier_capacity  → raw supplier stock/capacity constraint
        financial_capacity → financial wallet/pool capacity constraint
        supplier_reason    → why supplier side is blocked (if applicable)
        financial_reason   → why financial side is blocked (if applicable)
        effective_reason   → combined structured reason code (REASON_* constant)

    IMPORTANT: Do NOT expose balance amounts, reservation totals, or financial
    calculation details to customers via any customer-facing API.
    """

    product_id: int
    product_name: str
    supplier_product_id: str | None
    funding_mode: str

    # Supplier side — from SupplierCapacityService
    supplier_stock: int | None           # raw stock from supplier (None = unlimited)
    supplier_available: bool             # supplier reports product as available
    supplier_capacity: int               # purchasable units from supplier side alone
    supplier_cost_usdt: Decimal | None   # unit acquisition cost in USDT

    # Financial side — from FundingService
    # For PROVIDER_WALLET: floor(wallet_balance_usdt / unit_cost)
    # For BINANCE_JIT Phase 3: always 0 (no verified balance yet)
    financial_capacity: int
    financial_trusted: bool              # False for BINANCE_JIT in Phase 3

    # Combined effective result
    effective_quantity: int              # MIN(supplier_capacity, financial_capacity)
    is_purchasable: bool

    # Diagnostic reason codes (internal only)
    supplier_reason: str | None          # e.g. SUPPLIER_UNAVAILABLE
    financial_reason: str | None         # e.g. FINANCIAL_CAPACITY_ZERO
    effective_reason: str                # top-level combined reason code


# ---------------------------------------------------------------------------
# Batch result wrapper (mirrors SupplierCapacityService.get_category_capacities)
# ---------------------------------------------------------------------------


@dataclass
class EffectiveCapacityBatch:
    """Results for multiple products indexed by product_id."""
    capacities: dict[int, EffectiveCapacity]

    def get(self, product_id: int) -> EffectiveCapacity | None:
        return self.capacities.get(product_id)


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


class EffectiveCapacityService:
    """Coordinates SupplierCapacityService and FundingService for effective inventory.

    Usage:
        svc = EffectiveCapacityService(db, settings)
        cap = svc.get_effective_capacity(product, quantity=1, live=False)

    Or for bulk:
        batch = svc.get_effective_capacities(products)

    INVARIANT: This service NEVER creates a FinancialReservation.
    INVARIANT: This service NEVER calls Binance APIs.
    INVARIANT: Supplier trust and financial trust are independent.
    """

    def __init__(self, db: "Session", settings: "Settings") -> None:
        self._db = db
        self._settings = settings

    def get_effective_capacity(
        self,
        product: "Product",
        quantity: int = 1,
        *,
        live: bool = False,
        allow_hidden: bool = False,
    ) -> EffectiveCapacity:
        """Compute effective purchasable capacity for a single product.

        Args:
            product:   The product to check.
            quantity:  Number of units being considered (affects is_sufficient check).
            live:      If True, bypass snapshot cache for a fresh read.
                       Required for checkout preflight. Must NOT be True during
                       catalog browsing (too expensive for bulk calls).
            allow_hidden: If True, do not penalize store_visible=False (used for routed child products).

        Returns:
            EffectiveCapacity with all fields populated.

        This method NEVER creates a financial reservation.
        """
        if getattr(product, "is_master", False):
            from .product_routing import ProductRoutingService
            routing_svc = ProductRoutingService(self._db, self._settings)
            return routing_svc.get_master_capacity(product, quantity=quantity, live=live)

        if getattr(product, "fulfillment_source", "SUPPLIER") == "OWN_STOCK":
            from .own_stock import available_stock_count

            available = available_stock_count(self._db, product.id)
            enough = available >= max(1, quantity)
            reason = None if enough else REASON_SUPPLIER_CAPACITY_ZERO
            return EffectiveCapacity(
                product_id=product.id,
                product_name=product.display_name,
                supplier_product_id=product.supplier_product_id,
                funding_mode="OWN_STOCK",
                supplier_stock=available,
                supplier_available=available > 0,
                supplier_capacity=available,
                supplier_cost_usdt=None,
                financial_capacity=available,
                financial_trusted=True,
                effective_quantity=available,
                is_purchasable=enough,
                supplier_reason=reason,
                financial_reason=None,
                effective_reason=REASON_OK if enough else REASON_SUPPLIER_CAPACITY_ZERO,
            )

        from ..state_machine import FundingMode
        from .capacity import SupplierCapacityService
        from .funding.factory import resolve_funding_service

        is_child = (
            allow_hidden
            or getattr(product, "_is_routing_child", False)
            or (getattr(product, "parent_routing_rule", None) is not None)
        )

        # -------------------------------------------------------------------
        # Step 1: Supplier side — verified stock/availability from provider API
        # -------------------------------------------------------------------
        capacity_svc = SupplierCapacityService(self._db, self._settings)
        supplier_cap = capacity_svc.get_product_capacity(product, live=live, allow_hidden=is_child)

        # Derive structured supplier capacity for the MIN formula.
        # supplier_stock: None = unlimited (stock not tracked); >= 0 = finite.
        supplier_stock = supplier_cap.supplier_stock
        supplier_available = supplier_cap.supplier_available

        # Supplier capacity units = how many units the supplier can provide.
        # When stock is None (unlimited), supplier capacity is "unbounded" —
        # represented as a large sentinel for the MIN operation.
        _UNBOUNDED = 2_000_000_000  # sentinel for "no stock limit"
        if not supplier_available:
            supplier_capacity_units = 0
            supplier_reason = REASON_SUPPLIER_UNAVAILABLE if not supplier_cap.is_purchasable and supplier_cap.balance_usdt == Decimal("0") and supplier_cap.balance_capacity == 0 else REASON_SUPPLIER_CAPACITY_ZERO
        elif supplier_stock is not None and supplier_stock <= 0:
            supplier_capacity_units = 0
            supplier_reason = REASON_SUPPLIER_CAPACITY_ZERO
        elif supplier_stock is None:
            supplier_capacity_units = _UNBOUNDED
            supplier_reason = None
        else:
            supplier_capacity_units = max(0, supplier_stock)
            supplier_reason = None if supplier_capacity_units > 0 else REASON_SUPPLIER_CAPACITY_ZERO

        # -------------------------------------------------------------------
        # Step 2: Financial side — from FundingService (wallet or JIT)
        # -------------------------------------------------------------------
        funding_svc = resolve_funding_service(self._db, self._settings)
        effective_mode = funding_svc.get_effective_mode(product)
        funding_result = funding_svc.check_capacity(product, quantity, live=live)

        # Compute financial capacity in purchasable units.
        # PROVIDER_WALLET: floor(available_usdt / cost)
        # BINANCE_JIT Phase 3: always 0 (stub fails closed)
        cost = supplier_cap.supplier_cost_usdt
        funding_mode_str = effective_mode.mode

        if funding_mode_str == FundingMode.BINANCE_JIT.value:
            # Phase 3: no verified Binance balance → 0, not trusted
            financial_capacity_units = 0
            financial_trusted = False
            if not effective_mode.is_jit_eligible:
                financial_reason = REASON_FUNDING_MODE_UNAVAILABLE
            else:
                financial_reason = REASON_FUNDING_CAPACITY_UNTRUSTED
        else:
            # PROVIDER_WALLET: financial capacity = floor(wallet_balance / cost)
            financial_trusted = funding_result.is_trusted
            if not financial_trusted:
                financial_capacity_units = 0
                financial_reason = REASON_FUNDING_CAPACITY_UNTRUSTED
            elif funding_result.available_usdt <= Decimal("0"):
                financial_capacity_units = 0
                financial_reason = REASON_FINANCIAL_CAPACITY_ZERO
            elif cost and cost > Decimal("0"):
                # Use balance_capacity from ProductCapacity (already computed as floor(balance/cost))
                financial_capacity_units = supplier_cap.balance_capacity
                financial_reason = None if financial_capacity_units > 0 else REASON_FINANCIAL_CAPACITY_ZERO
            else:
                financial_capacity_units = 0
                financial_reason = REASON_FINANCIAL_CAPACITY_ZERO

        # -------------------------------------------------------------------
        # Step 3: Effective capacity = MIN(supplier, financial)
        # -------------------------------------------------------------------
        effective_quantity = min(supplier_capacity_units, financial_capacity_units)
        # Clamp the sentinel back to a reasonable value for external consumers
        if effective_quantity == _UNBOUNDED:
            effective_quantity = financial_capacity_units  # stock-unlimited → financial bounds it

        is_purchasable = effective_quantity > 0 and bool(
            (product.store_visible or is_child) and product.is_active
        )

        # Determine combined effective_reason
        if not is_purchasable:
            if financial_reason in (REASON_FUNDING_CAPACITY_UNTRUSTED, REASON_FUNDING_MODE_UNAVAILABLE,
                                    REASON_FINANCIAL_CAPACITY_ZERO):
                effective_reason = financial_reason
            elif supplier_reason == REASON_SUPPLIER_UNAVAILABLE:
                effective_reason = REASON_SUPPLIER_UNAVAILABLE
            else:
                effective_reason = supplier_reason or financial_reason or REASON_SUPPLIER_CAPACITY_ZERO
        else:
            effective_reason = REASON_OK

        result = EffectiveCapacity(
            product_id=product.id,
            product_name=product.name,
            supplier_product_id=product.supplier_product_id,
            funding_mode=funding_mode_str,
            supplier_stock=supplier_stock,
            supplier_available=supplier_available,
            supplier_capacity=min(supplier_capacity_units, _UNBOUNDED - 1),
            supplier_cost_usdt=cost,
            financial_capacity=financial_capacity_units,
            financial_trusted=financial_trusted,
            effective_quantity=effective_quantity,
            is_purchasable=is_purchasable,
            supplier_reason=supplier_reason,
            financial_reason=financial_reason,
            effective_reason=effective_reason,
        )

        logger.info(
            "EFFECTIVE_CAPACITY product=%r supplier_capacity=%s financial_capacity=%s "
            "effective=%s purchasable=%s funding_mode=%s reason=%s",
            product.name,
            supplier_capacity_units if supplier_capacity_units < _UNBOUNDED else "unlimited",
            financial_capacity_units,
            effective_quantity,
            is_purchasable,
            funding_mode_str,
            effective_reason,
        )
        return result

    def get_effective_capacities(
        self,
        products: "list[Product]",
        *,
        live: bool = False,
    ) -> "dict[int, EffectiveCapacity]":
        """Compute effective capacity for all products in a list.

        Fetches ONE supplier snapshot per provider and ONE funding mode read.
        No reservation side effects.

        Returns dict keyed by product_id.
        """
        if not products:
            return {}
        capacities: dict[int, EffectiveCapacity] = {}
        for product in products:
            try:
                capacities[product.id] = self.get_effective_capacity(product, live=live)
            except Exception:
                logger.exception(
                    "effective_capacity_error product_id=%s", product.id
                )
                # Fail closed: treat as zero capacity on unexpected error
                from ..state_machine import FundingMode
                capacities[product.id] = EffectiveCapacity(
                    product_id=product.id,
                    product_name=product.name,
                    supplier_product_id=product.supplier_product_id,
                    funding_mode=FundingMode.PROVIDER_WALLET.value,
                    supplier_stock=0,
                    supplier_available=False,
                    supplier_capacity=0,
                    supplier_cost_usdt=None,
                    financial_capacity=0,
                    financial_trusted=False,
                    effective_quantity=0,
                    is_purchasable=False,
                    supplier_reason=REASON_SUPPLIER_UNAVAILABLE,
                    financial_reason=None,
                    effective_reason=REASON_SUPPLIER_UNAVAILABLE,
                )
        return capacities
