"""app/services/funding/factory.py — FundingService factory.

resolve_funding_service() is the single entry point for callers who need
a FundingService instance.  It reads the active ProviderFundingSettings DB
row (falling back to PROVIDER_WALLET if no row exists) and returns the
appropriate implementation.

Design:
  - One DB read per call.  Callers that need multiple checks should cache
    the resolved mode themselves or call once and reuse the instance.
  - Safe default: if the DB is unavailable or no row exists, returns
    ProviderWalletFunding (fail-open for existing behavior, fail-closed
    for new BINANCE_JIT).
  - Never reads credentials from the resolved service.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ...state_machine import FundingMode
from .binance_jit import BinanceJitFunding
from .base import FundingService
from .provider_wallet import ProviderWalletFunding

if TYPE_CHECKING:
    from ...config import Settings
    from sqlalchemy.orm import Session


def resolve_funding_service(db: "Session", settings: "Settings") -> FundingService:
    """Return the active FundingService based on the persisted ProviderFundingSettings.

    Reads the singleton ProviderFundingSettings row (id=1).  If no row exists
    (fresh install before migration or seeding), defaults to PROVIDER_WALLET.

    Args:
        db:       Active SQLAlchemy session.
        settings: Application settings (for Binance credential check).

    Returns:
        A FundingService instance: either ProviderWalletFunding or BinanceJitFunding.

    Raises:
        Nothing.  All DB errors are swallowed and default to PROVIDER_WALLET
        so that a DB outage does not break the existing order flow.
    """
    active_mode = _read_active_mode(db)

    if active_mode == FundingMode.BINANCE_JIT:
        return BinanceJitFunding(db=db, settings=settings)

    # Default: PROVIDER_WALLET (existing behavior, no changes)
    return ProviderWalletFunding(db=db, settings=settings)


def _read_active_mode(db: "Session") -> FundingMode:
    """Read and return the current funding mode from the DB singleton.

    Returns FundingMode.PROVIDER_WALLET on any error or missing row.
    """
    try:
        from ...models import ProviderFundingSettings
        from sqlalchemy import select

        row = db.scalar(
            select(ProviderFundingSettings).where(
                ProviderFundingSettings.id == ProviderFundingSettings.SINGLETON_ID
            )
        )
        if row is None:
            return FundingMode.PROVIDER_WALLET

        try:
            return FundingMode(row.funding_mode)
        except ValueError:
            # DB row has an unrecognized funding_mode value — safe default.
            import logging
            logging.getLogger(__name__).warning(
                "provider_funding_settings_unknown_mode",
                extra={"fields": {"funding_mode": row.funding_mode}},
            )
            return FundingMode.PROVIDER_WALLET

    except Exception:
        # Never break the existing flow due to a DB error reading funding settings.
        import logging
        logging.getLogger(__name__).warning(
            "provider_funding_settings_read_failed", exc_info=True
        )
        return FundingMode.PROVIDER_WALLET
