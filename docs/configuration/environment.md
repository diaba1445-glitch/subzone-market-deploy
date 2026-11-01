# Environment Variables Reference

This document provides a comprehensive, authoritative reference for all environment variables supported by the Subzone Market application. It is derived from [app/config.py](file:///d:/subzone_market/app/config.py) and [.env.example](file:///d:/subzone_market/.env.example).

> [!CAUTION]
> **Secret Hygiene:** Never commit `.env` or production credentials to source control. Secret keys, API tokens, and webhook secrets must be managed through secure secrets managers or environment variables on the deployment host.

---

## 1. Application & Core Runtime

| Variable | Type | Default | Required | Description |
| :--- | :--- | :--- | :---: | :--- |
| `APP_ENV` | `str` | `development` | No | Application environment (`development`, `staging`, `production`). Affects security defaults like cookie secure flags and log formats. |
| `APP_NAME` | `str` | `Subzone` | No | Branding name displayed in bot messages and dashboard headers. |
| `APP_VERSION` | `str` | `1.0.0` | No | Semantic version tag reported in health checks and telemetry. |
| `DATABASE_URL` | `str` | `sqlite:///./subzone.db` | No | SQLAlchemy connection URI. Supports SQLite (`sqlite:///...`) and PostgreSQL (`postgresql://user:pass@host:5432/dbname`). |
| `AUTO_CREATE_TABLES` | `bool` | `false` | No | If `true`, executes `Base.metadata.create_all()` at startup. Disabled by default; migrations must be managed via Alembic. |
| `LOG_LEVEL` | `str` | `INFO` | No | Logging verbosity (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`). Structured JSON formatter is used by default. |

---

## 2. Telegram Bot Infrastructure

| Variable | Type | Default | Required | Description |
| :--- | :--- | :--- | :---: | :--- |
| `TELEGRAM_BOT_TOKEN` | `str` (Secret) | `""` | **Yes** | Primary Store Bot API token issued by Telegram's `@BotFather`. |
| `TELEGRAM_MODE` | `str` | `polling` | No | Update ingestion mode (`polling` or `webhook`). Default is `polling`. |
| `TELEGRAM_POLL_TIMEOUT_SECONDS` | `int` | `25` | No | Long-polling HTTP timeout (1–60s) used when communicating with Telegram Bot API servers. |
| `TELEGRAM_WEBHOOK_URL` | `str` | `""` | Cond. | Public URL receiving Telegram update POSTs when `TELEGRAM_MODE=webhook`. |
| `TELEGRAM_MINIAPP_URL` | `str` | `""` | No | Dedicated Telegram Mini App URL (e.g. `https://market.subzone.cloud`). Overrides admin dashboard `/market` default. |
| `TELEGRAM_MINIAPP_JWT_SECRET` | `str` (Secret) | `""` | Cond. | Secret key used to sign and verify HMAC-SHA256 session JWTs for the Telegram WebApp. |
| `TELEGRAM_LOGIN_TICKET_TTL_SECONDS` | `int` | `90` | No | Lifetime in seconds for one-time Telegram in-chat login tickets (30–300s). |

---

## 3. Support & Notification Bot Infrastructure

| Variable | Type | Default | Required | Description |
| :--- | :--- | :--- | :---: | :--- |
| `SUPPORT_BOT_TOKEN` | `str` (Secret) | `""` | Cond. | Distinct Telegram token for the Customer Support Bot. Must NOT be the same as `TELEGRAM_BOT_TOKEN`. |
| `SUPPORT_CHAT_ID` | `int` / `str` | `0` | Cond. | Telegram chat/supergroup ID where customer support tickets are relayed. Negative IDs indicate groups. |
| `SUPPORT_ADMIN_IDS` | `list[int]` | `[]` | No | Comma-separated list or JSON list of Telegram user IDs permitted to answer support tickets. |
| `SUPPORT_ENABLED` | `bool` | `true` | No | Master switch for customer support relay functionality. |
| `SUPPORT_GROUP_CHAT_ID` | `int` / `str` | `None` | No | Dedicated channel or supergroup ID for purchase receipts and fulfillment notifications. Falls back to `SUPPORT_CHAT_ID`. |
| `SUPPORT_GENERAL_THREAD_ID` | `int` / `str` | `None` | No | Specific Telegram forum topic `message_thread_id` inside supergroups for notifications. |
| `PURCHASE_NOTIFICATION_SENDING_STALE_SECONDS` | `int` | `120` | No | Timeout (minimum 30s) after which a delivery stuck in `SENDING` state is marked stale for worker retry. |

---

## 4. Payment Gateway (Sha7nawy)

| Variable | Type | Default | Required | Description |
| :--- | :--- | :--- | :---: | :--- |
| `PAYMENT_GATEWAY_BASE_URL` | `str` | `https://gate.sha7nawy.com` | Cond. | API base URL for Sha7nawy Cash payment gateway. |
| `PAYMENT_GATEWAY_PUBLIC_KEY` | `str` | `""` | Cond. | Merchant public key provided by Sha7nawy. |
| `PAYMENT_GATEWAY_SECRET_KEY` | `str` (Secret) | `""` | Cond. | Merchant secret key used for Sha7nawy status lookup authentication and V2 webhook HMAC verification. |
| `PAYMENT_GATEWAY_WEBHOOK_SECRET`| `str` (Secret) | `""` | No | Legacy setting retained for compatibility; Sha7nawy V2 webhook signatures are verified with `PAYMENT_GATEWAY_SECRET_KEY`. |
| `PAYMENT_GATEWAY_WEBHOOK_VERIFY_STATUS` | `bool` | `true` | No | When `true`, initiates an active HTTP verification request to the gateway to double-check transaction state upon webhook receipt. |
| `PAYMENT_GATEWAY_TIMEOUT_SECONDS` | `float` | `20.0` | No | HTTP request timeout for outbound gateway calls (gt 0, le 120). |
| `PAYMENT_GATEWAY_MIN_AMOUNT` | `int` | `5` | No | Minimum allowable transaction amount in EGP. |
| `PAYMENT_GATEWAY_MAX_AMOUNT` | `int` | `10000` | No | Maximum allowable transaction amount in EGP. |
| `PAYMENT_GATEWAY_FEE_PERCENT` | `float` | `0.0` | **Important** | Estimated percentage fee charged by the payment gateway (e.g. `2.5`). Required if fail-closed is active. |
| `DEFAULT_PAYMENT_FEE_PERCENT` | `float` | `0.0` | No | Backward-compatible alias for `PAYMENT_GATEWAY_FEE_PERCENT`. |
| `GATEWAY_FEE_FAIL_CLOSED` | `bool` | `true` | No | If `true` and fee percent is `0.0`, all checkouts are blocked as a safeguard against uncalculated fee loss. |
| `GATEWAY_MINIMUM_PRICE_EGP` | `float` | `5.0` | No | Hard lower-bound transaction constraint enforced by the payment gateway contract. |

---

## 5. Supplier Provider A (InsightX Model A)

| Variable | Type | Default | Required | Description |
| :--- | :--- | :--- | :---: | :--- |
| `INSIGHTX_API_BASE_URL` | `str` | `https://api.insightxpro.store` | Cond. | Provider A API endpoint base URL. |
| `INSIGHTX_API_KEY` | `str` (Secret) | `""` | Cond. | Authentication token for Provider A. |
| `INSIGHTX_API_KEY_HEADER` | `str` | `Authorization` | No | HTTP header name for passing the API key. |
| `INSIGHTX_API_KEY_PREFIX` | `str` | `Bearer` | No | Prefix string for the authorization header value. |
| `INSIGHTX_PRODUCTS_PATH` | `str` | `/api/v1/products` | No | API route for catalog extraction. |
| `INSIGHTX_BALANCE_PATH` | `str` | `/api/v1/balance` | No | API route for supplier balance and currency checks. |
| `INSIGHTX_CREATE_ORDER_PATH` | `str` | `/api/v1/orders` | No | API route for order placement. |
| `INSIGHTX_ORDER_PATH` | `str` | `/api/v1/orders/{order_id}` | No | API route template for checking single order status. |
| `INSIGHTX_TEST_MODE` | `bool` | `false` | No | If true, sends X-Test-Mode: true on order placement for free rehearsals. |
| `INSIGHTX_TIMEOUT_SECONDS` | `float` | `20.0` | No | Outbound HTTP timeout for Provider A requests. |
| `INSIGHTX_USDT_TO_CUSTOMER_RATE`| `float` | `0.0` | **Important** | Operational exchange rate converting Provider A's USDT base cost to customer EGP. Must be `> 0` to enable sales. |

---

## 6. Supplier Provider B (Reseller API)

| Variable | Type | Default | Required | Description |
| :--- | :--- | :--- | :---: | :--- |
| `RESELLER_API_BASE_URL` | `str` | `https://cgpt-active.pro/telegram/api` | No | API endpoint base URL for Provider B. |
| `RESELLER_API_KEY` | `str` (Secret) | `""` | Cond. | Bearer token (`rsk_...`) for Provider B. Never print or log. |
| `RESELLER_API_TIMEOUT_SECONDS` | `float` | `20.0` | No | Outbound HTTP timeout for Provider B requests. |
| `RESELLER_API_UNIT_PRICE_EGP_RATE` | `float` | `0.0` | **Important** | Operational exchange rate converting Provider B's unit price to EGP. Must be `> 0` to allow checkout. |

---

## 7. Supplier Provider C (ProdSeller / ProSeller)

| Variable | Type | Default | Required | Description |
| :--- | :--- | :--- | :---: | :--- |
| `PRODSELLER_API_BASE_URL`<br>*(alias: `PROSELLER_API_BASE_URL`)* | `str` | `https://prodseller.com/v1` | No | API endpoint base URL for Provider C. |
| `PRODSELLER_API_KEY`<br>*(alias: `PROSELLER_API_KEY`)* | `str` (Secret) | `""` | Cond. | API key (`psk_...`) for Provider C. Never print or log. |
| `PRODSELLER_API_TIMEOUT_SECONDS`<br>*(alias: `PROSELLER_API_TIMEOUT_SECONDS`)* | `float` | `20.0` | No | Outbound HTTP timeout for Provider C requests. |
| `PRODSELLER_USDT_TO_CUSTOMER_RATE`<br>*(alias: `PROSELLER_USDT_TO_CUSTOMER_RATE`)* | `float` | `0.0` | Recommended / Optional | Operational exchange rate converting ProdSeller's USDT prices to customer EGP. Falls back to `INSIGHTX_USDT_TO_CUSTOMER_RATE` if 0. If neither rate is configured, products remain unavailable (fail-closed). Explicitly configuring this rate is recommended for independent pricing control. |

---

## 8. Web Admin Dashboard & Security

| Variable | Type | Default | Required | Description |
| :--- | :--- | :--- | :---: | :--- |
| `ADMIN_BOOTSTRAP_USERNAME` | `str` | `""` | No | Initial admin username created automatically at startup if absent in DB. |
| `ADMIN_BOOTSTRAP_PASSWORD` | `str` (Secret) | `""` | No | Initial admin password (hashed with bcrypt). |
| `ADMIN_BOOTSTRAP_ROLE` | `str` | `superadmin` | No | Role assigned to the bootstrap admin user. |
| `ADMIN_SESSION_COOKIE_NAME` | `str` | `subzone_admin_session` | No | Cookie name used for browser admin session tokens. |
| `ADMIN_SESSION_MAX_AGE_SECONDS`| `int` | `604800` (7d) | No | Session cookie TTL in seconds (min 300s). |
| `ADMIN_COOKIE_SECURE` | `bool` | `false` | No | Enforces `Secure` flag on admin session cookies. Must be `true` in production with HTTPS. |
| `ADMIN_COOKIE_SAMESITE` | `str` | `lax` | No | `SameSite` attribute for session cookies (`lax`, `strict`, `none`). |
| `ADMIN_COOKIE_DOMAIN` | `str` | `""` | No | Custom cookie domain scope for cross-subdomain sharing. |
| `CORS_ALLOWED_ORIGINS` | `str` | `http://localhost:3000,http://127.0.0.1:3000` | No | Comma-separated list of allowed CORS origins for the Admin API. |
| `ADMIN_DASHBOARD_URL` | `str` | `https://admin-dashboard-production-62ce.up.railway.app` | No | Public URL of the deployed Next.js Admin Dashboard. |
| `ADMIN_TELEGRAM_IDS` | `list[int]` | `[]` | No | Telegram user IDs granted in-chat administrative commands (`/admin`, `/sync`, etc.). |
| `ADMIN_API_KEY` | `str` (Secret) | `""` | No | Machine-to-machine API key for backend automation scripts. |

---

## 8. Pricing, Margins & Background Jobs

| Variable | Type | Default | Required | Description |
| :--- | :--- | :--- | :---: | :--- |
| `DEFAULT_CURRENCY` | `str` | `EGP` | No | Canonical display and ledger currency symbol. |
| `DEFAULT_MARKUP_TYPE` | `str` | `fixed` | No | Fallback pricing markup type (`fixed` or `percentage`). |
| `DEFAULT_MARKUP_VALUE` | `float` | `0.0` | No | Fallback markup magnitude added to supplier base cost. |
| `DEFAULT_RISK_RESERVE` | `float` | `0.0` | No | Fallback buffer added to cover currency fluctuations. |
| `MIN_PROFIT` | `float` | `0.0` | No | Hard minimum acceptable gross profit in EGP. |
| `PREFLIGHT_SUPPLIER_BALANCE_CHECK` | `bool` | `true` | No | Checks supplier wallet balance prior to initiating checkout. |
| `PREFLIGHT_SUPPLIER_BALANCE_FAIL_CLOSED` | `bool` | `true` | No | Fails checkout if supplier balance check encounters an error or insufficient funds. |
| `CATALOG_SYNC_SECONDS` | `int` | `900` (15m) | No | Periodic supplier catalog sync interval in seconds. |
| `FULFILLMENT_POLL_SECONDS` | `int` | `60` | No | Background worker polling interval for checking external fulfillment status. |
| `RATE_LIMIT_REQUESTS` | `int` | `20` | No | Standard rate limit quota per window for public endpoints. |
| `RATE_LIMIT_WINDOW_SECONDS` | `int` | `60` | No | Sliding window duration in seconds for public rate limiting. |
| `ADMIN_LOGIN_RATE_LIMIT_REQUESTS` | `int` | `5` | No | Rate limit quota for `/api/v1/admin/auth/login` per window. |
| `ADMIN_LOGIN_RATE_LIMIT_WINDOW_SECONDS` | `int` | `60` | No | Sliding window duration for admin login rate limiter. |
| `ADMIN_API_RATE_LIMIT_REQUESTS` | `int` | `120` | No | Rate limit quota for general admin API routes. |
| `ADMIN_API_RATE_LIMIT_WINDOW_SECONDS` | `int` | `60` | No | Sliding window duration for general admin API routes. |
