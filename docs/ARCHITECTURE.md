# Subzone architecture assessment

## Repository inspection

The repository contained the Subzone application, branding assets, a Sha7nawy Gate Postman collection, a payment credential note, and an InsightX credential/reference note. The InsightX note contained a REST reference, so Phase 0.5 verified the documented read-only contract without exposing the credential or performing a write.

The credential notes are treated as secrets. They are not copied into source control, logs, Telegram messages, callback data, or client-side code.

## Chosen architecture

The application is a backend-centered Python service:

```text
Telegram Bot API ──> Telegram adapter ──┐
                                        v
                              FastAPI / service layer
                               │                 │
                               v                 v
                         Relational DB      Provider adapters
                                             ├─ Sha7nawy payment gateway
                                             └─ InsightX supplier
```

- FastAPI owns the health endpoint, payment webhook, and authenticated admin API.
- SQLAlchemy models and Alembic migrations provide the relational persistence boundary.
- The Telegram adapter only calls the backend services; it never receives or sends external provider credentials.
- Payment and supplier providers are interfaces. Business services do not make raw provider HTTP calls.
- A DB-backed checkout session prevents rapid repeated Buy actions from creating multiple logical orders.
- Order state transitions, payment events, supplier orders, ledger entries, audit logs, and notification delivery are persisted.

## Database schema

Core tables are `users`, `categories`, `products`, `pricing_rules`, `checkout_sessions`, `orders`, `payments`, `payment_events`, `supplier_orders`, `payment_transactions`, `supplier_transactions`, `refund_transactions`, `notification_deliveries`, and `audit_logs`.

Important unique keys include the internal order ID, payment idempotency key, gateway transaction ID/reference, webhook event ID, supplier idempotency key, supplier order ID, and checkout session order link. Order rows snapshot the customer price, supplier cost, payment fee, and risk reserve so historical reporting does not recalculate from current catalog prices.

## Payment integration boundary

The Sha7nawy Gate V2 specification documents:

- `POST /api/v2/payment/create` using the public key in the `Authorization` header (body includes `order_id`, `number`, `amount`, `method`, `customer_name`, `description`, `webhook_url`);
- `POST /api/v2/payment/confirm` using the public key with body `{"reference": reference}`;
- `GET /api/v2/payment/info/{reference}` using the secret key in the `Authorization` header;
- wallet methods `vf_cash`, `or_cash`, `et_cash`, `we_pay`, and `instapay`;
- rate-limit cooldown code `SH-4030` handling (2-minute window);
- webhook payloads signed with HMAC-SHA256 in header `x-sha7nawy-signature-256` (verified against `PAYMENT_GATEWAY_SECRET_KEY`), carrying delivery idempotency via `x-sha7nawy-delivery`.

The implementation verifies webhook claims by validating the HMAC signature, enforcing event and delivery idempotency, and querying the gateway status endpoint `GET /api/v2/payment/info/{reference}` with the server-only secret key to match the reference, amount, and transaction status before any order or wallet balance mutations occur.

## Supplier integration boundary

Phase 0.5 verified the InsightX base URL, `Authorization: Bearer <key>` and `X-API-Key: <key>` authentication forms, and these read-only paths: `/api/v1/health`, `/api/v1/products`, `/api/v1/balance`, `/api/v1/orders`, and `/api/v1/orders/{order_id}`. The observed product schema exposes numeric `id`, `name`, `price_usdt`, `price`, `base_price_usdt`, `stock`, and `available`; amounts are USDT. The create-order request is `POST /api/v1/orders` with `{product_id: <int>, quantity: <int>}` and a required `Idempotency-Key` header.

Phase 0.6 executed ONE controlled live order (2026-08-22, product ID 27, qty 1). The observed create-order response is `HTTP 200`, envelope `{"order": {...}}`, supplier order ID field is `order.id` (POST) / `order.order_id` (GET — critical asymmetry). Fulfillment model is **synchronous (Model A)**: activation codes (`codes[]`) are returned immediately in the POST response when `status == "completed"`. Delivery codes are sensitive and must not be logged or exposed outside the owning user's Telegram session. The full contract is documented in `docs/INSIGHTX_API_CONTRACT.md`.

Because customer payments default to EGP while InsightX costs are USDT, catalog synchronization requires an explicitly configured `INSIGHTX_USDT_TO_CUSTOMER_RATE`. No silent currency equivalence is allowed. Historical orders must snapshot supplier cost and customer price at order creation time.

## Order state machine

```text
PENDING_PAYMENT -> PAYMENT_CREATED -> PAYMENT_PENDING -> PAYMENT_CONFIRMED
                                                         |
                                                         v
                                          FULFILLMENT_PENDING
                                           |              |
                                           v              v
                                  FULFILLMENT_PROCESSING  FULFILLMENT_REVIEW
                                           |
                                           v
                                      FULFILLED
```

Failure, cancellation, and refund states are explicit. A payment webhook can be delivered repeatedly; a unique persisted event plus order/payment state validation makes processing idempotent. A supplier order is created with the internal order ID as its idempotency key and is never recreated when a supplier order ID already exists.

## Telegram UX

The bot exposes Store, My Orders, Payments, Promotions, Account, and Support. Catalog browsing uses the local cache. Checkout stores its active state in the database, asks for an Egyptian wallet method and number, creates a payment request, and gives provider-specific instructions. Customer-visible order screens expose only safe payment/order/fulfillment information.

## Security model

All credentials are environment-only. Webhook processing is server-to-server and status-verified. Admin API access requires `ADMIN_API_KEY`; Telegram admin actions use `ADMIN_TELEGRAM_IDS`. Callback data contains opaque local IDs, not secrets. Structured logs redact credential-like fields and delivery results. Rate limiting, request validation, audit records, DB constraints, and HTTPS deployment settings are included.

## Implementation plan

1. Foundation: settings, structured logging, DB models, Alembic, provider interfaces, pricing, and state machine.
2. Catalog and Telegram: local catalog, user registration, checkout sessions, orders, notifications, and support UX.
3. Integrations: documented Sha7nawy adapter, contract-safe InsightX adapter, webhook verification, sync, fulfillment, retry, and margin protection.
4. Operations: admin API, health/deployment files, tests, and an explicit report of unverified external integration work.
