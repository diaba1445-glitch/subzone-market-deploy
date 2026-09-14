# Developer Onboarding & Local Environment Setup

This document provides a comprehensive onboarding guide for new engineers and contributors joining the Subzone Market project.

---

## 1. System Architecture at a Glance

Subzone Market consists of three primary software tiers:
1. **FastAPI Backend (`app/`):** Python 3.12 asynchronous engine powering the REST API, OpenAPI docs, webhook handlers, long-polling Telegram Store Bot, and background worker queues.
2. **Next.js Admin Dashboard (`admin-dashboard/`):** Next.js 15 (React 19, TypeScript, Tailwind CSS) web interface for store managers and operators.
3. **Dedicated Support Bot Worker (`app/support_entrypoint.py`):** Independent polling daemon relaying customer support conversations into Telegram forum supergroups.

---

## 2. Directory Structure Map

```text
subzone_market/
├── app/                       # FastAPI backend & Telegram Bot engine
│   ├── admin/                 # Admin API domain route handlers
│   ├── providers/             # Wholesale supplier integration adapters
│   ├── services/              # Business logic & domain services
│   ├── config.py              # Pydantic Settings & environment parsing
│   ├── db.py                  # SQLAlchemy engine & session factory
│   ├── jobs.py                # Periodic background worker loops
│   ├── models.py              # 45 SQLAlchemy ORM entity models
│   ├── pricing.py             # Server-authoritative pricing calculators
│   ├── support_bot.py         # Customer support relay logic
│   └── telegram.py            # Primary Store Bot commands & UI menus
├── admin-dashboard/           # Next.js 15 Web Admin Dashboard
│   ├── src/app/               # App Router pages (/orders, /products, etc.)
│   └── src/components/        # Reusable React UI components
├── migrations/                # Alembic database migration scripts (0001-0030)
├── scripts/                   # Operational, diagnostic, and emoji scripts
├── tests/                     # Automated pytest test suite (69 files)
└── docs/                      # Comprehensive technical documentation system
```

---

## 3. Quickstart Installation Sequence

### 1. Clone the Codebase
```bash
git clone https://github.com/your-org/subzone_market.git
cd subzone_market
```

### 2. Setup Python Environment
```bash
python -m venv .venv
# On Windows:
.venv\Scripts\activate
# On Linux/macOS:
source .venv/bin/activate

pip install --upgrade pip
pip install -r requirements.txt
pip install -r requirements-dev.txt
```

### 3. Initialize Environment & Database
```bash
cp .env.example .env
# Widen alembic version column to prevent string truncation
python scripts/widen_alembic_version.py
# Apply all 30 database migrations
alembic upgrade head
```

### 4. Run Verification Tests
```bash
pytest tests/test_catalog_and_security.py -v
```

### 5. Launch Backend Server
```bash
uvicorn app.main:app --reload --port 8000
```
Visit `http://localhost:8000/docs` to inspect interactive Swagger API documentation.
