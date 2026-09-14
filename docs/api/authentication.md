# API Authentication & Session Security

## 1. Authentication Modalities

The Subzone API uses four specialized authentication schemes depending on the caller:

```text
1. Web Admin Browser:
   Cookie: subzone_admin_session=<raw_token> (HttpOnly)
   Header: X-CSRF-Token=<csrf_token>

2. Telegram Admin Seamless Login:
   Query Param: ?ticket=<ticket_hash> (90-second TTL, Single-use)
   Exchanged for standard Admin Session

3. Customer Mini App:
   Header: Authorization: Bearer <customer_jwt>
   Derived from window.Telegram.WebApp.initData HMAC-SHA256 validation

4. Service Accounts & CI:
   Header: X-Admin-Key: <ADMIN_API_KEY>
   or Header: Authorization: Bearer <ADMIN_API_KEY>
```

---

## 2. Double-Submit Cookie CSRF Protection

To protect the administrative API against Cross-Site Request Forgery:
1. Upon successful login (`/auth/login` or `/auth/telegram/exchange`), the server sets two cookies:
   - `subzone_admin_session`: Contains the cryptographically random session secret (`HttpOnly = True`, inaccessible to JavaScript).
   - `subzone_csrf_token`: Contains a separate random token (`HttpOnly = False`, readable by frontend JavaScript).
2. For all mutating requests (`POST`, `PUT`, `PATCH`, `DELETE`), client JavaScript reads `subzone_csrf_token` and injects it into the `X-CSRF-Token` header.
3. The server validates that the header matches the cookie value before processing the request.

---

## 3. Telegram Single-Use Login Ticket Protocol (`app/services/admin_auth.py`)

1. **Generation**:
   - An authorized administrator issues `/dashboard` in Telegram.
   - `create_telegram_login_ticket()` generates a 256-bit random token `raw_ticket`.
   - Computes `ticket_hash = hashlib.sha256(raw_ticket).hexdigest()`.
   - Stores `ticket_hash` in `admin_telegram_login_tickets` with `expires_at = now() + 90s`.
2. **Exchange**:
   - The user opens the Web App URL: `https://dashboard.../telegram-auth?ticket=<raw_ticket>`.
   - The Next.js frontend calls `POST /api/v1/admin/auth/telegram/exchange` passing the raw ticket.
   - The server hashes the submitted ticket, finds the unexpired record where `used_at IS NULL`, immediately stamps `used_at = utc_now()`, establishes an `AdminSession`, and issues normal session cookies.
   - The ticket cannot be replayed.
