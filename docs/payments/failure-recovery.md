# Payment Failure Recovery & Edge Cases

## 1. Late Webhook on Cancelled Order (The "Late Payment" Hazard)

### 1.1 The Scenario
1. Customer initiates checkout, creating Order #100 (`PENDING_PAYMENT`).
2. Payment instructions are displayed, but the customer does not transfer funds immediately.
3. The 15-minute checkout window expires, or the customer executes `/cancel`, transitioning Order #100 to `CANCELLED`.
4. Hours later, the customer sends funds to the merchant wallet, and the gateway issues a webhook claiming Order #100 is `completed`.

### 1.2 Recovery Behavior (`PaymentService.process_webhook()`)
- When a `completed` webhook arrives for an order in `CANCELLED` status:
  - The webhook's order ID, gateway status, reference, and amount are checked before recording it.
  - The order remains `CANCELLED`; the payment and ledger transaction are recorded as completed and the event is marked `QUARANTINED_LATE_PAYMENT`.
  - Fulfillment is never triggered for the cancelled order.
  - Configured admins receive an urgent Telegram alert. An operator reviews the payment and can move the order into the refund lifecycle when appropriate.
  - Sha7nawy's supplied V2 collection does not document a payment-cancel endpoint, so cancelling in SubZone does not revoke a transfer already started with the gateway.

---

## 2. Gateway Timeout Recovery

- During `POST /api/v2/payment/create`:
  - If the gateway HTTP request times out (`httpx.TimeoutException` after 20 seconds), the order transitions to `FAILED` with `failure_reason = "gateway_timeout"`.
  - If the gateway returns code `SH-4030` (cooldown active within 2 minutes), `ProviderRateLimitError` is raised with a localized message informing the user to wait before requesting another transfer target.
  - The customer is notified: `⚠️ تعذر الاتصال ببوابة الدفع حالياً. يرجى المحاولة بعد قليل.`
  - No orphaned payment record is locked.

---

## 3. Underpayment & Overpayment Handling

If `verified_amount != order.customer_amount`:
- **Underpayment**:
  - The payment status is updated to `PARTIAL_PAYMENT_DETECTED`.
  - Fulfillment is blocked.
  - Operator alert dispatched with expected vs received amount.
- **Overpayment**:
  - Fulfillment proceeds if verified amount is `>= order.customer_amount`.
  - Overpayment difference is flagged in audit logs for customer credit/refund.
