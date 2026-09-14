# Rollback Strategies & Emergency Recovery Procedures

This document provides procedures for executing safe application rollbacks, evaluating database migration reversibility, and mitigating release failures in Subzone Market.

---

## 1. Rollback Feasibility Matrix

Before initiating any rollback, determine whether the failure requires a **Code-Only Rollback** or a **Database-Involved Rollback**:

| Scenario | Risk Level | Strategy | Procedure |
| :--- | :---: | :--- | :--- |
| **Frontend UI / Next.js Bug** | Low | Code-Only | Revert frontend commit; re-trigger deployment. Database remains untouched. |
| **FastAPI Logic Error (No Migration)** | Medium | Code-Only | Roll back Docker container image to previous Git SHA. Zero schema impact. |
| **Additive Schema Migration (New column)** | Medium | Code-Only (Preferred) | Subzone migrations use non-destructive column additions with safe defaults. Reverting code is safe without rolling back DB. |
| **Destructive / Structural Migration** | **High** | Database-Involved | Requires evaluating active financial transactions before running `alembic downgrade`. Forward-fix is strongly preferred. |

---

## 2. Code-Only Emergency Rollback Runbook

If a newly deployed backend release causes application errors (e.g. 500 Internal Server Error spikes):

### Step 1: Identify Last Known Stable Commit
```bash
git log --oneline -n 5
# Example:
# a1b2c3d (HEAD -> main) feat: update payment flow
# 9f8e7d6 (tag: v1.0.4) fix: order transition lock
```

### Step 2: Revert or Checkout Stable Commit
```bash
git revert a1b2c3d -m "revert: rollback due to payment error"
git push origin main
```
Or in Docker / Railway: Redeploy previous container image tag directly via the deployment console.

### Step 3: Verify Service Health
```bash
curl -i https://api.subzone.cloud/api/v1/health
```

---

## 3. Database Migration Rollback Runbook

> [!WARNING]
> Rolling back database migrations on a live production system carries data loss risks for transactions created under the new schema. Always take a snapshot before rolling back.

### Step 1: Create Emergency Database Backup
```bash
# PostgreSQL Managed Host:
pg_dump -U subzone_prod -h db.subzone.cloud -Fc subzone_market > emergency_backup_pre_downgrade.dump

# SQLite Volume:
cp /app/data/subzone.db /app/data/subzone_backup_emergency.db
```

### Step 2: Check Current Migration State
```bash
alembic current
alembic history -n 3
```

### Step 3: Downgrade Migration One Revision
```bash
alembic downgrade -1
```

### Step 4: Verify Schema State
Ensure tables and columns match the expected previous revision:
```bash
alembic current
```

---

## 4. Why Forward-Fix is Preferred over Downgrades

In high-throughput e-commerce systems handling live payments:
1. **Financial Orphan Risk:** If an `alembic downgrade` drops a new column (such as `promo_code_id` or `exchange_rate_snapshot`), historical audit data for orders placed during the release window is irrevocably destroyed.
2. **Backward-Compatible Schema Design:** Subzone migration rules dictate that all new columns must be `nullable=True` or provide database-level defaults. This ensures older code versions can run safely against newer schema versions.
3. **Emergency Kill-Switches:** Before considering a database rollback, use feature flags (`GATEWAY_FEE_FAIL_CLOSED=true`, `SUPPORT_ENABLED=false`, `Product.store_visible=false`) to halt offending workflows safely while implementing a forward-fix.
