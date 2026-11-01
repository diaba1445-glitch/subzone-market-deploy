# Order Cancellation & Session Abandonment

## 1. Checkout Session Abandonment

To protect the catalog and prevent dangling uncommitted checkouts, `CheckoutSession` states are monitored and aggressively abandoned upon customer context shifts:

### 1.1 Automatic Session Abandonment Triggers
1. **Command Execution**: Executing any top-level slash command (`/start`, `/store`, `/orders`, `/payments`, `/account`, `/support`, `/admin`) immediately marks active sessions as abandoned (`_abandon_active_checkout_session()`).
2. **Menu Navigation**: Clicking navigation callbacks (`store`, `orders`, `offers`, etc.) marks active sessions as abandoned.
3. **Session Expiration**: Sessions older than 15 minutes (`expires_at < utc_now()`) are rejected if a customer attempts to send a wallet transfer or input field.

---

## 2. Order Cancellation Rules

```mermaid
flowchart TD
    Start[Active Order] --> CheckStatus{Order Status?}
    
    CheckStatus -->|PENDING_PAYMENT / PAYMENT_CREATED / PAYMENT_PENDING| CanCancel[Allowed to Cancel]
    CanCancel --> CancelledState[Order.status = CANCELLED]
    
    CheckStatus -->|FULFILLMENT_REVIEW| AdminReview[Admin Intervention Required]
    AdminReview --> AdminCancel[Admin Cancellation with Audit Reason]
    AdminCancel --> CancelledState
    
    CheckStatus -->|PAYMENT_CONFIRMED / FULFILLED| BlockedCancel[Direct Cancellation Blocked]
    BlockedCancel --> MustRefund[Must Transition via REFUND_PENDING]
```

### 2.1 Customer-Initiated Cancellation
- Before payment is verified, the customer can click `❌ Cancel Payment` or send `/cancel`.
- The order transitions to `CANCELLED`.
- Any linked `CheckoutSession` is invalidated.
- This is a local cancellation: Sha7nawy's supplied V2 contract has no payment-cancel endpoint, so an already started transfer may still settle. A verified late completion is quarantined for admin review and never fulfils the cancelled order.

### 2.2 Administrator Cancellation (Web Dashboard)
- Operators can manually cancel orders in `PENDING_PAYMENT`, `PAYMENT_CREATED`, `PAYMENT_PENDING`, `FAILED`, or `FULFILLMENT_REVIEW`.
- **Mandatory Reason**: The admin modal dialog requires a trimmed non-empty reason string before confirming.
- An immutable record is created in `AdminAuditLog`.

### 2.3 Post-Payment Cancellation Invariant
- Once an order reaches `PAYMENT_CONFIRMED` or `FULFILLED`, the state machine **STRICTLY PROHIBITS** direct transition to `CANCELLED`.
- Customer funds have already been committed; the transaction must be resolved through the refund lifecycle (`REFUND_PENDING` &rarr; `REFUNDED`).
