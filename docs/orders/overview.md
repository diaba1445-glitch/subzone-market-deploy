# Order Subsystem Overview

## 1. System Responsibilities

The Subzone Order Subsystem manages customer purchase commitments, orchestrates state transitions, enforces financial snapshots, and bridges customer payments to external supplier fulfillment:

```text
+─────────────────────────────────────────────────────────────────────────────+
|                               ORDER SUBSYSTEM                               |
+─────────────────────────────────────────────────────────────────────────────+
                                       │
                    ┌──────────────────┴──────────────────┐
                    ▼                                     ▼
     [ Checkout Session Engine ]               [ Order Lifecycle Engine ]
     - Active state locks                      - 12 canonical OrderStatus states
     - Quantity selection                      - Transition validation matrix
     - Team invite buyer inputs                - Financial snapshot persistence
                    │                                     │
                    └──────────────────┬──────────────────┘
                                       ▼
                         [ Fulfillment Dispatcher ]
                         - Multi-provider routing
                         - Synchronous code capture
                         - Customer delivery messaging
                         - Admin channel purchase alerts
```

---

## 2. Order Entity Schema Highlights (`app/models.py:297-360`)

- **Primary Identifiers**: `id: int` (database surrogate PK), `internal_order_id: str` (e.g. `SZ-ORD-88741`, formatted for customer reference).
- **Core Relationships**:
  - `user_id` &rarr; `User`
  - `product_id` &rarr; `Product`
  - `checkout_session_id` &rarr; `CheckoutSession` (Unique)
  - `payment` &rarr; `Payment` (1-to-1)
  - `supplier_order` &rarr; `SupplierOrder` (1-to-1)
  - `promocode_id` &rarr; `PromoCode`
- **Immutable Financial Snapshot Columns**:
  - `customer_price_egp`, `supplier_cost_egp`, `supplier_cost_usdt`, `exchange_rate_snapshot`, `gateway_fee_egp`, `risk_reserve_egp`, `profit_egp`.
- **Delivery & Input Storage**:
  - `delivery_result`: JSON dictionary containing `codes[]` and `delivery_instructions`.
  - `collected_inputs`: JSON dictionary containing customer inputs (e.g. email) for team invites.
  - `awaiting_input_correction`: Boolean flag indicating whether the order is paused in `FULFILLMENT_REVIEW` awaiting corrected buyer details.
