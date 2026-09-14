# Authorization & Role-Based Access Control (RBAC)

This document specifies the authorization architecture, permission hierarchies, role definitions, and access control enforcement in Subzone Market.

---

## 1. Role-Based Access Control (RBAC) Hierarchy

Subzone enforces a multi-tiered authorization model distinguishing between public customers, support personnel, standard store administrators, and superadministrators.

```mermaid
graph TD
    Superadmin[Superadmin] -->|Inherits all permissions| Admin[Admin]
    Admin -->|Catalog, Orders, Promos, Broadcasts| SupportAgent[Support Agent]
    SupportAgent -->|Ticket Relay, Customer Communication| Customer[Customer]
    
    subgraph Admin Domain
        Superadmin
        Admin
    end
    
    subgraph Support Domain
        SupportAgent
    end
    
    subgraph Public Domain
        Customer
    end
```

---

## 2. Role Definitions & Permissions Matrix

| Resource / Capability | Public Customer | Support Agent | Store Admin | Superadmin |
| :--- | :---: | :---: | :---: | :---: |
| **View Public Catalog & Products** | Yes | Yes | Yes | Yes |
| **Initiate Checkout & Pay** | Yes | Yes | Yes | Yes |
| **View Personal Orders & Keys** | Yes (Own only) | Yes (Own only) | Yes (All) | Yes (All) |
| **Reply to Customer Support Tickets** | No | Yes | Yes | Yes |
| **Close Support Tickets (`/close`)** | No | Yes | Yes | Yes |
| **Trigger Supplier Sync (`/sync`)** | No | No | Yes | Yes |
| **Edit Products, Categories & Prices** | No | No | Yes | Yes |
| **Approve Catalog Changes** | No | No | Yes | Yes |
| **Create & Send Broadcast Messages** | No | No | Yes | Yes |
| **Manage Promo Codes & Raffles** | No | No | Yes | Yes |
| **Manage Payment & Pricing Settings**| No | No | No | **Yes** |
| **Create / Deactivate Admin Users** | No | No | No | **Yes** |
| **Generate Service API Keys** | No | No | No | **Yes** |

---

## 3. Server-Side Enforcement Mechanisms

Authorization is enforced declaratively using FastAPI dependency injection in [app/admin_dependencies.py](file:///d:/subzone_market/app/admin_dependencies.py):

### 3.1 Standard Admin Guard (`require_admin`)
```python
require_admin = Annotated[AdminUser, Depends(get_current_admin)]
```
- Validates that the request has an active session cookie or valid API key.
- Asserts `admin_user.is_active is True`.
- Injects the authenticated `AdminUser` into the route handler.

### 3.2 Superadmin Guard (`require_superadmin`)
```python
async def require_superadmin(
    admin: AdminUser = Depends(get_current_admin),
) -> AdminUser:
    if admin.role != "superadmin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Superadmin role required",
        )
    return admin
```
- Strictly enforced on all user-management endpoints (`/api/v1/admin/users/*`) and financial configuration modifications.

### 3.3 Telegram In-Chat Permission Guards
In-chat Telegram interactions evaluate user authorization against configured ID sets:
- **Store Administration:** Asserts `update.effective_user.id in settings.admin_telegram_ids`. Non-admins receiving admin messages receive an immediate silent drop or rejection.
- **Support Operations:** Asserts `update.effective_user.id in settings.effective_support_admin_ids()`. Allows dedicated support agents to reply to tickets without exposing store administration commands.

---

## 4. Cross-Site Request Forgery (CSRF) Protection

All state-mutating requests (`POST`, `PUT`, `PATCH`, `DELETE`) arriving from browser clients using session cookies must pass Double-Submit Cookie CSRF validation:

1. **Origin Verification:** Inspects the `Origin` header against `settings.get_cors_allowed_origins()`. Cross-origin browser requests from unauthorized domains are rejected with `403 Forbidden`.
2. **Double-Submit Token Match:** The client must read the random token from cookie `subzone_csrf_token` and transmit it back in the `X-CSRF-Token` HTTP header.
3. **Timing-Safe Equality:** Evaluated using `hmac.compare_digest(csrf_cookie, csrf_header)`.
