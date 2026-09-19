# Feature Flags and Operational Switches

This document provides a detailed catalog of feature toggles, fail-closed safety mechanisms, and operational switches across the Subzone Market ecosystem.

---

## 1. Fail-Closed Financial Safeguards

Subzone adheres strictly to a **Fail-Closed** design pattern for all financial, currency, and stock computations. When operational constants are absent or uncertain, the system disables checkout rather than risking undercharging or unfulfillable sales.

```mermaid
flowchart TD
    Start([Checkout Request]) --> RateCheck{Supplier Rate > 0?}
    RateCheck -- No --> BlockZeroRate[BR-010: Block Checkout - Rate Undefined]
    RateCheck -- Yes --> FeeCheck{Gateway Fee > 0 OR FailClosed=False?}
    FeeCheck -- No --> BlockZeroFee[BR-004: Block Checkout - Unconfigured Gateway Fee]
    FeeCheck -- Yes --> PreflightCheck{Preflight Balance Enabled?}
    PreflightCheck -- Yes --> BalCheck{Supplier Balance >= Cost?}
    BalCheck -- No / Error & FailClosed=True --> BlockBal[BR-016: Block Checkout - Insufficient Supplier Balance]
    BalCheck -- Yes --> AllowOrder([Proceed to Payment Creation])
    PreflightCheck -- No --> AllowOrder
```

### 1.1 `GATEWAY_FEE_FAIL_CLOSED`
- **Location:** [app/config.py](file:///d:/subzone_market/app/config.py#L108)
- **Default:** `True`
- **Behavior:** When `True`, if `PAYMENT_GATEWAY_FEE_PERCENT` is `0.0`, the system treats the gateway fee as unknown. All customer products are marked unavailable for purchase (`Product.is_available = False`), and checkout attempts return an explicit configuration error.
- **Operational Override:** Can be set to `False` in test environments or if the operator absorbs payment gateway fees without charging customer markup.

### 1.2 `INSIGHTX_USDT_TO_CUSTOMER_RATE` Safeguard
- **Location:** [app/config.py](file:///d:/subzone_market/app/config.py#L94), [app/pricing.py](file:///d:/subzone_market/app/pricing.py)
- **Default:** `0.0`
- **Behavior:** If this rate is zero, Provider A products cannot be priced. The pricing calculator marks `effective_price = 0` and sets `is_available = False`. Prevents products from being sold for zero currency or at negative margin.

### 1.3 `RESELLER_API_UNIT_PRICE_EGP_RATE` Safeguard
- **Location:** [app/config.py](file:///d:/subzone_market/app/config.py#L62)
- **Default:** `0.0`
- **Behavior:** If this rate is zero, Provider B products cannot be priced. Products are synced into `ResourceProduct` but cannot be purchased.

### 1.4 `PREFLIGHT_SUPPLIER_BALANCE_CHECK` & `PREFLIGHT_SUPPLIER_BALANCE_FAIL_CLOSED`
- **Location:** [app/config.py](file:///d:/subzone_market/app/config.py#L103-L104), [app/services/capacity.py](file:///d:/subzone_market/app/services/capacity.py), [app/services/orders.py](file:///d:/subzone_market/app/services/orders.py)
- **Defaults:** `True`, `True`
- **Behavior:**
  - `preflight_supplier_balance_check=true`: Enables pre-flight supplier capacity and balance checks before generating payment links, debiting wallets, or accepting checkout.
  - `preflight_supplier_balance_fail_closed=true` (Default): If supplier capacity cannot be verified (e.g. supplier API unreachable, 404, network error, or timeout), effective supplier capacity is treated as zero (`available_quantity = 0`, `is_purchasable = False`) and affected purchases are blocked at checkout before any payment or wallet debit occurs. Stale cached balances are rejected for live purchasability, and production suppliers cannot fall back to artificial infinite balances.
  - `preflight_supplier_balance_fail_closed=false`: Existing graceful-degradation behavior may use stale cached capacity or development fallback where supported.

---

## 2. Infrastructure & Mode Switches

### 2.1 `TELEGRAM_MODE`
- **Values:** `polling` (default) | `webhook`
- **Behavior:**
  - `polling`: Uses `httpx.AsyncClient` long-polling (`getUpdates` loop in [app/main.py](file:///d:/subzone_market/app/main.py)) with conflict prevention and cooperative task cancellation.
  - `webhook`: Registers an HTTPS webhook endpoint (`/api/v1/telegram/webhook`) with Telegram servers. Requires `TELEGRAM_WEBHOOK_URL`.

### 2.2 `SUPPORT_ENABLED`
- **Location:** [app/config.py](file:///d:/subzone_market/app/config.py#L79), [app/support_bot.py](file:///d:/subzone_market/app/support_bot.py)
- **Default:** `True`
- **Behavior:** Toggles the customer support ticket relay system. If set to `False`, the customer support bot stops listening to messages, and the Store Bot hides the support contact button or notifies users that support is temporarily offline.

### 2.3 `PAYMENT_GATEWAY_WEBHOOK_VERIFY_STATUS`
- **Location:** [app/config.py](file:///d:/subzone_market/app/config.py#L29), [app/api.py](file:///d:/subzone_market/app/api.py)
- **Default:** `True`
- **Behavior:** When an incoming webhook announces a successful payment, the backend immediately initiates a synchronous outbound GET request to the gateway's status endpoint to confirm authenticity directly from the gateway authority, preventing spoofed webhook fulfillment even if webhook secrets are compromised.

### 2.4 `AUTO_CREATE_TABLES`
- **Location:** [app/config.py](file:///d:/subzone_market/app/config.py#L17)
- **Default:** `False`
- **Behavior:** When `False`, the application relies purely on Alembic migrations (`alembic upgrade head`). Prevents dev-time `create_all()` from colliding with production schema versions.

---

## 3. Product-Level Operational Flags

In addition to global environment toggles, individual products support granular database flags managed via the Admin Dashboard or Telegram admin commands:

| Database Column | Default | Description | Impact |
| :--- | :---: | :--- | :--- |
| `store_visible` | `True` | Master catalog visibility toggle. | When `False`, the product is completely hidden from customer search, category listings, and direct bot links. |
| `sync_locked` | `False` | Protects product metadata from supplier overrides. | When `True`, automated catalog sync jobs (`CATALOG_SYNC_SECONDS`) will not overwrite title, description, or custom pricing. |
| `is_custom_pricing` | `False` | Toggles dynamic pricing vs fixed price override. | When `True`, ignores markup formulas and applies `fixed_price_override`. |
| `is_archived` | `False` | Soft deletion flag. | Soft-deleted products are hidden from admins and customers without breaking historical order references. |
