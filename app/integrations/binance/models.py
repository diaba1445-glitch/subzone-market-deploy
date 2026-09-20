"""app/integrations/binance/models.py — Binance Pay API response models.

Only the fields required for Phase 4 balance verification are represented.
Raw Binance responses are NOT stored; only validated domain objects are passed
to the balance service layer.

SECURITY: No credentials, signatures, or authentication headers are present
in these models.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class BinanceBalanceResponse:
    """Validated, domain-level result of a successful Binance balance query.

    This is constructed ONLY when all of the following are true:
      1. HTTP 2xx was received.
      2. body.status == "SUCCESS" and body.code == "000000".
      3. body.data is present and non-null.
      4. body.data.asset matches the configured currency (e.g. "USDT").
      5. body.data.balance is a valid, non-negative Decimal.

    Attributes:
        balance_usdt:   Verified available balance in the configured currency.
                        Decimal; non-negative; NEVER float.
        wallet_type:    The wallet type that was queried (e.g. "FUNDING_WALLET").
        currency:       The currency of the balance (e.g. "USDT").
        binance_status: Raw Binance status string for audit (e.g. "SUCCESS").
        binance_code:   Raw Binance business code for audit (e.g. "000000").
    """

    balance_usdt: Decimal
    wallet_type: str
    currency: str
    binance_status: str
    binance_code: str
