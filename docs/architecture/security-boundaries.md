# Security Boundaries & Trust Domains

## 1. Trust Domains

The Subzone platform establishes five distinct trust domains with strict perimeter enforcement:

```text
[ UNTRUSTED ]               [ UNTRUSTED ]                [ SEMI-TRUSTED ]
  Public Web Traffic         Telegram User Input          Payment Webhooks
       │                          │                             │
       │ (Rate Limiting)          │ (InputCollector Validation) │ (HMAC / Status Verify)
       ▼                          ▼                             ▼
+─────────────────────────────────────────────────────────────────────────────+
|                         APPLICATION TRUST PERIMETER                         |
|                                                                             |
|  [ PRIVILEGED ]                       [ INTERNAL BACKEND CORE ]             |
|  - Web Admin (Session + CSRF)         - Relational Database (SQLAlchemy)    |
|  - Service Account (ADMIN_API_KEY)    - State Machine Transitions           |
|  - Telegram Admin (/admin Allowlist)  - Immutable Financial Snapshots       |
|                                                                             |
+──────────────────────────────────────┬──────────────────────────────────────+
                                       │
                                       ▼ (Server-to-Server Only / No Leaks)
                             [ EXTERNAL PROVIDERS ]
                             - Sha7nawy Gateway
                             - InsightX Supplier
                             - Reseller Supplier
```

---

## 2. Boundary Enforcement Mechanisms

### 2.1 Web Administration Boundary (`/api/v1/admin/*`)
- **Authentication**:
  - Web users must hold an active server-side session in `admin_sessions`.
  - The session token is transmitted via an `HttpOnly`, `SameSite=Lax` cookie (`subzone_admin_session`).
- **CSRF Protection (Double-Submit Pattern)**:
  - Any mutating HTTP request (`POST`, `PUT`, `PATCH`, `DELETE`) must include the matching `X-CSRF-Token` header corresponding to the readable `subzone_csrf_token` cookie.
- **Telegram Single-Use Login Tickets**:
  - Authorized Telegram administrators (`ADMIN_TELEGRAM_IDS`) can generate web login links using `/dashboard`.
  - The ticket is stored as a SHA-256 hash (`AdminTelegramLoginTicket.ticket_hash`), expires in 90 seconds, and is immediately invalidated upon first use (`used_at`).

### 2.2 Service-to-Service Boundary (`/api/admin/*`)
- Scripted, CI, or internal programmatic integrations authenticate via `X-Admin-Key` or `Authorization: Bearer <ADMIN_API_KEY>`.
- Verified in `app/security.py:admin_api_guard()`.

### 2.3 Customer Mini App Boundary (`/api/v1/market/*`)
- **InitData Validation**:
  - The client submits `window.Telegram.WebApp.initData`.
  - `app/services/customer_auth.py:validate_telegram_init_data()` parses the key-value string, extracts the `hash`, computes the HMAC-SHA256 signature using a secret key derived from `TELEGRAM_BOT_TOKEN`, and compares the result in constant time.
- **Session Token**:
  - Validated users receive an HMAC-SHA256 customer session token encoding their Telegram ID and expiration time.
  - Endpoints verify this token via `get_current_customer` or `get_optional_customer`.

### 2.4 Rate Limiting Perimeter (`app/main.py:120-150`)
- **Login Rate Limiter**: 5 attempts per 60 seconds per IP (`/auth/login`, `/auth/telegram/exchange`, `/market/auth/telegram`).
- **Admin API Rate Limiter**: 120 requests per 60 seconds per IP for authenticated admin endpoints.
- **Public Rate Limiter**: 20 requests per 60 seconds per IP for general public routes.

---

## 3. Data Protection & Secrets Hygiene

### 3.1 Financial Totals Integrity
- The client NEVER supplies amounts, fees, or discount totals.
- All totals are calculated server-side from `Product.customer_price`, `PricingSettings`, and active `PromoCode` records.

### 3.2 Sensitive Data Redaction
1. **Wallet Numbers**:
   - Customer mobile wallet numbers are used in memory solely during the initial `POST /api/v2/payment/create` call.
   - The database stores only the last 4 digits: `Payment.wallet_number_last4` (`String(4)`).
2. **Digital Activation Codes & Credentials**:
   - Delivery codes returned by suppliers (`codes[]`) are stored in `SupplierOrder.delivery_result` and `Order.delivery_result`.
   - Codes are strictly omitted from application logs, error payloads, and administrative overview listings.
   - Codes are transmitted exclusively to the owning customer's private chat or authenticated Mini App session.
3. **Buyer Inputs (Team Invites)**:
   - Passwords and emails collected during checkout are stored in `Order.collected_inputs` to fulfill the order.
   - These values are excluded from standard logging.

### 3.3 Zero Secrets in Source Code & Version Control
- All API keys (`INSIGHTX_API_KEY`, `RESELLER_API_KEY`, `PAYMENT_GATEWAY_SECRET_KEY`, `ADMIN_API_KEY`, `TELEGRAM_BOT_TOKEN`) must be supplied via environment variables.
- Default values in code are empty strings or safe mock values.
