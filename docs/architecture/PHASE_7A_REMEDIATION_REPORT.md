# Phase 7A — Remediation Report

## Revision 7 — Production Approval Gate

### Wallet Economy v2.7 — Subzone Market

---

## 1. Executive Verdict

```text
================================================================================
PHASE 7A — PRODUCTION APPROVED
================================================================================
FINAL REMEDIATION AUDIT: PASSED

FIND-01: RESOLVED
FIND-02: RESOLVED
FIND-03: RESOLVED

WALLET CHECKOUT ATOMICITY: PASSED
REFERRAL INTEGRATION: PASSED
REFUND + TICKET CLAWBACK ATOMICITY: PASSED
BIDIRECTIONAL RECONCILIATION: PASSED
ADMIN CONCURRENCY: PASSED
POSTGRESQL 16 CONCURRENCY: PASSED
PHASE 1–6 REGRESSION: PASSED
SCOPE AUDIT: PASSED

NO UNRESOLVED CRITICAL FINDINGS
NO UNRESOLVED HIGH FINDINGS
```

---

## 2. FIND-01 Remediation: Referral Transaction Boundary & Anti-Fraud Sentinel

### Root Cause
1. **Premature Commits**: In `app/services/referral_service.py`, `handle_order_completed()` called unconditional `self.db.commit()` statements upon fraud rejection (`line 259`) and upon chance generation (`line 299`). When invoked from `checkout_with_wallet()` (`app/services/orders.py:416`), this committed the `Order`, `Payment`, and `STORE_PURCHASE` wallet debit prematurely before subsequent operations (e.g. `PromoCodeService.record_usage()`) completed. An unhandled exception downstream could not roll back the wallet debit.
2. **Anti-Fraud False-Positive Collision**: `referral_service.py:241` checked `if ref_last4 not in {"", "FREE", "STAR"}:`. Because Subzone Wallet payments set `Payment.wallet_number_last4 = "WLLT"`, any referee paying with Subzone Wallet whose referrer previously used Subzone Wallet matched on `Payment.wallet_number_last4 == "WLLT"`. Legitimate referrals were falsely marked `REJECTED`, and line 259 executed premature commit.

### Remediation
1. **Caller-Owned Commit Support**:
   Updated `ReferralService.handle_order_completed()` in `app/services/referral_service.py`:
   ```python
   def handle_order_completed(
       self, order: Order, caller_owns_commit: bool = False
   ) -> list[ReferralChance]:
   ```
   * When `caller_owns_commit=True`: `self.db.commit()` is replaced with `self.db.flush()`.
   * When `caller_owns_commit=False`: Preserves legacy behavior (`self.db.commit()`).
2. **Anti-Fraud Guard**:
   * Evaluated `is_internal_wallet = (order.payment is not None and order.payment.wallet_method == "subzone_wallet")`.
   * Skipped same-phone anti-fraud matching entirely for `subzone_wallet`.
   * Added `"WLLT"` to the excluded sentinel set: `if ref_last4 not in {"", "FREE", "STAR", "WLLT"}:`.
3. **Checkout Integration**:
   Updated `checkout_with_wallet()` in `app/services/orders.py`:
   * Called `ReferralService(self.db, self.settings).handle_order_completed(order, caller_owns_commit=True)`.
   * Removed exception-swallowing blocks around referral and promo code handling so failures propagate to the outer `except Exception: self.db.rollback(); raise` handler, guaranteeing atomic rollback of the entire checkout transaction.

### Tests Verified
* `test_wallet_referral_with_wallet_funded_referrer`: Verified that when both referrer and referee pay via Subzone Wallet, the referral transitions to `CONVERTED` and is NOT rejected.
* `test_promo_failure_rolls_back_wallet_checkout`: Verified that a downstream failure in `PromoCodeService.record_usage()` rolls back wallet debit, payment, and order records completely.
* `test_referral_failure_rolls_back_wallet_checkout`: Verified that an exception in referral handling rolls back the entire checkout transaction.
* `test_legacy_referral_service_commits_when_caller_owns_commit_false`: Verified that legacy callers without `caller_owns_commit=True` retain independent commits.

---

## 3. FIND-02 Remediation: Bidirectional Cross-Domain Reconciliation

### Root Cause
`ReconciliationService.reconcile_cross_domain()` only walked existing rows in `wallet_transactions`. If a completed wallet order existed but its `STORE_PURCHASE` ledger transaction was missing (due to manual tampering, backup recovery defect, or partial commit), reconciliation returned `is_valid=True`. Furthermore, `reconciliation.py` lacked duplicate detection for `STORE_PURCHASE` across wallets.

### Remediation
Updated `app/services/reconciliation.py`:
1. **Duplicate Purchase Check**: Added `purchased_order_ids: set[str] = set()` to track order references during forward transaction inspection, raising `Store Purchase Duplicate Check` failure if duplicate `STORE_PURCHASE` entries appear.
2. **Reverse Order $\to$ Wallet Parity Check**: Added step 4 to `reconcile_cross_domain()`:
   ```python
   q_orders = (
       select(Order)
       .join(Payment)
       .where(
           Payment.wallet_method == "subzone_wallet",
           Payment.status.in_(["COMPLETED", "REFUNDED"]),
       )
   )
   if wallet_id is not None:
       q_orders = q_orders.where(Order.user_id == wallet.customer_id)
   ```
   For each qualifying order, queries `WalletTransaction` for matching `STORE_PURCHASE` records and verifies:
   * Existence: Exactly 1 `STORE_PURCHASE` transaction exists.
   * Amount parity: `abs(tx.available_delta) == order.customer_amount`.
   * Customer parity: `tx.customer_id == order.user_id`.
   * Currency parity: `tx.currency == "EGP"`.

### Tests Verified
* `test_reconciliation_missing_store_purchase_detected`: Missing `STORE_PURCHASE` fails with `Wallet Purchase Transaction Existence` error (`0 found`).
* `test_reconciliation_duplicate_store_purchase_detected`: Duplicate `STORE_PURCHASE` fails with `Store Purchase Duplicate Check` error.
* `test_reconciliation_orphan_store_purchase_detected`: `STORE_PURCHASE` with nonexistent order fails.
* `test_reconciliation_purchase_customer_mismatch`: Cross-customer attribution fails.
* `test_reconciliation_purchase_amount_mismatch`: Amount discrepancy fails.
* `test_reconciliation_wallet_funded_order_valid_pass`: Clean order and matching ledger transaction pass.

---

## 4. FIND-03 Remediation: Stale ORM State on PostgreSQL `FOR UPDATE` Unblock

### Root Cause
In `app/services/fulfillment.py:727-735`, `admin_transition_order()` locked orders using `select(Order).where(Order.id == order_id).with_for_update()`. If an earlier step (e.g. `app/admin/orders.py:373` `db.get(Order, order_id)`) loaded the `Order` into the SQLAlchemy identity map before a concurrent transaction committed a transition to `CANCELLED`, SQLAlchemy re-used the cached instance on lock acquisition, reading stale `old_status = "FULFILLMENT_PENDING"`. It then bypassed the idempotent early return (`old_status == target.value`) and attempted duplicate transition, raising `InvalidTransition` (HTTP 409 Conflict).

### Remediation
Updated `app/services/fulfillment.py:727-731`:
```python
with self._lock_for(order_id):
    order = self.db.scalar(
        select(Order)
        .where(Order.id == order_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
```
Applying `.execution_options(populate_existing=True)` ensures SQLAlchemy updates all in-memory ORM attributes with the fresh database row returned by the row-level lock.

### PostgreSQL 16 Concurrency Test Verified
Added `test_pg_concurrent_admin_transition_populate_existing` to `tests/test_phase7a_postgres_concurrency.py`:
* Session B loads Order in `FULFILLMENT_REVIEW` into identity map, signals `b_loaded`, and waits.
* Session A locks Order, transitions to `CANCELLED`, and commits.
* Session B unblocks from PostgreSQL `FOR UPDATE`, refreshes the Order attributes via `populate_existing=True`, observes `old_status == CANCELLED == target`, and returns cleanly via idempotent replay.
* Result: Both sessions succeed (`HTTP 200 / SUCCESS`), exactly 1 `ORDER_REFUND` is executed, and wallet balance is credited exactly once.

---

## 5. Lock-Ordering Verification

Enforced strict lock hierarchy with zero lock inversions:
* **Checkout Flow**:
  $$\text{CheckoutSession (Rank 1)} \longrightarrow \text{PromoCode (Rank 2)} \longrightarrow \text{Order (Rank 5)} \longrightarrow \text{UserWallet (Rank 9)}$$
* **Refund Flow**:
  $$\text{Order (Rank 5)} \longrightarrow \text{CustomerTicketBalance (Rank 8)} \longrightarrow \text{UserWallet (Rank 9)} \longrightarrow \text{AuditLog}$$
* **Admin Transition Flow**:
  $$\text{Order (Rank 5, with populate\_existing=True)} \longrightarrow \text{CustomerTicketBalance (Rank 8)} \longrightarrow \text{UserWallet (Rank 9)}$$

---

## 6. Required Test Matrix Results

| Required Test | Test Location | Result |
| :--- | :--- | :---: |
| Wallet referral with wallet-funded referrer | `test_phase7a_remediation.py::test_wallet_referral_with_wallet_funded_referrer` | **PASSED** |
| Promo failure rolls back wallet checkout | `test_phase7a_remediation.py::test_promo_failure_rolls_back_wallet_checkout` | **PASSED** |
| Referral failure rolls back wallet checkout | `test_phase7a_remediation.py::test_referral_failure_rolls_back_wallet_checkout` | **PASSED** |
| Legacy referral behavior | `test_phase7a_remediation.py::test_legacy_referral_service_commits_when_caller_owns_commit_false` | **PASSED** |
| Missing STORE_PURCHASE detected | `test_phase7a_remediation.py::test_reconciliation_missing_store_purchase_detected` | **PASSED** |
| Duplicate STORE_PURCHASE detected | `test_phase7a_remediation.py::test_reconciliation_duplicate_store_purchase_detected` | **PASSED** |
| Orphan STORE_PURCHASE detected | `test_phase7a_remediation.py::test_reconciliation_orphan_store_purchase_detected` | **PASSED** |
| Purchase customer mismatch | `test_phase7a_remediation.py::test_reconciliation_purchase_customer_mismatch` | **PASSED** |
| Purchase amount mismatch | `test_phase7a_remediation.py::test_reconciliation_purchase_amount_mismatch` | **PASSED** |
| Concurrent admin cancellation | `test_phase7a_postgres_concurrency.py::test_pg_concurrent_refund_idempotency_and_clawback` | **PASSED** |
| Idempotent admin replay (ORM refresh) | `test_phase7a_postgres_concurrency.py::test_pg_concurrent_admin_transition_populate_existing` | **PASSED** |
| Wallet checkout concurrency (solvency) | `test_phase7a_postgres_concurrency.py::test_pg_concurrent_wallet_checkouts_prevent_overdraft` | **PASSED** |
| Independent customer checkouts | `test_phase7a_postgres_concurrency.py::test_pg_concurrent_wallet_checkouts_independent_customers` | **PASSED** |

---

## 7. Baseline Economy Regression Results

Executed full regression suite:
```text
tests/test_wallet_core.py                      18 PASSED
tests/test_ticket_core.py                      17 PASSED
tests/test_luck_core.py                        32 PASSED
tests/test_phase6_ticket_earning_core.py       19 PASSED
---------------------------------------------------------
TOTAL BASELINE TESTS                           86/86 PASSED (6.39s)
TOTAL PHASE 7A UNIT/INTEGRATION TESTS          36/36 PASSED (4.38s)
TOTAL POSTGRESQL 16 CONCURRENCY TESTS          4/4 PASSED (9.68s)
TYPESCRIPT COMPILER (tsc --noEmit)             0 ERRORS
```

---

## 8. Git Scope Audit

* `app/services/referral_service.py`: Added `caller_owns_commit` support and `"WLLT"` anti-fraud exclusion.
* `app/services/orders.py`: Added `caller_owns_commit=True` in checkout and enforced atomic rollback on downstream failure.
* `app/services/fulfillment.py`: Added `populate_existing=True` to order locking query.
* `app/services/reconciliation.py`: Added bidirectional reverse order-to-wallet parity and duplicate purchase check.
* `tests/test_phase7a_remediation.py`: 10 failure-injection and edge-case regression tests.
* `tests/test_phase7a_postgres_concurrency.py`: Added deterministic `populate_existing=True` race test on PostgreSQL 16.
* **Unauthorized Changes**: None. Zero Phase 7B code implemented.
