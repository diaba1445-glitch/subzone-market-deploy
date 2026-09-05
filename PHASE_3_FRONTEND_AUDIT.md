# Phase 3 — Next.js Admin Dashboard Frontend Audit

**Document:** `PHASE_3_FRONTEND_AUDIT.md`  
**Date:** 2026-09-05  
**Auditor:** Antigravity AI Agent  
**Scope:** Pre-implementation audit for Phase 3 (Sprint 3A Foundation) of the Subzone Admin Dashboard.

---

## 1. Current Frontend State

* **Next.js Presence:** None. The repository is currently a backend-only FastAPI & Python Telegram commerce service with SQLite/PostgreSQL, Alembic migrations, and automated background jobs.
* **Frontend Directory:** Does not exist yet. A dedicated, self-contained `admin-dashboard/` directory will be initialized to maintain absolute isolation from the Python backend codebase and Docker runtime.
* **Runtime Environment:**
  - Node.js: `v22.18.0` (LTS)
  - npm: `10.9.3`

---

## 2. Existing Reusable Components & Brand Assets

* **Reusable Code Components:** None currently in repository.
* **Brand & Visual Assets:**
  - `Brad_identity.png` (Brand identity guide & mascot)
  - `logo_01.png`, `logo_02.png`, `logo_03.png` (Subzone logos)
  - `banner.png` (Store banner)
* **Design Identity Requirements:**
  - Foundation: Dark navy (`#0b0f19` / `#0f172a`)
  - Primary Accent: Emerald / Mint (`#10b981` / `#059669` / `#34d399`)
  - Secondary Accents: Slate blue, muted cyan, high-contrast borders (`#1e293b` / `#334155`)
  - Typography: Inter / system font with high contrast and legible numeric alignment
  - Layout: Dense, operational data tables, clear status badges, restrained glassmorphism, responsive mobile drawer/sidebar.

---

## 3. Existing Dependencies

* **Frontend Dependencies:** None installed yet.
* **Target Foundation Dependencies:**
  - Next.js 14/15 (App Router, TypeScript)
  - React 18/19
  - Tailwind CSS + Lucide Icons (`lucide-react`)
  - `@tanstack/react-query` (Server state, query caching, mutation invalidation)
  - `clsx` + `tailwind-merge` (CSS class utilities)
* **Prohibited Dependencies:**
  - No Redux / MobX (server state managed by React Query)
  - No client-side database drivers (pg, prisma, typeorm)
  - No GraphQL or heavy chart libraries that bloat bundles

---

## 4. Admin API Endpoint Inventory

The backend exposes **37** Admin API routes under `/api/v1/admin/*`, grouped into 8 domains:

### A. Authentication & Session (`/api/v1/admin/auth`)
1. `GET    /api/v1/admin/auth/csrf` → Returns `{ csrf_token: string }`
2. `POST   /api/v1/admin/auth/login` → Body: `{ username: string, password: str }` → Returns `AdminUserResponse` + sets `subzone_admin_session` HttpOnly cookie & `subzone_csrf_token` cookie.
3. `POST   /api/v1/admin/auth/logout` → Clears session cookie → Returns `{ message: string }`
4. `GET    /api/v1/admin/auth/me` → Returns `AdminUserResponse { id, username, email, role, is_active }`

### B. Products (`/api/v1/admin/products`)
5. `GET    /api/v1/admin/products` → Paginated list, filters: `category_id`, `provider_id`, `availability`, `store_visible`, `search`, `sort_by`, `sort_dir`.
6. `POST   /api/v1/admin/products` → Creates product (name, provider_id, category_id, supplier_product_id, supplier_cost, customer_price, suggested_price, currency, etc.).
7. `GET    /api/v1/admin/products/{product_id}` → Full product detail with provider, category, and pricing breakdown.
8. `PATCH  /api/v1/admin/products/{product_id}` → Updates non-price attributes only (name, availability, store_visible, display_order, description, metadata).
9. `DELETE /api/v1/admin/products/{product_id}` → Safe soft-archive (`availability=false`, `store_visible=false`).
10. `PATCH  /api/v1/admin/products/reorder` → Batch update `display_order` with list of `{ id, display_order }`.

### C. Categories (`/api/v1/admin/categories`)
11. `GET    /api/v1/admin/categories` → List all flat categories with product count.
12. `POST   /api/v1/admin/categories` → Create category `{ name, display_order, is_active }`.
13. `GET    /api/v1/admin/categories/{category_id}` → Category detail.
14. `PATCH  /api/v1/admin/categories/{category_id}` → Update category `{ name, display_order, is_active }`.
15. `DELETE /api/v1/admin/categories/{category_id}` → Delete category (returns 409 Conflict if products still reference it).

### D. Pricing (`/api/v1/admin/pricing`)
16. `GET    /api/v1/admin/pricing/settings` → Global pricing rules (`profit_margin_percent`, `payment_fee_percent`, `risk_reserve_percent`, `exchange_rate_buffer_percent`, `min_profit_margin_percent`).
17. `PATCH  /api/v1/admin/pricing/settings` → Update global rules with profitability guardrails.
18. `POST   /api/v1/admin/pricing/settings/reset` → Reset to canonical defaults.
19. `GET    /api/v1/admin/pricing/products/{product_id}` → Detailed price breakdown (supplier cost, gateway fee, risk reserve, margin, override, formula price).
20. `PATCH  /api/v1/admin/pricing/products/{product_id}` → Set or clear price override `{ price_override: Decimal | null }` (enforces min profit guard).

### E. Orders (`/api/v1/admin/orders`)
21. `GET    /api/v1/admin/orders` → Paginated, searchable (`internal_order_id`, `telegram_user_id`, `username`), filtered (`status`, `product_id`, `date_from`, `date_to`), sorted.
22. `GET    /api/v1/admin/orders/{order_id}` → Full order detail with sanitized customer summary, product summary, payment summary (no `raw_response`), supplier summary (no raw payload), immutable financial snapshots, and `allowed_transitions`.
23. `PATCH  /api/v1/admin/orders/{order_id}` → Order status transition `{ status: str, reason: str, failure_reason?: str }`. Enforces `validate_transition()` and requires non-empty `reason`.

### F. Customers (`/api/v1/admin/customers`)
24. `GET    /api/v1/admin/customers` → Paginated customer list, searchable (`telegram_user_id`, `username`, `name`), with order count, total spent (paid orders only), and last order date.
25. `GET    /api/v1/admin/customers/{customer_id}` → Customer profile with recent paid orders and giveaway participation count. **Read-only; no mutation endpoints exist.**

### G. Promotions (`/api/v1/admin/promotions`)
26. `GET    /api/v1/admin/promotions` → Current banner text, customization status, max length (1000).
27. `PUT    /api/v1/admin/promotions` → Update banner text `{ text: str }`.
28. `DELETE /api/v1/admin/promotions` → Reset banner text to canonical default.

### H. Giveaways (`/api/v1/admin/giveaways`)
29. `GET    /api/v1/admin/giveaways` → Paginated list with ticket count, winner count, claimed count.
30. `POST   /api/v1/admin/giveaways` → Create campaign `{ name, product_id, ticket_count, winner_count, description, starts_at, ends_at }`. Tickets pre-selected cryptographically.
31. `GET    /api/v1/admin/giveaways/{giveaway_id}` → Detail with complete participation statistics (`win_probability_percent`, losses, wins, claimed) and `allowed_transitions`.
32. `PATCH  /api/v1/admin/giveaways/{giveaway_id}` → Lifecycle action `{ action: 'activate' | 'schedule' | 'pause' | 'resume' | 'cancel' | 'end', starts_at?: datetime }`.
33. `GET    /api/v1/admin/giveaways/{giveaway_id}/winners` → List of pre-selected winning tickets and claiming customer profiles.

### I. Analytics (`/api/v1/admin/analytics`)
34. `GET    /api/v1/admin/analytics/overview` → Aggregate orders by status group, gross revenue, net revenue, estimated profit, supplier cost, customer metrics.
35. `GET    /api/v1/admin/analytics/sales` → Daily sales time series (max 366 days) with daily order count, revenue, and profit.
36. `GET    /api/v1/admin/analytics/products` → Top products by revenue and units sold from fulfilled orders.
37. `GET    /api/v1/admin/analytics/customers` → Acquisition metrics (7d, 30d), active customers, repeat customers, average order value.

---

## 5. Authentication & Session Contract

* **Mechanism:** Server-issued cookie named `subzone_admin_session`.
* **Cookie Flags:** `HttpOnly`, `SameSite=Lax` (configurable in backend), `Secure` (false in local dev, true in production), `Path=/`.
* **Client Handling:**
  - Browser automatically transmits the cookie on all requests (`credentials: "include"`).
  - Frontend JavaScript code **never** reads, parses, or stores session tokens.
  - No tokens in `localStorage`, `sessionStorage`, or React state.
* **State Check:** `GET /api/v1/admin/auth/me` establishes session validity.
  - Returns `200 OK` with `AdminUserResponse` if session is valid.
  - Returns `401 Unauthorized` if expired or missing.

---

## 6. CSRF Protection Contract

* **Double-Submit / Header Token Pattern:**
  - Backend sets a readable cookie `subzone_csrf_token` and provides `GET /api/v1/admin/auth/csrf`.
  - For state-mutating requests (`POST`, `PUT`, `PATCH`, `DELETE`), the frontend API client must supply the header:
    `X-CSRF-Token: <token>`
  - Centralized in the API client (`src/lib/api/client.ts`):
    The client reads `subzone_csrf_token` from `document.cookie` or calls `GET /api/v1/admin/auth/csrf` on initial boot, caching and attaching `X-CSRF-Token` to all mutations.

---

## 7. CORS Configuration & Assumptions

* In backend `.env.example`:
  `CORS_ALLOWED_ORIGINS=http://localhost:3000,http://127.0.0.1:3000`
* In FastAPI backend (`app/main.py`):
  CORS middleware enables `allow_credentials=True`, `allow_methods=["*"]`, `allow_headers=["*"]`, with exposed headers `["X-CSRF-Token"]`.
* Frontend running on `http://localhost:3000` communicating with backend on `http://localhost:8000` (or Railway domain in production) is completely supported out-of-the-box.

---

## 8. Environment Variables

* **Frontend `.env.local` / `.env.production`:**
  ```env
  NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
  ```
* **Strict Security Guarantees:**
  - No `ADMIN_API_KEY` in frontend environment.
  - No database connection strings.
  - No payment or supplier secrets.

---

## 9. Recommended Frontend Architecture (Sprint 3A)

```text
admin-dashboard/
├── package.json
├── tsconfig.json
├── tailwind.config.ts
├── postcss.config.mjs
├── .env.example
├── .env.local
├── public/
│   └── assets/ (Subzone logos)
└── src/
    ├── app/
    │   ├── layout.tsx                (Root layout with React Query provider & Auth Provider)
    │   ├── page.tsx                  (Root redirect: /admin/dashboard or /admin/login)
    │   ├── login/
    │   │   └── page.tsx              (Admin login page)
    │   └── (dashboard)/
    │       ├── layout.tsx            (Protected layout: Sidebar, Header, Auth Guard)
    │       ├── dashboard/page.tsx    (Overview placeholder in 3A -> full in 3B)
    │       ├── products/page.tsx     (Placeholder in 3A)
    │       ├── categories/page.tsx   (Placeholder in 3A)
    │       ├── pricing/page.tsx      (Placeholder in 3A)
    │       ├── orders/page.tsx       (Placeholder in 3A)
    │       ├── customers/page.tsx    (Placeholder in 3A)
    │       ├── promotions/page.tsx   (Placeholder in 3A)
    │       ├── giveaways/page.tsx    (Placeholder in 3A)
    │       └── analytics/page.tsx    (Placeholder in 3A)
    ├── components/
    │   ├── layout/
    │   │   ├── AdminHeader.tsx
    │   │   ├── AdminSidebar.tsx
    │   │   └── MobileNav.tsx
    │   └── ui/
    │       ├── Button.tsx
    │       ├── Input.tsx
    │       ├── Card.tsx
    │       ├── Badge.tsx
    │       ├── Skeleton.tsx
    │       ├── Alert.tsx
    │       └── EmptyState.tsx
    ├── context/
    │   └── AuthContext.tsx           (Global admin authentication state & logout hook)
    ├── lib/
    │   ├── api/
    │   │   ├── client.ts             (Core fetch wrapper, CSRF injection, error parsing)
    │   │   ├── auth.ts               (Login, logout, me, csrf API methods)
    │   │   ├── products.ts           (Typed signatures for Sprint 3B)
    │   │   ├── categories.ts         (Typed signatures for Sprint 3B)
    │   │   ├── pricing.ts            (Typed signatures for Sprint 3B)
    │   │   ├── orders.ts             (Typed signatures for Sprint 3C)
    │   │   ├── customers.ts          (Typed signatures for Sprint 3C)
    │   │   ├── promotions.ts         (Typed signatures for Sprint 3D)
    │   │   ├── giveaways.ts          (Typed signatures for Sprint 3D)
    │   │   └── analytics.ts          (Typed signatures for Sprint 3E)
    │   ├── queryClient.ts            (TanStack Query configured with safe default stale times)
    │   └── utils.ts                  (clsx/twMerge class utility, formatters)
    └── types/
        ├── api.ts                    (Standard API errors, pagination, response wrappers)
        └── models.ts                 (Exact TypeScript interfaces matching backend OpenAPI)
```

---

## 10. Identified Risks & Guardrails

1. **Cookie Transmission Across Ports (CORS):**
   When frontend runs on `:3000` and backend runs on `:8000`, `fetch` must include `credentials: "include"` for cookies to be sent and received. The API client enforces this centrally.
2. **Backend Rate Limits:**
   Admin login endpoint is limited to 5 requests per minute (`ADMIN_LOGIN_RATE_LIMIT_REQUESTS=5`). The frontend login UI must gracefully handle HTTP `429 Too Many Requests` with a human countdown/retry notification.
3. **No Duplicate Business Logic:**
   - Profitability calculations, pricing rules, and transition checks remain 100% backend-computed.
   - Frontend never evaluates order status transitions or pricing overrides locally; it strictly displays backend responses and allowed action lists.

---

## 11. Invariants — What Must NOT Be Changed

* Python backend files, tests, and Alembic migrations must remain intact.
* `pytest -q` must continue to pass 100% of tests (1189 passed).
* No secrets, database URLs, or `ADMIN_API_KEY` may be placed in the frontend bundle.
* Financial snapshot fields remain strictly read-only.
* Customers remain read-only.
* Promotions remain text-only (no promo codes or checkout discounts).
* Giveaways remain without an admin draw endpoint.

---

**Audit Status:** COMPLETE — READY FOR SPRINT 3A EXECUTION
