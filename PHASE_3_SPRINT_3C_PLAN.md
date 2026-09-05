# PHASE 3 — SPRINT 3C AUDIT & IMPLEMENTATION PLAN
**Operations Management: Orders + Customers**

**Audit Date:** September 5, 2026  
**Auditor:** Antigravity / AI Senior System Auditor & Architect  
**Scope:** Sprint 3C Operations Module Audit & UI Implementation Plan  
**Target Routes:** `/orders`, `/orders/[id]`, `/customers`, `/customers/[id]`

---

## 1. Executive Summary

Sprint 3C introduces operational management for **Orders** and **Customers** to the Subzone Next.js Admin Dashboard. Following the successful sign-off and verification of Sprint 3A (Authentication & Foundations) and Sprint 3B (Catalog, Categories & Pricing), this audit establishes the exact API contracts, domain boundaries, security invariants, and UI specifications required before any frontend code is authored.

### Key Audit Findings:
1. **Backend API Readiness:** The FastAPI backend already exposes all required endpoints for Orders and Customers under `/api/v1/admin/orders` and `/api/v1/admin/customers`. All 5 endpoints are fully implemented, authenticated, covered by 90 automated tests in `tests/test_admin_phase2b.py`, and verified in the 1189-test regression suite.
2. **Immutable Financial Snapshots:** The `Order` model contains historical snapshot fields (`customer_price_egp`, `supplier_cost_egp`, `gateway_fee_egp`, `risk_reserve_egp`, `profit_egp`, `exchange_rate_snapshot`) that are captured at checkout and never recalculated. These fields are strictly **read-only** in the admin API. The PATCH endpoint does not permit financial modifications.
3. **State Machine Enforcement:** Order status mutations are governed strictly by the canonical state machine in `app/state_machine.py`. The admin PATCH endpoint (`PATCH /api/v1/admin/orders/{id}`) validates transitions against `ALLOWED_TRANSITIONS`. Invalid transitions are rejected with HTTP 409 Conflict. Direct status assignment without state machine validation is architecturally impossible.
4. **Mandatory Transition Audit Reason:** Every status change executed by an admin requires a mandatory, non-empty, non-whitespace `reason` string, which is recorded in both the legacy `AuditLog` and Phase 1 `AdminAuditLog`.
5. **Customer Domain Boundary (Read-Only):** The Subzone domain model does not support customer moderation, banning, blocking, identity editing, or wallet balance adjustments. Customer data is strictly **read-only**.
6. **No Admin Refund Initiation:** The backend contains a `RefundTransaction` database model for recording refunds, but does NOT expose an administrative refund initiation endpoint. Orders can be transitioned to `REFUND_PENDING` or `REFUNDED` if permitted by the state machine, but executing gateway refunds from the dashboard is strictly **out of scope**.
7. **Sensitive Data Protection:** The backend response schemas rigorously sanitize sensitive customer and supplier data. Customer buyer inputs (`collected_inputs`) and supplier delivery payloads are masked to simple boolean flags (`has_collected_inputs`, `has_delivery_result`), and wallet numbers are masked to the last 4 digits (`wallet_number_last4`). Raw payment or supplier responses are never returned.

---

## 2. Existing Backend Endpoints

The backend exposes exactly 5 endpoints for Orders and Customers:

| Domain | Method | Endpoint | Purpose | Mutation / Read | Authentication & CSRF |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Orders** | `GET` | `/api/v1/admin/orders` | Paginated, filtered, searchable list of orders | Read-Only | Session Cookie (`get_current_admin`), No CSRF |
| **Orders** | `GET` | `/api/v1/admin/orders/{order_id}` | Detailed, sanitized order profile with financial snapshots and allowed transitions | Read-Only | Session Cookie (`get_current_admin`), No CSRF |
| **Orders** | `PATCH` | `/api/v1/admin/orders/{order_id}` | Transition order status with mandatory audit reason | **Mutation** | Session Cookie (`get_current_admin`), **CSRF Required** (`X-CSRF-Token`) |
| **Customers** | `GET` | `/api/v1/admin/customers` | Paginated, searchable list of customers with aggregated spending & order counts | Read-Only | Session Cookie (`get_current_admin`), No CSRF |
| **Customers** | `GET` | `/api/v1/admin/customers/{customer_id}` | Detailed customer profile with order history and giveaway participations | Read-Only | Session Cookie (`get_current_admin`), No CSRF |

### Detailed Endpoint Specifications

#### 1. `GET /api/v1/admin/orders`
- **Query Parameters:**
  - `page`: `int` (default: 1, ge: 1)
  - `page_size`: `int` (default: 25, ge: 1, le: 200)
  - `status`: `str | None` (filter by exact `OrderStatus`)
  - `product_id`: `int | None` (filter by catalog product ID)
  - `date_from`: `datetime | None` (inclusive UTC lower bound on `created_at`)
  - `date_to`: `datetime | None` (inclusive UTC upper bound on `created_at`)
  - `search`: `str | None` (case-insensitive substring match on `internal_order_id`, exact match on integer `telegram_user_id`, or substring match on `username`)
  - `sort_by`: `str` (allowlist: `created_at`, `id`, `updated_at`, `status`, `customer_amount`; default: `created_at`)
  - `sort_dir`: `str` (`asc` or `desc`; default: `desc`)
- **Response Model:** `AdminOrderListResponse`
  - `items`: `list[AdminOrderListItem]` (`id`, `internal_order_id`, `status`, `quantity`, `customer_amount`, `currency`, `customer_id`, `telegram_user_id`, `username`, `product_id`, `product_name`, `failure_reason`, `created_at`, `updated_at`, `payment_status`, `supplier_status`)
  - `total`: `int`
  - `page`: `int`
  - `page_size`: `int`
  - `total_pages`: `int`

#### 2. `GET /api/v1/admin/orders/{order_id}`
- **Path Parameter:** `order_id` (`int`)
- **Response Model:** `AdminOrderDetailResponse`
  - Identifiers: `id`, `internal_order_id`, `status`, `quantity`, `currency`
  - Financial Snapshots (Immutable): `customer_price`, `customer_amount`, `supplier_cost`, `payment_fee`, `risk_reserve`, `gross_profit`, `net_profit`, `supplier_cost_egp`, `gateway_fee_egp`, `risk_reserve_egp`, `customer_price_egp`, `profit_egp`, `supplier_cost_usdt`, `exchange_rate_snapshot`
  - Status Details: `failure_reason`, `awaiting_input_correction`, `has_collected_inputs` (boolean)
  - Related Objects:
    - `customer`: `AdminOrderCustomerSummary` (`id`, `telegram_user_id`, `username`, `first_name`, `last_name`)
    - `product`: `AdminOrderProductSummary` (`id`, `name`, `supplier_product_id`)
    - `payment`: `AdminOrderPaymentSummary` (`id`, `status`, `amount`, `currency`, `wallet_method`, `wallet_number_last4`, `gateway_transaction_id`, `gateway_reference`, `provider_status`, `created_at`, `updated_at`)
    - `supplier_order`: `AdminOrderSupplierSummary` (`id`, `status`, `supplier_order_id`, `has_delivery_result`, `created_at`, `updated_at`, `fulfilled_at`)
  - Timestamps: `created_at`, `updated_at`, `payment_confirmed_at`, `fulfilled_at`
  - Transition Guide: `allowed_transitions: list[str]` (dynamically populated based on current status)
- **Error Responses:** `404 Not Found` if order does not exist.

#### 3. `PATCH /api/v1/admin/orders/{order_id}`
- **Path Parameter:** `order_id` (`int`)
- **Request Body:** `AdminOrderPatchRequest`
  ```json
  {
    "status": "FULFILLMENT_PENDING",
    "reason": "Customer confirmed payment manually via support ticket #1042",
    "failure_reason": null
  }
  ```
  - `status`: Target order status string (required).
  - `reason`: Mandatory audit reason string (min_length: 1; stripped; cannot be empty or whitespace).
  - `failure_reason`: Optional string (max_length: 1000; stored when transitioning to `FAILED`).
- **Validation & Business Logic:**
  1. Verifies order exists (`404` if not found).
  2. Parses target status into `OrderStatus` enum (`422` if unknown status).
  3. Validates transition from current status via `validate_transition(old_status, target)` (`409` if transition is disallowed).
  4. Updates `order.status` and optional `order.failure_reason`.
  5. Records legacy `AuditLog` (`event_type="ADMIN_STATUS_OVERRIDE"`).
  6. Records Phase 1 `AdminAuditLog` (`action="ORDER_STATUS_CHANGED"`).
- **Response Model:** `AdminOrderPatchResponse` (`id`, `internal_order_id`, `old_status`, `new_status`, `reason`, `updated_at`)
- **Error Responses:**
  - `409 Conflict`: `{"code": "INVALID_ORDER_TRANSITION", "message": "Cannot transition order from X to Y", "current_status": "X", "requested_status": "Y"}`
  - `422 Unprocessable Entity`: Unknown status or empty/whitespace reason.
  - `404 Not Found`: Order does not exist.

#### 4. `GET /api/v1/admin/customers`
- **Query Parameters:**
  - `page`: `int` (default: 1, ge: 1)
  - `page_size`: `int` (default: 25, ge: 1, le: 200)
  - `search`: `str | None` (matches integer `telegram_user_id`, or substring of `username`, `first_name`, `last_name`)
  - `date_from`: `datetime | None` (`registered_at >= date_from`)
  - `date_to`: `datetime | None` (`registered_at <= date_to`)
  - `sort_by`: `str` (allowlist: `registered_at`, `id`, `last_activity_at`, `telegram_user_id`, `username`; default: `registered_at`)
  - `sort_dir`: `str` (`asc` or `desc`; default: `desc`)
- **Response Model:** `AdminCustomerListResponse`
  - `items`: `list[AdminCustomerListItem]` (`id`, `telegram_user_id`, `username`, `first_name`, `last_name`, `language_code`, `registered_at`, `last_activity_at`, `order_count`, `total_spent`, `last_order_at`)
  - `total`: `int`
  - `page`: `int`
  - `page_size`: `int`
  - `total_pages`: `int`
- **Performance Note:** Uses SQL subquery aggregation to calculate `order_count`, `total_spent` (summing `customer_amount` from `FULFILLED` and `REFUND_PENDING` orders), and `last_order_at` across users in a single grouped query (zero N+1 queries).

#### 5. `GET /api/v1/admin/customers/{customer_id}`
- **Path Parameter:** `customer_id` (`int`)
- **Response Model:** `AdminCustomerDetailResponse`
  - Profile: `id`, `telegram_user_id`, `username`, `first_name`, `last_name`, `language_code`, `registered_at`, `last_activity_at`
  - Statistics: `order_count`, `total_spent` (EGP), `last_order_at`, `giveaway_participation_count`
  - Order History: `recent_orders: list[AdminCustomerOrderSummary]` (recent 10 paid orders with `id`, `internal_order_id`, `status`, `customer_amount`, `currency`, `product_name`, `created_at`)
- **Error Responses:** `404 Not Found` if customer does not exist.

---

## 3. Order Data Classification

Every field on the `Order` model and related payment/supplier structures has been audited and classified:

| Field Name | Source Table | Classification | Exposed in API | Notes |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `orders` | **Displayable / Read-Only** | Yes | Internal database primary key |
| `internal_order_id` | `orders` | **Displayable / Read-Only** | Yes | Canonical human-readable order reference (e.g. `ORD-ABC123XYZ`) |
| `user_id` | `orders` | **Displayable / Read-Only** | Yes | Foreign key to `users.id` |
| `product_id` | `orders` | **Displayable / Read-Only** | Yes | Foreign key to `products.id` |
| `checkout_session_id` | `orders` | **Internal Only** | No | Session tracking reference; omitted from admin API responses |
| `status` | `orders` | **Mutable (Controlled)** | Yes | Mutated strictly via `PATCH /orders/{id}` governed by state machine |
| `quantity` | `orders` | **Displayable / Read-Only** | Yes | Number of units purchased |
| `customer_price` | `orders` | **Displayable / Read-Only** | Yes | Original unit price at time of purchase |
| `customer_amount` | `orders` | **Displayable / Read-Only** | Yes | Total paid by customer (`customer_price * quantity`) |
| `supplier_cost` | `orders` | **Displayable / Read-Only** | Yes | Procurement cost at time of purchase |
| `payment_fee` | `orders` | **Displayable / Read-Only** | Yes | Payment processing fee snapshot |
| `risk_reserve` | `orders` | **Displayable / Read-Only** | Yes | Risk buffer snapshot |
| `gross_profit` | `orders` | **Displayable / Read-Only** | Yes | Snapshot: `customer_amount - supplier_cost` |
| `net_profit` | `orders` | **Displayable / Read-Only** | Yes | Snapshot: `gross_profit - payment_fee - risk_reserve` |
| `currency` | `orders` | **Displayable / Read-Only** | Yes | Transaction currency (e.g. `EGP`) |
| `supplier_cost_egp` | `orders` | **Displayable / Read-Only** | Yes | Immutable base supplier procurement cost in EGP |
| `gateway_fee_egp` | `orders` | **Displayable / Read-Only** | Yes | Immutable estimated gateway transaction fee in EGP |
| `risk_reserve_egp` | `orders` | **Displayable / Read-Only** | Yes | Immutable risk reserve allocation in EGP |
| `customer_price_egp` | `orders` | **Displayable / Read-Only** | Yes | Immutable customer unit price in EGP |
| `profit_egp` | `orders` | **Displayable / Read-Only** | Yes | Immutable realized/expected net profit in EGP |
| `supplier_cost_usdt` | `orders` | **Displayable / Read-Only** | Yes | Supplier cost in USDT (if procurement was pegged to USDT) |
| `exchange_rate_snapshot` | `orders` | **Displayable / Read-Only** | Yes | EGP/USDT conversion rate at purchase time |
| `failure_reason` | `orders` | **Mutable (Conditional)** | Yes | Recorded when transition target is `FAILED` |
| `awaiting_input_correction` | `orders` | **Displayable / Read-Only** | Yes | Boolean flag indicating buyer input rejected by supplier |
| `collected_inputs` | `orders` | **SENSITIVE — MUST NOT BE EXPOSED** | **No** (Masked) | Raw buyer inputs (emails, team invite links). API exposes only `has_collected_inputs: bool` |
| `delivery_result` | `orders` | **SENSITIVE — MUST NOT BE EXPOSED** | **No** (Masked) | Raw credentials/keys delivered to customer. Never exposed in API |
| `payment.wallet_number_last4` | `payments` | **Displayable / Read-Only** | Yes | Truncated last 4 digits of payment wallet |
| `payment.raw_response` | `payments` | **SENSITIVE — MUST NOT BE EXPOSED** | **No** | Raw gateway webhook payloads; omitted from response models |
| `supplier_order.supplier_order_id` | `supplier_orders`| **Displayable / Read-Only** | Yes | External reference at supplier provider |
| `supplier_order.has_delivery_result`| `supplier_orders`| **Displayable / Read-Only**| Yes | Boolean flag indicating whether fulfillment output exists |
| `supplier_order.supplier_response` | `supplier_orders`| **SENSITIVE — MUST NOT BE EXPOSED**| **No** | Raw supplier response JSON; omitted from response models |

---

## 4. Financial Snapshot Rules

The Subzone system enforces strict financial immutability for all orders:

1. **Snapshot Creation:** When an order is created by `OrderService.create_order()`, it computes and records the exact financial figures into the database columns (`customer_price_egp`, `supplier_cost_egp`, `gateway_fee_egp`, `risk_reserve_egp`, `profit_egp`, `exchange_rate_snapshot`).
2. **Zero Recalculation:** Historical orders are read directly from these snapshot columns. Subsequent changes to supplier base costs, global markup percentages, gateway fee configurations, or exchange rates never alter historical orders.
3. **No Financial Mutation Endpoints:** The admin API does not provide any mechanism to alter order prices, costs, fees, or amounts. The PATCH endpoint schema (`AdminOrderPatchRequest`) accepts only `status`, `reason`, and `failure_reason`.
4. **Frontend Presentation Invariants:**
   - Financial figures are displayed inside a dedicated **Financial Snapshot** card.
   - All monetary fields are formatted in `EGP` with 2 decimal places using `formatMoney`.
   - The UI contains zero editable input fields for financial data.
   - The UI explicitly displays a security badge: `Immutable Snapshot`.

---

## 5. Order State Machine

The order lifecycle is governed by the state machine defined in `app/state_machine.py`. The transition graph is strictly enforced by the backend:

```
                      ┌──────────────────┐
                      │ PENDING_PAYMENT  │
                      └────────┬─────────┘
                               │
               ┌───────────────┴───────────────┐
               ▼                               ▼
       ┌────────────────┐              ┌───────────────┐
       │ PAYMENT_CREATED│              │   CANCELLED   │◄──────────────┐
       └───────┬────────┘              └───────┬───────┘               │
               │                               │                       │
       ┌───────┴────────┐                      │                       │
       ▼                ▼                      ▼                       │
┌──────────────┐ ┌──────────────┐      ┌───────────────┐               │
│PAYMENT_PENDING│ │PAYMENT_CONFIRMED    │REFUND_PENDING │               │
└──────┬───────┘ └──────┬───────┘      └───────┬───────┘               │
       │                │                      │                       │
       │                ▼                      ▼                       │
       │         ┌──────────────┐      ┌───────────────┐               │
       │         │ FULFILLMENT_ │      │   REFUNDED    │ (Terminal)    │
       │         │   PENDING    │      └───────────────┘               │
       │         └──────┬───────┘                                      │
       │                │                                              │
       │         ┌──────┴───────────────┐                              │
       │         ▼                      ▼                              │
       │ ┌──────────────┐       ┌──────────────┐                       │
       │ │ FULFILLMENT_ │◄─────►│ FULFILLMENT_ │                       │
       │ │  PROCESSING  │       │    REVIEW    │                       │
       │ └──────┬───────┘       └──────┬───────┘                       │
       │        │                      │                               │
       │        ▼                      ▼                               │
       │ ┌──────────────┐       ┌──────────────┐                       │
       │ │  FULFILLED   │       │    FAILED    │                       │
       │ └──────┬───────┘       └──────┬───────┘                       │
       │        │                      │                               │
       │        └──────────┬───────────┘                               │
       │                   ▼                                           │
       └──────────────────►│                                           │
                           └───────────────────────────────────────────┘
```

### Complete Transition Matrix (`ALLOWED_TRANSITIONS`):

| Current Status | Permitted Target Statuses | Transition Semantics |
| :--- | :--- | :--- |
| **`PENDING_PAYMENT`** | `PAYMENT_CREATED`, `CANCELLED` | Invoice generated or customer abandons checkout |
| **`PAYMENT_CREATED`** | `PAYMENT_PENDING`, `PAYMENT_CONFIRMED`, `FAILED`, `CANCELLED` | Payment submitted, approved, rejected, or expired |
| **`PAYMENT_PENDING`** | `PAYMENT_CONFIRMED`, `FAILED`, `CANCELLED` | Payment verified by webhook, rejected, or timed out |
| **`PAYMENT_CONFIRMED`**| `FULFILLMENT_PENDING` | Payment cleared; queued for supplier fulfillment |
| **`FULFILLMENT_PENDING`**| `FULFILLMENT_PROCESSING`, `FULFILLMENT_REVIEW`, `FAILED` | Supplier dispatch initiated, review triggered, or failed |
| **`FULFILLMENT_PROCESSING`**| `FULFILLED`, `FULFILLMENT_PENDING`, `FULFILLMENT_REVIEW`, `FAILED` | Fulfillment completed, retried, flagged for review, or failed |
| **`FULFILLMENT_REVIEW`**| `FULFILLMENT_PENDING`, `CANCELLED` | Buyer input corrected and re-dispatched, or cancelled |
| **`FULFILLED`** | `REFUND_PENDING` | Completed order flagged for post-fulfillment refund |
| **`FAILED`** | `FULFILLMENT_PENDING`, `REFUND_PENDING`, `CANCELLED` | Retry fulfillment, initiate refund, or cancel order |
| **`CANCELLED`** | `REFUND_PENDING`, `REFUNDED` | Cancelled order sent for refund processing |
| **`REFUND_PENDING`** | `REFUNDED`, `FAILED` | Refund confirmed or refund processing failed |
| **`REFUNDED`** | *(None — Terminal State)* | Terminal financial state; no further transitions allowed |

---

## 6. Order UI Specification

### A. Orders List Page (`/orders`)
- **Header:** Title, description, total order count, and quick status overview indicators.
- **Filter Toolbar:**
  - Search Input: Debounced search over `internal_order_id`, `telegram_user_id`, or `username`.
  - Status Dropdown: All statuses + individual filter options (`FULFILLED`, `PENDING_PAYMENT`, `PAYMENT_CONFIRMED`, `FULFILLMENT_PENDING`, `FAILED`, `CANCELLED`, etc.).
  - Date Range Picker: `date_from` and `date_to` calendar inputs.
  - Reset Filters button.
- **Data Table Columns:**
  1. **Order ID:** `internal_order_id` in mono font with clickable link to `/orders/[id]`.
  2. **Created At:** UTC date & time formatted via `formatDate`.
  3. **Customer:** Username with `@` prefix or Telegram User ID with link to `/customers/[id]`.
  4. **Product:** Product name with link to `/products/[id]`.
  5. **Amount:** `customer_amount` formatted in EGP with `formatMoney`.
  6. **Order Status:** Semantic badge (`FULFILLED` = success, `PAYMENT_CONFIRMED` = info, `PENDING_*` = warning, `FAILED`/`CANCELLED` = danger).
  7. **Payment Status:** Badge indicating payment state (`CONFIRMED`, `PENDING`, `FAILED`).
  8. **Supplier Status:** Operational badge indicating fulfillment progress.
  9. **Actions:** `[ View Details → ]` button navigating to `/orders/[id]`.
- **Pagination Controls:** Previous/Next buttons, page indicator (`Page X of Y`), and page size selector (10, 25, 50, 100).
- **Empty / Loading / Error States:** Skeleton table rows, empty search state with filter reset action, error alert with retry button.

### B. Order Detail Page (`/orders/[id]`)
- **Navigation Breadcrumb:** `← Back to Orders List`
- **Header Banner:**
  - Order ID (`internal_order_id`)
  - Status Badge with pulse indicator
  - Creation timestamp and last update timestamp
  - Quick action to copy order reference
- **Section 1: Customer & Product Summary Cards (2-column layout)**
  - **Customer Card:** Telegram User ID, Username, Full Name, link to `/customers/{user_id}`.
  - **Product Card:** Product Display Name, Supplier Product ID, Quantity, link to `/products/{product_id}`.
- **Section 2: Payment & Supplier Fulfillment Cards (2-column layout)**
  - **Payment Card:** Wallet Method, Wallet Number (`**** 1234`), Amount, Currency, Gateway Transaction ID, Gateway Reference, Payment Timestamps.
  - **Supplier Card:** Supplier Order ID, Provider ID, Fulfillment Status, Delivery Result Indicator (`Result Available` vs `No Output`), Fulfilled Timestamp.
- **Section 3: Immutable Financial Snapshot Card**
  - Notice Banner: `Immutable Financial Snapshot — Captured at order creation; never recalculated.`
  - Grid: Customer Selling Price, Total Amount Paid, Supplier Procurement Cost (EGP), Gateway Fee (EGP), Risk Reserve Allocation (EGP), Gross Profit (EGP), Net Profit (EGP), Exchange Rate Snapshot.
- **Section 4: Order Status Transition Execution Area**
  - Displays current order status.
  - Dynamically renders available action buttons for each status in `allowed_transitions`.
  - If `allowed_transitions` is empty (e.g. `REFUNDED`), displays `Terminal State — No further transitions permitted.`
  - Clicking any transition button opens the **Order Transition Confirmation Dialog**.
- **Order Transition Confirmation Dialog:**
  - Modal title: `Confirm Order Transition: [CURRENT] → [TARGET]`
  - Warning callout explaining consequences of the transition.
  - Mandatory Textarea: `Reason for Transition` (placeholder: "Document why this status override is being performed for audit compliance...").
  - Optional Input (shown only if target is `FAILED`): `Failure Reason` (placeholder: "Customer payment expired, supplier out of stock, etc.").
  - Footer buttons: `Cancel` and `Confirm Transition` (with mutation spinner).

---

## 7. Customer Data Classification

The `User` model represents the customer identity in the Subzone database:

| Field Name | Type | Classification | Exposed in API | Notes |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `int` | **Displayable / Read-Only** | Yes | Internal database user ID |
| `telegram_user_id` | `int` (BigInt) | **Displayable / Read-Only** | Yes | Telegram platform user identifier |
| `username` | `str | null` | **Displayable / Read-Only** | Yes | Telegram username handle |
| `first_name` | `str | null` | **Displayable / Read-Only** | Yes | Customer Telegram first name |
| `last_name` | `str | null` | **Displayable / Read-Only** | Yes | Customer Telegram last name |
| `language_code` | `str | null` | **Displayable / Read-Only** | Yes | Customer Telegram client language (e.g. `en`, `ar`) |
| `registered_at` | `datetime` | **Displayable / Read-Only** | Yes | Timestamp of customer's first store interaction |
| `last_activity_at` | `datetime` | **Displayable / Read-Only** | Yes | Timestamp of customer's most recent interaction |

### Aggregated Metrics (Server-Computed):
- `order_count`: Total number of fulfilled/paid orders placed by this customer.
- `total_spent`: Total monetary expenditure in EGP across all completed orders.
- `last_order_at`: Timestamp of the most recent completed order.
- `giveaway_participation_count`: Total giveaways the customer participated in.

---

## 8. Customer UI Specification

### A. Customers List Page (`/customers`)
- **Header:** Title, description, total registered customers count.
- **Filter Toolbar:**
  - Search Input: Debounced search over `telegram_user_id`, `username`, `first_name`, or `last_name`.
  - Date Range Filter: `date_from` and `date_to` for registration date filtering.
  - Reset filters button.
- **Data Table Columns:**
  1. **Customer:** Username (with `@`) or Full Name, with subtitle showing Telegram ID.
  2. **Telegram ID:** Mono-font platform ID.
  3. **Language:** Language badge (`EN`, `AR`, etc.).
  4. **Registered At:** Formatted UTC date.
  5. **Last Active:** Formatted UTC date.
  6. **Completed Orders:** Badge with completed order count.
  7. **Total Spent:** Monetary sum formatted in EGP.
  8. **Actions:** `[ View Profile → ]` button navigating to `/customers/[id]`.
- **Pagination Controls:** Previous/Next buttons, page indicator, page size selector.
- **Empty / Loading / Error States:** Skeleton table rows, empty search state, error alert with retry.

### B. Customer Detail Page (`/customers/[id]`)
- **Navigation Breadcrumb:** `← Back to Customers List`
- **Header Banner:**
  - Username or Full Name
  - Telegram ID badge
  - Registration date and Last Activity date
- **Section 1: Profile & Engagement Summary (3 metric cards)**
  - **Total Spent:** Total lifetime expenditure formatted in EGP.
  - **Completed Orders:** Total fulfilled orders count with average order value subtext.
  - **Giveaways Participated:** Total giveaway campaigns entered.
- **Section 2: Customer Identity Card**
  - Table: Database ID, Telegram Platform ID, Username, First Name, Last Name, Language Code, Registered At, Last Active At.
  - Domain Boundary Callout:
    > `Read-Only Profile — The store domain maintains customer identities via Telegram. Customer moderation, account bans, and balance modifications are not supported in the domain model.`
- **Section 3: Recent Order History Table**
  - Lists the 10 most recent completed orders:
    - Order ID (clickable link to `/orders/[id]`)
    - Date (UTC)
    - Product Name
    - Amount (EGP)
    - Order Status badge
  - Empty state if customer has placed zero completed orders.

---

## 9. Query & Cache Architecture

Targeted TanStack Query caching and invalidation keys:

```text
Query Keys:
  ["orders", page, pageSize, search, status, productId, dateFrom, dateTo, sortBy, sortDir]
  ["order", orderId]
  ["customers", page, pageSize, search, dateFrom, dateTo, sortBy, sortDir]
  ["customer", customerId]

Targeted Invalidation Matrix:
  transitionOrder(orderId)
    ↓
    invalidateQueries({ queryKey: ["order", orderId] })
    invalidateQueries({ queryKey: ["orders"] })
    (Does NOT invalidate customers, products, categories, or pricing queries)
```

Global query client invalidation (`queryClient.invalidateQueries()`) is strictly prohibited.

---

## 10. Error Handling & User Experience

| HTTP Status | Trigger Condition | UI Behavior |
| :--- | :--- | :--- |
| **`401 Unauthorized`** | Expired or absent `admin_session` cookie | `apiClient` detects 401, clears auth context, redirects user to `/login?from=...`. |
| **`403 Forbidden`** | Missing CSRF token or invalid CSRF signature | `apiClient` automatically fetches fresh token from `/api/v1/admin/auth/csrf` and retries mutation once transparently. If still forbidden, displays error banner. |
| **`404 Not Found`** | Order or Customer ID does not exist | Renders a styled Not Found card with clear back navigation link (`← Back to Orders` or `← Back to Customers`). |
| **`409 Conflict`** | Invalid state machine transition or concurrent order state modification | Modal preserves user's typed reason, refetches current order details, and renders error alert: `Transition Rejected: Cannot transition order from [OLD] to [REQUESTED]. Order state may have changed concurrently.` |
| **`422 Unprocessable`** | Missing/whitespace transition reason, or invalid date range | Displays form-level validation message near the relevant input without closing the dialog or losing form inputs. |
| **`429 Rate Limited`** | Admin exceeded rate limit tier | Renders warning: `Too many requests. Please wait a moment before trying again.` |
| **`500 Internal Error`** | Server or database exception | Displays safe error message: `A server error occurred. Please retry or inspect server logs.` Stack traces are never exposed. |

---

## 11. Concurrency & Stale State Strategy

Order statuses can change outside the web dashboard via:
- Telegram customer bot interactions.
- Payment gateway webhook callbacks.
- Supplier fulfillment polling jobs.
- Other active administrators.

### Concurrency Protection Flow:
1. **Frontend Optimistic Assumptions Avoided:** The frontend never assumes the order status is frozen between page load and mutation submit.
2. **Backend Authoritative Guard:** The backend `PATCH /api/v1/admin/orders/{id}` verifies `validate_transition(current_db_status, target)` within the database transaction.
3. **Conflict Resolution on 409:** If a conflict occurs, the frontend:
   - Does NOT close the dialog.
   - Refetches `["order", orderId]` in the background.
   - Updates the modal with the new current status and newly available allowed transitions.
   - Prompts the administrator to review and select a valid transition from the updated state.

---

## 12. Security Review

| Security Standard | Strategy | Evidence / Verification |
| :--- | :--- | :--- |
| **Session Authentication** | HttpOnly `admin_session` cookie only | Zero tokens in `localStorage`, `sessionStorage`, or JavaScript memory |
| **CSRF Defense** | Double-submit cookie + header | `apiClient` automatically passes `X-CSRF-Token` header on all mutation requests |
| **No Direct DB Access** | Pure HTTP client to FastAPI | No PostgreSQL driver, ORM, or database credentials present in Next.js bundle |
| **PII & Credential Masking** | Server-side schema sanitization | Customer `collected_inputs` and supplier `delivery_result` are masked to booleans |
| **Audit Logging** | Server-enforced immutable logs | Every status transition records an `AdminAuditLog` with IP and admin ID |
| **SQL Injection Prevention** | Allowlisted column mapping | Sorting parameters are validated against strict dictionary allowlists |

---

## 13. Out-of-Scope Items

The following features are explicitly **EXCLUDED** from Sprint 3C:

1. **Admin Refund Execution:** No automated gateway refund initiation endpoint exists.
2. **Customer Moderation:** No account banning, blocking, identity modification, or deletion.
3. **Wallet Balance Adjustments:** Customer wallets are handled purely through transaction events; manual balance adjustments are not supported.
4. **Order Creation:** Orders are created solely by customers via the Telegram bot checkout workflow.
5. **Promotions & Promo Codes:** Scheduled for Sprint 3D.
6. **Giveaways Management:** Scheduled for Sprint 3D.
7. **Advanced Analytics & Charts:** Scheduled for Sprint 3E.

---

## 14. Files Expected to Change in Sprint 3C

### New Files to Create:
1. `admin-dashboard/src/app/(dashboard)/orders/[id]/page.tsx` (Order detail view, financial snapshot card, and transition dialog)
2. `admin-dashboard/src/app/(dashboard)/customers/[id]/page.tsx` (Customer profile view, spending metrics, and recent order history)

### Existing Files to Modify:
1. `admin-dashboard/src/app/(dashboard)/orders/page.tsx` (Replace placeholder with operational orders table, filters, pagination, and status badges)
2. `admin-dashboard/src/app/(dashboard)/customers/page.tsx` (Replace placeholder with searchable customers table, pagination, and spending metrics)
3. `admin-dashboard/src/lib/api/orders.ts` (Verify parameter and payload alignment with backend)
4. `admin-dashboard/src/lib/api/customers.ts` (Verify parameter and payload alignment with backend)

---

## 15. Implementation Sequence

When authorized to execute Sprint 3C, work will proceed in strict order:

```text
Step 1: Verify API Helper Modules
  - Check src/lib/api/orders.ts and src/lib/api/customers.ts against backend contracts.

Step 2: Build Orders List Page (`/orders`)
  - Implement server-side paginated table with search, status filter, date range filter, and status badges.

Step 3: Build Order Detail & Transition Page (`/orders/[id]`)
  - Implement customer/product cards, payment/supplier cards, read-only financial snapshot, and state transition dialog with mandatory reason validation.

Step 4: Build Customers List Page (`/customers`)
  - Implement searchable customer list with order counts, total spent, and pagination.

Step 5: Build Customer Detail Page (`/customers/[id]`)
  - Implement customer profile, engagement metrics, and recent 10 completed orders history.

Step 6: Cross-Linking & Navigation
  - Verify customer-to-orders navigation and order-to-customer navigation links.

Step 7: Verification & Build Gates
  - Run npm run lint
  - Run npm run build
  - Run backend regression test suites (pytest -q, compileall).
```

---

## 16. Testing Strategy

### Automated Verification:
1. **Frontend Lint:** `npm run lint` in `admin-dashboard` (0 errors, 0 warnings).
2. **Frontend Build:** `npm run build` in `admin-dashboard` (all static & dynamic routes compiled).
3. **Backend Phase 2B Tests:** `pytest tests/test_admin_phase2b.py -q` (all 90 tests passing).
4. **Backend Phase 2A Tests:** `pytest tests/test_admin_phase2a.py -q` (all 71 tests passing).
5. **Full Regression Suite:** `pytest -q` (all 1189 tests passing).
6. **Bytecode Compilation:** `python -m compileall app tests` (0 compilation errors).

---

## 17. Risks & Mitigations

| Identified Risk | Impact | Mitigation Strategy |
| :--- | :--- | :--- |
| **Concurrent status modification** | Admin attempts transition on stale order state | Backend rejects with HTTP 409; UI catches error, refetches current order state, and refreshes allowed transitions. |
| **Empty audit reason submission** | Backend rejects with 422 | Client-side validation requires non-empty, non-whitespace string before submit is enabled. |
| **Accidental financial snapshot edit** | Breach of financial immutability invariant | No input fields exist in financial UI; snapshots are strictly rendered as read-only text. |
| **Sensitive customer data exposure** | Privacy breach of buyer credentials | Backend response models strictly mask `collected_inputs` and `delivery_result` to booleans. |

---

## 18. Final Recommendation

```text
READY FOR IMPLEMENTATION
```

### Rationale:
- The backend Admin API for Orders and Customers is 100% complete, tested (90 Phase 2B tests passing), and verified against the full regression suite.
- Exact schemas, state machine transition rules, and financial immutability invariants have been audited and mapped without ambiguity.
- All domain boundaries (read-only customers, no admin refund mutations, masked sensitive fields) are fully identified and respected.
- The design system and UI primitives from Sprints 3A and 3B are ready for reuse.
