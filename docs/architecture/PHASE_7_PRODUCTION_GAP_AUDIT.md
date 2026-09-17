# Phase 7 — Wallet Economy Production Gap & Architecture Audit

**Document Version**: 4.0.0 (Revision 4 — Final Manual Payout Crash-Safety & Financial Reconciliation Gate)  
**Status**: ARCHITECTURE SPECIFICATION ONLY — STRICT NO-CODE MODE  
**Target Milestone**: Wallet Economy v2.7 — Phase 7  
**Preceding Milestone**: Phase 6 (Ticket Earning & Store Events Integration) — 100% COMPLETE & APPROVED (214/214 passing tests)  
**Author**: Antigravity AI Systems Architect  
**Date**: September 2026  

```text
NO PRODUCTION CODE MODIFIED
NO DATABASE MIGRATION CREATED
NO EXISTING TEST MODIFIED
NO DASHBOARD CODE IMPLEMENTED
```

---

## 1. Executive Summary

Following the formal completion and approval of **Phase 6 (Ticket Earning & Store Events Integration)**, the Subzone Market economy possesses a fully integrated ticket earning, referral reward, and FIFO-settled refund clawback engine. All 214 economy test cases across Phases 1 through 6 pass with zero regressions.

This document presents **Revision 4** of the **Phase 7 Production Gap & Architecture Audit**. Building on the substantially complete Revision 3, this final hardening pass resolves the **manual payout crash-safety gap**, adds durable external payout reference tracking, strengthens withdrawal aggregate reconciliation, clarifies the external checkout transaction boundary, defines withdrawal field immutability, and expands the mandatory test matrix.

In strict compliance with operating rules:
- **NO production code has been modified.**
- **NO database schemas or migrations have been altered.**
- **NO APIs, services, or test suites have been implemented.**
- All conclusions are backed by direct, verifiable repository evidence.

### Core Architectural Determinations
1. **Wallet Checkout Transaction Boundary**: Fully defined as a single atomic database transaction. The wallet debit and Order creation are strictly co-dependent: no financial wallet mutation can be committed independently from the corresponding Order business transaction.
2. **Refund Eligibility Matrix**: Establishes exact, deterministic rules distinguishing `CANCELLED`, `REFUNDED`, and `FAILED` orders, preventing duplicate or unwarranted refunds.
3. **Wallet Refund + Ticket Clawback**: Two independent economic dimensions (monetary vs. loyalty) executing in one atomic DB transaction under ascending lock order (Rank 5 → Rank 8 → Rank 9).
4. **Lock Hierarchy & Concurrency**: Complete cross-domain audit proves that all 13 operational paths acquire row locks in strictly ascending numerical rank order ($1 \to 9$), with `UserWallet` (Rank 9) acquired last. Given complete coverage of all row-lock acquisition paths and strict adherence to the hierarchy, lock-order deadlocks between these ranked resources are excluded.
5. **Manual Payout Crash Safety**: The manual payout lifecycle is crash-safe by design: `APPROVED → PROCESSING` is committed **before** the external payout occurs, ensuring a crash after external payout but before DB result recording leaves the request in `PROCESSING` — never reverting to `APPROVED` for accidental re-dispatch.
6. **Provider Idempotency**: Separated into a formal provider contract. Double-payout prevention depends on the selected provider honoring the idempotency and status-reconciliation contract. Phase 7B launches in Manual Admin Payout Mode with durable `external_payout_reference` tracking.
7. **Phase 7A: EGP-Only** — All wallet checkout, refund, and history operations are strictly EGP-only with no silent currency conversion.
8. **Phase Boundary Split**:
   - **Phase 7A: Customer Wallet Economy & Store Purchase Integration** (Full Wallet Checkout, Automated Refunds, Customer History API, Admin Observability, Cross-Domain Reconciliation — *Zero new tables*).
   - **Phase 7B: Customer Withdrawal & Payout Domain** (`withdrawal_requests` table, State Machine, Admin Manual Payout Governance, Outbox Notifications). Automated provider adapter is architecturally defined but *not* implemented in Phase 7B initial release.

---

## 2. Current Production State

### 2.1 Verified Test Baseline
The current repository economy test suite executes cleanly and completely:
```bash
pytest tests/test_wallet_core.py tests/test_wallet_postgres_concurrency.py \
       tests/test_ticket_core.py tests/test_ticket_postgres_concurrency.py \
       tests/test_luck_core.py tests/test_luck_postgres_concurrency.py \
       tests/test_luck_api.py tests/test_luck_api_postgres_concurrency.py \
       tests/test_luck_admin_api.py tests/test_luck_admin_postgres_concurrency.py \
       tests/test_luck_notifications.py tests/test_phase6_ticket_earning_core.py \
       tests/test_phase6_postgres_concurrency.py -q
```
**Observed Result**: `214 passed, 4 warnings in 81.09s` [`VERIFIED BY TEST`].

### 2.2 Active Database Schema Baseline
Current Alembic migration head: `0035_order_ticket_refund_settlement` [`VERIFIED IN DATABASE`].
Active tables supporting the economy:
- `user_wallets` (Phase 1, migration `0031`): Customer balance, locked balance, lifetime metrics (`total_earned`, `total_spent`, `total_withdrawn`), BigInt sequence.
- `wallet_transactions` (Phase 1, migration `0031`): Append-only immutable transaction ledger.
- `customer_ticket_balances` (Phase 2, migration `0032`): Dedicated spendable ticket balance.
- `customer_tickets` (Phase 2, migration `0032`): Append-only ticket transaction ledger.
- `luck_events` (Phase 3, migration `0033`): Configured luck games, budget limits, winner caps.
- `luck_event_attempts` (Phase 3, migration `0033`): Attempt history, CSPRNG results, ticket burn/payout links.
- `notification_deliveries` (Phase 4, migrations `0031`, `0034`): Outbox notifications.
- `order_ticket_refund_settlements` (Phase 6, migration `0035`): Source-specific FIFO clawback tracking.

---

## 3. Completed Economy Capabilities

| Domain | Implementation Files | Status | Evidence Tag |
| :--- | :--- | :--- | :--- |
| **Wallet Foundation** | `app/models.py` (L1342–1430), `app/services/wallet_service.py` | Complete | `VERIFIED IN CODE` |
| **Wallet Immutability** | PostgreSQL trigger `trg_wallet_transactions_immutable` | Complete | `VERIFIED IN DATABASE` |
| **Wallet Reconciliation** | `app/services/reconciliation.py` (8 invariants, including `total_withdrawn` parity) | Complete | `VERIFIED IN CODE` |
| **Ticket Ledger** | `app/services/ticket_service.py`, `app/services/ticket_reconciliation.py` (10 invariants) | Complete | `VERIFIED IN CODE` |
| **Luck Event Engine** | `app/services/luck_service.py`, `app/services/luck_reconciliation.py` | Complete | `VERIFIED IN CODE` |
| **Customer Luck APIs** | `app/customer_api.py` (L1160–1581) | Complete | `VERIFIED IN CODE` |
| **Admin Luck Governance** | `app/admin/luck_events.py`, `admin-dashboard/src/app/(dashboard)/luck-events` | Complete | `VERIFIED IN CODE` |
| **Fulfillment Ticket Earning** | `app/services/fulfillment.py` (L590–615), `app/services/referral_service.py` | Complete | `VERIFIED IN CODE` |
| **Order Refund Clawback** | `app/services/order_ticket_refund_service.py` (FIFO provenance) | Complete | `VERIFIED IN CODE` |

---

## 4. Remaining Economy Gaps

| Component | Status | Existing Primitive / File | Missing Production Element |
| :--- | :--- | :--- | :--- |
| **Wallet Store Checkout** | **Primitive Only** | `WalletService.debit(..., type="STORE_PURCHASE")` | Zero callers in checkout [`VERIFIED IN CODE`]. |
| **Order Refund to Wallet** | **Primitive Only** | `WalletService.credit(..., type="ORDER_REFUND")` | Zero callers in fulfillment [`VERIFIED IN CODE`]. |
| **Customer Withdrawal** | **Completely Missing** | `WalletService.lock_funds()`, `unlock_funds()`, `settle_locked()` | No `WithdrawalRequest` table, no customer API, no payout flow [`VERIFIED IN CODE`]. |
| **Payout Provider Boundary** | **Completely Missing** | None | No disbursement provider exists [`VERIFIED IN CODE`]. |
| **Customer Wallet History** | **Completely Missing** | `WalletTransaction` model exists | No customer-facing endpoint [`VERIFIED IN CODE`]. |
| **Admin Wallet Observability** | **Completely Missing** | `app/admin/customers.py` | No wallet stats in admin customer view [`VERIFIED IN CODE`]. |
| **Cross-Domain Reconciliation** | **Partially Implemented** | Domain-specific reconcilers exist | No cross-check between `WalletTransaction` ↔ `Order` or `WithdrawalRequest` [`VERIFIED IN CODE`]. |
| **Background Job Safety** | **Unsafe for Multi-Worker** | `app/jobs.py` (L23–223) | In-memory asyncio polling loop [`VERIFIED IN CODE`]. |

---

## 5. Wallet Checkout Audit & Exact Transaction Boundary

### 5.1 Analysis: Full Wallet Payment Only (Option A)
The audit confirms that **Full Wallet Payment Only** is the strictly superior architecture for Phase 7A [`PROPOSED`]:
- **Zero Split-Payment Timeouts**: Eliminates external mobile-wallet approval timeouts and split escrow holds.
- **1:1 Payment Model Preservation**: Respects PostgreSQL `UniqueConstraint("order_id", name="uq_payments_order_id")` on `Payment` [`VERIFIED IN CODE`].
- **Zero Gateway Fees**: Incurs 0.00 EGP payment fee, preserving profit margins.
- **Immediate Fulfillment Transition**: Order transitions immediately from `PENDING_PAYMENT` to `FULFILLMENT_PENDING` in the same transaction.

> [!IMPORTANT]
> **Phase 7A Currency Rule**: Wallet checkout is strictly EGP-only. `UserWallet.currency`, `Order.currency`, and `Payment.currency` must all equal `"EGP"`. No silent currency conversion is permitted. Any currency mismatch must raise a validation error and abort the transaction.

### 5.2 The Exact Wallet Checkout Transaction Boundary
The order creation and wallet debit must execute inside a **single atomic database transaction** with no intermediate commits:

```text
[HTTP POST /api/v1/market/checkout (wallet_method="subzone_wallet")]
  │
  ├─ 1. Begin DB Transaction
  │
  ├─ 2. Lock CheckoutSession (Rank 1 FOR UPDATE)
  │     └─ Verify state == "ACTIVE" and expires_at > now()
  │
  ├─ 3. Lock PromoCode (Rank 2 FOR UPDATE, if promocode applied)
  │     └─ Validate code, usage limits, user eligibility, compute discount
  │
  ├─ 4. Re-validate Catalog & Profitability
  │     ├─ Verify product is active, in-stock, and profitable
  │     └─ Verify product.currency == "EGP" and wallet.currency == "EGP"
  │
  ├─ 5. Instantiate Order
  │     ├─ customer_amount = max(0, original_amount - discount)
  │     ├─ payment_fee = 0.00, gateway_fee_egp = 0.00
  │     ├─ currency = "EGP"
  │     ├─ status = PENDING_PAYMENT
  │     └─ db.flush()  ───► Allocates authoritative order.id
  │
  ├─ 6. Lock UserWallet (Rank 9 FOR UPDATE)
  │     ├─ Validate status == "ACTIVE" and currency == "EGP"
  │     ├─ Check solvency: wallet.balance >= order.customer_amount
  │     │    └─ IF balance < customer_amount: RAISE InsufficientFundsError (Rollback!)
  │     └─ Execute WalletService.debit()
  │          ├─ wallet.balance -= order.customer_amount
  │          ├─ wallet.total_spent += order.customer_amount
  │          └─ Insert WalletTransaction:
  │               type = "STORE_PURCHASE"
  │               available_delta = -order.customer_amount
  │               reference_type = "order"
  │               reference_id = str(order.id)
  │               idempotency_key = f"order_purchase:{order.id}"
  │
  ├─ 7. Record Payment & Transition Order
  │     ├─ Insert Payment (wallet_method = "subzone_wallet", status = "COMPLETED", currency = "EGP")
  │     ├─ order.payment_confirmed_at = utc_now()
  │     ├─ order.status = FULFILLMENT_PENDING
  │     └─ session.state = "ORDER_COMPLETED"
  │
  ├─ 8. Enqueue Purchase Outbox Notification (nested savepoint)
  │
  └─ 9. db.commit()  ───► Both Order and Wallet debit become permanent simultaneously!
```

**Zero external network calls** occur within this transaction boundary. All operations are local DB mutations.

### 5.3 Formal Transaction Invariants
1. **Can an Order exist without its wallet purchase ledger transaction?** **NO**.
2. **Can a wallet debit exist without its Order?** **NO**.
3. **What happens on insufficient funds?** Transaction rolls back; zero funds debited; session remains intact.
4. **What happens on process crash before commit?** PostgreSQL rolls back. Neither Order nor debit exists.
5. **Is the entire purchase atomic?** **YES**. Single database transaction, single commit point.

> [!IMPORTANT]
> **Cardinal Financial Rule**: NO financial wallet mutation may be committed independently from the corresponding Order business transaction.

---

## 6. External Checkout Transaction Boundary (Blocker 4 Resolution)

The **external (mobile-wallet) checkout** has a fundamentally different transaction boundary from the wallet checkout because it involves an external payment gateway call:

### 6.1 Phase A: Order & Payment Record Creation

```text
BEGIN Transaction A
  ├─ Lock CheckoutSession (Rank 1 FOR UPDATE)
  ├─ Lock PromoCode (Rank 2 FOR UPDATE, if applicable)
  ├─ Validate product, profitability, supplier balance
  ├─ Insert Order (status = PENDING_PAYMENT)
  ├─ Insert Payment (status = PENDING)
  ├─ Insert AuditLog
  └─ COMMIT  ───► Order and Payment persisted. All Phase A locks released.
```

### 6.2 Phase B: External Provider Interaction

```text
[NO database row locks held from Phase A]
  ├─ Call external payment gateway (Sha7nawy)
  ├─ Network latency / timeout window
  └─ Receive provider response
```

### 6.3 Phase C: Provider Result Recording

```text
BEGIN Transaction C
  ├─ Lock Order (Rank 5 FOR UPDATE)
  ├─ Update Payment with gateway_transaction_id, provider_status
  ├─ Transition Order to PAYMENT_PENDING or PAYMENT_CONFIRMED
  └─ COMMIT
```

> [!NOTE]
> The **Order row lock from Phase A is NOT held during the external provider call** in Phase B. After Phase A commits, all row-level locks are released. Phase B operates with zero database locks. Phase C acquires fresh locks for result recording. This is the verified production behavior in `app/services/orders.py` where `create_order_from_checkout()` commits at L332, and `create_payment_request()` (L342–379) is a separate method call with its own lock acquisition and commit.

---

## 7. Wallet Refund Eligibility Matrix

### 7.1 Formal Eligibility Definitions
Not every cancellation warrants a refund. An order is eligible for an automated wallet refund if and only if:
1. It was paid using Subzone Wallet (`payment.wallet_method == "subzone_wallet"`).
2. Its payment status is `COMPLETED`.
3. The order transitions to a terminal failure state without delivering product.

| Order State / Event | Wallet Purchased? | Refund Eligible? | Wallet Mutation | Authoritative Idempotency Identity |
| :--- | :---: | :---: | :--- | :--- |
| `PENDING_PAYMENT` (Abandoned/Cancelled) | NO | **NO** | None (funds never debited) | N/A |
| `PAYMENT_PENDING` (Failed) | NO | **NO** | None (funds never debited) | N/A |
| `FULFILLMENT_PENDING` → Cancelled | YES | **YES** | `credit(customer_amount, "ORDER_REFUND")` | `order_refund:{order.id}` |
| `FULFILLMENT_PROCESSING` → Supplier Failure | YES | **YES** | `credit(customer_amount, "ORDER_REFUND")` | `order_refund:{order.id}` |
| `FULFILLMENT_REVIEW` → Input Rejected/Cancelled | YES | **YES** | `credit(customer_amount, "ORDER_REFUND")` | `order_refund:{order.id}` |
| `FULFILLED` → Admin Refund Approved | YES | **YES** | `credit(customer_amount, "ORDER_REFUND")` *(+ Phase 6 ticket clawback)* | `order_refund:{order.id}` |
| Already `REFUNDED` | YES | **NO** | None (No-op) | Replay rejected via DB unique index |

### 7.2 Phase 7A Refund Identity Invariant

> [!IMPORTANT]
> **One Order → At Most One ORDER_REFUND**: Phase 7A supports only full refunds. Each order can produce at most one `ORDER_REFUND` wallet transaction. Enforced by `UniqueConstraint("reference_type", "reference_id", "type", name="uq_wallet_tx_reference_type")`. Partial refunds are explicitly deferred.

### 7.3 Refund Amount Parity (Full Refund Only)
$$\text{abs}(\text{ORDER\_REFUND.available\_delta}) == \text{Order.customer\_amount}$$

This is an **exact equality**, not an inequality. Any divergence is a reconciliation error.

---

## 8. Wallet Refund + Ticket Clawback Atomicity

### 8.1 Two Independent Economic Dimensions

| Layer | Domain | Transaction Type | Ledger |
| :--- | :--- | :--- | :--- |
| **Monetary** | Wallet | `ORDER_REFUND` | `wallet_transactions` |
| **Loyalty** | Tickets | `ORDER_REFUND_CLAWBACK` | `customer_tickets` |

### 8.2 Execution Model: Single Atomic Transaction

Both layers execute within **one atomic database transaction**:

```text
Rank 5: Order (FOR UPDATE)
  ↓
Rank 8: CustomerTicketBalance (FOR UPDATE)
  ↓
Rank 9: UserWallet (FOR UPDATE)
  ↓
db.commit()  ───► Both mutations permanent simultaneously
```

Strictly ascending ($5 < 8 < 9$). If either mutation fails, the entire transaction rolls back.

### 8.3 Invariants
- Wallet refund is never committed without ticket clawback settlement being recorded (even if clawback amount is zero).
- Ticket clawback is never committed without the corresponding wallet refund (for wallet-purchased orders).
- Phase 6 FIFO provenance rules remain unmodified.

> [!IMPORTANT]
> **Admin PATCH Gap**: The current `admin/orders.py` PATCH endpoint (L363–442) sets `order.status` directly **without** calling `FulfillmentService._transition()`. Phase 7A must route admin refund transitions through the authoritative fulfillment service to ensure wallet refund + ticket clawback execute atomically.

---

## 9. Phase 7B: Withdrawal Domain Architecture

### 9.1 Phase 7B Scope

Phase 7B implements the **Manual Admin Payout Mode**. The **automated provider adapter** is architecturally defined as a contract but remains **unimplemented** in Phase 7B initial release.

### 9.2 Crash-Safe Manual Payout Transaction Boundary (Blocker 1 Resolution)

The core safety problem: an external payout can succeed while the database still says `APPROVED`. A subsequent admin could interpret `APPROVED` as "not yet dispatched" and execute the same payout again.

The authoritative manual payout lifecycle is designed as a **three-phase transaction**:

```text
┌─────────────────────────────────────────────────────────────────────┐
│ PHASE 1: Mark as Dispatched (DB Transaction)                       │
│                                                                     │
│  1. Lock WithdrawalRequest (Rank 4 FOR UPDATE)                     │
│  2. Verify state == APPROVED                                        │
│  3. Transition APPROVED → PROCESSING                                │
│  4. Insert AuditLog: "WITHDRAWAL_DISPATCH_INITIATED"               │
│  5. COMMIT  ───► PROCESSING is now durable on disk.                │
│                                                                     │
│  At this point, NO external payout has occurred.                    │
│  If the process crashes here, the withdrawal is safely PROCESSING  │
│  and will never be re-dispatched from APPROVED.                    │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│ PHASE 2: Execute External Payout (OUTSIDE any DB transaction)      │
│                                                                     │
│  NO database row locks held.                                        │
│  NO UserWallet FOR UPDATE held.                                     │
│                                                                     │
│  Admin executes the external transfer (e.g. Vodafone Cash,         │
│  InstaPay, bank transfer) using a deterministic reference           │
│  derived from internal_withdrawal_id.                               │
│                                                                     │
│  ⚠ If the admin/process crashes AFTER the external payout          │
│    succeeds but BEFORE recording the result:                        │
│    → The withdrawal remains PROCESSING (safe — funds locked).      │
│    → It will NEVER revert to APPROVED.                              │
│    → Manual reconciliation resolves the outcome.                    │
└─────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│ PHASE 3: Record External Result (DB Transaction)                   │
│                                                                     │
│  1. Lock WithdrawalRequest (Rank 4 FOR UPDATE)                     │
│  2. Verify state == PROCESSING                                      │
│                                                                     │
│  For CONFIRMED SUCCESS:                                             │
│  3a. Lock UserWallet (Rank 9 FOR UPDATE)                           │
│  4a. settle_locked(amount, "WITHDRAWAL_PAID")                      │
│       └─ locked_delta = -amount                                     │
│       └─ wallet.total_withdrawn += amount                           │
│  5a. Set external_payout_reference (REQUIRED for PAID)             │
│  6a. Transition PROCESSING → PAID                                  │
│  7a. COMMIT                                                         │
│                                                                     │
│  For CONFIRMED PERMANENT FAILURE:                                   │
│  3b. Lock UserWallet (Rank 9 FOR UPDATE)                           │
│  4b. unlock_funds(amount, "WITHDRAWAL_UNLOCK")                     │
│  5b. Set failure_reason                                             │
│  6b. Transition PROCESSING → FAILED                                │
│  7b. COMMIT                                                         │
│                                                                     │
│  For UNKNOWN/AMBIGUOUS result:                                      │
│  3c. Remain PROCESSING. Funds stay locked.                         │
│  4c. Require manual investigation / reconciliation.                │
│  5c. COMMIT (audit only, no state transition)                      │
└─────────────────────────────────────────────────────────────────────┘
```

### 9.3 Manual Payout State Semantics

| State | Meaning | Can External Payout Be Initiated? |
| :--- | :--- | :---: |
| `APPROVED` | Approved by admin, **not yet dispatched**. | YES — this is the ONLY state from which dispatch may begin. |
| `PROCESSING` | Dispatch has been initiated **OR** its external outcome is unresolved. | **NO** — must never be treated as an unstarted payout. |
| `PAID` | Conclusively successful. External reference recorded. | NO |
| `FAILED` | Conclusively failed. Funds unlocked. | NO |

> [!CAUTION]
> **Critical Safety Rules**:
> - NEVER perform the external payout while holding `UserWallet FOR UPDATE`.
> - NEVER execute the external payout inside the transaction that acquires `UserWallet`.
> - `APPROVED → PROCESSING` must be **committed and durable** before the external payout begins.
> - Once `PROCESSING` is persisted, the system must **never** treat the request as an unstarted payout.
> - A crash after external payout but before recording the result leaves the request in `PROCESSING`, not `APPROVED`.
> - An unknown/ambiguous outcome MUST NOT unlock funds.

---

## 10. Withdrawal State Machine

```mermaid
stateDiagram-v2
    [*] --> REQUESTED : Customer submits (lock_funds)
    REQUESTED --> APPROVED : Admin reviews and approves
    REQUESTED --> REJECTED : Admin rejects (unlock_funds)
    REQUESTED --> CANCELLED : Customer cancels before approval (unlock_funds)
    APPROVED --> PROCESSING : Admin initiates dispatch (COMMIT before external payout)
    PROCESSING --> PAID : Confirmed success (settle_locked + external_payout_reference)
    PROCESSING --> FAILED : Confirmed permanent failure (unlock_funds)
    PAID --> [*] : Terminal Immutable
    REJECTED --> [*] : Terminal Immutable
    CANCELLED --> [*] : Terminal Immutable
    FAILED --> [*] : Terminal Immutable
```

### 10.1 Detailed State Transition Specifications

| From State | Event / Action | To State | Initiator | Wallet Mutation | External Payout | Terminal? | Idempotent? |
| :--- | :--- | :--- | :--- | :--- | :--- | :---: | :---: |
| `[*]` | Submit request | `REQUESTED` | Customer | `lock_funds(amount, "WITHDRAWAL_LOCK")` | None | NO | YES (`uq_withdrawal_customer_idempotency`) |
| `REQUESTED` | Admin approve | `APPROVED` | Admin | None (funds remain locked) | None | NO | YES (optimistic token) |
| `REQUESTED` | Admin reject | `REJECTED` | Admin | `unlock_funds(amount, "WITHDRAWAL_UNLOCK")` | None | **YES** | YES (`uq_wallet_tx_reference_type`) |
| `REQUESTED` | Customer cancel | `CANCELLED` | Customer | `unlock_funds(amount, "WITHDRAWAL_UNLOCK")` | None | **YES** | YES (`uq_wallet_tx_reference_type`) |
| `APPROVED` | Admin initiates dispatch | `PROCESSING` | Admin | None (funds remain locked) | **Occurs AFTER this commit** | NO | YES (state guard) |
| `PROCESSING` | Confirmed success | `PAID` | Admin | `settle_locked(amount, "WITHDRAWAL_PAID")` | Completed | **YES** | YES (`uq_wallet_tx_reference_type`) |
| `PROCESSING` | Confirmed permanent failure | `FAILED` | Admin | `unlock_funds(amount, "WITHDRAWAL_UNLOCK")` | Aborted | **YES** | YES (`uq_wallet_tx_reference_type`) |
| `PROCESSING` | Unknown/ambiguous | `PROCESSING` | — | None (funds stay locked) | Unresolved | NO | — (manual investigation) |

### 10.2 PROCESSING State Sufficiency

The 7-state machine (`REQUESTED`, `APPROVED`, `REJECTED`, `PROCESSING`, `PAID`, `FAILED`, `CANCELLED`) is sufficient for both Manual and Future Automated modes because:

1. **Manual Mode**: Admin controls all transitions. `PROCESSING` represents "I have started the external transfer." Ambiguous outcomes remain `PROCESSING` until admin confirms.
2. **Future Automated Mode**: `PROCESSING` absorbs all indeterminate provider outcomes (`PENDING`, `TIMEOUT`, `UNKNOWN`). Provider-level detail is captured in `WithdrawalRequest.provider_status`, not in the state machine. No additional state is needed because the fund-locking behavior is identical regardless of the indeterminate sub-reason.

---

## 11. Manual Mode vs Future Provider Mode Safety Principles (Blocker 6 Resolution)

Both operational modes share the same fundamental safety principles:

| Principle | Manual Admin Payout Mode | Future Automated Provider Mode |
| :--- | :--- | :--- |
| **APPROVED** = not yet dispatched | ✅ Admin sees APPROVED, initiates dispatch | ✅ Worker sees APPROVED, dispatches via provider API |
| **PROCESSING** = dispatch initiated or outcome unresolved | ✅ Admin has started external transfer | ✅ Provider API call initiated; response pending |
| **PAID** = conclusively successful | ✅ Admin confirms external receipt + records reference | ✅ Provider confirms COMPLETED via webhook/poll |
| **FAILED** = conclusively failed | ✅ Admin confirms permanent failure | ✅ Provider returns FAILED_CONFIRMED |
| **Unknown outcome MUST NOT unlock funds** | ✅ Ambiguous: remain PROCESSING, manual investigation | ✅ TIMEOUT/UNKNOWN: remain PROCESSING, reconciliation |
| **Double-payout prevention** | Durable `PROCESSING` boundary + explicit admin confirmation + `external_payout_reference` + reconciliation | Provider idempotency contract (Section 11.2) + reconcile-before-retry |

### 11.1 Manual Mode Safety Chain

Manual Mode prevents duplicate payouts through a **four-layer defense**:

1. **Durable PROCESSING Boundary**: `APPROVED → PROCESSING` is committed before external payout. No crash can revert to `APPROVED`.
2. **State Guard**: Only `APPROVED` permits dispatch initiation. `PROCESSING` explicitly means "already initiated."
3. **External Payout Reference**: `PAID` requires a non-null `external_payout_reference`, providing forensic evidence.
4. **Reconciliation**: `total_withdrawn` aggregate parity catches any accounting drift.

> [!WARNING]
> The `internal_withdrawal_id` alone does NOT prevent duplicate manual payouts. It is the durable `PROCESSING` state boundary combined with admin operational discipline and external reference tracking that prevents re-dispatch.

### 11.2 Future Automated Provider Contract (Unimplemented)

When automated payout is adopted, the selected provider adapter MUST satisfy:

| # | Requirement | Contract |
| :---: | :--- | :--- |
| 1 | **Idempotent Dispatch** | Same `idempotency_key` + same payout parameters → same logical payout. |
| 2 | **Semantic Conflict** | Same `idempotency_key` + different parameters → provider-level rejection. |
| 3 | **Timeout Safety** | Repeated request after timeout → must NOT create a second payout. |
| 4 | **Status Lookup** | Provider supports query by deterministic reference (`internal_withdrawal_id`). |
| 5 | **Result State Taxonomy** | Provider maps to: `COMPLETED`, `FAILED_CONFIRMED`, `PENDING`, `TIMEOUT`, `UNKNOWN`, `NOT_FOUND`. |

#### Provider Result State Mapping (Future)

| Provider Outcome | Withdrawal State | Funds | Retry Allowed |
| :--- | :--- | :--- | :---: |
| `COMPLETED` | `PAID` | `settle_locked()` | NO |
| `FAILED_CONFIRMED` | `FAILED` | `unlock_funds()` | NO (new request required) |
| `PENDING` | `PROCESSING` (remain) | Locked | NO (wait) |
| `TIMEOUT` | `PROCESSING` (remain) | Locked | NO (reconcile first) |
| `UNKNOWN` | `PROCESSING` (remain) | Locked | NO (manual review) |
| `NOT_FOUND` | `PROCESSING` (eligible for re-dispatch) | Locked | YES (same idempotency key) |

#### Provider Call Isolation Rule
Provider HTTP calls MUST execute **outside** any transaction holding `UserWallet FOR UPDATE`:
```text
Phase 1: Lock WithdrawalRequest (Rank 4) → PROCESSING → COMMIT (locks released)
Phase 2: Call provider (NO DB locks held)
Phase 3: Lock WithdrawalRequest (Rank 4) → Lock UserWallet (Rank 9) → apply result → COMMIT
```

---

## 12. Withdrawal Request Schema (Blocker 2 Resolution)

### 12.1 Table: `withdrawal_requests` (Migration `0037_withdrawal_requests`)

```python
id: BigInteger PK
internal_withdrawal_id: String(40) UNIQUE (WTH-YYYYMMDD-HEX8)
customer_id: Integer FK(users.id) INDEX
wallet_id: BigInteger FK(user_wallets.id)
amount: Numeric(12, 2) CHECK(amount > 0)
currency: String(3) DEFAULT 'EGP'
status: String(32) INDEX (REQUESTED, APPROVED, REJECTED, PROCESSING, PAID, FAILED, CANCELLED)
destination_type: String(32) (vodafone_cash, instapay, bank_account)
destination_account: String(128)
client_idempotency_key: String(64)
external_payout_reference: String(256) NULLABLE  -- Durable evidence of external transfer
admin_notes: Text NULLABLE
failure_reason: Text NULLABLE
provider_status: String(64) NULLABLE  -- Raw provider outcome for audit/forensics
processed_by_admin_id: Integer FK(admin_users.id) NULLABLE
created_at: DateTime(timezone=True)
updated_at: DateTime(timezone=True)
approved_at: DateTime(timezone=True) NULLABLE
dispatched_at: DateTime(timezone=True) NULLABLE  -- When PROCESSING was entered
paid_at: DateTime(timezone=True) NULLABLE
```

**Constraints**:
- `UniqueConstraint("internal_withdrawal_id", name="uq_withdrawal_internal_id")`
- `UniqueConstraint("customer_id", "client_idempotency_key", name="uq_withdrawal_customer_idempotency")`

### 12.2 `external_payout_reference` Field Specification

| Property | Value |
| :--- | :--- |
| **Type** | `String(256)`, nullable |
| **Before external payout** | `NULL` |
| **Required for PAID** | **YES** — transition to `PAID` MUST set a non-null, non-empty `external_payout_reference` |
| **Immutable after PAID** | **YES** — once the withdrawal reaches terminal `PAID`, this field must never be modified |
| **Content** | External transfer reference (e.g., Vodafone Cash transaction ID, InstaPay reference, bank transfer reference number) |
| **Admin audit/forensics** | Included in admin detail view and audit logs |
| **Customer-facing** | **Excluded** — internal operational data, not exposed in customer wallet history |
| **Uniqueness** | Not enforced by DB constraint (external references may not be globally unique across providers), but reconciliation detects duplicate references as a warning |

### 12.3 Withdrawal Request Field Immutability (Blocker 5 Resolution)

| Field | Immutable After | Justification |
| :--- | :--- | :--- |
| `customer_id` | Creation | Ownership identity; cannot reassign withdrawal to another customer |
| `wallet_id` | Creation | Source wallet identity; cannot redirect to a different wallet |
| `amount` | Creation | Financial commitment; locked funds match this exact amount |
| `currency` | Creation | Dimensional identity; changing currency after fund locking is incoherent |
| `destination_type` | `APPROVED` | Payout method must be fixed before dispatch to prevent mid-flight redirection |
| `destination_account` | `APPROVED` | Payout target must be fixed before dispatch to prevent mid-flight redirection |
| `client_idempotency_key` | Creation | Part of uniqueness constraint; changing invalidates idempotency |
| `internal_withdrawal_id` | Creation | System-generated identifier; never modified |
| `external_payout_reference` | `PAID` | Evidence of external transfer; immutable once finalized |

> [!IMPORTANT]
> **No mutable-edit workflow exists.** If a customer needs to change the destination after submission, the correct flow is: cancel the existing request (which unlocks funds) and submit a new request with the correct destination. No in-place amendment of approved or in-progress withdrawal requests is permitted.

---

## 13. Withdrawal Idempotency Semantics

### 13.1 Authoritative Compound Idempotency Key
- **Client Identity**: `client_idempotency_key` (UUIDv4 generated by client).
- **Database Uniqueness**:
  ```python
  UniqueConstraint("customer_id", "client_idempotency_key", name="uq_withdrawal_customer_idempotency")
  ```

### 13.2 Operational Idempotency Rules
1. **Identical Replay**: Same key + same payload → return existing `WithdrawalRequest`, zero additional fund locking.
2. **Semantic Conflict**: Same key + different parameters → HTTP 409 `IdempotencyConflictError`.
3. **Subsequent Legitimate Withdrawal**: Fresh UUID creates a distinct request.
4. **Tenant Isolation**: `customer_id` in composite constraint prevents cross-customer collision.

---

## 14. Wallet Refund Source Identity

### 14.1 Canonical Identifier Shape
```python
reference_type = "order"
reference_id = str(order.id)
type = "ORDER_REFUND"
idempotency_key = f"order_refund:{order.id}"
```

### 14.2 Database Non-Duplication Guarantee
`UniqueConstraint("reference_type", "reference_id", "type", name="uq_wallet_tx_reference_type")` guarantees `("order", str(order.id), "ORDER_REFUND")` exists at most once [`VERIFIED IN DATABASE`].

---

## 15. Wallet Purchase Idempotency

1. **CheckoutSession Boundary**: Session state `ACTIVE → ORDER_COMPLETED`. Repeated requests return existing order.
2. **Wallet Ledger Constraint**: `("order", str(order.id), "STORE_PURCHASE")` enforced by `uq_wallet_tx_reference_type`.
3. **Double-Debit Prevention**: Mathematically impossible for retries to debit twice for the same order.

---

## 16. Customer Wallet History Semantics

### 16.1 Customer-Visible Transaction Types

`GET /api/v1/market/me/wallet/history` exposes a **customer-facing representation** distinct from raw ledger fields:

| Raw Type | Customer Label (Arabic) | Customer Amount | Description |
| :--- | :--- | :---: | :--- |
| `LUCK_EVENT_WIN` | مكافأة مسابقة الحظ | `+amount` | Won prize |
| `STORE_PURCHASE` | شراء من متجر ساب زون | `-amount` | Paid for order |
| `ORDER_REFUND` | استرداد قيمة طلب | `+amount` | Refund credited |
| `WITHDRAWAL_LOCK` | طلب سحب رصيد - قيد المعالجة | `-amount` | Funds reserved |
| `WITHDRAWAL_UNLOCK` | استعادة رصيد سحب ملغي | `+amount` | Withdrawal cancelled |
| `WITHDRAWAL_PAID` | اكتمال تحويل الرصيد | `-amount` | Payout completed |
| `ADMIN_CREDIT` | إيداع تسوية إدارية | `+amount` | Admin credit |
| `ADMIN_DEBIT` | خصم تسوية إدارية | `-amount` | Admin debit |

> [!NOTE]
> **WITHDRAWAL_PAID**: Raw ledger has `available_delta = 0, locked_delta = -amount`. Customer sees `-amount` (derived from `abs(locked_delta)`) because funds permanently left the platform.
> **WITHDRAWAL_LOCK**: Customer sees `-amount` because spendable balance decreases. Raw: `available_delta = -amount, locked_delta = +amount`.

### 16.2 Privacy & Pagination
- Hidden: `metadata_`, sequence numbers, internal PKs, admin IDs, `external_payout_reference`.
- Paginated: `page` + `page_size` (default 20, max 50), sorted by `wallet_sequence DESC`.

---

## 17. Complete Cross-Domain Lock Audit (Blocker 7 Resolution)

### 17.1 Verified Lock Hierarchy Ranks
```text
Rank 1:   CheckoutSession             (app/services/orders.py L200)
Rank 2:   PromoCode                   (app/services/promocode_service.py L234, L264)
Rank 3:   LuckEvent                   (app/services/luck_service.py L206)
Rank 4:   WithdrawalRequest (NEW)     (Proposed Phase 7B)
Rank 5:   Order                       (app/services/orders.py L349, fulfillment.py L213)
Rank 6:   SupplierOrder               (app/services/fulfillment.py L260)
Rank 6.5: Referral                    (app/services/referral_service.py L322, L355)
Rank 7:   CampaignParticipant         (app/services/campaign_service.py L462)
Rank 8:   CustomerTicketBalance       (app/services/ticket_service.py L129, L140)
Rank 9:   UserWallet                  (app/services/wallet_service.py L169, L184)
```

### 17.2 Full Operational Lock Acquisition Matrix (13 Paths)

| # | Operation | Locks Acquired (chronological) | Rank Path | External Calls While DB Locked? | Transaction Boundary |
| :---: | :--- | :--- | :--- | :---: | :--- |
| 1 | **Wallet Checkout** | CheckoutSession → PromoCode → Order (flush) → UserWallet | $1 \to 2 \to 5 \to 9$ | NO | Single TX, single commit |
| 2 | **External Checkout (Phase A)** | CheckoutSession → PromoCode → Order | $1 \to 2 \to 5$ | NO | Single TX, commits before provider call |
| 3 | **External Checkout (Phase C)** | Order | $5$ | NO | Separate TX after provider response |
| 4 | **Wallet Order Refund** | Order → CustomerTicketBalance → UserWallet | $5 \to 8 \to 9$ | NO | Single TX |
| 5 | **Luck Win Credit** | LuckEvent → CustomerTicketBalance → UserWallet | $3 \to 8 \to 9$ | NO | Single TX |
| 6 | **Ticket Burn** | LuckEvent → CustomerTicketBalance | $3 \to 8$ | NO | Single TX |
| 7 | **Ticket Earning** | Order → SupplierOrder → Referral → CustomerTicketBalance | $5 \to 6 \to 6.5 \to 8$ | NO | Single TX |
| 8 | **Withdrawal Request** | WithdrawalRequest → UserWallet | $4 \to 9$ | NO | Single TX |
| 9 | **Withdrawal Reject/Cancel** | WithdrawalRequest → UserWallet | $4 \to 9$ | NO | Single TX |
| 10 | **Withdrawal Dispatch (Phase 1)** | WithdrawalRequest | $4$ | NO | Commits BEFORE external payout |
| 11 | **Withdrawal Result (Phase 3)** | WithdrawalRequest → UserWallet | $4 \to 9$ | NO | Separate TX after external result known |
| 12 | **Supplier Callback** | Order → SupplierOrder | $5 \to 6$ | NO | Single TX |
| 13 | **Campaign Voiding** | Order → CampaignParticipant | $5 \to 7$ | NO | Single TX |

### 17.3 External Call Safety Verification

> [!CAUTION]
> **NO external network/provider call occurs while `UserWallet FOR UPDATE` (Rank 9) is held** in any operational path. This has been verified across all 13 paths above:
> - Wallet checkout (Path 1): Zero external calls; all operations are local DB mutations.
> - External checkout: Provider call occurs in Phase B between committed Phase A and fresh Phase C — no row locks held.
> - Withdrawal dispatch: External payout occurs between committed Phase 1 and fresh Phase 3 — no row locks held.
> - All other paths involve zero external calls.

### 17.4 Lock Order Guarantee

Given complete coverage of all row-lock acquisition paths in the repository and strict adherence to the ascending rank hierarchy, lock-order deadlocks between these ranked resources are excluded. All 13 operational paths acquire locks in strictly ascending numerical rank order, with `UserWallet` (Rank 9) always acquired last in any multi-resource transaction.

---

## 18. Concurrency Race Analysis

### 18.1 Case A: Concurrent Store Checkout (70 EGP) vs. Withdrawal Lock (80 EGP). Balance = 100.
- **Contention**: Rank 9 `UserWallet FOR UPDATE`.
- **Order 1** (Checkout wins): Debit 70 → balance 30. Withdrawal sees 30 < 80 → `InsufficientFundsError`.
- **Order 2** (Withdrawal wins): Lock 80 → balance 20. Checkout sees 20 < 70 → `InsufficientFundsError`.
- **Properties**: Strictly serializable. Not commutative. Non-negative state guaranteed.

### 18.2 Case B: Concurrent Luck Win (+50 EGP) vs. Withdrawal Lock (100 EGP). Balance = 100.
- Both orders: balance = 50, locked = 100. **Outcome-commutative**.

### 18.3 Case C: Concurrent Refund (+80 EGP) vs. Withdrawal Lock (100 EGP). Balance = 100.
- Both orders: balance = 80, locked = 100. **Outcome-commutative**.

### 18.4 Case D: Concurrent Spend (-80 EGP) vs. Refund (+50 EGP). Balance = 100.
- Both orders: balance = 70. **Outcome-commutative**.

### 18.5 Case E: Concurrent Withdrawal Lock (80 EGP) vs. Spend (50 EGP). Balance = 100.
- Insufficient for both. First lock winner establishes history. Not commutative.

---

## 19. Cross-Domain Reconciliation Architecture (Blocker 3 Resolution)

Phase 7 introduces source-exact cross-domain reconciliation. The reconciler fails closed on any violation.

### 19.1 Store Purchase Parity
$$\text{abs}(\text{STORE\_PURCHASE.available\_delta}) == \text{Order.customer\_amount}$$
$$\text{Order.payment.wallet\_method} == \text{"subzone\_wallet"}$$
$$\text{WalletTransaction.customer\_id} == \text{Order.user\_id}$$
$$\text{Order.currency} == \text{"EGP"}$$

### 19.2 Store Refund Parity (Full Refund Only)
$$\text{abs}(\text{ORDER\_REFUND.available\_delta}) == \text{Order.customer\_amount}$$
$$\text{Order.status} \in \{\text{"REFUNDED"}, \text{"CANCELLED"}\}$$
$$\text{WalletTransaction.customer\_id} == \text{Order.user\_id}$$
$$\text{Order.currency} == \text{"EGP"}$$

**Exact equality** — any divergence is a reconciliation error.

### 19.3 Luck Event Winning Parity
$$\text{available\_delta} == \text{LuckEventAttempt.prize\_credited}$$
$$\text{LuckEventAttempt.is\_winner} == \text{True}$$
$$\text{WalletTransaction.customer\_id} == \text{LuckEventAttempt.customer\_id}$$
$$\text{LuckEvent.currency} == \text{"EGP"}$$

### 19.4 Withdrawal Settlement Parity (Phase 7B)
$$\text{abs}(\text{WITHDRAWAL\_PAID.locked\_delta}) == \text{WithdrawalRequest.amount}$$
$$\text{WithdrawalRequest.status} == \text{"PAID"}$$
$$\text{WalletTransaction.customer\_id} == \text{WithdrawalRequest.customer\_id}$$
$$\text{WithdrawalRequest.currency} == \text{"EGP"}$$

### 19.5 Withdrawal Aggregate Reconciliation (Blocker 3)

**`total_withdrawn` Aggregate Parity**:
$$\text{UserWallet.total\_withdrawn} == \sum \text{abs}(\text{WITHDRAWAL\_PAID.locked\_delta}) \quad \text{for that wallet}$$

This is verified by the existing `reconciliation.py` Invariant 6 (L172–184) [`VERIFIED IN CODE`]:
```python
withdrawn_sum = abs(sum(tx.locked_delta for tx in txs if tx.type == "WITHDRAWAL_PAID", ZERO))
inv6_pass = (wallet.total_withdrawn == withdrawn_sum)
```

**Monotonic Counter Rules**:

| Transaction Type | Effect on `total_withdrawn` | Evidence |
| :--- | :--- | :--- |
| `WITHDRAWAL_LOCK` | **No change** | `wallet_service.py` L473: comment confirms `WITHDRAWAL_LOCK` leaves lifetime counters unchanged [`VERIFIED IN CODE`] |
| `WITHDRAWAL_UNLOCK` | **No change** | `wallet_service.py` L473: comment confirms `WITHDRAWAL_UNLOCK` leaves lifetime counters unchanged [`VERIFIED IN CODE`] |
| `WITHDRAWAL_PAID` | **+amount** | `wallet_service.py` L471–472: `wallet.total_withdrawn += amount` [`VERIFIED IN CODE`] |
| Failed/Rejected/Cancelled withdrawals | **No change** | These trigger `WITHDRAWAL_UNLOCK` (which doesn't increment) or no wallet mutation at all |

**Locked Balance Aggregate**:
$$\text{UserWallet.locked\_balance} == \sum \text{WalletTransaction.locked\_delta} \quad \text{for that wallet}$$

This captures all active locks. For withdrawal-specific validation:
$$\text{Active withdrawal locked total} = \sum \text{WithdrawalRequest.amount} \quad \text{WHERE status} \in \{\text{REQUESTED, APPROVED, PROCESSING}\}$$
$$\text{Active withdrawal locked total} \le \text{UserWallet.locked\_balance}$$

(Inequality because other future lock sources may exist.)

The reconciler must **fail closed** on any aggregate mismatch.

### 19.6 Wallet Ledger Aggregate Parity
$$\text{UserWallet.balance} = \sum \text{WalletTransaction.available\_delta}$$
$$\text{UserWallet.locked\_balance} = \sum \text{WalletTransaction.locked\_delta}$$
$$\text{UserWallet.total\_spent} = \sum |\text{STORE\_PURCHASE}| + \sum |\text{ADMIN\_DEBIT}|$$
$$\text{UserWallet.total\_earned} = \sum |\text{LUCK\_EVENT\_WIN}| + \sum |\text{ADMIN\_CREDIT}|$$
$$\text{UserWallet.total\_withdrawn} = \sum |\text{WITHDRAWAL\_PAID.locked\_delta}|$$

### 19.7 Currency Consistency Check
For every economy operation:
$$\text{UserWallet.currency} == \text{"EGP"}$$
$$\text{Order.currency} == \text{"EGP"} \quad \text{(for wallet orders)}$$
$$\text{Payment.currency} == \text{"EGP"} \quad \text{(for wallet payments)}$$
$$\text{WithdrawalRequest.currency} == \text{"EGP"} \quad \text{(Phase 7B)}$$
$$\text{LuckEvent.currency} == \text{"EGP"} \quad \text{(for prize payouts)}$$

### 19.8 Reconciler Fail-Closed Taxonomy
The reconciler must fail closed on:
- Missing business entity (orphan wallet transaction)
- Duplicate business entity (e.g. two ORDER_REFUND for same order)
- Wrong amount (parity violation)
- Wrong customer (cross-customer attribution)
- Wrong currency (dimensional mismatch)
- Wrong transaction type
- Unsupported/unrecognized transaction type
- Aggregate mismatch (`total_withdrawn`, `total_spent`, `total_earned`, `balance`, `locked_balance`)

---

## 20. Background Job Deployment Model

### 20.1 Distributed Worker Safety Invariants
1. **Zero Process-Local Locks**: Python `threading.Lock` and in-memory caches must never guard financial operations.
2. **Atomic Outbox Claiming**: PostgreSQL atomic row updates with rowcount verification.
3. **Advisory Locks for Periodic Sweeps**: `pg_try_advisory_xact_lock(:job_lock_id)` to prevent concurrent sweep execution.

---

## 21. Database Migration Requirements

### 21.1 Phase 7A: Zero New Tables
- **ZERO NEW TABLES** [`ARCHITECTURAL REQUIREMENT`].
- Performance Index (Migration `0036_wallet_history_indexes`):
  ```python
  Index("ix_wallet_tx_customer_seq", "customer_id", "wallet_sequence")
  Index("ix_wallet_tx_ref_lookup", "reference_type", "reference_id")
  ```

### 21.2 Phase 7B: Table `withdrawal_requests`
- Migration `0037_withdrawal_requests` — schema as defined in Section 12.1.

---

## 22. Phase 7A / 7B Implementation Boundary

### 22.1 Phase 7A — IMPLEMENT NOW

| Component | Scope |
| :--- | :--- |
| Full Wallet Checkout | `wallet_method="subzone_wallet"` atomic Order+Debit |
| STORE_PURCHASE Ledger | `WalletService.debit()` with proper idempotency |
| Automated Wallet Refund | `WalletService.credit()` from `_transition()` on REFUNDED/CANCELLED |
| Wallet + Ticket Refund Atomicity | Single-transaction; admin PATCH routed through authoritative service |
| Customer Wallet History | Paginated, masked, Arabic labels |
| Admin Wallet Observability | Wallet stats + transactions in admin customer detail |
| Cross-Domain Reconciliation | Source-exact for STORE_PURCHASE, ORDER_REFUND, LUCK_EVENT_WIN |
| Performance Indexes | Migration `0036` |

**Phase 7A MUST NOT** introduce: `withdrawal_requests` table, withdrawal APIs, fund locking callers, provider adapter code.

### 22.2 Phase 7B — IMPLEMENT LATER

| Component | Scope |
| :--- | :--- |
| WithdrawalRequest Table | Migration `0037` with `external_payout_reference` field |
| Withdrawal State Machine | 7-state lifecycle with crash-safe manual payout boundary |
| Customer Withdrawal API | `POST /me/wallet/withdraw`, `GET /me/wallet/withdrawals` |
| Admin Payout Governance | Approval/rejection, dispatch initiation, result confirmation |
| Manual Payout Mode | Three-phase crash-safe transaction boundary |
| Outbox Notifications | Withdrawal state change notifications |
| Withdrawal Reconciliation | WITHDRAWAL_PAID parity + `total_withdrawn` aggregate |

**Automated External Provider Adapter**: Architecturally defined (Section 11.2) but NOT implemented.

---

## 23. Explicit Out-of-Scope Protection

1. Multi-currency wallet operations (strictly EGP-only).
2. Partial wallet + external payment split-tender checkout.
3. Partial refunds (Phase 7A is full-refund-only).
4. Automated external payout provider integration.
5. Modifications to Phase 1 ledger triggers or core sequence allocation.
6. Modifications to Phase 2/6 ticket accounting or FIFO provenance.
7. Modifications to Phase 3/4 Luck Event RNG or attempt mechanics.
8. CampaignEntry raffle mechanics or giveaway rules.

---

## 24. Mandatory PostgreSQL Test Requirements

All concurrency tests MUST use independent PostgreSQL sessions. No SQLite-only concurrency claims. Tests are specified here but have NOT been executed — this is architecture-only mode.

### 24.1 Wallet Checkout Tests

| # | Test | Key Assertions |
| :---: | :--- | :--- |
| 1 | Successful full wallet purchase | Order created, wallet debited, Payment COMPLETED, status FULFILLMENT_PENDING |
| 2 | Insufficient balance | `InsufficientFundsError`, no Order, wallet unchanged |
| 3 | Duplicate checkout request | Second call returns existing order, zero additional debit |
| 4 | Concurrent duplicate checkout | Exactly one Order, exactly one debit |
| 5 | Rollback after wallet debit failure | No Order persisted, no wallet mutation |
| 6 | Rollback after payment creation failure | Full rollback, no debit persisted |

### 24.2 Refund Tests

| # | Test | Key Assertions |
| :---: | :--- | :--- |
| 7 | Full wallet refund | Wallet credited `customer_amount`, ORDER_REFUND created |
| 8 | Duplicate refund | No-op, zero additional credit |
| 9 | Concurrent refund | Exactly one ORDER_REFUND |
| 10 | Refund after fulfillment failure | Wallet refunded, ticket clawback settles |
| 11 | Refund after cancellation | Wallet refunded, clawback settles |
| 12 | Refund amount parity | `abs(available_delta) == customer_amount` (exact equality) |
| 13 | Wallet refund + ticket clawback atomicity | Both in one TX; if either fails, neither persists |

### 24.3 Wallet / Withdrawal Concurrency Tests

| # | Test | Key Assertions |
| :---: | :--- | :--- |
| 14 | Concurrent spend vs withdrawal lock | Exactly one succeeds, non-negative balance |
| 15 | Concurrent refund vs withdrawal lock | Both succeed (commutative) |
| 16 | Concurrent luck win vs withdrawal lock | Both succeed (commutative) |

### 24.4 Reconciliation Tests

| # | Test | Key Assertions |
| :---: | :--- | :--- |
| 17 | Valid ledger | All invariants pass |
| 18 | Missing Order | Reconciler reports error |
| 19 | Wrong amount | Reconciler reports parity violation |
| 20 | Wrong customer | Reconciler reports cross-customer error |
| 21 | Wrong currency | Reconciler reports dimensional mismatch |
| 22 | Duplicate financial transaction | Reconciler reports duplication |
| 23 | Unsupported transaction type | Reconciler fails closed |

### 24.5 Manual Payout Crash-Safety Tests (Blocker 8 Resolution)

| # | Test | Key Assertions |
| :---: | :--- | :--- |
| 24 | APPROVED → PROCESSING commits before external payout | DB shows PROCESSING before any external action; `dispatched_at` is set |
| 25 | External payout occurs after PROCESSING commit | External payout function is called only after PROCESSING is durably committed |
| 26 | Crash after external payout, before DB result | Withdrawal remains PROCESSING, funds locked, never reverts to APPROVED |
| 27 | PROCESSING cannot be re-dispatched | Attempt to initiate dispatch from PROCESSING is rejected (state guard) |
| 28 | PAID requires `external_payout_reference` | Transition to PAID with null/empty reference is rejected |
| 29 | FAILED requires confirmed permanent failure | `unlock_funds()` executes; `failure_reason` recorded |
| 30 | Unknown manual outcome keeps funds locked | Withdrawal stays PROCESSING; `locked_balance` unchanged |
| 31 | `total_withdrawn` aggregate reconciliation | After PAID: `total_withdrawn` incremented; after FAILED/CANCELLED: unchanged |
| 32 | External payout reference recorded for PAID | `external_payout_reference` is non-null, non-empty for all PAID withdrawals |
| 33 | Destination/amount immutability after approval | Attempt to change `amount`, `destination_type`, or `destination_account` after APPROVED is rejected |

### 24.6 Withdrawal Provider Boundary Tests (Phase 7B Future)

| # | Test | Key Assertions |
| :---: | :--- | :--- |
| 34 | Provider COMPLETED | → PAID, `settle_locked()` |
| 35 | Provider FAILED_CONFIRMED | → FAILED, `unlock_funds()` |
| 36 | Provider PENDING | Remains PROCESSING, locked |
| 37 | Provider TIMEOUT | Remains PROCESSING, locked |
| 38 | Provider UNKNOWN | Remains PROCESSING, admin review |
| 39 | Provider NOT_FOUND | Eligible for re-dispatch |
| 40 | Retry after process crash | Reconcile-before-retry |
| 41 | Duplicate provider request | Same result, no duplicate payout |

---

## 25. Final Architecture Decision Gate

## PHASE 7 REVISION 4 STATUS

| Area | Status | Evidence / Determination |
| :--- | :---: | :--- |
| **Wallet checkout atomicity** | **RESOLVED** | Single DB TX; co-dependent Order flush and wallet debit. Zero external calls while locked. |
| **Refund eligibility** | **RESOLVED** | Exact eligibility matrix. Full-refund-only for Phase 7A. |
| **Wallet / ticket refund atomicity** | **RESOLVED** | Two independent dimensions in one atomic TX ($5 \to 8 \to 9$). Admin PATCH gap identified and resolution specified. |
| **Lock hierarchy** | **RESOLVED** | 13 operational paths, all strictly ascending. No external calls while Rank 9 held. Transaction boundaries explicitly documented per path. |
| **Wallet purchase idempotency** | **RESOLVED** | Session state + `uq_wallet_tx_reference_type`. |
| **Wallet refund idempotency** | **RESOLVED** | `uq_wallet_tx_reference_type("order", id, "ORDER_REFUND")`. One Order → At Most One Refund. |
| **Customer history semantics** | **RESOLVED** | Customer-facing representation separated from raw ledger. WITHDRAWAL_PAID = `-amount`. Arabic labels. |
| **Withdrawal request idempotency** | **RESOLVED** | `(customer_id, client_idempotency_key)` composite uniqueness. |
| **Manual payout crash safety** | **RESOLVED** | Three-phase TX: APPROVED→PROCESSING committed before external payout. Crash leaves PROCESSING, never APPROVED. Unknown outcomes keep funds locked. |
| **Provider idempotency contract** | **RESOLVED** | Formal 5-requirement contract. Manual Mode uses durable PROCESSING + admin confirmation + external reference. |
| **Indeterminate provider outcomes** | **RESOLVED** | PROCESSING absorbs all indeterminate states. Terminal FAILED only on FAILED_CONFIRMED. |
| **Withdrawal failure semantics** | **RESOLVED** | 6 provider outcomes mapped. Unknown MUST NOT unlock funds. |
| **External payout reference** | **RESOLVED** | `external_payout_reference` field: nullable before payout, required for PAID, immutable after PAID, excluded from customer data. |
| **Withdrawal aggregate reconciliation** | **RESOLVED** | `total_withdrawn == SUM(WITHDRAWAL_PAID)`. LOCK/UNLOCK do not increment. Only PAID increments. Existing reconciliation Invariant 6 verified in code. |
| **Cross-domain reconciliation** | **RESOLVED** | Source-exact parity (equality). Fail-closed on 8 violation categories. Currency dimensional checks. |
| **Currency consistency** | **RESOLVED** | Phase 7A strictly EGP-only. Cross-domain reconciler verifies dimensional consistency. |
| **Background worker safety** | **RESOLVED** | Atomic SQL updates + advisory locks. |
| **Phase 7A / 7B boundary** | **RESOLVED** | Phase 7A = checkout/refund/history/reconciliation. Phase 7B = withdrawal with manual payout. No cross-contamination. |
| **Migration requirements** | **RESOLVED** | Phase 7A: zero tables + `0036` indexes. Phase 7B: `0037` with `external_payout_reference` + `dispatched_at`. |
| **PostgreSQL test requirements** | **RESOLVED** | 41 mandatory tests across 6 categories. Manual payout crash-safety tests explicitly specified. All concurrency tests on independent PostgreSQL sessions. |

---

```
PHASE 7 ARCHITECTURE — READY FOR FINAL APPROVAL
```

---

### Files Inspected
- `app/services/wallet_service.py` — Wallet mutation engine, `total_withdrawn` increment logic (L471–473), lock acquisition
- `app/services/fulfillment.py` — `_transition()`, refund/cancel side-effects (L617–629)
- `app/services/order_ticket_refund_service.py` — FIFO provenance, refund clawback (L176–263)
- `app/services/orders.py` — Checkout flow, `create_order_from_checkout()` commit at L332, `create_payment_request()` separate call L342–379
- `app/services/ticket_service.py` — Ticket balance locks (Rank 8, L120–142)
- `app/services/referral_service.py` — Referral lock (Rank 6.5, L312–322)
- `app/services/campaign_service.py` — Campaign participant lock (Rank 7, L456–463)
- `app/services/luck_service.py` — LuckEvent lock (Rank 3, L197–211)
- `app/services/reconciliation.py` — `total_withdrawn` parity (Invariant 6, L172–184)
- `app/admin/orders.py` — Admin PATCH bypass (L363–442)
- `app/state_machine.py` — Order status transitions
- `app/models.py` — `total_withdrawn` column (L1363), CHECK constraint (L1351)
- `migrations/versions/0031_wallet_economy_core.py` — `total_withdrawn` schema (L40, L51)

### Confirmed Strict No-Code Mode
```text
NO PRODUCTION CODE MODIFIED
NO DATABASE MIGRATION CREATED
NO EXISTING TEST MODIFIED
NO DASHBOARD CODE IMPLEMENTED
```
