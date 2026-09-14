# System Components Catalog

## 1. Backend Components (FastAPI)

### 1.1 FastAPI Application Server (`app/main.py`)
- **Role**: Central HTTP server and routing hub.
- **Port**: `8000` (configurable via Uvicorn).
- **Core Endpoints**:
  - `GET /health`: Comprehensive health check (Database, Schema, Telegram, Payment, Supplier status).
  - `GET /api/catalog`: Legacy public catalog endpoint.
  - `POST /webhooks/payment` (alias `/api/webhooks/payment`): Gateway callback webhook.
  - `/api/v1/market/*`: Customer Mini App API routes (`app/customer_api.py`).
  - `/api/v1/admin/*`: Authenticated web administration API (`app/admin_auth_api.py` and `app/admin/*.py`).
- **Middleware**:
  - `CORSMiddleware`: Whitelists frontend origins from `CORS_ALLOWED_ORIGINS`.
  - `request_rate_limit`: Tiered IP-based rate limiting (brute-force login, admin API, public).

### 1.2 Telegram Polling Worker (`app/telegram.py:TelegramPollingWorker`)
- **Role**: Long-polling consumer for Telegram Store Bot updates.
- **Loop Strategy**: Uses `getUpdates` with `poll_timeout` (default 25s).
- **Dispatch**:
  - Updates containing `message.text` starting with `/` route to `_handle_command()`.
  - Plain text messages route to `_handle_text()` (handles active conversation states like price input, broadcast drafting, and buyer details).
  - Updates containing `callback_query` route to `_handle_callback()`.

### 1.3 Support Bot Polling Worker (`app/support_bot.py`)
- **Role**: Dedicated bidirectional relay between customers and support agents.
- **Process Entrypoint**: `app/support_entrypoint.py`.
- **Relay Mechanism**:
  - Customer messages in private bot chats are copied into the operator Telegram supergroup (`SUPPORT_CHAT_ID`) under forum topics (`support_topic_id`).
  - Admin replies in the supergroup are delivered back to the customer's private chat.

### 1.4 Periodic Background Worker (`app/jobs.py`)
- **Role**: Cooperative multitasking background scheduler running inside FastAPI's event loop.
- **Frequency**: Loops every `fulfillment_poll_seconds` (default 60s).
- **Tasks**:
  1. Multi-provider catalog synchronization (`catalog_sync_seconds`, default 900s).
  2. Order fulfillment polling (checks orders in `FULFILLMENT_PENDING` and `FULFILLMENT_PROCESSING`).
  3. Payment confirmation polling (checks pending payments against gateway API).
  4. Giveaway lifecycle synchronization (transitions `SCHEDULED` -> `ACTIVE` -> `ENDED`).
  5. Campaign lifecycle synchronization & automatic raffle draws.
  6. Campaign winner notification dispatch.
  7. Purchase notification dispatch to operator Telegram channels.

---

## 2. Frontend Components (Next.js 16)

### 2.1 Web Admin Dashboard (`admin-dashboard/src/app/(dashboard)/*`)
- **Role**: Operational command center for store operators and administrators.
- **Authentication**: Session cookie (`subzone_admin_session`) + Double-Submit CSRF cookie (`subzone_csrf_token`).
- **Key Modules**:
  - `/dashboard`: Financial overview, 30-day sales chart, top fulfilled products.
  - `/products`: Catalog table, product creation, metadata editing, soft archiving.
  - `/categories`: Category table, slug validation, protected deletion with conflict explainers.
  - `/pricing`: Global pricing parameters (`min_profit`, `markup`, `gateway_fee`) and product price override tool.
  - `/orders`: Order directory, 12-state transition dialog with mandatory reason audit logs.
  - `/customers`: Read-only customer directory, lifetime metrics, linked order history.
  - `/promotions`: Storefront announcement banner editor with live Telegram bubble simulator.
  - `/giveaways`: Campaign creation, cryptographically pre-selected winners inspection, lifecycle controls.
  - `/campaigns`: Promotional campaigns with ticket qualification rules, live participation tables, and raffle simulation/drawing.
  - `/referrals`: Tier-1 and Tier-2 referral parameters, lucky box win rates, anti-fraud toggles.
  - `/approvals`: Review and approval queue for decoupled supplier catalog changes.
  - `/broadcast`: Product event broadcast presets (Price Drop, Back in Stock) and draft approval queue.
  - `/analytics`: Time-series sales graphs, product revenue distribution, customer velocity cohorts.

### 2.2 Telegram Mini App (`admin-dashboard/src/app/market/*`)
- **Role**: Mobile-optimized web catalog embedded directly within the Telegram messenger client.
- **Authentication**: Validates `window.Telegram.WebApp.initData` via HMAC-SHA256 and issues a customer JWT session token.
- **Features**:
  - Horizontal category selector and searchable product catalog.
  - Today's Pick / Featured product slider.
  - Real-time price breakdown and discount voucher application.
  - Integrated mobile wallet checkout form.
  - Live order tracking and instant digital code reveal.
  - Interactive Lucky Box opening for referral rewards.

---

## 3. Core Business Services

```text
app/services/
├── admin_audit.py              # Centralized audit logging for administrative mutations
├── admin_auth.py               # Admin sessions, bcrypt hashing, single-use TG login tickets
├── broadcast_draft_service.py  # Automation for marketing broadcasts upon catalog changes
├── campaign_service.py         # CSPRNG-SHA256 commit-reveal raffle engine & ticket ledger
├── capacity.py                 # Supplier capacity caching & stock availability guards
├── catalog.py                  # Catalog ingestion, pricing calculation, store visibility
├── catalog_approval_service.py # Decoupled catalog review, diff staging, approval workflow
├── customer_auth.py            # Telegram initData validation & customer JWT sessions
├── export_service.py           # Formatted multi-sheet Excel sales and ledger reporting
├── fulfillment.py              # Multi-provider fulfillment, CDK code delivery, team invite input routing
├── giveaway_notifications.py   # Winner announcement broadcasts & direct Telegram messaging
├── giveaway_service.py         # Instant-win box picks & pre-selected cryptographic tickets
├── input_collector.py          # Sequential customer input collector for team invites (email, etc.)
├── notifications.py            # Generic Telegram notification delivery service
├── orders.py                   # Order lifecycle, checkout session locks, financial snapshots
├── payments.py                 # Payment initiation, status polling, webhook verification
├── pricing_settings_service.py # Singleton pricing parameters management
├── promocode_service.py        # Coupon validation, discount deduction, usage tracking
├── promotions_service.py       # Storefront announcement banner text management
├── purchase_notifications.py   # Admin channel purchase notification dispatcher with thread support
├── referral_service.py         # Two-tier referral tree, conversion tracking, lucky boxes
└── support.py                  # Customer support conversation threading & message relay
```

---

## 4. Integration Provider Adapters (`app/providers/*`)

1. **`base.py`**: Declares abstract protocol interfaces (`PaymentProvider`, `SupplierProvider`) and standard domain exceptions (`InsufficientBalanceError`, `InvalidInputError`, `AuthenticationError`).
2. **`registry.py`**: Authoritative factory mapping `Provider` database records to active provider adapters.
3. **`payment_gateway.py` (`Sha7nawyPaymentProvider`)**: Implements Sha7nawy payment gateway communication (`create_payment`, `confirm_payment`, `get_payment_status`).
4. **`insightx.py` (`InsightXProvider`)**: Implements InsightX API v1 supplier communication (catalog fetch, balance lookup, synchronous Model A order creation).
5. **`reseller.py` (`ResellerAPIProvider`)**: Implements Reseller API (Provider B) communication (`/v1/products`, `/v1/orders`).
