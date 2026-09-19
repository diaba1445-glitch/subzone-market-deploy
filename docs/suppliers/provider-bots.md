# Provider Bots & API Contracts

## 1. Provider A — InsightX Store

### 1.1 Technical Identity & Credentials
- **Slug**: `insightx`
- **Database ID**: `1` (Default provider)
- **Base URL**: `INSIGHTX_API_BASE_URL` (Default: `https://api.insightxpro.store`)
- **Documentation**: [api.insightxpro.store/docs](https://api.insightxpro.store/docs)
- **Authentication**: `Authorization: Bearer <INSIGHTX_API_KEY>` or `X-API-Key: <INSIGHTX_API_KEY>`
- **Cost Currency**: USDT (Converted via `INSIGHTX_USDT_TO_CUSTOMER_RATE`)

### 1.2 Endpoints & Contracts

#### Health Check
`GET /api/v1/health` &rarr; Returns `{"status": "ok"}`.

#### Balance Verification
`GET /api/v1/balance` &rarr; Returns `{"balance": "45.50", "currency": "USDT"}`.

#### Product Catalog
`GET /api/v1/products` &rarr; Returns list of objects:
```json
[
  {
    "id": 27,
    "name": "ChatGPT Plus 1 Month (Key)",
    "price_usdt": "10.50",
    "stock": 14,
    "available": true
  }
]
```

#### Order Placement (Model A — Synchronous Fulfillment)
`POST /api/v1/orders`
- **Headers**: `Idempotency-Key: <internal_order_id>`
- **Body**: `{"product_id": 27, "quantity": 1}`
- **Observed Response**:
```json
{
  "order": {
    "id": 1084,
    "product_id": 27,
    "quantity": 1,
    "status": "completed",
    "codes": ["KEY-ABCD-1234-EFGH"],
    "created_at": "2026-08-22T14:30:00Z"
  }
}
```

> [!WARNING]
> **API Field Asymmetry**:
> In POST `/api/v1/orders`, the supplier returns the order ID as `order.id`.
> In GET `/api/v1/orders/{id}`, the supplier returns it as `order.order_id`.
> The adapter in `app/providers/insightx.py` explicitly handles this discrepancy.

---

## 2. Provider B — Reseller API

### 2.1 Technical Identity & Credentials
- **Slug**: `reseller`
- **Database ID**: `2`
- **Base URL**: `RESELLER_API_BASE_URL` (Default: `https://cgpt-active.pro/telegram/api`)
- **Authentication**: `Authorization: Bearer rsk_<RESELLER_API_KEY>`
- **Cost Currency**: USD / USDT units (Converted via `RESELLER_API_UNIT_PRICE_EGP_RATE`)

### 2.2 Endpoints & Contracts

#### Balance Lookup
`GET /v1/me` &rarr; Returns user account details and current balance.

#### Product Catalog
`GET /v1/products` &rarr; Returns available digital items, stock, and unit prices.

#### Order Placement
`POST /v1/orders`
- **Body**: Accepts `product_id`, `quantity`, and customer-collected inputs (e.g. `email` for team invites).
- **Error Response Handling**:
  - `Balance $5.00 < required $22.50` &rarr; Raises `InsufficientBalanceError`.
  - `Invalid email parameter` &rarr; Raises `InvalidInputError`.
