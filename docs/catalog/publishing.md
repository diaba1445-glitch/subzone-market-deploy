# Catalog Publishing & Merchandising

## 1. Store Visibility Controls

The Subzone catalog decouples **Supplier Stock Availability** from **Operator Merchandising Visibility**:

```text
+-----------------------+     +-----------------------+
|  supplier_cost > 0    |     |  store_visible = True |
|  availability = True  |     |  (Operator Decision)  |
+-----------┬-----------+     +-----------┬-----------+
            │                             │
            └──────────────┬──────────────┘
                           │
                           ▼
             +───────────────────────────+
             | Customer Sees the Product |
             |     Eligible for Buy      |
             +───────────────────────────+
```

### 1.1 In-Chat Visibility Toggles
- `/hideproduct <product_id>`: Sets `Product.store_visible = False`. The product disappears immediately from customer store menus.
- `/showproduct <product_id>`: Sets `Product.store_visible = True`. If supplier stock is available and pricing is profitable, the product reappears.

### 1.2 Web Dashboard Visibility
- Product cards in `/products` provide instant toggles for visibility. Mutations trigger audit logging in `admin_audit_logs`.

---

## 2. Deterministic Display Sequencing (`display_order`)

To eliminate random catalog ordering and avoid shifting product positions, products are sorted via `display_order` ascending, falling back to `id` ascending (`Index("ix_products_display_order", "display_order", "id")`).

### 2.1 Reordering Strategies
1. **Gap Allocation**: When products are imported or initialized, their `display_order` is assigned in multiples of 10 (`10, 20, 30, 40...`).
2. **In-Chat Reorder Tool (`/reorder`)**:
   - Displays a paginated list of products with `⬆️ Move Up` and `⬇️ Move Down` buttons.
   - Swaps `display_order` values between adjacent products.
3. **Web Admin Reorder API**:
   - `PATCH /api/v1/admin/products/reorder`: Accepts `{"items": [{"product_id": 14, "display_order": 10}, {"product_id": 12, "display_order": 20}]}`.
   - Updates positions in a single database transaction.

---

## 3. Mini App Merchandising Overrides

In the Telegram Mini App (`admin-dashboard/src/app/market`), operators can configure merchandising highlights via `Product.product_metadata`:

1. **Today's Pick / Featured Banner (`is_featured`)**:
   - Setting `product_metadata["is_featured"] = True` renders the product in the top hero carousel with a gradient border and "Featured" badge.
2. **Manual Stock Override (`stock_override`)**:
   - If a product has unlimited supplier stock or an operator wishes to create purchase urgency, `product_metadata["stock_override"] = 5` overrides automated capacity calculations on the frontend badge (e.g. "Only 5 Left!").
