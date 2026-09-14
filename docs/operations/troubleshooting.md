# Troubleshooting Runbooks & Diagnostics Guide

This document provides step-by-step diagnostic runbooks for resolving the most frequent operational incidents in Subzone Market.

---

## 1. Telegram Polling Conflict (HTTP 409 Conflict)

### Symptom:
Log entries showing continuous Telegram API errors:
`telegram.error.Conflict: Conflict: terminated by other getUpdates request; make sure that only one bot instance is running`

### Root Cause:
Two separate processes or container replicas are polling the Telegram Bot API using the identical bot token simultaneously.

### Resolution Steps:
1. **Identify Duplicate Processes:**
   ```bash
   ps aux | grep "python"
   docker ps
   ```
2. **Check Container Configuration:**
   Verify `docker-compose.yml` or Railway environment. Ensure `SUPPORT_BOT_TOKEN` is **not** set inside the `subzone` web container. The support bot token must only exist in the `subzone-support` service container.
3. **Terminate Stray Workers:**
   ```bash
   # Kill local zombie worker
   pkill -f "uvicorn"
   pkill -f "app.support_entrypoint"
   # Restart Docker containers cleanly
   docker compose restart
   ```

---

## 2. Alembic Migration Fails with "Value Too Long for Type"

### Symptom:
```text
sqlalchemy.exc.DataError: (psycopg2.errors.StringDataRightTruncation) value too long for type character varying(32)
DETAIL: Value '0030_campaigns_and_raffles' is 27 characters...
```

### Root Cause:
Default Alembic installations create `alembic_version.version_num` with a length of `VARCHAR(32)`. Descriptive migration names in Subzone exceed this boundary.

### Resolution Steps:
Execute the automated database column widening script:
```bash
python scripts/widen_alembic_version.py
alembic upgrade head
```

---

## 3. Products Marked "Unavailable" / Checkout Blocked

### Symptom:
In the Telegram bot or Mini App, products display as "Unavailable" or return an error during checkout: "Product temporarily unavailable due to operational configuration."

### Root Cause Checklist:
1. **Fail-Closed Gateway Fee:** If `GATEWAY_FEE_FAIL_CLOSED=true` and `PAYMENT_GATEWAY_FEE_PERCENT` is `0.0`, products are blocked.
   * *Fix:* Set `PAYMENT_GATEWAY_FEE_PERCENT=2.5` (or appropriate fee) in `.env` or via Admin Dashboard `/settings`.
2. **Exchange Rate Undefined:** If `INSIGHTX_USDT_TO_CUSTOMER_RATE=0.0` or `RESELLER_API_UNIT_PRICE_EGP_RATE=0.0`, products cannot be priced in EGP.
   * *Fix:* Configure valid exchange rates in `.env`.
3. **Wholesale Supplier Balance Exhausted:** If `PREFLIGHT_SUPPLIER_BALANCE_CHECK=true` and the supplier wallet balance is lower than the wholesale item cost, the system fails closed.
   * *Fix:* Top up the wholesale supplier account.
4. **Sync Locked or Store Visibility:**
   * *Fix:* Check `Product.store_visible` in the Admin Dashboard.

---

## 4. Order Moved to `FULFILLMENT_REVIEW`

### Symptom:
Customer payment succeeded, but order status transitions to `FULFILLMENT_REVIEW` instead of `FULFULLED`.

### Root Cause:
The wholesale supplier API returned an error (e.g. temporary out-of-stock, rate limit, or invalid account ID).

### Resolution Steps:
1. Open the **Next.js Admin Dashboard** at `/orders`.
2. Locate the flagged order in `FULFILLMENT_REVIEW`.
3. Review the `supplier_error` JSON snapshot stored on the order record.
4. **Action Options:**
   - **Option A (Manual Fulfillment):** Manually paste a valid CDK serial key into the order detail dialog and click **Mark Fulfilled**. The system will notify the customer via Telegram with their key.
   - **Option B (Retry Supplier):** If the supplier account was replenished, click **Retry Supplier Order**.
   - **Option C (Refund):** If the item cannot be supplied, issue a customer refund.
