# Web Admin Dashboard Command Center

## 1. Overview & Data Sources

The primary Web Admin dashboard (`admin-dashboard/src/app/(dashboard)/dashboard/page.tsx`) provides an executive view of store performance:

```text
+─────────────────────────────────────────────────────────────────────────────+
|                          EXECUTIVE KPI METRIC CARDS                         |
|  [ Gross Revenue: EGP ]  [ Net Revenue: EGP ]  [ Est. Profit: EGP ]         |
|  [ Orders: Fulfilled/Pending ]  [ Customers: Active / New (30d) ]           |
+─────────────────────────────────────────────────────────────────────────────+
                                       │
         ┌─────────────────────────────┴─────────────────────────────┐
         ▼                                                           ▼
[ 30-Day Sales Trend Summary ]                             [ Top Fulfilled Products ]
- Date (UTC)                                               - Product Title
- Daily Orders Count                                       - Units Sold
- Daily Revenue (EGP)                                      - Revenue Generated (EGP)
- Daily Profit (EGP)                                       - Profit Generated (EGP)
```

---

## 2. Executive KPI Cards

| KPI Metric Card | Authoritative Backend Calculation |
| :--- | :--- |
| **Gross Revenue** | `SUM(customer_amount)` for orders in `FULFILLED`, `REFUND_PENDING`, `REFUNDED`. |
| **Net Revenue** | `Gross Revenue - SUM(payment_fee) - SUM(refunds)`. |
| **Estimated Profit** | `SUM(net_profit)` for strictly `OrderStatus.FULFILLED` orders minus refunds. |
| **Total Orders** | Total orders count with sub-badges for `Fulfilled`, `Pending`, and `Cancelled`. |
| **Total Customers** | Total registered users with `Active Buyers` (orders >= 1) and `New 30d` counts. |

---

## 3. Top Fulfilled Products Table

- **Endpoint**: `GET /api/v1/admin/analytics/products?limit=5`.
- **Sorting**: Ranked descending by total revenue generated.
- **Attributes Rendered**:
  - Product display name.
  - Linked category badge.
  - Units sold count.
  - Gross revenue in EGP.
  - Net profit in EGP.
