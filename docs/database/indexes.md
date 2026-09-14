# Database Indexes & Constraints

## 1. Unique Constraints (Integrity Safeguards)

| Table | Constraint Name | Columns | Architectural Purpose |
| :--- | :--- | :--- | :--- |
| `users` | `uq_users_telegram_user_id` | `telegram_user_id` | Prevents duplicate user accounts for the same Telegram customer. |
| `categories` | `uq_categories_slug` | `slug` | Enforces URL-safe unique category identifiers. |
| `supplier_providers` | `uq_supplier_providers_slug`| `slug` | Prevents duplicate provider slugs (`insightx`, `reseller`). |
| `products` | `uq_products_provider_supplier`| `provider_id`, `supplier_product_id` | Isolates product catalogs across multiple suppliers. |
| `resource_products`| `uq_resource_products_provider_supplier` | `provider_id`, `supplier_product_id` | Enforces single staging row per supplier item. |
| `orders` | `uq_orders_internal_id` | `internal_order_id` | Guarantees uniqueness of customer-facing order references. |
| `payments` | `uq_payments_idempotency` | `idempotency_key` | Prevents duplicate payments for the same checkout attempt. |
| `payments` | `uq_payments_gateway_tx` | `gateway_transaction_id` | Ensures gateway transaction IDs map to at most one payment. |
| `payments` | `uq_payments_gateway_ref` | `gateway_reference` | Ensures gateway tracking references map to at most one payment. |
| `payment_events` | `uq_payment_events_event_id` | `event_id` | Webhook idempotency guard; prevents duplicate webhook processing. |
| `supplier_orders` | `uq_supplier_orders_idempotency`| `idempotency_key` | Guarantees internal order fulfills only once with the supplier. |
| `supplier_orders` | `uq_supplier_orders_supplier_id`| `supplier_order_id` | Prevents duplicate tracking of external supplier orders. |
| `support_messages` | `uq_support_messages_chat_msg` | `support_chat_id`, `support_message_id` | Prevents duplicate relaying of the same Telegram message. |
| `giveaway_tickets` | `uq_giveaway_tickets_gw_num` | `giveaway_id`, `number` | Ensures ticket numbers within a giveaway are contiguous and unique. |
| `campaign_entries` | `uq_campaign_entries_source_rule`| `campaign_id`, `source_type`, `source_id`, `rule_id` | Prevents duplicate ticket awards for the same event and rule. |
| `campaign_participants`| `uq_campaign_participants_user`| `campaign_id`, `user_id` | One materialized ticket cache per user per campaign. |
| `campaign_draw_snapshots`| `uq_campaign_draw_snapshots_campaign`| `campaign_id` | Exactly one frozen snapshot per campaign. |
| `campaign_draws` | `uq_campaign_draws_campaign` | `campaign_id` | Exactly one draw execution record per campaign. |
| `promocodes` | `uq_promocodes_code` | `code` | Enforces unique promotional voucher codes. |
| `promocode_usages` | `uq_promocode_usages_promo_order`| `promocode_id`, `order_id` | Prevents applying the same promo code multiple times to an order. |

---

## 2. Performance Indexes

```text
-- Products
Index("ix_products_active_category", "is_active", "category_id")
Index("ix_products_display_order", "display_order", "id")

-- Orders
Index("ix_orders_user_created", "user_id", "created_at")
Index("ix_orders_status", "status")

-- Admin Sessions & Tickets
Index("ix_admin_sessions_token_hash", "session_token_hash")
Index("ix_admin_sessions_expires_at", "expires_at")
Index("ix_admin_tg_tickets_ticket_hash", "ticket_hash")
Index("ix_admin_tg_tickets_expires_at", "expires_at")

-- Support Relay
Index("ix_support_conversations_customer", "customer_telegram_id", "status")
Index("ix_support_messages_conversation", "conversation_id")
Index("ix_support_messages_customer", "customer_telegram_id")

-- Giveaways & Raffles
Index("ix_giveaways_status_dates", "status", "starts_at", "ends_at")
Index("ix_giveaway_tickets_winner_claimed", "giveaway_id", "is_winner", "claimed_by_user_id")
Index("ix_campaign_entries_campaign_user", "campaign_id", "user_id")
Index("ix_campaign_winners_status", "fulfillment_status")
```

---

## 3. Database Check Constraints

- `chk_giveaways_counts`: `winner_count >= 1 AND ticket_count >= 1 AND winner_count <= ticket_count`
- `chk_campaigns_dates`: `starts_at < ends_at`
- `chk_campaign_rules_tickets`: `tickets_awarded >= 1`
- `chk_campaign_prizes_winner_count`: `winner_count >= 1`
- `chk_campaign_prizes_rank`: `rank >= 1`
- `chk_campaign_entries_tickets`: `tickets_count >= 1`
- `chk_campaign_participants_tickets`: `total_tickets >= 0`
