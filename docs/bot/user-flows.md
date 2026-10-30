# Telegram Bot User Flows

## 1. Customer Store & Purchase Journey

```text
[ /start or /store ]
        │
        ▼
[ Category Menu ] ──(Select Category)──► [ Paginated Product List ]
                                                      │
                                           (Select Product Card)
                                                      │
                                                      ▼
                                            [ Product Detail View ]
                                            - Title & Custom Emoji
                                            - Description
                                            - Price in EGP
                                            - Stock & Profit check
                                                      │
                                               [ Select Quantity ]
                                                      │
                                                      ▼
                                            [ Buy Button Clicked ]
                                                      │
                                                      ▼
                                       ┌───────────────────────────────┐
                                       │ Product Requires Buyer Input? │
                                       └──────────────┬────────────────┘
                                                      │
                                           YES ◄──────┴──────► NO
                                            │                   │
                                            ▼                   │
                          [ Input Collector Loop ]              │
                          - Prompt for Email                    │
                          - Validate input syntax               │
                          - Customer Confirms Details           │
                                            │                   │
                                            └─────────┬─────────┘
                                                      │
                                                      ▼
                                            [ Choose Wallet Method ]
                                            - Vodafone Cash (vf_cash)
                                            - Orange Cash (or_cash)
                                            - Etisalat Cash (et_cash)
                                                      │
                                                      ▼
                                            [ Enter Wallet Number ]
                                            (Prompt customer for 11 digits)
                                                      │
                                                      ▼
                                         [ Payment Created & Rendered ]
                                         - Target Wallet Number
                                         - Exact Amount in EGP
                                         - Reference ID
                                         - Expiration Countdown
                                                      │
                                            (Customer Transfers Funds)
                                                      │
                                                      ▼
                                      [ Webhook Confirmed / Polled ]
                                                      │
                                                      ▼
                                           [ Instant Digital Delivery ]
                                           - Activation Code (CDK)
                                           - Instructions
                                           - "View Order" Button
```

For a `SUPPORT_ASSISTED` product, the Buy action instead creates a tracked support purchase request, then opens the Support Bot with the request reference. Support confirms availability and the final price, arranges payment, and delivers manually. The automated wallet checkout branch above applies to `DIRECT` products.

---

## 2. Customer Self-Service Journeys

### 2.1 My Orders (`/orders` or `orders` callback)
- Displays paginated list of customer orders with timestamp, product name, quantity, and status badge.
- Clicking an order reveals details:
  - Internal Order ID (`SZ-ORD-...`)
  - Status badge (e.g., `FULFILLED`, `PAYMENT_PENDING`)
  - Total paid
  - Delivery result (activation codes, redemption instructions)
  - "Contact Support" button linking directly to support relay.

### 2.2 Account & Referrals (`/account` or `/referral`)
- Displays customer registration date and lifetime spend.
- Renders customer's unique referral link: `https://t.me/<bot_username>?start=ref_<telegram_user_id>`.
- Displays total referred friends, active lucky box chances, and "Open Lucky Box" button.

### 2.3 Instant Giveaways (`/giveaways`)
- Lists currently active store giveaways.
- Clicking a giveaway shows:
  - Prize product title and image.
  - Win probability and total tickets.
  - "Try My Luck" button to draw a ticket number.
  - Instant outcome modal: Win (creates linked claim) or Loss (with cooldown reminder).

### 2.4 Support Journey (`/support`)
- Sends support instructions and the direct `@username` link to the Support Bot.
- Prompts customer to open a private conversation for direct agent messaging.
- Support-assisted products can be requested only while the admin-controlled sale status is `AVAILABLE`; `SOLD_OUT` products remain visible but cannot be requested.

---

## 3. Admin In-Chat Operational Journeys

### 3.1 Admin Main Menu (`/admin`)
- Accessible only to Telegram user IDs configured in `ADMIN_TELEGRAM_IDS`.
- Renders operational shortcuts:
  - 🖥 **Web Dashboard**: Generates 90s single-use login ticket and launches Mini App.
  - 📦 **Catalog Management**: Provider catalog browser with hide/publish/rename actions.
  - 💰 **Pricing Settings**: Fast view/edit of markup, gateway fee, and risk reserve.
  - 📢 **Broadcast**: Quick announcement broadcast creation.
  - 📊 **Export Sales**: Triggers formatted Excel sales report delivery.

### 3.2 In-Chat Product Price Override (`/setprice <id> <amount>`)
1. Admin issues `/setprice 14 250`.
2. System looks up Product #14 and calculates profitability:
   `profit = 250 - supplier_cost - gateway_fee - risk_reserve`.
3. If `profit >= min_profit`:
   - Commits `customer_price_override_egp = 250.00`.
   - Returns confirmation card showing supplier cost, suggested price, final price, fee, and net profit.
4. If profit is below minimum:
   - Rejects change and displays exact minimum required price.

### 3.3 Product Event Broadcast (`/broadcast`)
1. Admin issues `/broadcast` or selects it from `/admin`.
2. System enters `awaiting_broadcast_text` state.
3. Admin sends announcement copy (text or HTML).
4. System displays full preview with target audience count and "Confirm & Send" button.
5. Upon confirmation, system dispatches message with rate-limiting backoff.
