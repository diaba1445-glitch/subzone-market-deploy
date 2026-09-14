# System Architecture & Topology

## 1. Process & Runtime Topology

The Subzone platform runs as two primary containerized services backed by a shared relational database:

```mermaid
flowchart TD
    subgraph Client Tier
        TGUser[Telegram Customer]
        TGAdmin[Telegram Administrator]
        WebCustomer[Mini App Customer]
        WebAdmin[Web Dashboard Administrator]
    end

    subgraph Service Tier
        subgraph Subzone Main Service [subzone: Container]
            FastAPI[FastAPI Application Server :8000]
            StoreWorker[Store Bot Polling Worker]
            PeriodicJobs[Periodic Background Tasks Loop]
        end

        subgraph Support Bot Service [subzone-support: Container]
            SupportWorker[Support Bot Polling Worker]
        end
    end

    subgraph Storage Tier
        RDB[(PostgreSQL / SQLite Database)]
    end

    subgraph External Provider Tier
        Sha7nawy[Sha7nawy Payment Gateway]
        InsightX[InsightX Supplier API]
        Reseller[Reseller Supplier API]
        TGApi[Telegram Bot API]
    end

    %% Client Interactions
    TGUser <-->|Bot Commands & Callbacks| TGApi
    TGAdmin <-->|Admin Commands / TG Login Ticket| TGApi
    TGApi <-->|getUpdates / sendMessage| StoreWorker
    TGApi <-->|Support Relay| SupportWorker

    WebCustomer <-->|HTTPS /api/v1/market/*| FastAPI
    WebAdmin <-->|HTTPS /api/v1/admin/*| FastAPI

    %% Internal Communication
    FastAPI <-->|SQLAlchemy ORM| RDB
    StoreWorker <-->|Internal Service Calls| FastAPI
    PeriodicJobs <-->|Read / Write State| RDB
    SupportWorker <-->|Relay Mapping| RDB

    %% External Service Calls
    FastAPI -->|Create / Verify Payment| Sha7nawy
    PeriodicJobs -->|Poll Status| Sha7nawy
    PeriodicJobs -->|Sync Catalog & Fulfill| InsightX
    PeriodicJobs -->|Sync Catalog & Fulfill| Reseller
    Sha7nawy -.->|Payment Webhook POST| FastAPI
```

---

## 2. Lifespan & Concurrency Model

### 2.1 FastAPI Startup & Lifespan (`app/main.py:38-80`)

The application uses an asynchronous lifespan context manager to coordinate resources:

1. **Structured Logging**: `configure_logging()` sets JSON formatting or development formatting based on `LOG_LEVEL`.
2. **Schema Safety**: If `AUTO_CREATE_TABLES=True` (development only), `Base.metadata.create_all()` is executed. In production, Alembic handles migrations before the container starts.
3. **Admin Bootstrapping**: If `ADMIN_BOOTSTRAP_USERNAME` and `ADMIN_BOOTSTRAP_PASSWORD` are configured, `bootstrap_admin_user()` idempotently ensures a superadmin account exists in `admin_users`.
4. **Telegram Command Registration**: `configure_bot_commands()` synchronizes the bot command list (`/start`, `/store`, `/orders`, `/payments`, `/offers`, `/account`, `/support`) with Telegram servers via `setMyCommands`.
5. **Background Workers**:
   - `TelegramPollingWorker` task (if `TELEGRAM_BOT_TOKEN` is set and `TELEGRAM_MODE=polling`).
   - `run_periodic_jobs()` task running the continuous background loop.
6. **Graceful Shutdown**: On `SIGINT`/`SIGTERM`, the `stop_event` is set, polling workers stop awaiting updates, and all running asyncio tasks are canceled and gathered.

### 2.2 Process Separation (Store Bot vs Support Bot)

> [!CRITICAL]
> **Update Conflict Isolation**: Telegram allows only one polling worker per bot token. Running multiple polling workers against the same token causes `409 Conflict: terminated by other getUpdates request`.
> 
> For this reason:
> - **Store Bot** runs inside the main `subzone` FastAPI process.
> - **Support Bot** runs as an isolated independent container (`subzone-support`) via `python -m app.support_entrypoint`.
> - The two bots communicate asynchronously through shared database tables (`support_conversations`, `support_messages`).

---

## 3. Layered Component Boundaries

```text
+-------------------------------------------------------------------------+
|                               API LAYER                                 |
|  - Request parsing & Pydantic validation (app/schemas.py)               |
|  - Rate limiting middleware (app/main.py, app/security.py)              |
|  - Route controllers: Customer (customer_api.py), Admin (admin/*.py)    |
+------------------------------------+------------------------------------+
                                     |
+------------------------------------v------------------------------------+
|                             SERVICE LAYER                               |
|  - Catalog & Approval Service (app/services/catalog.py)                 |
|  - Pricing Engine & Profit Guard (app/pricing.py)                       |
|  - Order Lifecycle Engine (app/services/orders.py)                      |
|  - Payment Service & Webhook Processor (app/services/payments.py)       |
|  - Fulfillment Service (app/services/fulfillment.py)                    |
|  - Campaign & Raffle Engine (app/services/campaign_service.py)          |
|  - Giveaway Service (app/services/giveaway_service.py)                  |
|  - Referral & Lucky Box Service (app/services/referral_service.py)      |
+------------------------------------+------------------------------------+
                                     |
+------------------------------------v------------------------------------+
|                           PERSISTENCE LAYER                             |
|  - SQLAlchemy 2.0 ORM Models (app/models.py)                            |
|  - Unit-of-Work sessions (app/db.py: SessionLocal)                      |
|  - State Machine validation guards (app/state_machine.py)               |
+------------------------------------+------------------------------------+
                                     |
+------------------------------------v------------------------------------+
|                         INTEGRATION ADAPTERS                            |
|  - Provider Registry (app/providers/registry.py)                       |
|  - Sha7nawy Gateway Adapter (app/providers/payment_gateway.py)          |
|  - InsightX Adapter (app/providers/insightx.py)                         |
|  - Reseller Adapter (app/providers/reseller.py)                         |
|  - Telegram Bot API Adapter (app/telegram.py)                           |
+-------------------------------------------------------------------------+
```

---

## 4. Architectural Boundaries & Cross-Cutting Concerns

### 4.1 Database Transactions & Sessions
- Web requests obtain a database session via the FastAPI dependency `get_db()`.
- Background tasks in `app/jobs.py` instantiate explicit short-lived sessions (`SessionLocal()`) per iteration and entity to avoid long-lived transaction locks.
- SQLite connections use `check_same_thread=False` and `StaticPool` during unit tests. Production PostgreSQL uses connection pooling with `pool_pre_ping=True`.

### 4.2 Error Handling & Resilience
- **Fail-Closed Pricing**: If supplier cost exchange rates or estimated gateway fees are missing or zero (`gateway_fee_fail_closed=True`), products are marked unavailable for purchase.
- **Circuit-Safe Polling**: Payment and fulfillment polling loops wrap each individual record in isolated try-except blocks, ensuring a single poisoned order ID does not interrupt the processing queue.
- **Provider Status Normalization**: Provider-specific response statuses are normalized into canonical internal enums (`app/state_machine.py`) before touching database records.
