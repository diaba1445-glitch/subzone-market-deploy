# Retry Semantics & Failure Recovery

## 1. Retry Policies by Domain

| Domain | Transient Failure Strategy | Max Automated Retries | Terminal Threshold / Action |
| :--- | :--- | :--- | :--- |
| **Payment Confirmation** | Polled every 60s while status is `PENDING`. | Up to 15 minutes (session TTL). | Transitions to `EXPIRED` or `CANCELLED`. |
| **Supplier Fulfillment** | Re-polled if supplier reports in-progress. | Periodic check until completion. | `InsufficientBalanceError` or `InvalidInputError` immediately halts automated retries & transitions to `FULFILLMENT_REVIEW`. |
| **Purchase Notifications** | Exponential backoff retry on network failure. | 5 attempts (`attempts < 5`). | Marks notification `FAILED`; does not block customer order fulfillment. |
| **Catalog Sync** | Retry on next 900s tick. | Indefinite. | Sync failures are logged; existing catalog remains live. |

---

## 2. Stale Delivery Recovery (`sending_started_at`)

If a notification worker process crashes while transmitting a message to Telegram:
- The notification row might remain stuck in `SENDING` status indefinitely.
- **Recovery Mechanism**:
  - `NotificationDelivery.sending_started_at` timestamps when status changed to `SENDING`.
  - The worker checks: `now() - sending_started_at > settings.purchase_notification_sending_stale_seconds` (default: 120s).
  - Stale deliveries are automatically reset to `PENDING` and reclaimed for transmission.

---

## 3. Terminal Dead-Letter States

When automated retries are inappropriate, the system escalates to operator review:
1. **`FULFILLMENT_REVIEW`**: Indicates that human intervention (funds deposit or customer email correction) is strictly required.
2. **`REFUND_PENDING`**: Indicates that customer funds are held but fulfillment cannot proceed.
