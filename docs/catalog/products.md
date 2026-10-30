# Product Entity & Catalog Model

## 1. ORM Model Specification (`app/models.py:Product`)

The `Product` table represents the single source of truth for items displayed and sold in the Subzone store.

### 1.1 Database Columns

| Column | Type | Nullable | Default | Description |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `Integer` | No | PK (Autoincrement) | Internal unique product ID. |
| `provider_id` | `ForeignKey("supplier_providers.id")` | No | `1` (InsightX) | Linked supplier provider (e.g. 1=InsightX, 2=Reseller). |
| `supplier_product_id` | `String(255)` | No | — | Identifier used by the supplier API for this item. |
| `name` | `String(255)` | No | — | Canonical title imported from supplier feed. |
| `custom_name` | `String(255)` | Yes | `NULL` | Operator-defined presentation name for customers. |
| `description` | `Text` | Yes | `NULL` | Product marketing copy and redemption notes. |
| `category_id` | `ForeignKey("categories.id")` | Yes | `NULL` | Parent category; `ON DELETE SET NULL`. |
| `supplier_cost` | `Numeric(12, 2)` | No | — | Supplier cost converted to customer currency (EGP). |
| `customer_price` | `Numeric(12, 2)` | No | — | Effective selling price charged to customers. |
| `suggested_price` | `Numeric(12, 2)` | Yes | `NULL` | Algorithmically computed price (cost + markup + fees). |
| `customer_price_override_egp`| `Numeric(12, 2)` | Yes | `NULL` | Manual price set by admin (takes priority if profitable). |
| `currency` | `String(3)` | No | `"EGP"` | Customer billing currency. |
| `availability` | `Boolean` | No | `True` | Supplier stock availability flag. |
| `store_visible` | `Boolean` | No | `True` | Operator store visibility toggle (independent of stock). |
| `display_order` | `Integer` | No | `0` | Sort sequence within catalog (e.g. 10, 20, 30). |
| `duration` | `String(120)` | Yes | `NULL` | Validity duration (e.g. "1 Month", "1 Year"). |
| `delivery_type` | `String(120)` | Yes | `NULL` | Delivery mechanism (e.g. "CDK", "TEAM_INVITE"). |
| `purchase_mode` | `String(30)` | No | `DIRECT` | `DIRECT` uses checkout and automated delivery; `SUPPORT_ASSISTED` creates a support request. |
| `support_purchase_status` | `String(24)` | No | `AVAILABLE` | Staff-controlled status for support-assisted products. A request also requires the latest provider catalog sync to report the item available; provider wallet balance is ignored. |
| `product_metadata` | `JSON` | No | `{}` | Extensible attributes (custom emoji, required inputs). |
| `is_active` | `Boolean` | No | `True` | Soft deletion status (`False` = archived). |
| `last_synced_at` | `DateTime(UTC)` | Yes | `NULL` | Timestamp of last supplier resource synchronization. |

### 1.2 Table Constraints & Indexes
- `UniqueConstraint("provider_id", "supplier_product_id", name="uq_products_provider_supplier")`: Guarantees isolation across providers while allowing suppliers to have overlapping external IDs.
- `Index("ix_products_active_category", "is_active", "category_id")`: Optimizes customer category queries.
- `Index("ix_products_display_order", "display_order", "id")`: Optimizes catalog sort rendering.

---

## 2. Calculated Properties

```python
@property
def display_name(self) -> str:
    """Effective customer-facing name. Returns custom_name if non-empty, else supplier name."""
    if self.custom_name and self.custom_name.strip():
        return self.custom_name
    return self.name

@property
def broadcast_image_url(self) -> str | None:
    """Image URL for Telegram broadcasts, with banner_url fallback."""
    meta = self.product_metadata or {}
    return meta.get("broadcast_image_url") or meta.get("image_url") or meta.get("banner_url")

@property
def is_featured(self) -> bool:
    """Whether product is highlighted in Mini App Today's Pick slider."""
    meta = self.product_metadata or {}
    return bool(meta.get("is_featured") or meta.get("todays_pick"))

@property
def stock_override(self) -> int | None:
    """Manual stock override for Mini App (None = automatic capacity)."""
    meta = self.product_metadata or {}
    return meta.get("stock_override")
```

### 2.1 Admin Stock Figures

Product cards show two separate quantities for supplier-backed products:

- **Available / Out of Stock** is the quantity currently purchasable after applying provider stock, provider wallet balance, and any admin stock override.
- **Provider bot stock** is the count most recently reported by the provider catalog, independent of wallet balance. For a master product, it is the sum of finite counts reported by its enabled, active supplier routes.

This keeps a product with provider stock but no wallet-funded capacity visibly out of stock for checkout while still showing the stock that the provider currently reports. If the provider does not report a finite count, no numeric provider-stock badge is shown.

---

## 3. Product Operations Lifecycle

### 3.1 Manual Product Creation
Administrators can create non-supplier or custom products directly via the Web Dashboard (`POST /api/v1/admin/products`):
- Assigns `provider_id = 1` or a dedicated custom provider slug.
- Requires initial cost, customer price, category, and delivery instructions.

### 3.2 Product Archiving (Soft Deletion)
- Executing `DELETE /api/v1/admin/products/{id}` sets `is_active = False`.
- Archived products never appear in customer store endpoints or Telegram category menus.
- Historical orders referencing archived products remain fully intact.
