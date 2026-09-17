# Phase 7A — Final Production Gap Audit
## Revision 5 — Pre-Production Hardening Review
### Wallet Economy v2.7 — Subzone Market

**Audit Timestamp**: 2026-09-17T08:35:00Z  
**Audit Standard**: Subzone Universal Operating Rules + Financial Invariants Architecture  
**Audit Scope**: Phase 7A Actual Codebase, Database Constraints, PostgreSQL 16 Concurrency, Transaction Lifecycles, and Scope Parity  
**Audit Outcome**: **PHASE 7A — NOT APPROVED FOR PRODUCTION**

---

## 1. Executive Summary

A deep forensic semantic, transactional, concurrency, integrity, and scope audit of Phase 7A was conducted directly against the actual codebase (`app/`, `migrations/`, `tests/`, `admin-dashboard/`).

While all 29 Phase 7A unit/integration tests and 86 baseline economy tests pass, and TypeScript compiles with 0 errors, **the audit revealed two CRITICAL findings and one HIGH concurrency defect** that prevent immediate production deployment:

1. **[CRITICAL] Premature Commits in `checkout_with_wallet()` Call Graph & Anti-Fraud Collision**:
   `checkout_with_wallet()` invokes `ReferralService.handle_order_completed(order)` within its transaction boundary. `handle_order_completed()` executes unconditional `self.db.commit()` statements (lines 259 and 299 of `app/services/referral_service.py`), breaking transaction atomicity. Furthermore, `referral_service.py` line 241 lacks `"WLLT"` in its exemption set `{"", "FREE", "STAR"}`, causing ANY referee paying with Subzone Wallet to falsely trigger anti-fraud against any previous wallet purchase by their referrer, falsely rejecting valid referrals and committing midway through checkout.
2. **[CRITICAL] Asymmetric Reconciliation Engine (Missing `Order -> WalletTransaction` Verification)**:
   `reconcile_cross_domain()` only traverses forward from `UserWallet -> WalletTransaction -> Order`. It does **not** query orders or payments. If a wallet-funded order exists without a `STORE_PURCHASE` ledger transaction, or if a refunded wallet order is missing its `ORDER_REFUND` transaction, `reconcile_cross_domain()` fails to detect the anomaly and silently reports the wallet as healthy.
3. **[HIGH] Stale ORM State on PostgreSQL `FOR UPDATE` Unblock in `admin_transition_order()`**:
   `admin_transition_order()` locks `Order` via `select(Order).where(Order.id == order_id).with_for_update()` without `.execution_options(populate_existing=True)`. Because `patch_order` pre-fetches the order into SQLAlchemy's identity map (`db.get(Order, order_id)`), when concurrent admin requests serialize on PostgreSQL, unblocked threads read stale cached `order.status` attributes, failing state machine validation and crashing with HTTP 409 Conflict instead of executing the idempotent return path.

---

## 2. Findings Matrix

| Finding ID | Classification | Nature | Affected File & Lines | Invariant Violated |
| :--- | :--- | :--- | :--- | :--- |
| **FIND-01** | **CRITICAL** | `TRANSACTION GAP` & `IMPLEMENTATION BUG` | `app/services/orders.py:416`<br>`app/services/referral_service.py:241, 259, 299` | Transaction atomicity; Single commit; Anti-fraud correctness |
| **FIND-02** | **CRITICAL** | `RECONCILIATION GAP` | `app/services/reconciliation.py:353-692` | Fail-closed cross-domain reconciliation; Complete auditability |
| **FIND-03** | **HIGH** | `CONCURRENCY GAP` | `app/services/fulfillment.py:727-735`<br>`app/admin/orders.py:373` | Concurrency serialization; Fresh ORM state; Idempotent replay |
| **FIND-04** | **MEDIUM** | `TRANSACTION GAP` | `app/admin/orders.py:392, 415`<br>`app/services/admin_audit.py:49` | Administrative audit durability across process crash |
| **FIND-05** | **MEDIUM** | `TEST GAP` | `tests/test_phase7a_*.py` | Comprehensive negative fault injection coverage |

---

## 3. Detailed Forensic Analysis

### Finding FIND-01: Premature Commits in `checkout_with_wallet()` & Anti-Fraud False-Positive Collision

- **Severity**: **CRITICAL**
- **Affected Path**: [`app/services/orders.py:416`](file:///d:/subzone_market/app/services/orders.py#L416) calling [`app/services/referral_service.py:208-300`](file:///d:/subzone_market/app/services/referral_service.py#L208-L300).
- **Mechanism**:
  1. `checkout_with_wallet()` initiates an atomic transaction with lock hierarchy Rank 1 `CheckoutSession` $\to$ Rank 2 `PromoCode` $\to$ Rank 5 `Order` $\to$ Rank 9 `UserWallet`.
  2. On line 416, it calls:
     ```python
     ReferralService(self.db, self.settings).handle_order_completed(order)
     ```
  3. Inside `handle_order_completed()`, if the purchasing customer is an unconverted referee:
     - It inspects `order.payment.wallet_number_last4` (`"WLLT"`).
     - Line 241 checks:
       ```python
       if ref_last4 not in {"", "FREE", "STAR"}:
       ```
       Because `"WLLT"` is **not** in this set, anti-fraud queries whether the referrer ever had a payment with `wallet_number_last4 == "WLLT"`.
     - If the referrer ever made ANY wallet purchase on Subzone Market, their payment also has `wallet_number_last4 == "WLLT"`.
     - Anti-fraud matches on the string `"WLLT"`, logs `ANTI_FRAUD_TRIGGERED`, sets `referral.status = "REJECTED"`, and executes:
       ```python
       self.db.commit()  # Line 259!
       ```
     - Even if the referrer never used a wallet, upon granting referral chances, line 299 executes:
       ```python
       self.db.commit()  # Line 299!
       ```
  4. **Transactional Impact**: This executes an independent `commit()` midway through checkout prior to Step 9 (`self.db.commit()`). If any subsequent operation fails (e.g. promocode usage logging, notification queue, or session flush), the outer `except Exception: self.db.rollback()` CANNOT undo the wallet debit, payment creation, or order creation.
- **Reproduction Scenario**:
  - Customer A refers Customer B.
  - Customer A purchases an order using Subzone Wallet (`wallet_number_last4="WLLT"`).
  - Customer B makes their first purchase using Subzone Wallet (`wallet_number_last4="WLLT"`).
  - Customer B's referral conversion triggers anti-fraud due to matching `"WLLT"`, falsely rejecting Customer B's referral and committing the database session midway through `checkout_with_wallet()`.
- **Required Correction**:
  1. In `app/services/referral_service.py`, add `"WLLT"` to the exemption set: `if ref_last4 not in {"", "FREE", "STAR", "WLLT"}:`.
  2. In `handle_order_completed()`, support a `caller_owns_commit: bool = False` parameter (or use `flush()` exclusively) so callers managing their own transaction boundary (like `checkout_with_wallet`) never suffer premature commits.

---

### Finding FIND-02: Asymmetric Reconciliation Engine (Missing Reverse `Order -> WalletTransaction` Parity)

- **Severity**: **CRITICAL**
- **Affected Path**: [`app/services/reconciliation.py:353-692`](file:///d:/subzone_market/app/services/reconciliation.py#L353-L692).
- **Mechanism**:
  1. `ReconciliationService.reconcile_cross_domain()` iterates:
     ```python
     for wallet in wallets:
         txs = select(WalletTransaction).where(WalletTransaction.wallet_id == wallet.id)...
         for tx in txs:
             if tx.type == "STORE_PURCHASE":
                 # checks Order exists
             elif tx.type == "ORDER_REFUND":
                 # checks Order exists
     ```
  2. This is purely forward verification (`WalletTransaction -> Order`).
  3. It **completely omits reverse verification** (`Order / Payment -> WalletTransaction`):
     - If an order exists with `payment.wallet_method == 'subzone_wallet'` and `payment.status == 'COMPLETED'`, but the `STORE_PURCHASE` ledger transaction was never inserted or was deleted, `reconcile_cross_domain()` does not check orders, and the audit reports `is_valid: True`.
     - If an order with `payment.wallet_method == 'subzone_wallet'` has transitioned to `REFUNDED` or `CANCELLED`, but no `ORDER_REFUND` ledger transaction was inserted, `reconcile_cross_domain()` does not check refunded orders, and reports `is_valid: True`.
  4. In addition, while line 549 tracks `refunded_order_ids: set[str] = set()` to catch duplicate refunds, there is **no** `purchased_order_ids: set[str] = set()` to catch duplicate `STORE_PURCHASE` transactions for the same order across wallets.
- **Reproduction Scenario**:
  - Insert an `Order` and `Payment(wallet_method="subzone_wallet", status="COMPLETED")`.
  - Do not insert a `STORE_PURCHASE` transaction into `wallet_transactions`.
  - Run `reconcile_cross_domain()`. The engine reports `is_valid: True` despite 100% financial drift.
- **Required Correction**:
  - In `reconcile_cross_domain()`, add a reverse sweep:
    1. Query all `Payment` rows where `wallet_method == "subzone_wallet"` and `status in ("COMPLETED", "REFUNDED")`. Verify every corresponding `Order` has exactly one `STORE_PURCHASE` in `wallet_transactions`.
    2. Query all `Order` rows where `status in ("REFUNDED", "CANCELLED")` and `payment.wallet_method == "subzone_wallet"`. Verify every such order has exactly one `ORDER_REFUND` in `wallet_transactions`.
    3. Add duplicate purchase tracking across `STORE_PURCHASE` entries in the forward loop.

---

### Finding FIND-03: Stale ORM State on PostgreSQL `FOR UPDATE` Unblock in `admin_transition_order()`

- **Severity**: **HIGH**
- **Affected Path**: [`app/services/fulfillment.py:727-735`](file:///d:/subzone_market/app/services/fulfillment.py#L727-L735) and [`app/admin/orders.py:373`](file:///d:/subzone_market/app/admin/orders.py#L373).
- **Mechanism**:
  1. In `app/admin/orders.py`, `patch_order` executes:
     ```python
     order = db.get(Order, order_id)  # Loads order into Session identity map
     ```
  2. It then delegates to `fulfillment.admin_transition_order()`, which executes:
     ```python
     order = self.db.scalar(
         select(Order).where(Order.id == order_id).with_for_update()
     )
     ```
     **without** `.execution_options(populate_existing=True)`.
  3. When two concurrent admin requests target the same order, Admin 1 acquires the PostgreSQL row lock and transitions the order (e.g. from `FULFILLMENT_PENDING` to `CANCELLED`), then commits.
  4. Admin 2 unblocks from PostgreSQL `FOR UPDATE`. Because `populate_existing=True` is missing, SQLAlchemy returns the cached `Order` instance from Session 2's identity map **without updating its attributes**.
  5. Admin 2 evaluates `old_status = order.status`, which is still stale (`FULFILLMENT_PENDING`).
  6. Line 734 `if old_status == target.value:` fails.
  7. Line 737 calls `validate_transition("FULFILLMENT_PENDING", "CANCELLED")`, which raises `InvalidTransition`.
  8. Admin 2 receives an unexpected HTTP 409 error instead of the idempotent success return `(CANCELLED)`.
- **Live Empirical Evidence (PostgreSQL 16)**:
  ```text
  Worker 2 read status WITHOUT populate_existing: FULFILLMENT_PENDING (STALE)
  Worker 2 read status WITH populate_existing: CANCELLED (FRESH)
  ```
- **Required Correction**:
  Add `.execution_options(populate_existing=True)` to line 729 of `app/services/fulfillment.py`:
  ```python
  order = self.db.scalar(
      select(Order)
      .where(Order.id == order_id)
      .with_for_update()
      .execution_options(populate_existing=True)
  )
  ```

---

### Finding FIND-04: Administrative Audit Durability Across Process Boundary

- **Severity**: **MEDIUM**
- **Affected Path**: [`app/admin/orders.py:392, 415`](file:///d:/subzone_market/app/admin/orders.py#L392)
- **Mechanism**:
  `admin_transition_order()` commits the order status change, ticket clawback, and wallet refund at line 748 of `fulfillment.py`. `log_admin_audit()` is called on line 415 of `admin/orders.py` in a separate transaction (`commit=True`). If the process crashes or an unhandled DB error occurs between line 392 and line 415, the financial state change is committed, but `AdminAuditLog` is missing. (Order-level `AuditLog` is committed atomically inside `_transition`).
- **Required Correction**:
  Pass `admin_user_id` and request details into `admin_transition_order()` so that `AdminAuditLog` is added with `commit=False` and committed in the exact same atomic transaction as the status transition and wallet refund.

---

### Finding FIND-05: Missing Fault-Injection Negative Coverage in Test Suite

- **Severity**: **MEDIUM**
- **Affected Path**: `tests/test_phase7a_*.py`
- **Mechanism**:
  While happy paths and PostgreSQL concurrency stress tests pass, the test suite lacks explicit fault injection (mock/monkeypatch raising `RuntimeError`) during:
  - Step 6 `Payment` instantiation inside `checkout_with_wallet`.
  - Step 7 `_transition` inside `checkout_with_wallet`.
  - `OrderTicketRefundService.process_order_refund_clawback` inside refund transition.
  - `_process_wallet_refund_if_eligible` inside refund transition.
- **Required Correction**:
  Add a dedicated unit test suite `tests/test_phase7a_fault_injection.py` asserting transactional rollback when any intermediate step raises an exception.

---

## 4. Final Production Invariant Matrix

| Invariant | Authority Layer | Verified? | Concurrency Proof | Severity / Status |
| :--- | :--- | :---: | :---: | :--- |
| **Wallet Solvency** | `WalletService._execute_mutation` | **YES** | Proven on PG16 (5 racers against 100 EGP balance) | PASS |
| **Wallet Debit Atomicity** | `OrderService.checkout_with_wallet` | **FAIL** | Broken by `ReferralService` intermediate commits | **CRITICAL (FIND-01)** |
| **Purchase Idempotency** | `uq_wallet_tx_reference_type` + `uq_payments_idempotency` | **YES** | Schema constraint + application check | PASS |
| **Refund Idempotency** | `uq_wallet_tx_reference_type` | **YES** | Proven on PG16 (5 parallel refund workers) | PASS |
| **Ticket Clawback Atomicity** | `OrderTicketRefundSettlement.order_id` (PK) | **YES** | Proven on PG16 (FIFO lot recalculation) | PASS |
| **Order State Machine** | `app/state_machine.py` | **YES** | `validate_transition` strictly enforced | PASS |
| **Admin Transition Safety** | `FulfillmentService.admin_transition_order` | **PARTIAL** | Stale ORM identity map without `populate_existing` | **HIGH (FIND-03)** |
| **Wallet Ledger Parity** | `ReconciliationService.reconcile_wallet` | **YES** | All 8 Phase 1 invariants verified | PASS |
| **Cross-Domain Parity** | `ReconciliationService.reconcile_cross_domain` | **FAIL** | Lacks reverse `Order -> Wallet` reconciliation | **CRITICAL (FIND-02)** |
| **Customer Isolation** | JWT `customer.id` filtering | **YES** | Verified in `customer_api.py` | PASS |
| **Admin Authorization** | FastAPI `get_current_admin` | **YES** | Read-only endpoints and RBAC verified | PASS |
| **Ledger Immutability** | PostgreSQL Triggers (`trg_wallet_transactions_immutable`) | **YES** | Immutability triggers active and verified | PASS |
| **Lock Ordering** | Rank 1 $\to$ 2 $\to$ 5 $\to$ 8 $\to$ 9 | **YES** | Strictly ascending, zero inversion observed | PASS |
| **EGP Isolation** | Domain filters & schema constraints | **YES** | Multi-currency mixing prevented | PASS |

---

## 5. Scope Audit

- **Phase 7B Strictly Deferred**:
  - `WithdrawalRequest` model: **ABSENT (0 occurrences)**
  - Migration 0037: **ABSENT (0 files)**
  - Customer withdrawal endpoints: **ABSENT (0 endpoints)**
  - Admin withdrawal dashboard / payout workflows: **ABSENT (0 workflows)**
  - Payout provider adapters / external HTTP calls: **ABSENT (0 integrations)**
- **Preserved Foundation Systems**:
  - Luck Event RNG: Untouched
  - Phase 3 Settlement: Untouched
  - Phase 2 Ticket Sources: Untouched
  - Immutability Triggers: Untouched

---

## 6. Migration 0036 Verification Summary

- **PostgreSQL 16 Upgrade/Downgrade Lifecycle**:
  - `0035 -> 0036`: Successfully created `ix_wallet_tx_customer_seq` on `(customer_id, wallet_sequence)` and `ix_wallet_tx_ref_lookup` on `(reference_type, reference_id)`.
  - `0036 -> 0035`: Cleanly dropped both indexes with zero orphan constraints.
  - Re-upgrade to `0036`: Cleanly re-applied.
- **Pre-Migration Bootstrap**:
  - Requires `scripts/widen_alembic_version.py` prior to `alembic upgrade head` in PostgreSQL environments (due to revision ID string lengths exceeding standard Alembic default `VARCHAR(32)`).

---

## 7. Audit Conclusion & Decision

**PHASE 7A — NOT APPROVED FOR PRODUCTION**

Production approval is withheld due to:
1. **FIND-01 (CRITICAL)**: Premature commits in `ReferralService.handle_order_completed` during `checkout_with_wallet()` and `"WLLT"` anti-fraud false-positive collision.
2. **FIND-02 (CRITICAL)**: Asymmetric reconciliation in `ReconciliationService.reconcile_cross_domain()` (missing reverse `Order -> WalletTransaction` parity).
3. **FIND-03 (HIGH)**: Missing `.execution_options(populate_existing=True)` on `Order` row lock in `admin_transition_order()`.

Per **Rule 1 (Audit Only)**, no source code or database changes have been implemented. Remediation must be executed and re-audited before production release.
