# Decoupled Catalog Approval System

## 1. The Decoupling Rationale

In standard e-commerce bots, external supplier webhooks or sync jobs directly mutate live product tables. This introduces critical production hazards:
- An unexpected supplier price spike can instantly make customer sales loss-making.
- A supplier typo or rename immediately appears on the customer storefront.
- Temporary supplier unlistings permanently delete local merchandising attributes (custom names, order sequences, emojis).

Subzone eliminates these risks with a **two-tier decoupled architecture**:

```text
[ External Supplier Feed ]
            │
            ▼
[ ResourceProduct (Staging) ]
            │
      (Diff Detection)
            │
            ▼
 [ CatalogChange (Queue) ] ──(Admin Review in Web Dashboard)
            │
     ┌──────┴──────┐
     ▼             ▼
 [ APPROVE ]   [ REJECT ]
     │             │
     ▼             ▼
[ Mutate Product ] [ Discard Proposed Data ]
```

---

## 2. ORM Data Model (`app/models.py:CatalogChange`)

```python
class CatalogChange(Base):
    __tablename__ = "catalog_changes"

    id: Mapped[int] = mapped_column(primary_key=True)
    provider_id: Mapped[int] = mapped_column(ForeignKey("supplier_providers.id"), nullable=False)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"))
    supplier_product_id: Mapped[str] = mapped_column(String(255), nullable=False)

    # change_type: NEW_PRODUCT | PRICE_CHANGE | PRODUCT_UPDATE | PRODUCT_DISABLE | PRODUCT_REMOVE
    change_type: Mapped[str] = mapped_column(String(40), nullable=False)
    # status: PENDING | APPROVED | REJECTED | STALE
    status: Mapped[str] = mapped_column(String(20), default="PENDING", nullable=False)

    current_data: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    proposed_data: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by: Mapped[int | None] = mapped_column(BigInteger)
    review_note: Mapped[str | None] = mapped_column(Text)
```

---

## 3. Change Types & Approval Logic

| Change Type | Trigger Condition | On Approval Effect |
| :--- | :--- | :--- |
| `NEW_PRODUCT` | Supplier reports a new item not present in `products`. | Creates new `Product` row with converted cost and computed `suggested_price`. |
| `PRICE_CHANGE` | Supplier cost increases or decreases. | Updates `supplier_cost`, recomputes `suggested_price`. If override is set, validates margin. |
| `PRODUCT_UPDATE` | Supplier changes description or duration metadata. | Merges `proposed_data` attributes without overwriting operator `custom_name`. |
| `PRODUCT_DISABLE` | Supplier reports product unavailable / out of stock. | Sets `Product.availability = False` (does not alter `store_visible`). |
| `PRODUCT_REMOVE` | Product deleted from supplier API. | Sets `Product.is_active = False` (soft archive). |

---

## 4. Administrative Review Endpoints

- `GET /api/v1/admin/catalog-approvals/count`: Returns count of pending changes for navigation badge.
- `GET /api/v1/admin/catalog-approvals`: Paginated list of changes filtered by `provider_id` or `change_type`.
- `POST /api/v1/admin/catalog-approvals/{id}/approve`: Applies changes to `Product` and marks status `APPROVED`.
- `POST /api/v1/admin/catalog-approvals/{id}/reject`: Marks status `REJECTED` with an optional operational reason note.
- `POST /api/v1/admin/catalog-approvals/batch-approve`: Atomically approves multiple pending changes in one transaction.
