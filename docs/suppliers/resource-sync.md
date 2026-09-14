# Resource Synchronization & Staging

## 1. ResourceProduct Staging Model (`app/models.py:175-214`)

The `ResourceProduct` table acts as the isolated persistent mirror of external supplier feeds:

```python
class ResourceProduct(Base):
    __tablename__ = "resource_products"
    __table_args__ = (
        UniqueConstraint("provider_id", "supplier_product_id", name="uq_resource_products_provider_supplier"),
        Index("ix_resource_products_provider", "provider_id"),
        Index("ix_resource_products_product_id", "product_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    provider_id: Mapped[int] = mapped_column(ForeignKey("supplier_providers.id"), nullable=False)
    supplier_product_id: Mapped[str] = mapped_column(String(255), nullable=False)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"))

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    category_name: Mapped[str | None] = mapped_column(String(255))
    supplier_cost: Mapped[Decimal] = mapped_column(money, nullable=False)
    supplier_cost_usdt: Mapped[Decimal | None] = mapped_column(money)
    currency: Mapped[str] = mapped_column(String(20), default="EGP")
    raw_cost: Mapped[Decimal] = mapped_column(money, nullable=False)
    availability: Mapped[bool] = mapped_column(Boolean, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    duration: Mapped[str | None] = mapped_column(String(120))
    delivery_type: Mapped[str | None] = mapped_column(String(120))
    raw_metadata: Mapped[dict] = mapped_column(JSON, default=dict)
    last_synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
```

---

## 2. Ingestion & Diff Detection Pipeline

During each catalog synchronization run (`CatalogService.sync()`):

1. **Fetch**: The active provider returns raw product dictionaries.
2. **Currency Conversion**: Raw foreign costs are converted to EGP:
   `supplier_cost_egp = raw_cost * provider_exchange_rate`.
3. **Upsert `ResourceProduct`**:
   - Updates `supplier_cost`, `availability`, `raw_metadata`, and `last_synced_at`.
4. **Compare against Official `Product`**:
   - Queries `Product` with `(provider_id, supplier_product_id)`.
   - **Scenario A (New Item)**: No `Product` exists. Creates a `CatalogChange` with `change_type = "NEW_PRODUCT"`.
   - **Scenario B (Price Change)**: Existing `Product.supplier_cost != ResourceProduct.supplier_cost`. Creates `CatalogChange` with `change_type = "PRICE_CHANGE"`, recording `{"old_cost": ..., "new_cost": ...}`.
   - **Scenario C (Metadata Change)**: Description or duration has changed. Creates `CatalogChange` with `change_type = "PRODUCT_UPDATE"`.
   - **Scenario D (Unlisted/Unavailable)**: Supplier reports `available = False`. Creates `CatalogChange` with `change_type = "PRODUCT_DISABLE"`.
5. **Stale Invalidation**: If an unapproved `CatalogChange` already exists for this product, it is updated or superseded so administrators always review the latest snapshot.
