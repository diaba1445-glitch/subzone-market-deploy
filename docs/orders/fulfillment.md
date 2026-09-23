# Order Fulfillment & Digital Delivery

## 1. Fulfillment Architecture (`app/services/fulfillment.py`)

When an order reaches `PAYMENT_CONFIRMED`, `FulfillmentService.fulfill_order(order_id)` initiates the automated delivery pipeline:

```text
[ Order Reaches PAYMENT_CONFIRMED ]
                 │
                 ▼
[ Concurrency Lock on order_id ]
                 │
                 ▼
[ Check / Create SupplierOrder Record ]
(idempotency_key = internal_order_id)
                 │
                 ▼
[ Resolve Provider via ProviderRegistry ]
(Reads SupplierOrder.provider_id)
                 │
                 ▼
[ Dispatch API Request: provider.create_order() ]
                 │
        ┌────────┴────────┐
        ▼                 ▼
 [ SUCCESSFUL ]     [ EXCEPTION ]
        │                 │
        ▼                 ▼
Save codes[] to     Handle Balance / Input / Error
Order.delivery_result (Move to FULFILLMENT_REVIEW)
        │
        ▼
Transition Order to FULFILLED
        │
        ▼
Send Activation Code to Customer Chat
        │
        ▼
Post Sale Alert to Support Telegram Topic
```

---

## 2. Delivery Types

### 2.1 CDK Digital Activation Codes
- Products with pre-generated supplier licenses or keys.
- Delivered synchronously (InsightX Model A).
- Codes are stored as an array: `delivery_result["codes"] = ["KEY-1", "KEY-2"]`.

### 2.2 Team Invites & Buyer Input Collection
- Products requiring account provisioning (e.g. ChatGPT Team / Canva Pro).
- The bot collects required inputs (e.g. customer's email address) before payment.
- These inputs are forwarded in the supplier order payload.
- Upon completion, the supplier returns confirmation instructions: `delivery_result["delivery_instructions"] = "Invitation sent to user@example.com. Accept the email invite."`.

---

## 3. Customer Delivery Message Formatting

```python
def _build_delivery_message(delivery_result: dict[str, Any]) -> str:
    codes = delivery_result.get("codes") or []
    instructions = delivery_result.get("delivery_instructions")

    if codes and instructions:
        formatted = "\n".join(_format_delivery_code(code) for code in codes)
        return (
            "✅ Your digital product is ready!\n\n"
            f"{formatted}\n\n"
            f"📋 Delivery Instructions:\n{instructions}\n\n"
            "Please keep your activation code(s) safe."
        )
    # ...
```

---

## 4. Operator Purchase Notifications (`app/services/purchase_notifications.py`)

Whenever an order is fulfilled, an asynchronous notification is dispatched to the operator's Telegram channel:
- **Chat ID**: `SUPPORT_GROUP_CHAT_ID` (or falls back to `SUPPORT_CHAT_ID`).
- **Thread ID**: `SUPPORT_GENERAL_THREAD_ID` (posts directly to the "General" forum topic).
- **Contents**: Order ID, product title, quantity, revenue in EGP, supplier cost, net profit, and masked customer identity.
- **Idempotency**: Tracked via `NotificationDelivery` with `idempotency_key = "{order_id}:PURCHASE_PAID"`.
