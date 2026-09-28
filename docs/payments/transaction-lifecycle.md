# Transaction Lifecycle & Ledgers

## 1. Payment States

The `Payment.status` column manages the lifecycle of the transaction record:

```mermaid
stateDiagram-v2
    [*] --> PENDING: Payment Created
    PENDING --> COMPLETED: Webhook / Polling Verified
    PENDING --> FAILED: Gateway Reports Failed
    PENDING --> CANCELLED: Customer Abandons / Cancels
    PENDING --> EXPIRED: 15-Minute Timeout Reached
    COMPLETED --> REFUND_PENDING: Admin Initiates Refund
    REFUND_PENDING --> REFUNDED: Refund Confirmed
```

---

## 2. Dual Verification Channels: Webhook vs Polling

Subzone implements active redundancy to guarantee transactions are processed promptly:

| Channel | Execution Mechanism | Latency | Reliability Considerations |
| :--- | :--- | :--- | :--- |
| **Channel 1: Webhook** | `POST /webhooks/payment` | Real-time (instant) | Subject to network dropouts or gateway webhook delivery backlog. |
| **Channel 2: Polling Loop** | `app/jobs.py` (every 60s) | Max 60 seconds | Catches any transactions where webhooks were delayed or dropped. Queries `GET /api/v2/payment/info/{reference}` for all pending payments. |

---

## 3. Financial Ledgers

Subzone records immutable accounting ledgers for every completed monetary movement:

### 3.1 `PaymentTransaction` Table
Recorded when a customer's payment transitions to `COMPLETED`:
- `order_id`: Linked order.
- `payment_id`: Linked payment record.
- `amount`: Gross amount paid by customer.
- `payment_fee`: Computed/estimated gateway fee.
- `currency`: Transaction currency (`EGP`).
- `status`: `"COMPLETED"`.
- `gateway_transaction_id`: Gateway transaction reference.

### 3.2 `RefundTransaction` Table
Recorded when an order refund is processed:
- `order_id`: Linked order.
- `payment_id`: Original payment record.
- `amount`: Refunded amount in EGP.
- `status`: `"COMPLETED"` or `"FAILED"`.
- `gateway_refund_id`: Optional gateway refund reference.
