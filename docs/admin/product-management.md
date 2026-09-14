# Product & Catalog Management

## 1. Product Directory Interface (`/products`)

The Product Management module (`admin-dashboard/src/app/(dashboard)/products/page.tsx`) provides complete operational governance over the store catalog:

- **Server-Side Pagination**: Efficient navigation over large catalogs (`page`, `pageSize`).
- **Filters**: Debounced title search, category dropdown filter, provider filter (InsightX vs Reseller), and stock availability toggle.
- **Table Columns**:
  - Presentation Title (`display_name`) with custom name indicator badge.
  - Category badge.
  - Supplier Cost (EGP).
  - Effective Selling Price (with manual override badge).
  - Supplier Availability (`Available` / `Out of Stock`).
  - Store Visibility (`Visible` / `Hidden`).
  - Actions: Edit Metadata, Price Override, Toggle Visibility, Archive.

---

## 2. Product Metadata Editor (`/products/[id]`)

Administrators can customize customer presentation without altering canonical supplier feeds:

1. **Custom Name**: Sets `Product.custom_name` (e.g. replacing `CGPT_PLUS_1M_KEY` with `ChatGPT Plus — 1 Month Key`).
2. **Category Assignment**: Reassigns product to another category.
3. **Description & Delivery Instructions**: Updates markdown instructions sent upon purchase.
4. **Display Duration & Delivery Type**: Labels item as `CDK`, `TEAM_INVITE`, etc.
5. **Separation from Pricing**: Price editing is deliberately excluded from this dialog and redirected to the Pricing Engine to enforce profitability validation.

---

## 3. Product Reordering

- **Endpoint**: `PATCH /api/v1/admin/products/reorder`
- **UI Mechanism**:
  - Allows operators to adjust `Product.display_order` sequence.
  - Automatically preserves gap intervals (10, 20, 30...) to facilitate insertions.
  - Immediately updates the product sequence in both the Telegram bot category menus and the Mini App catalog.
