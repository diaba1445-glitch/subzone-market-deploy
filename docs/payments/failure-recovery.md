# Payment Failure Recovery & Edge Cases

## 1. Late Webhook on Cancelled Order (The "Late Payment" Hazard)

### 1.1 The Scenario
1. Customer initiates checkout, creating Order #100 (`PENDING_PAYMENT`).
2. Payment instructions are displayed, but the customer does not transfer funds immediately.
3. The 15-minute checkout window expires, or the customer executes `/cancel`, transitioning Order #100 to `CANCELLED`.
4. Hours later, the customer sends funds to the merchant wallet, and the gateway issues a webhook claiming Order #100 is `completed`.

### 1.2 Recovery Behavior (`PaymentService.process_webhook()`)
- When a `completed` webhook arrives for an order in `CANCELLED` status:
  - The system **DOES NOT** automatically trigger fulfillment.
  - The system transitions the order to `REFUND_PENDING` (or logs a critical admin flag).
  - An urgent alert is posted to the Support Telegram Group notifying operators that a customer paid for a cancelled order.
  - The payment transaction record is captured in `PaymentTransaction` so funds are accounted for in the accounting ledger.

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
