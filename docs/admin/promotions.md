# Storefront Promotions & Banner Management

## 1. Overview & Interface (`/promotions`)

The Promotions management module (`admin-dashboard/src/app/(dashboard)/promotions/page.tsx`) controls the primary broadcast marketing announcement displayed to customers in the Telegram store (`/offers` or `offers` menu button).

```text
+─────────────────────────────────────────────────────────────────────────────+
|                         STOREFRONT PROMOTIONS ENGINE                        |
+─────────────────────────────────────────────────────────────────────────────+
                                       │
         ┌─────────────────────────────┴─────────────────────────────┐
         ▼                                                           ▼
[ Live Banner Management ]                                [ Telegram Preview Simulator ]
- Active banner text status                               - Interactive dark bubble
- Last updated timestamp (UTC)                            - Accurate markdown styling
- Character count gauge (current / 4000)                  - Telegram timestamp stamp
- "Edit Banner" modal with validation                     - Emoji rendering
- "Revert to Default" confirmation
```

---

## 2. Key Capabilities & Safeguards

### 2.1 Character Count Validation
- The Telegram Bot API limits message bodies to 4,096 characters.
- The promotions editor enforces a strict client-side and server-side character boundary: `len(text) <= 4000`.
- The modal dialog includes an interactive progress gauge turning yellow at 3,500 and red at 3,900 characters.

### 2.2 Live Telegram Bubble Preview
- The dashboard renders a pixel-accurate dark-theme Telegram message simulator.
- Displays the formatted banner text with line breaks, bold headers, and custom emoji styling exactly as customers see it inside Telegram.

### 2.3 Revert to Default Safeguard
- Executing `DELETE /api/v1/admin/promotions` clears custom text from `promotions_settings`.
- Reverts the store to the canonical fallback text:
  `🔥 مرحباً بكم في ساب زون! تابع العروض والخصومات الحصرية هنا...`
- Requires double-confirmation in a modal dialog before resetting.

---

## 3. Domain Distinction Notice

> [!IMPORTANT]
> **Promotions vs Promo Codes**:
> - **Promotions (`/promotions`)**: Manages the public marketing announcement text broadcasted to the entire store.
> - **Promo Codes (`/promocodes`)**: Manages individual discount coupon vouchers and codes redeemable during checkout or via `/redeem`.
