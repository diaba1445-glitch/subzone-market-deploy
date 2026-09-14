# In-Database Task Queues & Concurrency Locks

## 1. The Database-Backed Queue Pattern

Subzone uses indexed relational database columns to implement robust, zero-dependency task queues:

```text
[ Producer Event ] (e.g. Payment Confirmed)
        │
        ▼
[ Record State in Database ]
- Order.status = "FULFILLMENT_PENDING"
- NotificationDelivery.status = "PENDING"
        │
        ▼
[ Consumer Loop (app/jobs.py) ]
- SELECT ... WHERE status = 'PENDING' LIMIT 100
        │
        ▼
[ In-Process Concurrency Lock ]
(Prevents duplicate concurrent fulfillment for the same order)
        │
        ▼
[ Execute External Call & Commit State Change ]
```

---

## 2. Core Queue Tables & Statuses

| Queue Domain | Backing Table | Target Status Query | Processing Logic |
| :--- | :--- | :--- | :--- |
| **Order Fulfillment** | `orders` | `status IN ('FULFILLMENT_PENDING', 'FULFILLMENT_PROCESSING') LIMIT 100` | Dispatches order creation or checks supplier delivery. |
| **Payment Confirmation**| `payments` | `status == 'PENDING' AND gateway_transaction_id IS NOT NULL LIMIT 100` | Polls gateway transaction status. |
| **Purchase Notifications**| `notification_deliveries` | `status IN ('PENDING', 'FAILED')` | Dispatches purchase alerts to operator Telegram group. |
| **Catalog Approvals** | `catalog_changes` | `status == 'PENDING'` | Staged supplier updates waiting for admin review. |
| **Broadcast Drafts** | `broadcast_drafts` | `status == 'APPROVED'` | Approved marketing drafts queued for dispatch. |

---

## 3. Concurrency Protection & Thread Locks

To eliminate race conditions between the webhook handler and the periodic polling worker:
- `FulfillmentService` maintains an in-memory dictionary of threading locks:
  ```python
  class FulfillmentService:
      _locks: dict[int, threading.Lock] = {}
      _locks_guard = threading.Lock()

      @classmethod
      def _lock_for(cls, order_id: int) -> threading.Lock:
          with cls._locks_guard:
              return cls._locks.setdefault(order_id, threading.Lock())
  ```
- Any fulfillment attempt must acquire `_lock_for(order_id)` before evaluating order state or contacting suppliers.
