# Database Models Catalog

This catalog details all 45 ORM models declared in `app/models.py`.

---

## 1. Core Commerce Entities

| Entity | Table Name | Purpose | Primary Key | Important Fields | Relationships |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `User` | `users` | Telegram customers | `id` (int) | `telegram_user_id` (BigInt, Unique), `username`, `registered_at` | `orders: list[Order]` |
| `Category` | `categories` | Product categories | `id` (int) | `slug` (Unique), `name`, `is_active` | `products: list[Product]` |
| `Provider` | `supplier_providers` | Supplier bot registry | `id` (int) | `slug` (Unique, e.g. `insightx`, `reseller`), `name`, `is_active` | `products: list[Product]` |
| `Product` | `products` | Customer store catalog | `id` (int) | `provider_id`, `supplier_product_id`, `name`, `custom_name`, `customer_price`, `supplier_cost`, `suggested_price`, `customer_price_override_egp`, `availability`, `store_visible`, `display_order` | `provider: Provider`, `category: Category` |
| `ResourceProduct`| `resource_products` | Decoupled supplier resource staging | `id` (int) | `provider_id`, `supplier_product_id`, `supplier_cost`, `raw_cost`, `availability`, `last_synced_at` | `provider: Provider`, `product: Product` |
| `CatalogChange` | `catalog_changes` | Pending supplier updates queue | `id` (int) | `change_type`, `status` (`PENDING`), `current_data`, `proposed_data`, `reviewed_by` | `provider: Provider`, `product: Product` |
| `PricingRule` | `pricing_rules` | Product/Category markup rules | `id` (int) | `markup_type`, `markup_value`, `payment_fee_percent`, `minimum_profit` | — |

---

## 2. Orders & Payments Entities

| Entity | Table Name | Purpose | Primary Key | Important Fields | Relationships |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `CheckoutSession`| `checkout_sessions`| Active purchase lock | `id` (String 64) | `telegram_user_id`, `product_id`, `quantity`, `state`, `wallet_method`, `collected_inputs`, `expires_at` | `promocode: PromoCode` |
| `Order` | `orders` | Customer purchases | `id` (int) | `internal_order_id` (Unique), `status`, `customer_amount`, `supplier_cost`, `supplier_cost_usdt`, `exchange_rate_snapshot`, `gateway_fee_egp`, `profit_egp`, `delivery_result`, `collected_inputs`, `awaiting_input_correction` | `user: User`, `product: Product`, `payment: Payment`, `supplier_order: SupplierOrder` |
| `Payment` | `payments` | Gateway transactions | `id` (int) | `order_id` (Unique), `idempotency_key` (Unique), `gateway_transaction_id` (Unique), `gateway_reference`, `status`, `amount`, `wallet_method`, `wallet_number_last4` | `order: Order` |
| `PaymentEvent` | `payment_events` | Raw webhook audit | `id` (int) | `event_id` (Unique), `event_type`, `status`, `payload`, `received_at` | — |
| `SupplierOrder` | `supplier_orders` | External fulfillment | `id` (int) | `order_id` (Unique), `provider_id`, `idempotency_key` (Unique), `supplier_order_id` (Unique), `status`, `delivery_result` | `order: Order`, `provider: Provider` |
| `PaymentTransaction` | `payment_transactions` | Payment financial ledger | `id` (int) | `order_id`, `payment_id`, `amount`, `payment_fee`, `status` | — |
| `SupplierTransaction`| `supplier_transactions`| Supplier cost ledger | `id` (int) | `order_id`, `supplier_order_id`, `amount`, `status` | — |
| `RefundTransaction` | `refund_transactions` | Refund ledger | `id` (int) | `order_id`, `payment_id`, `amount`, `status`, `gateway_refund_id` | — |

---

## 3. Marketing, Giveaways, Campaigns & Loyalty

| Entity | Table Name | Purpose | Primary Key | Important Fields | Relationships |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `Giveaway` | `giveaways` | Instant win campaigns | `id` (int) | `name`, `product_id`, `winner_count`, `ticket_count`, `status`, `auto_broadcast_winners` | `tickets`, `participants`, `winners`, `attempts` |
| `GiveawayTicket` | `giveaway_tickets` | Pre-selected tickets | `id` (int) | `giveaway_id`, `number`, `is_winner`, `claimed_by_user_id`, `claimed_at` | `giveaway`, `winner_record` |
| `GiveawayParticipant`| `giveaway_participants`| User attempt tracking | `id` (int) | `giveaway_id`, `user_id`, `is_winner`, `last_attempted_at` | `giveaway`, `user` |
| `GiveawayWinner` | `giveaway_winners` | Winning claims | `id` (int) | `giveaway_id`, `user_id`, `ticket_id`, `order_id`, `fulfillment_status` | `giveaway`, `ticket`, `order` |
| `GiveawayAttempt` | `giveaway_attempts` | Draw attempt audit | `id` (int) | `giveaway_id`, `user_id`, `ticket_number`, `result` (`WIN`/`LOSS`) | `giveaway`, `user` |
| `Campaign` | `campaigns` | Promotional raffles | `id` (int) | `title`, `status`, `starts_at`, `ends_at`, `auto_draw_on_end` | `rules`, `prizes`, `entries`, `draw` |
| `CampaignRule` | `campaign_rules` | Ticket criteria | `id` (int) | `campaign_id`, `rule_type` (`MIN_SPEND`, etc.), `tickets_awarded` | `campaign`, `entries` |
| `CampaignPrize` | `campaign_prizes` | Tiered prizes | `id` (int) | `campaign_id`, `rank` (1st, 2nd..), `prize_type`, `prize_title`, `winner_count` | `campaign`, `winners` |
| `CampaignEntry` | `campaign_entries` | Ticket award ledger | `id` (int) | `campaign_id`, `user_id`, `tickets_count`, `source_type`, `source_id`, `status` | `campaign`, `rule` |
| `CampaignParticipant`| `campaign_participants`| Materialized tickets cache | `id` (int) | `campaign_id`, `user_id`, `total_tickets`, `last_ticket_at` | `campaign`, `user` |
| `CampaignDrawSnapshot`| `campaign_draw_snapshots`| Frozen ticket intervals | `id` (int) | `campaign_id` (Unique), `snapshot_hash` (SHA-256), `snapshot_data` | `campaign`, `draw` |
| `CampaignDraw` | `campaign_draws` | Cryptographic draw record | `id` (int) | `campaign_id` (Unique), `commit_hash`, `revealed_secret`, `status` | `campaign`, `snapshot`, `winners` |
| `CampaignWinner` | `campaign_winners` | Raffle winners | `id` (int) | `draw_id`, `prize_id`, `winning_ticket_number`, `claim_reference` (Unique), `fulfillment_status` | `draw`, `campaign`, `prize` |
| `ReferralSettings` | `referral_settings` | Referral singleton config | `id` (1) | `tier1_enabled`, `tier1_win_rate_percent`, `tier1_daily_cap`, `tier2_min_order_amount`, `anti_fraud_same_phone` | — |
| `Referral` | `referrals` | Referrer-referee link | `id` (int) | `referrer_id`, `referee_id` (Unique), `status`, `qualifying_order_id` | `chances` |
| `ReferralChance` | `referral_chances` | Lucky boxes / spins | `id` (int) | `user_id`, `referral_id`, `tier`, `status` (`AVAILABLE`), `result` | `referral`, `promocode` |
| `PromoCode` | `promocodes` | Discount vouchers | `id` (int) | `code` (Unique), `reward_type`, `discount_type`, `discount_value`, `max_uses`, `max_uses_per_user`, `allow_below_cost` | `usages` |
| `PromoCodeUsage` | `promocode_usages` | Redemption ledger | `id` (int) | `promocode_id`, `user_id`, `order_id`, `discount_amount`, `used_at` | `promocode`, `order` |
| `BroadcastPreset` | `broadcast_presets` | Event broadcast templates| `id` (int) | `event_type` (Unique), `template_text`, `button_text_template`, `is_enabled` | — |
| `BroadcastDraft` | `broadcast_drafts` | Draft approval queue | `id` (int) | `event_type`, `product_id`, `status` (`PENDING_APPROVAL`), `message_text`, `reviewed_by` | `product`, `reviewer` |

---

## 4. Administration, Support & Logging Entities

| Entity | Table Name | Purpose | Primary Key | Important Fields | Relationships |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `AdminUser` | `admin_users` | Web admin accounts | `id` (int) | `username` (Unique), `password_hash`, `role`, `is_active`, `telegram_user_id` | `sessions`, `audit_logs` |
| `AdminSession` | `admin_sessions` | Server-side web sessions | `id` (int) | `session_token_hash` (Unique), `admin_user_id`, `expires_at`, `ip_address` | `admin_user` |
| `AdminAuditLog` | `admin_audit_logs` | Web admin action audit | `id` (int) | `admin_user_id`, `action`, `resource_type`, `resource_id`, `details`, `ip_address` | `admin_user` |
| `AdminTelegramLoginTicket`| `admin_telegram_login_tickets`| 90s single-use web tickets | `id` (int) | `ticket_hash` (Unique), `telegram_user_id`, `expires_at`, `used_at` | `admin_user` |
| `SupportConversation`| `support_conversations`| Support thread per customer | `id` (int) | `customer_telegram_id`, `status` (`OPEN`/`CLOSED`), `support_topic_id` | `messages` |
| `SupportMessage` | `support_messages` | Relayed message mapping | `id` (int) | `conversation_id`, `customer_telegram_id`, `support_chat_id`, `support_message_id`, `direction` | `conversation` |
| `NotificationDelivery`| `notification_deliveries`| Notification queue & threading | `id` (int) | `order_id`, `notification_type`, `status`, `telegram_message_id`, `idempotency_key` (Unique) | `order`, `giveaway` |
| `PricingSettings` | `pricing_settings` | Global pricing parameters | `id` (1) | `default_markup_percent`, `min_profit_egp`, `estimated_gateway_fee_percent`, `risk_reserve_egp` | — |
| `PromotionsSettings` | `promotions_settings` | Store announcement banner | `id` (1) | `text`, `updated_by`, `updated_at` | — |
| `AuditLog` | `audit_logs` | General order audit log | `id` (int) | `order_id`, `actor_type`, `event_type`, `from_state`, `to_state`, `details` | — |
