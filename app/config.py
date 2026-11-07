from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from typing import Any

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", case_sensitive=False, extra="ignore", populate_by_name=True)

    app_env: str = "development"
    app_name: str = "Subzone"
    app_version: str = "1.0.0"
    database_url: str = "sqlite:///./subzone.db"
    auto_create_tables: bool = False
    log_level: str = "INFO"
    redis_url: str = Field(
        default="",
        validation_alias=AliasChoices("redis_url", "REDIS_URL"),
    )

    # ---- Wallet Economy v2.7 — Phase 6 (Ticket Earning & Store Events) ----
    ticket_earning_enabled: bool = Field(default=True)
    ticket_earning_egp_per_ticket: Decimal = Field(default=Decimal("50.00"), gt=0)
    referral_ticket_reward: int = Field(default=2, ge=0)

    telegram_bot_token: str = ""
    telegram_bot_username: str = ""
    telegram_mode: str = "polling"
    telegram_poll_timeout_seconds: int = Field(default=25, ge=1, le=60)
    telegram_webhook_url: str = ""
    giveaway_broadcast_rate: int = Field(default=25, ge=1, le=100)

    payment_gateway_base_url: str = ""
    payment_gateway_public_key: str = ""
    payment_gateway_secret_key: str = ""
    # Legacy config field; Sha7nawy V2 webhook HMAC uses payment_gateway_secret_key.
    payment_gateway_webhook_secret: str = ""
    payment_gateway_webhook_verify_status: bool = True
    payment_gateway_timeout_seconds: float = Field(default=20, gt=0, le=120)
    payment_gateway_min_amount: int = Field(default=5, ge=1)
    payment_gateway_max_amount: int = Field(default=10000, ge=1)

    # ---- CryptoBot (Crypto Pay API) configuration ----
    cryptobot_enabled: bool = Field(default=True, validation_alias=AliasChoices("cryptobot_enabled", "CRYPTOBOT_ENABLED"))
    cryptobot_api_token: str = Field(default="", validation_alias=AliasChoices("cryptobot_api_token", "CRYPTOBOT_API_TOKEN"))
    cryptobot_network: str = Field(default="mainnet", validation_alias=AliasChoices("cryptobot_network", "CRYPTOBOT_NETWORK"))  # "mainnet" or "testnet"
    cryptobot_webhook_secret: str = Field(default="", validation_alias=AliasChoices("cryptobot_webhook_secret", "CRYPTOBOT_WEBHOOK_SECRET"))
    cryptobot_timeout_seconds: float = Field(default=20.0, gt=0, le=120, validation_alias=AliasChoices("cryptobot_timeout_seconds", "CRYPTOBOT_TIMEOUT_SECONDS"))
    cryptobot_invoice_expire_seconds: int = Field(default=900, ge=60, le=86400, validation_alias=AliasChoices("cryptobot_invoice_expire_seconds", "CRYPTOBOT_INVOICE_EXPIRE_SECONDS"))
    fx_rate_min_egp: Decimal = Field(default=Decimal("10.00"), gt=0, validation_alias=AliasChoices("fx_rate_min_egp", "FX_RATE_MIN_EGP"))
    fx_rate_max_egp: Decimal = Field(default=Decimal("200.00"), gt=0, validation_alias=AliasChoices("fx_rate_max_egp", "FX_RATE_MAX_EGP"))
    fx_stale_threshold_hours: int = Field(default=4, ge=1, le=168, validation_alias=AliasChoices("fx_stale_threshold_hours", "FX_STALE_THRESHOLD_HOURS"))
    fx_provider_url: str = Field(default="https://open.er-api.com/v6/latest/USD", validation_alias=AliasChoices("fx_provider_url", "FX_PROVIDER_URL"))
    fx_provider_timeout_seconds: float = Field(default=10.0, gt=0, le=60, validation_alias=AliasChoices("fx_provider_timeout_seconds", "FX_PROVIDER_TIMEOUT_SECONDS"))

    insightx_api_base_url: str = "https://api.insightxpro.store"
    insightx_api_key: str = ""
    insightx_api_key_header: str = "Authorization"
    insightx_api_key_prefix: str = "Bearer"
    insightx_products_path: str = "/api/v1/products"
    insightx_product_path: str = ""
    insightx_balance_path: str = "/api/v1/balance"
    insightx_create_order_path: str = "/api/v1/orders"
    insightx_order_path: str = "/api/v1/orders/{order_id}"
    insightx_orders_path: str = "/api/v1/orders"
    insightx_health_path: str = "/api/v1/health"
    insightx_test_mode: bool = False
    insightx_timeout_seconds: float = Field(default=20, gt=0, le=120)

    # ---- Reseller API (Provider B) configuration ----
    # Base URL: https://cgpt-active.pro/telegram/api
    # Auth: Authorization: Bearer rsk_<token>
    # Endpoints: /v1/products, /v1/me, /v1/orders, /v1/orders/{id}
    # API key stored in RESELLER_API_KEY env var. Never print or log.
    reseller_api_base_url: str = "https://cgpt-active.pro/telegram/api"
    reseller_api_key: str = ""
    reseller_api_timeout_seconds: float = Field(default=20, gt=0, le=120)
    # Exchange rate for converting Reseller API's unit price to EGP.
    # IMPORTANT: The Reseller API does not explicitly document the currency of
    # 'your_unit_price'. Based on the API's error messages ("Balance $5.00 <
    # required $22.50"), balances appear to be in USD/USDT units.
    # This rate must be configured before Reseller API products are purchasable.
    # If 0 (default), Reseller API products are synced but marked unavailable
    # (fail-closed). Set to the operator's RESELLER_UNIT_PRICE → EGP rate.
    # Do NOT reuse INSIGHTX_USDT_TO_CUSTOMER_RATE for Provider B.
    reseller_api_unit_price_egp_rate: float = Field(default=0, ge=0)
    # ---- End Reseller API configuration ----

    # ---- ProdSeller (Provider C) configuration ----
    # Base URL: https://prodseller.com/v1
    # Auth: X-API-Key: psk_<token>
    # Endpoints: /v1/products, /v1/balance, /v1/orders, /v1/orders/{id}
    # API key stored in PRODSELLER_API_KEY (or PROSELLER_API_KEY) env var. Never print or log.
    prodseller_api_base_url: str = Field(
        default="https://prodseller.com/v1",
        validation_alias=AliasChoices(
            "prodseller_api_base_url",
            "proseller_api_base_url",
            "PRODSELLER_API_BASE_URL",
            "PROSELLER_API_BASE_URL",
        ),
    )
    prodseller_api_key: str = Field(
        default="",
        validation_alias=AliasChoices(
            "prodseller_api_key",
            "proseller_api_key",
            "PRODSELLER_API_KEY",
            "PROSELLER_API_KEY",
        ),
    )
    prodseller_api_timeout_seconds: float = Field(
        default=20,
        gt=0,
        le=120,
        validation_alias=AliasChoices("prodseller_api_timeout_seconds", "proseller_api_timeout_seconds"),
    )
    prodseller_usdt_to_customer_rate: float = Field(
        default=0,
        ge=0,
        validation_alias=AliasChoices("prodseller_usdt_to_customer_rate", "proseller_usdt_to_customer_rate"),
    )
    # ---- ProdSeller Telegram User Client (MTProto Automation) ----
    telegram_api_id: int | None = Field(
        default=None,
        validation_alias=AliasChoices("telegram_api_id", "TELEGRAM_API_ID"),
    )
    telegram_api_hash: str = Field(
        default="",
        validation_alias=AliasChoices("telegram_api_hash", "TELEGRAM_API_HASH"),
    )
    prodseller_telegram_session: str = Field(
        default="",
        validation_alias=AliasChoices("prodseller_telegram_session", "PRODSELLER_TELEGRAM_SESSION"),
    )
    prodseller_telegram_bot_username: str = Field(
        default="",
        validation_alias=AliasChoices("prodseller_telegram_bot_username", "PRODSELLER_TELEGRAM_BOT_USERNAME"),
    )
    prodseller_telegram_timeout_seconds: float = Field(
        default=30.0,
        gt=0,
        le=120,
        validation_alias=AliasChoices("prodseller_telegram_timeout_seconds", "PRODSELLER_TELEGRAM_TIMEOUT_SECONDS"),
    )
    prodseller_live_test_max_usdt: Decimal = Field(
        default=Decimal("2.00"),
        gt=Decimal("0"),
        le=Decimal("50.00"),
        validation_alias=AliasChoices("prodseller_live_test_max_usdt", "PRODSELLER_LIVE_TEST_MAX_USDT"),
    )
    # ---- End ProdSeller configuration ----


    # Declared as Any so pydantic-settings does not attempt JSON-decoding before the
    # field validator runs.  The parse_admin_ids / parse_support_admin_ids validators
    # below normalise the raw env string ("1,2,3" or "[1,2,3]" or bare int) to list[int].
    admin_telegram_ids: Any = Field(default_factory=list)
    admin_api_key: str = ""
    support_username: str = ""
    public_webhook_base_url: str = ""

    # ---- Support Bot configuration ----
    support_bot_token: str = ""
    # Declared as Any to handle empty string in env (SUPPORT_CHAT_ID=).
    # The parse_support_chat_id validator coerces it to int (0 = not configured).
    support_chat_id: Any = Field(default=0)
    support_admin_ids: Any = Field(default_factory=list)
    support_enabled: bool = True
    # When False (default), the Support Bot polling worker is automatically run inside FastAPI lifespan
    # (single-process mode, ideal for Railway / local dev). Set to True only when running
    # a dedicated separate container for `python -m app.support_entrypoint` to prevent 409 conflicts.
    support_standalone_worker: bool = False

    # ---- Purchase Notification configuration ----
    # Optional override: use a different chat for purchase notifications.
    # Falls back to support_chat_id if not set.  Coerced to int (0 = not configured).
    support_group_chat_id: Any = Field(default=None)
    # Optional: Telegram forum message_thread_id for the General topic.
    # When set, purchase notifications are posted to that specific topic thread.
    # Coerced to int | None (None = no thread / non-forum group).
    support_general_thread_id: Any = Field(default=None)
    # Optional: Telegram forum message_thread_id for the dedicated Giveaway admin notifications topic.
    # When set, giveaway admin events (CREATED, WINNER_SELECTED, PRIZE_DELIVERED, etc.) are posted
    # to this topic instead of the General thread. Falls back to support_general_thread_id if not set.
    # Coerced to int | None (None = use general thread fallback).
    giveaway_notifications_thread_id: Any = Field(default=None)
    # Seconds a delivery may remain in SENDING before being eligible for retry.
    # Must be >= 30 to avoid aggressive re-claim loops.
    purchase_notification_sending_stale_seconds: int = Field(default=120, ge=30)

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

    # ---- Web Admin Dashboard & Auth settings (Phase 1) ----
    admin_bootstrap_username: str = ""
    admin_bootstrap_password: str = ""
    admin_bootstrap_role: str = "superadmin"

    admin_session_cookie_name: str = "subzone_admin_session"
    admin_session_max_age_seconds: int = Field(default=86400 * 7, ge=300)
    admin_cookie_secure: bool = False
    admin_cookie_samesite: str = "lax"
    admin_cookie_domain: str = ""

    cors_allowed_origins: str = (
        "http://localhost:3000,http://127.0.0.1:3000,https://admin-dashboard-production-62ce.up.railway.app"
    )

    admin_dashboard_url: str = "https://admin-dashboard-production-62ce.up.railway.app"
    telegram_miniapp_url: str = ""
    telegram_miniapp_jwt_secret: str = ""
    telegram_login_ticket_ttl_seconds: int = Field(default=90, ge=30, le=300)

    upload_dir: str = "uploads"
    upload_max_bytes: int = 10 * 1024 * 1024  # 10 MB maximum upload size
    # Telegram Bot API caps bot uploads at 50 MB; broadcast videos must stay within it.
    broadcast_video_max_bytes: int = 50 * 1024 * 1024

    def get_effective_miniapp_url(self) -> str:
        raw = ""
        if self.telegram_miniapp_url and self.telegram_miniapp_url.strip():
            raw = self.telegram_miniapp_url.strip().rstrip("/")
        elif self.admin_dashboard_url and self.admin_dashboard_url.strip():
            raw = self.admin_dashboard_url.strip().rstrip("/")

        if not raw:
            return ""

        from urllib.parse import urlparse, urlunparse
        parsed = urlparse(raw)
        path = parsed.path.rstrip("/")

        segments = [s for s in path.split("/") if s]

        # BUG-10 fix: only strip a trailing 'wallet' segment (i.e. the URL was set to
        # something like /wallet or /app/wallet by the operator). Stripping any 'wallet'
        # segment unconditionally can silently rewrite legitimate routes.
        if segments and segments[-1] == "wallet":
            segments = segments[:-1]

        # Deduplicate consecutive 'market' segments (defensive against double-appends).
        cleaned_segments: list[str] = []
        for s in segments:
            if s == "market" and cleaned_segments and cleaned_segments[-1] == "market":
                continue
            cleaned_segments.append(s)

        if not cleaned_segments or cleaned_segments[-1] != "market":
            cleaned_segments.append("market")

        path = "/" + "/".join(cleaned_segments)
        return urlunparse(parsed._replace(path=path))

    admin_login_rate_limit_requests: int = Field(default=5, ge=1)
    admin_login_rate_limit_window_seconds: int = Field(default=60, ge=1)
    admin_api_rate_limit_requests: int = Field(default=120, ge=1)
    admin_api_rate_limit_window_seconds: int = Field(default=60, ge=1)
    # Telegram Mini App: keyed by customer token, not IP.
    # Each page navigation fires ~6 parallel requests; 120/60s supports heavy usage without false 429s.
    market_api_rate_limit_requests: int = Field(default=120, ge=10)
    market_api_rate_limit_window_seconds: int = Field(default=60, ge=1)
    # Global IP-level ceiling for unauthenticated market traffic (crawlers, scrapers, malicious)
    # Kept lower than the per-user limit so one IP cannot monopolize the server
    market_ip_rate_limit_requests: int = Field(default=60, ge=10)
    market_ip_rate_limit_window_seconds: int = Field(default=60, ge=1)

    @staticmethod
    def _parse_id_list(value: Any, field_name: str = "ID list") -> list[int]:
        """Shared parser for comma-separated Telegram ID environment variables.

        Accepts: bare int, comma-separated string (optionally bracket-wrapped),
        or an existing list/set/tuple.  Non-numeric tokens are skipped with a warning.
        """
        if value in (None, "", []):
            return []
        if isinstance(value, int):
            return [value]
        if isinstance(value, str):
            stripped = value.strip()
            if stripped.startswith("[") and stripped.endswith("]"):
                stripped = stripped[1:-1]
            ids: list[int] = []
            for item in stripped.split(","):
                token = item.strip()
                if not token:
                    continue
                if not token.lstrip("-").isdigit():
                    import logging as _logging
                    _logging.getLogger(__name__).warning(
                        "ID_PARSE_WARNING: skipping non-numeric token %r in %s",
                        token,
                        field_name,
                    )
                    continue
                ids.append(int(token))
            return ids
        return value

    @field_validator("telegram_api_id", mode="before")
    @classmethod
    def parse_telegram_api_id(cls, value: Any) -> int | None:
        if value in (None, ""):
            return None
        if isinstance(value, int):
            return value
        if isinstance(value, str):
            s = value.strip()
            if not s:
                return None
            if s.isdigit():
                return int(s)
            raise ValueError("TELEGRAM_API_ID must be a numeric integer")
        return int(value)

    @field_validator("admin_telegram_ids", mode="before")
    @classmethod
    def parse_admin_ids(cls, value: Any) -> list[int]:
        return cls._parse_id_list(value, "ADMIN_TELEGRAM_IDS")

    @field_validator("support_admin_ids", mode="before")
    @classmethod
    def parse_support_admin_ids(cls, value: Any) -> list[int]:
        return cls._parse_id_list(value, "SUPPORT_ADMIN_IDS")

    @field_validator("support_chat_id", mode="before")
    @classmethod
    def parse_support_chat_id(cls, value: Any) -> int:
        if value in (None, ""):
            return 0
        try:
            return int(value)
        except (ValueError, TypeError):
            return 0

    @field_validator("support_group_chat_id", mode="before")
    @classmethod
    def parse_support_group_chat_id(cls, value: Any) -> int:
        if value in (None, ""):
            return 0
        try:
            return int(value)
        except (ValueError, TypeError):
            return 0

    @field_validator("telegram_bot_username", mode="before")
    @classmethod
    def parse_telegram_bot_username(cls, value: Any) -> str:
        if isinstance(value, str):
            clean = value.strip().lstrip("@")
            if clean.isdigit():
                return ""
            return clean
        return ""

    @field_validator("support_general_thread_id", mode="before")
    @classmethod
    def parse_support_general_thread_id(cls, value: Any) -> "int | None":
        if value in (None, ""):
            return None
        try:
            result = int(value)
            return result if result != 0 else None
        except (ValueError, TypeError):
            return None

    @field_validator("giveaway_notifications_thread_id", mode="before")
    @classmethod
    def parse_giveaway_notifications_thread_id(cls, value: Any) -> "int | None":
        if value in (None, ""):
            return None
        try:
            result = int(value)
            return result if result != 0 else None
        except (ValueError, TypeError):
            return None

    @field_validator("insightx_api_base_url", mode="before")
    @classmethod
    def parse_insightx_api_base_url(cls, value: Any) -> str:
        """Ensure deprecated Railway URL is automatically migrated to new production base URL."""
        if isinstance(value, str):
            clean = value.strip()
            if "insightxstore-bot-production.up.railway.app" in clean or not clean:
                return "https://api.insightxpro.store"
            return clean
        return "https://api.insightxpro.store"

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_database_url(cls, value: Any) -> Any:
        """Normalize database URL schemes to the project's supported driver (psycopg2).

        If DATABASE_URL specifies 'postgresql+psycopg://' or any psycopg (v3) variant,
        normalize it to 'postgresql+psycopg2://' so that the existing psycopg2-binary
        driver is used instead of requiring the uninstalled psycopg (psycopg 3) driver.
        Also normalizes legacy 'postgres://' to 'postgresql://' and strips outer quotes.
        """
        if isinstance(value, str):
            clean = value.strip().strip("\"'").strip()
            if not clean:
                return clean
            try:
                import sqlalchemy as _sa
                url_obj = _sa.make_url(clean)
                driver = url_obj.drivername.lower()
                if driver in (
                    "postgresql",
                    "postgres",
                    "postgresql+psycopg",
                    "postgresql+psycopg_async",
                    "postgres+psycopg",
                    "postgres+psycopg_async",
                ) or ("psycopg" in driver and "psycopg2" not in driver):
                    url_obj = url_obj.set(drivername="postgresql+psycopg2")
                    return url_obj.render_as_string(hide_password=False)
                return url_obj.render_as_string(hide_password=False)
            except Exception:
                pass
            lower = clean.lower()
            for prefix in (
                "postgresql+psycopg_async://",
                "postgresql+psycopg://",
                "postgres+psycopg_async://",
                "postgres+psycopg://",
                "postgresql://",
                "postgres://",
            ):
                if lower.startswith(prefix):
                    return "postgresql+psycopg2://" + clean[len(prefix):]
            return clean
        return value

    def effective_support_group_chat_id(self) -> int:
        """Resolves the purchase notification destination chat ID.

        Destination priority:
          1. SUPPORT_GROUP_CHAT_ID
          2. SUPPORT_CHAT_ID
          3. ADMIN_TELEGRAM_IDS[0]
          4. 0 (notifications will be skipped)
        """
        if self.support_group_chat_id:
            return int(self.support_group_chat_id)
        if self.support_chat_id:
            return int(self.support_chat_id)
        if self.admin_telegram_ids:
            return int(self.admin_telegram_ids[0])
        return 0

    def effective_support_admin_ids(self) -> list[int]:
        """Union of SUPPORT_ADMIN_IDS and ADMIN_TELEGRAM_IDS.

        Store admins can always manage support even if SUPPORT_ADMIN_IDS is not
        separately configured.  SUPPORT_ADMIN_IDS allows adding dedicated support
        agents who are not store admins.
        """
        return list(set(self.support_admin_ids) | set(self.admin_telegram_ids))

    @field_validator("default_markup_type")
    @classmethod
    def validate_markup_type(cls, value: str) -> str:
        value = value.lower().strip()
        if value not in {"fixed", "percentage"}:
            raise ValueError("default_markup_type must be fixed or percentage")
        return value

    def payment_is_configured(self) -> bool:
        return bool(self.payment_gateway_base_url and self.payment_gateway_public_key and self.payment_gateway_secret_key)

    def cryptobot_is_configured(self) -> bool:
        """Returns True if the CryptoBot payment gateway API token is configured."""
        return bool(self.cryptobot_api_token)

    def supplier_is_configured(self) -> bool:
        """Returns True if the InsightX (Provider A) supplier is configured."""
        return bool(self.insightx_api_base_url and self.insightx_api_key)

    def reseller_is_configured(self) -> bool:
        """Returns True if the Reseller API (Provider B) is configured."""
        return bool(self.reseller_api_base_url and self.reseller_api_key)

    def prodseller_is_configured(self) -> bool:
        """Returns True if the ProdSeller (Provider C) supplier is configured."""
        return bool(self.prodseller_api_base_url and self.prodseller_api_key)

    # ---- Binance Pay Merchant API configuration (BINANCE_JIT provider funding) ----
    # Used exclusively as the store-owner's provider funding source.
    # Customer payment flows are NOT affected by these settings.
    # Auth: HMAC-SHA512 signed requests (timestamp + nonce + body).
    # The API key and secret are credentials — NEVER log, print, or expose them.
    # Both must be set for BINANCE_JIT mode to be operational.
    binance_pay_api_key: str = Field(default="", alias="BINANCE_PAY_API_KEY")
    binance_pay_api_secret: str = Field(default="", alias="BINANCE_PAY_API_SECRET")
    binance_pay_api_base_url: str = Field(
        default="https://bpay.binanceapi.com",
        alias="BINANCE_PAY_API_BASE_URL",
    )
    binance_pay_api_timeout_seconds: float = Field(
        default=15.0,
        gt=0,
        le=60,
        alias="BINANCE_PAY_API_TIMEOUT_SECONDS",
    )

    # Availability cache TTL: how long a Binance balance snapshot is considered
    # fresh enough for catalog/capacity display (NOT for final checkout decisions).
    # Must match SupplierCapacityService default TTL (30s) for consistency.
    binance_balance_cache_ttl_seconds: int = Field(
        default=30,
        ge=5,
        le=300,
        alias="BINANCE_BALANCE_CACHE_TTL_SECONDS",
    )

    # Staleness threshold: maximum age for a Binance balance snapshot to be
    # considered valid for the FINAL checkout preflight verification.
    # If the latest snapshot is older than this, the service must attempt a
    # live refresh.  If that fails, fail-closed (treat capacity as zero).
    # This is intentionally short — final checkout requires a trusted, fresh read.
    binance_balance_stale_seconds: int = Field(
        default=60,
        ge=10,
        le=300,
        alias="BINANCE_BALANCE_STALE_SECONDS",
    )

    # Env-level fallback for the safety reserve USDT threshold.
    # The ProviderFundingSettings DB singleton overrides this at runtime.
    # If no DB row exists, this value is used as the default.
    binance_safety_reserve_usdt: float = Field(
        default=10.0,
        ge=0,
        alias="BINANCE_SAFETY_RESERVE_USDT",
    )

    # Binance wallet type to query for the JIT funding balance.
    # Default: FUNDING_WALLET (Binance Pay Funding Wallet).
    # Do NOT use SPOT or other wallet types without an explicit design change.
    binance_balance_wallet_type: str = Field(
        default="FUNDING_WALLET",
        alias="BINANCE_BALANCE_WALLET_TYPE",
    )

    # Currency to extract from the Binance balance response.
    # Phase 4: USDT only. Never aggregate other assets.
    binance_balance_currency: str = Field(
        default="USDT",
        alias="BINANCE_BALANCE_CURRENCY",
    )

    # ---- End Binance Pay Merchant API configuration ----

    # ---- Binance Pay Payout API (Phase 5) ----

    # Dedicated payout API credentials. Separate from Phase 4 balance key.
    # The payout key must have Payout permission in Binance MMP.
    # NEVER log or expose these values.
    binance_payout_api_key: str = Field(
        default="",
        alias="BINANCE_PAYOUT_API_KEY",
    )
    binance_payout_api_secret: str = Field(
        default="",
        alias="BINANCE_PAYOUT_API_SECRET",
    )

    # Explicit payout activation gate.  Default OFF until account is verified.
    # Setting this to True alone is NOT sufficient — fee policy gate also required.
    binance_payout_enabled: bool = Field(
        default=False,
        alias="BINANCE_PAYOUT_ENABLED",
    )

    # FEE SAFETY GATE:
    # Set to True ONLY after confirming with Binance merchant support that
    # payout fees are zero for this account and the BINANCE_ID/FUNDING_WALLET
    # transfer path.  This is an explicit operator assertion.
    # If False AND both fee buffers below are 0, JIT capacity = 0 and
    # payout initiation is blocked.
    binance_payout_fee_policy_verified: bool = Field(
        default=False,
        alias="BINANCE_PAYOUT_FEE_POLICY_VERIFIED",
    )

    # Per-payout fee buffer as a percentage of the transfer amount.
    # e.g. 1.0 = 1% buffer on top of the transfer amount.
    # 0.0 = no percentage buffer.
    binance_payout_fee_buffer_pct: float = Field(
        default=0.0,
        ge=0.0,
        le=10.0,
        alias="BINANCE_PAYOUT_FEE_BUFFER_PCT",
    )

    # Per-payout fee buffer as a flat USDT amount.
    # e.g. 0.5 = 0.5 USDT added to each reservation on top of transfer amount.
    # 0.0 = no flat buffer.
    binance_payout_fee_buffer_usdt: float = Field(
        default=0.0,
        ge=0.0,
        le=10.0,
        alias="BINANCE_PAYOUT_FEE_BUFFER_USDT",
    )

    # Reconciliation polling interval in seconds (default: 120s, min: 30, max: 600).
    binance_payout_reconcile_interval_seconds: int = Field(
        default=120,
        ge=30,
        le=600,
        alias="BINANCE_PAYOUT_RECONCILE_INTERVAL_SECONDS",
    )

    # Max reconciliation query attempts before transitioning to MANUAL_REVIEW_REQUIRED.
    binance_payout_max_query_attempts: int = Field(
        default=20,
        ge=5,
        le=200,
        alias="BINANCE_PAYOUT_MAX_QUERY_ATTEMPTS",
    )

    # ---- End Binance Pay Payout API ----


    def binance_is_configured(self) -> bool:
        """Returns True if the Binance Pay Merchant API credentials are configured.

        Both API key and secret must be non-empty for BINANCE_JIT mode to be
        operational.  This check does NOT validate that the credentials are
        correct — only that they are present.
        """
        return bool(self.binance_pay_api_key and self.binance_pay_api_secret)

    def binance_payout_is_configured(self) -> bool:
        """Returns True when ALL of the following are satisfied:

        1. Payout credentials are set (binance_payout_api_key + secret).
        2. Payout is explicitly enabled (BINANCE_PAYOUT_ENABLED=True).
        3. Fee policy gate: either the payout fee is verified as zero for this
           merchant account (binance_payout_fee_policy_verified=True), OR a
           non-zero explicit fee buffer has been configured.

        If condition (3) fails — both buffers are 0 AND fee policy is not
        verified — JIT capacity is forced to 0 and payout initiation is blocked.
        The global safety reserve is NOT a substitute for the per-payout fee buffer.
        """
        credentials_ok = bool(
            self.binance_payout_api_key and self.binance_payout_api_secret
        )
        fee_policy_ok = (
            self.binance_payout_fee_policy_verified
            or self.binance_payout_fee_buffer_pct > 0.0
            or self.binance_payout_fee_buffer_usdt > 0.0
        )
        return credentials_ok and self.binance_payout_enabled and fee_policy_ok

    def binance_payout_fee_buffer(self, transfer_amount_usdt: "Decimal") -> "Decimal":
        """Compute the per-payout fee buffer for a given transfer amount.

        Takes the maximum of:
          - flat USDT buffer (binance_payout_fee_buffer_usdt)
          - percentage buffer (transfer_amount * fee_buffer_pct / 100)

        Returns Decimal("0") when both are 0 (verified-zero-fee path).
        """
        from decimal import Decimal as _D
        flat = _D(str(self.binance_payout_fee_buffer_usdt))
        pct  = transfer_amount_usdt * _D(str(self.binance_payout_fee_buffer_pct)) / _D("100")
        return max(flat, pct)

    def prodseller_telegram_is_configured(self) -> bool:
        """Returns True if ProdSeller Telegram automation credentials are configured."""
        return bool(
            self.telegram_api_id
            and self.telegram_api_hash
            and self.prodseller_telegram_session
            and self.prodseller_telegram_bot_username
        )

    def get_cors_allowed_origins(self) -> list[str]:
        origins: list[str] = []
        if self.cors_allowed_origins:
            origins.extend([o.strip().rstrip("/") for o in self.cors_allowed_origins.split(",") if o.strip()])
        if self.admin_dashboard_url and self.admin_dashboard_url.strip():
            dash_url = self.admin_dashboard_url.strip().rstrip("/")
            if dash_url not in origins:
                origins.append(dash_url)
        return origins

    def is_production(self) -> bool:
        return self.app_env.lower() in {"production", "prod"}


@lru_cache
def get_settings() -> Settings:
    return Settings()

