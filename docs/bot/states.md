# Conversational States & Session Lifecycles

## 1. State Architecture

The Store Bot manages short-lived conversational states in memory, backed by database session records for critical transactions.

```text
               User Sends Text Message
                          │
                          ▼
            Does user have active state in:
           - self._admin_states[user_id] ? ──► Handle Admin Input
           - self._user_states[user_id] ?  ──► Handle User Input
           - CheckoutSession in DB ?       ──► Handle Buyer Detail
                          │
                          ▼
            No active state? ──► Render Store Menu
```

---

## 2. Customer Conversational States

### 2.1 `awaiting_wallet_number`
- **Context**: Triggered when a customer selects a wallet method (`vf_cash`, `or_cash`, `et_cash`).
- **Data Payload**: `{"action": "awaiting_wallet_number", "session_id": str, "method": str, "created_at": float}`.
- **Validation**:
  - Validates that the input is an 11-digit Egyptian mobile number starting with `01` (`010`, `011`, `012`, `015`).
  - Matches the selected carrier prefix (e.g. `010` for Vodafone, `012` for Orange, `011` for Etisalat).
- **Exit Action**: Transitions `CheckoutSession` to payment creation, creates `Order` and `Payment`, and clears the in-memory state.

### 2.2 `awaiting_input_field`
- **Context**: Triggered during checkout for `is_team_invite` products requiring buyer details (e.g. email).
- **Data Payload**: Managed authoritatively inside `CheckoutSession.pending_input_field` in the database.
- **Validation**:
  - `InputCollectorService` validates the string against field constraints (email regex, length, etc.).
- **Exit Action**: If more required fields remain, prompts for the next field; if all fields are collected, renders the input confirmation card.

### 2.3 `awaiting_correction_field`
- **Context**: Triggered when a customer opens an order in `FULFILLMENT_REVIEW` to correct rejected details.
- **Validation**: Re-validates the field against schema constraints.
- **Exit Action**: Calls `FulfillmentService.resubmit_input(order_id, corrected_data)` to re-trigger supplier fulfillment.

---

## 3. Administrator Conversational States

### 3.1 `awaiting_broadcast_text`
- **Context**: Initiated via `/broadcast` or Admin Menu.
- **Payload**: `{"action": "awaiting_broadcast_text", "created_at": float}`.
- **Processing**: Captures raw text or formatted HTML, counts total recipients from `User`, and transitions to `broadcast_confirm`.

### 3.2 `broadcast_confirm`
- **Context**: Displays the target audience count and rendered preview.
- **Exit Action**: Pressing "Confirm & Send" executes `_execute_broadcast()`; pressing "Cancel" clears the state.

### 3.3 `awaiting_catmgr_price`
- **Context**: Initiated when an admin clicks "Set Price" on a product card in the Catalog Manager.
- **Payload**: `{"action": "catmgr_price", "product_id": int, "provider_slug": str, "page": int}`.
- **Processing**: Validates decimal number, performs profitability check, updates `Product.customer_price_override_egp`, and re-renders the product detail card.

### 3.4 `awaiting_catmgr_rename`
- **Context**: Initiated when an admin clicks "Rename" on a product card.
- **Processing**: Stores non-empty text into `Product.custom_name` and updates the catalog presentation.

---

## 4. State Invalidation & Safety Rules

1. **Navigation Invalidation Rule**: Any top-level command execution (`/start`, `/store`, `/orders`, `/admin`, etc.) immediately purges lingering in-memory states from both `_admin_states` and `_user_states`.
2. **Checkout Session Abandonment**: Starting a navigation flow or clicking an unrelated menu callback automatically marks the customer's active `CheckoutSession` as expired, preventing accidental resumption of stale transactions.
3. **Session TTL**: `CheckoutSession` records expire automatically after 15 minutes (`expires_at = utc_now() + 15m`).
