# Administration Subsystem Overview

## 1. Dual Administration Channels

Subzone provides two complementary operational interfaces for store managers:

```text
+─────────────────────────────────────────────────────────────────────────────+
|                          ADMINISTRATION SUBSYSTEM                           |
+──────────────────────────────┬──────────────────────────────┬───────────────+
                               │                              │
                               ▼                              ▼
                 +───────────────────────────+  +───────────────────────────+
                 |  Telegram In-Chat Admin   |  |   Next.js Web Dashboard   |
                 |     (/admin Command)      |  |   (Browser / TG Web App)  |
                 +─────────────┬─────────────+  +─────────────┬─────────────+
                               │                              │
                               ▼                              ▼
                 - Quick price overrides        - Deep analytics & sales chart
                 - Instant catalog sync         - Order transition dialogs
                 - Emergency hide / show        - Multi-provider catalog approval
                 - In-chat sales Excel export   - Campaign raffle simulation
                 - Fast broadcast dispatch      - Customer lifetime metrics
```

---

## 2. Authentication & Session Architecture

1. **In-Chat Commands**:
   - Authorized via Telegram user ID matching `ADMIN_TELEGRAM_IDS`.
2. **Web Admin Dashboard (`/admin-dashboard`)**:
   - **Direct Login**: `POST /api/v1/admin/auth/login` (username & password verified with bcrypt).
   - **Telegram Seamless Login**: Admin executes `/dashboard` in chat &rarr; system generates single-use 90-second ticket &rarr; frontend exchanges ticket via `POST /api/v1/admin/auth/telegram/exchange` &rarr; sets `HttpOnly` session cookie (`subzone_admin_session`) and `subzone_csrf_token`.
   - **CSRF Protection**: All mutating API requests require `X-CSRF-Token`.

---

## 3. Administrative Audit Trail (`AdminAuditLog`)

Every administrative action is recorded in `admin_audit_logs`:
- `admin_user_id`: ID of the acting administrator (or NULL if service account).
- `action`: Canonical action string (e.g. `order.status.patch`, `product.price.override`, `catalog.change.approve`).
- `resource_type` & `resource_id`: Target entity.
- `details`: JSON dictionary of inputs, old values, and new values.
- `ip_address`: Request IP address.
- `created_at`: UTC timestamp.
