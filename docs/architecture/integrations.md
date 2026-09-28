# External Service Integrations

## 1. Integration Matrix

| Integration | Type | Protocol | Auth Mechanism | Endpoints Used | Timeout | Failure Recovery Strategy |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Sha7nawy Gateway (V2)** | Payment Gateway | HTTPS REST | Public Key (`Authorization`) & Secret Key | `POST /api/v2/payment/create`<br>`POST /api/v2/payment/confirm`<br>`GET /api/v2/payment/info/{reference}` | 20s | Status verification polling, idempotent webhooks, fail-closed fee protection |
| **InsightX Store** (Provider A) | Supplier API | HTTPS REST | `Authorization: Bearer <KEY>` | `GET /api/v1/health`<br>`GET /api/v1/products`<br>`GET /api/v1/balance`<br>`POST /api/v1/orders`<br>`GET /api/v1/orders/{id}` | 20s | Synchronous Model A code capture, balance preflight, review escalation |
| **Reseller API** (Provider B) | Supplier API | HTTPS REST | `Authorization: Bearer rsk_<KEY>` | `GET /v1/products`<br>`GET /v1/me`<br>`POST /v1/orders`<br>`GET /v1/orders/{id}` | 20s | Currency exchange rate guard, balance preflight, review escalation |
| **Telegram Bot API (Store)** | Messaging & Bot Platform | HTTPS REST | Bot Token in URL path | `getUpdates`, `sendMessage`, `sendPhoto`, `editMessageText`, `answerCallbackQuery`, `setMyCommands` | 25s (long poll) | Exponential backoff retry, HTML entity sanitization |
| **Telegram Bot API (Support)** | Support Messaging Relay | HTTPS REST | Dedicated Bot Token in URL path | `getUpdates`, `copyMessage`, `createForumTopic`, `sendMessage` | 25s (long poll) | Topic ID fallback, isolated process failure domain |

---

## 2. Sha7nawy Payment Gateway (V2)

### 2.1 Technical Profile
- **Base URL**: Configured via `PAYMENT_GATEWAY_BASE_URL`.
- **API Version**: V2 (`/api/v2/payment/...`).
- **Supported Methods**: Egyptian mobile wallets (`vf_cash` = Vodafone Cash, `or_cash` = Orange Cash, `et_cash` = Etisalat Cash).
- **Transaction Floor & Ceiling**: Default bounds are 5 EGP to 10,000 EGP.
- **Credential Separation**:
  - `PAYMENT_GATEWAY_PUBLIC_KEY`: Used exclusively for `POST /api/v2/payment/create` and `POST /api/v2/payment/confirm`.
  - `PAYMENT_GATEWAY_SECRET_KEY`: Used exclusively server-to-server for `GET /api/v2/payment/info/{reference}` and HMAC webhook signature verification (`x-sha7nawy-signature-256`).

### 2.2 Payment Creation Request (V2)
```http
POST /api/v2/payment/create HTTP/1.1
Host: <gateway_host>
Authorization: <PUBLIC_KEY>
Content-Type: application/json

{
  "order_id": "SZ-ORD-1234",
  "number": "01012345678",
  "amount": 150.00,
  "method": "vf_cash",
  "customer_name": "12345678",
  "description": "Order #SZ-ORD-1234",
  "webhook_url": "https://api.subzone.store/webhooks/payment"
}
```

### 2.3 Status Verification Over HTTP (V2)
The Subzone payment service implements mandatory V2 **status verification**:
1. When a webhook arrives at `/webhooks/payment`, the HMAC signature in `x-sha7nawy-signature-256` is validated using `PAYMENT_GATEWAY_SECRET_KEY`, and the payload is saved to `PaymentEvent`.
2. The service makes an authenticated server-to-server call:
   `GET /api/v2/payment/info/{reference}` using `PAYMENT_GATEWAY_SECRET_KEY`.
3. The order state transitions to `PAYMENT_CONFIRMED` **only** if the verified status from `/info` is `completed`, verified reference matches, AND the verified amount matches `Order.customer_amount`.

---

## 3. Supplier Provider A — InsightX Store

### 3.1 Technical Profile
- **Base URL**: `https://api.insightxpro.store` (configurable).
- **Documentation**: `https://api.insightxpro.store/docs`.
- **Auth**: `Authorization: Bearer <INSIGHTX_API_KEY>` or `X-API-Key: <INSIGHTX_API_KEY>`.
- **Base Currency**: USDT.
- **Conversion Rule**: Converted to EGP using `INSIGHTX_USDT_TO_CUSTOMER_RATE`. If rate is 0, products are marked unavailable.

### 3.2 Key Endpoints & Response Schema
- **Catalog**: `GET /api/v1/products` returns array of products with `id`, `name`, `price_usdt`, `stock`, `available`.
- **Balance**: `GET /api/v1/balance` returns `{"balance": "45.50", "currency": "USDT"}`.
- **Create Order**: `POST /api/v1/orders`
  - Headers: `Idempotency-Key: <internal_order_id>`
  - Body: `{"product_id": 27, "quantity": 1}`
  - Observed Live Contract: Synchronous fulfillment (Model A). Returns `HTTP 200` with `{"order": {"id": 1084, "status": "completed", "codes": ["KEY-ABCD-1234"]}}`.

> [!WARNING]
> **API Field Asymmetry**: In InsightX POST responses, the supplier order ID is returned under `order.id`. In GET lookup responses (`/api/v1/orders/{id}`), it is returned under `order.order_id`. The adapter normalizes both fields.

---

## 4. Supplier Provider B — Reseller API

### 4.1 Technical Profile
- **Base URL**: `https://cgpt-active.pro/telegram/api` (configurable).
- **Auth**: `Authorization: Bearer rsk_<RESELLER_API_KEY>`.
- **Base Currency**: USD/USDT units (inferred from balance messages).
- **Conversion Rule**: Converted to EGP using `RESELLER_API_UNIT_PRICE_EGP_RATE`. If 0, Reseller products remain disabled.

### 4.2 Key Endpoints
- `GET /v1/products`: List of available reseller products and current stock.
- `GET /v1/me`: Account information and wallet balance.
- `POST /v1/orders`: Places an order with buyer-supplied parameters (e.g. `email` for team invites).

---

## 5. Telegram Bot API Integration

### 5.1 Communication Protocols
- Both Store Bot and Support Bot utilize long-polling (`getUpdates`) with an HTTP timeout of 25 seconds.
- Requests use `httpx.Client` with connection pooling and explicit read timeouts of 30 seconds.

### 5.2 HTML Parsing & Formatting Safeguards
Telegram enforces strict HTML syntax. Unclosed tags or unescaped characters (`<`, `>`, `&`) cause the API to reject the message with `400 Bad Request: can't parse entities`.
- The helper `app.telegram:clean_telegram_markup()` strips or escapes unsafe HTML entities before delivery.
- Custom emoji tags (`<tg-emoji emoji-id="...">`) are validated against `TELEGRAM_EMOJI_ASSET_MANIFEST.json`.
