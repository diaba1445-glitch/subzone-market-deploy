# Staging Environment Guidelines & Testing Procedures

This document outlines the architecture, configuration requirements, and pre-release validation procedures for the Subzone Market staging environment.

---

## 1. Staging Environment Architecture

The staging environment mirrors production topology to validate integration contracts, schema migrations, and bot behavior without risking live transactions or customer downtime:

- **Database:** Dedicated PostgreSQL instance (or isolated staging SQLite volume). Never share database instances with production.
- **Dedicated Bot Tokens:** Must use separate Telegram bots registered with `@BotFather` (e.g. `@SubzoneStagingBot` and `@SubzoneStagingSupportBot`).
  > [!CAUTION]
  > Never configure production bot tokens in a staging environment. Telegram strictly enforces single-connection polling; running a staging instance on a production token causes immediate HTTP 409 Conflict errors and halts production customer updates.
- **Payment Gateway:** Configured with Sha7nawy sandbox/test credentials or test merchant wallets.
- **Supplier APIs:** Configured with sandbox accounts or live test accounts with limited balances.

---

## 2. Configuration Settings for Staging

```ini
APP_ENV=staging
LOG_LEVEL=DEBUG
DATABASE_URL=postgresql://staging_user:staging_pass@staging-db:5432/subzone_staging

# Staging Specific Bot Tokens
TELEGRAM_BOT_TOKEN=staging_bot_token_from_botfather
SUPPORT_BOT_TOKEN=staging_support_bot_token_from_botfather

# Secure Cookies if HTTPS is enabled
ADMIN_COOKIE_SECURE=true
ADMIN_COOKIE_SAMESITE=lax
CORS_ALLOWED_ORIGINS=https://staging-admin.subzone.cloud

# Fail-Closed Pricing Settings
GATEWAY_FEE_FAIL_CLOSED=true
PAYMENT_GATEWAY_FEE_PERCENT=2.5
INSIGHTX_USDT_TO_CUSTOMER_RATE=50.0
```

---

## 3. Pre-Release Staging Validation Checklist

Before approving any deployment to production, the release candidate must pass this validation runbook:

1. **Alembic Migration Verification:**
   - Execute `python scripts/widen_alembic_version.py`
   - Execute `alembic upgrade head`
   - Confirm schema migration applied cleanly without table locks or column truncation.
2. **Health Check Validation:**
   - Query `GET /api/v1/health` and verify HTTP 200 with all subsystems healthy.
3. **Dual-Bot Polling Verification:**
   - Start Store Bot and send `/start`; verify catalog menu renders.
   - Start Support Bot; send a message as a test user and verify ticket relay to the staging support group.
4. **End-to-End Checkout Test:**
   - Place a test order for a CDK product.
   - Trigger the payment webhook simulation script:
     ```bash
     python scripts/test_cancelled_order_late_webhook.py
     ```
   - Verify order transitions from `PENDING` -> `PAID` -> `FULFILLED`.
   - Confirm customer receives fulfillment message with CDK code.
5. **Admin Dashboard Login:**
   - Log in to staging dashboard via username/password.
   - Test in-chat `/admin` one-time login ticket exchange.
   - Confirm Double-Submit CSRF token verification functions on product edit.
