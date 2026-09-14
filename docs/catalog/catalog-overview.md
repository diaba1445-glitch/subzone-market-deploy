# Catalog Subsystem Overview

## 1. Catalog Architecture & Core Philosophy

The Subzone Catalog Subsystem manages the digital goods lifecycle from external supplier feeds to customer-facing store displays:

```text
+─────────────────────────────────────────────────────────────────────────────+
|                         EXTERNAL SUPPLIER PROVIDERS                         |
|                   - InsightX Store (Provider A, USDT)                       |
|                   - Reseller API (Provider B, USD)                          |
+──────────────────────────────────────┬──────────────────────────────────────+
                                       │
                                       ▼ (Periodic / Manual Sync)
+─────────────────────────────────────────────────────────────────────────────+
|                    DECOUPLED STAGING LAYER (ResourceProduct)                |
|  - Raw external product names, costs, currencies, and availability          |
|  - Strictly isolated from the customer store catalog                        |
+──────────────────────────────────────┬──────────────────────────────────────+
                                       │
                                       ▼ (Change Detection)
+─────────────────────────────────────────────────────────────────────────────+
|                     HUMAN REVIEW QUEUE (CatalogChange)                      |
|  - Proposed updates: NEW_PRODUCT, PRICE_CHANGE, PRODUCT_UPDATE, DISABLE     |
|  - Current data vs Proposed data JSON diffs                                 |
|  - Administrator Approve / Reject workflow                                  |
+──────────────────────────────────────┬──────────────────────────────────────+
                                       │
                                       ▼ (On Approval)
+─────────────────────────────────────────────────────────────────────────────+
|                      OFFICIAL STORE CATALOG (Product)                       |
|  - Presentation: custom_name, display_order, store_visible, custom_emojis   |
|  - Pricing: suggested_price, customer_price_override_egp                    |
|  - Profitability: minimum_profit verification and fee guards                |
|  - Customer Serving: Telegram Store Bot & Telegram Mini App                 |
+─────────────────────────────────────────────────────────────────────────────+
```

---

## 2. Key Design Tenets

1. **Decoupled Approval Boundary**: External supplier API modifications never instantly mutate what customers see or pay. New items and price shifts enter an approval staging pipeline.
2. **Deterministic Sequence (`display_order`)**: Products are ordered within categories using deterministic gaps (10, 20, 30...) to allow frictionless insertion and drag/drop reordering.
3. **Dual Presentation Layers**:
   - `name`: Canonical supplier title (e.g. `ChatGPT Plus 1 Month (Inv)`).
   - `custom_name`: Clean customer-facing override (e.g. `ChatGPT Plus — 1 Month Subscription`).
   - `display_name`: Property returning `custom_name` if present, falling back to `name`.
4. **Availability vs Visibility**:
   - `availability`: Reported automatically by the supplier (is stock physically available?).
   - `store_visible`: Controlled manually by store operators (do we want this product displayed in the store?).
