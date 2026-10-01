"""app/services/funding — Provider Funding Architecture (Phase 1).

This package defines the funding abstraction layer for the dual-mode provider
funding system.  It is a clean interface boundary between the order/fulfillment
services and the underlying funding mechanism (provider wallet vs. Binance JIT).

Public surface:
    FundingService          — abstract protocol that all funding implementations satisfy
    EffectiveFundingMode    — resolved funding context for a given product/order
    FundingCapacityResult   — result of a funding capacity check
    ProviderWalletFunding   — passthrough to existing provider wallet behavior
    BinanceJitFunding       — stub for Binance JIT (operational in Phase 6)
    resolve_funding_service — factory: returns the active FundingService
"""

from .base import EffectiveFundingMode, FundingCapacityResult, FundingService
from .factory import resolve_funding_service
from .prodseller_funding import (
    ProdSellerFundingOrchestrator,
    ProdSellerFundingOutcome,
    ProdSellerFundingResult,
)

__all__ = [
    "EffectiveFundingMode",
    "FundingCapacityResult",
    "FundingService",
    "ProdSellerFundingOrchestrator",
    "ProdSellerFundingOutcome",
    "ProdSellerFundingResult",
    "resolve_funding_service",
]
