# Configuration & Settings Architecture

This document describes the design, implementation, and lifecycle of the application configuration subsystem in Subzone Market, implemented in [app/config.py](file:///d:/subzone_market/app/config.py).

---

## 1. Overview & Architecture

Subzone leverages **Pydantic Settings** (`pydantic_settings.BaseSettings`) to provide strict type validation, environment variable extraction, format coercion, and operational helper methods.

Configuration operates at two distinct layers:
1. **Static Environment Configuration (`Settings`):** Loaded from system environment variables and `.env` files at startup. Validated strictly by Pydantic. Cached as a singleton via `@lru_cache`.
2. **Dynamic Database Configuration (`PricingSettings`):** Stored in the database as a single-row configuration table. Allows administrators to update pricing rules, markups, and fee estimates in real time via the Admin Dashboard without restarting backend processes.

```mermaid
flowchart TD
    Env[OS Environment / .env] --> Pydantic[pydantic_settings.BaseSettings]
    Pydantic --> FieldValidators[Field Validators & Coercion]
    FieldValidators --> Singleton[get_settings - LRU Cached Singleton]
    Singleton --> AppCore[FastAPI App & Background Workers]
    
    DB[(PostgreSQL / SQLite)] --> PricingSettings[PricingSettings DB Singleton]
    PricingSettings --> AppCore
```

---

## 2. Pydantic Settings Implementation

### 2.1 Model Configuration
```python
class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore"
    )
```
- **Case Insensitive:** Accepts variables in standard uppercase (`DATABASE_URL`) or lowercase (`database_url`).
- **Extra Ignore:** Extraneous environment variables present in host shells do not cause schema validation crashes.
- **Encoding:** Enforces UTF-8 parsing for multilingual character support.

### 2.2 LRU Cached Singleton
Settings are instantiated lazily and cached globally using Python's `functools.lru_cache`:
```python
@lru_cache
def get_settings() -> Settings:
    return Settings()
```
Dependency injection in FastAPI uses `Depends(get_settings)` to guarantee zero allocation overhead per HTTP request.

---

## 3. Field Validators & Type Coercion

The configuration engine includes specialized validators to convert complex environment strings into clean Python data structures:

### 3.1 ID List Parsing (`_parse_id_list`)
Normalizes admin Telegram user IDs across varied configuration formats:
- Supports comma-separated strings: `"123456, 789012"`
- Supports bracketed JSON strings: `"[123456, 789012]"`
- Supports bare integers: `123456`
- **Error Resilience:** Skips non-numeric junk tokens with an explicit warning log (`ID_PARSE_WARNING`) rather than crashing process startup.

### 3.2 Markup Type Validation
Ensures `default_markup_type` only accepts valid business modes:
```python
@field_validator("default_markup_type")
@classmethod
def validate_markup_type(cls, value: str) -> str:
    value = value.lower().strip()
    if value not in {"fixed", "percentage"}:
        raise ValueError("default_markup_type must be fixed or percentage")
    return value
```

---

## 4. Operational Resolution Helpers

The `Settings` class provides utility methods to eliminate duplicate decision logic across services:

| Method | Return Type | Logic & Priority |
| :--- | :---: | :--- |
| `effective_support_group_chat_id()` | `int` | Resolves purchase receipt destination:<br>1. `SUPPORT_GROUP_CHAT_ID`<br>2. `SUPPORT_CHAT_ID`<br>3. `ADMIN_TELEGRAM_IDS[0]`<br>4. `0` (delivery disabled) |
| `effective_support_admin_ids()` | `list[int]` | Returns union set: `SUPPORT_ADMIN_IDS \| ADMIN_TELEGRAM_IDS`. Ensures store admins always have support access. |
| `get_effective_miniapp_url()` | `str` | Checks `TELEGRAM_MINIAPP_URL`; falls back to `{ADMIN_DASHBOARD_URL}/market`. |
| `payment_is_configured()` | `bool` | Verifies presence of base URL, public key, and secret key. |
| `supplier_is_configured()` | `bool` | Verifies presence of Provider A (InsightX) base URL and API key. |
| `reseller_is_configured()` | `bool` | Verifies presence of Provider B (Reseller API) base URL and API key. |
| `get_cors_allowed_origins()` | `list[str]` | Parses comma-separated string into a list of sanitized origin URLs. |
| `is_production()` | `bool` | Evaluates whether `APP_ENV` matches `production` or `prod`. |

---

## 5. Dynamic Runtime Settings (`PricingSettings`)

While infrastructure secrets and tokens reside in the environment, dynamic business rules reside in the database table `pricing_settings` (model defined in [app/models.py](file:///d:/subzone_market/app/models.py#PricingSettings)).

- **Singleton Pattern:** Always queried with `id = 1`. If absent, automatically seeded with default fallback values from `Settings`.
- **Live Updates:** When an administrator adjusts markups or payment fee estimates in the Next.js Admin Dashboard (`/settings`), changes take effect immediately on subsequent checkout calculations without requiring a service restart.
