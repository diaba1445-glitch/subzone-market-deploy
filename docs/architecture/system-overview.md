# Subzone Store Bot — System Overview

## 1. Executive Summary

**Subzone Store Bot** is a production-grade, backend-authoritative commerce and promotional platform built to sell and fulfill digital products (activation codes, CDK keys, and team invites) through Telegram interfaces and modern web applications.

The platform is designed around strict financial correctness, asynchronous order fulfillment, decoupled resource-to-catalog approval workflows, and cryptographic transparency for promotions and giveaways.

```text
+-----------------------------------------------------------------------------------+
|                                  Client Layer                                     |
|  +-------------------------------------+   +------------------------------------+ |
|  |     Telegram Messenger Bot          |   |      Telegram Mini App / Web       | |
|  |  (Store Bot + Support Relay Bot)   |   |        (Next.js 16 + React 19)     | |
|  +-------------------------------------+   +------------------------------------+ |
+------------------------------------------+----------------------------------------+
                                           |
                                           v
+-----------------------------------------------------------------------------------+
|                              Authoritative Backend                                |
|  +-----------------------------------------------------------------------------+  |
|  |                           FastAPI (Python 3.12)                             |  |
|  |   - Auth & Session Management         - Order Lifecycle & State Machine     |  |
|  |   - Pricing Engine & Profit Guard     - Decoupled Resource Approval Engine  |  |
|  |   - Promotional & Raffle Engine       - Purchase & Support Notifications    |  |
|  +-----------------------------------------------------------------------------+  |
|  +-----------------------------------------------------------------------------+  |
|  |                         Periodic Background Jobs                            |  |
|  |   - Multi-Provider Catalog Sync       - Payment Confirmation Polling        |  |
|  |   - Supplier Fulfillment Poller       - Giveaway & Campaign Sync Jobs       |  |
|  +-----------------------------------------------------------------------------+  |
+------------------------------------------+----------------------------------------+
                                           |
                    +----------------------+----------------------+
                    |                                             |
                    v                                             v
+---------------------------------------+     +-------------------------------------+
|           Persistence Layer           |     |        External Integrations        |
|  +---------------------------------+  |     |  +-------------------------------+  |
|  |   Relational DB (SQLAlchemy 2)  |  |     |  | Sha7nawy Mobile Wallet Gate   |  |
|  |   - SQLite (Local Dev)          |  |     |  +-------------------------------+  |
|  |   - PostgreSQL (Production)     |  |     |  | InsightX Supplier (API v1)    |  |
|  |   - 30 Alembic Migrations       |  |     |  +-------------------------------+  |
|  +---------------------------------+  |     |  | Reseller Supplier (Provider B)|  |
+---------------------------------------+     +-------------------------------------+
```

---

## 2. Core Value Propositions & Invariants

1. **Server-Computed Financials**:
   - The frontend and Telegram clients never compute final totals, discounts, markups, or gateway fees.
   - Every order captures an **immutable financial snapshot** (`Order.customer_price_egp`, `Order.supplier_cost_egp`, `Order.gateway_fee_egp`, `Order.profit_egp`) at the moment of creation. Subsequent price changes never alter historical records.
2. **Catalog & Supplier Decoupling**:
   - Supplier feeds are ingested into `ResourceProduct` staging tables and never published directly to customers.
   - Price updates, new products, and removals require explicit administrative approval via `CatalogChange` records.
3. **Multi-Provider Routing**:
   - The system is multi-supplier ready. Products link to specific supplier providers (`insightx`, `reseller`) via `Provider.id`. Order fulfillment dynamically resolves the correct supplier client from `app/providers/registry.py`.
4. **Deterministic Checkout Sessions**:
   - Rapid multi-clicks on "Buy" do not create duplicate unpaid orders. A single active `CheckoutSession` lock regulates the checkout flow.
5. **Double-Submit CSRF & Session Isolation**:
   - Web administration uses secure `HttpOnly` session cookies paired with `X-CSRF-Token` headers. Telegram-initiated admin logins use single-use, 90-second cryptographic tickets.
6. **Delivery Secrecy**:
   - Activation codes and invite credentials are delivered in encrypted/isolated channels and displayed only in the customer's authenticated Telegram chat or Mini App session. Delivery credentials are never logged to console or disk.

---

## 3. High-Level Technology Stack

| Tier | Technology | Purpose | Notes / Version |
| :--- | :--- | :--- | :--- |
| **Backend Framework** | FastAPI | Core HTTP REST API & Webhook Handler | `>= 0.141, < 1.0` |
| **Language Runtime** | Python | Core Backend & Workers | `>= 3.12` |
| **ORM & Database** | SQLAlchemy 2.0 / Alembic | Relational schema, migrations, transactions | 30 migrations applied |
| **Database Engines** | SQLite / PostgreSQL | Local dev / Production database | `sqlite:///./subzone.db` or PostgreSQL |
| **Frontend Framework**| Next.js 16 (App Router) | Admin Dashboard & Customer Mini App | `next: 16.3.4`, `react: 19.2.8` |
| **Styling & State** | Tailwind CSS v4, TanStack Query | Web UI styling and client-side data cache | `@tanstack/react-query: ^5.102` |
| **Telegram Bot API** | Custom HTTP Client (HTTPX) | Long-polling store & support bots | `httpx: >= 0.28, < 1.0` |
| **Crypto & Auth** | `bcrypt`, `secrets`, `hashlib` | Password hashing, CSRF tokens, ticket hashes | Standard library & `bcrypt >= 4.0` |
| **Spreadsheet Engine**| `openpyxl` | Formatted Excel sales & financial reporting | `>= 3.1.5` |
| **Process Model** | Docker / Uvicorn | Containerized web process + support daemon | Multi-service Compose |

---

## 4. Key Subsystems Matrix

| Subsystem | Primary Code Location | Key Entity / Service | Responsibility |
| :--- | :--- | :--- | :--- |
| **Telegram Store** | `app/telegram.py` | `TelegramBot`, `TelegramPollingWorker` | Commands (`/start`, `/store`, etc.), catalog navigation, inline menus |
| **Support Relay** | `app/support_bot.py` | `SupportPollingWorker`, `SupportRelay` | 2-way relay between customer private chats and support supergroup topic |
| **Web Admin** | `admin-dashboard/` | Next.js App Router | Visual management for products, orders, pricing, campaigns, and metrics |
| **Customer Mini App**| `app/customer_api.py`, `admin-dashboard/src/app/market` | `customer_market_router` | Web-based Telegram Mini App store with wallet checkout and lucky boxes |
| **Catalog Engine** | `app/services/catalog.py` | `CatalogService`, `Product`, `ResourceProduct` | Decoupled resource ingestion, pricing resolution, store visibility |
| **Approval Workflow**| `app/services/catalog_approval_service.py` | `CatalogChange`, `CatalogApprovalService` | Human review gate for supplier product updates and price changes |
| **Pricing Engine** | `app/pricing.py` | `calculate_price()`, `PricingSettings` | Margin enforcement, estimated fee calculation, minimum profit guard |
| **Payments** | `app/services/payments.py` | `PaymentService`, `Sha7nawyPaymentProvider` | Wallet payment initiation, status polling, webhook processing, idempotency |
| **Fulfillment** | `app/services/fulfillment.py` | `FulfillmentService`, `SupplierOrder` | Multi-provider synchronous code delivery, team invite input routing |
| **Campaigns & Raffles**| `app/services/campaign_service.py` | `Campaign`, `CampaignDraw`, `CampaignWinner` | CSPRNG-SHA256 commit-reveal raffle engine with ticket audit ledgers |
| **Giveaways** | `app/services/giveaway_service.py` | `Giveaway`, `GiveawayTicket` | Cryptographically pre-selected winning tickets with instant-win picks |
| **Referrals** | `app/services/referral_service.py` | `Referral`, `ReferralChance` | Tier-1 join lucky boxes, Tier-2 purchase rewards, anti-fraud checks |
| **Background Jobs** | `app/jobs.py` | `run_periodic_jobs()` | Catalog sync, fulfillment retry, payment confirmation, notification queue |
