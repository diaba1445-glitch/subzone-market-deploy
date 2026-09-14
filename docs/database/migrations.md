# Alembic Migration History (0001–0030)

This document catalogs all 30 Alembic database migrations applied to the Subzone platform.

---

## 1. Complete Migration Register

| Revision ID | Filename | Purpose & Schema Modifications |
| :--- | :--- | :--- |
| `0001` | `0001_initial.py` | Baseline schema: `users`, `categories`, `products`, `orders`, `payments`, `supplier_orders`, `audit_logs`. |
| `0002` | `0002_financial_snapshots.py` | Added immutable financial snapshot columns to `orders`: `supplier_cost_usdt`, `exchange_rate_snapshot`, `supplier_cost_egp`, `gateway_fee_egp`, `risk_reserve_egp`, `customer_price_egp`, `profit_egp`. |
| `0003` | `0003_product_price_override.py` | Added `suggested_price` and `customer_price_override_egp` columns to `products`. |
| `0004` | `0004_pricing_settings.py` | Created singleton table `pricing_settings` for global markup, min profit, estimated fee, and risk reserve. |
| `0005` | `0005_product_store_visible.py` | Added `store_visible` boolean column to `products` (defaults to `1`). |
| `0006` | `0006_product_display_order.py` | Added `display_order` integer column and composite index `(display_order, id)` to `products`. |
| `0007` | `0007_support_relay.py` | Created support relay tables: `support_conversations` and `support_messages`. |
| `0008` | `0008_support_forum_topics.py` | Added `support_topic_id` column to `support_conversations` for Telegram forum supergroup integration. |
| `0009` | `0009_supplier_providers.py` | Created `supplier_providers` registry table for multi-supplier support. |
| `0010` | `0010_product_provider_fk.py` | Added `provider_id` FK to `products` with composite unique constraint `uq_products_provider_supplier`. |
| `0011` | `0011_supplier_order_provider.py` | Added `provider_id` FK to `supplier_orders` to preserve provider routing for fulfillment retries. |
| `0012` | `0012_team_invite_inputs.py` | Added `collected_inputs` JSON and `pending_input_field` to `checkout_sessions`; added `awaiting_input_correction` to `orders`. |
| `0013` | `0013_promotions_settings.py` | Created singleton table `promotions_settings` for store marketing banner text. |
| `0014` | `0014_product_custom_name.py` | Added `custom_name` presentation string override column to `products`. |
| `0015` | `0015_giveaway_system.py` | Created instant-win giveaway tables: `giveaways`, `giveaway_tickets`, `giveaway_participants`, `giveaway_winners`, `giveaway_attempts`. |
| `0016` | `0016_notification_delivery_message_id.py` | Added `telegram_message_id` and `sending_started_at` to `notification_deliveries`. |
| `0017` | `0017_giveaway_notification_deliveries.py` | Added `giveaway_id` and `giveaway_winner_id` to `notification_deliveries`. |
| `0018` | `0018_resource_catalog_approval.py` | Decoupled catalog architecture: created `resource_products` staging and `catalog_changes` review queue. |
| `0019` | `0019_admin_auth_and_audit.py` | Web Admin security: created `admin_users`, `admin_sessions`, and `admin_audit_logs`. |
| `0020` | `0020_admin_telegram_login_ticket.py` | Seamless Telegram-to-Web login: created `admin_telegram_login_tickets`. |
| `0021` | `0021_referral_system.py` | Created referral system tables: `referral_settings`, `referrals`, and `referral_chances`. |
| `0022` | `0022_referral_giveaway_linking.py` | Linked referral chances with instant giveaways (`tier1_giveaway_id`). |
| `0023` | `0023_promocode_engine.py` | Discount voucher system: created `promocodes` and `promocode_usages`. |
| `0024` | `0024_giveaway_custom_winner_message.py` | Added `winner_message` and `description` to `giveaways`. |
| `0025` | `0025_giveaway_auto_broadcast.py` | Added `auto_broadcast_winners` boolean flag to `giveaways`. |
| `0026` | `0026_promocode_giveaway_reward.py` | Added non-monetary giveaway rewards (`giveaway_id`, `giveaway_chance_count`) to `promocodes`. |
| `0027` | `0027_promocode_product_and_message_rewards.py` | Added `reward_product_id` and `reward_message` to `promocodes`. |
| `0028` | `0028_promocode_exhausted_message.py` | Added `exhausted_message` custom copy to `promocodes`. |
| `0029` | `0029_auto_broadcast_drafts_and_presets.py` | Created marketing automation tables: `broadcast_presets` and `broadcast_drafts`. |
| `0030` | `0030_promotional_campaigns_and_raffle_engine.py` | Promotional raffle engine: created `campaigns`, `campaign_rules`, `campaign_prizes`, `campaign_entries`, `campaign_participants`, `campaign_draw_snapshots`, `campaign_draws`, `campaign_winners`. |

---

## 2. Startup Execution Sequence

```bash
# 1. Widen version column in alembic_version table to support descriptive names
python scripts/widen_alembic_version.py

# 2. Apply all pending migrations sequentially to HEAD
alembic upgrade head
```
