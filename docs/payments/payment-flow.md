# Payment Execution Flow

## 1. End-to-End Payment Sequence

```mermaid
sequenceDiagram
    autonumber
    actor Customer as Customer
    participant Bot as Telegram Bot / Mini App
    participant PaySvc as PaymentService
    participant DB as Relational Database
    participant Gate as Sha7nawy Gateway

    Customer->>Bot: Selects Wallet Method & Enters Number
    Bot->>PaySvc: create_payment(order, wallet_method, wallet_number)
    
    PaySvc->>DB: Check Payment idempotency_key
    PaySvc->>Gate: POST /api/v2/payment/create (order_id, number, amount, method, webhook_url)
    
    alt Gateway Accepts Request
        Gate-->>PaySvc: HTTP 200: {reference: "SH-441", transaction_id: "TX-998", number: "010...", ...}
        PaySvc->>DB: Insert Payment row (status="PENDING", gateway_reference="SH-441", gateway_tx_id="TX-998")
        PaySvc->>DB: Transition Order status to "PAYMENT_CREATED"
        PaySvc-->>Bot: Return PaymentCreateResult
        Bot-->>Customer: Display Transfer Target Number, Amount, Reference, and Expiration Timer
    else Gateway Rejects (e.g. invalid bounds / down)
        Gate-->>PaySvc: HTTP 400 / 500 Error
        PaySvc->>DB: Transition Order status to "FAILED", failure_reason="gateway_create_failed"
        PaySvc-->>Bot: Render safe error message to customer
    end
```

---

## 2. Customer Transfer Instructions

Upon successful creation, the bot displays:
- **Target Transfer Wallet**: The recipient merchant phone number supplied by the gateway.
- **Exact Amount**: The exact total in EGP (including applied promo code discounts).
- **Payment Reference**: The tracking code (`REF-...`) assigned by the gateway.
- **Expiration Window**: 15 minutes to complete the mobile transfer before the transaction expires.
- **Action Buttons**:
  - `🔄 Check Status`: Allows the customer to manually poll for completion.
  - `❌ Cancel Payment`: Cancels the order in SubZone. Sha7nawy's supplied V2 contract has no cancellation endpoint, so a transfer already started may still complete; verified late payments are quarantined for admin review without fulfillment.
