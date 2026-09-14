# Database Backup, Restoration & Disaster Recovery

This document provides technical instructions for executing database backups, verifying archive integrity, and restoring Subzone Market during disaster recovery scenarios.

---

## 1. Backup Strategy & Cadence

| Database Engine | Backup Method | Frequency | Retention Policy | Storage Location |
| :--- | :--- | :---: | :--- | :--- |
| **PostgreSQL (Production)** | Logical `pg_dump` + WAL Archiving | Daily / Continuous PITR | 30 Days daily; 12 Months monthly | Encrypted Off-site Object Storage (S3/Cloudflare R2) |
| **SQLite (Self-Hosted)** | Safe VACUUM INTO / Online Backup | Daily (via cron) | 14 Days rolling | Persistent Volume + Off-site Mirror |

---

## 2. Backup Execution Runbooks

### 2.1 PostgreSQL Production Backup Runbook
```bash
#!/bin/bash
set -euo pipefail

BACKUP_DATE=$(date -u +"%Y%m%d_%H%M%SZ")
BACKUP_FILE="/backups/subzone_prod_${BACKUP_DATE}.dump"

echo "Starting PostgreSQL backup: ${BACKUP_FILE}..."
pg_dump \
  -h "${DB_HOST}" \
  -U "${DB_USER}" \
  -d "${DB_NAME}" \
  -Fc \
  --no-owner \
  --no-privileges \
  -f "${BACKUP_FILE}"

echo "Backup completed successfully. File size: $(stat -c%s "${BACKUP_FILE}") bytes."
```

### 2.2 SQLite Production Backup Runbook
> [!IMPORTANT]
> Never copy `subzone.db` using standard `cp` while the application is actively writing, as WAL (Write-Ahead Logging) frames can cause database corruption. Use SQLite's safe vacuum backup:

```bash
# Execute safe atomic backup using sqlite3 CLI
sqlite3 /app/data/subzone.db "VACUUM INTO '/backups/subzone_backup_$(date +%Y%m%d_%H%M%S).db';"
```

---

## 3. Disaster Recovery & Restoration Runbook

If database corruption occurs or server infrastructure fails:

### Step 1: Provision Clean Database Target
Ensure the destination database instance is online and empty.

### Step 2: Restore Logical Archive
```bash
# For PostgreSQL:
pg_restore \
  -h "${NEW_DB_HOST}" \
  -U "${DB_USER}" \
  -d "${DB_NAME}" \
  --clean \
  --if-exists \
  "/backups/subzone_prod_YYYYMMDD.dump"

# For SQLite:
cp /backups/subzone_backup_YYYYMMDD.db /app/data/subzone.db
```

### Step 3: Run Alembic Version Validation
```bash
python scripts/widen_alembic_version.py
alembic current
alembic upgrade head
```

### Step 4: Post-Restore State Reconciliation
Because orders may have been placed during the window between backup creation and recovery:
1. Query orders created within the recovery window:
   ```sql
   SELECT id, customer_id, total_amount, status, created_at 
   FROM orders 
   WHERE status IN ('PENDING', 'PROCESSING', 'PAID') 
   ORDER BY created_at DESC;
   ```
2. For each pending order, cross-reference transaction IDs against Sha7nawy Gateway dashboard and InsightX order ledger to reconcile missing webhook events.
