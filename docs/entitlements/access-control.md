# Access Control & Authorization Models

## 1. Customer Access Control

### 1.1 Telegram Identity Verification
- Customers interact via their immutable numeric Telegram User ID (`User.telegram_user_id`).
- When accessing orders, checkouts, or referrals via bot commands, the bot compares `message["from"]["id"]` against database ownership columns (`Order.user_id`).
- Customers can never view, cancel, or inspect activation codes belonging to another user.

### 1.2 Customer Mini App Session Tokens (`app/services/customer_auth.py`)
- When the Telegram Mini App boots, it sends `window.Telegram.WebApp.initData`.
- `validate_telegram_init_data()` verifies the Telegram cryptographic signature.
- The server generates an authenticated session token:
  ```text
  Token Format: <base64_payload>.<hmac_signature>
  Payload: {"uid": <telegram_user_id>, "exp": <unix_timestamp>}
  ```
- Endpoints under `/api/v1/market/*` enforce `get_current_customer`, rejecting expired or forged tokens.

---

## 2. Administrator Role-Based Access Control (RBAC)

Subzone implements a dual-channel administrative authorization model:

### 2.1 In-Chat Telegram Commands (`ADMIN_TELEGRAM_IDS`)
- Commands like `/admin`, `/pricing`, `/hideproduct`, `/sync`, and `/broadcast` verify that `message["from"]["id"] in settings.admin_telegram_ids`.
- Unauthorized users receive the standard store greeting; no administrative menu options are rendered.

### 2.2 Web Admin Dashboard (`AdminUser.role`)
- Administrator accounts are stored in `admin_users` with bcrypt-hashed passwords.
- **Roles**:
  - `superadmin`: Full access to all domains, user management, configuration, and financial exports.
  - `admin`: Operational access to products, orders, categories, and promotions.
- **Session Security**: Session tokens are hashed (`session_token_hash`) in `admin_sessions`. The raw token is stored solely in an `HttpOnly` browser cookie.

### 2.3 Programmatic API Key (`ADMIN_API_KEY`)
- Automated deployments, webhooks, or external administrative tools supply `ADMIN_API_KEY` via `X-Admin-Key` or `Authorization: Bearer <KEY>`.
- Verified in `app/security.py:admin_api_guard()`.
