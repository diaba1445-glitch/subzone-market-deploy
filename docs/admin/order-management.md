# Order Management & Transitions

## 1. Orders Directory Interface (`/orders`)

The Order Management interface (`admin-dashboard/src/app/(dashboard)/orders/page.tsx`) provides complete oversight of all customer orders:

- **Server-Side Pagination & Sorting**: Allows searching by internal order ID (`SZ-ORD-...`) or customer Telegram user ID.
- **Status Filter**: Dropdown supporting all 12 canonical backend statuses (`PENDING_PAYMENT` through `REFUNDED`).
- **Product & Date Filters**: Filter orders by specific product or ISO date bounds (`date_from`, `date_to`).
- **Table Visuals**:
  - Internal Order ID with click-to-copy.
  - Creation date formatted in UTC.
  - Customer profile link.
  - Product display name and quantity.
  - Customer total in EGP.
  - Color-coded status badge (`success` for `FULFILLED`, `danger` for `FAILED`, `warning` for `FULFILLMENT_REVIEW`, etc.).

---

## 2. Order Detail View (`/orders/[id]`)

Provides a comprehensive operational inspection card:
1. **Customer Summary**: Telegram numeric ID, username, registered date, and lifetime spend.
2. **Product Summary**: Linked product title, quantity, and provider slug.
3. **Buyer Inputs Card (Team Invites)**: Displays customer-supplied details (e.g. email) with security notice.
4. **Sanitized Payment Card**: Gateway transaction ID, carrier wallet method, and masked wallet number (`***1234`).
5. **Supplier Fulfillment Card**: External supplier order ID, delivery codes, and status.
6. **Immutable Financial Snapshot**:
   - Customer Price (EGP)
   - Supplier Cost (EGP)
   - Gateway Fee (EGP)
   - Risk Reserve (EGP)
   - Net Profit (EGP)

---

## 3. Order State Transitions (`OrderTransitionDialog.tsx`)

Administrators can manually transition order statuses when operational intervention is required:

```mermaid
sequenceDiagram
    actor Admin as Administrator
    participant UI as OrderTransitionDialog
    participant API as PATCH /api/v1/admin/orders/{id}
    participant SM as State Machine Guard
    participant DB as Relational Database

    Admin->>UI: Selects Target Status (from allowed_transitions)
    Admin->>UI: Types Mandatory Reason (e.g. "Customer requested carrier change")
    
    alt Target is FAILED
        Admin->>UI: Types Failure Note
    end
    
    UI->>API: PATCH /orders/{id} {status, reason, failure_note}
    API->>SM: validate_transition(current_status, target_status)
    
    alt Transition Permitted
        SM-->>API: OK
        API->>DB: Update Order.status & Record AdminAuditLog
        API-->>UI: Return updated Order detail
    else Transition Prohibited (or concurrent status change)
        SM-->>API: InvalidTransition
        API-->>UI: HTTP 409 Conflict
        UI->>UI: Refetches latest state & warns Admin
    end
```

### Safety Features
- **Strict Transition Allowlists**: Only transitions allowed by `ALLOWED_TRANSITIONS` are displayed in the dropdown.
- **Mandatory Non-Empty Reason**: The confirmation button remains disabled until a trimmed reason string is entered.
- **409 Conflict Recovery**: If an order status changed concurrently (e.g. webhook arrived while admin was viewing the dialog), the UI captures the 409 conflict, refetches the latest order state, and notifies the admin.
