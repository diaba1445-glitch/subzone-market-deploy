"""app/services/funding/provider_wallet.py — PROVIDER_WALLET funding implementation.

This is the existing production funding mode.  All logic is a passthrough
to the existing SupplierCapacityService.  This wrapper exists to satisfy
the FundingService protocol so that PROVIDER_WALLET and BINANCE_JIT can
be treated uniformly by callers.

INVARIANT: This class MUST NOT alter existing capacity calculation behavior
in any way.  It is a pure delegation wrapper.  The actual capacity logic
lives in SupplierCapacityService and is not touched by Phase 1.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from ...state_machine import FundingMode
from .base import EffectiveFundingMode, FundingCapacityResult

if TYPE_CHECKING:
    from ...config import Settings
    from ...models import Product
    from sqlalchemy.orm import Session


class ProviderWalletFunding:
    """Funding service for PROVIDER_WALLET mode.

    Wraps existing SupplierCapacityService behavior.  Returns a
    FundingCapacityResult that reflects the provider's live wallet balance.

    Phase 1: check_capacity() is a passthrough stub.
    Phase 3: Will delegate to the updated SupplierCapacityService.
    """

    def __init__(self, db: "Session", settings: "Settings") -> None:
        self._db = db
        self._settings = settings

    def get_effective_mode(self, product: "Product") -> EffectiveFundingMode:
        """Always returns PROVIDER_WALLET for this implementation."""
        provider_slug = product.provider.slug if product.provider else "unknown"
        return EffectiveFundingMode(
            mode=FundingMode.PROVIDER_WALLET.value,
            provider_slug=provider_slug,
            is_jit_eligible=False,
            binance_uid=None,
            reason="Provider wallet funding (existing behavior).",
        )

    def check_capacity(
        self,
        product: "Product",
        quantity: int,
        *,
        live: bool = False,
    ) -> FundingCapacityResult:
        """Delegates to SupplierCapacityService for PROVIDER_WALLET financial capacity.

        Phase 3 implementation (replaces Phase 1 passthrough sentinel).

        Financial capacity for PROVIDER_WALLET is derived from the verified
        provider wallet balance:

            financial_capacity_units = floor(wallet_balance_usdt / supplier_cost_usdt)

        This is the FINANCIAL side only.  The SUPPLIER side (stock constraint) is
        handled separately by EffectiveCapacityService which computes:

            effective = MIN(supplier_capacity, financial_capacity)

        Trust semantics:
            is_trusted = True  if the capacity snapshot is healthy and verified.
            is_trusted = False if the snapshot represents an outage/unreachable state.
            When is_trusted=False and the system is fail-closed, the order must be blocked.

        IMPORTANT: this method does NOT set is_trusted based on supplier_available.
        Supplier availability and financial trust are separate domains.
        """
        from ..capacity import SupplierCapacityService

        svc = SupplierCapacityService(self._db, self._settings)

        # Fetch (or refresh) the product capacity.  The snapshot is cached;
        # subsequent calls to get_capacity_snapshot() use the cached result.
        cap = svc.get_product_capacity(product, live=live)

        # Obtain snapshot trust independently — DO NOT derive from supplier_available.
        slug = svc._resolve_provider_slug(product)
        snapshot = svc.get_capacity_snapshot(force_refresh=False, provider_slug=slug)

        # Snapshot is None → provider not configured → trust is pass-through
        # (consistent with existing _assert_supplier_balance_available skip behavior).
        is_trusted = (snapshot is None) or snapshot.is_trusted_for_purchasability

        # Financial capacity = verified wallet balance in USDT.
        # balance_capacity (units) = floor(balance_usdt / cost) — already computed.
        available_usdt = cap.balance_usdt
        required_usdt = (cap.supplier_cost_usdt or Decimal("0")) * quantity

        # Sufficient iff financial capacity covers the requested quantity.
        # Note: supplier stock constraint is NOT checked here — that is the supplier side.
        # EffectiveCapacityService performs the MIN(supplier, financial) combination.
        is_sufficient = is_trusted and (cap.balance_capacity >= quantity) and available_usdt > Decimal("0")

        return FundingCapacityResult(
            available_usdt=available_usdt,
            is_sufficient=is_sufficient,
            required_usdt=required_usdt,
            is_trusted=is_trusted,
            funding_mode=FundingMode.PROVIDER_WALLET.value,
            reason=cap.reason or "",
        )

