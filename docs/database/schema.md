# Database Schema Overview

## 1. Relational Schema Architecture

The Subzone database schema encompasses 45 relational entities partitioned into 5 core functional clusters:

```text
+─────────────────────────────────────────────────────────────────────────────+
|                         SUBZONE DATABASE SCHEMA MAP                         |
+─────────────────────────────────────────────────────────────────────────────+

  1. Identity, Auth & Admin Audit
     ├── users                         # Telegram customer records
     ├── admin_users                   # Web admin dashboard accounts
     ├── admin_sessions                # Server-side web admin sessions
     ├── admin_telegram_login_tickets  # 90s single-use Telegram login tickets
     └── admin_audit_logs              # Admin action audit ledger

  2. Suppliers, Catalog & Approval Queue
     ├── supplier_providers            # Provider registry (InsightX, Reseller)
     ├── categories                    # Product categories
     ├── products                      # Official customer-visible catalog
     ├── resource_products             # Decoupled supplier resource staging
     ├── catalog_changes               # Pending supplier change approval queue
     └── pricing_rules                 # Product & category pricing overrides

  3. Checkout, Orders, Payments & Ledgers
     ├── checkout_sessions             # Ephemeral active checkout sessions
     ├── orders                        # Customer orders & financial snapshots
     ├── payments                      # Gateway transactions & masked wallets
     ├── payment_events                # Raw webhook payloads & idempotency
     ├── supplier_orders               # Supplier fulfillment dispatch records
     ├── payment_transactions          # Customer payment financial ledger
     ├── supplier_transactions         # Supplier fulfillment cost ledger
     └── refund_transactions           # Order refund ledger

  4. Promotions, Marketing, Giveaways & Campaigns
     ├── promotions_settings           # Singleton store announcement banner
     ├── pricing_settings              # Singleton global pricing parameters
     ├── broadcast_presets             # Automated broadcast templates
     ├── broadcast_drafts              # Broadcast drafts awaiting approval
     ├── promocodes                    # Discount vouchers & rewards
     ├── promocode_usages              # Historical coupon redemption ledger
     ├── giveaways                     # Instant-win giveaway campaigns
     ├── giveaway_tickets              # Pre-selected winning tickets
     ├── giveaway_participants         # User attempt tracking & cooldowns
     ├── giveaway_winners              # Winning claim records
     ├── giveaway_attempts             # Audit log of all ticket draws
     ├── campaigns                     # Promotional marketing raffle campaigns
     ├── campaign_rules                # Qualification criteria (Min spend, etc.)
     ├── campaign_prizes               # Tiered prizes (1st, 2nd, 3rd)
     ├── campaign_entries              # Immutable ticket-awarding ledger
     ├── campaign_participants         # Materialized active ticket cache
     ├── campaign_draw_snapshots       # Frozen cumulative ticket intervals
     ├── campaign_draws                # Cryptographic CSPRNG draw records
     ├── campaign_winners              # Selected raffle winners & claim status
     ├── referral_settings             # Singleton referral tier configuration
     ├── referrals                     # Inviter -> referee tracking
     └── referral_chances              # Lucky box chances & instant spins

  5. Support Relay & Notifications
     ├── support_conversations         # One logical thread per customer
     ├── support_messages              # Relayed customer & admin messages
     ├── notification_deliveries       # Notification queue & reply threading
     └── audit_logs                    # Order & system event history
```
