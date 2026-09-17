# Phase 7B — Architecture Specification — Revision 6
## Wallet Economy v2.7 — Subzone Market
### Customer EGP Wallet Withdrawals & Manual Admin Payout Governance

---

## Revision 6 Critical Resolutions

This Revision 6 document establishes the **final authoritative architecture closure** for Phase 7B prior to implementation authorization. Every requirement from the Revision 5 audit review is comprehensively resolved below and integrated throughout the specification:

1. **Terminal Claim Fields Complete Database Invariant**:
   * *Critical Fix*: The database CHECK constraint `chk_withdrawal_terminal_no_active_claim` now protects **all three claim fields** across all terminal states (`PAID`, `FAILED`, `REJECTED`, `CANCELLED`):
     ```text
     processing_claimed_by_admin_id = NULL
     processing_claimed_at          = NULL
     claim_expires_at               = NULL
     ```
   * *Enforcement*: Enforced directly by PostgreSQL CHECK constraint in DDL and validated by reconciliation; the system does not rely solely on reconciliation for this invariant.
2. **External Payout Reference Lifecycle & Database Invariant**:
   * *Authoritative Lifecycle*:
     ```text
     REQUESTED:  NULL
     APPROVED:   NULL
     PROCESSING: NULL
     FAILED:     NULL
     REJECTED:   NULL
     CANCELLED:  NULL
     PAID:       NOT NULL and non-empty
     ```
   * *Database Constraint*: Enforced by PostgreSQL CHECK constraint `chk_withdrawal_external_reference_state` guaranteeing that all non-PAID states strictly require `external_payout_reference IS NULL`, while `PAID` strictly requires a non-empty string.
3. **Explicit `FAILED` State Definition & External Payout Safety Semantics**:
   * *Precise Semantic*: `FAILED` means the external payout was confirmed **not** to have successfully completed and therefore no valid successful external payout reference exists (`WITHDRAWAL_UNLOCK`, zero `WITHDRAWAL_PAID`, `external_payout_reference = NULL`, `failure_reason` mandatory).
   * *Manual-Mode Operational Safety Rule*: An administrator **must not** mark a withdrawal `FAILED` if the external transfer may have actually occurred. If external execution status is uncertain (e.g. banking portal timeout, unconfirmed processing), the withdrawal **must remain `PROCESSING`** pending manual reconciliation with bank statements. Only confirmed external failure permits `FAILED` + unlock. If an external transfer was completed, settlement must use the successful external reference and transition to `PAID`. The architecture explicitly acknowledges that the system relies on human verification of external bank status and cannot cryptographically verify external banking activity.
4. **Strengthened External Reference Duplicate Test**:
   * *Resolution*: `test_duplicate_external_payout_reference` is explicitly specified to assert that a second withdrawal attempting to settle using an existing reference `REF-A` triggers the exact PostgreSQL constraint `uq_withdrawal_external_payout_ref`, does not get swallowed by generic handlers, leaves the second withdrawal in `PROCESSING` with locked funds and zero `WITHDRAWAL_PAID` ledger entry, rolls back all audit/outbox entries, and leaves the first `PAID` withdrawal unchanged.
5. **Operational Admin Recipient Semantics for High-Value Alerts**:
   * *Resolution*: High-value alerts ($\ge 3,000$ EGP) are explicitly classified as **operational admin alerts** and **must never** be delivered to the withdrawing customer. Using the repository's `NotificationDelivery` abstraction, the recipient is set to the configured administrative financial/support chat (`support_group_chat_id` or `support_chat_id`) with `message_thread_id` set to the configured topic (`support_general_thread_id`).
6. **Definitive Closure of Open Operational Questions**:
   * *Resolution*: Default claim lease duration is formally fixed at **30 minutes**. The administrative alert destination is formally specified as the configured administrative Telegram financial/support topic. Zero unresolved architecture questions remain.
7. **Comprehensive Bidirectional Reconciliation**:
   * *Resolution*: Reconciler checks assert that all terminal states have all 3 claim fields set to `NULL`, `PROCESSING` states have all 3 claim fields `NOT NULL` with `gen >= 1`, non-PAID states have `external_payout_reference IS NULL`, `PAID` states have non-empty references, and all ledger allowed sets and reverse orphan scans match 1:1.
8. **Expanded Failure Injection Matrix**:
   * *Resolution*: Added explicit operational scenarios for uncertain external status and confirmed external payout followed by DB settlement failure, documenting the clear boundary between database transaction rollbacks and irreversible external banking transfers.
9. **Security Review & Threat Modeling Update**:
   * *Resolution*: Updated threat modeling to analyze external payout execution followed by DB settlement failure and operator retry, specifying mitigation through reference retention, operator verification, generation fencing, reference uniqueness, and reconciliation.
10. **Preservation of All Revision 5 Core Decisions**:
    * *Resolution*: Maintained all PostgreSQL `TIMESTAMPTZ` absolute instant semantics, 24 deterministic PostgreSQL 16 concurrency tests, Rank 4 $\to$ Rank 9 lock hierarchy, and Phase 1–7A invariants.

---

## 1. Executive Summary

This document establishes the authoritative, production-ready architectural blueprint for **Phase 7B — Revision 6** of the Subzone Market Telegram Store Bot (Wallet Economy v2.7), succeeding the approved **Phase 7A** implementation (126/126 tests passing, 0 TypeScript errors, clean concurrency).

### 1.1 Core Mission & Scope Boundary
Phase 7B establishes the **Customer EGP Wallet Withdrawal Domain** under the **Manual Admin Payout Mode**. Phase 7B introduces:
1. The `WithdrawalRequest` relational entity and state engine (Migration `0037_withdrawal_requests`).
2. A crash-safe, three-phase administrative manual payout transaction protocol with claim leasing and generation fencing that eliminates internal execution race conditions.
3. Authenticated customer withdrawal submission, tracking, and cancellation APIs.
4. Administrative governance endpoints, claim leases, audited PII reveal actions, and Next.js Admin Dashboard interfaces.
5. Decoupled transactional outbox notifications for customer and operational group updates.
6. Exact bidirectional cross-domain reconciliation between `WithdrawalRequest`, `WalletTransaction`, and claim states.
7. 24 deterministic PostgreSQL 16 multi-threaded concurrency and failure-injection test specifications.

**Automated external payout provider integration** is architecturally defined as a contract in Section 16, but remains **strictly unimplemented** in Phase 7B.

### 1.2 Absolute Rule Compliance
* **Zero Production Code Modified**: No source files in `app/`, `admin-dashboard/`, `migrations/`, or `tests/` have been altered.
* **Pure Architecture Artifact**: This document serves exclusively as the final architectural gate proposal for implementation authorization.

---

## 2. Current Repository Findings

Inspection of the active Subzone Market repository confirms:

### 2.1 Wallet Ledger Subsystem (`app/services/wallet_service.py`, `app/models.py`)
* **Core Primitives Exist**: Escrow locking, unlocking, and settlement primitives were implemented in Phase 1:
  * `WalletService.lock_funds(wallet_id, amount, "WITHDRAWAL_LOCK", ...)`: Atomically deducts `available_delta = -amount` and increases `locked_delta = +amount`. Monotonic lifetime counters remain unchanged.
  * `WalletService.unlock_funds(wallet_id, amount, "WITHDRAWAL_UNLOCK", ...)`: Atomically credits `available_delta = +amount` and decreases `locked_delta = -amount`. Monotonic lifetime counters remain unchanged.
  * `WalletService.settle_locked(wallet_id, amount, "WITHDRAWAL_PAID", ...)`: Atomically decreases `locked_delta = -amount` with `available_delta = 0.00`, and increments `wallet.total_withdrawn += amount`.
* **Strict Transaction Sign Matrix**: `ALLOWED_LOCK_TYPES = {"WITHDRAWAL_LOCK"}`, `ALLOWED_UNLOCK_TYPES = {"WITHDRAWAL_UNLOCK"}`, `ALLOWED_SETTLE_TYPES = {"WITHDRAWAL_PAID"}`. Any mismatched operation raises `InvalidTransactionTypeError`.
* **Pessimistic Row Locking**: All wallet mutations acquire `UserWallet FOR UPDATE` at **Rank 9**.
* **Deterministic Sequences**: Each wallet allocates a gapless, strictly monotonic `wallet_sequence` via `wallet.next_sequence`.

### 2.2 Withdrawal Entity Gap
* **Model Missing**: `WithdrawalRequest` is **completely absent** from `app/models.py` (0 occurrences in the codebase).
* **Migration Gap**: The highest applied Alembic migration is `0036_wallet_history_indexes.py`.
* **Customer API Gap**: No withdrawal submission, listing, or cancellation endpoints exist under `app/customer_api.py`.
* **Admin API Gap**: No withdrawal governance endpoints exist under `app/admin/`.

### 2.3 Reconciliation Status (`app/services/reconciliation.py`)
* In `ReconciliationService.reconcile_cross_domain()`, `WITHDRAWAL_PAID` is checked only for raw sign semantics (`locked_delta < 0, available_delta == 0`).
* No entity-level cross-checks exist matching `WalletTransaction` to `WithdrawalRequest`, and no reverse parity exists verifying that every `PAID` withdrawal request possesses a corresponding `WITHDRAWAL_PAID` ledger record.
* Aggregate Invariant 6 validates `wallet.total_withdrawn == sum(abs(tx.locked_delta))` for all `WITHDRAWAL_PAID` transactions.

### 2.4 Transactional Outbox Pattern (`app/services/purchase_notifications.py`, `app/services/luck_notifications.py`)
* Outbox records (`NotificationDelivery`) are enqueued inside the financial database transaction using nested savepoints (`db.begin_nested()`).
* External network calls (Telegram bot API) are strictly forbidden inside financial transactions.
* Async background workers in `app/jobs.py` poll and claim `PENDING` deliveries using atomic conditional updates.

---

## 3. Phase 7B Objective & Domain Scope

### 3.1 Business Context & Problem Statement
Customers accumulate EGP balances through Luck Event winnings, order refunds, and admin credits. The economy requires a compliant, fraud-resistant mechanism allowing customers to withdraw verified earnings back to Egyptian payment instruments (Vodafone Cash, InstaPay, or Egyptian bank accounts).

### 3.2 Defined Scope
Phase 7B establishes the **Manual Admin Payout Mode**:
1. **Customer Request Lifecycle**: Authenticated customers submit withdrawal requests. Available funds are locked immediately (`WITHDRAWAL_LOCK`).
2. **Admin Review & Authorization**: Administrators review pending requests and approve or reject them. Rejection immediately restores funds (`WITHDRAWAL_UNLOCK`).
3. **Operational Claim & Dispatching**: An administrator atomically claims the request (`claim_generation = 1`) and transitions it to `PROCESSING` in a dedicated, committed database transaction.
4. **External Manual Transfer**: The claiming administrator executes the payout outside the database engine using their banking/wallet interface.
5. **Settlement & Audit**: The claiming administrator inputs the external transfer reference and settles the request to `PAID` (`WITHDRAWAL_PAID`). If permanently failed, they mark `FAILED` (`WITHDRAWAL_UNLOCK`). Terminal states clear all active claim fields.
6. **Reconciliation & Parity**: The reconciliation engine enforces 100% exact bidirectional mathematical parity and claim-state integrity.

---

## 4. Existing Withdrawal Infrastructure Audit

| Component | Repository Status | Current Implementation | Phase 7B Action |
| :--- | :---: | :--- | :--- |
| `WalletService.lock_funds` | **Complete** | `app/services/wallet_service.py` L266–295 | Use as-is (`WITHDRAWAL_LOCK`) |
| `WalletService.unlock_funds` | **Complete** | `app/services/wallet_service.py` L297–326 | Use as-is (`WITHDRAWAL_UNLOCK`) |
| `WalletService.settle_locked` | **Complete** | `app/services/wallet_service.py` L328–365 | Use as-is (`WITHDRAWAL_PAID`) |
| `WithdrawalRequest` Entity | **Absent** | None | Implement in `app/models.py` |
| Migration `0037_withdrawal_requests` | **Absent** | Highest migration is `0036` | Implement schema migration |
| `WithdrawalService` Domain Engine | **Absent** | None | Implement domain lifecycle engine |
| Customer Submission Endpoint | **Absent** | None | Implement `POST /me/withdrawals` |
| Customer Withdrawal History | **Absent** | None | Implement `GET /me/withdrawals` |
| Admin Withdrawal Management | **Absent** | None | Implement `app/admin/withdrawals.py` |
| Admin Claim Lease & Reveal APIs | **Absent** | None | Implement claim & reveal endpoints |
| Admin Dashboard Pages | **Absent** | None | Implement Next.js approval views |
| Exact Global Reconciliation | **Stubbed** | Sign check only in `reconciliation.py` | Implement exact bidirectional parity |
| Outbox Notifications | **Absent** | None for withdrawals | Implement withdrawal event outbox |
| Automated Payout Adapter | **Absent** | None | Specify contract only (Deferred) |

---

## 5. Domain Boundaries & Decoupling

```mermaid
graph TD
    subgraph "Customer Client Layer (Mini App)"
        C_API[Customer API /me/withdrawals]
    end

    subgraph "Admin Governance Layer (Dashboard)"
        A_API[Admin API /admin/withdrawals]
    end

    subgraph "Withdrawal Domain (Rank 4)"
        WS[WithdrawalService Engine]
        WR[(Table: withdrawal_requests)]
    end

    subgraph "Wallet Ledger Domain (Rank 9)"
        WLS[WalletService Core Engine]
        UW[(Table: user_wallets)]
        WT[(Table: wallet_transactions)]
    end

    subgraph "Outbox & Messaging Domain"
        ND[(Table: notification_deliveries)]
        WKR[Background Worker / Telegram Bot]
    end

    subgraph "Reconciliation Domain"
        REC[ReconciliationService Engine]
    end

    C_API -->|Authenticated JWT/Telegram| WS
    A_API -->|Session Cookie + CSRF| WS
    WS -->|1. Mutate Status, Claim & Locks| WR
    WS -->|2. Delegate Balance Mutations| WLS
    WS -->|3. Enqueue Outbox Events| ND
    WLS -->|Lock Rank 9 FOR UPDATE| UW
    WLS -->|Append Immutable Ledger| WT
    WKR -->|Poll PENDING| ND
    REC -->|Read-Only Invariant Checks| WR
    REC -->|Read-Only Invariant Checks| WT
    REC -->|Read-Only Invariant Checks| UW
```

---

## 6. Authoritative Withdrawal State Machine

The withdrawal lifecycle is governed by a **7-state deterministic Finite State Machine (FSM)**:

```mermaid
stateDiagram-v2
    [*] --> REQUESTED : Customer Submits (WITHDRAWAL_LOCK)
    
    REQUESTED --> APPROVED : Admin Approves (Funds stay locked)
    REQUESTED --> REJECTED : Admin Rejects (WITHDRAWAL_UNLOCK, terminal_at set, processed_by set)
    REQUESTED --> CANCELLED : Customer Cancels (WITHDRAWAL_UNLOCK, terminal_at set, processed_by=NULL)
    
    APPROVED --> PROCESSING : Phase 1: Admin Claims & Dispatches (gen=1, lease=30m)
    
    PROCESSING --> PROCESSING : Stale Claim Takeover (gen=gen+1, reason required)
    PROCESSING --> PROCESSING : Claimant Extends Lease (+30m, before expiry)
    
    PROCESSING --> PAID : Phase 3a: Confirmed Success (WITHDRAWAL_PAID + Ref, terminal_at set, processed_by set, claims cleared)
    PROCESSING --> FAILED : Phase 3b: Confirmed Failure (WITHDRAWAL_UNLOCK + Reason, terminal_at set, processed_by set, claims cleared)
    
    PAID --> [*] : Terminal Immutable
    REJECTED --> [*] : Terminal Immutable
    CANCELLED --> [*] : Terminal Immutable
    FAILED --> [*] : Terminal Immutable
```

---

## 7. State-by-State Lifecycle Timestamp Matrix & Invariants

To guarantee exact chronological consistency and eliminate impossible inequalities, the following state-by-state matrix defines authoritative timestamp invariants across Domain Service, Database Constraints, and Reconciliation:

| Withdrawal State | `created_at` | `approved_at` | `dispatched_at` | `paid_at` | `terminal_at` | Claim Fields (`claimed_by`, `claimed_at`, `expires_at`) | Monotonic Sequence Invariant |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **`REQUESTED`** | NOT NULL | **NULL** | **NULL** | **NULL** | **NULL** | **ALL NULL** | Valid creation timestamp |
| **`APPROVED`** | NOT NULL | **NOT NULL** | **NULL** | **NULL** | **NULL** | **ALL NULL** | `created_at <= approved_at` |
| **`PROCESSING`**| NOT NULL | **NOT NULL** | **NOT NULL** | **NULL** | **NULL** | **ALL NOT NULL** (`gen >= 1`) | `created_at <= approved_at <= dispatched_at` |
| **`PAID`** | NOT NULL | **NOT NULL** | **NOT NULL** | **NOT NULL** | **NOT NULL** | **ALL NULL (CLEARED)** | `created_at <= approved_at <= dispatched_at <= paid_at <= terminal_at` |
| **`FAILED`** | NOT NULL | **NOT NULL** | **NOT NULL** | **NULL** | **NOT NULL** | **ALL NULL (CLEARED)** | `created_at <= approved_at <= dispatched_at <= terminal_at` |
| **`REJECTED`** | NOT NULL | **NULL** | **NULL** | **NULL** | **NOT NULL** | **ALL NULL (CLEARED)** | `created_at <= terminal_at` |
| **`CANCELLED`** | NOT NULL | **NULL** | **NULL** | **NULL** | **NOT NULL** | **ALL NULL (CLEARED)** | `created_at <= terminal_at` |

### Authoritative Timestamp Generation Rules:

```text
PostgreSQL timestamp columns:
TIMESTAMP WITH TIME ZONE

PostgreSQL timestamp generation:
CURRENT_TIMESTAMP / NOW()

Python timestamp generation:
timezone-aware UTC datetime

Client-supplied timestamps:
strictly rejected
```

Do NOT use:
```sql
NOW() AT TIME ZONE 'UTC'
```
for values intended for `TIMESTAMPTZ`.

**PostgreSQL Storage & Instant Semantics**:
PostgreSQL stores `TIMESTAMPTZ` internally as an absolute instant (normalized to UTC) and renders it dynamically according to the active session timezone. The expression `NOW() AT TIME ZONE 'UTC'` converts an absolute instant into a `TIMESTAMP WITHOUT TIME ZONE` (a naive wall-clock timestamp). Storing that back into a `TIMESTAMPTZ` column forces PostgreSQL to interpret it in the session's local timezone, which corrupts the instant if the session timezone is non-UTC.

Apply `TIMESTAMPTZ` and `CURRENT_TIMESTAMP` / `NOW()` or timezone-aware UTC datetime consistently to:
* `created_at`
* `updated_at`
* `approved_at`
* `dispatched_at`
* `paid_at`
* `terminal_at`
* `processing_claimed_at`
* `claim_expires_at`
* cooldown calculations (`CURRENT_TIMESTAMP - max(terminal_at) >= INTERVAL '15 minutes'`)
* stale claim checks (`CURRENT_TIMESTAMP > claim_expires_at`)
* tests (timezone-aware UTC assertions)
* migration defaults (`DEFAULT CURRENT_TIMESTAMP`)

All lifecycle comparisons, cooldown windows, and stale lease checks must operate strictly on absolute instants.

* **Terminal Clears ALL THREE Claim Fields (Database-Enforced Invariant)**:
  For every terminal state (`PAID`, `FAILED`, `REJECTED`, `CANCELLED`):
  ```text
  processing_claimed_by_admin_id = NULL
  processing_claimed_at          = NULL
  claim_expires_at               = NULL
  ```
  This invariant is enforced directly at the database level by `chk_withdrawal_terminal_no_active_claim`, enforced in application service transitions, and verified by cross-domain reconciliation. The implementation plan does **not** rely solely on reconciliation for this invariant.

---

## 8. Transaction Boundaries & Financial Atomicity

### 8.1 Crash-Safe Three-Phase Manual Payout Protocol with Claim Leasing & Fencing

```text
┌───────────────────────────────────────────────────────────────────────────────┐
│ PHASE 1: Durable Claim & Dispatch Initiation (Database Transaction 1)         │
│                                                                               │
│  1. BEGIN DB Transaction                                                      │
│  2. SELECT ... FROM withdrawal_requests WHERE id = :id FOR UPDATE (Rank 4)    │
│  3. Assert status == 'APPROVED' (Reject with 409 if != APPROVED)              │
│  4. Assert processing_claimed_by_admin_id IS NULL                             │
│  5. UPDATE withdrawal_requests SET                                            │
│        status = 'PROCESSING',                                                 │
│        dispatched_at = CURRENT_TIMESTAMP,                                     │
│        processing_claimed_by_admin_id = :admin_id,                            │
│        processing_claimed_at = CURRENT_TIMESTAMP,                             │
│        claim_expires_at = CURRENT_TIMESTAMP + INTERVAL '30 minutes',          │
│        claim_generation = 1,                                                  │
│        processed_by_admin_id = NULL                                           │
│  6. log_admin_audit("WITHDRAWAL_DISPATCH_INITIATED", commit=False)            │
│  7. COMMIT TRANSACTION                                                        │
│                                                                               │
│  ===> PROCESSING and CLAIM LEASE are durable on disk.                         │
│       Admin owns exclusive 30-minute operational lease (Generation 1).        │
└───────────────────────────────────────────────────────────────────────────────┘
                                       │
                                       ▼
┌───────────────────────────────────────────────────────────────────────────────┐
│ PHASE 2: External Manual Transfer (OUTSIDE ANY DATABASE TRANSACTION)          │
│                                                                               │
│  - ZERO database row locks held. ZERO database connections held open.         │
│  - Claiming Admin accesses unmasked destination via POST .../reveal-destination│
│  - Claiming Admin executes external payout (Vodafone Cash / InstaPay / Bank). │
│  - Claiming Admin verifies external provider status and obtains receipt ref.   │
│                                                                               │
│  ===> External status verified: Proceed to Phase 3a (settle) or 3b (fail).    │
│       External status uncertain: MUST REMAINS IN PROCESSING! NO UNLOCK!       │
└───────────────────────────────────────────────────────────────────────────────┘
                                       │
                                       ▼
┌───────────────────────────────────────────────────────────────────────────────┐
│ PHASE 3: Record External Outcome (Database Transaction 2)                     │
│                                                                               │
│  Case A: Transfer Confirmed Successful                                        │
│  1. BEGIN DB Transaction                                                      │
│  2. SELECT ... FROM withdrawal_requests WHERE id = :id FOR UPDATE (Rank 4)    │
│  3. Assert status == 'PROCESSING'                                             │
│  4. Assert processing_claimed_by_admin_id == :admin_id                        │
│  5. Assert claim_generation == :caller_generation (Fencing check)             │
│  6. SELECT ... FROM user_wallets WHERE id = :wallet_id FOR UPDATE (Rank 9)    │
│  7. WalletService.settle_locked(amount, "WITHDRAWAL_PAID",                    │
│        reference_type="withdrawal", reference_id=str(w.id))                   │
│  8. UPDATE withdrawal_requests SET                                            │
│        status = 'PAID', paid_at = CURRENT_TIMESTAMP,                          │
│        terminal_at = CURRENT_TIMESTAMP,                                       │
│        external_payout_reference = :ext_ref,                                  │
│        processed_by_admin_id = :admin_id,                                     │
│        processing_claimed_by_admin_id = NULL,                                 │
│        processing_claimed_at = NULL,                                         │
│        claim_expires_at = NULL                                                │
│  9. log_admin_audit("WITHDRAWAL_PAID", commit=False)                          │
│  10. enqueue_withdrawal_notification(WITHDRAWAL_PAID)                         │
│  11. COMMIT TRANSACTION                                                       │
│                                                                               │
│  Case B: Transfer Confirmed Permanently Failed / Aborted                      │
│  1. BEGIN DB Transaction                                                      │
│  2. SELECT ... FROM withdrawal_requests WHERE id = :id FOR UPDATE (Rank 4)    │
│  3. Assert status == 'PROCESSING'                                             │
│  4. Assert processing_claimed_by_admin_id == :admin_id                        │
│  5. Assert claim_generation == :caller_generation (Fencing check)             │
│  6. SELECT ... FROM user_wallets WHERE id = :wallet_id FOR UPDATE (Rank 9)    │
│  7. WalletService.unlock_funds(amount, "WITHDRAWAL_UNLOCK",                  │
│        reference_type="withdrawal", reference_id=str(w.id))                   │
│  8. UPDATE withdrawal_requests SET                                            │
│        status = 'FAILED', terminal_at = CURRENT_TIMESTAMP,                    │
│        failure_reason = :reason,                                              │
│        external_payout_reference = NULL,                                      │
│        processed_by_admin_id = :admin_id,                                     │
│        processing_claimed_by_admin_id = NULL,                                 │
│        processing_claimed_at = NULL,                                         │
│        claim_expires_at = NULL                                                │
│  9. log_admin_audit("WITHDRAWAL_FAILED", commit=False)                        │
│  10. enqueue_withdrawal_notification(WITHDRAWAL_FAILED)                        │
│  11. COMMIT TRANSACTION                                                       │
└───────────────────────────────────────────────────────────────────────────────┘
```

### 8.2 FAILED State Definition & Manual Payout Safety Semantics

**Precise Semantic**:
`FAILED` means the external payout was confirmed **not** to have successfully completed and therefore no valid successful external payout reference exists.

```text
FAILED
    -> WITHDRAWAL_UNLOCK
    -> no WITHDRAWAL_PAID
    -> external_payout_reference = NULL
    -> failure_reason mandatory
```

**Critical Manual-Mode Operational Safety Invariant**:
* **The Dangerous Scenario**: An external transfer may actually have been executed or debited by the bank, but an administrator attempts to mark the withdrawal `FAILED` (which would unlock customer wallet funds, allowing double spending).
* **Mandatory Operational Rule**:
  1. An administrator **must not** mark a withdrawal `FAILED` if the external transfer may have actually occurred or could still succeed.
  2. If the external execution status is uncertain (e.g. banking portal timed out, network dropped during transfer, payment app shows "pending/processing" with provider), the withdrawal **must remain `PROCESSING`**. The operator must retain the operational lease (or extend it) and perform manual verification with platform bank statements or payment support before taking any action.
  3. Only confirmed, definitive external failure (e.g. transaction rejected by provider with non-debit confirmation) permits the transition to `FAILED` and funds unlock.
  4. If an external transfer was actually completed or debited from the bank account, settlement **must** record the successful external banking receipt in `external_payout_reference` and transition to `PAID`.
  5. The system explicitly acknowledges that in Manual Admin Payout Mode, it relies on human operator verification of external banking status; the system does not and cannot cryptographically verify external banking activity.

### 8.3 Operational Claimant vs Terminal Settlement Administrator

```text
processing_claimed_by_admin_id
    = current operational claimant during PROCESSING

processed_by_admin_id
    = administrator responsible for the terminal state transition
```

Explicitly define:
```text
REQUESTED:
    processed_by_admin_id = NULL

APPROVED:
    processed_by_admin_id = NULL

PROCESSING:
    processed_by_admin_id = NULL

PAID:
    processed_by_admin_id = admin who settled PAID

FAILED:
    processed_by_admin_id = admin who marked FAILED

REJECTED:
    processed_by_admin_id = admin who rejected

CANCELLED:
    processed_by_admin_id = NULL
```

* **Customer Cancellation Attribution**: Customer cancellation must remain attributable through the authenticated customer identity (`customer_id` / JWT auth context) and application audit/event metadata. Do not incorrectly attribute customer cancellation to an admin (`processed_by_admin_id` remains strictly `NULL`).
* **Claim Lifecycle Cleanup**: Historical claim ownership remains in the immutable `AdminAuditLog` (`WITHDRAWAL_DISPATCH_INITIATED`, `WITHDRAWAL_CLAIM_TAKEOVER`). Upon entering any terminal state (`PAID`, `FAILED`, `REJECTED`, `CANCELLED`), the operational claim lease fields (`processing_claimed_by_admin_id`, `processing_claimed_at`, `claim_expires_at`) are atomically cleared to `NULL`.

### 8.4 Safe Stale-Claim Takeover Workflow
When `CURRENT_TIMESTAMP > claim_expires_at`:
1. `POST /api/v1/admin/withdrawals/{id}/claim-takeover` with body:
   ```json
   {
     "takeover_reason": "Original claimant unreachable after 45 minutes; verified with accounting team",
     "confirm_external_status_verified": true
   }
   ```
2. Endpoint locks row under Rank 4 `FOR UPDATE`.
3. Verifies `status == 'PROCESSING'` and `CURRENT_TIMESTAMP > claim_expires_at`.
4. **External Transfer Verification Invariant**: In accordance with `chk_withdrawal_external_reference_state`, `external_payout_reference` is strictly `NULL` in the database while `status == 'PROCESSING'`. Therefore, before executing a takeover, the taking-over administrator must confirm whether the previous claimant already initiated or completed an external transfer. If a transfer was completed, the administrator must not dispatch a second transfer, but must obtain the external receipt reference from accounting/bank statements and proceed to settlement (`POST .../settle`).
5. Increments `claim_generation = claim_generation + 1`.
6. Updates `processing_claimed_by_admin_id = current_admin.id`, `processing_claimed_at = CURRENT_TIMESTAMP`, `claim_expires_at = CURRENT_TIMESTAMP + INTERVAL '30 minutes'`.
7. Logs `WITHDRAWAL_CLAIM_TAKEOVER` in `AdminAuditLog` with previous/new admin IDs, claim generations, and reason.
8. Commits. The previous claimant's session is now fenced (`claim_generation` mismatch).

---

## 9. Global Lock Hierarchy & Creation vs. Mutation Models

### 9.1 Authoritative 10-Rank Global Hierarchy
```text
Rank 1:   CheckoutSession             (app/services/orders.py)
Rank 2:   PromoCode                   (app/services/promocode_service.py)
Rank 3:   LuckEvent                   (app/services/luck_service.py)
Rank 4:   WithdrawalRequest           [AUTHORITATIVE POSITION]
Rank 5:   Order                       (app/services/orders.py, fulfillment.py)
Rank 6:   SupplierOrder               (app/services/fulfillment.py)
Rank 6.5: Referral                    (app/services/referral_service.py)
Rank 7:   CampaignParticipant         (app/services/campaign_service.py)
Rank 8:   CustomerTicketBalance       (app/services/ticket_service.py)
Rank 9:   UserWallet                  (app/services/wallet_service.py)
```

### 9.2 Distinct Creation vs. Mutation Lock Models

#### Path A: Customer Creation Path (No Existing Withdrawal Row)
```text
1. BEGIN DB Transaction
2. Lock UserWallet (Rank 9 FOR UPDATE) for customer_id
3. Query active requests under customer lock:
   SELECT COUNT(*) FROM withdrawal_requests 
   WHERE customer_id = :customer_id AND status IN ('REQUESTED', 'APPROVED', 'PROCESSING')
4. If active count > 0: abort with 409 (ACTIVE_WITHDRAWAL_EXISTS)
5. Query rolling 24h sum under customer lock: abort if sum + amount > 10,000 EGP
6. Query cooldown: abort if CURRENT_TIMESTAMP - max(terminal_at) < INTERVAL '15 minutes'
7. Assert wallet.balance >= amount
8. INSERT INTO withdrawal_requests (status = 'REQUESTED') -> returns new row (Rank 4 created)
9. Invoke WalletService.lock_funds() (operates on already locked Rank 9 wallet)
10. Enqueue outbox notification
11. COMMIT
```
*Deadlock Freedom Proof*: Creation acquires `UserWallet` (Rank 9) exclusively and inserts a new unreferenced row. It never attempts to lock an existing row at Rank 1–8. No circular lock dependency is possible.

#### Path B: Administrative Mutation Path (Existing Withdrawal Row)
All mutations on an existing withdrawal (Approve, Reject, Cancel, Dispatch, Settle, Fail) strictly follow:
$$\text{Rank 4 (WithdrawalRequest FOR UPDATE)} \longrightarrow \text{Rank 9 (UserWallet FOR UPDATE)}$$
Because $4 < 9$, all multi-resource mutations acquire locks in strictly ascending numerical order.

---

## 10. Idempotency Model & Claim-Generation Fencing

| Operation | Incoming Identity | Current DB State | Ledger Action | HTTP Status | Semantic Result |
| :--- | :--- | :--- | :--- | :---: | :--- |
| `POST /me/withdrawals` | Same `(customer_id, idempotency_key)` | Identical payload | No-op | 200/201 | Idempotent replay: returns existing request |
| `POST /me/withdrawals` | Same `(customer_id, idempotency_key)` | Differing payload | No-op | 409 | Semantic conflict: `IDEMPOTENCY_CONFLICT` |
| `POST /me/withdrawals` | Different key, active request exists | `REQUESTED / APPROVED / PROCESSING` | No-op | 409 | Conflict: `ACTIVE_WITHDRAWAL_EXISTS` |
| `POST .../cancel` | Customer cancel request | `REQUESTED` | `unlock_funds()` | 200 | Successful cancellation $\to$ `CANCELLED` |
| `POST .../cancel` | Repeated cancel request | `CANCELLED` | No-op | 200 | Idempotent replay: returns `CANCELLED` |
| `POST .../cancel` | Customer cancel request | `APPROVED / PROCESSING / PAID` | No-op | 409 | Semantic conflict: `INVALID_LIFECYCLE_TRANSITION` |
| `POST .../reject` | Admin reject request | `REQUESTED` | `unlock_funds()` | 200 | Successful rejection $\to$ `REJECTED` |
| `POST .../reject` | Repeated reject request | `REJECTED` | No-op | 200 | Idempotent replay: returns `REJECTED` |
| `POST .../reject` | Admin reject request | `CANCELLED / FAILED / PAID` | No-op | 409 | Semantic conflict: `ALREADY_TERMINAL` |
| `POST .../dispatch` | Admin dispatch request | `APPROVED` | No-op | 200 | Transitions to `PROCESSING`, sets claim gen=1 |
| `POST .../dispatch` | Same admin dispatch replay | `PROCESSING` (same claim) | No-op | 200 | Idempotent replay: returns `PROCESSING` |
| `POST .../dispatch` | Different admin dispatch | `PROCESSING` (claimed) | No-op | 409 | Conflict: `CLAIMED_BY_ANOTHER_ADMIN` |
| `POST .../settle` | Settle with current generation | `PROCESSING` (claimed) | `settle_locked()` | 200 | Transitions to `PAID`, sets ref, clears claims |
| `POST .../settle` | Settle with fenced generation | `PROCESSING` (taken over) | No-op | 409 | Fenced: `CLAIM_FENCED` |
| `POST .../settle` | Repeated settle replay | `PAID` (same reference) | No-op | 200 | Idempotent replay: returns `PAID` |
| `POST .../fail` | Fail with current generation | `PROCESSING` (claimed) | `unlock_funds()` | 200 | Transitions to `FAILED`, sets reason, clears claims |
| `POST .../fail` | Fail with fenced generation | `PROCESSING` (taken over) | No-op | 409 | Fenced: `CLAIM_FENCED` |

---

## 11. Wallet Ledger Semantics & Monotonic Counters

```text
Operation: WITHDRAWAL_LOCK
  available_delta : -amount
  locked_delta    : +amount
  balance_after   : balance - amount
  locked_after    : locked_balance + amount
  total_withdrawn : UNCHANGED
  total_spent     : UNCHANGED
  total_earned    : UNCHANGED

Operation: WITHDRAWAL_UNLOCK
  available_delta : +amount
  locked_delta    : -amount
  balance_after   : balance + amount
  locked_after    : locked_balance - amount
  total_withdrawn : UNCHANGED
  total_spent     : UNCHANGED
  total_earned    : UNCHANGED

Operation: WITHDRAWAL_PAID
  available_delta : 0.00
  locked_delta    : -amount
  balance_after   : UNCHANGED
  locked_after    : locked_balance - amount
  total_withdrawn : total_withdrawn + amount  [STRICT MONOTONIC INCREMENT]
  total_spent     : UNCHANGED
  total_earned    : UNCHANGED
```

---

## 12. Withdrawal Limits, Cooldown & Capacity-Restoration Semantics

### 12.1 Limit Parameter Specifications
* **Currency**: Strictly `EGP`.
* **Minimum Withdrawal**: `50.00 EGP`.
* **Maximum Withdrawal per Request**: `5,000.00 EGP`.
* **Daily Rolling Customer Limit (10,000.00 EGP)**:
  * Business concept: Committed potential platform outflow in any 24-hour window.
  * Evaluated across `status IN ('REQUESTED', 'APPROVED', 'PROCESSING', 'PAID')`.
  * **Capacity Restoration**: When a request reaches `REJECTED`, `CANCELLED`, or `FAILED`, platform funds were never disbursed. Its amount is immediately excluded from the query, restoring capacity (subject to the 15-minute cooldown).
* **Single Active Request Invariant**: Maximum 1 concurrent request with status in `{'REQUESTED', 'APPROVED', 'PROCESSING'}` per customer.
* **Submission Cooldown**: Minimum `15 minutes` enforced after the most recent terminal state:
  $$\text{CURRENT\_TIMESTAMP} - \max(\text{terminal\_at}) \ge \text{INTERVAL '15 minutes'}$$
  where `terminal_at` is populated on entering `PAID`, `FAILED`, `REJECTED`, or `CANCELLED`.

---

## 13. Payout Destination Contracts, Storage Security & Immutability

### 13.1 Destination Normalization Contracts

| Destination Type | Raw Input Example | Canonical Stored String | Validation Regex / Rule |
| :--- | :--- | :--- | :--- |
| **`vodafone_cash`** | `+201012345678`, `010-1234-5678` | `01012345678` | `^01[0125][0-9]{8}$` (11 digits) |
| **`instapay`** | `User.Name@InstaPay`, `01012345678` | `user.name@instapay` or `01012345678` | Lowercase IPA or 11-digit mobile |
| **`bank_account`** | Freeform text or raw IBAN | `EG380002000100000012345678901 / AHMED MOHAMED ALI` | Canonical 29-char Egyptian IBAN with Mod-97 checksum + Beneficiary Name (3–70 chars) |

### 13.2 Destination Immutability Multi-Layered Defense & Trigger Scope

```text
Destination canonicalization occurs exactly once during creation.

After creation:
    destination_type immutable
    destination_account immutable
```

The PostgreSQL trigger protects ONLY:
```text
destination_type
destination_account
```
from modification after INSERT. It does NOT block general table updates. It explicitly allows legitimate updates to:
* `status` (FSM transitions)
* claim fields (`processing_claimed_by_admin_id`, `processing_claimed_at`, `claim_expires_at`, `claim_generation`)
* timestamps (`approved_at`, `dispatched_at`, `paid_at`, `terminal_at`, `updated_at`)
* `external_payout_reference` (recorded upon manual settlement)
* `failure_reason` (recorded upon manual failure)
* `admin_notes` (operational administrative notes)
* `processed_by_admin_id` (terminal transition attribution)
* `updated_at` (audit tracking)

**Multi-Layered Enforcement**:
1. **Domain Service**: `WithdrawalService` provides zero methods to update `destination_type` or `destination_account`.
2. **API Layer**: No endpoint exists for editing withdrawal parameters.
3. **ORM Layer**: SQLAlchemy model declares attributes read-only after creation.
4. **Database Trigger Protection**:
   ```sql
   CREATE OR REPLACE FUNCTION trg_prevent_withdrawal_destination_update_fn()
   RETURNS TRIGGER AS $$
   BEGIN
       -- Strictly protects ONLY destination fields from post-creation tampering
       IF (OLD.destination_type IS DISTINCT FROM NEW.destination_type 
           OR OLD.destination_account IS DISTINCT FROM NEW.destination_account) THEN
           RAISE EXCEPTION 'Withdrawal destination is strictly immutable after creation.';
       END IF;
       RETURN NEW;
   END;
   $$ LANGUAGE plpgsql;

   CREATE TRIGGER trg_prevent_withdrawal_destination_update
   BEFORE UPDATE ON withdrawal_requests
   FOR EACH ROW EXECUTE FUNCTION trg_prevent_withdrawal_destination_update_fn();
   ```
5. **Reconciliation**: Verifies canonical format and asserts destination parity against the creation audit log payload if any drift is suspected.

---

## 14. PII Access Model: Default Masking & Dedicated Reveal Policy

### 14.1 Unified Principle-of-Least-Privilege Policy

1. **Default Listing (`GET /admin/withdrawals`)**: Returns `destination_account_masked`.
2. **Default Detail (`GET /admin/withdrawals/{id}`)**: Returns `destination_account_masked`.
3. **Standard Operational Reveal (`POST .../reveal-destination`)**:
   ```text
   active claim owner only
   ```
   * **Rule**: Requires `require_admin` AND active claim ownership (`processing_claimed_by_admin_id == admin.id`).
   * **Superadmin Consistency**: Superadmins also require active claim ownership to reveal via this standard operational endpoint. If no claim exists, returns `409 CLAIM_REQUIRED`.
   * **Audit Log**: Atomically logs `WITHDRAWAL_DESTINATION_REVEALED`.
4. **Emergency Superadmin Reveal (`POST .../emergency-reveal-destination`)**:
   ```text
   superadmin + mandatory emergency_reason
   ```
   * **Rule**: Restricted strictly to `require_superadmin`.
   * **Requirement**: Mandatory `emergency_reason` string.

### 14.2 Audit-Atomic Invariant & PII Logging Prohibition

```text
A plaintext destination MUST NOT be returned successfully unless
the corresponding audit record has been successfully inserted into
the same database transaction.

If audit insertion fails:
    the transaction fails
    no successful reveal response is returned
    caller transaction is rolled back
```

The plaintext destination MUST NEVER appear in:
* audit details
* application logs
* exception messages
* telemetry
* notification payloads
* reconciliation output

The audit record may contain:
* actor ID (`admin_user_id`)
* withdrawal ID (`resource_id`)
* IP address
* timestamp (`created_at`)
* emergency reason (`emergency_reason`)
* action type (`action`)
but **never** the plaintext destination account itself.

**Deterministic Failure-Injection Test**:
```text
test_emergency_reveal_audit_failure
```
Expected:
```text
audit insert fails
→ HTTP 500/appropriate server error
→ no successful plaintext response
→ no committed audit record
→ no financial mutation
```

5. **Approval vs. Destination Visibility**: Formally adopted **Option A**. Approval evaluates customer eligibility and ledger provenance; destination reveal is prohibited until `PROCESSING` is entered under active claim.

---

## 15. External Payout Reference Lifecycle, Database Invariant & Uniqueness

### 15.1 Authoritative Lifecycle Semantic
The external payout reference represents the unique banking transaction ID or receipt identifier obtained from the external payment network (Vodafone Cash, InstaPay, or Egyptian banking system). Because the architecture records the external reference strictly during the atomic `PAID` settlement transaction, the normal state machine strictly enforces that the reference remains `NULL` across all non-settled states:

```text
REQUESTED:
    NULL

APPROVED:
    NULL

PROCESSING:
    NULL unless an explicitly documented recovery state exists

FAILED:
    NULL

REJECTED:
    NULL

CANCELLED:
    NULL

PAID:
    NOT NULL and non-empty
```

### 15.2 Declarative Database Invariant
To mathematically prevent corrupt state combinations (such as an external payout reference existing on a `FAILED`, `CANCELLED`, or `REQUESTED` record), the database enforces this lifecycle rule at the schema level:

```sql
CONSTRAINT chk_withdrawal_external_reference_state CHECK (
    (status = 'PAID' AND external_payout_reference IS NOT NULL AND length(trim(external_payout_reference)) > 0)
    OR (status != 'PAID' AND external_payout_reference IS NULL)
);
```

### 15.3 Global Uniqueness Constraint
To guarantee that an external banking transfer receipt is never reused across multiple withdrawal requests:

```sql
CREATE UNIQUE INDEX uq_withdrawal_external_payout_ref ON withdrawal_requests (external_payout_reference)
WHERE external_payout_reference IS NOT NULL;
```

*Reconciliation Rules*:
1. The reconciliation engine asserts that every non-PAID withdrawal record has `external_payout_reference IS NULL`.
2. The reconciliation engine asserts that every `PAID` withdrawal record has a valid, non-empty `external_payout_reference`.
3. The reconciliation engine asserts that every non-null `external_payout_reference` appears exactly once across all withdrawal records in the database.

---

## 16. External Provider Architecture (Manual Mode vs. Future Automated Mode)

### 16.1 Manual Admin Payout Mode (Active Authority)
Human administrators act as execution agents, translating `APPROVED` requests into external banking transfers and recording receipt IDs in `external_payout_reference`.

### 16.2 Future Automated Provider Contract (Unimplemented Blueprint)
```python
class PayoutProviderAdapter(ABC):
    @abstractmethod
    def dispatch_payout(
        self,
        internal_withdrawal_id: str,
        amount: Decimal,
        currency: str,
        destination_type: str,
        destination_account: str,
        idempotency_key: str,
    ) -> PayoutDispatchResult:
        """Initiate payout via provider API.
        
        MUST execute strictly outside any UserWallet FOR UPDATE transaction.
        Must return PENDING, COMPLETED, or FAILED_CONFIRMED.
        """
        ...

    @abstractmethod
    def query_payout_status(
        self,
        internal_withdrawal_id: str,
        external_reference: str | None,
    ) -> PayoutStatusResult:
        """Query provider for authoritative status reconciliation."""
        ...
```
**Zero external HTTP calls may be made while holding a database row lock on `UserWallet` or `WithdrawalRequest`**.

---

## 17. Administrative Audit Architecture

Audit logging is executed within the caller's transaction using caller-managed atomic mode (`commit=False`):
```python
log_admin_audit(
    db=db,
    action="WITHDRAWAL_CLAIM_TAKEOVER",
    admin_user_id=new_admin.id,
    resource_type="withdrawal_request",
    resource_id=str(withdrawal.id),
    details={
        "previous_admin_id": prev_admin_id,
        "previous_claim_generation": prev_gen,
        "new_claim_generation": new_gen,
        "takeover_reason": reason,
        "confirm_external_status_verified": True,
    },
    commit=False,
)
```

---

## 18. Notification & Outbox Architecture

### 18.1 Outbox Enqueue & Error Propagation
Notifications are enqueued inside the financial transaction using nested savepoints:
```python
try:
    with db.begin_nested():
        delivery = NotificationDelivery(
            recipient_type="customer",
            recipient_id=str(customer.id),
            notification_type="WITHDRAWAL_PAID",
            payload=payload,
            idempotency_key=f"withdrawal:{withdrawal.id}:PAID",
            status="PENDING",
            created_at=utc_now(),
        )
        db.add(delivery)
        db.flush()
except IntegrityError as exc:
    if _is_notification_idempotency_violation(exc):
        logger.info("Outbox notification already enqueued for withdrawal %s", withdrawal.id)
    else:
        raise  # Unexpected DB integrity error re-raises and rolls back transaction!
```

### 18.2 High-Value Outbox Alert ($\ge 3,000$ EGP) — Operational Admin Alert

```text
Trigger event:
Withdrawal enters REQUESTED successfully.

Threshold:
amount >= 3000.00 EGP.

Outbox idempotency:
withdrawal:{withdrawal_id}:HIGH_VALUE_ALERT

Exactly one alert event per withdrawal.
```

**Operational Admin Recipient Semantics**:
* **Strict Customer Exclusion**: The high-value alert is an **OPERATIONAL ADMIN ALERT**. It **MUST NOT** accidentally be delivered to the withdrawing customer.
* **Repository Notification Abstraction Mapping (`app/models.py:NotificationDelivery`)**:
  The system utilizes the existing `NotificationDelivery` outbox table and asynchronous Telegram delivery worker:
  ```python
  # Target recipient is strictly the administrative support/financial group chat ID:
  target_chat_id = (
      getattr(settings, "withdrawal_notification_chat_id", None)
      or settings.support_group_chat_id
      or settings.support_chat_id
  )
  target_thread_id = (
      getattr(settings, "withdrawal_notification_thread_id", None)
      or settings.support_general_thread_id
  )

  delivery = NotificationDelivery(
      order_id=None,
      notification_type="WITHDRAWAL_HIGH_VALUE_ALERT",
      channel="telegram",
      recipient=str(target_chat_id),
      message_thread_id=target_thread_id,
      idempotency_key=f"withdrawal:{withdrawal.id}:HIGH_VALUE_ALERT",
      status="PENDING",
      payload={
          "withdrawal_id": withdrawal.id,
          "internal_id": withdrawal.internal_withdrawal_id,
          "customer_id": withdrawal.customer_id,
          "amount": str(withdrawal.amount),
          "currency": withdrawal.currency,
          "destination_type": withdrawal.destination_type,
          "created_at": withdrawal.created_at.isoformat(),
      },
      created_at=utc_now(),
  )
  ```

**Transactional Atomicity**:
```text
financial mutation
+
outbox insertion
→ same transaction
```
The high-value alert row in `notification_deliveries` is inserted within the exact same database transaction that locks the customer wallet and creates the `WithdrawalRequest` in `REQUESTED` status. If outbox insertion fails with an unexpected database error, the entire creation transaction is aborted and rolled back.

**Asynchronous Delivery**:
Actual transmission to the administrative Telegram support/financial audit topic is executed by the asynchronous background outbox worker. Delivery attempts, retries, network failures, or Telegram API errors occur outside the database transaction and never affect or mutate the committed financial state.

**Required Test Scenarios**:
* **Threshold Exactly 3,000 EGP**: Verifies alert is enqueued for `amount = 3000.00` targeting the administrative chat/topic.
* **Below Threshold**: Verifies alert is NOT enqueued for `amount = 2999.99`.
* **Repeated Request Replay**: Idempotent replay of the creation request does NOT insert a duplicate alert.
* **Outbox Idempotency Collision**: Idempotency key collision on `withdrawal:{id}:HIGH_VALUE_ALERT` is absorbed via nested savepoint rollback without failing outer transaction.
* **Unexpected Outbox DB Failure**: Non-collision DB error during alert insert causes full transaction rollback (no withdrawal created, no funds locked).

---

## 19. Exact Bidirectional Cross-Domain Reconciliation Architecture

### 19.1 Exact Ledger & Escrow Parity Invariants
For every wallet:
$$\text{UserWallet.balance} == \sum_{\text{wallet\_transactions}} \text{available\_delta}$$
$$\text{UserWallet.locked\_balance} == \sum_{\text{wallet\_transactions}} \text{locked\_delta}$$
$$\text{UserWallet.total\_withdrawn} == \sum_{\text{wallet\_transactions, type}=\text{WITHDRAWAL\_PAID}} |\text{locked\_delta}|$$
$$\text{UserWallet.locked\_balance} == \sum \text{WithdrawalRequest.amount} \quad \left[\begin{aligned}
&\text{WHERE customer\_id} = \text{UserWallet.customer\_id} \\
&\text{AND status} \in \{\text{REQUESTED}, \text{APPROVED}, \text{PROCESSING}\}
\end{aligned}\right]$$

### 19.2 Exact Allowed Ledger Transaction Set per Withdrawal State

```text
REQUESTED:
    exactly 1 WITHDRAWAL_LOCK
    exactly 0 WITHDRAWAL_UNLOCK
    exactly 0 WITHDRAWAL_PAID

APPROVED:
    exactly 1 WITHDRAWAL_LOCK
    exactly 0 WITHDRAWAL_UNLOCK
    exactly 0 WITHDRAWAL_PAID

PROCESSING:
    exactly 1 WITHDRAWAL_LOCK
    exactly 0 WITHDRAWAL_UNLOCK
    exactly 0 WITHDRAWAL_PAID

PAID:
    exactly 1 WITHDRAWAL_LOCK
    exactly 0 WITHDRAWAL_UNLOCK
    exactly 1 WITHDRAWAL_PAID

REJECTED:
    exactly 1 WITHDRAWAL_LOCK
    exactly 1 WITHDRAWAL_UNLOCK
    exactly 0 WITHDRAWAL_PAID

CANCELLED:
    exactly 1 WITHDRAWAL_LOCK
    exactly 1 WITHDRAWAL_UNLOCK
    exactly 0 WITHDRAWAL_PAID

FAILED:
    exactly 1 WITHDRAWAL_LOCK
    exactly 1 WITHDRAWAL_UNLOCK
    exactly 0 WITHDRAWAL_PAID
```

Any other combination must make reconciliation invalid (`is_valid = False`).

**Explicitly Detected Invalid / Incompatible Patterns**:
```text
PAID + unexpected WITHDRAWAL_UNLOCK
FAILED + unexpected WITHDRAWAL_PAID
REQUESTED + WITHDRAWAL_PAID
duplicate LOCK
duplicate UNLOCK
duplicate PAID
LOCK missing
UNLOCK missing
PAID missing
```

**Per-Transaction Field-Level Identity Requirements**:
For every transaction associated with a withdrawal, require:
```text
reference_type == "withdrawal"
reference_id == WithdrawalRequest.id
customer_id == withdrawal.customer_id
wallet_id == withdrawal.wallet_id
currency == withdrawal.currency
abs(relevant delta) == withdrawal.amount
```

### 19.3 Bidirectional Execution Contract

* **Forward Reconciler**: Iterates all `WithdrawalRequest` rows and asserts that each request satisfies the exact allowed transaction set above, matching amounts, customer, wallet, and currency:
  * `REQUESTED`: exactly 1 `WITHDRAWAL_LOCK`, 0 `WITHDRAWAL_UNLOCK`, 0 `WITHDRAWAL_PAID`
  * `APPROVED`: exactly 1 `WITHDRAWAL_LOCK`, 0 `WITHDRAWAL_UNLOCK`, 0 `WITHDRAWAL_PAID`
  * `PROCESSING`: exactly 1 `WITHDRAWAL_LOCK`, 0 `WITHDRAWAL_UNLOCK`, 0 `WITHDRAWAL_PAID`
  * `PAID`: exactly 1 `WITHDRAWAL_LOCK`, 0 `WITHDRAWAL_UNLOCK`, exactly 1 `WITHDRAWAL_PAID`
  * `REJECTED`: exactly 1 `WITHDRAWAL_LOCK`, exactly 1 `WITHDRAWAL_UNLOCK`, 0 `WITHDRAWAL_PAID`
  * `CANCELLED`: exactly 1 `WITHDRAWAL_LOCK`, exactly 1 `WITHDRAWAL_UNLOCK`, 0 `WITHDRAWAL_PAID`
  * `FAILED`: exactly 1 `WITHDRAWAL_LOCK`, exactly 1 `WITHDRAWAL_UNLOCK`, 0 `WITHDRAWAL_PAID`

* **Reverse Reconciler**: The reverse reconciler must iterate all:
  ```text
  WalletTransaction.reference_type == "withdrawal"
  ```
  and prove that every such transaction maps to **exactly one** valid `WithdrawalRequest`. It detects orphan locks, orphan unlocks, orphan settlements, or mismatched financial amounts. Do not rely solely on database uniqueness constraints.

* **Claim-State Reconciler**:
  * **Terminal States (`PAID`, `FAILED`, `REJECTED`, `CANCELLED`)**: Asserts that ALL THREE claim fields are strictly `NULL`:
    ```text
    processing_claimed_by_admin_id = NULL
    processing_claimed_at          = NULL
    claim_expires_at               = NULL
    ```
  * **`PROCESSING` State**: Asserts that ALL THREE claim fields are strictly populated with active lease:
    ```text
    processing_claimed_by_admin_id IS NOT NULL
    processing_claimed_at          IS NOT NULL
    claim_expires_at               IS NOT NULL
    claim_generation >= 1
    ```
  * **`REQUESTED` and `APPROVED` States**: Asserts that all claim fields are strictly `NULL`.

* **External Reference Reconciler**:
  * **`PAID` State**: Asserts `external_payout_reference IS NOT NULL AND length(trim(external_payout_reference)) > 0`.
  * **All Other States (`REQUESTED`, `APPROVED`, `PROCESSING`, `FAILED`, `REJECTED`, `CANCELLED`)**: Asserts `external_payout_reference IS NULL`. Any non-null external reference on a non-PAID record immediately fails reconciliation (`is_valid = False`).

---

## 20. Customer API Contract

* `POST /api/v1/market/me/withdrawals`: Submit withdrawal request (min 50 EGP, max 5,000 EGP, 24h limit 10,000 EGP).
* `GET /api/v1/market/me/withdrawals`: Paginated customer history (masked accounts).
* `GET /api/v1/market/me/withdrawals/{id}`: Detail view (masked accounts).
* `POST /api/v1/market/me/withdrawals/{id}/cancel`: Cancel before approval (`REQUESTED -> CANCELLED`, sets `terminal_at`).

---

## 21. Admin API Contract

* `GET /api/v1/admin/withdrawals`: Filtered list (status, customer, dates). Returns masked accounts.
* `GET /api/v1/admin/withdrawals/{id}`: Dossier with claim status. Returns masked accounts.
* `POST /api/v1/admin/withdrawals/{id}/approve`: `REQUESTED -> APPROVED`.
* `POST /api/v1/admin/withdrawals/{id}/reject`: `REQUESTED -> REJECTED` with reason.
* `POST /api/v1/admin/withdrawals/{id}/dispatch`: Claims request, `APPROVED -> PROCESSING` (gen=1, lease=30m).
* `POST /api/v1/admin/withdrawals/{id}/reveal-destination`: Reveals unmasked destination to claim owner. Logs audit.
* `POST /api/v1/admin/withdrawals/{id}/emergency-reveal-destination`: Superadmin emergency reveal without claim. Requires reason, logs audit.
* `POST /api/v1/admin/withdrawals/{id}/claim-takeover`: Takes over stale claim (`CURRENT_TIMESTAMP > expires`). Increments gen.
* `POST /api/v1/admin/withdrawals/{id}/extend-claim-lease`: Claim owner extends active lease by 30m before expiry.
* `POST /api/v1/admin/withdrawals/{id}/settle`: `PROCESSING -> PAID` with `external_payout_reference` (gen match required).
* `POST /api/v1/admin/withdrawals/{id}/fail`: `PROCESSING -> FAILED` with `failure_reason` (gen match required).

---

## 22. RBAC Matrix

| Capability | Standard Admin | Superadmin | Enforcement Mechanism |
| :--- | :---: | :---: | :--- |
| View Withdrawal List (Masked) | ✅ | ✅ | `require_admin` |
| View Withdrawal Detail (Masked) | ✅ | ✅ | `require_admin` |
| Reveal Unmasked Destination | ✅ (Claim Owner) | ✅ (Claim Owner) | `require_admin` + Claim Check + Audit |
| Emergency Reveal Without Claim | ❌ | ✅ | `require_superadmin` + Mandatory Reason + Audit |
| Approve / Reject | ✅ | ✅ | `require_admin` |
| Initiate Dispatch (Claim) | ✅ | ✅ | `require_admin` |
| Take Over Stale Claim (>30m) | ✅ | ✅ | `require_admin` + Stale Check (`NOW() > expires`) + Audit |
| Force Take Over Active Claim | ❌ | ❌ | **REMOVED ENTIRELY (Prohibited for all roles)** |
| Extend Active Claim Lease | ✅ (Claim Owner) | ✅ (Claim Owner) | `require_admin` + Active Claim Check |
| Settle Paid / Failed | ✅ (Claim Owner) | ✅ (Claim Owner) | `require_admin` + Claim Generation Check |
| Trigger Manual Reconciliation | ❌ | ✅ | `require_superadmin` |
| Override Limits / Solvency | ❌ | ❌ | **STRICTLY PROHIBITED** |

---

## 23. Admin Dashboard Architecture

* **Routes**: `/admin/withdrawals` (List), `/admin/withdrawals/[id]` (Dossier).
* **Claim Lease Visuals**:
  * Active lease: `"Claimed by [Admin] (Lease expires in mm:ss)"`. Action buttons disabled for other admins.
  * Stale lease: `"Lease Expired (Stale)"` with prominent `"Take Over Claim"` button requiring reason and confirmation checkbox.
* **Audited Reveal Dialog**: Warning modal explaining audit logging, unmasking destination with clipboard copy and 60-second auto-clear timer.
* **Strict Presentation Invariant**: UI performs zero local financial calculations.

---

## 24. Deterministic PostgreSQL 16 Concurrency Test Matrix (Tests 1 through 24)

All tests execute against real PostgreSQL 16 using independent database sessions and `threading.Event` synchronization barriers controlling exact lock ordering. Sleeps are strictly prohibited.

| # | Test Name | Invariant Tested | Synchronization & Lock Sequence | Expected Assertions |
| :---: | :--- | :--- | :--- | :--- |
| **1** | `test_concurrent_withdrawal_creation` | Solvency / Balance exhaust | Thread A locks `UserWallet` (Rank 9) for 80 EGP $\to$ signals A_locked. Thread B submits 80 EGP (Wallet=100 EGP) $\to$ blocks on Rank 9. A commits $\to$ B resumes. | Exactly 1 succeeds (`201 Created`, 80 locked). B fails with `409 InsufficientFunds`. Final: `bal=20, lk=80`. |
| **2** | `test_concurrent_withdrawal_vs_checkout` | Checkout vs Withdrawal race | Thread A locks `UserWallet` (Rank 9) for 70 EGP withdrawal. Thread B attempts 60 EGP store checkout $\to$ blocks on Rank 9. | Winner executes; loser fails with `409 InsufficientFunds`. Zero negative balance. |
| **3** | `test_concurrent_approval_vs_rejection` | State transition atomicity | Admin A locks `WithdrawalRequest` (Rank 4) for approve $\to$ signals locked. Admin B attempts reject $\to$ blocks on Rank 4. | Admin A commits `APPROVED`. Admin B unblocks, sees status `APPROVED`, fails with `409 Conflict`. |
| **4** | `test_concurrent_cancellation_vs_approval` | Customer cancel vs Admin approve | Customer locks Rank 4 for cancel $\to$ signals locked. Admin attempts approve $\to$ blocks on Rank 4. | Customer commits `CANCELLED`, unlocks funds. Admin unblocks, sees `CANCELLED`, fails with `409 Conflict`. |
| **5** | `test_concurrent_dispatch_claim` | Operational claim race | Admin A locks Rank 4 for dispatch $\to$ signals locked. Admin B attempts dispatch $\to$ blocks on Rank 4. | Admin A commits `PROCESSING` (`gen=1`). Admin B unblocks, sees status `PROCESSING`, fails with `409 Conflict`. |
| **6** | `test_concurrent_settlement` | Double-settlement prevention | Admin A locks Rank 4 for settle $\to$ signals locked. Admin B attempts settle $\to$ blocks on Rank 4. | Admin A commits `PAID`. Admin B unblocks, sees status `PAID`, fails with `409 Conflict (ALREADY_TERMINAL)`. |
| **7** | `test_concurrent_stale_claim_takeover` | Stale claim takeover race | Claim expired. Admin B locks Rank 4 for takeover $\to$ signals locked. Admin C attempts takeover $\to$ blocks on Rank 4. | Admin B commits `gen=2`. Admin C unblocks, sees active unexpired claim (lease renewed), fails with `409 Conflict`. |
| **8** | `test_old_claimant_settle_fenced_after_takeover` | Claim-generation fencing | Admin A holds `gen=1`. Claim expires. Admin B executes takeover $\to$ commits `gen=2`. Admin A attempts `settle(gen=1)`. | Admin A rejected with `409 Conflict (CLAIM_FENCED)`. Admin B settles successfully with `gen=2`. |
| **9** | `test_daily_limit_race_valid_requests` | 24h rolling limit serialization | Baseline: 5,000 EGP used. Thread A locks Rank 9 for 3,000 EGP $\to$ signals locked. Thread B submits 3,000 EGP $\to$ blocks. | Thread A succeeds ($5k + 3k = 8k$). Thread B unblocks, evaluates $8k + 3k = 11k > 10k$, fails with `422 LimitExceeded`. |
| **10**| `test_daily_limit_restoration_on_rejection` | Capacity restoration (REJECTED) | Used = 8,000 EGP. New 3,000 EGP fails ($8k+3k > 10k$). Admin rejects an existing 3,000 EGP request. Customer retries 3,000 EGP. | Succeeded! ($5,000 + 3,000 = 8,000 \le 10,000$). Capacity immediately restored. |
| **11**| `test_daily_limit_restoration_on_cancellation`| Capacity restoration (CANCELLED)| Used = 8,000 EGP. New 3,000 EGP fails. Customer cancels an existing 3,000 EGP request. Retries 3,000 EGP. | Succeeded! Capacity immediately restored upon cancellation. |
| **12**| `test_daily_limit_restoration_on_failure` | Capacity restoration (FAILED) | Used = 8,000 EGP. New 3,000 EGP fails. Admin marks an existing 3,000 EGP request `FAILED`. Retries 3,000 EGP. | Succeeded! Capacity immediately restored upon failure. |
| **13**| `test_settlement_rollback_on_wallet_failure` | Financial atomicity | Force DB failure during `settle_locked()`. | Full rollback. Status remains `PROCESSING`, funds stay locked, audit log rolled back. |
| **14**| `test_failure_rollback_on_unlock_failure` | Financial atomicity | Force DB failure during `unlock_funds()` in Phase 3b. | Full rollback. Status remains `PROCESSING`, funds stay locked. |
| **15**| `test_outbox_failure_propagation` | Outbox consistency | Inject DB connection failure during outbox insert. | Transaction aborts completely. Financial mutation rolled back. Zero silent swallow. |
| **16**| `test_audit_failure_propagation` | Audit trail completeness | Force DB failure inside `log_admin_audit(commit=False)`. | Transaction aborts completely. Financial mutation rolled back. |
| **17**| `test_destination_reveal_authorization` | PII security | Admin A claims; Admin B attempts reveal $\to$ 409. Admin A reveals $\to$ 200, audit verified. | Plaintext account returned to Admin A only; audit record persisted. |
| **18**| `test_emergency_reveal_destination_authorization`| Emergency reveal security | Unclaimed request. Standard Admin attempts emergency reveal $\to$ 403. Superadmin supplies reason $\to$ 200, audit verified. | Plaintext account returned to Superadmin; `EMERGENCY_REVEALED` audit record persisted. |
| **19**| `test_stale_optimistic_token` | Optimistic concurrency | Admin passes stale `expected_updated_at` token after another admin transitioned state. | Request rejected with `409 STALE_STATE_CONFLICT`. Live record untouched. |
| **20**| `test_duplicate_external_payout_reference` | External reference uniqueness & rollback | Withdrawal 1 owns `external_payout_reference='REF-A'` (`PAID`). Withdrawal 2 attempts settlement with `'REF-A'`. | Triggers exact constraint `uq_withdrawal_external_payout_ref`. Not swallowed as duplicate. Withdrawal 2 remains `PROCESSING`, funds locked, zero `WITHDRAWAL_PAID` committed, audit/outbox rolled back. Withdrawal 1 remains `PAID` and unchanged. |
| **21**| `test_reconciliation_detects_terminal_claim_leak` | Reconciliation claim integrity | Intentionally inject non-null `processing_claimed_by_admin_id` on a `PAID` row. | `ReconciliationService.reconcile_cross_domain()` fails with `is_valid = False`. |
| **22**| `test_emergency_reveal_audit_failure` | Audit-atomic reveal | Force DB failure during `log_admin_audit()` inside emergency reveal endpoint. | Full rollback $\to$ 500 error raised $\to$ zero plaintext returned $\to$ zero audit logged. |
| **23**| `test_reconciliation_detects_extra_unexpected_transaction` | Reconciliation cardinality | Intentionally inject an unexpected `WITHDRAWAL_UNLOCK` on a `PAID` row. | `ReconciliationService.reconcile_cross_domain()` asserts cardinality failure $\to$ `is_valid = False`. |
| **24**| `test_high_value_alert_outbox_semantics` | High-value notification | Submit withdrawal for 3,000 EGP $\to$ verify outbox row created. Submit 2,999.99 EGP $\to$ verify zero alert row created. | Exactly 1 alert row for $\ge 3,000$ EGP; zero alert row for $< 3,000$ EGP. |

---

## 25. Failure Injection Matrix

| # | Failure Scenario | Injected Fault | Expected Database State | Wallet Balance State | Withdrawal State | Notification State |
| :---: | :--- | :--- | :--- | :--- | :--- | :--- |
| **1** | Submission: Debit fails | `InsufficientFundsError` raised in `lock_funds` | Full rollback | Unchanged (`bal` intact, `lk=0`) | Zero withdrawal row persisted | Zero notification enqueued |
| **2** | Submission: Outbox collision | `IntegrityError` on unique outbox idempotency key | Savepoint rolls back; outer commits | Funds locked (`avail-amt`, `lk+amt`) | `REQUESTED` | Delivery skipped safely |
| **3** | Submission: Outbox DB error | Connection break during outbox insert | Full rollback | Unchanged | Zero withdrawal row persisted | Zero notification enqueued |
| **4** | Dispatch: Crash before commit | Process terminated before Phase 1 `COMMIT` | Full rollback | Funds stay locked | `APPROVED` | No dispatch logged |
| **5** | External Payout: Timeout | Bank connection drops during external transfer | No DB mutation | Funds stay locked | `PROCESSING` (Claim active) | No notification sent |
| **6** | External Payout: Laptop closed | Admin disconnects after manual bank transfer | No DB mutation | Funds stay locked | `PROCESSING` (Claim active) | Admin resumes in Phase 3 |
| **7** | Settlement: Crash before commit | Process killed during `settle_locked` flush | Full rollback | Funds stay locked | `PROCESSING` (Claim active) | Admin retries Phase 3 |
| **8** | Settlement: Duplicate ref | Unique constraint collision on external reference | Full rollback | Funds stay locked | `PROCESSING` (Claim active) | Admin corrects reference |
| **9** | Rejection: Unlock fails | DB integrity error during `unlock_funds` | Full rollback | Funds stay locked | `REQUESTED` | Rejection rolled back |
| **10** | Reveal: Unauthorized admin | Unclaimed admin requests reveal | No DB mutation | Unchanged | `PROCESSING` | Returns 409 Conflict |
| **11** | External Status Uncertain | Bank portal timeout / pending provider state | Operator halts Phase 3; no DB mutation | Funds remain locked | `PROCESSING` (Claim active) | Zero notification sent; zero unlock; zero PAID |
| **12** | External Success Confirmed but Settlement Fails | External payout succeeded (`REF-XYZ`); DB crashes in Phase 3a | Full rollback of Phase 3a transaction | Funds remain locked | `PROCESSING` (Claim active) | Operator retains `REF-XYZ` externally; retries settlement |

### 25.1 Operational Distinction: Database Failure vs. External Banking Transfer

```text
CRITICAL OPERATIONAL INVARIANT:
Database transaction rollback NEVER reverses an external banking transfer.
```

The system strictly distinguishes between three independent operational states:
1. **Database Transaction Failure**: A database connection error, query timeout, or constraint violation rolls back the active PostgreSQL transaction. Local ledger balances and withdrawal rows revert to their pre-transaction state.
2. **External Payout Execution**: The physical debit from the platform's bank account or digital wallet (Vodafone Cash / InstaPay) occurs outside the database engine and cannot be rolled back by SQL.
3. **External Payout Confirmation**: The verified receipt of funds by the recipient or debit confirmation by the banking network.

If an external payout is completed by an administrator but the subsequent database settlement transaction crashes, the withdrawal remains `PROCESSING` with locked funds. The administrator must **never** mark the withdrawal `FAILED` (which would erroneously unlock the funds and result in double disbursement). Instead, the administrator retains the verified external receipt reference and re-submits the settlement request (`POST .../settle`), which executes the atomic `settle_locked()` ledger entry and transitions the withdrawal to `PAID`.

---

## 26. Database Schema & Migration Plan (`0037_withdrawal_requests.py`)

```sql
CREATE TABLE withdrawal_requests (
    id BIGSERIAL PRIMARY KEY,
    internal_withdrawal_id VARCHAR(40) NOT NULL,
    customer_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    wallet_id BIGINT NOT NULL REFERENCES user_wallets(id) ON DELETE RESTRICT,
    amount NUMERIC(12, 2) NOT NULL,
    currency VARCHAR(3) NOT NULL DEFAULT 'EGP',
    status VARCHAR(32) NOT NULL,
    destination_type VARCHAR(32) NOT NULL,
    destination_account VARCHAR(128) NOT NULL,
    client_idempotency_key VARCHAR(64) NOT NULL,
    external_payout_reference VARCHAR(256),
    admin_notes TEXT,
    failure_reason TEXT,
    provider_status VARCHAR(64),
    processed_by_admin_id INTEGER REFERENCES admin_users(id) ON DELETE SET NULL,
    processing_claimed_by_admin_id INTEGER REFERENCES admin_users(id) ON DELETE SET NULL,
    processing_claimed_at TIMESTAMP WITH TIME ZONE,
    claim_expires_at TIMESTAMP WITH TIME ZONE,
    claim_generation INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    approved_at TIMESTAMP WITH TIME ZONE,
    dispatched_at TIMESTAMP WITH TIME ZONE,
    paid_at TIMESTAMP WITH TIME ZONE,
    terminal_at TIMESTAMP WITH TIME ZONE,

    -- Constraints
    CONSTRAINT chk_withdrawal_amount_positive CHECK (amount > 0.00),
    CONSTRAINT chk_withdrawal_currency_egp CHECK (currency = 'EGP'),
    CONSTRAINT chk_withdrawal_status_valid CHECK (
        status IN ('REQUESTED', 'APPROVED', 'REJECTED', 'PROCESSING', 'PAID', 'FAILED', 'CANCELLED')
    ),
    CONSTRAINT chk_withdrawal_destination_type CHECK (
        destination_type IN ('vodafone_cash', 'instapay', 'bank_account')
    ),
    CONSTRAINT chk_withdrawal_external_reference_state CHECK (
        (status = 'PAID' AND external_payout_reference IS NOT NULL AND length(trim(external_payout_reference)) > 0)
        OR (status != 'PAID' AND external_payout_reference IS NULL)
    ),
    CONSTRAINT chk_withdrawal_failed_reason_mandatory CHECK (
        (status = 'FAILED' AND failure_reason IS NOT NULL AND length(trim(failure_reason)) > 0)
        OR (status != 'FAILED')
    ),
    CONSTRAINT chk_withdrawal_terminal_at_consistency CHECK (
        (status IN ('PAID', 'FAILED', 'REJECTED', 'CANCELLED') AND terminal_at IS NOT NULL)
        OR (status NOT IN ('PAID', 'FAILED', 'REJECTED', 'CANCELLED') AND terminal_at IS NULL)
    ),
    CONSTRAINT chk_withdrawal_terminal_no_active_claim CHECK (
        (status IN ('PAID', 'FAILED', 'REJECTED', 'CANCELLED') 
         AND processing_claimed_by_admin_id IS NULL 
         AND processing_claimed_at IS NULL
         AND claim_expires_at IS NULL)
        OR (status NOT IN ('PAID', 'FAILED', 'REJECTED', 'CANCELLED'))
    ),
    CONSTRAINT uq_withdrawal_internal_id UNIQUE (internal_withdrawal_id),
    CONSTRAINT uq_withdrawal_customer_idempotency UNIQUE (customer_id, client_idempotency_key)
);

-- Indexes
CREATE INDEX ix_withdrawal_requests_customer_id ON withdrawal_requests (customer_id);
CREATE INDEX ix_withdrawal_requests_wallet_id ON withdrawal_requests (wallet_id);
CREATE INDEX ix_withdrawal_requests_status ON withdrawal_requests (status);
CREATE INDEX ix_withdrawal_requests_created_at ON withdrawal_requests (created_at DESC);
CREATE INDEX ix_withdrawal_requests_terminal_at ON withdrawal_requests (customer_id, terminal_at DESC) 
    WHERE terminal_at IS NOT NULL;
CREATE INDEX ix_withdrawal_requests_active_claim ON withdrawal_requests (processing_claimed_by_admin_id, claim_expires_at) 
    WHERE status = 'PROCESSING';
CREATE UNIQUE INDEX uq_withdrawal_external_payout_ref ON withdrawal_requests (external_payout_reference) 
    WHERE external_payout_reference IS NOT NULL;

-- Trigger: Destination Immutability Enforcement (Protects ONLY destination fields)
CREATE OR REPLACE FUNCTION trg_prevent_withdrawal_destination_update_fn()
RETURNS TRIGGER AS $$
BEGIN
    IF (OLD.destination_type IS DISTINCT FROM NEW.destination_type 
        OR OLD.destination_account IS DISTINCT FROM NEW.destination_account) THEN
        RAISE EXCEPTION 'Withdrawal destination is strictly immutable after creation.';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_prevent_withdrawal_destination_update
BEFORE UPDATE ON withdrawal_requests
FOR EACH ROW EXECUTE FUNCTION trg_prevent_withdrawal_destination_update_fn();
```

---

## 27. Authoritative Invariant Enforcement Layer Matrix

To prevent mislabeling service invariants as database constraints and ensure clear architectural separation of concerns, all Phase 7B invariants are explicitly classified into three distinct layers:

### DATABASE-ENFORCED:
* **positive amount**: `chk_withdrawal_amount_positive CHECK (amount > 0.00)`
* **EGP currency**: `chk_withdrawal_currency_egp CHECK (currency = 'EGP')`
* **valid status**: `chk_withdrawal_status_valid CHECK (status IN ('REQUESTED', 'APPROVED', 'REJECTED', 'PROCESSING', 'PAID', 'FAILED', 'CANCELLED'))`
* **terminal_at consistency**: `chk_withdrawal_terminal_at_consistency CHECK ((status IN (...) AND terminal_at IS NOT NULL) OR (status NOT IN (...) AND terminal_at IS NULL))`
* **terminal claim-field cleanup**: `chk_withdrawal_terminal_no_active_claim CHECK ((status IN (...) AND processing_claimed_by_admin_id IS NULL AND processing_claimed_at IS NULL AND claim_expires_at IS NULL) OR (status NOT IN (...)))`
* **destination immutability**: PostgreSQL trigger `trg_prevent_withdrawal_destination_update` raising exception on changes to `destination_type` or `destination_account`
* **external payout reference uniqueness**: Partial unique index `uq_withdrawal_external_payout_ref` (`WHERE external_payout_reference IS NOT NULL`)
* **external reference state consistency**: `chk_withdrawal_external_reference_state CHECK ((status = 'PAID' AND external_payout_reference IS NOT NULL AND length(trim(external_payout_reference)) > 0) OR (status != 'PAID' AND external_payout_reference IS NULL))`
* **applicable transaction uniqueness**: Unique constraint `uq_wallet_transactions_ref_type` preventing duplicate transaction types per reference

### DOMAIN-SERVICE ENFORCED:
* **FSM**: Strictly enforced state machine guards rejecting invalid transition attempts (HTTP 409 Conflict)
* **active withdrawal limit**: Serialized check under customer Rank 9 lock verifying zero existing active requests (`REQUESTED`, `APPROVED`, `PROCESSING`)
* **daily limit**: Serialized check under customer Rank 9 lock asserting rolling 24h committed outflow does not exceed 10,000.00 EGP
* **cooldown**: Serialized check under customer Rank 9 lock asserting `CURRENT_TIMESTAMP - max(terminal_at) >= INTERVAL '15 minutes'`
* **claim ownership**: Rejection of dispatch/reveal/settle/fail attempts by non-claimant administrators
* **claim fencing**: Rejection of stale settlement/failure attempts where caller generation differs from current record generation
* **destination canonicalization**: Input normalization (Vodafone Cash 11-digit mobile, InstaPay lowercase IPA, 29-char Egyptian IBAN with Mod-97 checksum) executed strictly once at creation
* **timestamp assignment**: Server-side UTC instant assignment (`CURRENT_TIMESTAMP` / `NOW()` or timezone-aware UTC datetime)
* **manual payout safety rules**: Mandatory operational rule requiring confirmed external failure before marking FAILED, and keeping uncertain requests in PROCESSING
* **WalletService orchestration**: Two-phase atomic ledger operations invoking `WalletService.lock_funds()`, `unlock_funds()`, or `settle_locked()` under Rank 9 lock

### RECONCILIATION-DETECTED:
* **exact ledger cardinality**: Forward check verifying that each withdrawal state has the exact allowed ledger transaction set (e.g. `REQUESTED` has exactly 1 LOCK, 0 UNLOCK, 0 PAID; `PAID` has exactly 1 LOCK, 0 UNLOCK, 1 PAID)
* **missing ledger transactions**: Detection of missing `WITHDRAWAL_LOCK`, missing `WITHDRAWAL_UNLOCK`, or missing `WITHDRAWAL_PAID`
* **extra transactions**: Detection of unexpected extra transactions (e.g. `PAID + UNLOCK`, `FAILED + PAID`, `REQUESTED + PAID`, duplicate `LOCK`)
* **orphan transactions**: Reverse scan of all `WalletTransaction` records with `reference_type == 'withdrawal'` asserting every transaction maps 1:1 to a valid `WithdrawalRequest`
* **amount mismatch**: Detection of discrepancy between `WithdrawalRequest.amount` and absolute ledger `delta`
* **customer mismatch**: Detection of discrepancy between `WithdrawalRequest.customer_id` and `WalletTransaction.customer_id`
* **wallet mismatch**: Detection of discrepancy between `WithdrawalRequest.wallet_id` and `WalletTransaction.wallet_id`
* **currency mismatch**: Detection of discrepancy between `WithdrawalRequest.currency` and `WalletTransaction.currency`
* **state/ledger mismatch**: Detection of incompatible lifecycle state vs. ledger entry state
* **claim/timestamp inconsistencies**: Detection of non-null claim fields on terminal records (`processing_claimed_by_admin_id`, `processing_claimed_at`, `claim_expires_at`), non-populated claim fields on `PROCESSING`, or chronological sequence violations (`created_at > approved_at`, etc.)
* **external-reference/state inconsistency**: Detection of non-null external reference on non-PAID records or missing/empty reference on PAID records

---

| # | Invariant | Database-Enforced | Domain-Service Enforced | Reconciliation-Detected |
| :---: | :--- | :---: | :---: | :---: |
| 1 | Amount Strictly Positive ($> 0.00$) | `chk_withdrawal_amount_positive` | Input validation & `quantize_money` | Assert amount $> 0$ vs ledger delta |
| 2 | Currency Strictly EGP | `chk_withdrawal_currency_egp` | Pre-flight currency validation | Cross-domain currency parity check |
| 3 | Valid FSM Status Enum (7 States) | `chk_withdrawal_status_valid` | FSM transition state guards | Valid status taxonomy verification |
| 4 | State-by-State Timestamp Consistency | `chk_withdrawal_terminal_at_consistency` | Server UTC generation & ordering checks | Full state-by-state timestamp verification |
| 5 | Terminal Clears ALL Three Claims | `chk_withdrawal_terminal_no_active_claim`| Sets all 3 claim fields to NULL | Assert all 3 claim fields are NULL |
| 6 | External Ref State Consistency | `chk_withdrawal_external_reference_state`| Mandatory ref on PAID, NULL on others | Assert ref NOT NULL on PAID, NULL on others |
| 7 | Single Active Withdrawal per Customer | Serialized under Rank 9 lock | Explicit active count query ($= 0$) | Assert $\le 1$ active per customer |
| 8 | Daily Rolling 10,000 EGP Outflow Cap | N/A (Dynamic rolling 24h window) | Rolling 24h committed outflow query | Historical audit verification |
| 9 | 15-Minute Cooldown | `ix_withdrawal_requests_terminal_at` | $\text{CURRENT\_TIMESTAMP} - \text{terminal\_at} \ge 15\text{m}$ | N/A |
| 10 | Non-Negative Available Balance | `chk_user_wallet_balance_non_neg` | Pre-flight solvency checks | Invariant 3 non-negative check |
| 11 | Non-Negative Locked Balance | `chk_user_wallet_locked_non_neg` | Pre-flight locked balance checks | Invariant 3 non-negative check |
| 12 | Exact Wallet Ledger Parity | N/A (Cross-table mathematical sum) | Materialized balance updates | Exact mathematical SUM parity |
| 13 | Exact Withdrawal Escrow Parity | N/A (Cross-table mathematical sum) | Atomic lock/unlock orchestration | Exact SUM parity (Escrow == Active) |
| 14 | Monotonic `total_withdrawn` Parity | N/A (Materialized counter) | Incremented in `settle_locked()` | Invariant 6 exact equality check |
| 15 | Exact Transaction Cardinality | `uq_wallet_tx_ref_type` | Enforces exact 1:1 transaction type | Verifies exact allowed set per state |
| 16 | Destination Immutability | `trg_prevent_withdrawal_destination_update`| No update method exposed | Verifies against creation audit log |
| 17 | External Payout Reference Uniqueness | `uq_withdrawal_external_payout_ref` | Parameter validation on settle | Asserts global uniqueness in DB |
| 18 | Operational Claim Ownership & Fencing | N/A (Dynamic operational lease) | Enforces generation matching on settle | Audit log sequence check |

---

## 28. Observability & Operational Metrics

* **Structured Logging Events**: `WITHDRAWAL_REQUESTED`, `WITHDRAWAL_APPROVED`, `WITHDRAWAL_REJECTED`, `WITHDRAWAL_DISPATCH_INITIATED`, `WITHDRAWAL_CLAIM_TAKEOVER`, `WITHDRAWAL_LEASE_EXTENDED`, `WITHDRAWAL_DESTINATION_REVEALED`, `WITHDRAWAL_DESTINATION_EMERGENCY_REVEALED`, `WITHDRAWAL_PAID`, `WITHDRAWAL_FAILED`, `WITHDRAWAL_RECONCILIATION_FAILED`.
* **Operational Alarms**:
  * *Stale Processing Alert*: Triggers if any withdrawal remains `PROCESSING` with expired claim lease ($> 30$ min).
  * *High-Value Alert*: Instant notification to admin Telegram topic for any request $\ge 3,000$ EGP.
  * *Reconciliation Discrepancy*: Any non-zero count halts automated approvals.

---

## 29. Security Review & Threat Modeling

| Threat Vector | Attack Scenario | Mitigation in Phase 7B Revision 6 |
| :--- | :--- | :--- |
| **Double Spending via Store Checkout** | Customer submits withdrawal and immediately spends balance in store. | Funds locked immediately at `REQUESTED`. Spendable balance reduced. Checkout sees remaining balance. |
| **Concurrent Internal Execution Race** | Two admins simultaneously dispatch and settle same request. | Operational claim lease & generation fencing: Only current generation claimant can settle. |
| **External Human Double Payout** | Admin B takes over stale claim while Admin A's bank transfer was in-flight. | Manual-mode risk mitigated by: removing active force takeover, 30m lease, mandatory confirmation barrier, and audit logging. |
| **Unauthorized PII Harvesting** | Compromised admin dumps customer mobile/bank numbers. | All list/detail APIs return masked accounts. Unmasking requires dedicated reveal endpoint with immutable audit trail. |
| **Conflicting Terminal Mutation** | Admin attempts to reject an already cancelled withdrawal. | Decoupled lifecycle idempotency catches invalid transition and rejects with HTTP 409 Conflict. |
| **Destination Tampering In-Flight** | Attacker attempts to modify payout account after approval. | Database trigger `trg_prevent_withdrawal_destination_update` and service immutability abort update. |
| **Duplicate Receipt Recycling** | Admin attempts to use same external bank reference for multiple withdrawals. | PostgreSQL partial unique index `uq_withdrawal_external_payout_ref` rejects duplicate reference. |
| **External Payout Executed + Settlement DB Fails + Retry** | Admin executes bank transfer (`REF-XYZ`), but `POST .../settle` crashes before DB commit. Admin retries. | Operator retains verified external reference (`REF-XYZ`). Claim generation fencing prevents unauthorized takeover. Retry with same reference commits `PAID` with `settle_locked()`. Partial unique index `uq_withdrawal_external_payout_ref` prevents duplicate payouts across records. Operator verification and reconciliation safeguard consistency; claim leasing alone does not prevent external double payout. |

---

## 30. Scope Boundary Definition

### 30.1 Phase 7B IN SCOPE (Authorized Work)
1. Migration `0037_withdrawal_requests.py` adding `withdrawal_requests` schema with claim fields, indexes, and triggers.
2. SQLAlchemy model `WithdrawalRequest` with PostgreSQL constraints.
3. Domain engine `WithdrawalService` implementing 7-state FSM, 3-phase manual payout, claim leasing, and generation fencing.
4. Customer endpoints: `POST /me/withdrawals`, `GET /me/withdrawals`, `GET /me/withdrawals/{id}`, `POST /me/withdrawals/{id}/cancel`.
5. Admin endpoints: list, get, approve, reject, dispatch, reveal-destination, emergency-reveal-destination, claim-takeover, extend-claim-lease, settle, fail.
6. Admin Dashboard Next.js interface for withdrawal governance, claim management, and audited reveal.
7. Exact bidirectional reconciliation between `WithdrawalRequest`, `WalletTransaction`, and claim states.
8. Transactional outbox notification enqueue and background worker delivery.
9. Deterministic PostgreSQL 16 multi-threaded concurrency and failure injection test suite (24 tests).

### 30.2 Phase 7B OUT OF SCOPE (Strictly Excluded)
1. **Automated Gateway Adapter Code**: Zero implementation of third-party HTTP payout API clients (Fawry, Paymob, Vodafone Cash B2B).
2. **Multi-Currency Operations**: Non-EGP balances, FX conversion, foreign bank accounts.
3. **Split-Tender Checkout**: Partial wallet + partial card checkouts.
4. **Modifications to Prior Core Services**: Zero changes to `WalletService` core primitives, `TicketService`, or `LuckEventService`.
5. **Campaign / Giveaway Raffle Mechanics**: Unrelated changes to `CampaignEntry` or giveaway rules.

---

## 31. Protected Phase 1–7A Invariants

Phase 7B strictly preserves all existing architectural invariants:
1. **Pessimistic Locking**: `UserWallet` (Rank 9) is always locked `FOR UPDATE` for financial balance mutations.
2. **Caller-Owned Transactions**: Primitives in `WalletService` never commit independently; the caller owns the transaction boundary.
3. **Deterministic Sequences**: Monotonic `wallet_sequence` allocation without gaps on rollback.
4. **Full Wallet Checkout & Refund Parity**: Phase 7A wallet checkouts (`STORE_PURCHASE`) and refunds (`ORDER_REFUND`) remain authoritative.
5. **Ticket Refund Atomicity**: Order refunds atomically claw back associated giveaway tickets.
6. **Cross-Domain Reconciler**: The existing 8 core financial invariants remain strictly enforced.

---

## 32. Definitive Operational Resolutions (Formerly Open Questions)

All operational questions identified in previous revisions are formally resolved and closed:
1. **Claim Lease Duration**: Formally fixed at **30 minutes**. Operational dispatch leases expire strictly after 30 minutes (`claim_expires_at = CURRENT_TIMESTAMP + INTERVAL '30 minutes'`). Stale takeover requires expired lease, generation increment, and audit logging. Active force takeover is strictly prohibited.
2. **Administrative Notification Destination**: Formally fixed as the **configured administrative financial/support Telegram topic**. The system maps to `NotificationDelivery` using:
   - Target Group Chat ID: `settings.withdrawal_notification_chat_id` (fallback: `settings.support_group_chat_id` or `settings.support_chat_id`)
   - Forum Topic Thread ID: `settings.withdrawal_notification_thread_id` (fallback: `settings.support_general_thread_id`)
   - Channel: `"telegram"`
   - Type: `"WITHDRAWAL_HIGH_VALUE_ALERT"`
   - Zero operational alerts are ever delivered to the withdrawing customer.

---

## 33. Final Self-Audit & Acceptance Gate

Before submitting this Revision 6 architecture, an exhaustive self-audit was conducted:
* [x] **Terminal Claim Fields DB Protected**: `chk_withdrawal_terminal_no_active_claim` protects all 3 claim fields (`processing_claimed_by_admin_id`, `processing_claimed_at`, `claim_expires_at`).
* [x] **External Payout Reference State Invariant DB Protected**: `chk_withdrawal_external_reference_state` enforces reference IS NULL on non-PAID, non-empty on PAID.
* [x] **FAILED State Semantics Strictly Defined**: Unlocks funds, reference remains NULL, failure reason mandatory; forbidden if transfer may have occurred.
* [x] **Strengthened Duplicate Reference Test**: Asserts constraint rejection, zero swallow, rollback of second attempt, first remaining intact.
* [x] **Operational Admin Alert Recipient Explicit**: Delivered to configured admin chat/topic, never customer.
* [x] **Open Operational Questions Definitively Closed**: Lease duration 30m, alert topic configured.
* [x] **Reconciliation Validates All Claims & References**: Terminal all 3 NULL, PROCESSING all 3 NOT NULL, reference consistency, exact ledger sets.
* [x] **Failure Matrix Detailed**: External status uncertain and confirmed payout with DB failure explicitly specified.
* [x] **Security Review Covers External Retry**: Threat model covers payout executed + settlement fails + operator retries.
* [x] **Enforcement Layers Explicitly Classified**: DATABASE-ENFORCED, DOMAIN-SERVICE ENFORCED, RECONCILIATION-DETECTED.
* [x] **TIMESTAMPTZ Semantics Absolute**: All timestamps use `TIMESTAMP WITH TIME ZONE` and `CURRENT_TIMESTAMP` / `NOW()` or timezone-aware UTC datetimes. No `NOW() AT TIME ZONE 'UTC'` remains.
* [x] **Exact Allowed Ledger Sets Defined**: Every withdrawal state defines exact allowed counts for `WITHDRAWAL_LOCK`, `WITHDRAWAL_UNLOCK`, and `WITHDRAWAL_PAID`.
* [x] **Unexpected Extra Ledger Transactions Detected**: Incompatible transactions (e.g. `PAID + UNLOCK`, `FAILED + PAID`) fail reconciliation immediately.
* [x] **Reverse Orphan Detection Exact**: Iterates all `reference_type == 'withdrawal'` transactions and asserts 1:1 mapping to valid requests.
* [x] **Amount / Customer / Wallet / Currency Parity Exact**: Strict equality enforced across both forward and reverse paths.
* [x] **`processed_by_admin_id` Semantics Unambiguous**: Set only upon terminal transition (`PAID`, `FAILED`, `REJECTED`); `NULL` for `REQUESTED`, `APPROVED`, `PROCESSING`, and `CANCELLED`.
* [x] **Customer Cancellation Not Misattributed**: Customer cancellation leaves `processed_by_admin_id = NULL` and attributes to customer context.
* [x] **Emergency PII Reveal Audit-Atomic**: Plaintext destination cannot be returned if audit insert fails. Plaintext never enters logs or audit details.
* [x] **Destination Immutability Trigger Scoped**: Protects only `destination_type` and `destination_account`, permitting updates to status, claims, and references.
* [x] **Destination Canonicalization Exact**: Runs once at creation; normalized representations enforced.
* [x] **High-Value Alert Trigger Point Explicit**: Enqueued in same transaction as creation in `REQUESTED` status for `amount >= 3000.00 EGP`.
* [x] **High-Value Alert Exactly-Once & Idempotent**: Uses dedicated outbox idempotency key; duplicate enqueue absorbed safely.
* [x] **Outbox DB Errors Propagate**: Unrelated database errors re-raise and roll back financial transaction.
* [x] **Deterministic Concurrency Tests**: 24 tests specified with real PostgreSQL 16 and explicit `threading.Event` step-by-step lock synchronization.
* [x] **No Phase 1–7A Authority Weakened**: `WalletService`, `TicketService`, `LuckEventService` untouched.
* [x] **No Financial Logic Duplicated**: `WalletService` remains exclusive financial authority.
* [x] **No Production Code Modified**: Zero source files, tests, or migrations modified.

```text
PHASE 7B ARCHITECTURE — REVISION 6 — READY FOR FINAL IMPLEMENTATION AUTHORIZATION

NO PRODUCTION CODE MODIFIED
```
