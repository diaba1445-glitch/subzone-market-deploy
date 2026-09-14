# Business Rules Registry

This registry documents all core business invariants, operational constraints, and domain policies enforced across the Subzone codebase.

---

## 1. Catalog & Pricing Domain

### BR-001: Customer Catalog Eligibility
- **Description**: A product may appear in the customer-facing catalog and be eligible for purchase **only** when all of the following conditions are simultaneously met:
  1. `Product.is_active == True` (Product is not archived/soft-deleted).
  2. `Product.store_visible == True` (Operator has not hidden the product).
  3. `Product.availability == True` (Supplier has reported the product in stock).
  4. `actual_profit >= min_profit` (Product price satisfies minimum profitability).
  5. `supplier_cost > 0` and currency exchange rate is configured and positive.
- **Code Location**: `app/services/catalog.py:list_saleable_products()`, `app/customer_api.py:448-520`.
- **Entities Involved**: `Product`, `Category`, `PricingSettings`.
- **Consequences**: If any condition fails, the product is hidden or marked "Out of Stock" in the customer store.
- **Related Workflows**: Catalog browsing, checkout validation.

---

### BR-002: Decoupled Supplier Resource Ingestion
- **Description**: Background supplier catalog synchronization MUST NEVER modify customer-facing `Product` records directly. External feeds are ingested into `ResourceProduct` staging records. Any detected changes (price change, metadata update, new product, removal) must generate a `CatalogChange` record in `PENDING` status for administrator review.
- **Code Location**: `app/services/catalog.py:sync()`, `app/services/catalog_approval_service.py:stage_changes()`.
- **Entities Involved**: `ResourceProduct`, `CatalogChange`, `Product`.
- **Consequences**: Supplier price increases or catalog changes cannot alter the live store without human verification.
- **Related Workflows**: Multi-provider catalog sync, Admin catalog approval.

---

### BR-003: Server-Computed Financial Immutability
- **Description**: The frontend and Telegram clients must never compute order totals, profits, or fees. At the exact moment an `Order` is created, the system captures an immutable snapshot:
  - `supplier_cost_usdt`, `exchange_rate_snapshot`, `supplier_cost_egp`, `customer_price_egp`, `gateway_fee_egp`, `risk_reserve_egp`, `profit_egp`.
  Historical reporting and financial ledgers must read exclusively from these columns. Future pricing rule or exchange rate changes MUST NEVER alter existing orders.
- **Code Location**: `app/models.py:325-336`, `app/services/orders.py:create_order()`, `app/pricing.py:calculate_profit()`.
- **Entities Involved**: `Order`, `CheckoutSession`, `PricingRule`.
- **Consequences**: Store historical revenue, cost, and net profit figures remain 100% stable over time.
- **Related Workflows**: Checkout completion, financial analytics, sales export.

---

### BR-004: Minimum Profit Guard
- **Description**: No product may be sold at a net profit below `min_profit_egp` (configured in `PricingSettings` or `.env`). An administrator price override (`customer_price_override_egp`) that falls below `supplier_cost + payment_fee + risk_reserve + min_profit` is strictly rejected with an error.
- **Code Location**: `app/pricing.py:calculate_price()`, `app/services/catalog.py:set_price_override()`.
- **Entities Involved**: `Product`, `PricingSettings`.
- **Consequences**: Prevents accidental loss-making pricing configurations.
- **Related Workflows**: Pricing override editing, catalog sync validation.

---

### BR-005: Fail-Closed Estimated Gateway Fee Guard
- **Description**: The Sha7nawy payment gateway does not publish an official programmatic fee breakdown. If `gateway_fee_fail_closed=True` (the system default) and `payment_gateway_fee_percent == 0`, the fee is treated as `UNKNOWN` rather than `ZERO`. Products that depend on an unknown gateway fee are blocked from customer checkout.
- **Code Location**: `app/config.py:108`, `app/pricing.py:is_gateway_fee_configured()`.
- **Entities Involved**: `Settings`, `Product`.
- **Consequences**: Prevents sales when the gateway operational fee has not been configured by the operator.
- **Related Workflows**: Store checkout, catalog sync.

---

### BR-006: Gateway Minimum Transaction Floor
- **Description**: The payment gateway enforces a transaction minimum floor (default: 5.00 EGP). The customer price must be `MAX(gateway_minimum_price_egp, minimum_profitable_price)`.
- **Code Location**: `app/pricing.py:calculate_price()`.
- **Entities Involved**: `Product`, `Order`.
- **Consequences**: No order can be submitted to the payment gateway below the minimum accepted amount.
- **Related Workflows**: Product price calculation, checkout initialization.

---

### BR-007: Multi-Provider Product Isolation
- **Description**: Products from different supplier providers are strictly independent records, even if their external product IDs overlap. The database enforces a composite unique constraint `UniqueConstraint("provider_id", "supplier_product_id")`.
- **Code Location**: `app/models.py:84`, `migrations/versions/0010_product_provider_fk.py`.
- **Entities Involved**: `Product`, `Provider`.
- **Consequences**: Adding a new supplier provider cannot overwrite or collide with existing catalog items.
- **Related Workflows**: Catalog sync, order fulfillment routing.

---

## 2. Orders & Payments Domain

### BR-008: Mandatory Payment Before Fulfillment
- **Description**: An order MUST NEVER be submitted to an external supplier API for fulfillment until its status reaches `PAYMENT_CONFIRMED`.
- **Code Location**: `app/state_machine.py:ALLOWED_TRANSITIONS`, `app/services/fulfillment.py:fulfill_order()`.
- **Entities Involved**: `Order`, `Payment`, `SupplierOrder`.
- **Consequences**: Eliminates the risk of unpaid supplier balance consumption.
- **Related Workflows**: Webhook processing, status polling, fulfillment dispatch.

---

### BR-009: Preflight Supplier Balance Check
- **Description**: Before a customer is presented with payment transfer instructions, the system checks whether the supplier balance is sufficient to fulfill the requested quantity (`preflight_supplier_balance_check=True`). If the balance is insufficient, checkout fails closed with a safe user message.
- **Code Location**: `app/services/orders.py:start_checkout()`, `app/config.py:96-97`.
- **Entities Involved**: `CheckoutSession`, `SupplierProvider`.
- **Consequences**: Customers do not pay for products that the store cannot immediately fulfill.
- **Related Workflows**: Customer checkout initiation.

---

### BR-010: Idempotent Payment Webhook Processing
- **Description**: Payment webhook events must be recorded in `PaymentEvent` with a unique `event_id`. Duplicate webhook deliveries with the same `event_id` are detected and ignored without repeating fulfillment side effects.
- **Code Location**: `app/models.py:391`, `app/services/payments.py:process_webhook()`.
- **Entities Involved**: `PaymentEvent`, `Payment`, `Order`.
- **Consequences**: Gateway retries cannot trigger double-fulfillment.
- **Related Workflows**: Webhook ingestion.

---

### BR-011: Status-Verified Payment Confirmation
- **Description**: Incoming payment claims must be verified by making an authenticated HTTP request to `GET /api/payment/info/{transaction_id}` using `PAYMENT_GATEWAY_SECRET_KEY`. The payment is confirmed only if the gateway responds with status `completed` and the verified amount matches the order total.
- **Code Location**: `app/services/payments.py:verify_transaction_status()`.
- **Entities Involved**: `Payment`, `Order`.
- **Consequences**: Prevents forged or spoofed webhook payloads from marking orders as paid.
- **Related Workflows**: Payment webhook, periodic payment confirmation polling.

---

### BR-012: Deterministic Checkout Session Locking
- **Description**: A customer may have only ONE active `CheckoutSession` at any given time. Starting a new checkout, changing quantity, or executing a navigation command (`/start`, `/store`, `/orders`, etc.) automatically abandons and expires previous active checkout sessions.
- **Code Location**: `app/telegram.py:_abandon_active_checkout_session()`, `app/services/orders.py:start_checkout()`.
- **Entities Involved**: `CheckoutSession`.
- **Consequences**: Prevents race conditions and multiple phantom orders from rapid clicking.
- **Related Workflows**: Checkout, bot navigation.

---

### BR-013: Payment Method & Number Redaction
- **Description**: The customer's full mobile wallet number must be kept in volatile memory only during payment creation. The database persists only the last 4 digits (`Payment.wallet_number_last4`).
- **Code Location**: `app/models.py:379`, `app/services/payments.py:create_payment()`.
- **Entities Involved**: `Payment`.
- **Consequences**: Customer phone numbers are protected from database dump leaks.
- **Related Workflows**: Payment creation, order audit display.

---

### BR-014: Delivery Code Confidentiality
- **Description**: Digital activation codes (`codes[]`) returned by supplier APIs must NEVER be written to application logs, console stdout, error payloads, or admin summary lists. Codes must be delivered exclusively to the buyer's private Telegram chat or authenticated Mini App session.
- **Code Location**: `app/services/fulfillment.py:_build_delivery_message()`, `app/customer_api.py:766-820`.
- **Entities Involved**: `SupplierOrder`, `Order`.
- **Consequences**: Prevents code theft or credential exposure in logs or admin screens.
- **Related Workflows**: Order fulfillment, customer order lookup.

---

### BR-015: Sequential Team Invite Input Validation
- **Description**: Products designated as `is_team_invite` require customer-supplied details (e.g. `email`, `existing_password`). Inputs must be collected sequentially and validated against schema constraints (`InputCollectorService`) before payment method selection is allowed.
- **Code Location**: `app/services/input_collector.py`, `app/telegram.py:_handle_input_field_text()`.
- **Entities Involved**: `CheckoutSession`, `Order`.
- **Consequences**: Guarantees supplier APIs receive valid parameters at fulfillment time.
- **Related Workflows**: Team invite checkout.

---

## 3. Promotions, Giveaways & Campaigns Domain

### BR-016: Promo Code Single-Use Limit
- **Description**: Promo codes with `max_uses_per_user` (default: 1) cannot be reused by the same customer. The discount service checks historical redemptions in `PromoCodeUsage` before applying the voucher.
- **Code Location**: `app/services/promocode_service.py:validate_code()`.
- **Entities Involved**: `PromoCode`, `PromoCodeUsage`, `User`.
- **Consequences**: Customers cannot repeatedly exploit introductory or one-time promotional codes.
- **Related Workflows**: Promo code validation, checkout.

---

### BR-017: Promo Code Below-Cost Protection
- **Description**: Unless explicitly flagged with `allow_below_cost == True`, applying a promo code cannot reduce the customer order total below the supplier cost (`customer_amount >= supplier_cost`).
- **Code Location**: `app/services/promocode_service.py:calculate_discount()`.
- **Entities Involved**: `PromoCode`, `Order`, `Product`.
- **Consequences**: Protects the store from negative-margin coupon exploits.
- **Related Workflows**: Checkout discount calculation.

---

### BR-018: Cryptographically Pre-Selected Giveaway Tickets
- **Description**: Winning tickets in instant-win giveaways (`GiveawayTicket.is_winner`) are cryptographically generated and committed upon giveaway creation using `secrets.SystemRandom`. The system strictly prohibits manual winner selection, ticket regeneration, or draw rerolls.
- **Code Location**: `app/services/giveaway_service.py:create_giveaway()`, `app/admin/giveaways.py`.
- **Entities Involved**: `Giveaway`, `GiveawayTicket`.
- **Consequences**: Operator bias is mathematically eliminated; giveaway fairness is tamper-proof.
- **Related Workflows**: Giveaway creation, ticket picking.

---

### BR-019: CSPRNG-SHA256 Commit-Reveal Raffle Integrity
- **Description**: Promotional campaign raffles must execute a two-stage cryptographic commit-reveal protocol:
  1. **Commit**: Cumulative ticket intervals are frozen and hashed into `CampaignDrawSnapshot.snapshot_hash` (SHA-256).
  2. **Draw**: Random seeds are generated via CSPRNG, and winners are selected deterministically from the snapshot.
  3. **Reveal**: Secret seeds are published in `CampaignDraw.revealed_secret` post-draw for independent verification.
- **Code Location**: `app/services/campaign_service.py:execute_draw()`, `app/models.py:1241-1285`.
- **Entities Involved**: `Campaign`, `CampaignDrawSnapshot`, `CampaignDraw`, `CampaignWinner`.
- **Consequences**: Total transparency and auditability for marketing campaign raffles.
- **Related Workflows**: Campaign drawing.

---

### BR-020: Referral Anti-Fraud Device & Phone Matching
- **Description**: If `anti_fraud_same_phone == True`, a referee cannot be referred by a user who shares the same phone number or identity attributes.
- **Code Location**: `app/services/referral_service.py:register_referral()`.
- **Entities Involved**: `ReferralSettings`, `Referral`, `User`.
- **Consequences**: Self-referral abuse is blocked.
- **Related Workflows**: Referral link registration (`/start ref_...`).

---

### BR-021: Referral Tier-1 Daily Chance Cap
- **Description**: A referrer can earn at most `tier1_daily_cap` (default: 3) instant lucky boxes per calendar day from friend joins.
- **Code Location**: `app/services/referral_service.py:grant_tier1_reward()`.
- **Entities Involved**: `ReferralSettings`, `ReferralChance`.
- **Consequences**: Mitigates automated bot join farming.
- **Related Workflows**: Referral join event.

---

## 4. Administration & Operations Domain

### BR-022: Protected Category Deletion
- **Description**: An administrator cannot delete a category that contains associated products (`products_count > 0`). The API rejects the deletion with `409 Conflict`.
- **Code Location**: `app/admin/categories.py:delete_category()`.
- **Entities Involved**: `Category`, `Product`.
- **Consequences**: Prevents orphaned products with broken category links.
- **Related Workflows**: Admin category management.

---

### BR-023: Mandatory Audit Logging for Admin State Mutations
- **Description**: All administrative actions (price overrides, category edits, order status transitions, giveaway lifecycle changes) must produce an immutable audit log entry in `AdminAuditLog` recording the admin user ID, action, resource type, resource ID, IP address, and payload diff.
- **Code Location**: `app/services/admin_audit.py:log_admin_audit()`.
- **Entities Involved**: `AdminAuditLog`, `AdminUser`.
- **Consequences**: Full traceability and compliance for store operations.
- **Related Workflows**: All Web Admin mutations.

---

### BR-024: Order Transition Reason Requirement
- **Description**: When an administrator manually transitions an order's status via the Web Admin Dashboard, a non-empty `reason` string is mandatory. If transitioning to `FAILED`, an explicit failure note is recorded.
- **Code Location**: `app/admin/orders.py:patch_order()`, `admin-dashboard/src/components/orders/OrderTransitionDialog.tsx`.
- **Entities Involved**: `Order`, `AuditLog`.
- **Consequences**: No unexplained manual interventions on customer orders.
- **Related Workflows**: Manual order status override.

---

### BR-025: Sales Report Export Date Bound
- **Description**: The Excel sales report generator strictly caps query date ranges to a maximum of 366 days (`MAX_ANALYTICS_DAYS`). Requests exceeding 366 days are rejected with a 400 validation error.
- **Code Location**: `app/services/export_service.py`, `app/admin/analytics.py`.
- **Entities Involved**: `Order`.
- **Consequences**: Protects the database and memory from unbounded large-table exports.
- **Related Workflows**: Sales report export, analytics.
