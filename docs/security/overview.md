# Security Architecture & Defense-in-Depth Overview

This document presents the overarching security architecture of the Subzone Market platform, detailing trust boundaries, threat mitigation strategies, authentication tiers, and operational security controls.

---

## 1. Security Philosophy & Defense-in-Depth

Subzone Market operates at the intersection of public messaging networks (Telegram), external financial processors (Sha7nawy), wholesale suppliers (InsightX, Reseller API), and web administrative consoles. The system enforces strict defense-in-depth principles:

1. **Zero Implicit Trust:** No request is trusted based on network proximity alone. All endpoints require cryptographic authentication, explicit origin validation, or signature verification.
2. **Server-Authoritative Enforcement:** Frontend clients (Telegram Mini App, Next.js Admin Dashboard) are treated as untrusted rendering layers. All financial totals, currency conversions, role privileges, and stock allocations are strictly computed and enforced server-side.
3. **Fail-Closed Execution:** Unconfigured operational constants (e.g. gateway fees, exchange rates) or unreachable wholesale supplier wallets automatically halt purchasing workflows rather than defaulting to unsafe states.
4. **Secret Minimization & Redaction:** Sensitive credentials (bot tokens, API secrets, private customer numbers) are never stored in client bundles, never logged in plaintext, and never reflected in customer-facing error envelopes.

---

## 2. Trust Zones & Boundary Map

```mermaid
flowchart TB
    subgraph Public Internet
        Customer[Telegram Store Bot User]
        MiniApp[Telegram Mini App Browser]
        Sha7nawyGW[Payment Gateway Servers]
    end

    subgraph Administrative Domain
        AdminUser[Store Administrator]
        NextDashboard[Next.js Admin Dashboard]
        AdminChat[Telegram Admin In-Chat]
    end

    subgraph Subzone Application Core
        ReverseProxy[Nginx / Cloudflare Ingress]
        FastAPI[FastAPI Backend Engine]
        WorkerPool[Asyncio Background Workers]
        Database[(PostgreSQL / SQLite Storage)]
    end

    subgraph Wholesale Suppliers
        ProviderA[InsightX Supplier API]
        ProviderB[Reseller API Supplier]
    end

    Customer -->|Telegram Bot API (Encrypted)| FastAPI
    MiniApp -->|JWT Bearer + HTTPS| FastAPI
    Sha7nawyGW -->|Webhook + HMAC-SHA256| FastAPI
    
    AdminUser -->|HTTPS| NextDashboard
    NextDashboard -->|HttpOnly Cookie + CSRF| FastAPI
    AdminChat -->|One-Time Login Ticket| FastAPI
    
    FastAPI --> Database
    WorkerPool --> Database
    FastAPI -->|Authenticated Outbound HTTPS| ProviderA
    FastAPI -->|Authenticated Outbound HTTPS| ProviderB
    FastAPI -->|Outbound Active Verification| Sha7nawyGW
```

---

## 3. Defense-in-Depth Security Matrix

| Layer | Threat | Mitigation Mechanism | Code Reference |
| :--- | :--- | :--- | :--- |
| **Edge / Network** | DoS, Brute-force attacks | Tiered sliding-window rate limiters; Nginx reverse proxy; TLS termination | [app/security.py](file:///d:/subzone_market/app/security.py) |
| **Web Admin Auth** | Credential stuffing, Session hijacking | Bcrypt password hashing; HttpOnly SameSite session cookies; active session invalidation | [app/services/admin_auth.py](file:///d:/subzone_market/app/services/admin_auth.py) |
| **Web Admin CSRF** | Cross-Site Request Forgery | Double-Submit Cookie pattern (`subzone_csrf_token` + `X-CSRF-Token`) + Origin header validation | [app/admin_dependencies.py](file:///d:/subzone_market/app/admin_dependencies.py) |
| **In-Chat Admin** | Unauthorized command execution | Telegram User ID allowlist (`ADMIN_TELEGRAM_IDS`); single-use login ticket protocol (90s TTL) | [app/telegram.py](file:///d:/subzone_market/app/telegram.py) |
| **Service Auth** | Machine-to-machine abuse | `ADMIN_API_KEY` header verification with `hmac.compare_digest` to prevent timing attacks | [app/admin_dependencies.py](file:///d:/subzone_market/app/admin_dependencies.py) |
| **Customer Mini App**| Unauthorized order manipulation | HMAC-SHA256 signed Customer JWT containing customer Telegram ID | [app/customer_api.py](file:///d:/subzone_market/app/customer_api.py) |
| **Webhooks** | Spoofed payment callbacks | HMAC-SHA256 signature verification + active outbound HTTP status query to gateway | [app/api.py](file:///d:/subzone_market/app/api.py) |
| **Fulfillment** | Race conditions & duplicate keys | Threading locks per order ID; DB transaction isolation; single-use CDK consumption | [app/jobs.py](file:///d:/subzone_market/app/jobs.py) |
| **Logging & Audit**| Credential & PII leaks | Custom `JsonFormatter` with automated regex and dictionary key redaction (`[REDACTED]`) | [app/logging_config.py](file:///d:/subzone_market/app/logging_config.py) |

---

## 4. Security Governance & Invariants

Subzone adheres to core security invariants:
- **BR-001 (Server-Authoritative Pricing):** No client-supplied price or total is ever accepted.
- **BR-015 (Double-Submit CSRF):** All state-modifying admin REST requests require matching cookie and header tokens.
- **BR-018 (Service Account Isolation):** Browser session cookies are strictly rejected on service-to-service automation endpoints.
- **BR-025 (PII Redaction):** Customer phone numbers, wallet numbers, and Telegram authentication tokens must never be logged in raw form.
