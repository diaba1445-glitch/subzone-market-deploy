# Phase 7B — Production Implementation Plan

**Authoritative Architecture**: [`docs/architecture/PHASE_7B_ARCHITECTURE.md`](file:///d:/subzone_market/docs/architecture/PHASE_7B_ARCHITECTURE.md) (Revision 6)  
**Document Version**: **Revision 13 — FINAL PRE-IMPLEMENTATION CLOSURE**  
**Domain Scope**: **Wallet Economy v2.7 — Customer EGP Wallet Withdrawals & Manual Admin Payout Governance**  
**Implementation Mode**: **ARCHITECTURE / CONSOLIDATED IMPLEMENTATION PLAN ONLY — NO PRODUCTION CODE MODIFIED**

---

## 1. Executive Summary

Phase 7B establishes Customer EGP Wallet Withdrawals and Manual Administrative Payout Governance for the Subzone Market platform. This document constitutes the authoritative, consolidated implementation specification and the final pre-implementation closure (Revision 13). It unites the complete component-level detail from earlier plans with the strict transaction ownership, request idempotency, external payout reference race safety, rolling daily limit query semantics, single active withdrawal semantics, empirical performance verification, mechanical caller-owned transaction enforcement, mandatory repository verification of existing notification infrastructure, input-only `beneficiary_name` canonicalization, and a 26-test PostgreSQL 16 deterministic concurrency and failure-injection matrix.

Revision 13 addresses the final test-clock and ORM/DDL consistency requirements:
1. **Daily-Limit Test Clock Semantics Closed (Tests 10B, 11, 12)**: Eliminated impossible timestamp sequences (where tests claimed `terminal_at = now - 20m` immediately after a real service transition that sets `terminal_at = now`). Established an explicit, deterministic test-clock strategy (`DeterministicClock` fixture monkeypatching `utc_now`) where the real domain transition writes `terminal_at = T0`, and the test advances the test clock to `T1 = T0 + 20 minutes`. Cooldown ($T_1 - T_0 = 20\text{m} \ge 15\text{m}$) and daily-limit capacity are verified cleanly at $T_1$ with zero post-transition database timestamp manipulation.
2. **ORM / DDL Consistency & Architectural Authority Explicit**: Established that PostgreSQL migration / database DDL constraints are authoritative for runtime integrity. To eliminate metadata discrepancies, all 12 declarative lifecycle CHECK constraints defined in Migration 0037 are mirrored identically in SQLAlchemy `WithdrawalRequest.__table_args__`.
3. **Deterministic Notification Idempotency Collision (Test 26)**: Preserved the dynamic post-flush fixture hook that captures the authoritative PostgreSQL-assigned `withdrawal.id` without sequence guessing, proving constraint collision (`uq_notification_idempotency_key`), savepoint rollback, outer transaction committability, and zero duplicate notification persistence.
4. **Lifecycle Timestamp & Administrative Accountability Enforcement**: Explicitly partitioned between Layer A (12 Database CHECK constraints) and Layer B (Service + Reconciliation for chronological ordering). `processed_by_admin_id` records the terminal administrative outcome actor (`PAID`, `FAILED`, `REJECTED`), while `CANCELLED` is strictly `NULL`; decoupled from transient `processing_claimed_by_admin_id`.
5. **Test 25 External Payout Reference Race Preserved**: Maintained atomic assignment of `status = 'PAID'` and `external_payout_reference = 'REF-X'` inside the settlement savepoint before flush, ensuring full database state constraint compliance throughout.
6. **Honest Failure-Injection Semantics**: Maintained strict distinction between injected DB operational exceptions (Tests 15 and 16) and real-world process termination or physical network loss. Scenario 6 remains honestly classified as Operational/Integration Failure Semantics.
7. **Test Count Internally Consistent**: All 26 tests, 14 failure injection scenarios, scenario-to-test mappings, and verification gates remain strictly accounted for and consistent across all sections.
8. **Architecture vs Runtime Verification Separation**: Maintained clear separation between pre-implementation architecture requirements (Section 29A, confirmed by review) and post-implementation runtime verification gates (Section 29B, requiring execution evidence).

All mutations operate strictly under **caller-owned transactions**. The domain service (`WithdrawalService`) is strictly an orchestrator and **never commits or rolls back**. Double disbursement is prevented by operational claim leases, claim-generation fencing, and a partial unique database index on external payout references. Financial mutations delegate exclusively to `WalletService`.

---

## 2. Scope Boundary Definition

### 2.1 In Scope (Authorized Phase 7B Implementation)
1. Alembic migration `0037_withdrawal_requests.py` (file to create) adding table `withdrawal_requests` with all Revision 6 constraints, indexes, and destination immutability trigger.
2. SQLAlchemy model `WithdrawalRequest` in [`app/models.py`](file:///d:/subzone_market/app/models.py) (file to modify).
3. Domain service `WithdrawalService` in [`app/services/withdrawal_service.py`](file:///d:/subzone_market/app/services/withdrawal_service.py) (file to create) implementing 11 lifecycle operations.
4. Customer withdrawal REST endpoints in [`app/customer_api.py`](file:///d:/subzone_market/app/customer_api.py) (file to modify).
5. Administrative withdrawal REST endpoints in [`app/admin/withdrawals.py`](file:///d:/subzone_market/app/admin/withdrawals.py) (file to create) and router registration in [`app/main.py`](file:///d:/subzone_market/app/main.py) (file to modify).
6. Operational claim protocol (30-minute lease, strict `now > claim_expires_at` stale check, generation fencing).
7. Masked destination access with claim-gated reveal and emergency superadmin reveal with atomic audit logging.
8. Exact bidirectional cross-domain reconciliation in [`app/services/reconciliation.py`](file:///d:/subzone_market/app/services/reconciliation.py) (file to modify).
9. Transactional outbox notifications in [`app/services/withdrawal_notifications.py`](file:///d:/subzone_market/app/services/withdrawal_notifications.py) (file to create) and high-value operational alerts ($\ge$ EGP 3,000.00).
10. Next.js Admin Dashboard governance interface at `/admin/withdrawals` and `/admin/withdrawals/[id]` (files to create).
11. 26 deterministic PostgreSQL 16 multi-threaded concurrency and failure injection tests in [`tests/test_phase7b_withdrawal_postgres_concurrency.py`](file:///d:/subzone_market/tests/test_phase7b_withdrawal_postgres_concurrency.py) (file to create).
12. Migration roundtrip verification (`0036 -> 0037 -> 0036 -> 0037`) and full Phase 1–7A regression verification.

### 2.2 Out of Scope (Strictly Prohibited)
1. **Automated Payout Gateways**: Zero integration with Paymob, Fawry, Vodafone Cash B2B, or bank direct disbursement APIs. Payout execution is manual by platform administrators outside the database.
2. **Multi-Currency Operations**: Non-EGP balances, FX conversion, or foreign bank accounts.
3. **Split-Tender Checkout**: Partial wallet + partial card checkouts.
4. **Modifications to Prior Core Authorities**: Zero modifications to `WalletService` financial primitives, `TicketService`, or `LuckEventService`.
5. **Campaign / Giveaway Raffle Mechanics**: Unrelated modifications to campaign ticket calculation or raffle RNG.

---

## 3. System Invariants & Financial Authorities

1. **EGP-Only Strict Currency Contract**: All withdrawals, limits, and wallet operations are denominated exclusively in `EGP`.
2. **Manual Payout Mode & Banking Decoupling**:
   * The physical transfer of funds occurs outside the database transaction.
   * Database transaction rollback **never** reverses an external banking transfer.
   * If external payout status is uncertain, the withdrawal **MUST REMAIN PROCESSING** with funds locked. It must never be marked `FAILED` or unlocked while external execution is unverified.
3. **Pessimistic Lock Hierarchy**:
   * Standard mutation on existing withdrawal: **Rank 4** `WithdrawalRequest` (`FOR UPDATE`) $\to$ **Rank 9** `UserWallet` (`FOR UPDATE`).
   * Customer creation exception: **Rank 9** `UserWallet` (`FOR UPDATE`) $\to$ insert new `WithdrawalRequest` row (permitted because new row does not yet exist).
   * **Absolute Rule**: Never acquire Rank 9 on an existing wallet followed by Rank 4 on an existing withdrawal.
4. **Database Timestamps**: All lifecycle timestamps must use `TIMESTAMP WITH TIME ZONE` (`TIMESTAMPTZ`) generated with `CURRENT_TIMESTAMP`, `NOW()`, or Python timezone-aware UTC (`utc_now()` / `datetime.now(UTC)`). `NOW() AT TIME ZONE 'UTC'` is strictly banned.
5. **Sole Financial Authority**: `WalletService` is the sole authority permitted to mutate wallet balances via `lock_funds(type="WITHDRAWAL_LOCK")`, `unlock_funds(type="WITHDRAWAL_UNLOCK")`, and `settle_locked(type="WITHDRAWAL_PAID")`. `WithdrawalService` never directly alters wallet columns or writes raw ledger entries.

---

## 4. Non-Negotiable Transaction Ownership Contract

```text
=============================================================================
CRITICAL ARCHITECTURAL CONTRACT:
API / CALLER OWNS TRANSACTION

API router
  -> WithdrawalService
  -> WalletService
  -> audit(commit=False)
  -> notification outbox (savepoint)
  -> flush
  -> return domain entity
  -> exactly one db.commit()

WithdrawalService:
  MUST NOT commit
  MUST NOT rollback
=============================================================================
```

### 4.1 Detailed Execution Protocol
1. **The Caller Layer Owns the SQLAlchemy Transaction Boundary**:
   * Customer endpoints and Admin endpoints receive an active `Session` via dependency injection (`db: Session = Depends(get_db)`).
   * The API router manages the overall request boundary. Upon successful return from `WithdrawalService`, the router executes **exactly one** `db.commit()`.
   * If any unhandled exception, domain conflict, or database constraint violation occurs, the caller catches the error (or allows the exception handler to catch it) and executes `db.rollback()`.
2. **`WithdrawalService` is Strictly an Orchestrator**:
   * `WithdrawalService` **MUST NOT** invoke `self.db.commit()`, `db.commit()`, `self.db.rollback()`, or `db.rollback()`.
   * The service acquires pessimistic row locks, validates invariants, applies row mutations, calls `WalletService` primitives, stages outbox notifications, records uncommitted audit logs via `log_admin_audit(..., commit=False)`, calls `db.flush()` to allocate identifiers and validate DB constraints, and returns domain entities to the router.
3. **Mechanical Verification of Zero Service Commits / Rollbacks**:
   * Structural verification will be enforced mechanically during implementation:
     ```text
     Search app/services/withdrawal_service.py for:
         commit(
         rollback(
     Expected result:
         0 matches for commit()
         0 matches for rollback()
     ```
   * Every mutating endpoint in [`app/customer_api.py`](file:///d:/subzone_market/app/customer_api.py) and [`app/admin/withdrawals.py`](file:///d:/subzone_market/app/admin/withdrawals.py) has exactly one successful caller-owned commit path:
     ```text
     result = svc.method(...)
     db.commit()
     db.refresh(result)
     return result
     ```
   * The exception propagation path is strictly caller-managed:
     ```text
     WithdrawalService raises DomainError
             ↓
     API / domain exception boundary
             ↓
     outer db.rollback()
     ```
   * No service-level rollback is permitted under any circumstances. This is a hard architectural invariant, not a style preference.
4. **Savepoint (Nested Transaction) Semantics for Expected Isolated Conflicts**:
   * Where a potentially conflicting operation must be isolated from the outer transaction, `WithdrawalService` creates a nested transaction (`sp = db.begin_nested()`).
   * When an expected collision occurs (e.g., duplicate outbox notification idempotency key or duplicate external payout reference):
     ```text
     savepoint rollback (sp.rollback())
       -> service raises domain exception (or absorbs expected duplicate notification)
       -> service does NOT rollback outer transaction
       -> API exception boundary performs outer rollback if exception was raised
     ```
   * If an expected notification idempotency collision occurs:
     ```text
     Existing notification remains authoritative.
     No duplicate notification row is created.
     The financial/domain mutation remains valid.
     The outer transaction remains committable.
     ```
   * If an unexpected `IntegrityError` occurs:
     ```text
     nested savepoint rollback
             ↓
     exception propagates
             ↓
     outer caller rollback
             ↓
     no financial mutation committed
     ```
   * Unexpected `IntegrityError` instances and unhandled exceptions are **never** absorbed; they re-raise immediately to propagate to the caller for full outer transaction rollback.

---

## 5. Database Schema & Migration Specification (`0037_withdrawal_requests.py`)

### 5.1 Complete DDL Specification
* **File to Create**: [`migrations/versions/0037_withdrawal_requests.py`](file:///d:/subzone_market/migrations/versions/0037_withdrawal_requests.py)
* **Revision**: `0037` (down_revision: `'0036_wallet_history_indexes'`)
* **Engine**: PostgreSQL 16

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
    CONSTRAINT chk_withdrawal_paid_at_consistency CHECK (
        (status = 'PAID' AND paid_at IS NOT NULL)
        OR (status != 'PAID' AND paid_at IS NULL)
    ),
    CONSTRAINT chk_withdrawal_approved_at_consistency CHECK (
        (status IN ('APPROVED', 'PROCESSING', 'PAID', 'FAILED') AND approved_at IS NOT NULL)
        OR (status IN ('REQUESTED', 'REJECTED', 'CANCELLED') AND approved_at IS NULL)
    ),
    CONSTRAINT chk_withdrawal_dispatched_at_consistency CHECK (
        (status IN ('PROCESSING', 'PAID', 'FAILED') AND dispatched_at IS NOT NULL)
        OR (status IN ('REQUESTED', 'APPROVED', 'REJECTED', 'CANCELLED') AND dispatched_at IS NULL)
    ),
    CONSTRAINT chk_withdrawal_claim_state_consistency CHECK (
        (status = 'PROCESSING' 
         AND processing_claimed_by_admin_id IS NOT NULL 
         AND processing_claimed_at IS NOT NULL 
         AND claim_expires_at IS NOT NULL)
        OR (status != 'PROCESSING' 
         AND processing_claimed_by_admin_id IS NULL 
         AND processing_claimed_at IS NULL 
         AND claim_expires_at IS NULL)
    ),
    CONSTRAINT chk_withdrawal_processed_admin_consistency CHECK (
        (status = 'CANCELLED' AND processed_by_admin_id IS NULL)
        OR (status IN ('REQUESTED', 'APPROVED', 'PROCESSING') AND processed_by_admin_id IS NULL)
        OR (status IN ('PAID', 'FAILED', 'REJECTED') AND processed_by_admin_id IS NOT NULL)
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

-- Trigger: Destination Immutability (Protects ONLY destination fields)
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

### 5.2 Reversible Downgrade
Downgrade drops trigger `trg_prevent_withdrawal_destination_update` on `withdrawal_requests`, drops function `trg_prevent_withdrawal_destination_update_fn()`, drops indexes, and drops table `withdrawal_requests`. Zero orphaned artifacts remain.

---

## 6. SQLAlchemy Model (`WithdrawalRequest`)

**File to Modify**: [`app/models.py`](file:///d:/subzone_market/app/models.py)

> [!IMPORTANT]
> **Architectural Authority & ORM / DDL Parity**:
> **PostgreSQL migration / database constraints are authoritative for runtime integrity.**
> To eliminate metadata discrepancies and prevent migration generation drift, all 12 declarative lifecycle CHECK constraints defined in Migration 0037 DDL are mirrored identically in SQLAlchemy `WithdrawalRequest.__table_args__`. Migration 0037 remains the authoritative deployed schema.

> [!IMPORTANT]
> **Beneficiary Name Representation Invariant**:
> `beneficiary_name` is an **input-only** field for bank-account requests. It is canonicalized together with the IBAN into the single authoritative immutable `destination_account` representation:
> ```text
> <IBAN> / <Beneficiary Name>
> ```
> There is **NO** separate `beneficiary_name` column in the database table `withdrawal_requests` or SQLAlchemy model `WithdrawalRequest`. The single database column `destination_account` is the sole source of truth.

```python
class WithdrawalRequest(Base):
    __tablename__ = "withdrawal_requests"
    __table_args__ = (
        CheckConstraint("amount > 0.00", name="chk_withdrawal_amount_positive"),
        CheckConstraint("currency = 'EGP'", name="chk_withdrawal_currency_egp"),
        CheckConstraint(
            "status IN ('REQUESTED', 'APPROVED', 'REJECTED', 'PROCESSING', 'PAID', 'FAILED', 'CANCELLED')",
            name="chk_withdrawal_status_valid",
        ),
        CheckConstraint(
            "destination_type IN ('vodafone_cash', 'instapay', 'bank_account')",
            name="chk_withdrawal_destination_type",
        ),
        CheckConstraint(
            "(status = 'PAID' AND external_payout_reference IS NOT NULL AND length(trim(external_payout_reference)) > 0) "
            "OR (status != 'PAID' AND external_payout_reference IS NULL)",
            name="chk_withdrawal_external_reference_state",
        ),
        CheckConstraint(
            "(status = 'FAILED' AND failure_reason IS NOT NULL AND length(trim(failure_reason)) > 0) "
            "OR (status != 'FAILED')",
            name="chk_withdrawal_failed_reason_mandatory",
        ),
        CheckConstraint(
            "(status IN ('PAID', 'FAILED', 'REJECTED', 'CANCELLED') AND terminal_at IS NOT NULL) "
            "OR (status NOT IN ('PAID', 'FAILED', 'REJECTED', 'CANCELLED') AND terminal_at IS NULL)",
            name="chk_withdrawal_terminal_at_consistency",
        ),
        CheckConstraint(
            "(status = 'PAID' AND paid_at IS NOT NULL) "
            "OR (status != 'PAID' AND paid_at IS NULL)",
            name="chk_withdrawal_paid_at_consistency",
        ),
        CheckConstraint(
            "(status IN ('APPROVED', 'PROCESSING', 'PAID', 'FAILED') AND approved_at IS NOT NULL) "
            "OR (status IN ('REQUESTED', 'REJECTED', 'CANCELLED') AND approved_at IS NULL)",
            name="chk_withdrawal_approved_at_consistency",
        ),
        CheckConstraint(
            "(status IN ('PROCESSING', 'PAID', 'FAILED') AND dispatched_at IS NOT NULL) "
            "OR (status IN ('REQUESTED', 'APPROVED', 'REJECTED', 'CANCELLED') AND dispatched_at IS NULL)",
            name="chk_withdrawal_dispatched_at_consistency",
        ),
        CheckConstraint(
            "(status = 'PROCESSING' "
            "AND processing_claimed_by_admin_id IS NOT NULL "
            "AND processing_claimed_at IS NOT NULL "
            "AND claim_expires_at IS NOT NULL) "
            "OR (status != 'PROCESSING' "
            "AND processing_claimed_by_admin_id IS NULL "
            "AND processing_claimed_at IS NULL "
            "AND claim_expires_at IS NULL)",
            name="chk_withdrawal_claim_state_consistency",
        ),
        CheckConstraint(
            "(status = 'CANCELLED' AND processed_by_admin_id IS NULL) "
            "OR (status IN ('REQUESTED', 'APPROVED', 'PROCESSING') AND processed_by_admin_id IS NULL) "
            "OR (status IN ('PAID', 'FAILED', 'REJECTED') AND processed_by_admin_id IS NOT NULL)",
            name="chk_withdrawal_processed_admin_consistency",
        ),
        UniqueConstraint("internal_withdrawal_id", name="uq_withdrawal_internal_id"),
        UniqueConstraint("customer_id", "client_idempotency_key", name="uq_withdrawal_customer_idempotency"),
        Index("ix_withdrawal_requests_created_at", text("created_at DESC")),
        Index(
            "ix_withdrawal_requests_terminal_at",
            "customer_id",
            text("terminal_at DESC"),
            postgresql_where=text("terminal_at IS NOT NULL"),
        ),
        Index(
            "ix_withdrawal_requests_active_claim",
            "processing_claimed_by_admin_id",
            "claim_expires_at",
            postgresql_where=text("status = 'PROCESSING'"),
        ),
        Index(
            "uq_withdrawal_external_payout_ref",
            "external_payout_reference",
            unique=True,
            postgresql_where=text("external_payout_reference IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    internal_withdrawal_id: Mapped[str] = mapped_column(String(40), nullable=False)
    customer_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    wallet_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("user_wallets.id", ondelete="RESTRICT"), nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2, asdecimal=True), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="EGP")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="REQUESTED", index=True)
    destination_type: Mapped[str] = mapped_column(String(32), nullable=False)
    destination_account: Mapped[str] = mapped_column(String(128), nullable=False)
    client_idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False)
    external_payout_reference: Mapped[str | None] = mapped_column(String(256))
    admin_notes: Mapped[str | None] = mapped_column(Text)
    failure_reason: Mapped[str | None] = mapped_column(Text)
    provider_status: Mapped[str | None] = mapped_column(String(64))

    # Administrative Accountability Separation:
    # processed_by_admin_id: Administrator responsible for the terminal administrative outcome:
    #   - PAID: administrator settling the payout
    #   - FAILED: administrator confirming permanent external failure
    #   - REJECTED: administrator rejecting the request
    #   - CANCELLED: strictly NULL (customer cancellation; customer history recorded in audit/history)
    #   - REQUESTED / APPROVED / PROCESSING: strictly NULL (terminal outcome not reached)
    # processing_claimed_by_admin_id: Administrator holding active operational claim during PROCESSING only:
    #   - Strictly NULL for all non-PROCESSING statuses
    #   - Cleared to NULL on all terminal transitions (PAID, FAILED, REJECTED, CANCELLED)
    # These two concepts are strictly decoupled and must never be conflated.
    processed_by_admin_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("admin_users.id", ondelete="SET NULL"))
    processing_claimed_by_admin_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("admin_users.id", ondelete="SET NULL"))
    processing_claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claim_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claim_generation: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    terminal_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped["User"] = relationship()
    wallet: Mapped["UserWallet"] = relationship()
    processed_by_admin: Mapped["AdminUser | None"] = relationship(foreign_keys=[processed_by_admin_id])
    claimed_by_admin: Mapped["AdminUser | None"] = relationship(foreign_keys=[processing_claimed_by_admin_id])

    def is_claim_stale(self, now: datetime) -> bool:
        """Stale if and only if now strictly greater than claim_expires_at."""
        if not self.claim_expires_at:
            return False
        return now > self.claim_expires_at

    @property
    def masked_destination_account(self) -> str:
        if not self.destination_account:
            return ""
        acc = self.destination_account
        if self.destination_type == "vodafone_cash":
            return acc[:3] + "****" + acc[-4:] if len(acc) >= 7 else "***"
        if self.destination_type == "instapay":
            if "@" in acc:
                user, domain = acc.split("@", 1)
                return (user[0] + "***" + user[-1:] if len(user) > 1 else "*") + "@" + domain
            return acc[:3] + "****" + acc[-4:] if len(acc) >= 7 else "***"
        if self.destination_type == "bank_account":
            if " / " in acc:
                iban, name = acc.split(" / ", 1)
                masked_iban = iban[:4] + "..." + iban[-4:]
                masked_name = name[0] + "***" + name[-1:] if len(name) > 1 else name[:1] + "***"
                return f"{masked_iban} / {masked_name}"
            return acc[:4] + "..." + acc[-4:] if len(acc) >= 8 else "***"
        return "***"
```

---

## 7. Full `WithdrawalService` Method Sequencing Contract

**File to Create**: [`app/services/withdrawal_service.py`](file:///d:/subzone_market/app/services/withdrawal_service.py)

### 7.1 `request_withdrawal(customer_id: int, body: CustomerWithdrawalRequest) -> WithdrawalRequest`
1. **Format Validation**: Amount must be between EGP 50.00 and EGP 5,000.00 inclusive. Currency must be `"EGP"`.
2. **Destination Canonicalization & Beneficiary Name Merging**:
   * For `bank_account`, `body.beneficiary_name` is an input-only field validated ($\ge 3$ characters) and merged with the validated IBAN into canonical `destination_account`: `<IBAN> / <Beneficiary Name>`.
   * For `vodafone_cash` and `instapay`, destination account is validated and canonicalized directly.
   * `beneficiary_name` has no separate database column.
3. **Unlocked Idempotency Pre-Check**: Checks `(customer_id, client_idempotency_key)`. If match exists, evaluates semantic equivalence (including canonical `destination_account`) $\to$ returns existing or raises `IdempotencyConflictError`.
4. **Rank 9 Lock Acquisition**: Locks customer's EGP wallet `FOR UPDATE` via `WalletService.get_customer_wallet_for_update()`.
5. **Active Count Check**:
   Queries count of requests in active states:
   ```text
   At most one active withdrawal may exist per customer (active_count <= 1).

   A new withdrawal request is permitted only when:
   active_count == 0

   where active states are:
   REQUESTED
   APPROVED
   PROCESSING
   ```
   The first withdrawal is therefore valid and becomes `REQUESTED`. If `active_count > 0`, raises `ActiveWithdrawalExistsError` (HTTP 409 Conflict).
6. **Authoritative Rolling 24-Hour Limit Check**:
   Evaluates `rolling_24h_used + amount <= Decimal("10000.00")` for states in `('REQUESTED', 'APPROVED', 'PROCESSING', 'PAID')` with `created_at >= CURRENT_TIMESTAMP - INTERVAL '24 hours'`. If exceeded, raises `DailyLimitExceededError` (HTTP 422).
7. **15-Minute Cooldown Check**:
   Evaluates `now - max(terminal_at) >= timedelta(minutes=15)`. If active, raises `CooldownActiveError` (HTTP 422).
8. **Solvency Check**: Verifies `wallet.balance >= amount`. If insufficient, raises `InsufficientFundsError` (HTTP 409).
9. **Row Insertion under Savepoint**:
   Creates nested savepoint (`sp = db.begin_nested()`). Inserts row in `REQUESTED` status. Calls `db.flush()`. Catches `uq_withdrawal_customer_idempotency` collision $\to$ rolls back savepoint, returns existing idempotent row.
10. **Financial Debit via WalletService**:
    Calls `WalletService.lock_funds(wallet.id, amount, type="WITHDRAWAL_LOCK", reference_type="withdrawal", reference_id=str(withdrawal.id))`.
11. **Outbox Notification Enqueue**:
    Enqueues `WITHDRAWAL_REQUESTED` outbox record inside savepoint.
12. **High-Value Alert Enqueue**:
    If `amount >= Decimal("3000.00")`, enqueues `WITHDRAWAL_HIGH_VALUE_ALERT` inside savepoint.
13. **Flush**: Calls `db.flush()` and returns entity. Router commits.

### 7.2 `cancel_withdrawal(customer_id: int, withdrawal_id: int) -> WithdrawalRequest`
1. **Rank 4 Lock**: Locks `WithdrawalRequest(id=withdrawal_id)` `FOR UPDATE`.
2. **Ownership Guard**: Asserts `withdrawal.customer_id == customer_id`. Non-owner $\to$ 403 Forbidden.
3. **FSM Guard**: Requires `status == 'REQUESTED'`. Replay when already `CANCELLED` $\to$ 409 Conflict; other states $\to$ 409 Conflict.
4. **Rank 9 Lock**: Locks `UserWallet(id=withdrawal.wallet_id)` `FOR UPDATE`.
5. **State Transition**: `status = 'CANCELLED'`, `terminal_at = now`, `processed_by_admin_id = NULL`, all claim fields cleared to `NULL`.
6. **Financial Unlock**: Calls `WalletService.unlock_funds(wallet.id, withdrawal.amount, type="WITHDRAWAL_UNLOCK", reference_type="withdrawal", reference_id=str(withdrawal.id))`.
7. **Notification**: Enqueues `WITHDRAWAL_CANCELLED` notification inside savepoint.
8. **Flush**: Calls `db.flush()` and returns entity. Router commits.

### 7.3 `approve_withdrawal(admin_id: int, withdrawal_id: int, expected_updated_at: datetime | None = None) -> WithdrawalRequest`
1. **Rank 4 Lock**: Locks `WithdrawalRequest` `FOR UPDATE`.
2. **Authoritative Re-Read & Optimistic Concurrency**:
   Re-reads the freshly locked row. If `expected_updated_at` was supplied, compares `withdrawal.updated_at == expected_updated_at`. If mismatched, raises `StaleUpdatedAtError` (HTTP 409 Conflict, `X-Error-Code: STALE_UPDATED_AT`).
3. **FSM Guard**: Requires `status == 'REQUESTED'`. State != `REQUESTED` $\to$ 409 Conflict.
4. **State Transition**: `status = 'APPROVED'`, `approved_at = now`.
5. **Audit**: Records `log_admin_audit(action="WITHDRAWAL_APPROVED", commit=False)`.
6. **Notification**: Enqueues `WITHDRAWAL_APPROVED` notification inside savepoint.
7. **Flush & Token Advance**: Calls `db.flush()` ensuring `updated_at` advances, and returns entity. Router commits.

### 7.4 `reject_withdrawal(admin_id: int, withdrawal_id: int, admin_notes: str, expected_updated_at: datetime | None = None) -> WithdrawalRequest`
1. **Input Guard**: `admin_notes` must be non-empty string.
2. **Rank 4 Lock**: Locks `WithdrawalRequest` `FOR UPDATE`.
3. **Authoritative Re-Read & Optimistic Concurrency**:
   Re-reads the freshly locked row. If `expected_updated_at` provided, verifies `withdrawal.updated_at == expected_updated_at`. Mismatch $\to$ 409 Conflict (`STALE_UPDATED_AT`).
4. **FSM Guard**: Requires `status == 'REQUESTED'`.
5. **Rank 9 Lock**: Locks `UserWallet` `FOR UPDATE`.
6. **State Transition**: `status = 'REJECTED'`, `terminal_at = now`, `processed_by_admin_id = admin_id`, `admin_notes = admin_notes`, all claim fields cleared to `NULL`.
7. **Financial Unlock**: Calls `WalletService.unlock_funds(wallet.id, withdrawal.amount, type="WITHDRAWAL_UNLOCK", reference_type="withdrawal", reference_id=str(withdrawal.id))`.
8. **Audit**: Records `log_admin_audit(action="WITHDRAWAL_REJECTED", commit=False)`.
9. **Notification**: Enqueues `WITHDRAWAL_REJECTED` notification inside savepoint.
10. **Flush & Token Advance**: Calls `db.flush()` and returns entity. Router commits.

### 7.5 `dispatch_withdrawal(admin_id: int, withdrawal_id: int, expected_updated_at: datetime | None = None) -> WithdrawalRequest`
1. **Rank 4 Lock**: Locks `WithdrawalRequest` `FOR UPDATE`.
2. **Authoritative Re-Read & Optimistic Concurrency**:
   Re-reads the freshly locked row. If `expected_updated_at` provided, verifies `withdrawal.updated_at == expected_updated_at`. Mismatch $\to$ 409 Conflict (`STALE_UPDATED_AT`).
3. **FSM Guard**: Requires `status == 'APPROVED'`.
4. **State Transition**: `status = 'PROCESSING'`, `dispatched_at = now`, `processing_claimed_by_admin_id = admin_id`, `processing_claimed_at = now`, `claim_expires_at = now + 30m`, `claim_generation = 1`.
5. **Audit**: Records `log_admin_audit(action="WITHDRAWAL_DISPATCH_CLAIMED", commit=False)`.
6. **Flush & Token Advance**: Calls `db.flush()` and returns entity. Router commits.

### 7.6 `takeover_stale_claim(admin_id: int, withdrawal_id: int, reason: str, confirmed_external_status: bool, expected_updated_at: datetime | None = None) -> WithdrawalRequest`
1. **Input Guards**: `confirmed_external_status` must be `True`; `reason` must be non-empty string.
2. **Rank 4 Lock**: Locks `WithdrawalRequest` `FOR UPDATE`.
3. **Authoritative Re-Read & Optimistic Concurrency**:
   Re-reads the freshly locked row. If `expected_updated_at` provided, verifies `withdrawal.updated_at == expected_updated_at`. Mismatch $\to$ 409 Conflict (`STALE_UPDATED_AT`).
4. **FSM Guard**: Requires `status == 'PROCESSING'`.
5. **Stale Lease Guard**: Requires `now > withdrawal.claim_expires_at` (strictly `>`). If unexpired, raises `ClaimActiveError` (HTTP 409).
6. **State Transition**: `processing_claimed_by_admin_id = admin_id`, `processing_claimed_at = now`, `claim_expires_at = now + 30m`, `claim_generation = current + 1`.
7. **Audit**: Records `log_admin_audit(action="WITHDRAWAL_CLAIM_TAKEOVER", details={"reason": reason}, commit=False)`.
8. **Flush & Token Advance**: Calls `db.flush()` and returns entity. Router commits.

### 7.7 `extend_claim_lease(admin_id: int, withdrawal_id: int) -> WithdrawalRequest`
1. **Rank 4 Lock**: Locks `WithdrawalRequest` `FOR UPDATE`.
2. **FSM Guard**: Requires `status == 'PROCESSING'`.
3. **Claimant Guard**: Requires `withdrawal.processing_claimed_by_admin_id == admin_id`. Non-owner $\to$ 409 Conflict.
4. **Unexpired Guard**: Requires `now <= withdrawal.claim_expires_at`. Expired $\to$ 409 Conflict (`CLAIM_EXPIRED`).
5. **State Transition**: `claim_expires_at = withdrawal.claim_expires_at + timedelta(minutes=30)`.
6. **Audit**: Records `log_admin_audit(action="WITHDRAWAL_LEASE_EXTENDED", commit=False)`.
7. **Flush & Token Advance**: Calls `db.flush()` and returns entity. Router commits.

### 7.8 `reveal_destination(admin_id: int, withdrawal_id: int) -> str`
1. **Rank 4 Lock**: Locks `WithdrawalRequest` `FOR UPDATE`.
2. **FSM Guard**: Requires `status == 'PROCESSING'`.
3. **Claimant Guard**: Requires `withdrawal.processing_claimed_by_admin_id == admin_id`. Non-owner $\to$ 409 Conflict.
4. **Audit**: Records `log_admin_audit(action="WITHDRAWAL_DESTINATION_REVEALED", commit=False)`.
5. **Flush**: Calls `db.flush()`. Returns plaintext canonical destination account to router. Router executes `db.commit()`. Only upon successful commit is plaintext returned in the HTTP response.

### 7.9 `emergency_reveal_destination(superadmin_id: int, withdrawal_id: int, reason: str) -> str`
1. **Authorization Guard**: Superadmin role required (`require_superadmin`). Mandatory non-empty `reason`.
2. **Rank 4 Lock**: Locks `WithdrawalRequest` `FOR UPDATE`.
3. **Terminal Guard**: Disallowed on terminal records (`status IN ('PAID', 'FAILED', 'REJECTED', 'CANCELLED')`).
4. **Audit-Atomic Execution**: Records `log_admin_audit(action="WITHDRAWAL_DESTINATION_EMERGENCY_REVEALED", details={"reason": reason}, commit=False)`.
5. **Flush & Commit Semantics**:
   ```text
   authorize (require_superadmin)
   -> Rank 4 lock
   -> retrieve destination
   -> audit(commit=False)
   -> flush
   -> service returns plaintext to router
   -> router db.commit()
   -> ONLY IF commit succeeds:
        HTTP response contains plaintext
   ```
   If `flush()` or `commit()` fails:
   ```text
   rollback
   -> no plaintext HTTP response emitted
   ```
   Never log plaintext.

### 7.10 `settle_withdrawal(admin_id: int, withdrawal_id: int, external_payout_reference: str, caller_generation: int) -> WithdrawalRequest`
1. **Input Guard**: `external_payout_reference` non-null and non-empty.
2. **Optional Unlocked Pre-Query**: If candidate already `PAID` with identical reference $\to$ proceed to lock for authoritative verification.
3. **Rank 4 Lock**: Locks `WithdrawalRequest` `FOR UPDATE`.
4. **Authoritative Re-Read Protocol**:
   * If `status == 'PAID'` and `external_payout_reference == requested`:
     Idempotent replay (200 OK). Zero wallet mutations, zero ledger rows, zero duplicate notifications. Return existing entity.
   * If `status == 'PAID'` and `external_payout_reference != requested`:
     Raise 409 Conflict (`ALREADY_SETTLED_WITH_DIFFERENT_REFERENCE`).
   * If `status != 'PROCESSING'`:
     Raise 409 Conflict (`INVALID_STATE_TRANSITION`).
5. **Claimant & Generation Guard**: Requires `withdrawal.processing_claimed_by_admin_id == admin_id` and `caller_generation == withdrawal.claim_generation`. Mismatch $\to$ 409 Conflict (`CLAIM_FENCED`).
6. **Full Settlement Contained Inside Nested Savepoint**:
   The entire settlement mutation — wallet lock, financial settlement, state/reference/timestamp mutation, and flush — is contained within a single nested savepoint. This guarantees that if the unique external reference constraint fires, the savepoint rollback also undoes the wallet settlement within the losing transaction:
   ```text
   sp_settlement = db.begin_nested()
     ↓
   [inside sp_settlement]
     Rank 9 UserWallet lock (FOR UPDATE)
     ↓
     WalletService.settle_locked(
         wallet.id, withdrawal.amount,
         type="WITHDRAWAL_PAID",
         reference_type="withdrawal",
         reference_id=str(withdrawal.id)
     )
     ↓
     status                        = 'PAID'
     external_payout_reference     = external_payout_reference   ← set here together with status
     paid_at                       = now
     terminal_at                   = now
     processed_by_admin_id         = admin_id
     processing_claimed_by_admin_id = NULL
     processing_claimed_at          = NULL
     claim_expires_at               = NULL
     [chk_withdrawal_external_reference_state satisfied:
      status = 'PAID' AND external_payout_reference IS NOT NULL]
     ↓
     db.flush()   ← triggers evaluation of uq_withdrawal_external_payout_ref
   ```
   * **Expected collision** on `uq_withdrawal_external_payout_ref` (identified by constraint name):
     ```text
     sp_settlement.rollback()
       → wallet settlement rolled back within this transaction
       → PAID status mutation rolled back within this transaction
       → no partial PAID state or WITHDRAWAL_PAID ledger row survives
       → ExternalPayoutReferenceConflictError (HTTP 409 Conflict)
       → outer router catches and rolls back outer transaction
     ```
   * **Unexpected `IntegrityError`** (any other constraint): re-raise immediately. Never absorbed.
   * Never convert an unrelated database failure into idempotent success.
7. **Audit**: Records `log_admin_audit(action="WITHDRAWAL_SETTLED_PAID", commit=False)` outside `sp_settlement`, within the outer transaction.
8. **Notification**: Enqueues `WITHDRAWAL_PAID` notification inside its own separate notification savepoint (for idempotency-key collision isolation) outside `sp_settlement`.
9. **Flush & Token Advance**: Calls `db.flush()` and returns entity. Router commits.


### 7.11 `fail_withdrawal(admin_id: int, withdrawal_id: int, failure_reason: str, caller_generation: int) -> WithdrawalRequest`
1. **Input Guard**: Non-empty `failure_reason`. Operational confirmation that external transfer permanently failed.
2. **Rank 4 Lock**: Locks `WithdrawalRequest` `FOR UPDATE`.
3. **FSM Guard**: Requires `status == 'PROCESSING'`. Already `FAILED` $\to$ 409 Conflict (`ALREADY_TERMINAL`).
4. **Claimant & Generation Guard**: Requires `withdrawal.processing_claimed_by_admin_id == admin_id` and `caller_generation == withdrawal.claim_generation`. Mismatch $\to$ 409 Conflict (`CLAIM_FENCED`).
5. **Rank 9 Lock**: Locks `UserWallet` `FOR UPDATE`.
6. **Financial Unlock**: Calls `WalletService.unlock_funds(wallet.id, withdrawal.amount, type="WITHDRAWAL_UNLOCK", reference_type="withdrawal", reference_id=str(withdrawal.id))`.
7. **State Transition**: `status = 'FAILED'`, `terminal_at = now`, `processed_by_admin_id = admin_id`, `failure_reason = failure_reason`, `external_payout_reference = NULL`, all claim fields cleared to `NULL`.
8. **Audit & Notification**: Audited (`WITHDRAWAL_FAILED`); enqueues `WITHDRAWAL_FAILED` notification inside savepoint.
9. **Flush & Token Advance**: Calls `db.flush()` and returns entity. Router commits.

---

## 8. Authoritative Lifecycle FSM & State Machine

```text
               +---------------------------------------------+
               |                                             |
               v                                             |
         [ REQUESTED ] -------------------> [ CANCELLED ] (terminal)
            |     |        (customer cancel)
            |     |
            |     +-----------------------> [ REJECTED ] (terminal)
            |              (admin reject)
            v
        [ APPROVED ]
            |
            | (admin dispatch claim)
            v
       +-> [ PROCESSING ] <----------------------------+
       |        |                                      |
       |        | (stale takeover: gen += 1)           |
       |        +--------------------------------------+
       |        |
       |        | (settle: confirmed external success)
       |        v
       |   [ PAID ] (terminal)
       |
       | (fail: confirmed external permanent failure)
       v
  [ FAILED ] (terminal)
```

### FSM Transition Table
| Source State | Target State | Triggering Actor | Invariants & Pre-conditions | Financial Ledger Mutation |
| :--- | :--- | :--- | :--- | :--- |
| *None* | `REQUESTED` | Customer | `active_count == 0`, Rolling 24h $\le$ 10k, Cooldown $\ge 15\text{m}$, Solvency | `WalletService.lock_funds(WITHDRAWAL_LOCK)` |
| `REQUESTED` | `CANCELLED` | Customer | Customer ownership | `WalletService.unlock_funds(WITHDRAWAL_UNLOCK)` |
| `REQUESTED` | `APPROVED` | Admin | Administrative approval | None (Funds remain escrowed) |
| `REQUESTED` | `REJECTED` | Admin | Mandatory rejection notes | `WalletService.unlock_funds(WITHDRAWAL_UNLOCK)` |
| `APPROVED` | `PROCESSING` | Admin | Operational dispatch, lease $= +30\text{m}$, `gen = 1` | None (Funds remain escrowed) |
| `PROCESSING` | `PROCESSING` | Admin | Stale lease (`now > expires_at`), external verified, `gen += 1` | None (Funds remain escrowed) |
| `PROCESSING` | `PAID` | Admin | Claim owner, matching generation, unique external reference | `WalletService.settle_locked(WITHDRAWAL_PAID)` |
| `PROCESSING` | `FAILED` | Admin | Claim owner, matching generation, confirmed permanent failure | `WalletService.unlock_funds(WITHDRAWAL_UNLOCK)` |

---

## 9. State-by-State Lifecycle Timestamp & Accountability Matrix

All timestamps use timezone-aware UTC (`TIMESTAMPTZ`).

### 9.1 State-by-State Column Matrix

| Status | `created_at` | `approved_at` | `dispatched_at` | `paid_at` | `terminal_at` | `processing_claimed_at` | `claim_expires_at` | `processing_claimed_by_admin_id` | `processed_by_admin_id` | `external_payout_reference` | `failure_reason` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`REQUESTED`** | **NOT NULL** | NULL | NULL | NULL | NULL | NULL | NULL | NULL | NULL | NULL | NULL |
| **`APPROVED`** | **NOT NULL** | **NOT NULL** | NULL | NULL | NULL | NULL | NULL | NULL | NULL | NULL | NULL |
| **`PROCESSING`**| **NOT NULL** | **NOT NULL** | **NOT NULL** | NULL | NULL | **NOT NULL** | **NOT NULL** | **NOT NULL** | NULL | NULL | NULL |
| **`PAID`** | **NOT NULL** | **NOT NULL** | **NOT NULL** | **NOT NULL** | **NOT NULL** | NULL | NULL | NULL | **NOT NULL** (settling admin) | **NOT NULL** | NULL |
| **`FAILED`** | **NOT NULL** | **NOT NULL** | **NOT NULL** | NULL | **NOT NULL** | NULL | NULL | NULL | **NOT NULL** (failing admin) | NULL | **NOT NULL** |
| **`REJECTED`** | **NOT NULL** | NULL | NULL | NULL | **NOT NULL** | NULL | NULL | NULL | **NOT NULL** (rejecting admin) | NULL | NULL |
| **`CANCELLED`**| **NOT NULL** | NULL | NULL | NULL | **NOT NULL** | NULL | NULL | NULL | **NULL** (customer cancel) | NULL | NULL |

### 9.2 Authoritative Enforcement Layer Decisions

Each lifecycle invariant is explicitly mapped to its authoritative enforcement layer:

| Lifecycle Invariant | Enforcement Layer | Authoritative Mechanism | Service Guard | Reconciliation Check | Runtime Test Requirement |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`paid_at` Consistency** | **Layer A (Database)** | DB CHECK constraint `chk_withdrawal_paid_at_consistency` | `settle_withdrawal()` sets `paid_at = now`; other methods leave/set NULL | Reconciler flags non-null `paid_at` on non-PAID rows | Test 6, Test 25 |
| **`approved_at` Consistency** | **Layer A (Database)** | DB CHECK constraint `chk_withdrawal_approved_at_consistency` | `approve_withdrawal()` sets `approved_at = now`; rejected/cancelled leave NULL | Reconciler flags null on APPROVED/PROCESSING/PAID/FAILED | Test 3, Test 4, Test 5 |
| **`dispatched_at` Consistency** | **Layer A (Database)** | DB CHECK constraint `chk_withdrawal_dispatched_at_consistency` | `dispatch_claim_withdrawal()` sets `dispatched_at = now` | Reconciler flags null on PROCESSING/PAID/FAILED | Test 5, Test 6 |
| **Claim State Consistency** | **Layer A (Database)** | DB CHECK constraint `chk_withdrawal_claim_state_consistency` | Claimant, claimed_at, and claim_expires_at set together in PROCESSING; cleared to NULL on terminal transitions | Reconciler flags orphan or terminal claim leak | Test 5, Test 7, Test 8, Test 21 |
| **`terminal_at` Consistency** | **Layer A (Database)** | DB CHECK constraint `chk_withdrawal_terminal_at_consistency` | Set to `now` upon entering PAID, FAILED, REJECTED, CANCELLED; NULL in active states | Reconciler flags missing terminal_at on terminal rows | Test 4, Test 6, Test 10, Test 11, Test 12 |
| **External Reference State** | **Layer A (Database)** | DB CHECK constraint `chk_withdrawal_external_reference_state` | Assigned only in `settle_withdrawal()` together with status `PAID` | Reconciler flags missing reference on PAID or reference on non-PAID | Test 6, Test 20, Test 25 |
| **Mandatory Failure Reason** | **Layer A (Database)** | DB CHECK constraint `chk_withdrawal_failed_reason_mandatory` | Mandatory in `fail_withdrawal()` body | Reconciler flags empty failure_reason on FAILED | Test 12, Test 14 |
| **`processed_by_admin_id` Consistency** | **Layer A (Database)** | DB CHECK constraint `chk_withdrawal_processed_admin_consistency` | Set to authenticated admin on PAID/FAILED/REJECTED; set to NULL on CANCELLED | Reconciler flags non-null on CANCELLED/active or null on admin terminal states | Test 4, Test 6, Test 10, Test 12 |
| **Destination Immutability** | **Layer A (Database)** | PostgreSQL trigger `trg_prevent_withdrawal_destination_update` | `WithdrawalService` provides no destination update method | Reconciler checks trigger presence | Test 13, Test 14 |
| **Chronological Ordering** (`created_at <= approved_at <= dispatched_at <= paid_at <= terminal_at`) | **Layer B (Service + Reconciliation)** | Service monotonic timestamp guards + Reconciler chronology audit | Service assigns `now = utc_now()` with `now >= existing_timestamp` | Reconciler evaluates `created_at <= approved_at <= dispatched_at <= paid_at/terminal_at`; flags `TIMESTAMP_ORDER_INVERTED` | Tests 3, 4, 5, 6, 25 explicitly assert non-decreasing timestamps |
| **Single Active Withdrawal** (`active_count <= 1`) | **Layer B (Service + Reconciliation)** | Rank 9 `UserWallet FOR UPDATE` serialization + Reconciler cardinality audit | `request_withdrawal()` counts active requests under Rank 9 lock; raises `ActiveWithdrawalExistsError` if > 0 | Reconciler flags users with `COUNT(active) > 1` | Tests 1, 9, 10 |
| **Authoritative Rolling 24h Limit** ($\le 10,000$ EGP) | **Layer B (Service + Reconciliation)** | Rank 9 `UserWallet FOR UPDATE` serialization + SQL aggregation | Evaluates $\sum \le 10,000$ EGP over counted states in past 24h; raises `DailyLimitExceededError` | Reconciler checks 24h rolling totals | Tests 9, 10 (Subcases A & B) |
| **15-Minute Cooldown** | **Layer B (Service + Reconciliation)** | Rank 9 `UserWallet FOR UPDATE` serialization + `terminal_at` query | Evaluates `now - max(terminal_at) >= 15m`; raises `CooldownActiveError` | Reconciler checks terminal interval | Test 10, Test 11, Test 12 |

---

## 10. Claim Protocol, Leases & Generation Fencing

1. **Default Lease Duration**: Exactly 30 minutes (`now + timedelta(minutes=30)`).
2. **Stale Condition**: Strictly `now > claim_expires_at` (NOT `>=`).
3. **No Active Force Takeover**: An unexpired claim (`now <= claim_expires_at`) cannot be taken over by any operator, including superadmins.
4. **Claim Generation Fencing**:
   * First dispatch: `claim_generation = 1`.
   * Each stale takeover: `claim_generation = current + 1`.
   * Settlement (`POST /settle`) and Failure (`POST /fail`) **MUST** provide `caller_generation`.
   * Under Rank 4 lock: if `caller_generation != withdrawal.claim_generation`, the request is rejected with HTTP 409 Conflict (`CLAIM_FENCED`).
5. **Terminal Cleanup**:
   Every terminal transition (`PAID`, `FAILED`, `REJECTED`, `CANCELLED`) clears all three claim fields (`processing_claimed_by_admin_id = NULL`, `processing_claimed_at = NULL`, `claim_expires_at = NULL`), enforced by DB constraint `chk_withdrawal_claim_state_consistency`.
6. **Administrative Accountability Role Decoupling (`processed_by_admin_id` vs `processing_claimed_by_admin_id`)**:
   * `processing_claimed_by_admin_id`: Represents the administrator holding the *active operational lock/lease* during `PROCESSING`. It is transient, subject to lease expiration and stale takeover, and strictly `NULL` in all non-`PROCESSING` states.
   * `processed_by_admin_id`: Represents the administrator responsible for the *terminal administrative outcome*.
     - `PAID`: Administrator executing settlement payout.
     - `FAILED`: Administrator confirming permanent external failure.
     - `REJECTED`: Administrator rejecting the request.
     - `CANCELLED`: Strictly `NULL`. Customer cancellation is performed by the customer, and customer cancellation history is recorded in audit/history, not falsely attributed to an administrator.
     - `REQUESTED` / `APPROVED` / `PROCESSING`: Strictly `NULL` (no terminal administrative outcome has occurred).
   * **Absolute Invariant**: `processed_by_admin_id` and `processing_claimed_by_admin_id` serve entirely distinct purposes and must never be conflated.

---

## 11. Request, Settlement & Concurrency Token Contracts

### 11.1 Customer Submission Idempotency & Canonical Beneficiary Representation
* Key identity: `(customer_id, client_idempotency_key)`.
* Canonical destination account construction:
  * For `bank_account`, the input `beneficiary_name` is merged with the IBAN into `<IBAN> / <Beneficiary Name>`.
  * `beneficiary_name` is not stored in a separate column; the resulting string in `destination_account` is authoritative.
* Semantic comparison:
  * `amount`: quantized `Decimal` match (`quantize_money(body.amount) == existing.amount`)
  * `currency`: strictly `"EGP"`
  * `destination_type`: string match
  * `destination_account`: canonicalized comparison (`canonicalize_destination(...) == existing.destination_account`)
* Identical request $\to$ return existing withdrawal idempotently (HTTP 200/201).
* Different payload $\to$ raise `IdempotencyConflictError` (HTTP 409 Conflict).
* Cross-customer isolation: Customer A's key cannot collide with or hijack Customer B's submission.

### 11.2 Settlement Idempotency & External Reference Collision
* If a request is received to settle an already `PAID` withdrawal:
  * Same external reference $\to$ Idempotent replay: returns existing `PAID` entity, zero financial mutations, zero ledger rows, zero duplicate notifications.
  * Different external reference $\to$ 409 Conflict (`ALREADY_SETTLED_WITH_DIFFERENT_REFERENCE`).
* External reference collision protocol:
  * Pre-check + database partial UNIQUE constraint (`uq_withdrawal_external_payout_ref`) + nested savepoint (`sp = db.begin_nested()`) + constraint-specific `IntegrityError` handling.
  * Savepoint rollback on collision $\to$ raise `ExternalPayoutReferenceConflictError` $\to$ outer API router catches and rolls back outer transaction.
  * Unexpected `IntegrityError` re-raises immediately.

### 11.3 Optimistic Concurrency Token Contract (`updated_at` Must Be Verified)
`updated_at` is a real concurrency token.

Every `WithdrawalRequest` mutation that is intended to invalidate a previously captured `expected_updated_at` MUST advance `updated_at`.

> [!IMPORTANT]
> **Verification Requirement**:
> `updated_at` advance MUST be verified during implementation and PostgreSQL 16 testing. The architecture/implementation plan is not itself evidence that the behavior has already passed. SQLAlchemy's `onupdate` behavior must be empirically proven to advance `updated_at` on every relevant service mutation in PostgreSQL 16.

The service execution contract:
1. Acquire the Rank 4 row lock (`FOR UPDATE`).
2. Re-read the authoritative row from the database.
3. Compare `expected_updated_at` against the freshly locked value.
4. Reject stale values with HTTP 409 Conflict (`X-Error-Code: STALE_UPDATED_AT`).
5. Mutate the row.
6. Flush (`db.flush()`).
7. Allow `updated_at` to advance.

The implementation tests (specifically Test 19) must explicitly verify:
$$T_1 \ne T_2 \quad (T_2 > T_1)$$
after a deterministic mutation such as approval.

---

## 12. Limits, Cooldown & Solvency

1. **Single Active Withdrawal**:
   At most one active withdrawal may exist per customer.

   A new withdrawal request is permitted only when:
   ```text
   active_count == 0
   ```
   where active states are:
   - `REQUESTED`
   - `APPROVED`
   - `PROCESSING`

   The first withdrawal is therefore valid and becomes `REQUESTED`.

   The invariant is:
   ```text
   active_count <= 1
   ```
   and the new-request eligibility condition is:
   ```text
   active_count == 0
   ```

   Preserve Rank 9 `UserWallet FOR UPDATE` serialization.
   No declarative database constraint is claimed to enforce this because serialization and concurrency enforcement are handled at the service/transaction boundary under the Rank 9 `UserWallet` pessimistic row lock.

2. **Authoritative Rolling 24-Hour Limit**:
   $$\text{rolling\_24h\_used} = \sum_{\text{counted}} \text{amount} \quad (\text{for } \text{created\_at} \ge \text{now} - 24\text{h})$$
   $$\text{rolling\_24h\_used} + \text{requested\_amount} \le 10,000.00\text{ EGP}$$
   Counted states: `REQUESTED`, `APPROVED`, `PROCESSING`, `PAID`.
   Excluded/restored states: `REJECTED`, `CANCELLED`, `FAILED`.
   Serialized strictly under Rank 9 `UserWallet` lock (`FOR UPDATE`).

3. **15-Minute Cooldown**: $\text{now} - \max(\text{terminal\_at}) \ge 15\text{ minutes}$.
4. **Solvency**: $\text{wallet.balance} \ge \text{amount}$.

### 12.5 Deterministic Time Control for Lifecycle Tests

To validate time-dependent domain rules (15-minute cooldown, rolling 24-hour limit lookback, 30-minute claim lease expiration) without introducing non-deterministic delays (`time.sleep()`) or corrupting domain state through manual database timestamp manipulation, the test suite uses an explicit, deterministic test-clock strategy.

#### 1. Repository Clock Alignment & Production Invariance
* **Repository Precedent**: The repository standardizes on timezone-aware UTC datetime generation via `utc_now() -> datetime` (`datetime.now(UTC)`), defined in [`app/models.py`](file:///d:/subzone_market/app/models.py) and service modules (`giveaway_service`, `promocode_service`, `referral_service`).
* **Production Integrity**: Production lifecycle methods in `WithdrawalService` MUST continue to use the authoritative UTC-aware clock (`now = utc_now()`). No intrusive production dependency-injection container or artificial time abstraction is introduced to production code.

#### 2. Minimal Test-Only Clock Control Mechanism
* In [`tests/test_phase7b_withdrawal_postgres_concurrency.py`](file:///d:/subzone_market/tests/test_phase7b_withdrawal_postgres_concurrency.py), a test fixture `deterministic_clock` controls simulated time by monkeypatching `app.services.withdrawal_service.utc_now`:
  ```python
  class DeterministicClock:
      def __init__(self, start_time: datetime):
          self.current_time = start_time

      def now(self) -> datetime:
          return self.current_time

      def advance(self, delta: timedelta) -> datetime:
          self.current_time += delta
          return self.current_time
  ```
* **Strict Invariant — Zero Post-Transition Timestamp Mutation**: Tests must **NEVER** execute a real domain lifecycle transition and then manually execute raw SQL / ORM updates on `terminal_at`, `claim_expires_at`, or `created_at` into the past merely to satisfy cooldown or expiration. Doing so invalidates domain integrity.
* **Authoritative Sequence**:
  ```text
  Deterministic Test Clock Flow
  -----------------------------
  1. Initialize clock at T0 (e.g. 2026-09-01 12:00:00 UTC).
  2. Execute real domain transition (e.g. reject_withdrawal).
     → Service evaluates now = utc_now() = T0
     → Service persists terminal_at = T0 via production code.
  3. Advance test clock to T1 = T0 + timedelta(minutes=20).
  4. Subsequent domain operation (e.g. request_withdrawal) executes at T1:
     → Cooldown evaluated: T1 - T0 = 20m >= 15m (cooldown cleanly satisfied).
     → Rolling 24h window evaluated: T0 >= T1 - 24h (correctly within 24h window).
  ```

#### 3. Uniform Test Clock Application Across All Test Categories
The deterministic clock is applied consistently across all test categories requiring elapsed time verification:
1. **Cooldown & Daily-Limit Restoration Tests (Tests 10B, 11, 12)**: Clock advances from $T_0$ to $T_1 = T_0 + 20\text{m}$ to satisfy the 15-minute cooldown cleanly before testing new request limits.
2. **Lease Expiration & Stale Takeover Tests (Tests 7, 8)**: Initial dispatch occurs at $T_0$ (`claim_expires_at = T_0 + 30\text{m}`). The test clock advances to $T_1 = T_0 + 31\text{m}$ ($T_1 > \text{claim\_expires\_at}$), deterministically triggering stale status for takeover verification without sleeping.
3. **Optimistic Concurrency & Token Advance Tests (Test 19)**: Token advancement ($T_2 > T_1$) is verified across distinct mutations.
4. **Timestamp Ordering Tests (Tests 3, 4, 5, 6, 25)**: Explicitly asserts non-decreasing progression ($T_0 \le T_1 \le T_2$) across lifecycle states.

---

## 13. Destination Validation & Database Trigger

### 13.1 Canonicalization Rules & Input Beneficiary Name
1. **Vodafone Cash (`vodafone_cash`)**:
   * Must match regex `^01[0125][0-9]{8}$` (11 digits, valid Egyptian mobile prefixes 010, 011, 012, 015).
2. **InstaPay (`instapay`)**:
   * Either valid lowercase IPA handle (`^[a-z0-9._-]+@instapay$`) or 11-digit mobile matching Vodafone Cash regex.
3. **Egyptian Bank Account (`bank_account`)**:
   * Format: `<IBAN> / <Beneficiary Name>`.
   * `beneficiary_name` is an input-only field from the customer request schema. It is canonicalized together with the IBAN into the single authoritative immutable `destination_account` representation.
   * IBAN must be exactly 29 alphanumeric characters starting with `EG`.
   * Validated using standard ISO 7064 Mod-97 checksum algorithm.
   * Beneficiary Name must be at least 3 characters.
   * There must NOT be a second authoritative beneficiary-name column in the database.

### 13.2 Database Trigger Immutability
The PostgreSQL trigger `trg_prevent_withdrawal_destination_update` executes `BEFORE UPDATE ON withdrawal_requests`. It raises an exception if `OLD.destination_type IS DISTINCT FROM NEW.destination_type` or `OLD.destination_account IS DISTINCT FROM NEW.destination_account`. Legitimate updates to status, timestamps, claims, or external references proceed unimpeded.

---

## 14. Customer REST APIs

**File to Modify**: [`app/customer_api.py`](file:///d:/subzone_market/app/customer_api.py)

1. `POST /api/v1/market/me/withdrawals`:
   * Authenticated customer via `get_current_customer`.
   * Body: `CustomerWithdrawalCreateRequest(amount, destination_type, destination_account, beneficiary_name, idempotency_key)`.
   * Note: `beneficiary_name` is merged with `destination_account` during canonicalization and is not stored in a separate column.
   * Calls `WithdrawalService.request_withdrawal()`. Router executes single `db.commit()`.
2. `GET /api/v1/market/me/withdrawals`:
   * Paginated list (`page`, `page_size`, `total_pages`). Ordered by `created_at DESC`.
   * Returns masked destination accounts.
3. `GET /api/v1/market/me/withdrawals/{id}`:
   * Detail endpoint asserting customer ownership. Returns masked destination account.
4. `POST /api/v1/market/me/withdrawals/{id}/cancel`:
   * Calls `WithdrawalService.cancel_withdrawal()`. Router executes single `db.commit()`.

---

## 15. Admin REST APIs

**File to Create**: [`app/admin/withdrawals.py`](file:///d:/subzone_market/app/admin/withdrawals.py)  
**File to Modify**: [`app/main.py`](file:///d:/subzone_market/app/main.py) (register router)

1. `GET /api/v1/admin/withdrawals`: Paginated list with status and date filters. Masked destinations.
2. `GET /api/v1/admin/withdrawals/{id}`: Full detail with masked destination and active claim metadata.
3. `POST /api/v1/admin/withdrawals/{id}/approve`: Calls `svc.approve_withdrawal()`; router commits.
4. `POST /api/v1/admin/withdrawals/{id}/reject`: Calls `svc.reject_withdrawal()`; router commits.
5. `POST /api/v1/admin/withdrawals/{id}/dispatch`: Calls `svc.dispatch_withdrawal()`; router commits.
6. `POST /api/v1/admin/withdrawals/{id}/reveal-destination`: Claimant only. Calls `svc.reveal_destination()`; router commits.
7. `POST /api/v1/admin/withdrawals/{id}/emergency-reveal-destination`: Superadmin only. Calls `svc.emergency_reveal_destination()`; router commits.
8. `POST /api/v1/admin/withdrawals/{id}/claim-takeover`: Calls `svc.takeover_stale_claim()`; router commits.
9. `POST /api/v1/admin/withdrawals/{id}/extend-claim-lease`: Calls `svc.extend_claim_lease()`; router commits.
10. `POST /api/v1/admin/withdrawals/{id}/settle`: Calls `svc.settle_withdrawal()`; router commits.
11. `POST /api/v1/admin/withdrawals/{id}/fail`: Calls `svc.fail_withdrawal()`; router commits.

All mutations require administrative authentication (`require_admin` / `require_superadmin`) and CSRF validation.

---

## 16. RBAC, Security & Audit-Atomic Reveal

1. **Default Masking**: All list and detail endpoints return masked destination representations.
2. **Claim-Gated Normal Reveal**: Permitted strictly to the administrator who currently owns the active claim on the withdrawal during `PROCESSING`. Audited via `log_admin_audit(commit=False)`.
3. **Emergency Reveal Protocol**:
   * Superadmin role required (`require_superadmin`).
   * Mandatory non-empty reason provided by operator.
   * Lock Rank 4 `WithdrawalRequest` `FOR UPDATE`.
   * Record `log_admin_audit(action="WITHDRAWAL_DESTINATION_EMERGENCY_REVEALED", details={"reason": reason}, commit=False)` with reason.
   * Call `db.flush()`. Must succeed before plaintext is returned.
   * Router executes `db.commit()`. Plaintext is emitted in HTTP response **only after successful commit**.
   * If audit or commit fails, outer transaction rolls back; **zero HTTP response containing plaintext is emitted**.
4. **Zero Plaintext Logging**: Plaintext destination accounts are **never** logged to application logs, audit log `details`, or exception messages.

---

## 17. Notifications, Transactional Outbox & Mandatory Repository Verification

**File to Create**: [`app/services/withdrawal_notifications.py`](file:///d:/subzone_market/app/services/withdrawal_notifications.py)

### 17.1 Mandatory Repository Verification of Notification Infrastructure
> [!IMPORTANT]
> **Authoritative Repository Contract**:
> The architecture document is not authoritative for concrete repository symbol names; the repository is authoritative for existing notification infrastructure.
> 
> Before implementation, the author must verify the concrete existing repository symbols and models:
> 1. `NotificationDelivery` model in [`app/models.py`](file:///d:/subzone_market/app/models.py): verify all column names (`id`, `order_id`, `notification_type`, `channel`, `recipient`, `status`, `payload`, `idempotency_key`, `created_at`, `sent_at`, etc.).
> 2. Unique constraints: verify `uq_notification_delivery` and `uq_notification_idempotency_key`.
> 3. Idempotency key conventions: verify format and unique behavior.
> 4. Notification type strings and routing conventions.
> 5. Configuration settings in [`app/config.py`](file:///d:/subzone_market/app/config.py): verify `settings.effective_support_group_chat_id()` and `settings.support_general_thread_id`.
> 6. Existing outbox helpers and stale-SENDING recovery jobs.
> 7. Re-use existing infrastructure without inventing alternative tables or redundant settings.

### 17.2 Customer Lifecycle Events
* `WITHDRAWAL_REQUESTED`, `WITHDRAWAL_APPROVED`, `WITHDRAWAL_REJECTED`, `WITHDRAWAL_CANCELLED`, `WITHDRAWAL_PAID`, `WITHDRAWAL_FAILED`.

### 17.3 High-Value Operational Alert
* Condition: `amount >= Decimal("3000.00")` (strictly EGP-only).
* Notification type: `"WITHDRAWAL_HIGH_VALUE_ALERT"`.
* Idempotency key: `f"withdrawal:{withdrawal.id}:HIGH_VALUE_ALERT"`.
* Recipient: Administrative Telegram chat/topic resolved via `settings.effective_support_group_chat_id()` and thread `settings.support_general_thread_id`. Never the customer.

### 17.4 Outbox Failure & Duplicate Semantics
* **Expected Duplicate Collision**:
  When a duplicate notification key collision occurs on `uq_notification_idempotency_key`:
  ```text
  Existing notification remains authoritative.
  No duplicate notification row is created.
  The financial/domain mutation remains valid.
  The outer transaction remains committable.
  ```
  The nested savepoint rolls back (`sp.rollback()`), absorbing the collision safely.
* **Unexpected IntegrityError or Connection Crash**:
  ```text
  nested savepoint rollback
          ↓
  exception propagates immediately
          ↓
  outer caller rolls back transaction
          ↓
  no financial or domain mutation is committed
  ```

---

## 18. Exact Bidirectional Reconciliation Engine

**File to Modify**: [`app/services/reconciliation.py`](file:///d:/subzone_market/app/services/reconciliation.py)

1. **Read-Only Diagnostics**: `reconcile_cross_domain()` executes zero mutations and acquires zero `FOR UPDATE` locks.
2. **Forward Cardinality Check (Withdrawal $\to$ Wallet)**:
   Verifies every `WithdrawalRequest` has the exact allowed ledger transaction set:
   * `REQUESTED`: 1 LOCK, 0 UNLOCK, 0 PAID
   * `APPROVED`: 1 LOCK, 0 UNLOCK, 0 PAID
   * `PROCESSING`: 1 LOCK, 0 UNLOCK, 0 PAID
   * `PAID`: 1 LOCK, 0 UNLOCK, 1 PAID
   * `REJECTED`: 1 LOCK, 1 UNLOCK, 0 PAID
   * `CANCELLED`: 1 LOCK, 1 UNLOCK, 0 PAID
   * `FAILED`: 1 LOCK, 1 UNLOCK, 0 PAID
   * Detects: missing lock, missing unlock, missing paid, duplicate transactions, wrong amount, wrong wallet, wrong customer, wrong currency, wrong transaction type.
3. **Reverse Orphan Scan (Wallet $\to$ Withdrawal)**:
   Scans all `WalletTransaction` where `reference_type == 'withdrawal'`. Proves every row maps 1:1 to a valid `WithdrawalRequest`. Detects orphan LOCK, orphan UNLOCK, orphan PAID, invalid reference, duplicate/multiple mappings.
4. **Parity Checks**:
   * `wallet.balance == SUM(wallet_transactions.available_delta)`
   * `wallet.locked_balance == SUM(wallet_transactions.locked_delta)`
   * `wallet.locked_balance == SUM(active withdrawal amounts)` across `REQUESTED`, `APPROVED`, `PROCESSING`.
   * Terminal records have all 3 claim fields NULL.
   * `PAID` has non-null external reference; non-`PAID` has NULL reference.
5. **Lifecycle Gate**: Any safety gate executing during a mutation runs inside the caller-owned transaction under the Rank 4 `WithdrawalRequest` lock.

---

## 19. Next.js Admin Dashboard Interface

1. **API Client (File to Create)**: [`admin-dashboard/src/lib/api/withdrawals.ts`](file:///d:/subzone_market/admin-dashboard/src/lib/api/withdrawals.ts).
2. **Governance List (File to Create)**: [`admin-dashboard/src/app/(dashboard)/withdrawals/page.tsx`](file:///d:/subzone_market/admin-dashboard/src/app/(dashboard)/withdrawals/page.tsx) with status filters, search, and claim badges.
3. **Governance Detail (File to Create)**: [`admin-dashboard/src/app/(dashboard)/withdrawals/[id]/page.tsx`](file:///d:/subzone_market/admin-dashboard/src/app/(dashboard)/withdrawals/[id]/page.tsx) with server-driven balances, claim lease timer, masked destination, audited reveal modals, and governance actions.
4. **Sidebar Navigation (File to Modify)**: Adds "Withdrawals" (`/withdrawals`, icon: `Banknote`) in [`admin-dashboard/src/components/layout/AdminSidebar.tsx`](file:///d:/subzone_market/admin-dashboard/src/components/layout/AdminSidebar.tsx).
5. **Zero Frontend Calculation**: Frontend performs zero financial calculations. All balances and limits come from the backend.

---

## 20. Deterministic PostgreSQL 16 Concurrency Test Matrix (Tests 1–26)

**File to Create**: [`tests/test_phase7b_withdrawal_postgres_concurrency.py`](file:///d:/subzone_market/tests/test_phase7b_withdrawal_postgres_concurrency.py)

All 26 tests execute against live PostgreSQL 16 using:
* Independent SQLAlchemy Sessions per worker thread
* Independent worker threads (`threading.Thread`)
* Deterministic `threading.Event` synchronization barriers controlling exact lock interleaving
* Zero `time.sleep()` calls
* Authoritative re-read after blocked lock acquisition.

### Test 1: `test_concurrent_withdrawal_creation`
* **Interleaving**: Worker A acquires Rank 9 `UserWallet` lock for 80 EGP $\to$ signals `event_a_locked`. Worker B attempts 80 EGP withdrawal (wallet balance = 100 EGP) $\to$ blocks on Rank 9 lock in PostgreSQL kernel. Worker A inserts withdrawal, locks 80 EGP, commits $\to$ signals `event_a_committed`. Worker B unblocks, re-reads wallet under newly acquired Rank 9 lock, sees available balance = 20 EGP < 80 EGP, fails with `InsufficientFundsError` (HTTP 409).
* **Assertions**: Exactly 1 withdrawal row persisted (80 EGP, `REQUESTED`). `wallet.balance == Decimal("20.00")`, `wallet.locked_balance == Decimal("80.00")`. Exactly 1 `WITHDRAWAL_LOCK` ledger row.

### Test 2: `test_concurrent_withdrawal_vs_checkout`
* **Interleaving**: Worker A (withdrawal of 70 EGP) acquires Rank 9 `UserWallet` lock $\to$ signals `event_w_locked`. Worker B (store checkout of 60 EGP via `subzone_wallet`, wallet balance = 100 EGP) attempts Rank 9 lock $\to$ blocks in PostgreSQL. Worker A finishes `lock_funds(70.00)`, commits. Worker B unblocks, re-reads wallet under Rank 9 lock, evaluates available balance (30 EGP < 60 EGP), fails with `InsufficientFundsError`. Checkout session rolls back; Order remains unpaid/cancelled.
* **Assertions**: `wallet.balance == Decimal("30.00")`, `wallet.locked_balance == Decimal("70.00")`. `balance == SUM(available_delta)`. `locked_balance == SUM(locked_delta)`. Exactly 1 `WITHDRAWAL_LOCK` transaction. Exactly 0 `STORE_PURCHASE` transactions. `total_spent == 0.00`, `total_withdrawn == 0.00`. Zero lost updates. Full cross-domain reconciliation passes.

### Test 3: `test_concurrent_approval_vs_rejection`
* **Interleaving**: Admin A acquires Rank 4 `WithdrawalRequest` lock for approve $\to$ signals `event_a_locked`. Admin B attempts reject on same request $\to$ blocks on Rank 4 lock. Admin A transitions to `APPROVED`, commits. Admin B unblocks, re-reads `status == 'APPROVED'`, fails with `InvalidStateTransitionError` (HTTP 409).
* **Assertions**: Status remains `APPROVED`. Funds remain escrowed. Zero `WITHDRAWAL_UNLOCK` executed.

### Test 4: `test_concurrent_cancellation_vs_approval`
* **Interleaving**: Customer acquires Rank 4 lock for cancel $\to$ signals `event_c_locked`. Admin attempts approve on same request $\to$ blocks on Rank 4 lock. Customer acquires Rank 9 lock, unlocks funds, sets `status = 'CANCELLED'`, commits. Admin unblocks, re-reads `status == 'CANCELLED'`, fails with `InvalidStateTransitionError` (HTTP 409).
* **Assertions**: Status is `CANCELLED`. `locked_balance == Decimal("0.00")`. Exactly 1 LOCK, 1 UNLOCK.

### Test 5: `test_concurrent_dispatch_claim`
* **Interleaving**: Admin A acquires Rank 4 lock on `APPROVED` request for dispatch $\to$ signals `event_a_locked`. Admin B attempts dispatch on same request $\to$ blocks on Rank 4 lock. Admin A transitions to `PROCESSING`, sets claimant Admin A, `claim_generation = 1`, lease $= +30\text{m}$, commits. Admin B unblocks, re-reads `status == 'PROCESSING'`, fails with `InvalidStateTransitionError` (HTTP 409).
* **Assertions**: Admin A owns active claim. `claim_generation == 1`. Zero double dispatch.

### Test 6: `test_concurrent_settlement`
* **Interleaving**: Admin A (claimant, `gen=1`) acquires Rank 4 lock for settlement with `REF-A` $\to$ signals `event_a_locked`. Admin B attempts settlement on same request $\to$ blocks on Rank 4 lock. Admin A settles locked funds (`WITHDRAWAL_PAID`), sets `status = 'PAID'`, commits. Admin B unblocks, re-reads `status == 'PAID'`:
  - If using same reference: returns existing `PAID` entity idempotently (200 OK).
  - If using different reference: fails with `ALREADY_SETTLED_WITH_DIFFERENT_REFERENCE` (HTTP 409).
* **Assertions**: Exactly 1 `WITHDRAWAL_PAID` transaction. Status is `PAID`. `total_withdrawn` incremented once.

### Test 7: `test_concurrent_stale_claim_takeover`
* **Interleaving**: Request in `PROCESSING`, lease assigned at $T_0$ (`claim_expires_at = T_0 + 30\text{m}`). Deterministic test clock advances to $T_1 = T_0 + 31\text{m}$ ($T_1 > \text{claim\_expires\_at}$, lease strictly expired). Admin B acquires Rank 4 lock for takeover $\to$ signals `event_b_locked`. Admin C attempts takeover on same request $\to$ blocks on Rank 4 lock. Admin B increments `claim_generation = 2`, sets claimant Admin B, renews lease ($T_1 + 30\text{m}$), commits. Admin C unblocks, re-reads under Rank 4 lock, sees lease is now unexpired (`now <= claim_expires_at`), fails with `ClaimActiveError` (HTTP 409).
* **Assertions**: Admin B owns claim with `claim_generation == 2`. Admin C takeover rejected. Zero `time.sleep()` calls; lease expiration driven entirely by deterministic clock advance.

### Test 8: `test_old_claimant_settle_fenced_after_takeover`
* **Interleaving**: Admin A held `gen=1` at $T_0$. Deterministic test clock advances to $T_1 = T_0 + 31\text{m}$ (lease strictly expired). Admin B executes stale takeover $\to$ commits `claim_generation = 2`. Admin A attempts `settle_withdrawal(caller_generation=1)`. Under Rank 4 lock, service evaluates `caller_generation (1) != withdrawal.claim_generation (2)`. Admin A is rejected with `ClaimFencedError` (HTTP 409). Admin B submits `settle_withdrawal(caller_generation=2)` $\to$ succeeds.
* **Assertions**: Status is `PAID`. Settled by Admin B. Admin A's stale attempt was completely fenced.

### Test 9: `test_daily_limit_race_valid_requests`
* **Interleaving**: Customer has 5,000.00 EGP used in past 24h. Thread A submits 3,000.00 EGP, acquires Rank 9 lock $\to$ signals `event_a_locked`. Thread B submits 3,000.00 EGP $\to$ blocks on Rank 9 lock. Thread A verifies $5k + 3k = 8k \le 10k$, inserts withdrawal, commits. Thread B unblocks, re-queries `rolling_24h_used` under Rank 9 lock: $8k + 3k = 11k > 10k$. Thread B is rejected with `DailyLimitExceededError` (HTTP 422).
* **Assertions**: Exactly 1 new request created (total active locked = 3,000.00 EGP). Daily cap strictly preserved.

### Test 10: `test_daily_limit_restoration_on_rejection`
* **Objective**: Unambiguously prove the daily-limit restoration invariant and ensure `active_count` is never the accidental reason for failure. Proves both (1) that the rolling 24-hour limit strictly causes rejection when `active_count == 0`, and (2) that the real administrative rejection transition restores capacity without manual database timestamp manipulation.
* **Subcase 10A — Isolation of Daily-Limit Rejection & REJECTED Status Exclusion (`active_count == 0` at all times)**:
  * **Exact withdrawal states**:
    - Withdrawal 1: `PAID` 7,000.00 EGP (`created_at` = $T_0 - 2\text{h}$, `terminal_at` = $T_0 - 90\text{m} > 15\text{m}$ cooldown).
    - Withdrawal 2: `REJECTED` 3,000.00 EGP (`created_at` = $T_0 - 1\text{h}$, `terminal_at` = $T_0 - 30\text{m} > 15\text{m}$ cooldown).
  * **Exact amounts**: W1 = 7,000.00 EGP (PAID), W2 = 3,000.00 EGP (REJECTED).
  * **Exact rolling 24h total**: `rolling_24h_used = 7,000.00 EGP` (W2 in `REJECTED` is excluded from rolling sum: $\sum = 7,000.00$ EGP).
  * **Exact active_count**: `active_count = 0` (both W1 and W2 are terminal).
  * **First attempt at $T_0$**: Customer submits a request for 4,000.00 EGP.
  * **Exact reason for first failure**: `DailyLimitExceededError` (HTTP 422). Single-active check passes (`active_count == 0`), cooldown check passes ($30\text{m} > 15\text{m}$), solvency check passes (wallet balance $\ge 4,000.00$ EGP). The failure is exclusively and unambiguously the daily-limit arithmetic ($7,000.00 + 4,000.00 = 11,000.00 > 10,000.00$ EGP). `active_count` plays zero role in the rejection.
  * **Exact transition / proof that REJECTED is excluded**: If the 3,000.00 EGP in `REJECTED` were counted, rolling sum would be 10,000.00 EGP and any request would fail. Customer now requests 3,000.00 EGP.
  * **Exact retry result**: Calculation: $7,000.00 + 3,000.00 = 10,000.00 \le 10,000.00$ EGP. Retry succeeds immediately (HTTP 201 Created), creating Withdrawal 3 (`REQUESTED`, 3,000.00 EGP). Proves `REJECTED` contributes 0.00 EGP to rolling 24h limit.
* **Subcase 10B — Capacity Restoration on Administrative Rejection Transition**:
  * **Initial setup (at deterministic test clock $T_0$)**:
    - Withdrawal 1: `PAID` 7,000.00 EGP (`created_at` = $T_0 - 2\text{h}$, `terminal_at` = $T_0 - 90\text{m}$, cooldown satisfied).
    - Withdrawal 2: `REQUESTED` 3,000.00 EGP (`created_at` = $T_0 - 45\text{m}$).
    - Rolling 24h total: $7,000.00 + 3,000.00 = 10,000.00$ EGP. `active_count = 1`.
  * **Real lifecycle transition at $T_0$**:
    - Administrator executes real `reject_withdrawal(withdrawal_2.id, admin_id=1, reason="Destination account invalid")`.
    - Under Rank 4 lock, W2 transitions: `status = 'REJECTED'`, `terminal_at = T0` (persisted by the service using current clock time $T_0$).
    - **Zero Database Timestamp Mutation**: The test does NOT manually update or back-date `terminal_at`.
  * **Advance deterministic test clock to $T_1$**:
    - Test advances deterministic clock: $T_1 = T_0 + \text{timedelta(minutes=20)}$.
    - **Post-transition state evaluated at $T_1$**:
      - States: W1 (`PAID`, 7,000.00 EGP), W2 (`REJECTED`, 3,000.00 EGP).
      - `terminal_at` of W2 is $T_0$.
      - Cooldown evaluation: $T_1 - T_0 = 20\text{ minutes} \ge 15\text{ minutes}$ (cooldown cleanly satisfied).
      - `active_count == 0` (W2 is now terminal `REJECTED`).
      - `rolling_24h_used == 7,000.00 EGP` (W2 was removed from counted states by rejection).
  * **First attempt after rejection at $T_1$ (proving daily limit is active and isolated)**:
    - Customer attempts a request for 4,000.00 EGP.
    - Calculation: $7,000.00 + 4,000.00 = 11,000.00 > 10,000.00$ EGP.
    - **Exact reason for first failure**: `DailyLimitExceededError` (HTTP 422). `active_count == 0` (satisfied), cooldown satisfied ($20\text{m} \ge 15\text{m}$), solvency satisfied. Unambiguously proves that `active_count` is 0 and daily limit is the sole reason for failure.
  * **Exact retry result at $T_1$**:
    - Customer retries with 3,000.00 EGP (the exact capacity restored by rejecting W2).
    - Calculation: $7,000.00 + 3,000.00 = 10,000.00 \le 10,000.00$ EGP.
    - **Retry Result**: Retry succeeds immediately (HTTP 201 Created), creating Withdrawal 3 (`REQUESTED`, 3,000.00 EGP).
  * **Justification for shared test**: Subcases 10A and 10B together establish the complete daily-limit invariant: Subcase 10A proves static exclusion of `REJECTED` and isolates the daily limit under `active_count == 0`; Subcase 10B proves dynamic capacity restoration across a real state transition without active-withdrawal eligibility confounding the result or manipulating timestamps.

### Test 11: `test_daily_limit_restoration_on_cancellation`
* **Objective**: Unambiguously prove that customer cancellation (`CANCELLED`) restores daily-limit capacity without active-withdrawal eligibility confounding the failure.
* **Exact initial setup (at deterministic test clock $T_0$)**:
  - Withdrawal 1: `PAID` 7,000.00 EGP (`created_at` = $T_0 - 2\text{h}$, `terminal_at` = $T_0 - 90\text{m} > 15\text{m}$).
  - Withdrawal 2: `REQUESTED` 3,000.00 EGP (`created_at` = $T_0 - 45\text{m}$).
  - Rolling 24h total: $7,000.00 + 3,000.00 = 10,000.00$ EGP. `active_count = 1`.
* **Real lifecycle transition at $T_0$**:
  - Customer executes real `cancel_withdrawal(customer_id, withdrawal_2.id)`.
  - Service writes: `status = 'CANCELLED'`, `terminal_at = T0` (written by the service's actual current clock).
  - No direct database mutation of `terminal_at` permitted.
* **Advance deterministic test clock to $T_1$**:
  - Test advances deterministic clock: $T_1 = T_0 + \text{timedelta(minutes=20)}$.
  - **Post-transition state evaluated at $T_1$**:
    - States: W1 (`PAID`, 7,000.00 EGP), W2 (`CANCELLED`, 3,000.00 EGP).
    - `active_count == 0`.
    - Cooldown: $T_1 - T_0 = 20\text{m} \ge 15\text{m}$ (cooldown satisfied).
    - `rolling_24h_used == 7,000.00 EGP`.
* **First attempt after cancellation at $T_1$**: Customer submits request for 4,000.00 EGP $\to$ fails with `DailyLimitExceededError` (HTTP 422, $7k + 4k = 11k > 10k$). Proves daily limit is active while `active_count == 0` and cooldown is satisfied.
* **Exact retry result at $T_1$**: Customer retries with 3,000.00 EGP ($7k + 3k = 10k \le 10k$) $\to$ succeeds immediately (HTTP 201 Created).

### Test 12: `test_daily_limit_restoration_on_failure`
* **Objective**: Unambiguously prove that confirmed permanent external failure (`FAILED`) restores daily-limit capacity without active-withdrawal eligibility confounding the failure.
* **Exact initial setup (at deterministic test clock $T_0$)**:
  - Withdrawal 1: `PAID` 7,000.00 EGP (`created_at` = $T_0 - 2\text{h}$, `terminal_at` = $T_0 - 90\text{m} > 15\text{m}$).
  - Withdrawal 2: `PROCESSING` 3,000.00 EGP (`created_at` = $T_0 - 45\text{m}$, valid active claim).
  - Rolling 24h total: $7,000.00 + 3,000.00 = 10,000.00$ EGP. `active_count = 1`.
* **Real lifecycle transition at $T_0$**:
  - Administrator confirms permanent external failure via real `fail_withdrawal(withdrawal_2.id, admin_id=1, reason="Destination account closed")`.
  - Service writes: `status = 'FAILED'`, `terminal_at = T0` (written by the service's actual current clock).
  - No direct database mutation of `terminal_at` permitted.
* **Advance deterministic test clock to $T_1$**:
  - Test advances deterministic clock: $T_1 = T_0 + \text{timedelta(minutes=20)}$.
  - **Post-transition state evaluated at $T_1$**:
    - States: W1 (`PAID`, 7,000.00 EGP), W2 (`FAILED`, 3,000.00 EGP).
    - `active_count == 0`.
    - Cooldown: $T_1 - T_0 = 20\text{m} \ge 15\text{m}$ (cooldown satisfied).
    - `rolling_24h_used == 7,000.00 EGP`.
* **First attempt after failure at $T_1$**: Customer submits request for 4,000.00 EGP $\to$ fails with `DailyLimitExceededError` (HTTP 422, $7k + 4k = 11k > 10k$). Proves daily limit is active while `active_count == 0` and cooldown is satisfied.
* **Exact retry result at $T_1$**: Customer retries with 3,000.00 EGP ($7k + 3k = 10k \le 10k$) $\to$ succeeds immediately (HTTP 201 Created).

### Test 13: `test_settlement_and_request_wallet_failure`
* **Subcase A — Scenario 10 (`settle_withdrawal → settle_locked()` failure)**:
  * **Setup**: Withdrawal in `PROCESSING`, valid claim.
  * **Injection**: Raise DB exception inside `WalletService.settle_locked()`.
  * **Assertions**: Caller transaction rolls back. Status remains `PROCESSING`. Funds stay locked. Zero `WITHDRAWAL_PAID` ledger row committed. Audit rolled back. No committed notification.
* **Subcase B — Scenario 2 (`request_withdrawal → lock_funds()` failure)**:
  * **Setup**: Customer with sufficient balance, no active withdrawals.
  * **Injection**: Raise DB exception inside `WalletService.lock_funds()` during `request_withdrawal()`.
  * **Assertions**: Caller transaction rolls back. Zero withdrawal row persisted. Zero `WITHDRAWAL_LOCK` ledger row committed. Wallet `balance` unchanged. Wallet `locked_balance` unchanged. No committed notification. No committed audit.
  * **Justification for shared test**: Both subcases exercise the invariant that a `WalletService` exception causes complete outer transaction rollback with zero committed financial state. The injection mechanism is identical (DB exception into `WalletService`); only the lifecycle path and setup state differ. Subcases run as independent parametrized cases with independent DB state teardown.

### Test 14: `test_failure_and_cancel_unlock_failure`
* **Subcase A — Scenario 11 (`fail_withdrawal → unlock_funds()` failure)**:
  * **Setup**: Withdrawal in `PROCESSING`, valid claim.
  * **Injection**: Raise DB exception inside `WalletService.unlock_funds()` during `fail_withdrawal()`.
  * **Assertions**: Caller transaction rolls back. Status remains `PROCESSING`. Funds stay locked. No `FAILED` status committed. No `WITHDRAWAL_UNLOCK` ledger row committed.
* **Subcase B — Scenario 5 (`cancel_withdrawal → unlock_funds()` failure)**:
  * **Setup**: Withdrawal in `REQUESTED` status (pre-dispatch, customer-owned cancellation path).
  * **Injection**: Raise DB exception inside `WalletService.unlock_funds()` during `cancel_withdrawal()`.
  * **Assertions**: Caller transaction rolls back. Status remains `REQUESTED`. Wallet remains fully locked. No `WITHDRAWAL_UNLOCK` ledger row committed. `terminal_at` remains `NULL`. No cancellation notification committed.
  * **Justification for shared test**: Both subcases exercise the same invariant — `unlock_funds()` exception causes complete outer transaction rollback. The injection point is identical; the lifecycle state differs (`PROCESSING` vs `REQUESTED`). Subcases run as independent parametrized cases with independent DB state teardown.

### Test 15: `test_outbox_failure_propagation`
* **Injected Failure Path**: Injected DB exception failure-path test: simulate an operational DB exception (e.g. `OperationalError` / connection break exception) during outbox notification insert inside `request_withdrawal()`.
* **Assertions**: Entire transaction aborts. Zero financial mutation committed. Zero withdrawal row persisted.
* **Classification Honesty**: Exercises exception propagation inside the transactional boundary. Does NOT claim to simulate physical OS process termination or abrupt server power loss.

### Test 16: `test_audit_failure_propagation`
* **Injected Failure Path**: Injected DB exception failure-path test: force a DB exception inside `log_admin_audit(commit=False)` to verify caller transaction abort behavior.
* **Assertions**: Entire transaction aborts. Zero state transition committed.
* **Classification Honesty**: Verifies atomic rollback on audit failure via injected exception; does NOT simulate abrupt process death.

### Test 17: `test_destination_reveal_authorization`
* **Scenario**: Admin A claims withdrawal; Admin B requests reveal $\to$ 409 Conflict. Admin A requests reveal $\to$ 200 OK.
* **Assertions**: Plaintext account returned to Admin A only; audit record persisted atomically.

### Test 18: `test_emergency_reveal_destination_authorization`
* **Scenario**: Unclaimed request. Standard Admin attempts emergency reveal $\to$ 403 Forbidden. Superadmin supplies reason $\to$ 200 OK.
* **Assertions**: Plaintext account returned to Superadmin; `WITHDRAWAL_DESTINATION_EMERGENCY_REVEALED` audit record persisted.

### Test 19: `test_stale_optimistic_token`
* **Deterministic Scenario & Explicit Verification Steps**:
  1. Session A reads `WithdrawalRequest(id=W)` in `REQUESTED` status and captures concurrency token `updated_at = T1`.
  2. Session B acquires Rank 4 lock on `W`, performs deterministic state transition (`approve_withdrawal` $\to$ `APPROVED`), flushes, and commits.
  3. Session B commit completes. PostgreSQL 16 confirms $T_2 > T_1$:
     ```python
     assert T2 > T1  # Explicit verification that T1 != T2 and updated_at advanced
     ```
  4. Session A submits an update request passing `expected_updated_at = T1`.
  5. Session A acquires Rank 4 lock on `W`.
  6. Session A re-reads authoritative `updated_at = T2`.
  7. Session A detects `T1 != T2` and receives `HTTP 409 Conflict` (`X-Error-Code: STALE_UPDATED_AT`).
  8. No state corruption occurs. Withdrawal remains `APPROVED` with `updated_at == T2`.
* **Assertions**:
  - Deterministic approval advanced token: `T2 > T1` (`T1 != T2`).
  - Stale request with `expected_updated_at = T1` rejected after authoritative re-read under lock.
  - Zero state corruption or phantom overwrite.

### Test 20: `test_duplicate_external_payout_reference`
* **Scenario**: Withdrawal 1 has `external_payout_reference = 'REF-12345'` (`PAID`). Withdrawal 2 attempts settlement with `'REF-12345'` after Withdrawal 1 is already settled.
* **Assertions**: Partial unique index `uq_withdrawal_external_payout_ref` raises `IntegrityError`. Savepoint rolls back. Service raises `ExternalPayoutReferenceConflictError`. Outer router transaction rolls back. Withdrawal 2 remains `PROCESSING` with funds locked. Withdrawal 1 remains `PAID`.

### Test 21: `test_reconciliation_detects_terminal_claim_leak`
* **Scenario**: Intentionally inject non-null `processing_claimed_by_admin_id` on a `PAID` row.
* **Assertions**: `ReconciliationService.reconcile_cross_domain()` fails with `is_valid = False` and reports claim leak.

### Test 22: `test_emergency_reveal_audit_failure`
* **Scenario**: Force DB exception during `log_admin_audit()` in emergency reveal endpoint.
* **Assertions**: Full rollback $\to$ HTTP 500 error raised $\to$ zero plaintext returned $\to$ zero audit logged.

### Test 23: `test_reconciliation_detects_extra_unexpected_transaction`
* **Scenario**: Intentionally inject an unexpected `WITHDRAWAL_UNLOCK` on a `PAID` row.
* **Assertions**: `ReconciliationService.reconcile_cross_domain()` detects invalid transaction set $\to$ reports `is_valid = False`.

### Test 24: `test_high_value_alert_outbox_semantics`
* **Scenario**: Submit withdrawal for EGP 3,000.00 $\to$ verify alert outbox row created. Submit EGP 2,999.99 $\to$ verify zero alert row created.
* **Assertions**: Exactly 1 alert row for $\ge$ EGP 3,000.00 addressed to administrative topic; zero alert row for $<$ EGP 3,000.00.

### Test 25: `test_concurrent_settlement_identical_external_reference_race`
* **Requirements**:
  - PostgreSQL 16 only
  - Independent SQLAlchemy Sessions per worker thread
  - Independent worker threads (`threading.Thread`)
  - Deterministic `threading.Event` synchronization barriers
  - Zero `time.sleep()` calls
  - Explicit lock interleaving
* **Constraint Compliance Note**:
  `chk_withdrawal_external_reference_state` requires that `external_payout_reference IS NOT NULL`
  only when `status = 'PAID'`. Therefore `external_payout_reference` MUST NOT be populated while
  the withdrawal is still `PROCESSING`. Both workers must set `status = 'PAID'` and
  `external_payout_reference = 'REF-X'` together, inside `sp_settlement`, immediately before
  `db.flush()`. The unique-index race fires at flush time with both fields already consistent.
* **Named Synchronization Barriers**:
  ```text
  event_a_flushed          — Worker A has completed db.flush() inside sp_settlement;
                             PostgreSQL index lock on 'REF-X' is now held by Worker A's
                             uncommitted transaction.
  event_b_flush_attempted  — Worker B signals immediately BEFORE its db.flush() inside
                             sp_settlement; guarantees Worker A does not commit before
                             Worker B is genuinely blocked in the PostgreSQL kernel.
  event_a_committed        — Worker A's router db.commit() has completed.
  ```
* **Deterministic Interleaving**:
  ```text
  Setup:
    Withdrawal A: status = 'PROCESSING', valid claimant (Admin A), claim_generation = 1
    Withdrawal B: status = 'PROCESSING', valid claimant (Admin B), claim_generation = 1
    Shared reference: REF-X

  [Worker A]
    1. Acquire Rank 4 lock on Withdrawal A (FOR UPDATE).
    2. Validate claim: Admin A, caller_generation == 1 == withdrawal_a.claim_generation.
    3. sp_settlement_a = db.begin_nested()
    4. [inside sp_settlement_a]
       a. Acquire Rank 9 lock on Wallet A (FOR UPDATE).
       b. WalletService.settle_locked(
              wallet_a.id, withdrawal_a.amount,
              type='WITHDRAWAL_PAID',
              reference_type='withdrawal',
              reference_id=str(withdrawal_a.id)
          )
       c. Withdrawal A.status                         = 'PAID'
          Withdrawal A.external_payout_reference      = 'REF-X'   ← set with status atomically
          Withdrawal A.paid_at                        = now
          Withdrawal A.terminal_at                    = now
          Withdrawal A.processed_by_admin_id          = admin_a
          Withdrawal A.processing_claimed_by_admin_id = NULL
          Withdrawal A.processing_claimed_at          = NULL
          Withdrawal A.claim_expires_at               = NULL
          [chk_withdrawal_external_reference_state satisfied:
           status = 'PAID' AND external_payout_reference IS NOT NULL]
       d. db.flush()   ← PostgreSQL acquires unique-index lock on 'REF-X'.
    5. signal event_a_flushed
    6. wait  event_b_flush_attempted   ← Ensures Worker B is at its flush boundary
                                          before Worker A commits.
    7. log_admin_audit(action='WITHDRAWAL_SETTLED_PAID', commit=False)
    8. [sp_notification_a = db.begin_nested(); enqueue WITHDRAWAL_PAID notification; flush]
    9. db.flush()
   10. Router: db.commit()
   11. signal event_a_committed

  [Worker B]
    1. wait  event_a_flushed           ← Ensures Worker A holds the 'REF-X' index lock.
    2. Acquire Rank 4 lock on Withdrawal B (FOR UPDATE).  ← Different row; no blocking.
    3. Validate claim: Admin B, caller_generation == 1 == withdrawal_b.claim_generation.
    4. sp_settlement_b = db.begin_nested()
    5. [inside sp_settlement_b]
       a. Acquire Rank 9 lock on Wallet B (FOR UPDATE).
       b. WalletService.settle_locked(
              wallet_b.id, withdrawal_b.amount,
              type='WITHDRAWAL_PAID',
              reference_type='withdrawal',
              reference_id=str(withdrawal_b.id)
          )
       c. Withdrawal B.status                         = 'PAID'
          Withdrawal B.external_payout_reference      = 'REF-X'   ← set with status atomically
          Withdrawal B.paid_at                        = now
          Withdrawal B.terminal_at                    = now
          Withdrawal B.processed_by_admin_id          = admin_b
          claim fields                                = NULL
          [chk_withdrawal_external_reference_state satisfied at this point:
           status = 'PAID' AND external_payout_reference IS NOT NULL]
       d. signal event_b_flush_attempted  ← Signals immediately BEFORE db.flush().
       e. db.flush()                      ← Worker B BLOCKS in the PostgreSQL kernel:
                                             'REF-X' unique-index lock is held by Worker A's
                                             uncommitted transaction. No sleep required.
          (Worker A commits at steps 10-11 above. Worker B's flush unblocks.)
       f. PostgreSQL evaluates committed unique index: 'REF-X' already exists.
          IntegrityError raised for uq_withdrawal_external_payout_ref.
    6. sp_settlement_b.rollback()   ← Nested savepoint rolled back:
                                       - wallet_b settlement rolled back
                                       - Withdrawal B PAID status rolled back
                                       - external_payout_reference assignment rolled back
                                       - no WITHDRAWAL_PAID ledger row survives for B
    7. Service raises ExternalPayoutReferenceConflictError (HTTP 409 Conflict).
    8. Outer router catches error.
    9. Router: db.rollback()   ← Worker B's outer transaction fully rolled back.
  ```
* **Assertions**:
  1. Exactly one withdrawal (Withdrawal A) becomes `PAID`.
  2. Exactly one `WITHDRAWAL_PAID` ledger transaction exists.
  3. Exactly one external reference (`REF-X`) exists in `withdrawal_requests`.
  4. The losing withdrawal (Withdrawal B) remains `PROCESSING`.
  5. Withdrawal B's wallet remains fully locked (no balance change).
  6. No duplicate `WITHDRAWAL_PAID` ledger transaction is written.
  7. No duplicate notification outbox row is created.
  8. Bidirectional reconciliation passes cleanly (`is_valid == True`).
  9. The only absorbed `IntegrityError` is the expected `uq_withdrawal_external_payout_ref` violation; no unrelated `IntegrityError` is absorbed.
  10. Worker B's nested savepoint `sp_settlement_b` is rolled back.
  11. Worker B's outer transaction is rolled back (no partial state committed).
  12. No partial `PAID` state survives for Withdrawal B.
  13. `chk_withdrawal_external_reference_state` remains satisfied throughout all persisted state — no row has `external_payout_reference IS NOT NULL` while `status != 'PAID'`.

---

### Test 26: `test_notification_idempotency_collision`
* **Lifecycle Path**: `request_withdrawal()` notification outbox insert path.
* **Scenario 4 Coverage**: Notification unique-constraint collision (`uq_notification_idempotency_key`); the existing notification remains authoritative, the nested savepoint rolls back, and the outer transaction remains committable.
* **Deterministic Fixture & Setup Mechanism (Zero Sequence Guessing)**:
  - Rather than predicting or guessing an uncontrolled PostgreSQL sequence value (`{next_id}`), the test uses a deterministic transactional interceptor fixture:
    1. Customer is initialized with sufficient balance (e.g. 1,000.00 EGP) and zero active withdrawals.
    2. The test attaches an interceptor hook to `WalletService.lock_funds()` (or an `after_flush` listener on `WithdrawalRequest`).
    3. In `request_withdrawal()`, Step 9 inserts the new `WithdrawalRequest` and flushes (`db.flush()`). At this exact moment, PostgreSQL allocates and assigns the authoritative, immutable primary key `withdrawal.id`.
    4. Immediately following Step 9 (inside the hook or during `lock_funds` at Step 10, which receives `reference_id=str(withdrawal.id)`), the fixture dynamically reads `withdrawal.id` and computes the exact production notification idempotency key:
       ```python
       expected_key = f"withdrawal:{withdrawal.id}:WITHDRAWAL_REQUESTED"
       ```
    5. The fixture pre-inserts an authoritative `NotificationDelivery` row with `idempotency_key = expected_key`, `status = 'PENDING'`, and flushes it to the PostgreSQL session.
    6. **Why this mechanism is 100% deterministic**:
       - It does NOT guess, predict, or calculate sequence values in advance.
       - It captures the actual database-assigned `withdrawal.id` allocated by the PostgreSQL identity/sequence engine during the active transaction.
       - The pre-inserted key is identical byte-for-byte to the key computed by the production outbox helper in Step 11 (`f"withdrawal:{withdrawal.id}:WITHDRAWAL_REQUESTED"`).
* **Execution**:
  - `request_withdrawal()` proceeds to Step 11 (`enqueue_withdrawal_requested_notification`).
  - Inside its nested savepoint (`sp_notification = db.begin_nested()`), the service attempts to persist a `NotificationDelivery` row using `f"withdrawal:{withdrawal.id}:WITHDRAWAL_REQUESTED"`.
  - The real PostgreSQL database engine evaluates `uq_notification_idempotency_key` and detects the duplicate key.
  - PostgreSQL raises a real `IntegrityError` referencing `uq_notification_idempotency_key`.
* **Proven Control Flow**:
  ```text
  notification UNIQUE violation on uq_notification_idempotency_key
          ↓
  notification savepoint rollback (sp_notification.rollback())
          ↓
  existing notification remains authoritative (pre-inserted row preserved)
          ↓
  WithdrawalService continues without re-raising
          ↓
  outer transaction remains committable
          ↓
  REQUESTED withdrawal commits
          ↓
  WITHDRAWAL_LOCK commits
          ↓
  no duplicate notification row persisted
  ```
* **Assertions**:
  1. Real `NotificationDelivery` persistence path is exercised against live PostgreSQL 16.
  2. The collision occurs strictly on the actual expected `uq_notification_idempotency_key` unique constraint.
  3. Exactly 1 `NotificationDelivery` row exists with key `withdrawal:{withdrawal.id}:WITHDRAWAL_REQUESTED`.
  4. The pre-inserted notification row remains intact and authoritative.
  5. Withdrawal row commits with `status = 'REQUESTED'`.
  6. `wallet.locked_balance` is increased by the withdrawal amount.
  7. Exactly 1 `WITHDRAWAL_LOCK` ledger row is committed.
  8. Outer router transaction commits cleanly without error propagation.
  9. Only the expected notification idempotency `IntegrityError` is absorbed; any unexpected `IntegrityError` on any other table or constraint propagates immediately.

---

## 21. Failure Injection Matrix (14 Scenarios) — Test Coverage Accounting

> [!IMPORTANT]
> **Test Coverage Accounting**: The 14 failure injection scenarios below are **scenario specifications** with path-specific coverage classifications. The total automated test count is **26**. Coverage must correspond to the same lifecycle operation, transaction boundary, mutation sequence, savepoint boundary, financial state, and expected rollback behavior. A scenario is only classified as "Directly Automated" if the corresponding test exercises the exact same code path.

### 21.0 Coverage Classification Key

| Classification | Meaning |
| :--- | :--- |
| **Directly Automated** | A dedicated test or named subcase exercises the exact lifecycle path, injection point, and assertions |
| **Automated as Distinct Subcase** | A named subcase within an expanded test; injection mechanism is identical but lifecycle path differs; subcase has independent DB state and independent assertions |
| **Operational / Integration Failure Semantics** | Cannot be reproduced as a code-injected DB fault; behavior is specified by transactional rollback semantics; no automated test |
| **Operational / Manual** | Requires no DB call whatsoever; cannot be injected as a code fault; documented as operational expectation only |

| # | Scenario | Required Failure Point | Covered By | Classification | Exact Assertion |
| :---: | :--- | :--- | :--- | :--- | :--- |
| **1** | Request: Insufficient funds | `request_withdrawal` solvency check | Test 1 (`test_concurrent_withdrawal_creation`, losing-side result) | Directly Automated | No withdrawal row; wallet balance and locked_balance unchanged |
| **2** | Request: Lock funds failure | `request_withdrawal → WalletService.lock_funds()` | Test 13 Subcase B | Automated as Distinct Subcase | Zero withdrawal row; zero `WITHDRAWAL_LOCK`; wallet unchanged; no committed notification; no committed audit |
| **3** | Request: Outbox connection crash | `request_withdrawal` outbox insert | Test 15 (`test_outbox_failure_propagation`) | Directly Automated | Entire transaction aborts; zero withdrawal row; zero financial mutation |
| **4** | Notification idempotency collision | `request_withdrawal` notification savepoint | Test 26 (`test_notification_idempotency_collision`) | Directly Automated | Existing notification preserved; outer tx committed; financial mutation valid; no duplicate notification |
| **5** | Cancel: Unlock funds failure | `cancel_withdrawal → WalletService.unlock_funds()` | Test 14 Subcase B | Automated as Distinct Subcase | Status remains `REQUESTED`; wallet locked; no `WITHDRAWAL_UNLOCK`; `terminal_at` = NULL; no cancellation notification |
| **6** | Dispatch: Transaction termination before commit | Router commit never reached (process/connection termination) | — | Operational / Integration Failure Semantics | No router commit → SQLAlchemy session termination → uncommitted transaction discarded → `APPROVED` state persists → `PROCESSING` claim does NOT persist |
| **7** | External Payout: Timeout | Bank connection drops during manual transfer | — | Operational / Manual | Status remains `PROCESSING`; funds stay locked |
| **8** | External Payout: Admin disconnects | Admin closes browser after manual transfer | — | Operational / Manual | Status remains `PROCESSING`; claim preserved |
| **9** | Settle: Duplicate external ref | `settle_withdrawal → uq_withdrawal_external_payout_ref` race | Test 20 (`test_duplicate_external_payout_reference`) + Test 25 (`test_concurrent_settlement_identical_external_reference_race`) | Directly Automated | `sp_settlement` rollback undoes wallet settlement + PAID mutation; losing withdrawal remains `PROCESSING`; funds locked; zero `WITHDRAWAL_PAID` |
| **10** | Settle: settle_locked crash | `settle_withdrawal → WalletService.settle_locked()` | Test 13 Subcase A | Directly Automated | Status remains `PROCESSING`; funds locked; zero `WITHDRAWAL_PAID` committed |
| **11** | Fail: unlock_funds crash | `fail_withdrawal → WalletService.unlock_funds()` | Test 14 Subcase A | Directly Automated | Status remains `PROCESSING`; funds locked; no `FAILED` committed |
| **12** | Reveal: Unauthorized operator | `reveal_destination` ownership guard | Test 17 (`test_destination_reveal_authorization`) | Directly Automated | 409 Conflict; no plaintext returned; no audit row written |
| **13** | Emergency Reveal: Audit failure | `emergency_reveal_destination → log_admin_audit()` | Test 22 (`test_emergency_reveal_audit_failure`) | Directly Automated | Transaction rollback; no plaintext returned; zero audit row |
| **14** | Uncertain external status | Banking network timeout during manual transfer | — | Operational / Manual | Status remains `PROCESSING`; zero unlock; zero `PAID` |

### 21.1 Scenario-to-Test Mapping

| Failure Scenario | Covered By | Classification |
| :--- | :--- | :--- |
| 1 — Insufficient funds | Test 1 | Directly Automated |
| 2 — `request_withdrawal → lock_funds()` | Test 13 Subcase B | Automated as Distinct Subcase |
| 3 — Request outbox crash | Test 15 | Directly Automated |
| 4 — Notification idempotency collision | Test 26 | Directly Automated |
| 5 — `cancel_withdrawal → unlock_funds()` | Test 14 Subcase B | Automated as Distinct Subcase |
| 6 — Dispatch transaction termination | **Operational / Integration Failure Semantics** — mock exception ≠ process death | Not Automated |
| 7 — External payout timeout | **Operational / Manual** — no DB call | Not Automated |
| 8 — Admin disconnects after transfer | **Operational / Manual** — no DB call | Not Automated |
| 9 — Settle: duplicate external ref | Test 20 + Test 25 | Directly Automated |
| 10 — `settle_withdrawal → settle_locked()` | Test 13 Subcase A | Directly Automated |
| 11 — `fail_withdrawal → unlock_funds()` | Test 14 Subcase A | Directly Automated |
| 12 — Reveal: unauthorized operator | Test 17 | Directly Automated |
| 13 — Emergency reveal: audit failure | Test 22 | Directly Automated |
| 14 — Uncertain external status | **Operational / Manual** — no DB call | Not Automated |

**Summary**: 10 directly automated scenarios + 2 automated as distinct subcases = **12 automated**. 1 Operational/Integration Failure Semantics (not automated). 3 Operational/Manual (not automated). Total automated test count: **26**.


---


## 22. Migration Verification Protocol

Execute full lifecycle roundtrip:
```bash
alembic upgrade head    # 0036 -> 0037
alembic downgrade -1    # 0037 -> 0036
alembic upgrade head    # 0036 -> 0037
```
**Verification Checklist on PostgreSQL 16**:
1. All 12 CHECK constraints registered in `information_schema.check_constraints` (`chk_withdrawal_amount_positive`, `chk_withdrawal_currency_egp`, `chk_withdrawal_status_valid`, `chk_withdrawal_destination_type`, `chk_withdrawal_external_reference_state`, `chk_withdrawal_failed_reason_mandatory`, `chk_withdrawal_terminal_at_consistency`, `chk_withdrawal_paid_at_consistency`, `chk_withdrawal_approved_at_consistency`, `chk_withdrawal_dispatched_at_consistency`, `chk_withdrawal_claim_state_consistency`, `chk_withdrawal_processed_admin_consistency`).
2. Foreign key constraints to `users`, `user_wallets`, and `admin_users` verified.
3. Partial unique index `uq_withdrawal_external_payout_ref` active only where reference is not null.
4. Immutability trigger `trg_prevent_withdrawal_destination_update` fires and blocks destination modification.
5. Downgrade drops table, trigger, function, and indexes cleanly.

---

## 23. Full Regression Verification Protocol

1. Run Phase 7B concurrency test suite:
   ```bash
   pytest tests/test_phase7b_withdrawal_postgres_concurrency.py -v
   ```
2. Run complete repository regression suite:
   ```bash
   pytest tests/test_wallet_core.py tests/test_wallet_postgres_concurrency.py \
          tests/test_ticket_core.py tests/test_ticket_postgres_concurrency.py \
          tests/test_luck_core.py tests/test_luck_postgres_concurrency.py \
          tests/test_luck_api.py tests/test_luck_api_postgres_concurrency.py \
          tests/test_luck_admin_api.py tests/test_luck_admin_postgres_concurrency.py \
          tests/test_luck_notifications.py tests/test_phase6_ticket_earning_core.py \
          tests/test_phase6_postgres_concurrency.py tests/test_phase7a_wallet_checkout.py \
          tests/test_phase7a_refund_integration.py tests/test_phase7a_history_api.py \
          tests/test_phase7a_admin_observability.py tests/test_phase7a_reconciliation.py \
          tests/test_phase7a_postgres_concurrency.py -q
   ```
   Report the actual observed passed test count. Zero regressions permitted.
3. TypeScript build verification:
   ```bash
   cd admin-dashboard && npm run build
   ```

---

## 24. Performance & Query Strategy Verification

Performance is verified empirically after implementation.

1. **Daily Rolling-Limit Query**:
   - Inspect the actual indexes available after migration 0037.
   - Use `EXPLAIN` / `EXPLAIN ANALYZE` on PostgreSQL 16 with representative data.
   - Determine whether the existing `customer_id` and `created_at` indexes are sufficient.
   - Add a composite index only if measured workload demonstrates that it is necessary.

2. **Reconciliation Scan**:
   - Inspect actual execution plans via `EXPLAIN` / `EXPLAIN ANALYZE` on PostgreSQL 16.
   - Verify reference lookup indexes (`ix_wallet_tx_ref_lookup` created in Migration 0036).
   - Measure actual behavior on representative PostgreSQL data.
   - Optimize only based on evidence.
   - Do not require "zero sequential scans" as an absolute rule.

No fixed latency threshold (such as $< 5\text{ms}$) and no absolute prohibition on sequential scans is an architectural invariant. These are empirical verification outcomes to be measured post-implementation, not guaranteed requirements.

---

## 25. File Scope Definition

### 25.1 Files to Create
* `migrations/versions/0037_withdrawal_requests.py` (Alembic DDL migration)
* `app/services/withdrawal_service.py` (Withdrawal domain engine)
* `app/services/withdrawal_notifications.py` (Outbox notification helpers)
* `app/admin/withdrawals.py` (Admin REST endpoints)
* `admin-dashboard/src/lib/api/withdrawals.ts` (Next.js dashboard API client)
* `admin-dashboard/src/app/(dashboard)/withdrawals/page.tsx` (Governance list page)
* `admin-dashboard/src/app/(dashboard)/withdrawals/[id]/page.tsx` (Governance detail page)
* `tests/test_phase7b_withdrawal_postgres_concurrency.py` (26 deterministic PostgreSQL 16 tests)

### 25.2 Files to Modify
* `app/models.py` (Add `WithdrawalRequest` model)
* `app/customer_api.py` (Add customer withdrawal routes)
* `app/services/reconciliation.py` (Add cross-domain withdrawal reconciliation checks)
* `app/main.py` (Register `admin_withdrawals_router`)
* `admin-dashboard/src/components/layout/AdminSidebar.tsx` (Add navigation link)

---

## 26. Forbidden Scope

* DO NOT integrate third-party payout gateways (Fawry, Paymob, Vodafone Cash B2B).
* DO NOT alter `WalletService` financial primitives.
* DO NOT alter `TicketService` or `LuckEventService`.
* DO NOT manually update wallet balance columns bypassing `WalletService`.
* DO NOT introduce alternative financial logic or multi-currency conversions.
* DO NOT create active force-takeover endpoints.

---

## 27. Observability & Operational Metrics

1. **Structured Log Events**:
   `WITHDRAWAL_REQUESTED`, `WITHDRAWAL_APPROVED`, `WITHDRAWAL_REJECTED`, `WITHDRAWAL_DISPATCH_CLAIMED`, `WITHDRAWAL_CLAIM_TAKEOVER`, `WITHDRAWAL_LEASE_EXTENDED`, `WITHDRAWAL_DESTINATION_REVEALED`, `WITHDRAWAL_DESTINATION_EMERGENCY_REVEALED`, `WITHDRAWAL_SETTLED_PAID`, `WITHDRAWAL_FAILED`.
2. **Operational Alarms**:
   * Stale claim alert (lease expired $> 30\text{m}$ in `PROCESSING`).
   * High-value alert ($\ge$ EGP 3,000.00).
   * Cross-domain reconciliation failure (halts automated operations).

---

## 28. Implementation Sequencing

1. **Phase 1**: Migration 0037 DDL & SQLAlchemy Model `WithdrawalRequest` (with input-only `beneficiary_name` canonicalization).
2. **Phase 2**: `WithdrawalService` domain engine & canonicalization utilities (mechanically verified zero `commit()` / zero `rollback()`).
3. **Phase 3**: Customer REST APIs in `customer_api.py` (caller-owned transaction commit boundary).
4. **Phase 4**: Admin REST APIs in `app/admin/withdrawals.py` & router registration in `main.py`.
5. **Phase 5**: Outbox notification helpers in `withdrawal_notifications.py` verified against repository `NotificationDelivery` & high-value alert integration.
6. **Phase 6**: Bidirectional cross-domain reconciliation in `reconciliation.py`.
7. **Phase 7**: Next.js Admin Dashboard governance pages & sidebar navigation.
8. **Phase 8**: 26 deterministic PostgreSQL 16 concurrency & failure injection tests (including Test 13 Subcases A/B, Test 14 Subcases A/B, Test 19 token advance, Test 25 concurrent external reference race, and Test 26 notification idempotency collision).
9. **Phase 9**: Migration roundtrip verification & full Phase 1–7A regression testing.
10. **Phase 10**: Documentation & Implementation Report.

---

## 29. Final Implementation-Readiness Checklist

> [!IMPORTANT]
> This checklist is divided into two explicit sections.
> **Section 29A** items are confirmed by plan-level review only — they represent architectural decisions recorded in this document. The `[x]` state indicates the design decision has been made and documented, not that implementation or runtime verification has occurred.
> **Section 29B** items are verification gates that MUST be executed and confirmed during or after implementation. No item in Section 29B may be treated as satisfied before the corresponding action has been performed and evidence recorded. The `[ ]` state is the authoritative pre-implementation state for all 29B items.

### 29A. Pre-Implementation Architecture Requirements (Confirmed by Plan Review)

- [x] **Transaction Ownership Contract**: API router owns single `commit()`; `WithdrawalService` MUST NOT invoke `commit()` or `rollback()` under any circumstances. Mechanical verification is a post-implementation gate (see Section 29B).
- [x] **Single Active Withdrawal Semantics**: At most one active withdrawal per customer (`active_count <= 1`); new request requires `active_count == 0`, where active states are `REQUESTED`, `APPROVED`, `PROCESSING`. First withdrawal is valid and becomes `REQUESTED`.
- [x] **Daily-Limit Restoration & Deterministic Test Clock Semantics**: Rolling 24-hour limit ($\le 10,000.00$ EGP) dynamically excludes `REJECTED`, `CANCELLED`, and `FAILED` states. Test 10 is split into two deterministic subcases (Subcase 10A isolates daily limit rejection and proves `REJECTED` exclusion under `active_count == 0`; Subcase 10B proves dynamic capacity restoration on real administrative rejection transition at $T_0$ followed by test-clock advance to $T_1 = T_0 + 20\text{m}$, cleanly satisfying cooldown without manual database timestamp manipulation).
- [x] **ORM / DDL Authority & Parity**: PostgreSQL migration / database constraints are authoritative for runtime integrity. All 12 declarative lifecycle CHECK constraints defined in Migration 0037 DDL are mirrored identically in SQLAlchemy `WithdrawalRequest.__table_args__`.
- [x] **Lifecycle Timestamp & Administrative Accountability Enforcement**: Explicitly partitioned between Layer A (Database CHECK constraints: `chk_withdrawal_paid_at_consistency`, `chk_withdrawal_approved_at_consistency`, `chk_withdrawal_dispatched_at_consistency`, `chk_withdrawal_claim_state_consistency`, `chk_withdrawal_processed_admin_consistency`, `chk_withdrawal_terminal_at_consistency`, etc.) and Layer B (Service + Reconciliation for chronological ordering). `processed_by_admin_id` records the terminal administrative outcome actor (`PAID`, `FAILED`, `REJECTED`), while `CANCELLED` is strictly `NULL`; decoupled from transient `processing_claimed_by_admin_id`.
- [x] **Optimistic Concurrency Token Design**: `updated_at` is the concurrency token; stale `expected_updated_at` rejected after authoritative re-read under Rank 4 lock. PostgreSQL 16 empirical verification of token advance ($T_2 > T_1$) is a post-implementation gate (see Section 29B).
- [x] **Beneficiary Name Representation**: `beneficiary_name` is an input-only field canonicalized into `destination_account` as `<IBAN> / <Beneficiary Name>`; no separate database column.
- [x] **Idempotency & External Reference Protocol**: Scoped by `(customer_id, client_idempotency_key)` with semantic equivalence check; settlement replay on `PAID` returns existing row without ledger mutations; external reference collision handled via nested savepoint rollback (`sp.rollback()`) and outer transaction rollback.
- [x] **Deterministic Notification Idempotency Collision**: Test 26 redesigned with an explicit post-flush fixture hook that dynamically captures the actual PostgreSQL-assigned `withdrawal.id` without sequence guessing.
- [x] **Concurrency & Lock Hierarchy Design**: Strict Rank 4 $\to$ Rank 9 ordering on existing records; Rank 9 $\to$ new row insert on creation. Deterministic test execution with `threading.Event` barriers and zero `time.sleep()` calls is a post-implementation gate (see Section 29B).
- [x] **Financial Integrity Design**: Solvency enforced under Rank 9 lock; bidirectional reconciliation detects all cardinality and orphan mismatches; `WalletService` is sole financial authority; `WithdrawalService` never directly alters wallet columns.
- [x] **Security & Reveal Protocol**: Canonical destination stored once; PostgreSQL trigger blocks destination updates; unmasking gated by claim ownership; emergency reveal audit-atomic (plaintext emitted in HTTP response ONLY after router commit succeeds); zero plaintext logging.
- [x] **Notification Infrastructure Design**: Duplicate collision on idempotency key preserves existing notification without duplicate insert and leaves outer transaction committable; unexpected `IntegrityError` re-raises immediately. Concrete repository symbol verification is a post-implementation gate (see Section 29B).
- [x] **Limits & Cooldown Formula**: Rolling 24h limit formula based on `created_at` in counted states (`REQUESTED`, `APPROVED`, `PROCESSING`, `PAID`) $\le$ EGP 10,000.00; 15m cooldown from `terminal_at`.
- [x] **Performance Verification Approach**: Empirically verified after implementation via `EXPLAIN` / `EXPLAIN ANALYZE` on PostgreSQL 16; no arbitrary latency or sequential scan absolute guarantees as architectural invariants.

### 29B. Post-Implementation Verification Gates (Not Yet Executed)

> [!IMPORTANT]
> None of the items below have been executed or verified. Each `[ ]` item MUST be verified during implementation and the checkbox updated to `[x]` only after evidence is recorded. Claiming any of these items as complete before execution is a verification integrity violation.

- [ ] **Mechanical Transaction Verification**: REQUIRED GATE — Search `app/services/withdrawal_service.py` for `commit(` and `rollback(`. Confirmed result: **0 matches** for `commit(`, **0 matches** for `rollback(`. Evidence recorded (grep output) before proceeding to the test phase.
- [ ] **`updated_at` Token Advance (Test 19)**: REQUIRED GATE — SQLAlchemy `onupdate` behavior empirically proven to advance `updated_at` on every relevant service mutation in PostgreSQL 16. Explicit assertion verified: $T_2 > T_1$ after deterministic approval in Test 19.
- [ ] **Daily-Limit Restoration & REJECTED Exclusion (Test 10)**: REQUIRED GATE — Execute `test_daily_limit_restoration_on_rejection` (Subcases 10A and 10B) on PostgreSQL 16 using the deterministic test clock fixture. Verified: Subcase 10A proves daily-limit rejection (422) and `REJECTED` exclusion while `active_count == 0`; Subcase 10B proves dynamic capacity restoration on real administrative rejection transition at $T_0$ followed by clock advance to $T_1 = T_0 + 20\text{m}$, isolating daily limit without manual database timestamp manipulation.
- [ ] **Cancellation & Failure Capacity Restoration (Tests 11 & 12)**: REQUIRED GATE — Execute `test_daily_limit_restoration_on_cancellation` (Test 11) and `test_daily_limit_restoration_on_failure` (Test 12) on PostgreSQL 16 using deterministic test-clock advance from $T_0$ to $T_1 = T_0 + 20\text{m}$, proving capacity restoration with zero manual timestamp alteration.
- [ ] **Concurrent External Reference Race (Test 25)**: REQUIRED GATE — Deterministic interleaving with `event_a_flushed`, `event_b_flush_attempted`, `event_a_committed` barriers executed on PostgreSQL 16. Verified: `status = 'PAID'` and `external_payout_reference` set together inside `sp_settlement` before flush (CHECK constraint compliant throughout); exactly 1 `PAID`, exactly 1 `WITHDRAWAL_PAID` ledger row, exactly 1 `REF-X` in the database; Worker B `sp_settlement_b` rollback also undoes wallet settlement; Worker B outer transaction rolled back; all 13 assertions in §20 Test 25 pass; bidirectional reconciliation passes.
- [ ] **Notification Idempotency Collision (Test 26)**: REQUIRED GATE — `test_notification_idempotency_collision` executed on PostgreSQL 16 using the post-flush dynamic fixture (zero sequence guessing). Verified: pre-inserted notification preserved; no duplicate; withdrawal committed as `REQUESTED`; `WITHDRAWAL_LOCK` ledger row committed; outer transaction committed; no `IntegrityError` propagated to caller; only expected notification idempotency constraint violation absorbed.
- [ ] **Full 26-Test Suite**: REQUIRED GATE — All 26 tests in `tests/test_phase7b_withdrawal_postgres_concurrency.py` pass on PostgreSQL 16 with `threading.Event` barriers, deterministic test-clock control, and zero `time.sleep()` calls. Actual observed test count recorded.
- [ ] **Migration Roundtrip**: REQUIRED GATE — `0036 → 0037 → 0036 → 0037` verified. All 12 CHECK constraints, all foreign key constraints, partial unique index `uq_withdrawal_external_payout_ref`, and immutability trigger `trg_prevent_withdrawal_destination_update` confirmed on PostgreSQL 16.
- [ ] **Full Regression Suite**: REQUIRED GATE — Phase 1–7A test suite passes with zero regressions after Phase 7B implementation. Actual observed passed test count recorded.
- [ ] **TypeScript Build**: REQUIRED GATE — `cd admin-dashboard && npm run build` exits cleanly with zero TypeScript errors.
- [ ] **Notification Infrastructure Symbols Verified**: REQUIRED GATE — `NotificationDelivery` column names, unique constraint names, idempotency key format, outbox helpers, and configuration settings (`settings.effective_support_group_chat_id()`, `settings.support_general_thread_id`) verified against repository before first use in `withdrawal_notifications.py`.

---

```text
PHASE 7B IMPLEMENTATION PLAN — REVISION 13
FINAL PRE-IMPLEMENTATION CLOSURE
DAILY-LIMIT CLOCK SEMANTICS CLOSED
NO POST-TRANSITION TIMESTAMP MANIPULATION
LIFECYCLE TESTS USE DETERMINISTIC TIME CONTROL
ORM / DDL AUTHORITY EXPLICIT
NOTIFICATION IDEMPOTENCY COLLISION DETERMINISTIC
EXTERNAL REFERENCE RACE DATABASE-CONSTRAINT COMPLIANT
FAILURE-INJECTION COVERAGE PATH-SPECIFIC
TEST COUNT INTERNALLY CONSISTENT
TRANSACTION + IDEMPOTENCY + CONCURRENCY + FINANCIAL + SECURITY SAFETY CLOSED
REPOSITORY CONTRACT VERIFICATION REQUIRED
VERIFICATION GATES SEPARATED FROM ARCHITECTURE REQUIREMENTS
READY FOR FINAL IMPLEMENTATION AUTHORIZATION REVIEW
NO PRODUCTION CODE MODIFIED
```
