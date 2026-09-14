# Alembic Database Migrations & Schema Evolution

This document specifies the guidelines, naming conventions, safety rules, and execution procedures for managing database schema migrations in Subzone Market.

---

## 1. Migration Architecture & Directory Layout

Subzone uses **Alembic** for declarative schema evolution across SQLite and PostgreSQL:

```text
subzone_market/
├── alembic.ini                   # Core Alembic configuration
├── migrations/
│   ├── env.py                    # SQLAlchemy metadata hook & migration runner
│   ├── script.py.mako            # Template for newly generated migration files
│   └── versions/                 # Chronological migration scripts
│       ├── 0001_initial_schema.py
│       ├── ...
│       ├── 0029_broadcast_drafts.py
│       └── 0030_campaigns_and_raffles.py
└── scripts/
    └── widen_alembic_version.py  # Bootstraps version_num column to VARCHAR(128)
```

---

## 2. Alembic Version Table Invariant (`widen_alembic_version.py`)

Alembic's default schema specifies `alembic_version.version_num` as `VARCHAR(32)`. Because Subzone uses descriptive version slugs (e.g. `0030_campaigns_and_raffles`), running standard Alembic commands on fresh databases will fail with a string truncation error.

> [!IMPORTANT]
> Always execute `python scripts/widen_alembic_version.py` prior to running `alembic upgrade head`. This ensures the version column is safely widened to `VARCHAR(128)` on both SQLite and PostgreSQL.

---

## 3. Creating a New Migration

### Step 1: Update ORM Models
Make the required schema additions in [app/models.py](file:///d:/subzone_market/app/models.py). Ensure relationships, constraints, and defaults are defined.

### Step 2: Generate Migration File
Use Alembic to generate a blank migration file:
```bash
alembic revision -m "add_field_name_to_orders"
```

### Step 3: Enforce Sequential Prefix & Naming Convention
Rename the generated file inside `migrations/versions/` to follow the four-digit zero-padded sequence:
```text
# Pattern:
migrations/versions/0031_add_field_name_to_orders.py
```
Inside the file, set:
```python
revision = '0031_add_field_name_to_orders'
down_revision = '0030_campaigns_and_raffles'
branch_labels = None
depends_on = None
```

### Step 4: Author Additive, Safe SQL Operations
Adhere to the additive migration rules:
- **New Columns:** Must be `nullable=True` or supply an explicit `server_default`.
- **Indexes:** Always create indexes concurrently or with `if_not_exists=True` where supported.
- **Foreign Keys:** Specify explicit `ondelete` rules.

```python
def upgrade() -> None:
    op.add_column(
        'orders',
        sa.Column('delivery_notes', sa.String(length=500), nullable=True)
    )

def downgrade() -> None:
    op.drop_column('orders', 'delivery_notes')
```

---

## 4. Applying and Testing Migrations

```bash
# Verify current migration status
alembic current

# Show history of recent migrations
alembic history -n 5

# Apply all pending migrations to head
alembic upgrade head

# Roll back the single most recent migration (development only)
alembic downgrade -1
```

---

## 5. Migration Review Checklist

Before opening a pull request containing a schema migration:
1. Did you verify that `down_revision` points to the correct previous head?
2. Are all new columns nullable or equipped with safe database defaults?
3. Does the migration execute successfully on both SQLite (`subzone.db`) and PostgreSQL?
4. Is the downgrade function fully implemented and verified?
5. Did you run `pytest tests/test_alembic_version_bootstrap.py` to confirm migration runner integrity?
