# Payment Methods & Wallet Integration

## 1. Supported Payment Methods

Subzone integrates with Egyptian electronic cash wallets through Sha7nawy Gate:

| Method Key | Brand Name | Expected Number Prefixes | Min Bound | Max Bound | Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `vf_cash` | Vodafone Cash (فودافون كاش) | `010xxxxxxxx` | 5.00 EGP | 10,000.00 EGP | Primary wallet method in Egypt. |
| `or_cash` | Orange Cash (أورنج كاش) | `012xxxxxxxx` | 5.00 EGP | 10,000.00 EGP | Fully supported. |
| `et_cash` | Etisalat Cash (اتصالات كاش) | `011xxxxxxxx` | 5.00 EGP | 10,000.00 EGP | Fully supported. |

---

## 2. Wallet Number Validation Rules

During interactive checkout, the bot validates customer wallet input before sending payloads to the gateway:

1. **Length & Digits**: Input must be exactly 11 numeric digits (`^\d{11}$`).
2. **National Prefix**: Must start with `01`.
3. **Carrier Matching**:
   - If customer selected `vf_cash`, input should start with `010`.
   - If customer selected `or_cash`, input should start with `012`.
   - If customer selected `et_cash`, input should start with `011`.
   - If there is a mismatch (e.g. customer picked Vodafone Cash but entered `012...`), the bot provides a helpful correction prompt.

---

## 3. Masking & Privacy Enforcement (BR-013)

- The full 11-digit wallet number is passed to `Sha7nawyPaymentProvider.create_payment()` in volatile RAM.
- In `PaymentService.create_payment()`:
  ```python
  wallet_number_last4 = wallet_number[-4:]
  payment = Payment(
      order_id=order.id,
      amount=order.customer_amount,
      wallet_method=method,
      wallet_number_last4=wallet_number_last4,
      ...
  )
  ```
- Any customer screens or admin order detail views render: `Vodafone Cash (***4821)`.
