"""app/integrations/binance — Binance Pay Merchant API client.

Exposes BinancePayClient for authenticated HTTP calls to the Binance Pay API.
All Binance integration code is isolated in this package.

SECURITY:
  - API key and secret are never logged, printed, or persisted.
  - Signatures are computed in-process only; never returned to callers.
"""
from .client import BinancePayClient
from .exceptions import (
    BinancePayError,
    BinancePayAuthError,
    BinancePayTimeoutError,
    BinancePayServerError,
    BinancePayRateLimitError,
    BinancePayResponseError,
    BinancePayInvalidBalance,
    BinancePayoutNotConfiguredError,
    BinancePayoutPreflightError,
    BinancePayoutStateError,
)

__all__ = [
    "BinancePayClient",
    "BinancePayError",
    "BinancePayAuthError",
    "BinancePayTimeoutError",
    "BinancePayServerError",
    "BinancePayRateLimitError",
    "BinancePayResponseError",
    "BinancePayInvalidBalance",
    "BinancePayoutNotConfiguredError",
    "BinancePayoutPreflightError",
    "BinancePayoutStateError",
]
