# Promo Code & Coupon Engine

## 1. ORM Model Specification (`app/models.py:PromoCode`)

```python
class PromoCode(Base):
    __tablename__ = "promocodes"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(String(255))
    
    # reward_type: DISCOUNT | GIVEAWAY_CHANCE | PRODUCT | MESSAGE
    reward_type: Mapped[str] = mapped_column(String(30), default="DISCOUNT")
    giveaway_id: Mapped[int | None] = mapped_column(ForeignKey("giveaways.id", ondelete="SET NULL"))
    giveaway_chance_count: Mapped[int] = mapped_column(Integer, default=1)
    reward_product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"))
    reward_message: Mapped[str | None] = mapped_column(Text)
    exhausted_message: Mapped[str | None] = mapped_column(Text)

    # discount_type: PERCENTAGE | FIXED_AMOUNT
    discount_type: Mapped[str] = mapped_column(String(20), default="FIXED_AMOUNT")
    discount_value: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("0.00"))
    max_discount_amount: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    min_order_amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("0.00"))

    max_uses: Mapped[int | None] = mapped_column(Integer)
    max_uses_per_user: Mapped[int] = mapped_column(Integer, default=1)
    used_count: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    allow_below_cost: Mapped[bool] = mapped_column(Boolean, default=False)

    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    applicable_product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"))
    applicable_category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id"))
```

---

## 2. Reward & Discount Types

### 2.1 Monetary Discount Vouchers (`reward_type = "DISCOUNT"`)
- `FIXED_AMOUNT`: Deducts a flat EGP value (e.g. 50.00 EGP off).
- `PERCENTAGE`: Deducts a percentage (e.g. 10% off), capped by `max_discount_amount` if configured.

### 2.2 Non-Monetary Rewards
- `GIVEAWAY_CHANCE`: Grants `giveaway_chance_count` bonus attempts in a linked giveaway.
- `PRODUCT`: Grants a 100% discount on a specific `reward_product_id`.
- `MESSAGE`: Returns an informational message or secret instructions upon redemption (`/redeem`).

---

## 3. Business Safeguards & Rules

1. **Below-Cost Safeguard (BR-017)**:
   - Unless `allow_below_cost == True`, applying the discount cannot push `customer_amount` below `supplier_cost`. If `discount > (price - cost)`, the discount is clamped to `price - cost`.
2. **Per-User Usage Limit (BR-016)**:
   - Checked against `PromoCodeUsage`. If a customer's prior redemption count `>= max_uses_per_user`, redemption is rejected.
3. **Minimum Order Amount (BR-019)**:
   - If `order.customer_amount < promocode.min_order_amount`, the voucher is rejected with an explanatory message.
4. **Scope Matching**:
   - Vouchers can be restricted to specific products (`applicable_product_id`) or categories (`applicable_category_id`).

---

## 4. Administrative Management (`/api/v1/admin/promocodes`)

- `GET /api/v1/admin/promocodes`: Lists codes with search, status filters, and redemption counts.
- `POST /api/v1/admin/promocodes`: Creates a new promo code.
- `GET /api/v1/admin/promocodes/{id}`: Returns code details and metrics.
- `PUT /api/v1/admin/promocodes/{id}`: Updates limits, dates, or active status.
- `DELETE /api/v1/admin/promocodes/{id}`: Soft-deactivates or deletes code.
- `GET /api/v1/admin/promocodes/{id}/usages`: Returns historical audit ledger of all redemptions with user and order links.
