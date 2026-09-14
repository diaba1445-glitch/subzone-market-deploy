# Payment Verification & Idempotency

## 1. Multi-Layer Webhook Verification

```text
[ Incoming Webhook: POST /webhooks/payment ]
                    │
                    ▼
       ┌────────────────────────┐
       │ HMAC Signature Check   │ ──(Invalid)──► Return HTTP 401 Unauthorized
       └───────────┬────────────┘
                   │ (Valid or Not Configured)
                   ▼
       ┌────────────────────────┐
       │ Idempotency Check      │ ──(Duplicate event_id)──► Return HTTP 200 OK (Skip)
       └───────────┬────────────┘
                   │ (New Event)
                   ▼
       ┌────────────────────────┐
       │ HTTP Status-Verify     │
       │ GET /api/payment/info  │ ──(Failed / Amount Mismatch)──► Log Alert & Halt
       └───────────┬────────────┘
                   │ (Verified "completed" & Correct Amount)
                   ▼
       [ Confirm Payment & Dispatch Fulfillment ]
```

---

## 2. Verification Steps Detailed

### 2.1 HMAC Signature Verification
- If `PAYMENT_GATEWAY_WEBHOOK_SECRET` is set in the environment:
  - Header: `X-Webhook-Signature`.
  - Verification: Computes `hmac.new(secret, raw_body, hashlib.sha256).hexdigest()`.
  - Rejects with `401 Unauthorized` if signatures do not match in constant time.

### 2.2 Status Verification Call (Server-to-Server)
- To protect against forged payloads or gateway staging leaks:
  - `PaymentService` extracts `transaction.id` from the payload.
  - Calls `Sha7nawyPaymentProvider.get_payment_status(transaction_id)` using `PAYMENT_GATEWAY_SECRET_KEY`.
  - Enforces three-way matching:
    1. `verified_info.status.lower() in ("completed", "successful")`
    2. `verified_info.amount == order.customer_amount`
    3. `verified_info.reference == payment.gateway_reference`

### 2.3 Idempotency via `PaymentEvent`
- The `PaymentEvent` table enforces `UniqueConstraint("event_id")`.
- When a webhook is received:
  - If `event_id` already exists in the database, the handler logs `duplicate_webhook_ignored` and returns `{"status": "duplicate"}` immediately without executing duplicate state changes or supplier API calls.
