# Phase 8 — Customer Economy Experience & Telegram Mini App Integration

## Authoritative Implementation Plan — Revision 1.0.0

**Status:** IMPLEMENTATION CONTRACT — STRICT NO-CODE MODE  
**Target Milestone:** Wallet Economy v2.7 — Phase 8  
**Preceding Milestone:** Phase 7B (Customer EGP Wallet Withdrawals & Manual Admin Payout Governance) — COMPLETE & PRODUCTION APPROVED  
**Architecture Specification Source:** [`docs/architecture/POST_PHASE_7B_ROADMAP.md`](file:///d:/subzone_market/docs/architecture/POST_PHASE_7B_ROADMAP.md) v2.0.0  
**Verified Baseline:** 130 passing tests (26 Phase 7B concurrency/failure-injection, 10 Phase 7B negative reconciliation, 94 Phase 1–7A regression)  
**Author:** Antigravity AI Principal Systems Architect & Security Reviewer  
**Date:** September 2026  

```text
NO PRODUCTION CODE MODIFIED DURING THIS TASK
NO DATABASE MIGRATION CREATED
NO EXISTING TEST MODIFIED
NO PRODUCTION API ALTERED
ZERO REFACTORING APPLIED TO FINANCIAL MUTATION RULES
```

---

## 1. Executive Summary

Phase 8 bridges the gap between the fully verified backend financial engine (Phases 1 through 7B) and the real end-user experience. While the backend possesses immutable wallet accounting, dedicated ticket ledgers, CSPRNG Luck Events, and a manual payout governance pipeline, the Next.js Telegram Mini App currently lacks customer UI for withdrawals, Luck Events, and ticket ledgers. Furthermore, withdrawal outbox notifications remain dormant in [`notification_deliveries`](file:///d:/subzone_market/app/models.py#L496) without an active delivery loop in [`app/jobs.py`](file:///d:/subzone_market/app/jobs.py).

Phase 8 executes **two decoupled, non-overlapping workstreams**:
1. **Workstream A — Customer Economy Experience**:
   Delivers the full customer-facing frontend inside the Next.js Telegram Mini App ([`admin-dashboard/src/app/market/`](file:///d:/subzone_market/admin-dashboard/src/app/market/)), client SDK methods in [`admin-dashboard/src/lib/api/market.ts`](file:///d:/subzone_market/admin-dashboard/src/lib/api/market.ts), and Telegram Bot economy navigation in [`app/telegram.py`](file:///d:/subzone_market/app/telegram.py).
2. **Workstream B — Withdrawal Notification Delivery**:
   Completes the transactional outbox pipeline by implementing `deliver_pending_withdrawal_notifications()` in [`app/services/withdrawal_notifications.py`](file:///d:/subzone_market/app/services/withdrawal_notifications.py) and registering it within the background periodic job runner in [`app/jobs.py`](file:///d:/subzone_market/app/jobs.py).

> [!IMPORTANT]
> **Zero Financial Core Modification Guarantee**:  
> Phase 8 requires **zero new database tables**, **zero migrations**, **zero column additions**, and **zero alterations to financial mutation rules** (`WalletService`, `TicketService`, `LuckService`, `WithdrawalService`). All operations strictly consume existing, production-approved backend contracts.

---

## 2. Authoritative Baseline

The active repository baseline is frozen and verified:
* **Migration Head**: `0037_withdrawal_requests` ([`migrations/versions/0037_withdrawal_requests.py`](file:///d:/subzone_market/migrations/versions/0037_withdrawal_requests.py)).
* **PostgreSQL Concurrency Suite**: 26/26 PASS ([`tests/test_phase7b_withdrawal_postgres_concurrency.py`](file:///d:/subzone_market/tests/test_phase7b_withdrawal_postgres_concurrency.py)).
* **Negative Reconciliation Suite**: 10/10 PASS ([`tests/test_phase7b_reconciliation_negative_cases.py`](file:///d:/subzone_market/tests/test_phase7b_reconciliation_negative_cases.py)).
* **Phase 1–7A Regression Baseline**: 94/94 PASS across 12 test modules.
* **Total Automated Test Baseline**: **130 passing tests**.
* **Admin Dashboard Build**: `next build` passes cleanly with 0 errors and 0 warnings.
* **Lock Hierarchy**: Strictly ascending 10-rank hierarchy ($1 \to 9$), with `WithdrawalRequest` at Rank 4 and `UserWallet` at Rank 9.

---

## 3. Scope Boundary

```text
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                                   PHASE 8 SCOPE MATRIX                                 │
├────────────────────────────────────────────────────────┬───────────────────────────────┤
│ IN SCOPE                                               │ EXPLICITLY OUT OF SCOPE       │
├────────────────────────────────────────────────────────┼───────────────────────────────┤
│ • Customer Withdrawal Request Modal & Drawer (MiniApp) │ • Automated Disbursement APIs │
│ • Active Withdrawal Status Card & Cancel Flow (MiniApp)│   (Paymob, Fawry, Vodafone)   │
│ • Customer Withdrawal History Table (MiniApp)          │ • Database Schema Migrations  │
│ • Luck Events Arena Grid & Detail View (MiniApp)       │ • Financial Rule Alterations  │
│ • Customer Luck Game Play Modal & Visual Reveal        │ • Classical Double-Entry Redo │
│ • Customer Spendable Ticket Balance & Ledger History   │ • Multi-Item Shopping Cart    │
│ • Legacy Mystery Box UI De-emphasis                    │ • Distributed Job Queue       │
│ • 4-Tab Mini App Bottom Navigation Architecture        │ • Conversational Chat Payout  │
│ • Telegram Bot /wallet, /tickets, /luck commands       │   Entry in Plaintext          │
│ • Enriched /account command with live balances         │ • Exposing Internal Caps      │
│ • Complete Customer API Client SDK (market.ts)         │   (budget_cap, distributed)   │
│ • deliver_pending_withdrawal_notifications() Worker    │ • Modifying Historical Ledger │
│ • Register withdrawal worker in app/jobs.py            │   Rows or Balances            │
└────────────────────────────────────────────────────────┴───────────────────────────────┘
```

---

## 4. Workstream A — Withdrawal UX Specification

### 4.1 Withdrawal Entry Flow
The customer initiates a withdrawal within the Telegram Mini App under the Account / Wallet tab:
1. **Overview Card**: Customer views live **Available Balance** (spendable EGP) and **Locked Balance** (escrowed EGP).
2. **Action Trigger**: Taps `طلب سحب أرباح / Request Withdrawal` button.
3. **Modal Form Open**:
   * If an active withdrawal already exists (`REQUESTED`, `APPROVED`, or `PROCESSING`), the button is replaced by the **Active Withdrawal Status Card** (only 1 active withdrawal permitted).
   * Generates a persistent UUIDv4 `idempotency_key` stored in the component state.
4. **Destination Selection**:
   * Radio group selector:
     - `vodafone_cash`: "فودافون كاش / Vodafone Cash" (Requires 11-digit mobile: `^010\d{8}$`).
     - `instapay`: "إنستاباي / InstaPay" (Requires valid payment handle: `^[\w.-]+@\w+$` or mobile number).
     - `bank_account`: "حساب بنكي / Bank Account" (Requires IBAN: `^EG\d{27}$` and mandatory Beneficiary Name).
5. **Amount Input**:
   * Minimum: 50.00 EGP.
   * Maximum single: 5,000.00 EGP.
   * Rolling 24h limit: 10,000.00 EGP.
   * Quick-fill buttons: `[ 25% | 50% | 75% | Max ]` computed against `available_balance`.
6. **Review & Confirm**:
   * Form summary displays requested amount, selected network, masked destination preview, and notice of the 15-minute post-payout cooldown.
7. **Submission**:
   * Disables submit button with loading spinner (`جاري تقديم الطلب... / Submitting...`).
   * Calls `POST /api/v1/market/me/withdrawals` with payload `{ amount, destination_type, destination_account, beneficiary_name, idempotency_key }`.

### 4.2 Idempotency Contract & Timeout Retries
* **Authoritative Key**: Client generates UUIDv4 `idempotency_key` upon opening the request form.
* **Retry Safety**: In the event of a network timeout, HTTP 504 gateway timeout, or device sleep:
  - The form retains the **exact same UUIDv4 key**.
  - Retrying submission sends the identical key.
  - The backend matches `uq_withdrawal_customer_idempotency`, detects semantic equivalence, and returns the existing withdrawal with `201 Created` without duplicating locked funds.
* **Conflict Handling**: If a 409 Conflict occurs due to key collision with altered parameters, the UI alerts the customer and requests a fresh form initialization.

### 4.3 Client-Side Validation vs Server Authority
Client-side validation assists user input; the server remains authoritative:

| Validation Rule | Client-Side UX Validation | Backend Invariant Enforced | HTTP Response on Violation |
| :--- | :--- | :--- | :---: |
| **Minimum Amount** | `amount >= 50.00` | `InvalidAmountError` (`amount >= 50.00`) | `422 Unprocessable Entity` |
| **Maximum Amount** | `amount <= 5000.00` | `InvalidAmountError` (`amount <= 5000.00`) | `422 Unprocessable Entity` |
| **Balance Solvency** | `amount <= available_balance` | `InsufficientFundsError` (`wallet.balance >= amount`) | `422 Unprocessable Entity` |
| **Daily Rolling Outflow**| Informational warning if `> 10000` | `DailyLimitExceededError` (24h sum $+ \text{amount} \le 10000$) | `422 Unprocessable Entity` |
| **Active Concurrency** | Checks cached active item | `ActiveWithdrawalExistsError` (active count $== 0$) | `422 Unprocessable Entity` |
| **Cooldown Window** | Displays countdown if recent terminal | `CooldownActiveError` ($\ge 15\text{m}$ since `terminal_at`) | `422 Unprocessable Entity` |
| **Destination Pattern** | Regex checks for VF Cash, InstaPay, IBAN | `InvalidDestinationError` (canonical format check) | `422 Unprocessable Entity` |

---

## 5. Withdrawal State Machine UI & Lifecycle

The UI represents the exact server-authoritative withdrawal lifecycle:

```mermaid
stateDiagram-v2
    [*] --> REQUESTED: Customer Submits
    REQUESTED --> APPROVED: Admin Approves
    REQUESTED --> CANCELLED: Customer Cancels
    REQUESTED --> REJECTED: Admin Rejects
    APPROVED --> PROCESSING: Admin Claims Lease & Dispatches
    APPROVED --> REJECTED: Admin Rejects
    PROCESSING --> PAID: External Payout Settled
    PROCESSING --> FAILED: External Payout Failed
    PAID --> [*]: Terminal (Cooldown Starts)
    FAILED --> [*]: Terminal (Cooldown Starts)
    REJECTED --> [*]: Terminal (Cooldown Starts)
    CANCELLED --> [*]: Terminal (No Cooldown)
```

### 5.1 Status Badge & Element Visibility Matrix

| Status | Badge Color & Icon | Cancellation Allowed? | Payout Reference Visible? | Failure Reason Visible? | Admin Claim Timer Visible? |
| :--- | :--- | :---: | :---: | :---: | :---: |
| `REQUESTED` | Amber / Clock (`قيد المراجعة`) | **YES** (Red Cancel Button) | NO | NO | NO |
| `APPROVED` | Blue / CheckCircle (`تمت الموافقة`) | NO | NO | NO | NO |
| `PROCESSING` | Indigo / RefreshCw (`جاري التحويل`) | NO | NO | NO | YES (Internal state) |
| `PAID` | Emerald / CheckCheck (`تم التحويل`) | NO | **YES** (e.g. Bank Ref) | NO | NO |
| `FAILED` | Rose / AlertTriangle (`فشل التحويل`) | NO | NO | **YES** (Safe explanation) | NO |
| `REJECTED` | Slate / XCircle (`مرفوض`) | NO | NO | **YES** (Admin reason) | NO |
| `CANCELLED` | Gray / Ban (`ملغي`) | NO | NO | NO | NO |

### 5.2 Customer Cancellation Action
When status is `REQUESTED`:
1. Customer taps `إلغاء طلب السحب / Cancel Withdrawal`.
2. Displays confirmation modal: "هل أنت متأكد من رغبتك في إلغاء طلب السحب واستعادة الرصيد للمحفظة؟ / Are you sure you want to cancel this withdrawal and restore funds to your wallet?".
3. On confirmation: sends `POST /api/v1/market/me/withdrawals/{id}/cancel`.
4. On success: Haptic feedback `success`, toasts "تم إلغاء الطلب واستعادة الرصيد / Request cancelled, funds restored", and invalidates wallet and withdrawal queries.

---

## 6. Withdrawal History Component

Implemented inside [`admin-dashboard/src/app/market/account/page.tsx`](file:///d:/subzone_market/admin-dashboard/src/app/market/account/page.tsx) as a paginated drawer / tab section:
* **API Consumer**: `GET /api/v1/market/me/withdrawals?page=1&page_size=10`.
* **Columns / Cards**:
  - Internal Reference: e.g. `WD-2026-ABCD1234`.
  - Date: Formatted relative + absolute (`17 Sep 2026, 14:30`).
  - Destination: Masked string (e.g. `010****1234` or `a***@instapay` or `EG...1234 / M***d`).
  - Network: Badge for Vodafone Cash, InstaPay, or Bank Account.
  - Amount: `500.00 EGP` (font-mono).
  - Status Badge: Standardized color badge per Section 5.1.
  - Secondary details toggle: Expands to show External Payout Reference (if `PAID`) or Rejection/Failure reason.
* **Pagination**: Load More button or page stepper with total count.
* **Empty State**: Friendly illustration: "لم تقم بأي عمليات سحب حتى الآن / No withdrawal requests yet".

---

## 7. Workstream A — Dedicated Ticket Ledger Experience

### 7.1 Ticket Balance Display
Rendered prominently in `/market/account` and inside the Luck Arena:
* **API Consumer**: `GET /api/v1/market/me/tickets`.
* **Metrics Card Trio**:
  1. **Available Tickets** (`available_tickets`): Spendable tickets (large gold font).
  2. **Total Earned** (`total_earned`): Lifetime tickets credited via store orders or referrals.
  3. **Total Spent** (`total_spent`): Lifetime tickets burned in Luck Events (derived as `earned - available`).
* **Direct CTA Button**: `🎟️ العب في ساحة الحظ / Play in Luck Arena` directing to `/market/luck`.

### 7.2 Ticket History Ledger
A dedicated drawer / view accessible from the Ticket card:
* **API Consumer**: `GET /api/v1/market/me/tickets/history?limit=20&offset=0`.
* **Row Items**:
  - `ticket_sequence`: Monotonic sequence `#1..N`.
  - `delta`: Signed indicator:
    - Positive (`+2`): Emerald badge for `ORDER_PURCHASE` or `REFERRAL_BONUS`.
    - Negative (`-1`): Rose badge for `LUCK_EVENT_BURN` or `REFUND_CLAWBACK`.
  - `source_type`: Translated label:
    - `ORDER_PURCHASE` $\to$ "شراء من المتجر / Store Purchase"
    - `REFERRAL_BONUS` $\to$ "مكافأة دعوة صديق / Referral Reward"
    - `LUCK_EVENT_BURN` $\to$ "لعب في سحب الحظ / Lucky Draw Attempt"
    - `REFUND_CLAWBACK` $\to$ "استرداد طلب ملغي / Refund Clawback"
  - `balance_after`: Snapshot balance after mutation (`font-mono`).
  - `created_at`: Formatted UTC timestamp.
* **Constraints**: Zero client-side sequence or balance derivation. The response is rendered directly.

---

## 8. Workstream A — Luck Events Arena (`/market/luck`)

### 8.1 Arena Home View
A new dedicated page at `admin-dashboard/src/app/market/luck/page.tsx`:
* **API Consumer**: `GET /api/v1/market/luck-events`.
* **Customer-Visible Authorized Fields**:
  - `id`: Event ID.
  - `name`: Localized event title (e.g. "سحب الحظ الأسبوعي / Weekly Lucky Draw").
  - `description`: Event rules and instructions.
  - `ticket_cost`: Required tickets per attempt (e.g. `2 Tickets`).
  - `prize_amount`: Cash prize credited on win (e.g. `100.00 EGP`).
  - `currency`: Guaranteed `EGP`.
  - `is_playable`: Boolean indicating active status and half-open time validity (`starts_at <= now < ends_at`).
  - `is_exhausted`: Boolean indicating whether budget cap or winner limit was reached.
  - `starts_at` & `ends_at`: Formatted countdown or date strings.
* **Exclusion of Internal Fields**:
  - `budget_cap`, `distributed_budget`, and `budget_progress` **must NOT be rendered**.
  - `win_probability_basis_points` is omitted from the card.

### 8.2 Event Play Interaction
When customer taps `العب الآن / Play Now` on an eligible event:
1. **Solvency Pre-Check**: Checks if customer has `available_tickets >= event.ticket_cost`.
   - If insufficient: Opens modal "تذاكرك غير كافية / Insufficient Tickets" with button `🛍️ تسوق واكسب تذاكر / Shop to Earn Tickets`.
2. **Play Modal Initialization**:
   - Generates client UUIDv4 `attempt_id`.
   - Displays event name, prize amount, and tickets to be burned.
3. **Execution Button**:
   - Customer taps `سحب الحظ / Roll Lucky Draw`.
   - **Double-Click Lock**: Button is immediately disabled with spinner.
   - Dispatches `POST /api/v1/market/luck-events/{event_id}/play` with payload `{ attempt_id: "<uuidv4>" }`.
4. **Server Response Processing**:
   - The server response is **strictly authoritative**:
     ```json
     {
       "ok": true,
       "is_win": true,
       "attempt_id": "...",
       "event_id": 1,
       "event_name": "سحب الحظ",
       "tickets_burned": 2,
       "prize_amount": 100.00,
       "currency": "EGP",
       "message": "🎉 تهانينا! لقد فزت بـ 100.00 EGP!"
     }
     ```
5. **Animation Reveal**:
   - Visual reveal component animates based on the **already-received result**.
   - Win: Confetti shower, gold text, haptic notification `success`, prize amount display.
   - Loss: Subtle bounce, encouraging copy, haptic impact `medium`, "حاول مرة أخرى / Try Again" button.
6. **State Refresh**:
   - Automatically invalidates `marketWallet` and `marketTickets` query caches so updated balances reflect immediately.

---

## 9. Luck Animation Architecture

The visual reveal is **presentation-only** and completely decoupled from financial determination:

```text
[Customer Taps Play]
       │
       ▼
[Disable UI & Show Suspense Spinner]
       │
       ▼
[HTTP POST /luck-events/{id}/play] ──► (Backend executes CSPRNG under Rank 3->8->9 locks)
       │
       ▼
[Authoritative Response Received: is_win=true/false]
       │
       ▼
[Trigger Presentation Reveal Component]
   ├─ If Scratch-Card: Mask scratches off revealing already-known prize or "حظ أوفر"
   ├─ If Prize Wheel: Spins and decelerates landing on pre-determined winning/losing slot
   └─ If Mystery Chest: Lid pops open revealing already-determined wallet coins
       │
       ▼
[Celebrate Win / Display Encouragement]
```

* **No Premature Reveal**: The UI never animates to a winning slot before receiving HTTP 200.
* **Timeout Resilience**: If the HTTP call times out or errors, the animation fails closed into an error retry state with zero false win celebrations.
* **Accessibility**: If `prefers-reduced-motion` is detected, animations are replaced with an immediate clean reveal dialog.

---

## 10. Legacy Mystery Boxes Repositioning

In [`admin-dashboard/src/app/market/account/page.tsx`](file:///d:/subzone_market/admin-dashboard/src/app/market/account/page.tsx):
* The primary view under "Rewards" is dedicated to the **Referral Invite Hub** (Referral link copy button, Telegram share button, and referral friend counters).
* The legacy Silver/Gold Mystery Box section (L538–760) is repositioned into a secondary collapsed accordion titled:
  `🎁 صناديق الحظ القديمة (مكافآت الإحالة السابقة) / Legacy Referral Boxes`.
* **Zero Database Modifications**: No rows in `referrals` or `referral_chances` are modified or deleted. Backend `ReferralService` remains completely untouched.

---

## 11. Mini App Navigation & Information Architecture

The Mini App layout maintains a clean **4-tab bottom navigation** in [`admin-dashboard/src/app/market/layout.tsx`](file:///d:/subzone_market/admin-dashboard/src/app/market/layout.tsx):

```text
┌────────────────────────────────────────────────────────────────────────┐
│                   MINI APP 4-TAB NAVIGATION ROUTING                    │
├───────────────┬────────────────┬───────────────┬───────────────────────┤
│ 1. Store      │ 2. Luck        │ 3. Orders     │ 4. Wallet & Account   │
│ `/market`     │ `/market/luck` │ `/market/     │ `/market/account`     │
│               │                │  orders`      │                       │
├───────────────┼────────────────┼───────────────┼───────────────────────┤
│ ShoppingBag   │ Sparkles       │ Package       │ Wallet / Gift         │
│ Browse & Buy  │ Play & Win EGP │ Track & Codes │ Payouts & Tickets     │
└───────────────┴────────────────┴───────────────┴───────────────────────┘
```

### Account Page Sub-Navigation
Inside `/market/account`, a clean top segmented control toggles between:
1. **المحفظة والسحب / Wallet & Withdrawals**: Live balance, request withdrawal button, active status tracker, withdrawal history, wallet transaction ledger.
2. **سجل التذاكر / Tickets Ledger**: Spendable tickets, lifetime earned/spent, paginated ticket ledger, direct link to Luck Arena.
3. **الإحالات والأصدقاء / Referrals**: Referral link generator, social share, friend list, legacy mystery boxes accordion.
4. **الملف الشخصي / Profile**: Telegram username, language toggle (AR/EN), support forum contact button.

---

## 12. Telegram Bot Architecture Scope

All Telegram Bot extensions in [`app/telegram.py`](file:///d:/subzone_market/app/telegram.py) adhere strictly to established patterns:

### 12.1 Command Registrations (`PUBLIC_BOT_COMMANDS`)
```python
PUBLIC_BOT_COMMANDS: list[dict[str, str]] = [
    {"command": "start", "description": "Open SubZone Store"},
    {"command": "market", "description": "Open SubZone Market (Mini App)"},
    {"command": "store", "description": "Browse products"},
    {"command": "orders", "description": "My orders"},
    {"command": "wallet", "description": "My wallet balance & payouts"},
    {"command": "tickets", "description": "My tickets & rewards"},
    {"command": "luck", "description": "Play Luck Arena games"},
    {"command": "referral", "description": "Invite friends & win prizes"},
    {"command": "account", "description": "My account & settings"},
    {"command": "support", "description": "Contact support"},
    {"command": "help", "description": "Help & information"},
]
```

### 12.2 Command Dispatcher Specifications

#### `/wallet` Command
* Query: Loads `UserWallet` for `telegram_user_id`.
* Response Message:
  ```text
  💳 <b>محفظة ساب زون / SubZone Wallet</b>
  ━━━━━━━━━━━━━━━━━━━━
  💰 <b>الرصيد المتاح:</b> 500.00 ج.م (EGP)
  🔒 <b>الرصيد المعلق:</b> 0.00 ج.م (EGP)
  
  💡 يمكنك استخدام رصيدك للشراء المباشر بضغطة زر أو طلب سحب أرباحك عبر فودافون كاش، إنستاباي، أو الحساب البنكي.
  ```
* Keyboard:
  `[[{"text": "💸 فتح المحفظة وطلب سحب", "web_app": {"url": "<miniapp_url>/account?tab=wallet"}}], [("◀️ القائمة الرئيسية", "store")]]`

#### `/tickets` Command
* Query: Loads `CustomerTicketBalance` for `telegram_user_id`.
* Response Message:
  ```text
  🎟️ <b>تذاكر المكافآت / Reward Tickets</b>
  ━━━━━━━━━━━━━━━━━━━━
  ✨ <b>التذاكر المتاحة:</b> 12 تذكرة
  📈 <b>إجمالي التذاكر المكتسبة:</b> 25 تذكرة
  
  💡 اكسب المزيد من التذاكر مع كل عملية شراء واستخدمها للعب في ساحة الحظ وربح جوائز نقدية فورية!
  ```
* Keyboard:
  `[[{"text": "🎰 الدخول لساحة الحظ", "web_app": {"url": "<miniapp_url>/luck"}}], [("📜 سجل التذاكر", "web_app": {"url": "<miniapp_url>/account?tab=tickets"})]]`

#### `/luck` Command
* Query: Fetches active `LuckEvent` count.
* Response Message:
  ```text
  🎰 <b>ساحة الحظ / Luck Arena</b>
  ━━━━━━━━━━━━━━━━━━━━
  استخدم تذاكرك الآن لفرصة ربح رصيد نقدي يضاف لمحفظتك فوراً!
  ```
* Keyboard:
  `[[{"text": "🚀 العب الآن في ساحة الحظ", "web_app": {"url": "<miniapp_url>/luck"}}]]`

#### `/account` Command (Enriched)
* Appends live balances to existing output:
  ```text
  💳 رصيد المحفظة: 500.00 ج.م
  🎟️ التذاكر المتاحة: 12 تذكرة
  ```

> [!CAUTION]
> **No Plaintext Chat Inputs for Sensitive PII**:  
> The bot commands provide summaries and WebApp launch buttons ONLY. Entering phone numbers, bank accounts, or InstaPay handles inside Telegram chat is **strictly forbidden** to prevent credential persistence in chat logs.

---

## 13. Workstream B — Withdrawal Notification Delivery Worker

### 13.1 Worker Implementation Specification
Implemented in [`app/services/withdrawal_notifications.py`](file:///d:/subzone_market/app/services/withdrawal_notifications.py):
* **Function Signature**:
  ```python
  async def deliver_pending_withdrawal_notifications(
      db: Session,
      sender: Any,
      settings: Any,
  ) -> int:
  ```
* **Polling Interval**: Runs every tick in [`app/jobs.py`](file:///d:/subzone_market/app/jobs.py) (default 5–10 seconds).
* **Batch Size**: Up to 50 candidate IDs per tick.
* **Candidate Query**:
  ```sql
  SELECT id FROM notification_deliveries
  WHERE notification_type IN (
      'WITHDRAWAL_REQUESTED',
      'WITHDRAWAL_APPROVED',
      'WITHDRAWAL_REJECTED',
      'WITHDRAWAL_CANCELLED',
      'WITHDRAWAL_PAID',
      'WITHDRAWAL_FAILED',
      'WITHDRAWAL_HIGH_VALUE_ALERT'
  )
  AND channel = 'telegram'
  AND (
         (status IN ('PENDING', 'FAILED') AND attempts < 5)
      OR (status = 'SENDING' AND sending_started_at < :stale_threshold AND attempts < 5)
  )
  LIMIT 50;
  ```
* **Atomic Claim Step**:
  ```python
  claim_result = db.execute(
      update(NotificationDelivery)
      .where(
          NotificationDelivery.id == delivery_id,
          or_(
              and_(
                  NotificationDelivery.status.in_(["PENDING", "FAILED"]),
                  NotificationDelivery.attempts < MAX_DELIVERY_ATTEMPTS,
              ),
              and_(
                  NotificationDelivery.status == "SENDING",
                  NotificationDelivery.sending_started_at < stale_threshold,
                  NotificationDelivery.attempts < MAX_DELIVERY_ATTEMPTS,
              ),
          ),
      )
      .values(
          status="SENDING",
          sending_started_at=now,
          attempts=NotificationDelivery.attempts + 1,
      )
      .execution_options(synchronize_session=False)
  )
  db.commit()
  if claim_result.rowcount == 0:
      continue  # Claim lost to concurrent worker
  ```
* **Message Delivery Step**:
  - Delivers via `await asyncio.to_thread(sender.send_message, recipient, message_text, message_thread_id=thread_id)`.
* **Persistence Step**:
  - Success: `delivery.status = "SENT"`, `delivery.sent_at = now`, `delivery.telegram_message_id = msg_id`, `db.commit()`.
  - Failure: `delivery.last_error = str(exc)[:500]`, `delivery.status = "FAILED"` (or `"EXHAUSTED"` if `attempts >= 5`), `db.commit()`.

### 13.2 Registration in `app/jobs.py`
Integrated cleanly into `run_periodic_jobs()` alongside existing notification loops:
```python
        # ---- Withdrawal Notification Delivery Worker (Phase 8 - Workstream B) ----
        if sender:
            db = SessionLocal()
            try:
                from .services.withdrawal_notifications import deliver_pending_withdrawal_notifications
                await deliver_pending_withdrawal_notifications(db, sender, settings)
            except Exception:
                logger.exception("withdrawal_notification_worker_failed")
            finally:
                db.close()
```

---

## 14. Notification Transaction Boundaries

Notification delivery operates strictly outside the financial transaction boundary:

```text
┌────────────────────────────────────────────────────────────────────────┐
│                        TRANSACTION BOUNDARY SEPARATION                 │
├────────────────────────────────────────────────────────────────────────┤
│ 1. Business Financial Transaction (Phase 7B — Request, Settle, Cancel) │
│    • Begins DB transaction                                             │
│    • Acquires row locks (Rank 4 / Rank 9)                              │
│    • Mutates wallet balances & withdrawal state                        │
│    • Enqueues NotificationDelivery row with status='PENDING'           │
│    • Commits financial state & outbox atomically in ONE commit         │
├────────────────────────────────────────────────────────────────────────┤
│ 2. Outbox Delivery Transaction (Phase 8 — Workstream B Worker)         │
│    • Runs in an isolated, independent DB session                       │
│    • Begins claim transaction: UPDATE ... SET status='SENDING'         │
│    • Commits claim lease immediately                                   │
│    • Performs external HTTP call to Telegram Bot API                   │
│    • Begins result transaction: UPDATE ... SET status='SENT'/'FAILED'  │
│    • Commits delivery result                                           │
│    • CANNOT mutate or rollback any UserWallet or WithdrawalRequest row │
└────────────────────────────────────────────────────────────────────────┘
```

---

## 15. Notification Failure Semantics

| Failure Case | Category | Action Taken | Resulting Status | Retryable? |
| :--- | :--- | :--- | :---: | :---: |
| **Telegram Network Timeout** | Transient | Records error in `last_error`; increments attempts | `FAILED` | **YES** |
| **Telegram 429 Too Many Requests** | Transient | Records error; respects rate-limit backoff | `FAILED` | **YES** |
| **Telegram 5xx Server Error** | Transient | Records error; retries on next job tick | `FAILED` | **YES** |
| **Bot Blocked by User (403 Forbidden)** | Terminal | User deactivated bot; logging warning | `EXHAUSTED` | **NO** |
| **Chat Not Found (400 Bad Request)** | Terminal | Invalid recipient ID | `EXHAUSTED` | **NO** |
| **Forum Topic Deleted (Group Alert)** | Fallback | Retries send without `message_thread_id` to general topic | `SENT` (fallback) | **YES** |
| **Worker Crashes During Send** | Stale Lease | Row remains `SENDING`; recovered after 300s by stale query | `SENDING` $\to$ `SENT` | **YES** |
| **Max Attempts Exceeded (5)** | Terminal | Logs alert for operations review | `EXHAUSTED` | **NO** |

---

## 16. Withdrawal Notification Templates

All messages are safely HTML-escaped using `html.escape()`.

### 1. `WITHDRAWAL_REQUESTED`
```html
📝 <b>تم استلام طلب السحب بنجاح / Withdrawal Requested</b>
━━━━━━━━━━━━━━━━━━━━
🆔 <b>رقم الطلب:</b> {internal_id}
💰 <b>المبلغ:</b> {amount} {currency}
📱 <b>الجهة:</b> {destination_type_label}
🔒 <b>الحساب:</b> {destination_account_masked}

⏳ طلبك قيد المراجعة الآن من قبل الإدارة وسيتم التحويل قريباً.
```

### 2. `WITHDRAWAL_APPROVED`
```html
✅ <b>تمت الموافقة على طلب السحب / Withdrawal Approved</b>
━━━━━━━━━━━━━━━━━━━━
🆔 <b>رقم الطلب:</b> {internal_id}
💰 <b>المبلغ:</b> {amount} {currency}
📱 <b>الجهة:</b> {destination_type_label}

🚀 تمت الموافقة وجاري تجهيز التحويل إلى حسابك.
```

### 3. `WITHDRAWAL_PAID`
```html
🎉 <b>تم تحويل المبلغ بنجاح! / Withdrawal Paid</b>
━━━━━━━━━━━━━━━━━━━━
🆔 <b>رقم الطلب:</b> {internal_id}
💰 <b>المبلغ المحول:</b> {amount} {currency}
📱 <b>الحساب المحول إليه:</b> {destination_account_masked}
🧾 <b>رقم العملية المرجعي:</b> <code>{external_payout_reference}</code>

شكراً لتعاملك مع متجر ساب زون!
```

### 4. `WITHDRAWAL_REJECTED`
```html
❌ <b>تم رفض طلب السحب / Withdrawal Rejected</b>
━━━━━━━━━━━━━━━━━━━━
🆔 <b>رقم الطلب:</b> {internal_id}
💰 <b>المبلغ:</b> {amount} {currency}
⚠️ <b>سبب الرفض:</b> {admin_notes}

💡 تم إلغاء حجز المبلغ وإعادته بالكامل إلى رصيد محفظتك المتاح.
```

### 5. `WITHDRAWAL_CANCELLED`
```html
🚫 <b>تم إلغاء طلب السحب / Withdrawal Cancelled</b>
━━━━━━━━━━━━━━━━━━━━
🆔 <b>رقم الطلب:</b> {internal_id}
💰 <b>المبلغ المستعاد:</b> {amount} {currency}

تمت استعادة المبلغ إلى رصيد محفظتك المتاح بنجاح.
```

### 6. `WITHDRAWAL_FAILED`
```html
⚠️ <b>تعذر استكمال عملية التحويل / Withdrawal Failed</b>
━━━━━━━━━━━━━━━━━━━━
🆔 <b>رقم الطلب:</b> {internal_id}
💰 <b>المبلغ:</b> {amount} {currency}
📝 <b>التفاصيل:</b> {failure_reason}

💡 تمت إعادة المبلغ تلقائياً إلى رصيدك المتاح. يمكنك تعديل بيانات التحويل والمحاولة مرة أخرى.
```

### 7. `WITHDRAWAL_HIGH_VALUE_ALERT` (To Support Group Topic Only)
```html
🚨 <b>تنبيه: طلب سحب بمبلغ كبير / High-Value Withdrawal Alert</b>
━━━━━━━━━━━━━━━━━━━━
🆔 <b>رقم الطلب:</b> {internal_id}
👤 <b>معرف العميل:</b> #{customer_id}
💰 <b>المبلغ:</b> <b>{amount} {currency}</b> (يتجاوز 3,000 ج.م)
📱 <b>طريقة السحب:</b> {destination_type}
🔒 <b>الحساب المستهدف:</b> {destination_account_masked}

يرجى مراجعة لوحة التحكم واعتماد الطلب بحذر.
```

---

## 17. Frontend API Client SDK Contract (`market.ts`)

The following methods will be implemented in [`admin-dashboard/src/lib/api/market.ts`](file:///d:/subzone_market/admin-dashboard/src/lib/api/market.ts):

```typescript
// 1. Submit Customer Withdrawal Request
export async function createCustomerWithdrawal(payload: {
  amount: number;
  destination_type: "vodafone_cash" | "instapay" | "bank_account";
  destination_account: string;
  beneficiary_name?: string;
  idempotency_key: string;
}): Promise<CustomerWithdrawalItem>;

// 2. List Customer Withdrawals (Paginated)
export async function getCustomerWithdrawals(params?: {
  page?: number;
  page_size?: number;
  status?: string;
}): Promise<CustomerWithdrawalsResponse>;

// 3. Get Single Customer Withdrawal Detail
export async function getCustomerWithdrawalDetail(id: number): Promise<CustomerWithdrawalItem>;

// 4. Cancel Customer's Own Withdrawal
export async function cancelCustomerWithdrawal(id: number): Promise<CustomerWithdrawalItem>;

// 5. Get Dedicated Customer Ticket Balance
export async function getCustomerTicketBalance(): Promise<CustomerTicketBalanceResponse>;

// 6. Get Dedicated Customer Ticket History
export async function getCustomerTicketHistory(params?: {
  limit?: number;
  offset?: number;
}): Promise<CustomerTicketHistoryResponse>;

// 7. List Active Customer-Visible Luck Events
export async function getMarketLuckEvents(): Promise<LuckEventListItem[]>;

// 8. Get Single Luck Event Detail
export async function getMarketLuckEventDetail(id: number): Promise<LuckEventDetail>;

// 9. Play a Luck Event
export async function playMarketLuckEvent(
  id: number,
  payload: { attempt_id: string }
): Promise<LuckPlayResponse>;
```

---

## 18. React Query & State Invalidation Strategy

* **Cache Keys**:
  - `["marketWallet"]`: Customer wallet balances.
  - `["marketWalletHistory", page]`: Wallet transaction ledger.
  - `["marketTickets"]`: Ticket available and earned balances.
  - `["marketTicketHistory", offset]`: Ticket mutations ledger.
  - `["marketWithdrawals", page, status]`: Customer withdrawal list.
  - `["marketActiveWithdrawal"]`: Currently active withdrawal request.
  - `["marketLuckEvents"]`: Active Luck Events list.
  - `["marketLuckEvent", eventId]`: Individual event details.
* **Invalidation Rules**:
  - **On Withdrawal Create**: Invalidate `["marketWallet"]`, `["marketWithdrawals"]`, `["marketActiveWithdrawal"]`.
  - **On Withdrawal Cancel**: Invalidate `["marketWallet"]`, `["marketWithdrawals"]`, `["marketActiveWithdrawal"]`.
  - **On Luck Play**: Invalidate `["marketTickets"]`, `["marketTicketHistory"]`, `["marketWallet"]`, `["marketWalletHistory"]`, `["marketLuckEvents"]`.
* **Zero Client-Side Optimistic Invention**: Balances are refetched directly from authoritative server responses.

---

## 19. Security, Authorization & PII Protection

1. **Authentication**: Every API call transmits `Authorization: Bearer <token>` or `X-Telegram-Init-Data`. The backend validates HMAC signature using `bot_token`.
2. **PII Masking**: Payout destinations are permanently masked in customer responses (`masked_destination_account`).
3. **No Storage of PII**: Payout destinations are **never** stored in browser `localStorage`, URL search parameters, or component query caches.
4. **Rate Limiting**:
   - Luck play: Protected by `luck_play_rate_limiter` (sliding-window rate limiter in [`app/customer_api.py`](file:///d:/subzone_market/app/customer_api.py#L1450)).
   - Withdrawals: Protected by active request limit (1 max) and 15-minute post-terminal cooldown.

---

## 20. Mobile UX & Viewport Specifications

* **Target Viewports**: 320px (iPhone SE 1st gen), 360px (standard Android), 390px (iPhone 14/15), 414px (Plus/Max).
* **Safe-Area Padding**: Bottom container padding (`pb-24`, `safe-area-bottom`) ensures bottom nav does not collide with iOS Home Indicator.
* **Virtual Keyboard**: Form modals utilize auto-scroll to keep active text inputs centered above mobile keyboards.
* **Touch Targets**: All buttons, radio options, and links maintain minimum touch dimensions of $\ge 44\text{px} \times 44\text{px}$.
* **Haptics**: Tactile feedback on selection (`haptic.selection()`), success (`haptic.notification('success')`), and error (`haptic.notification('error')`).

---

## 21. Accessibility & Motion

* **Semantic HTML**: `<button>`, `<input>`, `<dialog>`, and `<fieldset>` elements used throughout.
* **ARIA Standards**: `aria-expanded`, `aria-controls`, `aria-describedby`, and `role="alert"` on form error banners.
* **Reduced Motion**: Respects `prefers-reduced-motion: reduce`. Confetti and prize spinning animations are replaced with immediate clean dialog transitions.

---

## 22. Testing Architecture

Testing for Phase 8 is structured into five distinct levels:

```text
┌────────────────────────────────────────────────────────────────────────┐
│                        PHASE 8 TEST ARCHITECTURE                       │
├────────────────────────────────────────────────────────────────────────┤
│ 1. Backend Notification Unit Tests                                     │
│    • app/services/withdrawal_notifications.py test suite               │
├────────────────────────────────────────────────────────────────────────┤
│ 2. PostgreSQL Concurrency & Failure Injection Tests                    │
│    • tests/test_phase8_withdrawal_notification_concurrency.py          │
│    • Two competing workers claiming same notification delivery         │
│    • Stale lease reclamation under concurrent tick                     │
│    • Telegram network timeout followed by retry                        │
│    • Idempotency collision on duplicate enqueue                        │
├────────────────────────────────────────────────────────────────────────┤
│ 3. Customer API Integration Tests                                      │
│    • tests/test_customer_market_api.py additions                       │
│    • Customer withdrawal submission, listing, and cancellation         │
│    • Ticket balance and paginated history validation                   │
│    • Luck Event discovery and play execution                           │
├────────────────────────────────────────────────────────────────────────┤
│ 4. Frontend Component & State Tests                                    │
│    • Client-side input validation and error mapping                    │
│    • Idempotency UUIDv4 preservation across mock timeout retries       │
│    • Active withdrawal rendering and cancel confirmation               │
├────────────────────────────────────────────────────────────────────────┤
│ 5. Mobile QA & Build Verification                                      │
│    • Playwright mobile viewport emulation                              │
│    • Production bundle build: npm run build in admin-dashboard (0 err) │
│    • Full Phase 1–7B regression suite: 130/130 passing tests           │
└────────────────────────────────────────────────────────────────────────┘
```

---

## 23. Failure Injection Matrix

| Scenario | Injected Failure | Expected System Behavior | Proof Method |
| :--- | :--- | :--- | :--- |
| **Worker Claim Race** | Two concurrent workers invoke claim on same delivery | Exactly 1 succeeds (`status='SENDING'`); other gets `rowcount=0` and exits cleanly. Zero duplicate Telegram messages. | Multi-threaded PostgreSQL concurrency test with sync barrier. |
| **Worker Crash Mid-Flight** | Worker crashes after claim before sending | Row sits in `SENDING`. After 300s, subsequent tick re-claims via stale query and completes delivery. | Simulated freeze test with mock timestamp advancement. |
| **Telegram Network Timeout** | `sender.send_message` raises `ReadTimeout` | Worker catches error, updates `attempts += 1`, sets `status='FAILED'`. Leaves financial state 100% intact. | Mock sender timeout injection test. |
| **Customer Timeout Retry** | Network drops after server creates withdrawal | Customer retries with same form / same `idempotency_key`. Server returns `201 Created` with existing withdrawal entity. Zero funds double-locked. | Customer API test with identical key resubmission. |
| **Luck Play Double-Click** | Rapid concurrent POST requests with same `attempt_id` | Exactly 1 attempt executes and burns tickets; duplicate returns identical result or 409 conflict. Zero duplicate ticket burns. | Concurrency barrier test on luck play endpoint. |

---

## 24. No Database Changes Confirmation

```text
DATABASE MIGRATION REQUIRED: NO
NEW DATABASE TABLES:         NONE
NEW DATABASE COLUMNS:        NONE
NEW DATABASE INDEXES:        NONE
NEW DATABASE TRIGGERS:       NONE
SCHEMA VERSION HEAD:         0037_withdrawal_requests (PRESERVED)
```

---

## 25. Scope Guard & Invariant Enforcement

The following boundaries are frozen and non-negotiable:
1. **Financial Rules**: No changes to `WalletService`, `TicketService`, `LuckService`, `WithdrawalService`.
2. **Schema Models**: No edits to ORM models in [`app/models.py`](file:///d:/subzone_market/app/models.py).
3. **Double-Entry Retyping**: Terminology remains "immutable append-only ledger using signed deltas and running balance snapshots".
4. **Plaintext Chats**: Telegram bot must not ask users to type bank account numbers or phone numbers in chat messages.

---

## 26. Implementation Sequence

The implementation proceeds in eight strictly ordered dependency steps:

```mermaid
graph TD
    S1[Step 1: Workstream B - Withdrawal Notification Delivery Worker] --> S2[Step 2: Customer API Client SDK Additions in market.ts]
    S2 --> S3[Step 3: Customer Withdrawal UI & Modals in /market/account]
    S3 --> S4[Step 4: Customer Ticket Ledger & Balance Component]
    S4 --> S5[Step 5: Luck Events Arena & Game Play View /market/luck]
    S5 --> S6[Step 6: Mini App 4-Tab Navigation & Layout Routing]
    S6 --> S7[Step 7: Telegram Bot Economy Commands /wallet /tickets /luck]
    S7 --> S8[Step 8: Automated Concurrency, Regression & Mobile QA Tests]
```

### Sequencing Justification:
* **Step 1 first**: Activates the dormant outbox worker so that subsequent UI-initiated test withdrawals automatically receive real notifications.
* **Step 2 second**: Exposes typed TypeScript API client methods before component development.
* **Steps 3, 4, 5**: Implements the three customer experience surfaces.
* **Step 6**: Unifies routing under the clean 4-tab layout.
* **Step 7**: Connects Telegram bot deep-links to the completed Mini App routes.
* **Step 8**: End-to-end regression and mobile QA gate.

---

## 27. Objective Acceptance Criteria

1. **Withdrawal UX**:
   - A customer can input a withdrawal request for Vodafone Cash, InstaPay, or Bank Account.
   - Form strictly enforces limits (50–5,000 EGP) and displays available balance.
   - Retrying after a simulated network timeout using the same form does not create duplicate wallet locks.
   - Active withdrawals display current status (`REQUESTED`, `APPROVED`, `PROCESSING`, etc.).
   - A customer can cancel their own `REQUESTED` withdrawal, immediately restoring available balance.
2. **Ticket Experience**:
   - Customer sees live Available Tickets and Total Earned Tickets.
   - Ticket ledger displays historical sequence, source types, and balance snapshots.
3. **Luck Arena**:
   - Customer can browse active Luck Events showing authorized fields (ticket cost, prize amount).
   - Playing an event burns tickets, rolls CSPRNG, and reveals the server-authoritative result.
   - Zero internal budget caps (`budget_cap`, `distributed_budget`) appear anywhere in customer UI.
4. **Withdrawal Notifications**:
   - Enqueued withdrawal notifications in `notification_deliveries` are claimed, delivered to Telegram, and marked `SENT`.
   - Stale claims are recovered after 300 seconds.
   - High-value alerts ($\ge 3,000\text{ EGP}$) deliver to the designated Support group topic.
5. **Telegram Bot**:
   - Commands `/wallet`, `/tickets`, `/luck` output summary balances and WebApp launch buttons.
   - Enriched `/account` displays live wallet and ticket balances.
6. **Regression Gate**:
   - All 130 baseline tests continue to pass with 0 regressions.
   - `npm run build` in `admin-dashboard` completes with 0 errors.

---

## 28. Explicit Out-of-Scope

* Third-party automated disbursement providers (Paymob/Fawry).
* Database migrations or alterations.
* Multi-item shopping cart checkout.
* Multi-process distributed task queues.
* Conversational payout entry in Telegram bot chats.

---

## 29. Migration Strategy

**No database migration is required.**  
All required database tables (`user_wallets`, `wallet_transactions`, `customer_ticket_balances`, `customer_tickets`, `luck_events`, `luck_event_attempts`, `withdrawal_requests`, `notification_deliveries`) are already active in production at Alembic revision `0037`.

---

## 30. Risks and Mitigations

| Identified Risk | Severity | Mitigation Strategy |
| :--- | :---: | :--- |
| **Client-Side Validation Bypass** | Low | Server-authoritative validation in `WithdrawalService` and `customer_api.py` re-validates all limits and raises 422/409. |
| **Notification Spam on Worker Restart** | Low | Idempotency keys and `attempts < 5` ceiling prevent duplicate delivery loops. |
| **Mobile Virtual Keyboard Covering Inputs** | Medium | React focus listener auto-scrolls dialog container to ensure inputs remain above virtual keyboards. |

---

## 31. Open Questions (All Resolved)

1. **Luck Arena Reveal Metaphor**: **RESOLVED** — Instant mystery chest unboxing with confetti for wins and clean reveal for losses. Respects `prefers-reduced-motion`.
2. **Bottom Nav Tab Structure**: **RESOLVED** — 4-tab clean structure (`Store`, `Luck`, `Orders`, `Wallet & Account`).
3. **Telegram Chat Payout Destination Entry**: **RESOLVED** — Forbidden in chat. Bot deep-links directly into Mini App WebApp modal to prevent credential persistence in chat logs.

---

## 32. Repository Evidence

| Subject | Source Path | Verifiable Line / Symbol |
| :--- | :--- | :--- |
| **Customer Withdrawal Endpoints** | [`app/customer_api.py`](file:///d:/subzone_market/app/customer_api.py) | L1760–1925 (`create_customer_withdrawal`, `list_customer_withdrawals`, `cancel_customer_withdrawal`) |
| **Customer Luck Endpoints** | [`app/customer_api.py`](file:///d:/subzone_market/app/customer_api.py) | L1380–1570 (`list_luck_events`, `get_luck_event_detail`, `play_luck_event`) |
| **Customer Ticket Endpoints** | [`app/customer_api.py`](file:///d:/subzone_market/app/customer_api.py) | L1577–1630 (`get_customer_ticket_balance`, `get_customer_ticket_history`) |
| **Withdrawal Outbox Helper** | [`app/services/withdrawal_notifications.py`](file:///d:/subzone_market/app/services/withdrawal_notifications.py) | L64–195 (`enqueue_withdrawal_notification`, `enqueue_high_value_withdrawal_alert`) |
| **Periodic Background Runner** | [`app/jobs.py`](file:///d:/subzone_market/app/jobs.py) | L23–223 (`run_periodic_jobs`) |
| **Telegram Command Setup** | [`app/telegram.py`](file:///d:/subzone_market/app/telegram.py) | L69–100 (`PUBLIC_BOT_COMMANDS`), L296–360 (`configure_bot_commands`) |
| **Market API Client** | [`admin-dashboard/src/lib/api/market.ts`](file:///d:/subzone_market/admin-dashboard/src/lib/api/market.ts) | L1–207 |
| **Market Bottom Nav** | [`admin-dashboard/src/app/market/layout.tsx`](file:///d:/subzone_market/admin-dashboard/src/app/market/layout.tsx) | L10–73 (`MarketBottomNav`) |
| **Market Account View** | [`admin-dashboard/src/app/market/account/page.tsx`](file:///d:/subzone_market/admin-dashboard/src/app/market/account/page.tsx) | L54–1085 |
| **Phase 7B Concurrency Baseline** | [`tests/test_phase7b_withdrawal_postgres_concurrency.py`](file:///d:/subzone_market/tests/test_phase7b_withdrawal_postgres_concurrency.py) | 26/26 PASSING |
| **Phase 7B Negative Recon Baseline**| [`tests/test_phase7b_reconciliation_negative_cases.py`](file:///d:/subzone_market/tests/test_phase7b_reconciliation_negative_cases.py) | 10/10 PASSING |

---

## PHASE 8 IMPLEMENTATION PLAN GATE

**Architecture Source:** `POST_PHASE_7B_ROADMAP.md v2.0.0`

**Production Code Modified:** NO

**Database Schema Modified:** NO

**Financial Core Modified:** NO

**Workstreams:** 2 (Workstream A: Customer Economy Experience; Workstream B: Withdrawal Notification Delivery)

**Implementation Readiness:** READY

**Open Blocking Questions:** NONE

---

**PHASE 8 IMPLEMENTATION PLAN COMPLETE — READY FOR IMPLEMENTATION REVIEW**
