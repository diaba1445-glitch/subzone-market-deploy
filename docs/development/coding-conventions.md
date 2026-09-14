# Code Style, Conventions & Architectural Standards

This document establishes the official coding conventions, type hinting standards, naming rules, and architectural patterns enforced across Subzone Market.

---

## 1. Python Backend Standards

### 1.1 Future Annotations & Typing
Every Python source file must include future annotations at line 1 to support modern union syntax (`int | None`, `list[str]`) without runtime quote evaluation:
```python
from __future__ import annotations

from typing import Any
from datetime import datetime
```

### 1.2 SQLAlchemy 2.0 ORM Conventions
Models defined in [app/models.py](file:///d:/subzone_market/app/models.py) must adhere to the following standards:
- Always use the standardized `utc_now` helper (`datetime.now(timezone.utc)`) for timestamp defaults.
- Always declare explicit table names (`__tablename__ = "orders"`).
- Always define foreign keys with appropriate `ondelete` constraints (`CASCADE` for dependent records, `RESTRICT` or `SET NULL` for audited records).
- Maintain bidirectional `relationship()` declarations with explicit `back_populates`.

### 1.3 Pydantic v2 Schema Modeling
Schemas defined in [app/schemas.py](file:///d:/subzone_market/app/schemas.py) must use Pydantic v2 syntax:
- Use `Field(...)` for validation bounds (`ge`, `le`, `gt`).
- Use `@field_validator(..., mode="before")` for custom parsing or data normalization.
- Enable `from_attributes = True` inside `ConfigDict` for ORM serialization.

### 1.4 Asynchronous HTTP & Context Management
When communicating with external APIs (Telegram, Sha7nawy, InsightX):
- Always use `httpx.AsyncClient(timeout=...)`.
- Wrap calls in an explicit async context manager (`async with httpx.AsyncClient() as client:`) to ensure proper connection pool reclamation.
- Never use synchronous HTTP libraries (`requests`, `urllib.request`) in async route handlers or background workers as they block the asyncio event loop.

---

## 2. Naming & Formatting Conventions

| Construct | Convention | Example |
| :--- | :--- | :--- |
| **Variables & Functions** | `snake_case` | `calculate_customer_price()`, `order_id` |
| **Classes & Models** | `PascalCase` | `Order`, `ProductCategory`, `Settings` |
| **Constants & Enums** | `UPPER_SNAKE_CASE` | `MAX_DELIVERY_ATTEMPTS`, `OrderStatus.PAID` |
| **Database Tables** | Plural `snake_case` | `orders`, `products`, `admin_users` |
| **Database Columns** | Singular `snake_case`| `customer_id`, `total_amount`, `is_active` |
| **API Endpoints** | Kebab-case plurals | `/api/v1/admin/promo-codes`, `/api/v1/orders` |

---

## 3. Error Handling & Security Discipline

1. **No Bare `except:` Clauses:** Always catch specific exceptions (`httpx.RequestError`, `ValueError`, `IntegrityError`). Log unexpected errors with `logger.exception()`.
2. **Safe Localized Envelopes:** Error messages returned in customer-facing APIs or bot replies must never leak internal stack traces, database column names, or raw SQL queries.
3. **Constant-Time Comparison:** All token, signature, and API key evaluations must use `hmac.compare_digest` to prevent side-channel timing attacks.
4. **Structured Telemetry:** Use `log_event(logger, event_type, **fields)` instead of unstructured string formatting.
