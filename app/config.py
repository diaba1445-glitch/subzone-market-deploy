from __future__ import annotations

from functools import lru_cache
from typing import Any

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", case_sensitive=False, extra="ignore")

    app_env: str = "development"
    app_name: str = "Subzone"
    app_version: str = "1.0.0"
    database_url: str = "sqlite:///./subzone.db"
    auto_create_tables: bool = False
    log_level: str = "INFO"

    telegram_bot_token: str = ""
    telegram_mode: str = "polling"
    telegram_poll_timeout_seconds: int = Field(default=25, ge=1, le=60)
    telegram_webhook_url: str = ""

    payment_gateway_base_url: str = ""
    payment_gateway_public_key: str = ""
    payment_gateway_secret_key: str = ""
    payment_gateway_webhook_secret: str = ""
    payment_gateway_webhook_verify_status: bool = True
    payment_gateway_timeout_seconds: float = Field(default=20, gt=0, le=120)
    payment_gateway_min_amount: int = Field(default=5, ge=1)
    payment_gateway_max_amount: int = Field(default=10000, ge=1)

    insightx_api_base_url: str = "https://insightxstore-bot-production.up.railway.app"
    insightx_api_key: str = ""
    insightx_api_key_header: str = "Authorization"
    insightx_api_key_prefix: str = "Bearer"
    insightx_products_path: str = "/api/v1/products"
    insightx_product_path: str = ""
    insightx_balance_path: str = "/api/v1/balance"
    insightx_create_order_path: str = "/api/v1/orders"
    insightx_order_path: str = "/api/v1/orders/{order_id}"
    insightx_orders_path: str = "/api/v1/orders"
    insightx_timeout_seconds: float = Field(default=20, gt=0, le=120)

    admin_telegram_ids: list[int] = Field(default_factory=list)
    admin_api_key: str = ""
    support_username: str = ""
    public_webhook_base_url: str = ""

    default_currency: str = "EGP"
    insightx_usdt_to_customer_rate: float = Field(default=0, ge=0)
    max_product_quantity: int = Field(default=10, ge=1, le=100)
    preflight_supplier_balance_check: bool = Field(default=True)
    preflight_supplier_balance_fail_closed: bool = Field(default=True)
    # ---- Gateway fee configuration ----
    # The Sha7nawy payment gateway API does NOT return a verified fee breakdown.
    # This value is an ESTIMATED operational fee, not an ACTUAL gateway-verified fee.
    # Operators MUST explicitly configure this before enabling customer sales.
    # If left at 0 and gateway_fee_fail_closed=True, products will be unavailable.
    payment_gateway_fee_percent: float = Field(default=0, ge=0)
    # Legacy alias — kept for backwards compatibility with existing tests/code.
    default_payment_fee_percent: float = Field(default=0, ge=0)
    # When True (default), products cannot be sold when the gateway fee is unconfigured (=0).
    # Set to False only if the operator explicitly accepts a zero-fee assumption.
    gateway_fee_fail_closed: bool = True
    # The gateway's minimum transaction amount (hard constraint from the API contract).
    # This is NOT a target selling price.
    gateway_minimum_price_egp: float = Field(default=5, ge=0)
    # ---- End gateway fee configuration ----
    default_risk_reserve: float = Field(default=0, ge=0)
    default_markup_type: str = "fixed"
    default_markup_value: float = Field(default=0, ge=0)
    min_profit: float = Field(default=0, ge=0)
    fulfillment_poll_seconds: int = Field(default=60, ge=5)
    catalog_sync_seconds: int = Field(default=900, ge=60)
    rate_limit_requests: int = Field(default=20, ge=1)
    rate_limit_window_seconds: int = Field(default=60, ge=1)

    @field_validator("admin_telegram_ids", mode="before")
    @classmethod
    def parse_admin_ids(cls, value: Any) -> list[int]:
        if value in (None, "", []):
            return []
        # pydantic_settings may deliver a bare int when the env value is a
        # plain number (e.g. ADMIN_TELEGRAM_IDS=1042835341).  Wrap it.
        if isinstance(value, int):
            return [value]
        if isinstance(value, str):
            # Strip surrounding brackets — a common mistake when the value is copied
            # from a Python list repr: ADMIN_TELEGRAM_IDS=[123,456] → "123,456"
            stripped = value.strip()
            if stripped.startswith("[") and stripped.endswith("]"):
                stripped = stripped[1:-1]
            ids: list[int] = []
            for item in stripped.split(","):
                token = item.strip()
                if not token:
                    continue
                # Skip non-numeric tokens silently rather than crashing startup.
                # A bad token means no admin is configured for that slot, which
                # is safer than crashing the application.
                if not token.lstrip("-").isdigit():
                    import logging as _logging
                    _logging.getLogger(__name__).warning(
                        "ADMIN_IDS_PARSE_WARNING: skipping non-numeric token %r in ADMIN_TELEGRAM_IDS",
                        token,
                    )
                    continue
                ids.append(int(token))
            return ids
        # Already a list/set/tuple — pass through (pydantic validates element types)
        return value

    @field_validator("default_markup_type")
    @classmethod
    def validate_markup_type(cls, value: str) -> str:
        value = value.lower().strip()
        if value not in {"fixed", "percentage"}:
            raise ValueError("default_markup_type must be fixed or percentage")
        return value

    def payment_is_configured(self) -> bool:
        return bool(self.payment_gateway_base_url and self.payment_gateway_public_key and self.payment_gateway_secret_key)

    def supplier_is_configured(self) -> bool:
        return bool(self.insightx_api_base_url and self.insightx_api_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()

