# Local Workstation Development Setup

This guide walks a developer through configuring a complete, functional local development environment for Subzone Market.

---

## 1. Prerequisites

Ensure your development workstation meets the following requirements:
- **Python:** Version 3.12 or higher (`python --version`)
- **Node.js:** Version 18.x or 20.x LTS (`node --version`)
- **Git:** Modern Git client
- **SQLite3:** Standard SQLite client (bundled with Python)

---

## 2. Step-by-Step Setup Guide

### Step 1: Clone Repository & Create Virtual Environment
```bash
git clone https://github.com/your-org/subzone_market.git
cd subzone_market

# Create Python virtual environment
python -m venv .venv

# Activate on Windows PowerShell:
.venv\Scripts\Activate.ps1
# Activate on Linux / macOS:
source .venv/bin/activate
```

### Step 2: Install Python Dependencies
```bash
pip install --upgrade pip
pip install -r requirements.txt
pip install -r requirements-dev.txt
```

### Step 3: Configure Environment Variables
Copy the template configuration file:
```bash
cp .env.example .env
```
Edit `.env` and configure local development variables:
```ini
APP_ENV=development
DATABASE_URL=sqlite:///./subzone.db
AUTO_CREATE_TABLES=false
LOG_LEVEL=INFO

# Test Bot Credentials
TELEGRAM_BOT_TOKEN=your_test_bot_token_from_botfather
TELEGRAM_MODE=polling

# Admin Credentials
ADMIN_BOOTSTRAP_USERNAME=admin
ADMIN_BOOTSTRAP_PASSWORD=adminpassword123
ADMIN_BOOTSTRAP_ROLE=superadmin
ADMIN_TELEGRAM_IDS=[123456789]

# CORS for local Next.js frontend
CORS_ALLOWED_ORIGINS=http://localhost:3000,http://127.0.0.1:3000
```

### Step 4: Run Database Migrations
Always run the Alembic version column bootstrap script prior to running migrations:
```bash
# 1. Widen version column to prevent VARCHAR(32) truncation
python scripts/widen_alembic_version.py

# 2. Apply all migrations to head
alembic upgrade head
```

### Step 5: Start the Backend Server
```bash
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```
The FastAPI backend is now running at `http://127.0.0.1:8000`. OpenAPI documentation is available at `http://127.0.0.1:8000/docs`.

### Step 6: Start the Next.js Admin Dashboard
In a separate terminal:
```bash
cd admin-dashboard
npm install
npm run dev
```
The Admin Dashboard is accessible at `http://localhost:3000`.

---

## 3. Running Optional Subsystems

### Running the Customer Support Bot
In development, if you are testing support ticket relaying:
```bash
# Ensure SUPPORT_BOT_TOKEN and SUPPORT_CHAT_ID are configured in .env
python -m app.support_entrypoint
```

---

## 4. Running the Test Suite

Execute the full automated test suite using `pytest`:
```bash
# Run catalog and security unit tests
pytest tests/test_catalog_and_security.py -v

# Run entire test suite
pytest
```
