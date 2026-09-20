"""app/services/funding/binance_jit.py — BINANCE_JIT funding service.

Phase 4: Real Binance balance integration replaces the Phase 1/3 stub.

## What changed in Phase 4

  check_capacity() now:
    1. Validates JIT eligibility (slug + binance_uid + credentials configured).
    2. Calls BinanceBalanceService.get_balance() for the verified USDT balance.
    3. Reads active reservations via ReservationService.get_active_reserved_usdt().
    4. Reads safety reserve via ProviderFundingSettingsService.get_effective().
    5. Computes available capital and translates to unit capacity.
    6. Returns FundingCapacityResult with full trust semantics.

  get_effective_mode() is UNCHANGED from Phase 1.

## Phase boundary

  Phase 4 DOES NOT implement:
    - Binance payout (Phase 6)
    - Provider UID transfer (Phase 6)
    - Reservation creation (stays in checkout path only)
    - New OrderStatus values
    - Customer payment changes

## Trust semantics

  is_trusted = True:
    Binance balance was successfully verified AND is within freshness window.

  is_trusted = False:
    Any Binance API failure, stale snapshot (live=True), or ineligible provider.

  Successful zero balance (balance=0, trusted=True):
    → is_sufficient = False, is_trusted = True
    This is a legitimate zero-capacity state, not an outage.

## Security

  Credentials are accessed from Settings only.
  Nothing here logs, persists, or returns credentials.

## Global pool

  The Binance USDT balance is a GLOBAL shared pool.
  Both InsightX and ProdSeller (BINANCE_JIT_SUPPORTED_SLUGS) draw from
  the same financial pool. There is no per-provider Binance balance.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from ...state_machine import BINANCE_JIT_SUPPORTED_SLUGS, FundingMode
from .base import EffectiveFundingMode, FundingCapacityResult

if TYPE_CHECKING:
    from ...config import Settings
    from ...models import Product, Provider
    from sqlalchemy.orm import Session


class BinanceJitFunding:
    """BINANCE_JIT funding service — Phase 4 implementation.

    Checks Binance Pay funding wallet balance and translates it to
    per-product financial capacity using the global pool formula:

        Available = max(0, balance - active_reservations - safety_reserve)
        Capacity  = floor(Available / supplier_cost_usdt)

    All capacity checks remain fail-closed:
        - Untrusted/stale balance → capacity=0, trusted=False
        - Ineligible provider → capacity=0, trusted=False
        - Zero verified balance → capacity=0, trusted=True (legitimate state)
    """

    def __init__(self, db: "Session", settings: "Settings") -> None:
        self._db = db
        self._settings = settings

    def get_effective_mode(self, product: "Product") -> EffectiveFundingMode:
        """Resolve BINANCE_JIT eligibility for the given product.

        Validates:
          1. Provider slug is in BINANCE_JIT_SUPPORTED_SLUGS.
          2. Provider.binance_uid is non-empty.
          3. Binance credentials are configured in Settings.

        Returns BINANCE_JIT with is_jit_eligible=True only when all
        preconditions are satisfied. Otherwise fail-closed.

        UNCHANGED from Phase 1.
        """
        provider: Provider | None = product.provider
        if provider is None:
            return EffectiveFundingMode(
                mode=FundingMode.BINANCE_JIT.value,
                provider_slug="unknown",
                is_jit_eligible=False,
                binance_uid=None,
                reason="Product has no associated provider.",
            )

        slug = (provider.slug or "").strip().lower()

        if slug not in BINANCE_JIT_SUPPORTED_SLUGS:
            return EffectiveFundingMode(
                mode=FundingMode.BINANCE_JIT.value,
                provider_slug=slug,
                is_jit_eligible=False,
                binance_uid=None,
                reason=(
                    f"Provider '{slug}' does not support BINANCE_JIT funding. "
                    f"Supported providers: {sorted(BINANCE_JIT_SUPPORTED_SLUGS)}."
                ),
            )

        binance_uid: str | None = getattr(provider, "binance_uid", None)
        if not binance_uid or not binance_uid.strip():
            return EffectiveFundingMode(
                mode=FundingMode.BINANCE_JIT.value,
                provider_slug=slug,
                is_jit_eligible=False,
                binance_uid=None,
                reason=(
                    f"Provider '{slug}' has no Binance UID configured. "
                    "Set binance_uid via the admin dashboard before using BINANCE_JIT."
                ),
            )

        if not self._settings.binance_is_configured():
            return EffectiveFundingMode(
                mode=FundingMode.BINANCE_JIT.value,
                provider_slug=slug,
                is_jit_eligible=False,
                binance_uid=binance_uid.strip(),
                reason=(
                    "Binance Pay API credentials are not configured. "
                    "Set BINANCE_PAY_API_KEY and BINANCE_PAY_API_SECRET."
                ),
            )

        return EffectiveFundingMode(
            mode=FundingMode.BINANCE_JIT.value,
            provider_slug=slug,
            is_jit_eligible=True,
            binance_uid=binance_uid.strip(),
            reason="BINANCE_JIT eligible — Phase 4 real balance integration active.",
        )

    def check_capacity(
        self,
        product: "Product",
        quantity: int,
        *,
        live: bool = False,
    ) -> FundingCapacityResult:
        """Check BINANCE_JIT financial capacity for the given product/quantity.

        Phase 4 implementation — replaces the Phase 1/3 stub.

        Steps:
          1. Validate eligibility (provider slug, binance_uid, credentials).
          2. Determine supplier cost in USDT.
          3. Fetch verified Binance balance (with TTL cache and stampede protection).
          4. Read active reservations.
          5. Read safety reserve.
          6. Compute available capital and unit capacity.
          7. Return FundingCapacityResult.

        Args:
            product:  The product being purchased.
            quantity: Number of units requested.
            live:     If True, require a fresh Binance balance (checkout path).
                      If False, cached balance within TTL is acceptable (catalog).

        Returns:
            FundingCapacityResult. Never raises — always fail-closed on error.
        """
        # --- Step 1: Eligibility check --------------------------------------
        effective = self.get_effective_mode(product)

        if not effective.is_jit_eligible:
            return FundingCapacityResult(
                available_usdt=Decimal("0"),
                is_sufficient=False,
                required_usdt=Decimal("0"),
                is_trusted=False,
                funding_mode=FundingMode.BINANCE_JIT.value,
                reason=f"BINANCE_JIT ineligible: {effective.reason}",
            )

        # --- Step 2: Supplier cost ------------------------------------------
        # Extract the supplier's USDT cost for this product.
        # Phase 4: cost_usdt field on Product (set during catalog sync).
        cost_usdt = self._get_supplier_cost_usdt(product)

        if cost_usdt is None or cost_usdt <= Decimal("0"):
            return FundingCapacityResult(
                available_usdt=Decimal("0"),
                is_sufficient=False,
                required_usdt=Decimal("0"),
                is_trusted=False,
                funding_mode=FundingMode.BINANCE_JIT.value,
                reason="Supplier USDT cost is unavailable or zero for this product.",
            )

        required_usdt = cost_usdt * Decimal(str(quantity))

        # --- Step 3–6: Balance, reservations, reserve, capacity ------------
        from ..binance_balance import BinanceBalanceService
        from ..reservation_service import ReservationService
        from ..provider_funding_settings_service import ProviderFundingSettingsService

        balance_svc = BinanceBalanceService(self._db, self._settings)
        reservation_svc = ReservationService(self._db)
        settings_svc = ProviderFundingSettingsService(self._db)

        capacity_result = balance_svc.get_financial_capacity(
            supplier_cost_usdt=cost_usdt,
            reservation_svc=reservation_svc,
            settings_svc=settings_svc,
            live=live,
        )

        if not capacity_result.is_trusted:
            return FundingCapacityResult(
                available_usdt=Decimal("0"),
                is_sufficient=False,
                required_usdt=required_usdt,
                is_trusted=False,
                funding_mode=FundingMode.BINANCE_JIT.value,
                reason=f"BINANCE_JIT capacity untrusted: {capacity_result.reason}",
            )

        available_usdt = capacity_result.available_usdt
        is_sufficient = available_usdt >= required_usdt

        return FundingCapacityResult(
            available_usdt=available_usdt,
            is_sufficient=is_sufficient,
            required_usdt=required_usdt,
            is_trusted=True,
            funding_mode=FundingMode.BINANCE_JIT.value,
            reason=capacity_result.reason,
        )

    @staticmethod
    def _get_supplier_cost_usdt(product: "Product") -> Decimal | None:
        """Extract the supplier USDT cost from the product.

        Tries multiple field names to handle different provider data shapes.
        Returns None if no valid positive cost can be found.
        """
        # Try cost_usdt (canonical Phase 4 field)
        for attr in ("cost_usdt", "unit_cost_usdt", "supplier_cost_usdt"):
            raw = getattr(product, attr, None)
            if raw is not None:
                try:
                    val = Decimal(str(raw))
                    if val > Decimal("0"):
                        return val
                except Exception:
                    pass

        # Fallback: use provider_price if it represents a USDT cost
        raw = getattr(product, "provider_price", None)
        if raw is not None:
            try:
                val = Decimal(str(raw))
                if val > Decimal("0"):
                    return val
            except Exception:
                pass

        return None
