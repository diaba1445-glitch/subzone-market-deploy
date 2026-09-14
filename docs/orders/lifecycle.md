# Order Lifecycle & State Machine

## 1. The 12 Canonical Order Statuses (`app/state_machine.py`)

Every order in the Subzone database exists in exactly one of 12 authoritative states:

```python
class OrderStatus(StrEnum):
    PENDING_PAYMENT        = "PENDING_PAYMENT"
    PAYMENT_CREATED        = "PAYMENT_CREATED"
    PAYMENT_PENDING        = "PAYMENT_PENDING"
    PAYMENT_CONFIRMED      = "PAYMENT_CONFIRMED"
    FULFILLMENT_PENDING    = "FULFILLMENT_PENDING"
    FULFILLMENT_PROCESSING = "FULFILLMENT_PROCESSING"
    FULFILLMENT_REVIEW     = "FULFILLMENT_REVIEW"
    FULFILLED              = "FULFILLED"
    FAILED                 = "FAILED"
    CANCELLED              = "CANCELLED"
    REFUND_PENDING         = "REFUND_PENDING"
    REFUNDED               = "REFUNDED"
```

---

## 2. Order State Machine Transition Diagram

```mermaid
stateDiagram-v2
    [*] --> PENDING_PAYMENT
    
    PENDING_PAYMENT --> PAYMENT_CREATED: Payment Initiated with Gateway
    PENDING_PAYMENT --> CANCELLED: Customer Abandons / Cancels
    
    PAYMENT_CREATED --> PAYMENT_PENDING: Customer Sent to Mobile Wallet
    PAYMENT_CREATED --> PAYMENT_CONFIRMED: Instant Webhook Confirmation
    PAYMENT_CREATED --> FAILED: Gateway Rejection / Timeout
    PAYMENT_CREATED --> CANCELLED: Expired / Cancelled by Customer
    
    PAYMENT_PENDING --> PAYMENT_CONFIRMED: Status Verified & Paid
    PAYMENT_PENDING --> FAILED: Payment Rejected by Carrier
    PAYMENT_PENDING --> CANCELLED: Timeout Reached
    
    PAYMENT_CONFIRMED --> FULFILLMENT_PENDING: Enqueued for Fulfillment
    
    FULFILLMENT_PENDING --> FULFILLMENT_PROCESSING: Supplier Call Dispatched
    FULFILLMENT_PENDING --> FULFILLMENT_REVIEW: Supplier Balance / Input Issue
    FULFILLMENT_PENDING --> FAILED: Terminal Supplier Error
    
    FULFILLMENT_PROCESSING --> FULFILLED: Activation Code(s) Received
    FULFILLMENT_PROCESSING --> FULFILLMENT_REVIEW: Review Escalation
    FULFILLMENT_PROCESSING --> FULFILLMENT_PENDING: Polling Re-queue
    FULFILLMENT_PROCESSING --> FAILED: Fulfillment Failed
    
    FULFILLMENT_REVIEW --> FULFILLMENT_PENDING: Input Corrected / Balance Top-Up
    FULFILLMENT_REVIEW --> CANCELLED: Customer / Admin Cancellation
    
    FULFILLED --> REFUND_PENDING: Admin Initiates Refund
    
    FAILED --> FULFILLMENT_PENDING: Admin Retries Fulfillment
    FAILED --> REFUND_PENDING: Paid Order Cannot Be Fulfilled
    FAILED --> CANCELLED: Closed Without Financial Action
    
    CANCELLED --> REFUND_PENDING: Late Payment Received
    CANCELLED --> REFUNDED: Direct Refund Confirmed
    
    REFUND_PENDING --> REFUNDED: Refund Transaction Confirmed
    REFUND_PENDING --> FAILED: Refund Execution Failed
    
    REFUNDED --> [*]
```

---

## 3. Allowed Transitions Matrix (`ALLOWED_TRANSITIONS`)

Enforced strictly in Python via `validate_transition(current: str, target: OrderStatus)`:

| Current Status | Permitted Target Statuses |
| :--- | :--- |
| `PENDING_PAYMENT` | `PAYMENT_CREATED`, `CANCELLED` |
| `PAYMENT_CREATED` | `PAYMENT_PENDING`, `PAYMENT_CONFIRMED`, `FAILED`, `CANCELLED` |
| `PAYMENT_PENDING` | `PAYMENT_CONFIRMED`, `FAILED`, `CANCELLED` |
| `PAYMENT_CONFIRMED` | `FULFILLMENT_PENDING` |
| `FULFILLMENT_PENDING` | `FULFILLMENT_PROCESSING`, `FULFILLMENT_REVIEW`, `FAILED` |
| `FULFILLMENT_PROCESSING` | `FULFILLED`, `FULFILLMENT_PENDING`, `FULFILLMENT_REVIEW`, `FAILED` |
| `FULFILLMENT_REVIEW` | `FULFILLMENT_PENDING`, `CANCELLED` |
| `FULFILLED` | `REFUND_PENDING` |
| `FAILED` | `FULFILLMENT_PENDING`, `REFUND_PENDING`, `CANCELLED` |
| `CANCELLED` | `REFUND_PENDING`, `REFUNDED` |
| `REFUND_PENDING` | `REFUNDED`, `FAILED` |
| `REFUNDED` | *(Terminal state — no transitions allowed)* |

> [!CAUTION]
> Any attempted transition outside this matrix raises `InvalidTransition` and aborts the database transaction.
