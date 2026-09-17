# Post-Phase 7B — Architecture Discovery & Next Phase Proposal

**Document Version:** 2.0.0 (Pre-Implementation Gate Pass)  
**Status:** ARCHITECTURE DISCOVERY & ROADMAP SPECIFICATION — STRICT NO-CODE MODE  
**Target Milestone:** Wallet Economy v2.7 — Phase 8  
**Preceding Milestone:** Phase 7B (Customer EGP Wallet Withdrawals + Manual Admin Payout Governance) — COMPLETE AND PRODUCTION-APPROVED FOR DEFINED SCOPE  
**Verified Test Baseline:** 130 passing tests (26 Phase 7B concurrency/failure-injection tests, 10 Phase 7B negative reconciliation tests, 94 Phase 1–7A regression tests)  
**Author:** Antigravity AI Principal Systems Architect & Security Reviewer  
**Date:** September 2026  

```text
NO PRODUCTION CODE MODIFIED
NO DATABASE MIGRATION CREATED
NO EXISTING TEST MODIFIED
NO PRODUCTION API ALTERED
ZERO REFACTORING APPLIED TO PHASES 1 THROUGH 7B
```

---

## 1. Executive Summary

Following the formal production sign-off and approval of **Phase 7B (Customer EGP Wallet Withdrawals + Manual Admin Payout Governance)**, the Subzone Market backend economy possesses an immutable append-only wallet ledger using signed deltas and running balance snapshots, dedicated customer ticket accounting, CSPRNG Luck Events with atomic prize distribution, store checkout payment via wallet, FIFO order refund clawback, and a crash-safe manual administrative payout governance pipeline. 

The baseline is verified by **130 passing automated tests**:
* **26/26** PostgreSQL 16 concurrency and failure-injection tests in [`tests/test_phase7b_withdrawal_postgres_concurrency.py`](file:///d:/subzone_market/tests/test_phase7b_withdrawal_postgres_concurrency.py).
* **10/10** negative reconciliation and edge-case tests in [`tests/test_phase7b_reconciliation_negative_cases.py`](file:///d:/subzone_market/tests/test_phase7b_reconciliation_negative_cases.py).
* **94/94** regression tests across Phase 1 through Phase 7A suites.

This document delivers a comprehensive, evidence-based architectural audit of the actual repository state. The central finding of this audit is:

> [!IMPORTANT]
> **The Truncated Customer Journey Dilemma**:  
> The backend financial services and administrative governance console are complete and production-approved for the defined Phase 1–7B scope. However, the **customer-facing experience remains severely truncated**. In the Next.js Telegram Mini App ([`admin-dashboard/src/app/market/`](file:///d:/subzone_market/admin-dashboard/src/app/market/)), there is **zero UI** for customers to request or track wallet withdrawals, **zero UI** to discover, browse, or play Luck Events, and **zero UI** to inspect their dedicated ticket balance or ticket transaction history. Furthermore, withdrawal outbox notifications are enqueued into [`notification_deliveries`](file:///d:/subzone_market/app/models.py#L496) but have **no delivery worker** in [`app/jobs.py`](file:///d:/subzone_market/app/jobs.py).

Implementing an automated external disbursement adapter (e.g. Fawry/Paymob API) or an advanced multi-supplier balancing engine at this juncture would automate an empty queue. The logical, dependency-sound next milestone is:

**Phase 8: Customer Economy Experience & Telegram Mini App Integration**  
Comprising two tightly scoped workstreams:
* **Workstream A**: Customer Economy Experience (Mini App, customer API client SDK, Telegram commands, UI surfaces).
* **Workstream B**: Withdrawal Notification Delivery (Outbox delivery worker in [`app/jobs.py`](file:///d:/subzone_market/app/jobs.py), atomic claims, retries, stale-lease recovery, Telegram delivery).

---

## 2. Current System Capability Map

Below is the factual, evidence-based capability map across all 23 core architectural domains of the current repository.

| # | Domain | Implemented Functionality | Backend Endpoints / Services | Database Entities | Frontend Surfaces | Tests | Current Limitations & Gaps | Architectural Dependencies |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **1** | **Catalog** | Category hierarchy, product classification, wholesale sync staging, 2-stage approval queue | `GET /api/catalog`, [`app/admin/categories.py`](file:///d:/subzone_market/app/admin/categories.py), [`app/admin/catalog_approvals.py`](file:///d:/subzone_market/app/admin/catalog_approvals.py), `CatalogService` | `Category`, `ResourceProduct`, `CatalogChange` | Admin Dashboard: `/categories`, `/approvals`. Mini App: `/market` category filter | `test_catalog_decoupling_approval.py`, `test_catalog_pagination_refresh.py` | Manual approval required for upstream changes; no regex auto-mapping | Relies on provider sync and category FK |
| **2** | **Products** | Digital goods products, custom names, pricing rules, display reordering, visibility flags | [`app/admin/products.py`](file:///d:/subzone_market/app/admin/products.py), [`app/customer_api.py`](file:///d:/subzone_market/app/customer_api.py) (`/products`, `/products/{id}`) | `Product`, `PricingRule` | Admin Dashboard: `/products`. Mini App: `/market`, `ProductDrawer.tsx` | `test_product_rename.py`, `test_store_visibility.py`, `test_product_display_order.py` | Single product items; no SKU/variant grouping (e.g. 1-mo vs 12-mo are separate products) | Category FK, Provider FK |
| **3** | **Supplier Integration** | Dual-provider wholesale sync and order placement (InsightX Model A & Reseller API Provider B) | [`app/providers/insightx.py`](file:///d:/subzone_market/app/providers/insightx.py), [`app/providers/reseller.py`](file:///d:/subzone_market/app/providers/reseller.py), [`app/providers/registry.py`](file:///d:/subzone_market/app/providers/registry.py), [`app/admin/providers.py`](file:///d:/subzone_market/app/admin/providers.py) | `Provider`, `SupplierOrder`, `SupplierTransaction` | Admin Dashboard: `/approvals`, provider status view | `test_insightx_provider.py`, `test_reseller_provider.py`, `test_preflight_supplier_balance.py` | Static provider assignment per product; no dynamic auto-failover if balance low | Provider HTTP API credentials |
| **4** | **Orders** | E-commerce checkout, order lifecycle (`PENDING_PAYMENT` $\to$ `COMPLETED`), delivery code storage | [`app/customer_api.py`](file:///d:/subzone_market/app/customer_api.py) (`/checkout`, `/orders`, `/orders/{id}`), [`app/admin/orders.py`](file:///d:/subzone_market/app/admin/orders.py), `OrderService`, `FulfillmentService` | `Order`, `CheckoutSession`, `AuditLog` | Admin Dashboard: `/orders`. Mini App: `/market/orders`, `/market/orders/[id]`. Telegram Bot: `/orders` | `test_orders_and_webhooks.py`, `test_fulfillment_notifications.py`, `test_phase7a_admin_orders.py` | Single-product purchase per checkout session (no multi-item cart) | Products, Payments, Users |
| **5** | **Payments** | Sha7nawy Cash Gateway (Vodafone/Orange/Etisalat Cash) + Subzone Wallet 1-click checkout | `POST /webhooks/payment`, `PaymentService`, `Sha7nawyPaymentProvider`, `WalletService` | `Payment`, `PaymentEvent`, `PaymentTransaction`, `RefundTransaction` | Mini App: `CheckoutModal.tsx` (Mobile wallet selection + Subzone Wallet option) | `test_payment_cancellation.py`, `test_checkout_profitability.py`, `test_phase7a_wallet_checkout.py` | Mobile wallet gateway requires manual USSD approval on phone; polling fallback loop | Sha7nawy gateway webhook signature |
| **6** | **Customers** | Telegram-authenticated customer profiles, activity tracking, account metrics | [`app/customer_api.py`](file:///d:/subzone_market/app/customer_api.py) (`/auth/telegram`, `/account`), [`app/admin/customers.py`](file:///d:/subzone_market/app/admin/customers.py) | `User` | Admin Dashboard: `/customers` (with wallet/ticket view). Mini App: `/market/account` | `test_customer_market_api.py`, `test_admin_phase2b.py` | Tied strictly to Telegram user ID; no email/password customer login | Telegram WebApp initData HMAC |
| **7** | **Authentication** | Dual-mode: Customer Telegram WebApp HMAC / Dev Header; Admin bcrypt + HttpOnly cookie + 90s Telegram ticket | [`app/services/admin_auth.py`](file:///d:/subzone_market/app/services/admin_auth.py), [`app/services/customer_auth.py`](file:///d:/subzone_market/app/services/customer_auth.py), [`app/admin_auth_api.py`](file:///d:/subzone_market/app/admin_auth_api.py) | `AdminUser`, `AdminSession`, `AdminTelegramLoginTicket` | Admin Dashboard: `/login`, `/telegram-auth`. Mini App: `TelegramProvider` | `test_admin_auth.py`, `test_admin_telegram_auth.py` | Admin session cookie `subzone_admin_session`; single-use 64-char ticket in chat | Passlib bcrypt, HMAC-SHA256 |
| **8** | **Promotions** | Announcement banner text, discount promo codes (fixed, percentage, ticket reward, product reward) | [`app/admin/promotions.py`](file:///d:/subzone_market/app/admin/promotions.py), [`app/admin/promocodes.py`](file:///d:/subzone_market/app/admin/promocodes.py), `PromoCodeService`, `PromotionsService` | `PromotionsSettings`, `PromoCode`, `PromoCodeUsage` | Admin Dashboard: `/promotions`. Mini App: `PromoRedeemModal.tsx`, `CheckoutModal.tsx` | `test_promotions_management.py`, `test_promocodes.py`, `test_promocode_product_and_message_rewards.py` | Promo text is plain string; promo codes validated in checkout transaction boundary | Rank 2 row lock in checkout |
| **9** | **Giveaways** | Ticket grid-picking giveaways, cooldown UX, winner selection, winner broadcast | [`app/customer_api.py`](file:///d:/subzone_market/app/customer_api.py) (`/giveaways/*`), [`app/admin/giveaways.py`](file:///d:/subzone_market/app/admin/giveaways.py), `GiveawayService` | `Giveaway`, `GiveawayTicket`, `GiveawayParticipant`, `GiveawayWinner`, `GiveawayAttempt` | Admin Dashboard: `/giveaways`. Mini App: `/market/giveaways` | `test_giveaway_models_phase1a.py` through `test_giveaway_winner_broadcast.py` (8 modules) | Separate from Phase 3 Luck Events and Phase 30 raffle campaigns; legacy model | Notifications outbox |
| **10** | **Referrals** | Referral deep links (`ref_<tg_id>`), reward counters, legacy Silver/Gold mystery boxes | [`app/admin/referrals.py`](file:///d:/subzone_market/app/admin/referrals.py), [`app/customer_api.py`](file:///d:/subzone_market/app/customer_api.py) (`/referrals/boxes/*`), `ReferralService` | `ReferralSettings`, `Referral`, `ReferralChance` | Admin Dashboard: `/referrals`. Mini App: `/market/account` (Lucky Boxes section). Bot: `/referral` | `test_referrals.py` | Mystery boxes are hardcoded to Silver/Gold tiers; duplicate concept with Phase 2/3 | Users, Order completion |
| **11** | **Tickets** | Dedicated spendable ticket ledger, contiguous sequencing, FIFO refund clawback | [`app/services/ticket_service.py`](file:///d:/subzone_market/app/services/ticket_service.py), [`app/services/order_ticket_refund_service.py`](file:///d:/subzone_market/app/services/order_ticket_refund_service.py), [`app/customer_api.py`](file:///d:/subzone_market/app/customer_api.py) (`/me/tickets`, `/me/tickets/history`) | `CustomerTicketBalance`, `CustomerTicket`, `OrderTicketRefundSettlement` | **NONE in Mini App**. **NONE in Admin Dashboard**. | `test_ticket_core.py`, `test_ticket_postgres_concurrency.py`, `test_phase6_ticket_earning_core.py`, `test_phase6_postgres_concurrency.py` | **Customers have NO UI to view ticket balance or history**. Admins have no ticket browser. | Rank 8 lock in global hierarchy |
| **12** | **Luck Events** | CSPRNG instant games, budget caps, winner limits, atomic ticket burn & wallet credit | [`app/services/luck_service.py`](file:///d:/subzone_market/app/services/luck_service.py), [`app/admin/luck_events.py`](file:///d:/subzone_market/app/admin/luck_events.py), [`app/customer_api.py`](file:///d:/subzone_market/app/customer_api.py) (`/luck-events/*`) | `LuckEvent`, `LuckEventAttempt` | Admin Dashboard: `/luck-events` (complete for defined scope). **Mini App: ZERO UI**. | `test_luck_core.py`, `test_luck_postgres_concurrency.py`, `test_luck_api.py`, `test_luck_admin_api.py` | **Customers have NO UI to discover, view, or play Luck Events**. Backend is fully ready. | Rank 3 $\to$ Rank 8 $\to$ Rank 9 locks |
| **13** | **Wallet** | Immutable append-only ledger using signed deltas and running balance snapshots, store checkout, refund credits | [`app/services/wallet_service.py`](file:///d:/subzone_market/app/services/wallet_service.py), [`app/customer_api.py`](file:///d:/subzone_market/app/customer_api.py) (`/me/wallet`, `/me/wallet/history`) | `UserWallet`, `WalletTransaction` | Mini App: `/market/account` (Wallet tab: balance, history). `CheckoutModal.tsx` | `test_wallet_core.py`, `test_wallet_postgres_concurrency.py`, `test_phase7a_wallet_checkout.py`, `test_phase7a_refund_integration.py` | EGP only; no external gateway top-up (earned via refunds, luck wins, rewards) | Rank 9 lock in global hierarchy |
| **14** | **Withdrawals** | Customer EGP withdrawal requests, locked balance escrow, 30m admin claim lease, payout dispatch | [`app/services/withdrawal_service.py`](file:///d:/subzone_market/app/services/withdrawal_service.py), [`app/customer_api.py`](file:///d:/subzone_market/app/customer_api.py) (`/me/withdrawals/*`), [`app/admin/withdrawals.py`](file:///d:/subzone_market/app/admin/withdrawals.py) | `WithdrawalRequest` | Admin Dashboard: `/withdrawals` (complete for defined scope). **Mini App: ZERO UI**. | `test_phase7b_withdrawal_postgres_concurrency.py` (26/26), `test_phase7b_reconciliation_negative_cases.py` (10/10) | **Customers have NO UI to submit, view, or cancel withdrawals**. Outbox delivery worker missing. | Rank 4 and Rank 9 locks |
| **15** | **Notifications** | Transactional outbox pattern, idempotent deliveries, stale-lease reclamation | [`app/services/notifications.py`](file:///d:/subzone_market/app/services/notifications.py), `purchase_notifications.py`, `luck_notifications.py`, `withdrawal_notifications.py` | `NotificationDelivery` | Admin Dashboard: Toast notifications. Customer: Telegram messages | `test_purchase_notifications.py`, `test_luck_notifications.py` | **Withdrawal notifications have NO worker in `jobs.py`**. Rows remain `PENDING` indefinitely. | Telegram Bot API |
| **16** | **Admin Governance** | Dual-role RBAC (`admin`, `superadmin`), emergency destination reveal, audit logging | `app/admin/*` (17 routers), [`app/services/admin_audit.py`](file:///d:/subzone_market/app/services/admin_audit.py) | `AdminUser`, `AdminAuditLog` | Admin Dashboard (15 management sections) | `test_admin_phase2a.py`, `test_admin_phase2b.py`, `test_luck_admin_api.py` | No web UI to browse `AdminAuditLog` table; no manual reconciliation trigger button | Admin sessions / RBAC |
| **17** | **Analytics** | Order counts, revenue aggregations, top-selling products, sales Excel export | [`app/admin/analytics.py`](file:///d:/subzone_market/app/admin/analytics.py), [`app/services/export_service.py`](file:///d:/subzone_market/app/services/export_service.py) | `Order`, `Payment`, `Product` | Admin Dashboard: `/analytics` (charts, date filter, Excel download) | `test_excel_export.py` | Live query computation; no pre-computed daily aggregations or read replica | Database read performance |
| **18** | **Audit** | Administrative action auditing, order state transition audit trails | [`app/services/admin_audit.py`](file:///d:/subzone_market/app/services/admin_audit.py) (`log_admin_audit`), [`app/models.py`](file:///d:/subzone_market/app/models.py) (`AdminAuditLog`, `AuditLog`) | `AdminAuditLog`, `AuditLog` | **NONE in Admin Dashboard**. | `test_admin_phase2a.py` | `AdminAuditLog` records every admin mutation, but lacks a GET API endpoint or UI screen | Database transactions |
| **19** | **Reconciliation** | Wallet Invariants 1–8, Ticket Invariants 1–10, Luck Event budgets, Cross-domain check | [`app/services/reconciliation.py`](file:///d:/subzone_market/app/services/reconciliation.py), `ticket_reconciliation.py`, `luck_reconciliation.py` | `UserWallet`, `WalletTransaction`, `CustomerTicketBalance`, `CustomerTicket`, `LuckEvent`, `WithdrawalRequest` | Luck Events only (`/luck-events` recon card). **NONE for Wallet or Tickets**. | `test_phase7a_reconciliation.py`, `test_phase7b_reconciliation_negative_cases.py`, `test_luck_core.py` | Wallet and Ticket reconcilers cannot be triggered from Admin UI; tests/scripts only | Full ledger table scans |
| **20** | **Background Processing** | Periodic asyncio tasks: catalog sync, fulfillment poll, payment poll, outbox workers | [`app/jobs.py`](file:///d:/subzone_market/app/jobs.py) (`run_periodic_jobs`), [`app/main.py`](file:///d:/subzone_market/app/main.py) lifespan | None (in-memory asyncio loop) | None | `test_sync_command.py` | Single-process asyncio loop; cannot scale horizontally without distributed lock | Event loop, Database sessions |
| **21** | **Telegram Bot** | Conversational commands (`/start`, `/store`, `/orders`, `/account`, `/admin`, `/pricing`) | [`app/telegram.py`](file:///d:/subzone_market/app/telegram.py) (6,407 lines), `TelegramPollingWorker` | `User` | Telegram chat client | `test_telegram_commands.py`, `test_telegram_ui.py`, `test_telegram_broadcast.py` | Monolithic file; lacks `/wallet`, `/withdraw`, `/luck`, `/tickets`; `/account` lacks balances | Telegram long-polling |
| **22** | **Telegram Mini App** | Responsive WebApp: catalog, product drawer, orders, checkout, account, mystery boxes | `admin-dashboard/src/app/market/`, `src/components/market/` | Uses customer REST APIs | Telegram WebApp container / Mobile browser | Next.js production build (`next build` passes) | **Missing Luck Arena, Withdrawal flow, and Ticket dashboard**. Mystery boxes legacy UX | Next.js 15, Tailwind, BFF proxy |
| **23** | **Admin Dashboard** | Enterprise admin console: products, pricing, orders, withdrawals, luck events, analytics | `admin-dashboard/src/app/(dashboard)/`, `src/components/` | Uses admin REST APIs | Desktop / Tablet browser | Next.js production build (`next build` passes) | Missing Audit Log viewer; missing Wallet/Ticket reconciliation screen | Next.js 15, React Query |

---

## 3. Completed Architecture Baseline

The Subzone Market repository has established a mathematically verifiable financial and gaming core across Phases 1 through 7B:

```text
┌────────────────────────────────────────────────────────────────────────────────────────┐
│             COMPLETED ARCHITECTURE BASELINE (PHASES 1–7B AUDITED SCOPE)                │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Phase 1: Immutable Wallet Ledger                                                       │
│   • user_wallets + wallet_transactions (PostgreSQL engine-level immutable trigger)     │
│   • Contiguous sequence numbering (1..N), running balance snapshots, 8 invariants      │
│   • Row-level pessimistic locking at Rank 9                                            │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Phase 2: Dedicated Customer Ticket Ledger                                              │
│   • customer_ticket_balances + customer_tickets (PostgreSQL immutable trigger)         │
│   • Contiguous per-customer ticket sequence (1..N), single-use (source_type, source_id)│
│   • Row-level pessimistic locking at Rank 8, 10 reconciliation invariants              │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Phase 3: Luck Events Engine                                                            │
│   • luck_events + luck_event_attempts (CSPRNG rng_roll 1..10,000, attempt idempotency) │
│   • Atomic prize flow: burns tickets at Rank 8, credits wallet prize at Rank 9         │
│   • Budget cap & winner limit enforcement under Rank 3 lock                            │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Phase 4: Customer Luck Event API                                                       │
│   • GET /luck-events, GET /luck-events/{id}, POST /luck-events/{id}/play               │
│   • Half-open time boundaries, tiered rate limiting, transactional outbox logging     │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Phase 5: Luck Event Admin Governance                                                   │
│   • app/admin/luck_events.py + Next.js /luck-events admin dashboard                    │
│   • Optimistic concurrency (expected_updated_at), state machine, live metrics card     │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Phase 6: Order Ticket Refund Settlement                                                │
│   • order_ticket_refund_settlements (FIFO clawback tracking of unearned tickets)       │
│   • Integration into order cancellation / refund workflow                              │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Phase 7A: Wallet Store Checkout & Order Refunds                                        │
│   • subzone_wallet 1-click checkout (atomic order + wallet debit inside single TX)    │
│   • Automated wallet refunds on order cancellation/failure, customer history API       │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Phase 7B: Customer EGP Withdrawals & Admin Payout Governance                           │
│   • withdrawal_requests (Vodafone Cash, InstaPay, Bank Account destination validation) │
│   • Partial unique index on active request per customer, 30m claim lease concurrency   │
│   • Crash-safe manual payout governance (REQUESTED -> APPROVED -> PROCESSING -> PAID)  │
│   • Comprehensive reconciliation: orphaned locks, aggregate balances, claim leaks     │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## 4. Authoritative Lock Hierarchy Reconciliation

A line-by-line inspection of all `with_for_update()` call sites across the codebase establishes the authoritative 10-rank lock hierarchy (reconciled against [`docs/architecture/PHASE_7B_ARCHITECTURE.md`](file:///d:/subzone_market/docs/architecture/PHASE_7B_ARCHITECTURE.md#L450)):

### 4.1 Authoritative 10-Rank Table

| Rank | Database Entity | Service File Reference | Lock Scope & Purpose |
| :---: | :--- | :--- | :--- |
| **Rank 1** | `CheckoutSession` | [`app/services/orders.py`](file:///d:/subzone_market/app/services/orders.py#L216) | Serializes customer checkout state transition |
| **Rank 2** | `PromoCode` | [`app/services/promocode_service.py`](file:///d:/subzone_market/app/services/promocode_service.py#L234), [`orders.py`](file:///d:/subzone_market/app/services/orders.py#L269) | Usage count deduction & eligibility validation |
| **Rank 3** | `LuckEvent` | [`app/services/luck_service.py`](file:///d:/subzone_market/app/services/luck_service.py#L206) | Serializes play attempts, budget distribution & winner counts |
| **Rank 4** | `WithdrawalRequest` | [`app/services/withdrawal_service.py`](file:///d:/subzone_market/app/services/withdrawal_service.py#L411) | Serializes admin approval, dispatch, claim takeover, and cancellation |
| **Rank 5** | `Order` | [`app/services/orders.py`](file:///d:/subzone_market/app/services/orders.py#L593), [`fulfillment.py`](file:///d:/subzone_market/app/services/fulfillment.py#L223) | Serializes order state machine transitions & refund triggers |
| **Rank 6** | `SupplierOrder` | [`app/services/fulfillment.py`](file:///d:/subzone_market/app/services/fulfillment.py#L270) | Serializes supplier fulfillment execution & code storage |
| **Rank 6.5** | `Referral` | [`app/services/referral_service.py`](file:///d:/subzone_market/app/services/referral_service.py#L335) | Serializes referral qualification & reward grants |
| **Rank 7** | `CampaignParticipant` | [`app/services/campaign_service.py`](file:///d:/subzone_market/app/services/campaign_service.py#L462) | Serializes campaign entry allocation & drawing snapshots |
| **Rank 8** | `CustomerTicketBalance` | [`app/services/ticket_service.py`](file:///d:/subzone_market/app/services/ticket_service.py#L129) | Serializes ticket sequence allocation & available ticket mutations |
| **Rank 9** | `UserWallet` | [`app/services/wallet_service.py`](file:///d:/subzone_market/app/services/wallet_service.py#L171) | Serializes financial sequence allocation, debits, credits & escrow locks |

### 4.2 Audited Multi-Rank Transaction Paths

Every audited multi-rank transaction path in the codebase strictly acquires locks in ascending rank order ($1 \to 9$):

1. **Wallet Checkout Path**:
   $$\text{CheckoutSession (Rank 1)} \longrightarrow \text{PromoCode (Rank 2)} \longrightarrow \text{Order created} \longrightarrow \text{UserWallet (Rank 9)}$$
   *Evidence*: [`app/services/orders.py`](file:///d:/subzone_market/app/services/orders.py#L216), [`app/customer_api.py`](file:///d:/subzone_market/app/customer_api.py#L740).
2. **Order Fulfillment & Ticket Earning Path**:
   $$\text{Order (Rank 5)} \longrightarrow \text{SupplierOrder (Rank 6)} \longrightarrow \text{Referral (Rank 6.5)} \longrightarrow \text{CustomerTicketBalance (Rank 8)}$$
   *Evidence*: [`app/services/fulfillment.py`](file:///d:/subzone_market/app/services/fulfillment.py#L223-L270), [`app/services/referral_service.py`](file:///d:/subzone_market/app/services/referral_service.py#L335).
3. **Order Cancellation & Refund Clawback Path**:
   $$\text{Order (Rank 5)} \longrightarrow \text{CustomerTicketBalance (Rank 8)} \longrightarrow \text{UserWallet (Rank 9)}$$
   *Evidence*: [`app/services/fulfillment.py`](file:///d:/subzone_market/app/services/fulfillment.py#L730), [`app/services/order_ticket_refund_service.py`](file:///d:/subzone_market/app/services/order_ticket_refund_service.py#L192).
4. **Luck Event Play Path**:
   $$\text{LuckEvent (Rank 3)} \longrightarrow \text{CustomerTicketBalance (Rank 8)} \longrightarrow \text{UserWallet (Rank 9)}$$
   *Evidence*: [`app/services/luck_service.py`](file:///d:/subzone_market/app/services/luck_service.py#L206).
5. **Withdrawal Request Creation Path**:
   $$\text{UserWallet (Rank 9 FOR UPDATE)} \longrightarrow \text{INSERT WithdrawalRequest (Rank 4 row created)} \longrightarrow \text{WalletService.lock_funds()}$$
   *Evidence*: [`app/services/withdrawal_service.py`](file:///d:/subzone_market/app/services/withdrawal_service.py#L281-L365). Creation acquires Rank 9 exclusively and inserts an unreferenced new row; it never attempts to lock an existing row at Rank 1–8.
6. **Withdrawal Settlement / Cancellation / Rejection / Failure Path**:
   $$\text{WithdrawalRequest (Rank 4 FOR UPDATE)} \longrightarrow \text{UserWallet (Rank 9 FOR UPDATE)}$$
   *Evidence*: [`app/services/withdrawal_service.py`](file:///d:/subzone_market/app/services/withdrawal_service.py#L411-L427, L527-L545, L708-L758).

**Lock Reconciliation Verdict**: No lock-order inversion was identified in the audited transaction paths.

---

## 5. Notification Infrastructure Contract Audit

Inspection of existing notification workers in [`app/services/purchase_notifications.py`](file:///d:/subzone_market/app/services/purchase_notifications.py), [`app/services/luck_notifications.py`](file:///d:/subzone_market/app/services/luck_notifications.py), and [`app/models.py`](file:///d:/subzone_market/app/models.py#L496) reveals a well-established, standardized outbox protocol. Phase 8 Workstream B will reuse this architecture directly:

```text
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                        ESTABLISHED OUTBOX PROTOCOL SPECIFICATION                       │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ 1. Lifecycle Statuses:                                                                 │
│    • PENDING: Initial state enqueued within caller business transaction               │
│    • SENDING: Atomically claimed by worker with incremented attempts & timestamp       │
│    • SENT: Successfully transmitted to Telegram Bot API                                │
│    • FAILED: Errored on send; eligible for retry if attempts < MAX_DELIVERY_ATTEMPTS   │
│    • EXHAUSTED: Terminal failure after reaching MAX_DELIVERY_ATTEMPTS (5)              │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ 2. Atomic Claim Mechanism:                                                             │
│    UPDATE notification_deliveries                                                      │
│    SET status = 'SENDING', sending_started_at = :now, attempts = attempts + 1          │
│    WHERE id = :candidate_id                                                            │
│      AND (                                                                             │
│            (status IN ('PENDING', 'FAILED') AND attempts < 5)                          │
│         OR (status = 'SENDING' AND sending_started_at < :stale_threshold AND attempts < 5)│
│      )                                                                                 │
│    Followed immediately by db.commit() to publish the claim lease.                     │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ 3. Stale Lease Recovery:                                                               │
│    Lease timeout: 300 seconds (5 minutes). Stale SENDING records are automatically     │
│    re-eligible for claim by subsequent worker ticks.                                   │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ 4. Idempotency Constraint:                                                             │
│    UniqueConstraint("idempotency_key", name="uq_notification_idempotency_key")         │
│    Nested savepoints (db.begin_nested()) absorb duplicate insert attempts safely.      │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ 5. Error & PII Handling:                                                               │
│    Telegram API exceptions truncate to 500 chars in last_error. Dest accounts masked.  │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

The withdrawal notification types defined in [`app/services/withdrawal_notifications.py`](file:///d:/subzone_market/app/services/withdrawal_notifications.py#L26) (`WITHDRAWAL_REQUESTED`, `WITHDRAWAL_APPROVED`, `WITHDRAWAL_REJECTED`, `WITHDRAWAL_CANCELLED`, `WITHDRAWAL_PAID`, `WITHDRAWAL_FAILED`, `WITHDRAWAL_HIGH_VALUE_ALERT`) are fully supported by this model.

---

## 6. Audit of Customer-Visible Luck Event Data

Inspection of [`app/customer_api.py`](file:///d:/subzone_market/app/customer_api.py#L1239-L1270) (`LuckEventListItem` and `LuckEventDetail`) establishes the exact customer authorization classification:

| Field | Customer Schema Status | Classification | Permitted in Phase 8 UI? |
| :--- | :--- | :--- | :---: |
| `id` | Present | Already customer-authorized | **YES** |
| `name` | Present | Already customer-authorized | **YES** |
| `description` | Present | Already customer-authorized | **YES** |
| `ticket_cost` | Present | Already customer-authorized | **YES** |
| `prize_amount` | Present | Already customer-authorized | **YES** |
| `currency` | Present | Already customer-authorized (EGP only) | **YES** |
| `status` | Present | Already customer-authorized | **YES** |
| `is_playable` | Present | Already customer-authorized (half-open time derived) | **YES** |
| `is_exhausted` | Present | Already customer-authorized | **YES** |
| `starts_at`, `ends_at` | Present | Already customer-authorized | **YES** |
| `win_probability_basis_points` | Absent in customer schema | Requires backend contract change | **NO (Deferred)** |
| `remaining_winners` | Absent in customer schema | Requires backend contract change | **NO (Deferred)** |
| `budget_cap` | Present only in admin schema | Internal financial limit | **NO (Forbidden)** |
| `distributed_budget` | Present only in admin schema | Sensitive accounting data | **NO (Forbidden)** |
| `budget_progress` | Present only in admin schema | Sensitive operational information | **NO (Forbidden)** |

> [!IMPORTANT]
> **Data Privacy & Server Authority Rule**:  
> The Phase 8 customer UI must strictly consume the existing, authorized customer schema (`LuckEventListItem`). **No internal budget or accounting numbers (`budget_cap`, `distributed_budget`) may be displayed to customers.** Win probability and remaining winners are omitted from Phase 8 customer UI unless a dedicated customer contract expansion is separately proposed and approved.

---

## 7. Customer Withdrawal Idempotency Contract Audit

Inspection of [`app/customer_api.py`](file:///d:/subzone_market/app/customer_api.py#L1731-L1776) and [`app/services/withdrawal_service.py`](file:///d:/subzone_market/app/services/withdrawal_service.py#L259-L278) verifies the idempotency mechanism:

* **Field Name**: `idempotency_key` (in JSON payload [`CustomerWithdrawalCreateRequest`](file:///d:/subzone_market/app/customer_api.py#L1736)).
* **Database Target**: `WithdrawalRequest.client_idempotency_key` ([`app/models.py`](file:///d:/subzone_market/app/models.py#L1838)).
* **Database Constraint**: `UniqueConstraint("customer_id", "client_idempotency_key", name="uq_withdrawal_customer_idempotency")`.
* **Replay Semantics**: If a customer resubmits with the same `(customer_id, idempotency_key)` and identical parameters (`amount`, `destination_type`, `destination_account`), the server returns the existing `WithdrawalRequest` cleanly (`201 Created` with existing entity).
* **Conflict Semantics**: If the same key is reused with different parameters, the server raises `IdempotencyConflictError` (`409 Conflict`).
* **Frontend Guidance**: The Mini App must generate a single UUIDv4 upon modal opening or initial submit attempt. In the event of a network timeout or duplicate tap, resubmission with the same UUIDv4 is completely safe and guarantees zero duplicate fund locks.

---

## 8. Preservation of Server Authority

Client-side validation in the Mini App is for **user experience assistance only**. Under no circumstances does client validation supersede backend invariants:

* **Financial Source of Truth**: Backend services (`WalletService`, `WithdrawalService`, `TicketService`, `LuckService`) are the sole authority for:
  - Account solvency and locked balances.
  - Withdrawal limits (50.00 EGP min, 5,000.00 EGP max, 10,000.00 EGP rolling 24h limit).
  - 15-minute withdrawal cooldown after terminal payouts.
  - Maximum 1 concurrent active withdrawal per customer.
  - Destination account formatting and normalization.
  - CSPRNG random roll generation (`rng_roll` 1..10,000) and prize determination.
  - Attempt idempotency and ticket burning.
* **Fail-Closed Principle**: If any discrepancy occurs between frontend display and backend response, the frontend must defer to the backend error code.

---

## 9. Legacy Mystery Boxes Scope: UI De-emphasis Only

To eliminate ambiguity regarding referral mystery boxes (migration `0021_referral_system.py`):

* **Scope**: **UI de-emphasis and visual repositioning only**.
* **Strict Constraints**:
  - **Zero deletion** of legacy `referrals` or `referral_chances` database rows.
  - **Zero modification** of customer historical referral balances.
  - **Zero migration** of legacy referral data into `customer_tickets`.
  - **Zero modification** to `ReferralService` backend logic.
* In the Mini App `/market/account` view, the referral link and invite stats remain prominent, while the Silver/Gold mystery box picker is moved to a secondary "Legacy Rewards" drawer. Full backend consolidation of legacy referral rewards into dedicated tickets is deferred to a future phase.

---

## 10. Telegram Bot Architecture Scope

Inspection of [`app/telegram.py`](file:///d:/subzone_market/app/telegram.py) (6,407 lines) and `configure_bot_commands()` dictates the bot expansion boundaries:

* **Command Registration**: Update `PUBLIC_BOT_COMMANDS` to register `/wallet`, `/tickets`, and `/luck`.
* **Deep Linking**: Bot commands will utilize Telegram `inline_keyboard` with `web_app` buttons pointing to direct Mini App deep routes:
  - `/wallet` $\to$ Summary message (Available Balance, Locked Balance) + WebApp button: `🚀 Open Wallet & Withdraw`.
  - `/tickets` $\to$ Summary message (Available Tickets, Earned Tickets) + WebApp button: `🎟️ Open Tickets & History`.
  - `/luck` $\to$ Active Luck Events overview + WebApp button: `🎰 Play in Luck Arena`.
* **Security & PII Boundary**: Sensitive financial input (entering Vodafone Cash mobile numbers, InstaPay addresses, or IBANs) **must remain strictly inside the Mini App WebApp**. Customers will not enter payout destinations in plaintext chat history.
* **Enriched Account Command**: The existing `/account` command is updated to print live Wallet Balance (EGP) and Spendable Ticket count alongside existing user details.

---

## 11. Mini App Information Architecture Decision

To avoid crowded, unreadable navigation on mobile viewports (e.g. 320px–375px screens), the Mini App bottom navigation maintains a sleek **4-tab structure**:

```text
┌────────────────────────────────────────────────────────────────────────┐
│                   MINI APP 4-TAB NAVIGATION ARCHITECTURE               │
├───────────────┬────────────────┬───────────────┬───────────────────────┤
│ Tab 1: Store  │ Tab 2: Luck    │ Tab 3: Orders │ Tab 4: Wallet/Account │
│ (/market)     │ (/market/luck) │ (/market/     │ (/market/account)     │
│               │                │  orders)      │                       │
├───────────────┼────────────────┼───────────────┼───────────────────────┤
│ • Categories  │ • Luck Arena   │ • Active      │ Sub-tabs:             │
│ • Products    │ • Play Modal   │   Orders      │ 1. Wallet & Payouts   │
│ • Search      │ • Ticket Burn  │ • Delivered   │ 2. Ticket Ledger      │
│ • 1-Click Buy │ • Win Reveal   │   Codes       │ 3. Referrals & Link   │
│               │                │               │ 4. Settings & Support │
└───────────────┴────────────────┴───────────────┴───────────────────────┘
```

* **Giveaways**: Legacy grid giveaways are accessible via a banner link in the Luck Arena and inside the Rewards sub-tab.
* **Responsive Layout**: Designed for single-hand mobile touch interactions with haptic feedback.

---

## 12. Candidate Phase 8 Options

---

### CANDIDATE 1 (RECOMMENDED): Customer Economy Experience & Telegram Mini App Integration
* **Phase Name**: **Phase 8: Customer Economy Experience & Telegram Mini App Integration**
* **Workstream A (Customer Experience)**:
  - Customer Withdrawal Drawer & Modal in Next.js Mini App (`/market/account`).
  - Active Withdrawal Status Tracker with cancellation capability.
  - Luck Events Gaming Arena in Next.js Mini App (`/market/luck`).
  - Dedicated Customer Ticket Ledger & Balance view.
  - Telegram Bot economy commands (`/wallet`, `/tickets`, `/luck`, enriched `/account`).
  - Complete TypeScript client SDK in [`admin-dashboard/src/lib/api/market.ts`](file:///d:/subzone_market/admin-dashboard/src/lib/api/market.ts).
* **Workstream B (Withdrawal Notification Delivery)**:
  - Implement `deliver_pending_withdrawal_notifications()` in [`app/services/withdrawal_notifications.py`](file:///d:/subzone_market/app/services/withdrawal_notifications.py).
  - Register periodic worker in [`app/jobs.py`](file:///d:/subzone_market/app/jobs.py).
  - Full atomic claim, retry counter, stale lease recovery, and Telegram sending.
* **Financial Core Impact**: **NONE**. Interacts strictly with existing, verified financial endpoints and outbox tables.
* **Database Changes**: **NONE**. Zero migrations.
* **Estimated Complexity**: **Medium**.

---

### CANDIDATE 2 (PROVISIONAL — NOT YET APPROVED): Automated External Disbursement Provider
* **Objective**: Third-party automated disbursement provider (Paymob / Fawry Disburse API).
* **Status**: Provisional. Recommended after real customer withdrawal volume justifies automated gateway contracts.
* **Financial Core Impact**: DIRECT.

---

### CANDIDATE 3 (PROVISIONAL — NOT YET APPROVED): Admin Observability & Reconciliation Portal
* **Objective**: Dashboard UI to browse [`AdminAuditLog`](file:///d:/subzone_market/app/models.py#L852) and execute on-demand Wallet & Ticket reconciliations.
* **Status**: Provisional. Recommended for operational hardening.
* **Financial Core Impact**: NONE.

---

### CANDIDATE 4 (PROVISIONAL — NOT YET APPROVED): Distributed Task Queue & Worker Architecture
* **Objective**: Transition background tasks from asyncio to PostgreSQL `SKIP LOCKED` / Celery queue.
* **Status**: Provisional. Recommended when scaling across multiple container replicas.
* **Financial Core Impact**: INDIRECT.

---

## 13. Dependency Graph & Roadmap Sequencing

```mermaid
flowchart TD
    subgraph Approved_Baseline [Approved Baseline: Phases 1 to 7B]
        P1[Phase 1: Wallet Ledger]
        P2[Phase 2: Ticket Ledger]
        P3[Phase 3: Luck Events Engine]
        P4[Phase 4: Customer Luck API]
        P5[Phase 5: Luck Event Admin Governance]
        P6[Phase 6: Order Ticket Refund Settlement]
        P7A[Phase 7A: Wallet Checkout & Refunds]
        P7B[Phase 7B: Withdrawals & Admin Payout Governance]
    end

    Approved_Baseline --> Phase8[Phase 8: Customer Economy Experience & Mini App Integration]
    
    Phase8 -.-> Phase9[PROVISIONAL: Phase 9 - Automated Payout Provider]
    Phase8 -.-> Phase10[PROVISIONAL: Phase 10 - Admin Observability & Reconciliation Portal]
    Phase9 -.-> Phase11[PROVISIONAL: Phase 11 - Distributed Task Queue Architecture]
```

---

## 14. Phase 8 Financial Boundary & Invariant Constraints

### Financial Core Modification: NONE

Phase 8 introduces **zero changes** to financial mutation logic:
* **No changes** to [`WalletService`](file:///d:/subzone_market/app/services/wallet_service.py) financial rules, balances, or sequences.
* **No changes** to [`TicketService`](file:///d:/subzone_market/app/services/ticket_service.py) sequence allocation or balance rules.
* **No changes** to [`LuckService`](file:///d:/subzone_market/app/services/luck_service.py) CSPRNG or prize distribution rules.
* **No changes** to [`WithdrawalService`](file:///d:/subzone_market/app/services/withdrawal_service.py) state transitions, claim leases, or escrow locks.
* **Zero modifications** to database schemas or triggers.

### Allowed Backend Modifications (Workstream B Only)
The only allowed backend changes are:
1. Adding the outbox delivery worker function `deliver_pending_withdrawal_notifications()` in [`app/services/withdrawal_notifications.py`](file:///d:/subzone_market/app/services/withdrawal_notifications.py).
2. Calling this delivery worker inside [`app/jobs.py`](file:///d:/subzone_market/app/jobs.py).
3. Adding bot command dispatchers and helpers in [`app/telegram.py`](file:///d:/subzone_market/app/telegram.py).

Workstream B operates strictly on [`notification_deliveries`](file:///d:/subzone_market/app/models.py#L496) and cannot alter financial ledger balances.

---

## 15. Comprehensive Phase 8 Testing Strategy

The Phase 8 implementation plan must execute testing across all five distinct testing tiers:

### 15.1 Backend Notification Delivery Tests (Workstream B)
* `test_withdrawal_notification_successful_delivery`: Delivers pending notification, marks `SENT`, sets `sent_at` and `telegram_message_id`.
* `test_withdrawal_notification_claim_race`: Two competing workers attempt claim; exactly one claims and delivers.
* `test_withdrawal_notification_stale_lease_recovery`: Delivery in `SENDING` past 300s is cleanly re-claimed and delivered.
* `test_withdrawal_notification_retry_backoff`: Network error triggers retry increment; transitions to `FAILED` until max attempts.
* `test_withdrawal_notification_max_attempts_exhausted`: Fails 5 times $\to$ transitions to `EXHAUSTED`.
* `test_withdrawal_notification_high_value_alert`: Dispatches to support group chat topic.
* `test_withdrawal_notification_failure_leaves_financial_state_intact`: Confirms zero wallet or withdrawal mutation on notification errors.

### 15.2 Customer API Integration Tests
* Full end-to-end tests for customer withdrawal submission, active query, and cancellation via API client.
* Ticket balance and paginated history response tests.
* Luck Event discovery and play execution integration tests.

### 15.3 Frontend Unit & State Tests
* Input pattern validation tests (Egyptian mobile wallets, InstaPay handle, IBAN).
* Client-side double-tap and optimistic disabling tests.
* Network timeout retry with preserved `idempotency_key`.
* Stale withdrawal state handling (`REQUESTED` $\to$ `PROCESSING`).

### 15.4 Mobile WebApp QA Matrix
* Responsive verification on 360px, 390px, and 414px mobile viewports.
* Virtual keyboard overlay and safe-area padding (`pb-24`, `safe-area-bottom`).
* Touch target sizes ($\ge 44\text{px}$) and haptic feedback triggering.

### 15.5 Regression Baseline
* Phase 7B Concurrency: 26/26 PASS.
* Phase 7B Negative Reconciliation: 10/10 PASS.
* Phase 1–7A Regression: 94/94 PASS.
* Next.js Production Build (`npm run build` in `admin-dashboard`): 0 errors.

---

## 16. FINAL PRE-IMPLEMENTATION ARCHITECTURE GATES

The following pre-implementation architecture gates have been audited against the active repository:

| Gate | Status | Verifiable Evidence |
| :--- | :---: | :--- |
| **1. Lock Hierarchy Reconciliation** | **PASS** | Audited all `with_for_update()` call sites. Global 10-rank hierarchy ($1 \to 9$) verified. Zero lock-inversion deadlocks identified. |
| **2. Notification Contract** | **PASS** | Inspected `purchase_notifications.py` and `luck_notifications.py`. Outbox claim, stale recovery, retry, and schema are fully standardized. |
| **3. Luck Customer Data Exposure** | **PASS** | Customer schema audited. Sensitive internal budget metrics (`budget_cap`, `distributed_budget`) excluded from Phase 8 UI. |
| **4. Withdrawal Idempotency Contract** | **PASS** | Verified `client_idempotency_key` and `uq_withdrawal_customer_idempotency`. Safe client-side UUIDv4 retry semantics confirmed. |
| **5. Telegram Architecture Audit** | **PASS** | Inspected `app/telegram.py`. Bot command registration, WebApp deep linking, and PII protection boundaries established. |
| **6. Mini App Navigation Decision** | **PASS** | 4-tab bottom navigation (`Store`, `Luck`, `Orders`, `Account/Wallet`) selected to preserve mobile UX without crowding. |
| **7. Legacy Mystery-Box Scope** | **PASS** | Clarified to **UI de-emphasis only**. Zero DB deletion, zero ledger modification, zero financial migration. |
| **8. Financial-Core Boundary** | **PASS** | Financial core modification: **NONE**. Workstream B (notifications) decoupled from financial ledger. |

---

## 17. Evidence / Repository References

| Component | Repository Path | Line Reference / Identifier |
| :--- | :--- | :--- |
| **Withdrawal Model** | [`app/models.py`](file:///d:/subzone_market/app/models.py) | L1746–1886 (`WithdrawalRequest`) |
| **Customer Withdrawal APIs** | [`app/customer_api.py`](file:///d:/subzone_market/app/customer_api.py) | L1760–1915 (`/me/withdrawals`) |
| **Admin Withdrawal Governance** | [`app/admin/withdrawals.py`](file:///d:/subzone_market/app/admin/withdrawals.py) | L200–620 (`/api/v1/admin/withdrawals/*`) |
| **Customer Luck APIs** | [`app/customer_api.py`](file:///d:/subzone_market/app/customer_api.py) | L1380–1570 (`/luck-events/*`) |
| **Customer Ticket APIs** | [`app/customer_api.py`](file:///d:/subzone_market/app/customer_api.py) | L1577–1630 (`/me/tickets`, `/me/tickets/history`) |
| **Customer Wallet History API** | [`app/customer_api.py`](file:///d:/subzone_market/app/customer_api.py) | L1635–1755 (`/me/wallet`, `/me/wallet/history`) |
| **Withdrawal Outbox Helper** | [`app/services/withdrawal_notifications.py`](file:///d:/subzone_market/app/services/withdrawal_notifications.py) | L64–195 (`enqueue_withdrawal_notification`) |
| **Background Periodic Jobs** | [`app/jobs.py`](file:///d:/subzone_market/app/jobs.py) | L23–223 (`run_periodic_jobs`) |
| **Telegram Commands** | [`app/telegram.py`](file:///d:/subzone_market/app/telegram.py) | L69–100, L470–550 (`PUBLIC_BOT_COMMANDS`, command routing) |
| **Customer Account Page** | [`admin-dashboard/src/app/market/account/page.tsx`](file:///d:/subzone_market/admin-dashboard/src/app/market/account/page.tsx) | L54–1085 (Wallet tab L820–910, Boxes L538–760) |
| **Market API Client SDK** | [`admin-dashboard/src/lib/api/market.ts`](file:///d:/subzone_market/admin-dashboard/src/lib/api/market.ts) | L1–207 |
| **Market Checkout Modal** | [`admin-dashboard/src/components/market/CheckoutModal.tsx`](file:///d:/subzone_market/admin-dashboard/src/components/market/CheckoutModal.tsx) | L33–323 (Subzone Wallet 1-click checkout) |
| **Market Bottom Nav** | [`admin-dashboard/src/app/market/layout.tsx`](file:///d:/subzone_market/admin-dashboard/src/app/market/layout.tsx) | L10–73 (`MarketBottomNav`) |
| **Phase 7B Concurrency Suite** | [`tests/test_phase7b_withdrawal_postgres_concurrency.py`](file:///d:/subzone_market/tests/test_phase7b_withdrawal_postgres_concurrency.py) | 26/26 tests PASSING |
| **Phase 7B Negative Recon Suite** | [`tests/test_phase7b_reconciliation_negative_cases.py`](file:///d:/subzone_market/tests/test_phase7b_reconciliation_negative_cases.py) | 10/10 tests PASSING |
| **Phase 1–7A Regression Baseline** | 12 test files across `tests/` | 94/94 tests PASSING |

---

## FINAL DISCOVERY RESULT

**Phase 7B Status:** COMPLETE — PRODUCTION APPROVED

**Recommended Phase 8:** Phase 8: Customer Economy Experience & Telegram Mini App Integration

**Primary Reason:** The backend financial and gaming engine (Phases 1–7B) is complete and verified by 130 passing tests (26 concurrency, 10 negative reconciliation, 94 regression), but the customer journey dead-ends because the Telegram Mini App lacks UI for withdrawals, Luck Events, and ticket balances, and withdrawal outbox notifications lack a delivery worker.

**Financial Core Impact:** NONE

**Implementation Readiness:** READY

**Prerequisites:** NONE

**Scope Confidence:** HIGH

**Production Code Modified During Discovery:** NO

---

**PHASE 8 ARCHITECTURE DISCOVERY COMPLETE — READY FOR IMPLEMENTATION PLAN**
