"""app/services/exchange_rate_service.py

Live USD/EGP exchange rate fetching and synchronization service.
Connects to the configured external FX rate provider, validates the response,
and persists updates through PricingSettingsService without modifying the manual pinned rate.
"""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
import logging
from typing import Any

import httpx
from sqlalchemy.orm import Session

from ..config import Settings
from ..pricing import money
from ..providers.base import ProviderContractError, ProviderError
from .pricing_settings_service import PricingSettingsService

logger = logging.getLogger(__name__)


class ExchangeRateService:
    """Service for querying and refreshing live exchange rates."""

    def __init__(self, db: Session, settings: Settings, client: httpx.Client | None = None) -> None:
        self.db = db
        self.settings = settings
        self.client = client or httpx.Client(timeout=settings.fx_provider_timeout_seconds)

    def fetch_live_usd_to_egp_rate(self) -> tuple[Decimal, str]:
        """Fetch the latest USD/EGP rate from the external provider.

        Validates:
          - HTTP 200 OK
          - JSON dictionary response
          - Base currency is USD (e.g. 'base_code': 'USD' or 'base': 'USD')
          - 'rates' or 'conversion_rates' contains 'EGP'
          - Rate is positive, finite, and within [fx_rate_min_egp, fx_rate_max_egp]

        Returns:
          tuple of (rate: Decimal, source_name: str)
        """
        url = self.settings.fx_provider_url
        if not url:
            raise ProviderError("FX provider URL is not configured")

        logger.info("fx_rate_fetch_start: url=%s", url)

        try:
            response = self.client.get(url)
        except httpx.HTTPError as exc:
            logger.warning("fx_rate_fetch_http_error: %s", exc)
            raise ProviderError(f"Exchange rate provider HTTP error: {exc.__class__.__name__}") from exc

        if response.status_code != 200:
            logger.warning("fx_rate_fetch_status_error: status=%d", response.status_code)
            raise ProviderError(f"Exchange rate provider returned status {response.status_code}")

        try:
            data = response.json()
        except ValueError as exc:
            logger.warning("fx_rate_fetch_non_json: %s", exc)
            raise ProviderContractError("Exchange rate provider returned non-JSON data") from exc

        if not isinstance(data, dict):
            raise ProviderContractError("Exchange rate provider returned unexpected structure")

        # Validate base currency
        base = str(data.get("base_code") or data.get("base") or "").upper()
        if base and base != "USD":
            raise ProviderContractError(f"Exchange rate provider returned non-USD base: {base!r}")

        # Extract rates map
        rates = data.get("rates") or data.get("conversion_rates")
        if not isinstance(rates, dict) or "EGP" not in rates:
            raise ProviderContractError("Exchange rate provider response missing EGP rate")

        raw_egp = rates["EGP"]
        try:
            rate_dec = Decimal(str(raw_egp))
            if rate_dec <= Decimal("0") or not rate_dec.is_finite():
                raise ValueError("Rate must be positive and finite")
        except Exception as exc:
            raise ProviderContractError(f"Invalid EGP exchange rate {raw_egp!r}: {exc}") from exc

        # Sanity bounds check
        if rate_dec < self.settings.fx_rate_min_egp or rate_dec > self.settings.fx_rate_max_egp:
            raise ProviderError(
                f"Exchange rate {rate_dec} EGP/USD is outside configured sanity bounds "
                f"[{self.settings.fx_rate_min_egp}, {self.settings.fx_rate_max_egp}]"
            )

        source_name = "open.er-api.com"
        if "er-api.com" in url:
            source_name = "open.er-api.com"
        elif "exchangerate-api" in url:
            source_name = "exchangerate-api.com"
        else:
            source_name = "external_fx_provider"

        return money(rate_dec), source_name

    def refresh_live_rate(self, admin_telegram_id: int | str = "system") -> Decimal:
        """Fetch the latest rate and persist to PricingSettings.

        Never overwrites manual_usd_to_egp_rate.
        On failure, preserves existing database values and raises the error.
        """
        rate, source = self.fetch_live_usd_to_egp_rate()

        pricing_svc = PricingSettingsService(self.db)
        pricing_svc.update(
            admin_telegram_id=admin_telegram_id,
            live_usd_to_egp_rate=rate,
            live_rate_source=source,
            settings=self.settings,
        )

        logger.info(
            "fx_rate_refreshed: rate=%s source=%s updated_by=%s",
            rate,
            source,
            admin_telegram_id,
        )
        return rate
