# Provider Funding System — Implementation Status & Remaining Work

**Document type:** Engineering handoff / implementation audit
**Last verified:** 2026-09-20
**Branch:** main (working tree)
**Alembic HEAD:** `0046_payout_attempt_uniqueness`
**Test suite:** 2115 tests collected — 2107 pass, 2 pre-existing failures (unrelated to funding), 6 skipped

> [!IMPORTANT]
> `BINANCE_PAYOUT_ENABLED=False` in all environments.
> The system is NOT production-ready. Multiple hard blockers remain.
> See §14 Production Blockers and §18 Final Recommendation.

---

## Document Purpose

This document is the authoritative engineering record of the Provider Funding / Binance JIT system as it exists in the repository on the verified date above. It is intended to:

- Serve as an engineering handoff for any team member resuming this work
- Record what is implemented, tested, and verified
- Record exactly what is incomplete or blocked
- Define the correct next implementation phases

All claims are grounded in actual repository files. Where something could not be verified in code, it is explicitly marked **VERIFIED FROM REPOSITORY**, **DOCUMENTED BUT NOT VERIFIED IN CODE**, or **UNKNOWN / REQUIRES EXTERNAL VERIFICATION**.

---

## 1. Executive Summary

### What has been completed?

The full architecture for Provider Funding — a system that funds provider wallet balances just-in-time from the store owner's Binance Pay Funding Wallet — has been designed and implemented across Phases 1 through 5.1:

- **Phase 1:** Funding mode architecture (`FundingMode`, `OrderFundingStatus`, `ProviderFundingSettings`, `binance_uid` on providers, `funding_mode`/`funding_status` on orders)
- **Phase 2:** Financial reservation ledger (`financial_reservations`, `jit_funding_lock`, atomic serialized reservation creation)
- **Phase 3:** Effective capacity formula with fail-closed behavior
- **Phase 4:** Real Binance Pay API balance verification (`BinanceBalanceService`, cache/staleness, trusted/untrusted semantics, `binance_balance_snapshots` audit table)
- **Phase 5:** Binance JIT payout infrastructure (`BinancePayoutService`, write-ahead transaction, payout attempt model, reconciliation loop)
- **Phase 5.1:** Safety closure (fulfillment gate, PostgreSQL partial unique index, kill switch)

### What is currently working?

- All infrastructure is implemented and unit-tested against SQLite
- Payout state machine is fully implemented and tested
- Fulfillment gate centralized in `FulfillmentService.fulfill_order()` correctly blocks non-FUNDED BINANCE_JIT orders
- PostgreSQL uniqueness index enforced at DB level

### What has been tested?

- 356 tests covering Phases 1–5.1 pass (SQLite-backed, no real Binance calls)
- Full suite: 2115 tests collected — **2107 passed, 2 failed (pre-existing, unrelated to funding), 6 skipped**

### What is deliberately disabled?

```
BINANCE_PAYOUT_ENABLED=False  (app/config.py default)
```

No real Binance payout can be initiated. The reconciliation loop exits early when this is False.

### What remains before production?

1. **External verification:** Provider deposit flow must be confirmed with InsightX and ProdSeller (see §8)
2. **Possible Phase 5.2:** If providers require a deposit creation step, implementation is needed
3. **Binance account:** Payout permission must be granted; dedicated payout API credentials required
4. **Fee policy:** Must be confirmed with Binance merchant support before activation
5. **Controlled activation:** Staged production test with one real payout required
6. **Monitoring/alerting:** External log aggregation required (no built-in alerting)

### What is the current NO-GO reason?

Multiple hard blockers exist (see §14). The primary architectural one:

> **AG-1 (CRITICAL):** `Order.funding_status = FUNDED` is set directly from Binance payout SUCCESS via `_apply_outcome()`. If either InsightX or ProdSeller requires a deposit creation/confirmation step before the Binance transfer credits their wallet, the current implementation would allow fulfillment against an unconfirmed provider balance. This must be resolved with both providers before production activation.

---

## 2. Implementation Timeline

### Phase 0 — Pre-Funding Baseline (prior work)

- InsightX provider integration live-tested 2026-08-22 (Order 59, product ID 27)
- ProdSeller provider added (migration 0041)
- Provider registry and routing established
- Effective capacity service (`capacity.py`) implemented for InsightX PROVIDER_WALLET path

### Phase 1 — Funding Architecture

**Migration:** `0042_provider_funding_arch`
**Files:**
- `app/state_machine.py` — `FundingMode`, `OrderFundingStatus`, `BINANCE_JIT_SUPPORTED_SLUGS`
- `app/models.py` — `Provider.binance_uid`, `Order.funding_mode`, `Order.funding_status`, `ProviderFundingSettings`
- `app/services/provider_funding_settings_service.py`
- `app/services/funding/` — `base.py`, `binance_jit.py`, `provider_wallet.py`
- `app/admin/funding.py`

**Schema changes:**

| Table | Column | Type | Default |
|---|---|---|---|
| `supplier_providers` | `binance_uid` | VARCHAR(50) NULL | NULL |
| `orders` | `funding_mode` | VARCHAR(30) NOT NULL | `'PROVIDER_WALLET'` |
| `orders` | `funding_status` | VARCHAR(30) NULL | NULL |
| `provider_funding_settings` | (new table) | singleton id=1 | — |

**Tests:** `test_phase1_provider_funding.py` — **VERIFIED FROM REPOSITORY**

### Phase 2 — Financial Reservation Ledger

**Migration:** `0043_financial_reservations`
**Files:** `app/services/reservation_service.py`

**Schema changes:**

| Table | Purpose |
|---|---|
| `jit_funding_lock` | Singleton serialization row (id=1); `SELECT FOR UPDATE` serializes all reservation creation |
| `financial_reservations` | Per-order USDT reservation ledger |

**Tests:** `test_phase2_financial_reservations.py` — **VERIFIED FROM REPOSITORY**

### Phase 3 — Effective Capacity

**Files:**
- `app/services/funding/binance_jit.py` — `BinanceJitFunding.check_capacity()`
- `app/services/capacity.py` — PROVIDER_WALLET path

**Tests:** `test_phase3_effective_capacity.py`, `test_phase3_provider_routing.py` — **VERIFIED FROM REPOSITORY**

### Phase 4 — Binance Balance Verification

**Migration:** `0044_binance_balance_snapshots`
**Files:**
- `app/services/binance_balance.py`
- `app/integrations/binance/client.py`
- `app/integrations/binance/exceptions.py`

**Tests:** `test_phase4_binance_balance.py` — **VERIFIED FROM REPOSITORY**

### Phase 5 — Binance Payout

**Migration:** `0045_binance_payout_attempts`
**Files:**
- `app/services/binance_payout.py`
- `app/services/payout_reconciliation.py`
- `app/admin/funding.py` — `admin_resolve()` endpoint

**Tests:** `test_phase5_jit_payout.py` — **VERIFIED FROM REPOSITORY**

### Phase 5.1 — Safety Closure

**Migration:** `0046_payout_attempt_uniqueness`
**Files:** `app/services/fulfillment.py` — fulfillment gate (lines 248–259)

**Tests:** `test_phase5_1_safety_closure.py` — **VERIFIED FROM REPOSITORY**

---

## 3. Funding Modes

### FundingMode (`app/state_machine.py:130`)

```python
class FundingMode(StrEnum):
    PROVIDER_WALLET = 'PROVIDER_WALLET'   # Existing behavior — provider bot pre-holds funds
    BINANCE_JIT     = 'BINANCE_JIT'       # Store-owner Binance Pay wallet funds just-in-time
```

`BINANCE_JIT_SUPPORTED_SLUGS = frozenset({'insightx', 'prodseller'})` — `reseller` is explicitly excluded (USD vs. USDT).

### OrderFundingStatus (`app/state_machine.py:144`)

```python
class OrderFundingStatus(StrEnum):
    RESERVED              = 'RESERVED'              # Capacity reserved, TTL 20 min
    FUNDING_PENDING       = 'FUNDING_PENDING'        # Payout initiated, awaiting confirmation
    FUNDING_UNKNOWN       = 'FUNDING_UNKNOWN'        # Outcome uncertain (network error)
    FUNDING_MANUAL_REVIEW = 'FUNDING_MANUAL_REVIEW'  # Escalated; admin action required
    FUNDED                = 'FUNDED'                 # Payout confirmed successful
    SETTLED               = 'SETTLED'                # Supplier order complete, reservation settled
    FUNDING_FAILED        = 'FUNDING_FAILED'         # Payout definitively failed
    RELEASED              = 'RELEASED'               # Reservation released without payout
```

`funding_status` is `NULL` for all `PROVIDER_WALLET` orders.

### Key Invariants

- `funding_mode` is **immutable** after order creation
- `PROVIDER_WALLET` orders never have a `funding_status` and are never affected by any JIT gate
- `BINANCE_JIT` is only eligible for `insightx` and `prodseller` slug providers

---

## 4. Financial Reservation Ledger

### Purpose

The reservation ledger prevents over-commitment of the Binance Funding Wallet pool. Before an order is placed at the supplier, a USDT reservation is created equal to the transfer amount + fee buffer.

### Capacity Formula

```
available_usdt = max(0, binance_balance_usdt - active_reservations_usdt - safety_reserve_usdt)
capacity_units = floor(available_usdt / supplier_cost_usdt)
```

### ReservationStatus (`app/state_machine.py:173`)

```
PENDING   — Created atomically. Counts against pool. TTL 20 min.
CONFIRMED — Payout executed and verified. Still counts against pool.
RELEASED  — Does not count against pool. Terminal.
EXPIRED   — TTL elapsed. Does not count. Terminal (accounting uses expires_at).
```

### Atomic Serialization

The `jit_funding_lock` table contains a single row (id=1). All reservation creation transactions issue `SELECT FOR UPDATE` on this row, serializing concurrent reservation decisions. This prevents two concurrent checkouts from double-spending the same capacity.

### `payout_locked` Flag

Added in migration 0045. When `True`:
- The TTL sweep does NOT expire this reservation
- The reservation continues to count against the pool
- A `BinancePayoutAttempt` owns this reservation

### TTL

`RESERVATION_TTL_MINUTES = 20`. The reservation expires 20 minutes after creation if no payout is initiated.

### Reservation Amount

```python
fee_buffer = max(flat_buffer, transfer_amount * pct_buffer / 100)
reservation_amount = transfer_amount_usdt + fee_buffer_usdt
```

---

## 5. Effective Capacity

### PROVIDER_WALLET mode

```
capacity.py:
  balance_capacity = floor(insightx_balance_usdt / supplier_cost_usdt)
  effective = min(balance_capacity, supplier_stock)
```

Reseller API: financial capacity is NOT checked at service layer. The provider API's HTTP 402 acts as the safety gate (documented in `capacity.py`).

### BINANCE_JIT mode

```
BinanceJitFunding.check_capacity():
  1. Eligibility: slug in BINANCE_JIT_SUPPORTED_SLUGS AND binance_uid set AND credentials configured
  2. Supplier cost from Product.cost_usdt
  3. Binance balance (trusted snapshot or live refresh)
  4. Active reservations (ReservationService)
  5. Safety reserve (ProviderFundingSettings DB or env fallback)
  6. available = max(0, balance - reservations - safety_reserve)
  7. capacity = floor(available / cost)
```

### Fail-Closed Behavior (VERIFIED FROM REPOSITORY)

| Condition | Result |
|---|---|
| Binance balance API failure | `is_trusted=False` → `capacity=0` |
| Snapshot stale > stale threshold | `is_trusted=False` → `capacity=0` |
| Provider slug not in supported slugs | `capacity=0, is_trusted=False` |
| `binance_uid` empty | `capacity=0, is_trusted=False` |
| `supplier_cost_usdt` is zero or None | `capacity=0, is_trusted=False` |
| `balance_usdt=0` (verified, genuinely empty) | `capacity=0, is_trusted=True` (NOT an error) |

**Critical distinction:** `API failure (is_trusted=False, balance=None) ≠ Zero balance (is_trusted=True, balance=0)`

### Catalog vs. Checkout

- **Catalog** (`live=False`): cached balance used within TTL
- **Checkout** (`live=True`): requires a fresh trusted balance; if stale, attempts a live refresh; if refresh fails, `capacity=0`

---

## 6. Binance Balance Verification (Phase 4)

### API Details

- **Wallet type:** `FUNDING_WALLET` (configurable via `BINANCE_BALANCE_WALLET_TYPE`)
- **Currency:** USDT only (`BINANCE_BALANCE_CURRENCY`, default `USDT`)
- **Auth:** HMAC-SHA512 signed (timestamp + nonce + body hash)
- **Base URL:** `https://bpay.binanceapi.com` (`BINANCE_PAY_API_BASE_URL`)
- **Credentials:** `BINANCE_PAY_API_KEY` + `BINANCE_PAY_API_SECRET` (Balance Read permission)

### Cache Policy

| Age | Behavior |
|---|---|
| 0–30s (`BINANCE_BALANCE_CACHE_TTL_SECONDS`) | Cached snapshot, no API call |
| > 30s, ≤ 60s (`BINANCE_BALANCE_STALE_SECONDS`) | Stale; catalog accepts, checkout attempts refresh |
| > 60s | STALE — `live=True` treats as untrusted → `capacity=0` |

### Audit Table (`binance_balance_snapshots`)

Every API call result (success or failure) is persisted. `error_message` is sanitized — never contains credentials or signatures.

### Safety Reserve

- Source: `ProviderFundingSettings.binance_safety_reserve_usdt` (DB singleton, id=1)
- Fallback: `BINANCE_SAFETY_RESERVE_USDT` env var (default: 10.0 USDT)
- Range: 0 – 100,000 USDT

---

## 7. Binance Payout (Phase 5)

### Payout API

- **Initiate:** `POST /binance-pay/openapi/payout/transfer`
- **Query:** `POST /binance-pay/openapi/payout/query`
- **Auth:** HMAC-SHA512 — **separate credentials from balance API**
- **Transfer type:** `receiveType: BINANCE_ID` (recipient identified by Binance UID)
- **Transfer method:** `transferMethod: FUNDING_WALLET`
- **Currency:** `USDT` only

### Write-Ahead Transaction Sequence (VERIFIED FROM REPOSITORY — `binance_payout.py:_write_ahead_transaction`)

```
1. SELECT Order FOR UPDATE (locks order row)
2. Validate order.funding_status IN {RESERVED, FUNDING_PENDING}
3. SELECT FinancialReservation FOR UPDATE (locks reservation row)
4. Validate reservation.status == PENDING AND NOT payout_locked
5. Check no active BinancePayoutAttempt (idempotency)
6. Snapshot provider.binance_uid → attempt.recipient_uid (write-once)
7. SET reservation.payout_locked = True
8. INSERT BinancePayoutAttempt(system_status=PENDING, ...)
9. SET order.funding_status = FUNDING_PENDING
10. COMMIT  ← DURABLE BEFORE NETWORK CALL
    ↓
11. Record attempt.initiated_at
12. CALL Binance payout/transfer API
13. Parse response → PayoutParseResult
14. _apply_outcome() → update attempt + order + reservation → COMMIT
```

**Why commit before calling Binance:** A DB rollback after a successful Binance API call would leave real funds transferred with no local record.

### BinancePayoutAttempt — Key Fields

| Field | Type | Purpose |
|---|---|---|
| `order_id` | VARCHAR(40) | Internal order reference |
| `reservation_id` | BIGINT FK | Links to the locked FinancialReservation |
| `provider_id` | INT FK | Links to supplier_providers |
| `recipient_uid` | VARCHAR(50) | **Write-once snapshot** of provider's binance_uid at payout creation |
| `transfer_amount_usdt` | NUMERIC(18,8) | Amount sent to provider |
| `fee_buffer_usdt` | NUMERIC(18,8) | Reserved fee buffer |
| `actual_fee_usdt` | NUMERIC(18,8) NULL | Populated on SUCCESS |
| `request_id` | VARCHAR(32) UNIQUE | Binance-level idempotency key |
| `merchant_send_id` | VARCHAR(32) UNIQUE | Item-level idempotency key |
| `system_status` | VARCHAR(30) | Internal payout state |
| `binance_batch_status` | VARCHAR(30) NULL | Raw Binance batch status |
| `binance_item_status` | VARCHAR(30) NULL | Raw Binance item status |
| `query_attempt_count` | INT | Reconciliation query count |
| `admin_resolved_by` | VARCHAR NULL | Set when admin manually resolves |

---

## 8. Payout State Machine (VERIFIED FROM REPOSITORY)

### Status Constants (`binance_payout.py:58–80`)

```python
_TERMINAL_STATUSES     = frozenset({'SUCCESS', 'FAILED'})
_NON_TERMINAL_STATUSES = frozenset({'PENDING', 'UNKNOWN', 'PART_SUCCESS', 'MANUAL_REVIEW_REQUIRED'})
```

### Binance Batch Status → System Status

| Binance `batchStatus` | System Status | `funding_status` |
|---|---|---|
| ACCEPTED | PENDING | FUNDING_PENDING |
| PROCESSING | PENDING | FUNDING_PENDING |
| CANCELED | MANUAL_REVIEW_REQUIRED | FUNDING_MANUAL_REVIEW |
| SUCCESS / PART_SUCCESS / FAILED | → item lookup below | — |

### Binance Item Status → System Status

| Binance `itemStatus` | System Status | `funding_status` |
|---|---|---|
| SUCCESS | SUCCESS | **FUNDED** |
| FAIL | FAILED | FUNDING_FAILED |
| AWAITING_RECEIPT | PENDING | FUNDING_PENDING |
| REFUNDED | MANUAL_REVIEW_REQUIRED | FUNDING_MANUAL_REVIEW |
| (unrecognized) | UNKNOWN | FUNDING_UNKNOWN |

### Network/Timeout Handling

| Condition | System Status | `funding_status` |
|---|---|---|
| Network error during initiation | UNKNOWN | FUNDING_UNKNOWN |
| Auth error during initiation | FAILED | FUNDING_FAILED |
| API rejection (non-SUCCESS response) | FAILED | FUNDING_FAILED |
| Network error during query | UNKNOWN | FUNDING_UNKNOWN (never auto-FAILED) |

### `_funding_map` (verified from `binance_payout.py:739–748`)

```python
_funding_map = {
    'PENDING':                  OrderFundingStatus.FUNDING_PENDING,
    'UNKNOWN':                  OrderFundingStatus.FUNDING_UNKNOWN,
    'PART_SUCCESS':             OrderFundingStatus.FUNDING_UNKNOWN,
    'MANUAL_REVIEW_REQUIRED':   OrderFundingStatus.FUNDING_MANUAL_REVIEW,
    'SUCCESS':                  OrderFundingStatus.FUNDED,         # ← only path to FUNDED
    'FAILED':                   OrderFundingStatus.FUNDING_FAILED,
}
```

### When `funding_status = FUNDED` is Set

`FUNDED` is set ONLY via `_apply_outcome()` when `system_status == SUCCESS` (Binance item-level). One additional path: `admin_resolve()` in `app/admin/funding.py` can transition from `MANUAL_REVIEW_REQUIRED` to `FUNDED` with admin authentication and logging.

**No other write path exists.** Verified by full code audit: no admin endpoint, no generic order update, no migration, no test-only production shortcut can set FUNDED independently.

### Reconciliation

- Interval: `BINANCE_PAYOUT_RECONCILE_INTERVAL_SECONDS` (default 120s, range 30–600)
- Batch limit: 50 non-terminal attempts per tick
- Max queries before MRR escalation: `BINANCE_PAYOUT_MAX_QUERY_ATTEMPTS` (default 20, range 5–200)

---

## 9. Phase 5.1 Safety Closure

### Fulfillment Gate (VERIFIED FROM REPOSITORY — `fulfillment.py:248–259`)

```python
# Phase 5.1 — Fulfillment gate: BINANCE_JIT orders require FUNDED status.
if order.funding_mode == FundingMode.BINANCE_JIT.value:
    if order.funding_status != OrderFundingStatus.FUNDED.value:
        log_event(logger, "fulfillment_blocked_jit_not_funded", ...)
        return order  # ← returns WITHOUT calling supplier
```

This gate executes inside `FulfillmentService.fulfill_order()` after acquiring `SELECT FOR UPDATE` on the order. All caller paths (Telegram bot, Mini App, admin, retry job) call `fulfill_order()`. The gate cannot be bypassed.

`PROVIDER_WALLET` orders are never affected — the condition is never true for them.

### Blocked States (BINANCE_JIT)

| `funding_status` | Gate Result |
|---|---|
| `NULL` | BLOCKED |
| `RESERVED` | BLOCKED |
| `FUNDING_PENDING` | BLOCKED |
| `FUNDING_UNKNOWN` | BLOCKED |
| `FUNDING_MANUAL_REVIEW` | BLOCKED |
| `FUNDING_FAILED` | BLOCKED |
| `RELEASED` | BLOCKED |
| `FUNDED` | **PASS** |

### Payout Uniqueness Index (Migration 0046)

```sql
-- PostgreSQL only (skipped on SQLite)
CREATE UNIQUE INDEX uq_payout_attempts_one_active_per_order
ON binance_payout_attempts (order_id)
WHERE system_status NOT IN ('SUCCESS', 'FAILED');
```

Enforces at most one non-terminal payout attempt per order at the DB level. Secondary safety net — primary guard is `SELECT FOR UPDATE` + `_find_active_attempt()`.

### Provider UID Snapshot

`attempt.recipient_uid` is set once in `_write_ahead_transaction()` from `provider.binance_uid`. It is never updated. Changing the provider's `binance_uid` in admin does NOT affect existing payout attempts.

### Kill Switch

`BINANCE_PAYOUT_ENABLED=False` (default in `config.py`) prevents:
- New payout initiation (`_validate_preconditions()` raises immediately)
- Reconciliation loop (exits at `binance_payout_is_configured()`)

Does NOT cancel a Binance transfer already submitted. Submitted payouts require manual admin resolution.

### Configuration Gate (`binance_payout_is_configured()`)

```python
credentials_ok = bool(binance_payout_api_key AND binance_payout_api_secret)
fee_policy_ok  = (
    binance_payout_fee_policy_verified == True
    OR binance_payout_fee_buffer_pct > 0.0
    OR binance_payout_fee_buffer_usdt > 0.0
)
return credentials_ok AND binance_payout_enabled AND fee_policy_ok
```

---

## 10. Testing Status

### Phase Test Results (Confirmed 2026-09-20)

| Phase | Test file | Tests | Result |
|---|---|---|---|
| Phase 1 | `test_phase1_provider_funding.py` | ~45 | ✅ PASS |
| Phase 2 | `test_phase2_financial_reservations.py` | ~65 | ✅ PASS |
| Phase 3 | `test_phase3_effective_capacity.py` + `test_phase3_provider_routing.py` | ~55 | ✅ PASS |
| Phase 4 | `test_phase4_binance_balance.py` | ~45 | ✅ PASS |
| Phase 5 | `test_phase5_jit_payout.py` | ~123 | ✅ PASS |
| Phase 5.1 | `test_phase5_1_safety_closure.py` | 23 | ✅ PASS |
| **Phase 1–5.1 combined** | All above | **356** | ✅ **356 passed in 22.57s** |
| Full suite | All 2115 tests | 2115 collected | ⚠️ 2107 passed, **2 pre-existing failures**, 6 skipped |

### Test Coverage Notes

- All tests run against SQLite (in-memory). No real Binance API calls are made.
- PostgreSQL-specific behavior (`SELECT FOR UPDATE`, partial unique index) tested separately in `test_phase6_postgres_concurrency.py`
- The PG partial unique index (migration 0046) is **NOT** verified by SQLite tests (documented in migration)
- No tests verify the actual provider deposit lifecycle — this is the unresolved architectural gap

### Pre-Existing Test Failures (unrelated to funding system)

| Test | File | Reason |
|---|---|---|
| `test_giveaway_win_screen` | `test_giveaway_telegram_phase1d.py` | Giveaway UI assertion — pre-existing, unrelated to funding |
| `test_telegram_update_failed_after_order_created_does_not_duplicate_order` | `test_telegram_ui.py` | Telegram UI flow — pre-existing, unrelated to funding |

These 2 failures existed before Phase 5.1 and are not caused by any funding system code. No funding-related test fails in the full suite.

---

## 11. Critical Architecture Gap: Provider-Side Funding Lifecycle

> [!CAUTION]
> This is the most important unresolved issue. It must be resolved before any production activation.

### The Problem

The current Phase 5 implementation sets `Order.funding_status = FUNDED` directly from Binance payout `SUCCESS` (item-level). No intermediate step verifies that the provider's internal wallet was actually credited.

```
Current (implemented):
  Binance item SUCCESS
    → FUNDED
    → fulfillment allowed

Potentially required (unknown until confirmed with providers):
  Create provider deposit request
    → Receive deposit ID / reference number
    → Initiate Binance payout (with deposit reference in memo/remark)
    → Provider detects payment
    → Provider credits wallet
    → Verify provider balance credited
    → FUNDED
```

### InsightX — Provider Funding Analysis

**Source:** `app/providers/insightx.py`, `docs/INSIGHTX_API_CONTRACT.md`

| Question | Source | Answer |
|---|---|---|
| Deposit/top-up endpoint exists? | VERIFIED FROM REPOSITORY | **NOT FOUND.** Observed endpoints: health, products, balance, create_order, get_order, get_orders only. |
| Requires deposit creation before Binance transfer? | UNKNOWN / REQUIRES EXTERNAL VERIFICATION | Not in repository or documentation. |
| Deposit reference/memo required in Binance transfer? | UNKNOWN / REQUIRES EXTERNAL VERIFICATION | |
| Deposit status endpoint? | VERIFIED FROM REPOSITORY | `GET /api/v1/balance` returns `balance_usdt` (total only). No individual deposit-status endpoint. |
| Way to verify specific deposit was credited? | VERIFIED FROM REPOSITORY | Total balance only. No transaction-level reconciliation exists. |
| Balance credit timing? | UNKNOWN / REQUIRES EXTERNAL VERIFICATION | |
| **Inferred fulfillment model** | VERIFIED FROM REPOSITORY (live order 2026-08-22) | **Synchronous** — `POST /api/v1/orders` returns `status=completed` with codes immediately (~1s). InsightX debits from a pre-funded wallet at order creation time. |

**Critical dependency:** The Binance JIT payout must credit the InsightX supplier's wallet **before** `create_order()` is called. How and when the InsightX wallet is credited from a Binance Pay transfer is **entirely unresolved** in the current repository.

**Failure mode:** If InsightX wallet is not yet credited when `create_order()` is called, it returns HTTP 402 `InsufficientBalanceError`. The order remains in `FUNDED` status but fulfillment fails.

### ProdSeller — Provider Funding Analysis

**Source:** `app/providers/prodseller.py`

| Question | Source | Answer |
|---|---|---|
| Deposit/top-up endpoint exists? | VERIFIED FROM REPOSITORY | **NOT FOUND.** Observed endpoints: /v1/products, /v1/products/{id}, /v1/balance, /v1/orders, /v1/orders/{id}. |
| Requires deposit creation before Binance transfer? | UNKNOWN / REQUIRES EXTERNAL VERIFICATION | |
| Deposit status endpoint? | VERIFIED FROM REPOSITORY | `GET /v1/balance` returns `balance` (total only). No deposit-status endpoint. |
| Way to verify specific deposit? | VERIFIED FROM REPOSITORY | Total balance only. No transaction-level verification. |
| Balance credit timing? | UNKNOWN / REQUIRES EXTERNAL VERIFICATION | |
| **Inferred fulfillment model** | VERIFIED FROM REPOSITORY | Pre-funded wallet model confirmed: HTTP 402 `InsufficientBalanceError` handling exists; order creation charges the wallet. |

### State Distinction Required

| State | Meaning | Implementation Status |
|---|---|---|
| `BINANCE_PAYOUT_SUCCESS` | Binance confirms funds left the Funding Wallet | ✅ Implemented |
| `PROVIDER_DEPOSIT_CREATED` | Provider returned a deposit ID/reference | ❌ Not implemented |
| `PROVIDER_DEPOSIT_CONFIRMED` | Provider confirmed the specific deposit was received | ❌ Not implemented |
| `PROVIDER_BALANCE_CREDITED` | Provider wallet balance verified increased | ❌ Not implemented |
| `FUNDED` | Provider can actually fulfill the order | ⚠️ Currently set from Binance SUCCESS only |

### Architecture Gaps

| Gap | Severity | Description |
|---|---|---|
| **AG-1** | CRITICAL | `FUNDED` set from Binance SUCCESS without provider deposit confirmation |
| **AG-2** | HIGH | No mechanism to verify a specific Binance transfer credited the provider balance |
| **AG-3** | MEDIUM | `ReservationService.confirm_reservation()` called at Binance SUCCESS; if provider confirmation is needed, reservation is released prematurely from financial accounting |

---

## 12. Provider Comparison Table

| Capability | InsightX | ProdSeller | Reseller |
|---|---|---|---|
| Provider slug | `insightx` | `prodseller` | `reseller` |
| Provider currency | USDT | USDT | USD |
| Balance endpoint | `GET /api/v1/balance` → `balance_usdt` | `GET /v1/balance` → `balance` | N/A |
| Pre-funded wallet model | YES (live-verified) | YES (HTTP 402 confirms) | N/A |
| In `BINANCE_JIT_SUPPORTED_SLUGS` | ✅ YES | ✅ YES | ❌ NO (USD currency) |
| `binance_uid` configured? | MUST VERIFY | MUST VERIFY | N/A |
| `binance_uid` verified with provider? | ❌ NOT DONE | ❌ NOT DONE | N/A |
| Deposit/top-up API discovered | ❌ NOT FOUND | ❌ NOT FOUND | N/A |
| Deposit confirmation mechanism | ❌ UNKNOWN | ❌ UNKNOWN | N/A |
| Balance verification (per-deposit) | ❌ Total only | ❌ Total only | N/A |
| Fulfillment model | Synchronous (VERIFIED) | Synchronous (INFERRED) | N/A |
| JIT readiness | PARTIALLY READY | PARTIALLY READY | NOT ELIGIBLE |
| Remaining blocker | AG-1, AG-2, Binance account, fee policy | AG-1, AG-2, Binance account, fee policy | Excluded by design |

---

## 13. Database Architecture

### Migration Chain

```
0041_add_prodseller_provider
  ↓
0042_provider_funding_arch       (Phase 1)
  ↓
0043_financial_reservations      (Phase 2)
  ↓
0044_binance_balance_snapshots   (Phase 4)
  ↓
0045_binance_payout_attempts     (Phase 5)
  ↓
0046_payout_attempt_uniqueness   (Phase 5.1)  ← HEAD
```

### `supplier_providers` (modified 0042)

| Column | Type | Purpose |
|---|---|---|
| `binance_uid` | VARCHAR(50) NULL | Binance Pay UID for BINANCE_JIT payout. Only meaningful for insightx/prodseller. |

### `orders` (modified 0042)

| Column | Type | Default | Purpose |
|---|---|---|---|
| `funding_mode` | VARCHAR(30) NOT NULL | `'PROVIDER_WALLET'` | Immutable; captured at order creation |
| `funding_status` | VARCHAR(30) NULL | NULL | BINANCE_JIT lifecycle. NULL for PROVIDER_WALLET. |

### `provider_funding_settings` (created 0042, singleton id=1)

| Column | Type | Default | Purpose |
|---|---|---|---|
| `funding_mode` | VARCHAR(30) | `'PROVIDER_WALLET'` | Global funding mode setting |
| `binance_safety_reserve_usdt` | NUMERIC(18,8) | 10.0 | USDT floor; never used for orders |
| `updated_at` | TIMESTAMP | NOW() | Last change |
| `updated_by` | VARCHAR(255) | `'system'` | Actor |

### `jit_funding_lock` (created 0043, singleton id=1)

Serialization row only. `SELECT FOR UPDATE` on id=1 serializes all reservation creation.

### `financial_reservations` (created 0043)

| Column | Type | Notes |
|---|---|---|
| `idempotency_key` | VARCHAR(255) **UNIQUE** | Prevents duplicate reservations |
| `order_id` | VARCHAR(40) NOT NULL | Internal order reference |
| `provider_id` | INT FK RESTRICT | |
| `product_id` | INT FK RESTRICT | |
| `amount_usdt` | NUMERIC(18,8) | Transfer + fee buffer |
| `status` | VARCHAR(30) | PENDING/CONFIRMED/RELEASED/EXPIRED |
| `expires_at` | TIMESTAMP NOT NULL | created_at + 20 min |
| `payout_locked` | BOOLEAN NOT NULL DEFAULT FALSE | Added 0045 |
| `confirmed_at` | TIMESTAMP NULL | Set on CONFIRMED |
| `released_at` | TIMESTAMP NULL | Set on RELEASED |
| `release_reason` | VARCHAR(500) NULL | |

**Indexes:** `(status, expires_at)`, `order_id`, `provider_id`

### `binance_balance_snapshots` (created 0044)

| Column | Type | Notes |
|---|---|---|
| `balance_usdt` | NUMERIC(18,8) NULL | NULL on API failure |
| `verified_at` | TIMESTAMP NULL | NULL on failure |
| `is_trusted` | BOOLEAN NOT NULL | True = API success + within stale threshold |
| `error_code` | VARCHAR(50) NULL | Sanitized |
| `error_message` | VARCHAR(500) NULL | Sanitized. No credentials ever stored. |

**Index:** `ix_binance_snapshots_created_at (created_at DESC)`

### `binance_payout_attempts` (created 0045)

| Constraint | Detail |
|---|---|
| `request_id` | UNIQUE |
| `merchant_send_id` | UNIQUE |
| `uq_payout_attempts_one_active_per_order` | PG PARTIAL UNIQUE on `(order_id) WHERE status NOT IN ('SUCCESS','FAILED')` |

**Indexes:** `order_id`, `(system_status, created_at)`, `reservation_id`, `provider_id`

---

## 14. Current Runtime Flow

### PROVIDER_WALLET (unchanged, unaffected by JIT)

```
Customer payment (EGP)
  ↓
Order (funding_mode='PROVIDER_WALLET', funding_status=NULL)
  ↓
Capacity check (capacity.py)
  ↓
FulfillmentService.fulfill_order()
  Gate: funding_mode != BINANCE_JIT → SKIP (no gate check)
  Calls provider create_order()
  ↓
Supplier returns codes → FULFILLED → customer notified
```

### BINANCE_JIT — CURRENT IMPLEMENTATION

```
Customer payment (EGP)
  ↓
Order (funding_mode='BINANCE_JIT', funding_status=NULL)
  ↓
BinanceJitFunding.check_capacity(live=True)
  Binance balance API → deduct reservations → deduct safety_reserve
  capacity = floor(available / cost)
  ↓
ReservationService.create_reservation()
  SELECT FOR UPDATE jit_funding_lock (id=1) [serialized]
  Recompute → INSERT financial_reservations (PENDING, TTL 20 min)
  funding_status → RESERVED
  ↓
BinancePayoutService.initiate_payout()
  _write_ahead_transaction() [see §7]
  COMMIT → Binance API call
  _apply_outcome() → COMMIT
  ↓
PayoutReconciliationService (every 120s)
  query Binance → parse → _apply_outcome()
  item SUCCESS → system_status=SUCCESS → funding_status=FUNDED  ← ⚠️ AG-1
  ↓
FulfillmentService.fulfill_order()
  Gate: BINANCE_JIT AND funding_status != FUNDED → BLOCKED
  Gate: BINANCE_JIT AND funding_status == FUNDED → PASS
  Calls provider create_order()  ← ⚠️ AG-1: no provider balance verification
  Supplier returns codes → FULFILLED
```

### BINANCE_JIT — TARGET FLOW (after provider confirmation)

```
[If providers require deposit creation — Phase 5.2:]

Provider Deposit Creation (NEW)
  POST to provider deposit endpoint
  Receive deposit ID / reference number
  Record in ProviderDepositRecord / BinancePayoutAttempt
  ↓
Reserve Financial Capacity (unchanged)
  ↓
Binance Payout Initiation (unchanged + include deposit reference in remark)
  ↓
Reconciliation → Binance SUCCESS
  Do NOT set FUNDED yet (NEW behavior)
  ↓
Provider Deposit Confirmation (NEW)
  Poll provider deposit status endpoint
  Verify deposit ID credited / balance increased
  ↓
ONLY THEN: funding_status = FUNDED
  ↓
Fulfillment gate PASSES (unchanged gate, new upstream guarantee)
  Supplier create_order()
  ↓
FULFILLED
```

**CURRENT** = implemented behavior. **TARGET** = required behavior pending provider confirmation.

---

## 15. What Is COMPLETE

- [x] `FundingMode` enum (`PROVIDER_WALLET`, `BINANCE_JIT`)
- [x] `OrderFundingStatus` enum (all 8 states)
- [x] `BINANCE_JIT_SUPPORTED_SLUGS` frozenset
- [x] `Provider.binance_uid` field and admin management
- [x] `Order.funding_mode` field (immutable, captured at creation)
- [x] `Order.funding_status` field
- [x] `ProviderFundingSettings` singleton table and service
- [x] `FinancialReservation` model and table
- [x] `JitFundingLock` singleton serialization row
- [x] Atomic reservation creation with `SELECT FOR UPDATE`
- [x] Reservation TTL (20 min) and expiry accounting
- [x] Reservation idempotency (UNIQUE on `idempotency_key`)
- [x] `payout_locked` flag on reservations
- [x] Effective capacity formula (balance − reservations − safety_reserve)
- [x] Fail-closed capacity behavior
- [x] `BinanceBalanceService` with TTL cache, staleness, stampede protection
- [x] `binance_balance_snapshots` audit table
- [x] Trusted vs. untrusted balance semantics
- [x] HMAC-SHA512 Binance Pay API signing
- [x] `BinancePayoutService` with write-ahead transaction
- [x] `BinancePayoutAttempt` model and table
- [x] Full payout state machine (all status mappings)
- [x] Reconciliation loop (`PayoutReconciliationService`)
- [x] Admin manual resolution (`admin_resolve()`)
- [x] Fulfillment gate (centralized in `FulfillmentService`)
- [x] PostgreSQL partial unique index (0046)
- [x] Provider UID snapshot on payout attempt
- [x] Kill switch (`BINANCE_PAYOUT_ENABLED=False`)
- [x] Fee buffer configuration (pct + flat)
- [x] Fee policy gate (`binance_payout_is_configured()`)
- [x] Safety reserve (DB + env fallback)
- [x] 356 unit tests passing (Phase 1–5.1 scope)
- Full suite: 2107/2115 passing; 2 pre-existing unrelated failures; 6 skipped
- 0 failures introduced by funding system (Phases 1–5.1)
- [x] Production Activation Runbook (artifact)

---

## 16. What Is NOT COMPLETE

- [ ] Provider deposit flow confirmed with InsightX (AG-1, AG-2)
- [ ] Provider deposit flow confirmed with ProdSeller (AG-1, AG-2)
- [ ] Phase 5.2 implementation (if providers require deposit creation/confirmation)
- [ ] Post-payout provider balance verification (AG-2)
- [ ] Dedicated Binance payout API key with Payout permission
- [ ] Payout API key IP whitelist configured
- [ ] Binance payout fee policy confirmed in writing
- [ ] `BINANCE_PAYOUT_FEE_POLICY_VERIFIED` or fee buffer configured
- [ ] InsightX `Provider.binance_uid` verified against provider's actual Binance account
- [ ] ProdSeller `Provider.binance_uid` verified against provider's actual Binance account
- [ ] Binance Funding Wallet pre-loaded with USDT above safety reserve
- [ ] Stage 1 controlled test payout executed and verified end-to-end
- [ ] External monitoring/alerting for P0 payout events
- [ ] Automated financial reconciliation tooling
- [ ] Payout limits (min/max per transfer) confirmed with Binance
- [ ] Binance sandbox environment availability confirmed
- [ ] Production activation runbook reviewed and approved

---

## 17. Production Blockers

### BLOCKING — CODE

| Blocker | Description | Code Required? |
|---|---|---|
| AG-1: FUNDED from Binance SUCCESS only | If providers require deposit confirmation, `FUNDED` must not be set until provider confirms | Yes — Phase 5.2 |
| AG-2: No per-deposit balance verification | No mechanism to verify a specific Binance transfer credited the provider wallet | Yes — if provider supports deposit-level reconciliation |
| AG-3: Reservation confirmed at Binance SUCCESS | If provider deposit confirmation is needed, reservation should not be confirmed until then | Yes — if Phase 5.2 is needed |

**Resolution path:** Confirm with InsightX and ProdSeller. If providers do NOT require a deposit step and Binance transfers credit instantly and reliably, the current code may be sufficient (gaps AG-1/AG-2 are moot). If they DO require a deposit step, Phase 5.2 is required.

### BLOCKING — EXTERNAL PROVIDER

| Blocker | Provider | Item |
|---|---|---|
| Deposit creation step confirmed? | InsightX | Must contact InsightX (questions D1–D10 in runbook) |
| Deposit creation step confirmed? | ProdSeller | Must contact ProdSeller (questions D11–D18 in runbook) |
| Provider binance_uid verified? | InsightX | Admin must verify UID against provider's actual Binance account |
| Provider binance_uid verified? | ProdSeller | Admin must verify UID against provider's actual Binance account |

### BLOCKING — BINANCE ACCOUNT CONFIGURATION

| Blocker | Description |
|---|---|
| Payout API permission | Must be explicitly enabled in Binance MMP for the API key |
| Dedicated payout credentials | `BINANCE_PAYOUT_API_KEY` and `BINANCE_PAYOUT_API_SECRET` not yet provisioned |
| Fee policy confirmation | Whether payout fee is zero, flat, or percentage — UNKNOWN |
| Fee policy gate | `BINANCE_PAYOUT_FEE_POLICY_VERIFIED=True` OR fee buffer settings required |
| Payout limits | Min/max transfer amount — UNKNOWN |
| Rate limits | Payout API rate limits — UNKNOWN |
| Sandbox | Whether a sandbox environment exists — UNKNOWN |
| IP whitelist | Payout API key should be IP-restricted to production server |

### BLOCKING — OPERATIONAL

| Blocker | Description |
|---|---|
| Stage 1 controlled test | First real payout must be a single controlled order |
| Monitoring/alerting | No built-in alerting; external log aggregation required |
| Funding Wallet USDT | Wallet must be pre-funded above safety_reserve + expected first payout |
| Production runbook approval | Runbook created but not yet reviewed and approved |

### NON-BLOCKING IMPROVEMENT

| Item | Description |
|---|---|
| Monitoring dashboard | Grafana/Datadog view of payout attempts and balance snapshots |
| Automated financial reconciliation | Cross-check DB amounts against Binance MMP records |
| Balance trend alerting | Alert when Funding Wallet drops below a floor |
| Reservation sweep job | Clean up expired non-locked reservations on schedule |

---

## 18. Required Next Phases

### Phase 5.2 — Provider Funding Lifecycle (CONDITIONAL)

**Trigger:** Required IF either InsightX or ProdSeller requires a deposit creation/confirmation step.

**Prerequisites:**
- Written confirmation from both providers answering deposit flow questions (see Production Activation Runbook)

**If required:**
1. Add `ProviderDepositRecord` table or extend `BinancePayoutAttempt` with deposit fields
2. Implement provider deposit creation API call before payout initiation
3. Include deposit reference in Binance payout `remark` if required by provider
4. Add deposit status polling (separate or combined with reconciliation)
5. Defer `FUNDED` assignment until provider deposit confirmed
6. Defer `confirm_reservation()` until provider deposit confirmed
7. Full test coverage for deposit creation, confirmation, expiry, and failure

**If NOT required (providers confirm auto-credit):**
- Phase 5.2 is skipped; proceed directly to Phase 6

### Phase 6 — Controlled Activation

**Prerequisites:** Phase 5.2 complete (if required) OR providers confirm no deposit step needed AND all Binance account configuration complete.

**Work:**
1. Configure Binance payout API credentials in production
2. Configure fee policy (`FEE_POLICY_VERIFIED` or fee buffer)
3. Verify provider `binance_uid` values
4. Pre-fund Binance Funding Wallet
5. Set up external log monitoring for P0 events
6. Execute Stage 1 controlled single-order payout (see runbook)
7. Verify all DB states and Binance MMP states post-payout
8. Verify fulfillment gate, supplier API call, and delivery

**Acceptance criteria:**
- `BinancePayoutAttempt.system_status = SUCCESS`
- Binance MMP shows SUCCESS for the `request_id`
- `Order.funding_status = FUNDED`
- `FinancialReservation.status = CONFIRMED`
- Supplier `create_order()` succeeds
- Order delivered to customer

### Phase 7 — Production Monitoring & Reconciliation

1. Automated financial reconciliation (DB ↔ Binance MMP)
2. Monitoring alerts for P0 events (payout_failed, MRR accumulation, auth errors)
3. Balance trend monitoring
4. Reservation sweep job
5. Expand to second eligible provider after Phase 6 success with InsightX

---

## 19. Safety Invariants (Verified Against Code)

| # | Invariant | Code Evidence | Status |
|---|---|---|---|
| 1 | No fake supplier balance | Fail-closed: API failure → capacity=0 | ✅ VERIFIED |
| 2 | No fake Binance balance | `is_trusted=False` on any API error → capacity=0 | ✅ VERIFIED |
| 3 | Unknown capacity = zero capacity | All untrusted paths return `capacity=0` | ✅ VERIFIED |
| 4 | Reservations are atomic | `SELECT FOR UPDATE jit_funding_lock` serializes creation | ✅ VERIFIED |
| 5 | Reservations cannot be double-spent | UNIQUE on `idempotency_key`; lock + recompute before insert | ✅ VERIFIED |
| 6 | Same payout cannot be initiated twice | `_find_active_attempt()` + PG partial unique index | ✅ VERIFIED |
| 7 | Binance SUCCESS ≠ provider funded | ⚠️ CURRENT GAP — Current code sets FUNDED from Binance SUCCESS only | ⚠️ CONDITIONAL |
| 8 | FUNDED must mean provider can fulfill | ⚠️ Partially — relies on Binance SUCCESS ≈ provider balance credited | ⚠️ CONDITIONAL |
| 9 | JIT fulfillment cannot occur before FUNDED | `fulfillment.py:251–259` — centralized gate | ✅ VERIFIED |
| 10 | PROVIDER_WALLET orders unaffected | Gate only triggers when `funding_mode == BINANCE_JIT` | ✅ VERIFIED |
| 11 | Funding mode immutable for existing orders | `server_default='PROVIDER_WALLET'`; captured at creation | ✅ VERIFIED |
| 12 | Provider UID snapshotted at payout creation | `attempt.recipient_uid` set once in `_write_ahead_transaction()` | ✅ VERIFIED |
| 13 | Kill switch defaults OFF | `BINANCE_PAYOUT_ENABLED=False` in `config.py` | ✅ VERIFIED |
| 14 | No automatic reversal assumptions | Kill switch doesn't cancel submitted payouts | ✅ VERIFIED |
| 15 | UNKNOWN states reconciled before new attempt | `_find_active_attempt()` blocks new attempt | ✅ VERIFIED |
| 16 | CANCELED/REFUNDED → MRR not SUCCESS | `_parse_query_outcome()`: CANCELED → MRR; item REFUNDED → MRR | ✅ VERIFIED |

Invariants 7 and 8 are conditionally satisfied — pending provider deposit flow confirmation.

---

## 20. Final Status Dashboard

| Area | Status | Evidence | Remaining Action |
|---|---|---|---|
| Architecture (Phases 1–5.1) | COMPLETE | 46 migrations; all models; services | Apply to production when ready |
| Database schema | COMPLETE | Alembic HEAD 0046 | Apply migrations to production |
| Financial reservations | COMPLETE | 65 tests pass | None |
| Effective capacity | COMPLETE | 55 tests pass | None |
| Binance balance | COMPLETE | 45 tests pass | Production credentials |
| Binance payout | COMPLETE (infrastructure) | 123 tests pass | Credentials + fee policy |
| Reconciliation | COMPLETE | Implemented and tested | None |
| Fulfillment safety gate | COMPLETE | 23 tests pass | None |
| InsightX funding lifecycle | UNKNOWN | Not in repository; not confirmed | Contact InsightX (D1–D10) |
| ProdSeller funding lifecycle | UNKNOWN | Not in repository; not confirmed | Contact ProdSeller (D11–D18) |
| Provider UID verification | NOT STARTED | UIDs in admin; out-of-band not done | Verify with each provider |
| Binance account/credentials | BLOCKED | No payout API key; fee policy unknown | Binance MMP configuration |
| Monitoring/alerting | NOT STARTED | Only `log_event()` calls exist | External log aggregation |
| Financial reconciliation | NOT STARTED | No automated tooling | Phase 7 |
| Production activation | BLOCKED | Multiple hard blockers | See §17 |

---

## 21. Final Recommendation

### Current Decision: **NOT READY FOR PRODUCTION**

The system has complete, well-tested infrastructure. However, two categories of blockers prevent production activation:

**Category A — Must resolve before writing any Phase 5.2 code:**

Contact InsightX and ProdSeller to determine whether a provider-side deposit creation and confirmation step is required before a Binance Pay transfer credits their wallet balance. This is the critical architectural question. Without a definitive answer, it is impossible to determine whether the current `FUNDED = Binance SUCCESS` implementation is safe.

**Category B — Must resolve before activation (regardless of Category A):**

- Binance payout API key with Payout permission must be provisioned
- Fee policy must be confirmed (zero, flat, or percentage)
- Provider `binance_uid` values must be verified against actual provider Binance accounts
- Stage 1 controlled test payout must be executed and verified end-to-end

---

**`BINANCE_PAYOUT_ENABLED` must remain `False` until:**
1. Provider deposit flow is confirmed with InsightX and ProdSeller
2. Phase 5.2 is implemented if required by provider confirmation
3. All Binance account configuration is complete
4. Stage 1 controlled test payout is executed and verified

The system is **READY FOR CONTROLLED INTERNAL TEST ONLY** after all Category B blockers are resolved and the provider deposit question is answered — even if the answer is "no deposit step required." The Stage 1 test requires a real Binance transfer to a real provider Binance UID and cannot be safely executed until both categories are resolved.
