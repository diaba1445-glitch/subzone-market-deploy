# HTTP API Architecture Overview

## 1. FastAPI Route Organization

The Subzone HTTP API is organized into modular router partitions:

```text
FastAPI Root (app/main.py)
  ├── Public & Core Routes (app/api.py)
  │     ├── GET /health
  │     ├── GET /api/catalog
  │     └── POST /webhooks/payment
  │
  ├── Customer Market API (app/customer_api.py)
  │     └── /api/v1/market/*
  │
  └── Administrative API (app/admin_auth_api.py & app/admin/*.py)
        └── /api/v1/admin/*
              ├── /auth/*
              ├── /products/*
              ├── /categories/*
              ├── /pricing/*
              ├── /orders/*
              ├── /customers/*
              ├── /promotions/*
              ├── /promocodes/*
              ├── /giveaways/*
              ├── /campaigns/*
              ├── /referrals/*
              ├── /catalog-approvals/*
              ├── /providers/*
              ├── /broadcast/*
              └── /analytics/*
```

---

## 2. Middleware & Protection Pipeline

1. **CORS Middleware**: Configured with origins from `CORS_ALLOWED_ORIGINS` (`http://localhost:3000`, production dashboard domain), allowing credentials, methods, and standard headers.
2. **Tiered Rate Limiting Middleware (`app/main.py:120-150`)**:
   - `OPTIONS` preflight requests are automatically exempted.
   - Brute-force protection on `/auth/login`, `/auth/telegram/exchange`, `/market/auth/telegram`: 5 requests per 60s.
   - Admin API protection on `/api/v1/admin/*`: 120 requests per 60s.
   - Payment webhooks are exempted from rate limiting to prevent dropping payment confirmations.
   - General public endpoints: 20 requests per 60s.
