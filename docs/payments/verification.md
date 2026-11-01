# Payment Verification & Idempotency

## 1. Multi-Layer Webhook Verification

```text
[ Incoming Webhook: POST /webhooks/payment ]
                    │
                    ▼
       ┌────────────────────────┐
       │ HMAC Signature Check   │ ──(Invalid)──► Return HTTP 401 Unauthorized
       └───────────┬────────────┘
                   │ (Valid)
                   ▼
       ┌────────────────────────┐
       │ Idempotency Check      │ ──(Duplicate event_id)──► Return HTTP 200 OK (Skip)
       └───────────┬────────────┘
                   │ (New Event)
                   ▼
       ┌────────────────────────┐
       │ HTTP Status-Verify     │
       │ GET /api/v2/payment/   │ ──(Failed / Amount Mismatch)──► Log Alert & Halt
       │ info/{reference}       │
       └───────────┬────────────┘
                   │ (Verified "completed" & Correct Amount)
                   ▼
       [ Confirm Payment & Dispatch Fulfillment ]
```

---

## 2. Verification Steps Detailed

### 2.1 HMAC Signature Verification
- Evaluates Sha7nawy V2 signature header:
  - Header: `x-sha7nawy-signature-256`.
  - Secret: `PAYMENT_GATEWAY_SECRET_KEY`.
  - Verification: Computes `hmac.new(secret, raw_body, hashlib.sha256).hexdigest()`.
  - Rejects with `401 Unauthorized` if signatures do not match in constant time (`hmac.compare_digest`). If both the signature and secret are absent, returns `503`; a configured secret with a missing signature is rejected.

### 2.2 Status Verification Call (Server-to-Server)
- To protect against forged payloads or gateway staging leaks:
  - `PaymentService` extracts `reference` from the V2 webhook payload (`event.data.reference`).
  - Calls `Sha7nawyPaymentProvider.get_payment_status(reference)` using `PAYMENT_GATEWAY_SECRET_KEY` via `GET /api/v2/payment/info/{reference}`.
  - Enforces three-way matching:
    1. `verified_info.status.lower() in ("completed", "successful")`
    2. `verified_info.amount == order.customer_amount`
    3. `verified_info.reference == payment.gateway_reference`

### 2.3 Idempotency via `PaymentEvent`
- The `PaymentEvent` table enforces `UniqueConstraint("event_id")`.
- When a webhook is received:
  - If an already processed `event_id` is received, the handler returns `{"ok": true, "duplicate": true}` without repeating state changes or supplier API calls.

### 2.4 Cancellation boundary
- The supplied Sha7nawy V2 collection documents payment creation, confirmation, and status lookup, but no payment-cancel operation.
- Customer cancellation marks the order locally. If a verified `completed` event arrives afterward, the event and payment transaction are recorded, the order remains `CANCELLED`, no fulfillment runs, and configured admins are alerted to review the case.
- A completed event previously recorded as `IGNORED_ORDER_CANCELLED` is reprocessed if Sha7nawy retries it while its order is still cancelled.
