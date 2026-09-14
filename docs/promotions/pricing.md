# Pricing Engine & Profit Calculation

## 1. Canonical Pricing Formula (`app/pricing.py`)

Subzone enforces a multi-component mathematical pricing model designed to protect store margins against currency volatility and transaction fees:

```text
1. Currency Conversion:
   supplier_cost_egp = supplier_cost_usdt × exchange_rate

2. Desired Margin:
   desired_margin = supplier_cost_egp × default_markup_percent / 100

3. Subtotal (Before Fee):
   subtotal = supplier_cost_egp + desired_margin + risk_reserve_egp

4. Estimated Gateway Fee:
   gateway_fee_egp = subtotal × estimated_gateway_fee_percent / 100

5. Minimum Profitable Price:
   minimum_profitable_price = subtotal + gateway_fee_egp

6. Customer Price Floor:
   suggested_price = MAX(gateway_minimum_price_egp, minimum_profitable_price)

7. Profit Validation Guard:
   profit = final_price - supplier_cost_egp - gateway_fee_egp - risk_reserve_egp
   assert profit >= min_profit_egp
```

---

## 2. Global Pricing Settings (`PricingSettings` Singleton)

Stored in the `pricing_settings` table (always `id = 1`):

| Parameter | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `default_markup_percent` | `Numeric(12, 2)` | `20.00` | Global markup applied to supplier cost. |
| `min_profit_egp` | `Numeric(12, 2)` | `25.00` | Mandatory net profit floor per unit. |
| `estimated_gateway_fee_percent`| `Numeric(12, 2)` | `2.50` | Estimated fee deducted by carrier wallets. |
| `risk_reserve_egp` | `Numeric(12, 2)` | `5.00` | Fixed buffer protecting against currency drift. |

> [!NOTE]
> Modifying `PricingSettings` affects **FUTURE** pricing calculations and catalog synchronizations only. Existing order snapshots in the database are never altered.

---

## 3. The `PriceBreakdown` Data Transfer Object

```python
@dataclass(frozen=True)
class PriceBreakdown:
    supplier_cost: Decimal
    supplier_cost_usdt: Decimal | None
    exchange_rate: Decimal | None
    payment_fee: Decimal
    gateway_fee_type: str            # ACTUAL_GATEWAY_FEE | ESTIMATED_GATEWAY_FEE
    risk_reserve: Decimal
    desired_margin: Decimal
    minimum_profitable_price: Decimal
    customer_price: Decimal
    gateway_minimum: Decimal
    actual_profit: Decimal
    is_profitable: bool
    min_profit_required: Decimal
```

---

## 4. Product-Level Price Overrides

Operators can set a manual price override via `/setprice` or the Web Admin Dashboard:
- Stored in `Product.customer_price_override_egp`.
- If `customer_price_override_egp` is non-null:
  - The pricing engine verifies: `override_price - supplier_cost - fee - reserve >= min_profit`.
  - If profitable, the override price becomes `Product.customer_price`.
  - If unprofitable, the override is rejected.
- If cleared via `/clearprice`, the product reverts to its calculated `suggested_price`.
