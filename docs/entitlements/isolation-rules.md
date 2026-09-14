# Isolation Rules & Data Boundaries

## 1. Multi-Provider Catalog Isolation

```text
Provider 1 (InsightX): Product ID 27 ("ChatGPT 1M")
Provider 2 (Reseller): Product ID 27 ("Netflix 1M")
                        │
                        ▼
+─────────────────────────────────────────────────────────────+
|               Product Database Table Constraint             |
|    UniqueConstraint("provider_id", "supplier_product_id")   |
+─────────────────────────────────────────────────────────────+
                        │
                        ▼
Both products exist concurrently as independent records:
- Record A: (provider_id=1, supplier_product_id="27") -> Product #14
- Record B: (provider_id=2, supplier_product_id="27") -> Product #89
```

- Products from different supplier providers are strictly partitioned.
- Syncing Provider 1 will never overwrite or alter pricing, visibility, or metadata for Provider 2.

---

## 2. Decoupled Supplier Resource Isolation

- `ResourceProduct` records represent raw supplier feeds and are isolated from the customer store.
- External supplier price drops, cost increases, or product deletions cannot alter `Product.customer_price` or `Product.store_visible` without explicit admin review (`CatalogChange`).

---

## 3. Customer Data & Buyer Input Confidentiality

- **Delivery Keys**: Activation codes (`codes[]`) are accessible only by the ordering customer's authenticated Telegram account.
- **Buyer Credentials**: Email addresses and passwords collected for team invites (`Order.collected_inputs`) are excluded from general order listings and server logs.
- **Wallet Privacy**: Only the last 4 digits of phone numbers are stored in `Payment.wallet_number_last4`.

---

## 4. Support Relay Conversation Isolation

- Each customer support thread is isolated inside its own Telegram Forum Topic in the support supergroup (`support_topic_id`).
- Incoming updates check `SupportMessage.support_chat_id` and `SupportMessage.support_message_id`. Admin replies inside Topic A cannot accidentally cross-post to Customer B.
