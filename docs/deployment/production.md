# Production Deployment Architecture & Guidelines

This document provides technical instructions, infrastructure specifications, and deployment runbooks for running Subzone Market in a high-availability production environment.

---

## 1. Production Topology & Process Separation

In production, Subzone separates web serving and background polling into isolated runtime processes to ensure reliability and prevent Telegram update conflicts:

```mermaid
flowchart TB
    Ingress[Cloudflare / Nginx Reverse Proxy (HTTPS)]
    
    subgraph Web Container: subzone
        Uvicorn[Uvicorn ASGI Server - Port 8000]
        FastAPI[FastAPI Application]
        StoreBotWorker[Store Bot Long-Polling Task]
        BackgroundLoops[Sync & Fulfillment Workers]
    end

    subgraph Support Container: subzone-support
        SupportDaemon[app.support_entrypoint]
        SupportBotWorker[Support Bot Long-Polling Task]
    end

    subgraph Frontend: admin-dashboard
        NextJS[Next.js Server - Port 3000]
    end

    DB[(Managed PostgreSQL Database)]

    Ingress -->|/api/*| Uvicorn
    Ingress -->|/* (Admin UI)| NextJS
    Uvicorn --> FastAPI
    FastAPI --> DB
    SupportDaemon --> DB
```

### Process Isolation Invariants:
1. **Never Run Duplicate Polling Workers:** The Support Bot token (`SUPPORT_BOT_TOKEN`) must **only** be configured in the `subzone-support` container. Running two polling loops on the same token causes Telegram HTTP 409 Conflict loops.
2. **Database Migrations on Startup:** The web container executes `python scripts/widen_alembic_version.py && alembic upgrade head` prior to launching `uvicorn`. The support daemon container waits (`depends_on: subzone`) until migrations complete.

---

## 2. Production Environment Requirements

| Parameter | Recommended Specification |
| :--- | :--- |
| **Operating System** | Linux (Ubuntu 22.04 LTS / Debian 12 Bookworm) |
| **Container Engine** | Docker Engine 24.0+ & Docker Compose v2 |
| **Compute (Backend)** | 1 vCPU, 1 GB RAM (scales to 2 vCPU, 2 GB under high campaign traffic) |
| **Compute (Support)** | 0.5 vCPU, 512 MB RAM |
| **Compute (Frontend)**| 1 vCPU, 1 GB RAM |
| **Database** | PostgreSQL 15+ (Managed Railway/RDS/Supabase) or persistent NVMe SSD for SQLite |
| **TLS / SSL** | Cloudflare Edge TLS / Let's Encrypt automated certificates |

---

## 3. Production Environment Variables Checklist

Ensure these variables are configured in the production secrets manager:

```ini
APP_ENV=production
DATABASE_URL=postgresql://subzone_prod:STRONG_PASSWORD@db.subzone.cloud:5432/subzone_market
AUTO_CREATE_TABLES=false
LOG_LEVEL=INFO

# Telegram Bot Credentials
TELEGRAM_BOT_TOKEN=production_store_bot_token
SUPPORT_BOT_TOKEN=production_support_bot_token
SUPPORT_CHAT_ID=-1001234567890
SUPPORT_ADMIN_IDS=[12345678, 87654321]
ADMIN_TELEGRAM_IDS=[12345678]

# Web Admin Security
ADMIN_SESSION_COOKIE_NAME=subzone_admin_session
ADMIN_SESSION_MAX_AGE_SECONDS=604800
ADMIN_COOKIE_SECURE=true
ADMIN_COOKIE_SAMESITE=lax
CORS_ALLOWED_ORIGINS=https://admin.subzone.cloud
ADMIN_DASHBOARD_URL=https://admin.subzone.cloud
TELEGRAM_MINIAPP_URL=https://admin.subzone.cloud/market
TELEGRAM_MINIAPP_JWT_SECRET=HIGH_ENTROPY_64_CHAR_SECRET

# Financial & Payment Settings
PAYMENT_GATEWAY_BASE_URL=https://gate.sha7nawy.com
PAYMENT_GATEWAY_PUBLIC_KEY=live_public_key
PAYMENT_GATEWAY_SECRET_KEY=live_secret_key
PAYMENT_GATEWAY_WEBHOOK_SECRET=live_webhook_secret
PAYMENT_GATEWAY_WEBHOOK_VERIFY_STATUS=true
PAYMENT_GATEWAY_FEE_PERCENT=2.5
GATEWAY_FEE_FAIL_CLOSED=true

# Supplier Configurations
INSIGHTX_API_BASE_URL=https://insightxstore-bot-production.up.railway.app
INSIGHTX_API_KEY=live_insightx_key
INSIGHTX_USDT_TO_CUSTOMER_RATE=50.0
PREFLIGHT_SUPPLIER_BALANCE_CHECK=true
PREFLIGHT_SUPPLIER_BALANCE_FAIL_CLOSED=true
```

---

## 4. Post-Deployment Verification Runbook

Immediately after deploying a new release:
1. **Verify Health Route:**
   ```bash
   curl -i https://api.subzone.cloud/api/v1/health
   # Expected: HTTP 200 OK {"status": "ok", ...}
   ```
2. **Verify Alembic Revision:**
   Query database to ensure `alembic_version` matches the latest migration script (e.g. `0030_campaigns_and_raffles`).
3. **Verify Telegram Store Bot:**
   Send `/start` to `@SubzoneBot`. Verify menu buttons render and custom emoji headers load correctly.
4. **Verify Web Admin Login:**
   Navigate to `https://admin.subzone.cloud/login`, log in with superadmin credentials, and verify the KPI dashboard renders sales graphs.
