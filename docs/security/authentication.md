# Authentication Mechanisms & Identity Verification

This document provides a technical specification of all authentication protocols, credential flows, session management lifecycles, and cryptographic standards implemented in Subzone Market.

---

## 1. Authentication Modalities Matrix

Subzone employs four specialized authentication pathways tailored to distinct client personas:

| Client Type | Authentication Standard | Credential / Token Type | Storage & Transmission |
| :--- | :--- | :--- | :--- |
| **Web Admin (Browser)** | Password + Session Cookie | 64-char CSPRNG Session Token | `HttpOnly`, `SameSite=Lax` cookie (`subzone_admin_session`) |
| **In-Chat Admin (Telegram)** | Telegram ID Allowlist + Login Ticket | Single-use 64-char CSPRNG Ticket (90s TTL) | HTTPS query parameter exchanged via `/api/v1/admin/auth/exchange-ticket` |
| **Service Automation** | Machine-to-Machine Secret | Symmetric `ADMIN_API_KEY` | HTTP Header (`X-Admin-Key` or `Authorization: Bearer`) |
| **Customer Mini App** | Signed WebApp Session | HMAC-SHA256 Signed JWT | HTTP Header (`Authorization: Bearer <token>`) |

---

## 2. Web Admin Dashboard Authentication Flow

Implemented in [app/services/admin_auth.py](file:///d:/subzone_market/app/services/admin_auth.py) and [app/admin_auth_api.py](file:///d:/subzone_market/app/admin_auth_api.py).

```mermaid
sequenceDiagram
    autonumber
    actor Admin as Administrator
    participant Browser as Web Browser
    participant API as FastAPI Backend
    participant DB as PostgreSQL Database

    Admin->>Browser: Enters Username & Password
    Browser->>API: POST /api/v1/admin/auth/login
    API->>DB: Query AdminUser by username
    DB-->>API: Return user record (with hashed_password)
    API->>API: Verify password via bcrypt.checkpw
    alt Password Valid & User Active
        API->>API: Generate raw session token (secrets.token_urlsafe(32))
        API->>API: Generate CSRF token (secrets.token_urlsafe(32))
        API->>DB: Insert AdminSession (token_hash, admin_id, expires_at)
        API-->>Browser: 200 OK + Set-Cookie: subzone_admin_session (HttpOnly)<br>+ Set-Cookie: subzone_csrf_token
    else Invalid Credentials / Locked
        API-->>Browser: 401 Unauthorized / 403 Forbidden
    end
```

### 2.1 Password Hashing Standards
- **Algorithm:** Passlib / standard `bcrypt` with automated salt generation.
- **Cost Factor:** Work factor 12 (default).
- **Bootstrap Invariant:** If `ADMIN_BOOTSTRAP_USERNAME` and `ADMIN_BOOTSTRAP_PASSWORD` are configured in the environment and no admin user exists, the application automatically seeds a `superadmin` account at startup.

### 2.2 Session Lifecycle & Invalidation
- **Session Duration:** Defaults to 7 days (`ADMIN_SESSION_MAX_AGE_SECONDS = 604800`).
- **Explicit Logout:** Calling `POST /api/v1/admin/auth/logout` sets `AdminSession.revoked_at = utc_now()` in the database and overwrites the browser cookie with an expired `max-age=0` cookie.
- **Account Deactivation:** If an admin user is deactivated (`AdminUser.is_active = False`), all active sessions are instantly rejected on the subsequent request ([app/admin_dependencies.py](file:///d:/subzone_market/app/admin_dependencies.py#L105)).

---

## 3. Telegram In-Chat Single-Use Login Ticket Protocol

To allow administrators to seamlessly transition from the Telegram chat interface into the Next.js Web Dashboard without typing passwords on mobile devices, Subzone implements a secure ticket exchange protocol:

```mermaid
sequenceDiagram
    autonumber
    actor Admin as Admin (Telegram Mobile)
    participant Bot as Store Bot (@SubzoneBot)
    participant API as FastAPI Backend
    participant Browser as Mobile Browser
    participant DB as Database

    Admin->>Bot: Sends /admin command
    Bot->>Bot: Verifies Admin.id in ADMIN_TELEGRAM_IDS
    Bot->>DB: Generate & insert AdminLoginTicket (ticket, admin_id, expires_in=90s)
    Bot-->>Admin: Reply with button: [Open Admin Dashboard] (URL includes ?ticket=...)
    Admin->>Browser: Taps button, opens Next.js dashboard
    Browser->>API: POST /api/v1/admin/auth/exchange-ticket { ticket: "..." }
    API->>DB: Query AdminLoginTicket where ticket=... and used_at is NULL and expires_at > NOW()
    alt Ticket Valid
        API->>DB: UPDATE AdminLoginTicket SET used_at = NOW() (Burn ticket)
        API->>DB: Create AdminSession for resolved AdminUser
        API-->>Browser: 200 OK + Set-Cookie: subzone_admin_session + subzone_csrf_token
        Browser->>Admin: Displays authenticated dashboard
    else Expired or Replayed
        API-->>Browser: 401 Unauthorized ("Ticket expired or already used")
    end
```

### Security Guarantees of the Ticket Protocol:
1. **Short TTL:** Tickets expire in 90 seconds (`TELEGRAM_LOGIN_TICKET_TTL_SECONDS = 90`).
2. **Single-Use Burn:** The database transaction immediately sets `used_at = utc_now()`. Any subsequent exchange attempt with the same token is rejected.
3. **Identity Binding:** The ticket is strictly bound to the `telegram_user_id` of the authorized administrator who issued the command.

---

## 4. Machine-to-Machine Service Authentication

For automated cron jobs, deployment verification scripts, and inter-service health monitors:
- **Credential:** Configured via `ADMIN_API_KEY` in the environment.
- **Header:** Sent as `X-Admin-Key: <key>` or `Authorization: Bearer <key>`.
- **Constant-Time Comparison:** Evaluated using Python's `hmac.compare_digest` to eliminate timing side-channel attacks.
- **Service Account Isolation (BR-018):** Endpoints decorated with `require_service_account` strictly reject incoming browser session cookies to prevent cross-origin ambient credential attacks.
