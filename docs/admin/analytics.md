# Financial Analytics & Reporting

## 1. Analytics Interface (`/analytics`)

The Analytics module (`admin-dashboard/src/app/(dashboard)/analytics/page.tsx`) provides executive reporting across financial health, product performance, and customer acquisition.

```text
[ Date Range Selector: 7 Days | 30 Days (Default) | 90 Days | Custom (Max 366d) ]
                                       │
                                       ▼
+─────────────────────────────────────────────────────────────────────────────+
|                          FINANCIAL HEALTH OVERVIEW                          |
|   Gross Revenue: EGP      Net Revenue: EGP      Est. Profit: EGP            |
|   Total Supplier Cost     Payment Fees Paid     Refunds Deducted            |
+─────────────────────────────────────────────────────────────────────────────+
                                       │
         ┌─────────────────────────────┼─────────────────────────────┐
         ▼                             ▼                             ▼
[ Daily Sales Trend Chart ]   [ Top 20 Products Table ]   [ Customer Acquisition ]
- Interactive SVG Bars        - Units sold rank           - Acquisition velocity
- Daily Revenue & Profit      - Revenue contribution      - Repeat buyer ratio
- Hover tooltips & ledger     - Margin per item           - Active cohort metrics
```

---

## 2. Server-Authoritative Aggregations

> [!CRITICAL]
> **Strict Zero-Recalculation Rule**:
> The Next.js frontend performs strictly zero financial calculations. All sums, profit calculations, and fee deductions are computed directly in the database via SQLAlchemy and returned as final values.

### 2.1 Backend Metric Endpoints (`app/admin/analytics.py`)

| Endpoint | Query Parameters | Response Payload |
| :--- | :--- | :--- |
| `GET /overview` | None (All-time store summary) | `gross_revenue`, `net_revenue`, `estimated_profit`, `total_orders`, `total_customers`. |
| `GET /sales` | `date_from`, `date_to` (ISO dates, max 366d) | List of daily records: `date`, `order_count`, `revenue`, `profit`, `supplier_cost`, `gateway_fees`. |
| `GET /products` | `limit: int` (Default: 20) | Top products ranked by fulfilled revenue with unit counts and profit totals. |
| `GET /customers`| `date_from`, `date_to` | New customer cohorts, active buyers count, and repeat purchase ratios. |

---

## 3. Date Range Bounds & Guardrails (BR-025)

- To prevent unbounded query scans and database memory exhaustion:
  - Custom date ranges are validated against `MAX_ANALYTICS_DAYS = 366`.
  - If `(date_to - date_from).days > 366`, the API rejects the request with `422 Unprocessable Entity`.
