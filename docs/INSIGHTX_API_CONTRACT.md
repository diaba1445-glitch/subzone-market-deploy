# InsightX API contract — Phase 0.6 live-contract discovery

Discovery date: 2026-08-22
Phase 0.5 established read-only contract. Phase 0.6 executed ONE controlled real supplier order.

Status: **READY_FOR_SUPPLIER_FULFILLMENT** — create-order response contract fully verified.

---

## Authentication

| Form | Header | Value |
|------|--------|-------|
| Bearer (default) | `Authorization` | `Bearer <key>` |
| Direct key | `X-API-Key` | `<key>` |

Evidence: **OBSERVED** — both forms returned HTTP 200 for products; invalid key returned HTTP 401.
Health (`/api/v1/health`) requires no authentication.

---

## Base URL

```text
https://api.insightxpro.store
```

Documentation: [https://api.insightxpro.store/docs](https://api.insightxpro.store/docs)
Evidence: **OBSERVED** — live probes Phase 0.5/0.6 and bot announcement 2026-09-19 (verified live via health probe).

---

## Products

```text
GET /api/v1/products
```

Evidence: **OBSERVED** — live HTTP 200 with 22 products.

Response envelope:
```json
{ "products": [ { ... } ] }
```

| Field | Type | Observed | Meaning |
|-------|------|----------|---------|
| `id` | integer | YES | Supplier product identifier |
| `name` | string | YES | Display name |
| `price_usdt` | number | YES | Supplier cost in USDT |
| `price` | number | YES | Equal to `price_usdt` in all observed items |
| `base_price_usdt` | number | YES | Equal to `price_usdt` in all observed items |
| `stock` | integer | YES | Available stock count |
| `available` | boolean | YES | Supplier availability flag |

No description, category, duration, or delivery-type fields appeared in any observed product.
A separate product-detail endpoint is not documented. `get_product()` resolves from the catalog.

---

## Balance

```text
GET /api/v1/balance
```

Evidence: **OBSERVED** — live HTTP 200 (Phase 0.5 and Phase 0.6).

Response:
```json
{
  "balance_usdt": 1.04,
  "key_prefix": "isk_live_...",
  "status": "active",
  "rate_limit_per_min": 60,
  "recent_transactions": []
}
```

`balance_usdt` is normalised to `balance` with currency `USDT`.

---

## Create Order

```text
POST /api/v1/orders
```

Evidence: **OBSERVED** — ONE live order executed 2026-08-22T12:59:45Z.

### Request

```http
POST /api/v1/orders
Authorization: Bearer <key>
Content-Type: application/json
Idempotency-Key: <unique string per attempt>

{"product_id": 27, "quantity": 1}
```

`product_id` **must** be sent as an integer. The API rejects string product IDs with:
`{"error": "product_id (int) required"}`.

### Response

HTTP status: **200** (observed)

```json
{
  "order": {
    "id": 59,
    "product_id": 27,
    "quantity": 1,
    "unit_price_usdt": 1.0,
    "price": 1.0,
    "total_usdt": 1.0,
    "status": "completed",
    "codes": ["<activation_code>"],
    "delivered_codes": ["<activation_code>"],
    "idempotency_key": "<sent_key>",
    "created_at": "2026-08-22T12:59:45.764764+00:00",
    "completed_at": "2026-08-22T12:59:46.871626+00:00",
    "error": null
  }
}
```

### POST response field reference

| Field | Type | Meaning |
|-------|------|---------|
| `order.id` | integer | **Supplier order ID** (POST uses `id`, not `order_id`) |
| `order.product_id` | integer | The ordered product |
| `order.quantity` | integer | Quantity ordered |
| `order.unit_price_usdt` | number | Unit cost USDT |
| `order.price` | number | Equal to `unit_price_usdt` |
| `order.total_usdt` | number | Total cost USDT |
| `order.status` | string | `"completed"` observed |
| `order.codes` | string[] | **Delivery codes** — sensitive |
| `order.delivered_codes` | string[] | Same codes — present in POST only |
| `order.idempotency_key` | string | Echo of the sent key |
| `order.created_at` | ISO-8601 UTC | Order creation timestamp |
| `order.completed_at` | ISO-8601 UTC | Fulfillment timestamp |
| `order.error` | string\|null | `null` on success |

---

## Supplier Order ID

The supplier's unique order identifier is:

| Endpoint | Field | Type |
|----------|-------|------|
| `POST /api/v1/orders` | `order.id` | integer |
| `GET /api/v1/orders/{id}` | `order.order_id` | integer |

> ⚠️ **Critical asymmetry**: POST response uses `id`; GET response uses `order_id`. Both represent the same value. The provider normalises both to `supplier_order_id` (string).

---

## Order Status

```text
GET /api/v1/orders/{order_id}
```

Evidence: **OBSERVED** — verified against order 59 immediately after creation.

Response envelope:
```json
{
  "order": {
    "order_id": 59,
    "product_id": 27,
    "product_name": "Quillbot Premium 1 Months",
    "amount_usdt": 1.0,
    "price": 1.0,
    "quantity": 1,
    "status": "completed",
    "codes": ["<activation_code>"],
    "coupons": ["<activation_code>"],
    "created_at": "2026-08-22T12:59:45.764764+00:00",
    "unit_price_usdt": 1.0,
    "completed_at": "2026-08-22T12:59:46.871626+00:00"
  }
}
```

GET differs from POST: `order_id` instead of `id`; `coupons` instead of `delivered_codes`; `amount_usdt` instead of `total_usdt`; adds `product_name`.

---

## Order History

```text
GET /api/v1/orders
```

Evidence: **OBSERVED** — returns last 50 orders as `{"orders": [...]}`.
Filtering and pagination: **UNKNOWN**.

---

## Fulfillment Model

**Model A — synchronous immediate delivery.**

Evidence: **OBSERVED** — order status was `completed` and codes were present in the
`POST /api/v1/orders` response body. The `created_at` and `completed_at` timestamps
differ by approximately 1 second, confirming near-instant supplier fulfillment.

No polling of `GET /api/v1/orders/{id}` is required for happy-path fulfillment.
The GET endpoint exists and is verified, but is needed only for status reconciliation
and manual recovery, not for normal checkout.

---

## Status Vocabulary

| InsightX status | Evidence | Internal mapping | Subzone state path |
|-----------------|----------|------------------|--------------------|
| `completed` | **OBSERVED** | `COMPLETED` | → `FULFILLED` |
| `pending` | DOCUMENTED | `PENDING` | → `FULFILLMENT_PROCESSING` |
| `processing` | INFERRED | `PROCESSING` | → `FULFILLMENT_PROCESSING` |
| `failed` | INFERRED | `FAILED` | → `FAILED` |
| `cancelled` | INFERRED | `CANCELLED` | → `FAILED` / human review |
| any other | — | `UNKNOWN` | → `FULFILLMENT_REVIEW` |

Unknown statuses **must never be auto-classified as successful**. They route to
`FULFILLMENT_REVIEW` for human inspection.

---

## Delivery Payload

Evidence: **OBSERVED** — order 59 returned a 12-character activation code.

```text
Delivery payload:  PRESENT
Sensitive:         YES
Delivery type:     Activation code / coupon
Fields (POST):     codes[], delivered_codes[]
Fields (GET):      codes[], coupons[]
```

Handling rules:
- Do not log raw delivery code values.
- Redact from exception messages and stack traces.
- Restrict to the owning Telegram user only.
- Store only what is necessary; record delivery timestamp and status.
- Consider application-level encryption at rest.
- Prevent accidental duplicate delivery (delivery idempotency via DB unique constraint).

---

## Error Handling

| Condition | HTTP | Response | Evidence |
|-----------|-----:|----------|----------|
| Invalid or missing API key | 401 | `{"error": "invalid or missing API key"}` | OBSERVED |
| Missing / wrong type product_id | 400 | `{"error": "product_id (int) required"}` | OBSERVED (initial test with string body) |

All other supplier error statuses: **UNKNOWN** — not deliberately triggered.

---

## Idempotency

`Idempotency-Key` is required for `POST /api/v1/orders`.
Evidence: **DOCUMENTED** — the supplier reference explicitly requires it.

The key is echoed back in the `order.idempotency_key` field of the response.

Duplicate-order replay behavior: **UNKNOWN** — no safe duplicate POST was performed.
Subzone's primary protection is a DB-level unique constraint on `supplier_orders.idempotency_key` that prevents a second fulfillment attempt for the same internal order.

---

## Currency Handling

InsightX costs are denominated in **USDT**.
Subzone customer payments are in **EGP** by default.

These values are kept strictly separate:

| Field | Meaning |
|-------|---------|
| `supplier_cost_usdt` | What InsightX charges (USDT) |
| `INSIGHTX_USDT_TO_CUSTOMER_RATE` | Operational pricing rate (not an authoritative exchange rate) |
| `customer_price_egp` | What the customer pays (EGP, set by pricing rules) |

Do not silently equate 1 USDT = 1 USD = fixed EGP. Historical orders must retain their original price snapshots.

---

## Rate Limits

| Limit | Value | Evidence |
|-------|-------|----------|
| Requests per minute per key | 60 | DOCUMENTED + `rate_limit_per_min` in balance response |
| Orders per minute per account | 10 | DOCUMENTED |
| Rate-limit error response | — | UNKNOWN |

---

## Retry Policy

- GET endpoints: safe to retry on timeout or transient 5xx with bounded exponential backoff.
- Do not retry 401 or contract errors.
- `POST /api/v1/orders`: **never blindly retry a timed-out request**. Before any retry attempt, call `GET /api/v1/orders/{idempotency_key_or_supplier_id}` to determine whether the order was created. Only retry if confirmed absent.

---

## Confirmed Endpoint Matrix

| Capability | Method | Path | Confirmed |
|------------|--------|------|-----------|
| Health | GET | `/api/v1/health` | YES — live HTTP 200, no auth |
| Products | GET | `/api/v1/products` | YES — live HTTP 200 |
| Product detail | — | — | No separate endpoint documented |
| Balance | GET | `/api/v1/balance` | YES — live HTTP 200 |
| Create order | POST | `/api/v1/orders` | YES — live HTTP 200, full response observed |
| Order status | GET | `/api/v1/orders/{order_id}` | YES — live HTTP 200 verified after test order |
| Order history | GET | `/api/v1/orders` | YES — live HTTP 200 |

---

## Evidence / Sources

1. `telegram_bot/OG STORE API KEY (insight store).txt` — API reference, base URL, authentication, endpoints, order body, idempotency requirement, currency, rate limits. Phase 0.5.
2. Live read-only probes 2026-08-22 (Phase 0.5): health, products, balance, orders.
3. Live authentication checks 2026-08-22 (Phase 0.5): Bearer and X-API-Key both verified.
4. ONE controlled live order 2026-08-22T12:59:45Z (Phase 0.6): product ID 27, qty 1, supplier order ID 59, status `completed`, codes present. Idempotency key `TEST-SUBZ-LIVE-a357c80f-1089-45b7-a7c0-127f8080461f`. Immediately verified via GET /api/v1/orders/59.
