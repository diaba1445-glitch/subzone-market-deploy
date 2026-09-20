"""app/services/funding/base.py — Provider Funding Abstraction Base.

Defines the FundingService protocol and shared dataclasses used by all
funding implementations (PROVIDER_WALLET and BINANCE_JIT).

Design principles:
  - FundingService is a structural Protocol (duck-typed), not an ABC.
    This avoids import-order issues and keeps implementations independent.
  - All monetary amounts use Decimal.  No float arithmetic for money.
  - Implementations must be fail-closed: uncertainty → capacity = 0.
  - Phase 1: only interfaces + dataclasses.  No real funding logic.
    Real implementation arrives in Phase 3 (capacity) and Phase 6 (payout).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from ...config import Settings
    from ...models import Product, Provider


# ---------------------------------------------------------------------------
# Shared data types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EffectiveFundingMode:
    """Resolved funding context for a given product/provider combination.

    Captures all information needed to determine whether an order for
    a specific product can proceed under the current funding configuration.

    Attributes:
        mode:           Active FundingMode string value for this product.
        provider_slug:  Normalized slug of the product's provider.
        is_jit_eligible:
            True if BINANCE_JIT is the mode AND the provider slug is in
            BINANCE_JIT_SUPPORTED_SLUGS AND a binance_uid is configured.
            False for all PROVIDER_WALLET orders.
        binance_uid:    Provider's Binance UID for payouts (None for PROVIDER_WALLET).
        reason:         Human-readable description of why this mode was chosen.
                        Used for admin diagnostics, not customer display.
    """

    mode: str
    provider_slug: str
    is_jit_eligible: bool
    binance_uid: str | None
    reason: str


@dataclass(frozen=True)
class FundingCapacityResult:
    """Result of checking whether there is sufficient financial capacity.

    For PROVIDER_WALLET: capacity derived from the provider's live wallet balance.
    For BINANCE_JIT:     capacity derived from the Binance funding wallet balance
                         minus active financial reservations minus the safety reserve.

    Attributes:
        available_usdt:     Available funding capacity in USDT (Decimal).
                            For PROVIDER_WALLET this is the provider wallet balance.
                            For BINANCE_JIT this is net_balance - active_reservations
                            - safety_reserve.
                            Zero means no capacity; must NOT be interpreted as unlimited.
        is_sufficient:      True if available_usdt >= required_usdt.
        required_usdt:      Amount of USDT required for the requested order.
        is_trusted:         True if the balance source is a fresh, verified read.
                            False when the source is stale or unavailable.
                            If False and the system is configured fail-closed, the
                            order must be blocked.
        funding_mode:       The FundingMode string for which this result was computed.
        reason:             Human-readable explanation for diagnostics/logging.
    """

    available_usdt: Decimal
    is_sufficient: bool
    required_usdt: Decimal
    is_trusted: bool
    funding_mode: str
    reason: str = ""


# ---------------------------------------------------------------------------
# Protocol
# ---------------------------------------------------------------------------


@runtime_checkable
class FundingService(Protocol):
    """Protocol for all provider funding service implementations.

    Callers interact exclusively with this interface.  The concrete
    implementations (ProviderWalletFunding, BinanceJitFunding) are
    resolved at runtime by resolve_funding_service().

    Phase 1 note:
        Only get_effective_mode() is fully operational in Phase 1.
        check_capacity() and confirm_reservation_possible() return
        stub/passthrough results that delegate to existing behavior.
        Real capacity integration arrives in Phase 3.
        Real payout integration arrives in Phase 6.
    """

    def get_effective_mode(
        self,
        product: "Product",
    ) -> EffectiveFundingMode:
        """Resolve the effective funding mode for the given product.

        Reads the active ProviderFundingSettings row (or falls back to
        PROVIDER_WALLET if no row exists).  Validates that the provider
        slug and binance_uid are correctly configured for BINANCE_JIT.

        Returns:
            EffectiveFundingMode with mode, eligibility, and reason.
        """
        ...

    def check_capacity(
        self,
        product: "Product",
        quantity: int,
        *,
        live: bool = False,
    ) -> FundingCapacityResult:
        """Check whether there is sufficient financial capacity for the order.

        For PROVIDER_WALLET:
            Delegates to SupplierCapacityService (existing behavior, unchanged).
        For BINANCE_JIT:
            Checks Binance balance minus active reservations minus safety reserve.
            Fail-closed: if the balance is unknown/stale and live=True, returns
            is_sufficient=False and is_trusted=False.

        Args:
            product:    The product being purchased.
            quantity:   Number of units being ordered.
            live:       If True, bypass cache and force a fresh balance read.
                        Required for final checkout preflight.

        Returns:
            FundingCapacityResult with sufficiency verdict and capacity details.
        """
        ...
