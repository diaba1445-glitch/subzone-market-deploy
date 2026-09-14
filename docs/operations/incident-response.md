# Incident Response Runbooks & Outage Management

This document defines emergency runbooks, severity classifications, and mitigation protocols for critical service outages affecting Subzone Market.

---

## 1. Incident Severity Classification Matrix

| Severity | Definition | Target SLA | Response Team |
| :--- | :--- | :---: | :--- |
| **P0: Critical Outage** | Complete system halt; payments failing across all channels; database corruption; active security compromise. | `< 15 minutes` | Lead Engineer + Operations |
| **P1: Major Degradation** | Primary supplier API down; payment gateway degraded; store bot unresponsive but dashboard operational. | `< 1 hour` | On-call Engineer |
| **P2: Minor Impact** | Support bot delayed; broadcast worker paused; intermittent rate-limiting on non-critical endpoints. | `< 4 hours` | On-call Engineer |
| **P3: Low Impact** | Minor visual glitch in admin dashboard; cosmetic formatting error in Telegram bot copy. | Next sprint | Development Team |

---

## 2. Incident Runbook: Upstream Payment Gateway Outage

### Incident Trigger:
Customer payments fail at checkout initiation, or webhook receipts trigger continuous HTTP 502/504 errors from Sha7nawy servers.

### Immediate Containment Steps:
1. **Broadcast Maintenance Notice:**
   - Use `/broadcast` command or Admin Dashboard `/promotions/broadcasts` to dispatch an urgent notice to active customers informing them that payments are temporarily paused.
2. **Enable Fail-Closed Pricing Safeguard:**
   - In Next.js Admin Dashboard (`/settings`), toggle `gateway_fee_fail_closed = true` and set `payment_gateway_fee_percent = 0.0`.
   - This instantly renders all catalog products unpurchasable, preventing customers from generating broken payment sessions.
3. **Queue Reconciliation:**
   - Keep background workers online. Any webhooks queued by Sha7nawy will be processed upon gateway recovery.

---

## 3. Incident Runbook: Wholesale Supplier API Outage

### Incident Trigger:
InsightX API returns HTTP 500, 502, or timeout errors during preflight balance checks or order placements.

### Automated System Behavior:
1. Preflight checks fail closed (`PREFLIGHT_SUPPLIER_BALANCE_FAIL_CLOSED=true`), preventing new orders for affected products.
2. Paid orders where supplier placement fails are automatically routed to `FULFILLMENT_REVIEW` rather than dropped.

### Operator Actions:
1. **Monitor Outage Duration:** Contact InsightX support to obtain ETA.
2. **Review Stuck Orders:** Check `/orders` in the Admin Dashboard for orders in `FULFILLMENT_REVIEW`.
3. **Post-Recovery Batch Fulfillment:**
   - Once supplier API is restored, trigger `/sync` in the admin chat to update catalog status.
   - For each order in `FULFILLMENT_REVIEW`, click **Retry Supplier Order** in the dashboard.

---

## 4. Incident Runbook: Compromised Administrative Credential

### Incident Trigger:
Unauthorized admin login detected, or API key exposed in public logs or repository.

### Emergency Revocation Steps:
```sql
-- 1. Immediately deactivate compromised admin account
UPDATE admin_users 
SET is_active = false, updated_at = NOW() 
WHERE username = 'compromised_user';

-- 2. Revoke all active web sessions across all users immediately
UPDATE admin_sessions 
SET revoked_at = NOW() 
WHERE revoked_at IS NULL;

-- 3. Invalidate all pending one-time Telegram login tickets
UPDATE admin_login_tickets 
SET used_at = NOW() 
WHERE used_at IS NULL;
```
Rotate `ADMIN_API_KEY`, `TELEGRAM_MINIAPP_JWT_SECRET`, and redeploy the backend container.
