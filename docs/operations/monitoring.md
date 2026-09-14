# Production Monitoring, Health Checks & Observability

This document describes the observability infrastructure, health check contracts, operational metrics, and proactive alerting strategies for Subzone Market.

---

## 1. System Health Check Endpoint (`/api/v1/health`)

Subzone exposes an automated health check endpoint designed for external uptime monitors (Uptime Kuma, Better Stack, Datadog) and container orchestrators:

```http
GET /api/v1/health
```

### Response Payload Structure (HTTP 200 OK):
```json
{
  "status": "ok",
  "app_env": "production",
  "version": "1.0.0",
  "database": "connected",
  "telegram_store_bot": "polling",
  "payment_gateway": "configured",
  "timestamp": "2026-09-14T13:35:00Z"
}
```

### Failure Conditions (HTTP 503 Service Unavailable):
- Database connection timeout or SQL dialect query failure.
- Unhandled internal exception in core FastAPI lifespan.

---

## 2. Supplier Wallet Balance Monitoring

Because Subzone operates on a just-in-time wholesale fulfillment model, monitoring wholesale supplier account balances is critical to avoid fulfillment halts:

```mermaid
flowchart LR
    Cron[Monitoring Job / Admin] --> QueryBal[GET /api/v1/admin/providers/balance]
    QueryBal --> Check{Balance < Threshold?}
    Check -- Yes --> Alert[Post Warning to Telegram Admin Chat]
    Check -- No --> Healthy[Record Metric - OK]
```

### Recommended Thresholds:
- **InsightX Wallet (USDT):**
  - Warning Alert: `< 50.0 USDT`
  - Critical Alert: `< 15.0 USDT` (Automatic checkout block via `PREFLIGHT_SUPPLIER_BALANCE_CHECK`)
- **Reseller API Wallet (USD):**
  - Warning Alert: `< $50.00`
  - Critical Alert: `< $15.00`

---

## 3. Background Queue & Worker Health Metrics

Operators should monitor key database tables for queue congestion or stalled deliveries:

| Monitored Entity | Metric / Query | Warning Threshold | Operational Meaning |
| :--- | :--- | :---: | :--- |
| **Purchase Notifications** | `SELECT COUNT(*) FROM purchase_notification_deliveries WHERE status = 'FAILED';` | `> 0` | Telegram bot failed to deliver receipt to support group after 3 retries. |
| **Stale Deliveries** | `SELECT COUNT(*) FROM purchase_notification_deliveries WHERE status = 'SENDING' AND sending_started_at < NOW() - INTERVAL '5 minutes';` | `> 0` | Worker crashed mid-delivery; delivery is eligible for stale recovery. |
| **Fulfillment Review** | `SELECT COUNT(*) FROM orders WHERE status = 'FULFILLMENT_REVIEW';` | `> 0` | Supplier API returned unhandled error; requires manual admin fulfillment. |
| **Pending Approvals** | `SELECT COUNT(*) FROM catalog_changes WHERE status = 'PENDING';` | `> 10` | Discovered supplier catalog updates are awaiting admin review. |
