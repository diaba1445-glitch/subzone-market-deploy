# Phase 5 Architecture — Luck Event Admin Management
## Wallet Economy v2.7 — Revision 5

---

## 1. Executive Summary

Phase 5 introduces an administrative governance layer over the Luck Event / Instant Prize Engine
(Phases 1–3). It provides lifecycle management, configuration governance, attempt auditing,
statistics, and invariant reconciliation for `LuckEvent` records.

**Phase 5 is administrative governance only.** It is not a financial engine, a ticket engine,
a wallet engine, a second state machine, a second reconciliation engine, a winner-selection
engine, a re-roll mechanism, or a manual ledger correction mechanism.

All financial mutations, probability evaluations, and ledger writes remain exclusively in
Phase 1–3 domain services. Both the Admin API and the Customer API converge on the same
authoritative `LuckEventService` and serialize on the identical PostgreSQL Rank 3 row lock.

```
Admin Dashboard
      |
Admin API (app/admin/luck_events.py)
      |
Existing Admin Auth / CSRF (admin_dependencies.py)
      |
Single caller-managed transaction
      |
Rank 3 LuckEvent lock (luck_events FOR UPDATE)
      |
LuckEventService  [flush only]
      |
Audit helper flush (commit=False — D1 extension)
      |
Admin Router: single db.commit()

---

Customer API (app/customer_api.py)
      |
LuckEventService
      |
Rank 3 --> Rank 8 --> Rank 9
      |
Ticket + Wallet + Attempt
```

**Revision 5 Key Changes vs Revision 4:**

1. Test 7 redesigned into two distinct scenarios: stale-token (guaranteed win path proven to
   advance `updated_at`) and true has-attempts immutability (separate Admin re-read).
2. Service-vs-router invariant ownership table added (§4), distinguishing Phase 3 service
   enforcement from Phase 5 router enforcement.
3. D1 backward-compatibility contract explicitly specified with regression requirement.
4. AF2 correctly labeled as application failure-path test; PostgreSQL XID removed from AF3.
5. Barrier/Event rule formalized.
6. Deadlock claim replaced with precise lock-order inversion statement.
7. `ends_at` PATCH semantics defined per-state exhaustively.
8. `is_win` verified non-null from repository (models.py line 1607).
9. Statistics optimizer claims removed; `EXPLAIN (ANALYZE, BUFFERS)` validation required.
10. `require_superadmin` implemented as `async def` (VERIFIED, admin_dependencies.py line 121).
11. Customer play commit ownership explicitly documented: `play()` never calls `db.commit()`;
    caller (`customer_api.py` / test worker) issues `session.commit()` (VERIFIED §2.1).
12. §27 Final Authority Matrix added — maps every domain to its actual authority.
    Sections §27–§32 renumbered to §28–§33.

---

## 2. Repository Findings

### 2.1 `LuckEventService` (VERIFIED FROM REPOSITORY)

File: `app/services/luck_service.py` (737 lines). Docstring line 18:
"Caller-managed transaction boundaries (zero internal commits)."

**`create_event()`** (lines 243–315):
Required non-nullable parameters with no safe defaults:
  - `name: str`
  - `ticket_cost: int` (must be positive int)
  - `prize_amount: Decimal|str|int|float` (must be > 0)
  - `budget_cap: Decimal|str|int|float` (must be >= prize_amount)
  - `win_probability_basis_points: int` (must be 1..10000)
Optional: `currency: str = "EGP"`, `max_winners: int|None = None`,
  `starts_at`, `ends_at`, `description`, `metadata`, `initial_status: str = "DRAFT"`.
Validation at lines 260–294. Calls `db.flush()`. No `db.commit()`.

**`update_status()`** (lines 317–372):
Same-state early return at lines 335–336: `if current == new_status: return event`.
No flush on same-state. State machine VERIFIED at lines 354–365 (see §7).
Calls `db.flush()` on actual transitions. No `db.commit()`.

**`update_event_configuration()`** (lines 374–506):
1. Acquires Rank 3 via `get_event_for_update()` (line 399).
2. Terminal status guard (lines 401–404): raises `InvalidLuckEventStateError` if `status in
   TERMINAL_STATUSES`. `TERMINAL_STATUSES = frozenset({"EXHAUSTED","COMPLETED","ARCHIVED"})`.
3. `has_attempts` check (lines 407–409): `SELECT luck_event_attempts.id WHERE event_id=:id LIMIT 1`.
4. If `has_attempts == True`: `ticket_cost`, `prize_amount`, `currency`,
   `win_probability_basis_points` are IMMUTABLE (raises `InvalidConfigurationError`);
   `budget_cap` is increase-only; `max_winners` is increase-only.
5. `starts_at` (line 491–492): applied unconditionally regardless of `has_attempts` — **no
   service guard on `starts_at` after attempts**. Admin router must add this guard.
6. `ends_at` (line 494–495): applied unconditionally regardless of `has_attempts` — **no
   service guard on `ends_at` after attempts** beyond `starts_at < ends_at` (line 499–500).
   Admin router must add extension-only guard.
7. Calls `db.flush()` (line 505). No `db.commit()`.

**`play()`** (lines 512–736):
- Phase B time check (line 578): `if ends_at_utc and now > ends_at_utc:` — rejects with
  `LuckEventCompletedError`. Auto-transitions to COMPLETED (line 580). `now == ends_at` is
  permitted (strictly-greater-than reject).
- `rng_roll_override: int | None = None` parameter (line 517) — used in tests for guaranteed
  wins via `rng_roll_override=1`.
- **Winning play LuckEvent mutations (lines 681–689):** `event.distributed_budget += prize_amount`
  and `event.winners_count += 1` dirty the ORM object. SQLAlchemy `onupdate=utc_now` fires on
  the subsequent `db.flush()` → **`updated_at` is guaranteed to advance on any winning play**.
- **Losing play LuckEvent mutations:** NONE. A losing play does NOT mutate any `LuckEvent`
  column — only a `LuckEventAttempt` row is inserted. `updated_at` does NOT advance on a loss.
  This is the critical finding for Test 7 (§23).
- **`play()` commit ownership (VERIFIED FROM REPOSITORY):** `LuckEventService` is defined with
  "Caller-managed transaction boundaries (zero internal commits)" (docstring line 18). `play()`
  calls `db.flush()` inside `begin_nested()` (line 638) but **never calls `db.commit()`**.
  The caller — `app/customer_api.py` in production, or the test worker in concurrency tests —
  owns and issues the final `session.commit()` after `play()` returns. Test workers model this
  explicitly: `svc.play(...)` then `s.commit()`. The service never commits on the caller's behalf.

### 2.2 `LuckEventAttempt` Model (VERIFIED FROM REPOSITORY)

File: `app/models.py`, lines 1547–1623.

`is_win: Mapped[bool] = mapped_column(Boolean, nullable=False)` — line 1607.
**`is_win` is guaranteed non-null.** PostgreSQL DB constraint `chk_luck_attempt_win_prize_parity`
(lines 1587–1591) additionally enforces: `is_win=TRUE ↔ prize_credited>0 ↔ wallet_tx_id IS NOT NULL`.
ORM trigger `_block_luck_attempt_update` (line 1654–1658) blocks any UPDATE; ORM event
`_block_bulk_ledger_mutations` (lines 1668–1699) blocks bulk UPDATE/DELETE.

`probability_bps_snapshot: Mapped[int] = mapped_column(Integer, nullable=False)` — line 1602.
Populated at line 700: `probability_bps_snapshot=event.win_probability_basis_points`.

Other snapshot fields: `ticket_cost_snapshot`, `prize_amount_snapshot` — all non-null.

No `updated_at` — immutable, append-only.

### 2.3 `LuckEvent` Model (VERIFIED FROM REPOSITORY)

File: `app/models.py`, lines 1498–1544.

`updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now,
onupdate=utc_now, nullable=False)` — line 1542.

`utc_now` is a Python callable (line 37): `def utc_now() -> datetime: return datetime.now(UTC)`.
SQLAlchemy calls `utc_now()` application-side on every ORM UPDATE that marks any column dirty.

### 2.4 `admin_audit.py` (VERIFIED FROM REPOSITORY)

File: `app/services/admin_audit.py` (80 lines).

Current implementation (lines 66–79):
```
try:
    db.add(log_entry)
    db.commit()        # internal commit
    db.refresh(log_entry)
    return log_entry
except Exception as exc:
    db.rollback()      # internal rollback
    logger.warning(...)
    return None        # non-fatal: swallows exception
```

Existing callers (VERIFIED): 11 admin router files, 44+ call sites — all call
`log_admin_audit()` with no `commit` keyword (default behavior). All call it AFTER their
respective domain service has already committed (separate commit chain). The `non-fatal` return
of `None` is acceptable in Phase 1–4 because the primary business mutation is already persisted.

### 2.5 `admin_dependencies.py` (VERIFIED FROM REPOSITORY)

File: `app/admin_dependencies.py` (166 lines).

`require_admin = Annotated[AdminUser, Depends(get_current_admin)]` — line 118.
`require_superadmin` — async function at lines 121–130: checks `admin.role != "superadmin"` → 403.
`AdminUser.role` is a string column; value `"superadmin"` is the gate. Service account
constructed by ADMIN_API_KEY path has `role="superadmin"` (line 75).

CSRF (`_validate_csrf`, lines 30–51): double-submit cookie (`subzone_csrf_token`) + Origin check.
Applied on `POST`, `PUT`, `PATCH`, `DELETE`. Activated inside `get_current_admin` (line 95).

### 2.6 Existing PostgreSQL Concurrency Test Infrastructure (VERIFIED FROM REPOSITORY)

File: `tests/test_luck_postgres_concurrency.py` (1360 lines, 54829 bytes).

Pattern:
- `pgserver` library (`import pgserver`) — spins up standalone PostgreSQL 16 in a temp dir.
- `pg_session_factory` fixture (module-scoped): creates a test DB, runs `Base.metadata.create_all`,
  installs 3 PostgreSQL triggers (immutable ledger enforcement).
- `sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)`.
- `ThreadPoolExecutor` + `as_completed` for concurrent workers; `threading.Event` for ordering.
- `rng_roll_override=1` for guaranteed wins in concurrency tests.
- Independent sessions per worker: each worker calls `with pg_session_factory() as s:`.

Phase 5 tests MUST use the same infrastructure pattern.

### 2.7 Customer API EGP Enforcement (VERIFIED FROM REPOSITORY)

`list_luck_events`: filters `status IN ('ACTIVE','EXHAUSTED','COMPLETED') AND currency='EGP'`.
`get_luck_event_detail`: returns 404 if `currency != 'EGP'`.
`play_luck_event`: enforces `currency == 'EGP'` at line 1395.

### 2.8 Reconciliation Service (VERIFIED FROM REPOSITORY)

File: `app/services/luck_reconciliation.py` (303 lines).
Multiple SQL statements: primary lookup + attempts bulk load + N per-attempt lookups
(CustomerTicket, WalletTransaction). No `db.commit()`, `db.rollback()`, `db.flush()`.
Purely read-only.

---

## 3. Existing Admin Architecture (VERIFIED)

| Component | Implementation | Phase 5 Reuse |
| :--- | :--- | :--- |
| Authentication | `get_current_admin` — cookie/API-key, `is_active` check | 100% reused |
| CSRF | `_validate_csrf` — double-submit cookie + Origin on POST/PATCH | Automatic |
| Superadmin gate | `require_superadmin` async dep — `admin.role != "superadmin"` → 403 | Reused |
| Rate limiting | `admin_api_rate_limiter` middleware in `app/main.py` | Automatic |
| Audit helper | `log_admin_audit()` — extended with `commit: bool = True` (D1) | Extended |

---

## 4. Service vs Router Invariant Ownership (Critical Clarification)

This table explicitly distinguishes what the domain service enforces vs what Phase 5 Admin
router must enforce, with exact repository evidence.

| Invariant | Authority | Repository Evidence | Phase 5 Enforcement |
| :--- | :--- | :--- | :--- |
| Terminal event cannot be configured | **LuckEventService** (Phase 3) | `luck_service.py` lines 401–404: `if event.status in TERMINAL_STATUSES: raise InvalidLuckEventStateError` | Delegate to service; no router duplication |
| `ticket_cost` immutable after attempts | **LuckEventService** (Phase 3) | `luck_service.py` lines 411–413: `if ticket_cost is not None and ticket_cost != event.ticket_cost: raise InvalidConfigurationError` | Delegate to service |
| `prize_amount` immutable after attempts | **LuckEventService** (Phase 3) | `luck_service.py` lines 414–415 | Delegate to service |
| `currency` immutable after attempts | **LuckEventService** (Phase 3) | `luck_service.py` lines 416–417 | Delegate to service |
| `win_probability_basis_points` immutable after attempts | **LuckEventService** (Phase 3) | `luck_service.py` lines 418–419 | Delegate to service |
| `budget_cap` increase-only after attempts | **LuckEventService** (Phase 3) | `luck_service.py` lines 421–430: less-than check + distributed_budget check | Delegate to service |
| `max_winners` increase-only after attempts | **LuckEventService** (Phase 3) | `luck_service.py` lines 433–442: less-than check + winners_count check | Delegate to service |
| `starts_at` immutable after attempts | **Phase 5 Admin Router only** | `luck_service.py` lines 491–492: applied unconditionally — no service guard | Admin router: check `has_attempts` under Rank 3 lock; reject if True and `starts_at` provided |
| `ends_at` extension-only after attempts | **Phase 5 Admin Router only** | `luck_service.py` lines 494–495: applied unconditionally — only `starts_at < ends_at` checked (line 499) | Admin router: if `has_attempts`, enforce `new > current AND new > now` |
| Budget solvency (`budget_cap >= prize_amount`) | **Database** | `chk_luck_event_budget_gte_prize` constraint — `app/models.py` line 1509 | No Phase 5 logic; DB enforces |
| Distributed budget non-negative | **Database** | `chk_luck_event_distributed_nonneg` — line 1510 | No Phase 5 logic |
| Winner capacity (`winners_count <= max_winners`) | **Database** | `chk_luck_event_winners_lte_max` — line 1514 | No Phase 5 logic |
| Attempt immutability (no UPDATE/DELETE) | **Database triggers + ORM events** | `models.py` lines 1654–1699; PostgreSQL trigger installed in test fixture | No Phase 5 logic |
| `is_win` non-null and parity constraint | **Database** | `nullable=False` line 1607; `chk_luck_attempt_win_prize_parity` line 1587–1591 | No Phase 5 logic |

**Key rule:** Phase 5 Admin router MUST NOT duplicate service logic. Where the service enforces
an invariant, the router delegates. The router adds only what the service does not enforce
(`starts_at`, `ends_at` after attempts).

---

## 5. Revision 4 Findings and Revision 5 Resolutions

| Revision 4 Issue | Revision 5 Resolution |
| :--- | :--- |
| Test 7 relied on play "usually" advancing `updated_at` | §23 Test 7: two scenarios. Scenario A uses `rng_roll_override=1` (guaranteed win); winning play deterministically mutates `distributed_budget` and `winners_count` → `updated_at` advances. Scenario B separate. |
| No explicit service-vs-router invariant table | §4: Full table with repository line evidence for every invariant. |
| D1 backward compatibility implicit | §27 D1: Explicit contract. Existing callers: `commit` not passed → `commit=True` → existing behavior. New regression test AF-D1 specified. |
| AF2 incorrectly implied PostgreSQL commit atomicity | §24 AF2: Labeled application failure-path test. Mocked `db.commit()` tests router error handling, not DB internals. |
| XID requirement in AF3 | §24 AF3: Removed. Invariant is same Session + single COMMIT. No DB diagnostic instrumentation. |
| Barrier/Event rule implicit | §22.1: Explicit rule documented. |
| "Zero deadlock possible" overstated | §22.2: Replaced with precise lock-order inversion statement. |
| `ends_at` semantics incomplete | §10: Full per-state specification. |
| `is_win` nullability not verified | §2.2: Verified non-null (models.py line 1607 + DB constraint). |
| Statistics optimizer claims speculative | §16: Removed. EXPLAIN (ANALYZE, BUFFERS) validation required. No thresholds. |

---

## 6. Scope

### New Files (Phase 5 Creates)
1. `app/admin/luck_events.py` — FastAPI Admin router
2. `admin-dashboard/src/lib/api/luckEvents.ts` — Typed API client
3. `admin-dashboard/src/app/(dashboard)/luck-events/page.tsx`
4. `admin-dashboard/src/app/(dashboard)/luck-events/[id]/page.tsx`
5. `admin-dashboard/src/components/luck-events/LuckEventForm.tsx`
6. `admin-dashboard/src/components/luck-events/LuckEventAttemptsTable.tsx`
7. `admin-dashboard/src/components/luck-events/LuckEventReconciliation.tsx`
8. `admin-dashboard/src/components/luck-events/LuckEventLifecycleActions.tsx`
9. `admin-dashboard/src/components/luck-events/LuckEventStatsCards.tsx`
10. `tests/test_luck_admin_api.py`
11. `tests/test_luck_admin_postgres_concurrency.py`

### Narrow Extensions
1. `app/main.py` — Mount `admin_luck_events_router` (2-line change)
2. `admin-dashboard/src/components/layout/AdminSidebar.tsx` — Add nav item
3. `app/services/admin_audit.py` — Add `commit: bool = True` parameter (D1, see §27)

### FORBIDDEN From Modification
`app/services/luck_service.py`, `app/services/wallet_service.py`,
`app/services/ticket_service.py`, `app/services/luck_reconciliation.py`,

### FORBIDDEN Operations (Phase 5 Governance Boundary)

Phase 5 must never directly:
- burn tickets or credit/debit wallets
- create wallet transactions or ticket transactions
- mutate customer balances
- create `LuckEventAttempt` records
- choose winners, re-roll RNG, or force wins/losses
- correct ledger drift or issue manual refunds
- modify customer play outcomes after the fact

Phase 5 is governance, observation, and lifecycle management only.
All financial mutations remain exclusively in Phase 1–3 domain services.

### FORBIDDEN From Modification (Code)
`app/services/luck_service.py`, `app/services/wallet_service.py`,
`app/services/ticket_service.py`, `app/services/luck_reconciliation.py`,
`app/services/luck_notifications.py`, `app/models.py`, `app/customer_api.py`,
migrations 0031–0034, all Phase 1–4 test files.

No new migration.

---

## 7. State Machine (VERIFIED FROM REPOSITORY)

`LuckEventService.update_status()` is the sole lifecycle authority (lines 317–372).
Admin API delegates all state mutations. No state logic in the Admin router.

```
[*] --> DRAFT      (POST /luck-events — Superadmin)

DRAFT    --> ACTIVE    (POST /activate — Superadmin)
DRAFT    --> ARCHIVED  (POST /archive — Superadmin, tombstone)

ACTIVE   --> PAUSED    (POST /pause — Any Active Admin, emergency brake)
ACTIVE   --> EXHAUSTED (Auto during play — system only)
ACTIVE   --> COMPLETED (POST /complete — Superadmin)
ACTIVE   --> ARCHIVED  (POST /archive — Superadmin)

PAUSED   --> ACTIVE    (POST /resume — Superadmin)
PAUSED   --> COMPLETED (POST /complete — Superadmin)
PAUSED   --> ARCHIVED  (POST /archive — Superadmin)

EXHAUSTED --> COMPLETED (POST /complete — Superadmin)
EXHAUSTED --> ARCHIVED  (POST /archive — Superadmin)

COMPLETED --> ARCHIVED  (POST /archive — Superadmin)

ARCHIVED --> [terminal — no transitions]
```

State machine VERIFIED from `luck_service.py` lines 354–365:
```python
allowed = {
    "DRAFT":     {"ACTIVE", "ARCHIVED"},
    "ACTIVE":    {"PAUSED", "EXHAUSTED", "COMPLETED", "ARCHIVED"},
    "PAUSED":    {"ACTIVE", "COMPLETED", "ARCHIVED"},
    "EXHAUSTED": {"COMPLETED", "ARCHIVED"},
    "COMPLETED": {"ARCHIVED"},
}
```

**PAUSED → ACTIVE verified** (PAUSED is in `allowed` and "ACTIVE" is in its set).

**Archive from DRAFT (tombstone):** No customer has ever seen a DRAFT event (customer API
filters it out). No reconciliation required (zero attempts). Terminal — cannot be restored.
Configuration forbidden after archival.

**COMPLETED vs ARCHIVED:**

| Dimension | COMPLETED | ARCHIVED |
| :--- | :--- | :--- |
| Customer discovery | Visible (historical) | Hidden (404) |
| Customer detail | Accessible, `is_playable: false` | 404 |
| Customer play | HTTP 400 (EVENT_COMPLETED) | HTTP 404 (EVENT_NOT_FOUND) |
| Admin list | Visible | Visible, read-only |
| Configuration edits | FORBIDDEN | FORBIDDEN |
| Historical attempts | Immutable, queryable | Immutable, queryable |

---

## 8. RBAC (VERIFIED + ARCHITECTURAL REQUIREMENTS)

Phase 5 uses `require_admin` and `require_superadmin` from `app/admin_dependencies.py`.
No new RBAC system is introduced.

**Create Draft = Superadmin only (Option A):**
VERIFIED: `create_event()` requires 5 non-nullable financial parameters with no safe defaults.
Standard Admin cannot supply financial values. Therefore Create Draft requires Superadmin.

**Pause = emergency brake:** Any active admin (Standard or Superadmin) may pause ACTIVE events.
This is a deliberate safety design: front-line operators must halt plays without escalation.

| Operation | Standard Admin | Superadmin | Enforcement |
| :--- | :---: | :---: | :--- |
| List events | YES | YES | `require_admin` |
| View event detail | YES | YES | `require_admin` |
| View attempts | YES | YES | `require_admin` |
| View statistics | YES | YES | `require_admin` |
| View reconciliation | YES | YES | `require_admin` |
| Create Draft | NO | YES | `require_superadmin` (Depends on async require_superadmin) |
| Edit presentation (name, desc, metadata) | YES | YES | `require_admin` + router allows Tier 3 |
| Edit financial fields | NO | YES | Router: `admin.role == "superadmin"` check before service |
| Extend ends_at | NO | YES | Router: `admin.role == "superadmin"` check |
| Activate | NO | YES | `require_superadmin` |
| Pause (emergency) | YES | YES | `require_admin` |
| Resume | NO | YES | `require_superadmin` |
| Complete | NO | YES | `require_superadmin` |
| Archive | NO | YES | `require_superadmin` |
| View rng_roll + threshold | NO (null) | YES | Backend role check |

All authorization is enforced at the backend. Frontend reflects rules for UX only.

---

## 9. Field Classification and Mutability

### Three-Tier Classification

**Tier 1 — Financial (Superadmin only):**
`ticket_cost`, `prize_amount`, `currency`, `win_probability_basis_points`, `budget_cap`,
`max_winners`

**Tier 2 — Operational / Time (Superadmin only for ends_at extension):**
`starts_at`, `ends_at`

**Tier 3 — Presentation (Any active admin):**
`name`, `description`, `metadata`

### Field Mutability Matrix

| Field | DRAFT | ACTIVE/PAUSED no-attempts | ACTIVE/PAUSED with-attempts | EXHAUSTED/COMPLETED/ARCHIVED |
| :--- | :---: | :---: | :---: | :---: |
| `name`, `description`, `metadata` | MUTABLE (any admin) | MUTABLE (any admin) | MUTABLE (any admin) | FORBIDDEN |
| `ticket_cost`, `prize_amount`, `currency`, `win_probability_basis_points` | MUTABLE (superadmin) | MUTABLE (superadmin) | IMMUTABLE (service) | FORBIDDEN |
| `budget_cap` | MUTABLE (superadmin) | MUTABLE (superadmin) | INCREASE ONLY (service) | FORBIDDEN |
| `max_winners` | MUTABLE (superadmin) | MUTABLE (superadmin) | INCREASE ONLY (service) | FORBIDDEN |
| `starts_at` | MUTABLE (superadmin) | MUTABLE (superadmin) | IMMUTABLE (router guard) | FORBIDDEN |
| `ends_at` | MUTABLE (superadmin) | MUTABLE (superadmin) | EXTEND ONLY (router guard) | FORBIDDEN |
| `distributed_budget`, `winners_count`, `is_exhausted` | READ-ONLY | READ-ONLY | READ-ONLY | READ-ONLY |

**FORBIDDEN** is enforced by `LuckEventService.update_event_configuration()` lines 401–404.
**IMMUTABLE (service)**: service enforces directly at lines 411–419.
**IMMUTABLE (router guard)**: Admin router checks `has_attempts` under Rank 3 lock.
**INCREASE ONLY (service)**: service enforces at lines 421–442.

---

## 10. Time Governance

### Authoritative Boundaries (MUST NOT BE MODIFIED)

| Layer | Semantics | Source |
| :--- | :--- | :--- |
| Customer `is_playable` | `starts_at <= now < ends_at` (half-open) | `_compute_is_playable()` in `customer_api.py` |
| `play()` boundary | Rejects if `now > ends_at` | `luck_service.py` line 578 |

Phase 5 MUST NOT modify either boundary.

### `ends_at` PATCH Semantics Per State

**DRAFT, no attempts:**
- Can be initially set: YES.
- Can be changed (extended or shortened): YES — no restriction.
- Must remain `> now`: NO — DRAFT events may have a future `ends_at` or past one with no
  operational impact (DRAFT is not playable). `starts_at < ends_at` required if both set.
- Must `starts_at < ends_at`: YES if both provided (enforced by service line 499).

**ACTIVE/PAUSED, no attempts:**
- Can be shortened: YES — no attempts exist, so no customer commitment was made.
- Can be extended: YES.
- Must `new_ends_at > now`: NO mandatory constraint here (shortening into the past is allowed
  for quick closure; use `POST /complete` for intentional termination instead, but shortening
  via PATCH is not blocked at no-attempt stage).
- `starts_at < ends_at`: YES (service enforces at line 499).

**ACTIVE/PAUSED, with attempts:**
- EXTEND ONLY: `new_ends_at > current_ends_at` — Admin router layer guard.
- Must be `> now`: `new_ends_at > utc_now()` — Admin router layer guard.
- Rationale: After customers have played, shortening `ends_at` into the past retroactively
  closes a window that was advertised as open, which is unfair.

**EXHAUSTED/COMPLETED/ARCHIVED:**
- Configuration FORBIDDEN. Service raises `InvalidLuckEventStateError` at lines 401–404.
- `ends_at` change rejected with HTTP 409 `INVALID_LUCK_EVENT_STATE`.

**PATCH never performs a lifecycle transition.**
If an admin wants to close an event, they use `POST /complete` or `POST /archive`.
`ends_at <= now` in a PATCH does not auto-complete the event.

### `starts_at` After First Attempt

Admin router enforces IMMUTABLE after first attempt. Domain service does not guard this.
Router check: under Rank 3 lock, if `has_attempts == True` and `starts_at` is in the request,
reject with HTTP 409 `IMMUTABLE_FIELD_CONFLICT`.

### Resume Time Window Check (ARCHITECTURAL REQUIREMENT)

Performed under Rank 3 lock in the lifecycle transaction:
- `now < ends_at`: Resume permitted.
- `now == ends_at`: Rejected — HTTP 409 `LUCK_EVENT_TIME_WINDOW_EXPIRED`. Customer boundary
  `is_playable` uses `now < ends_at`, so this moment is already expired for customers.
- `now > ends_at`: Rejected — HTTP 409 `LUCK_EVENT_TIME_WINDOW_EXPIRED`.

### Activate Time Window Check (ARCHITECTURAL REQUIREMENT)

`starts_at < ends_at` required. If `ends_at` set: `now < ends_at` required.
Future `starts_at` is acceptable — event activates to ACTIVE; customers see `is_playable=false`
until `now >= starts_at`.

---

## 11. Budget Governance

1. **Budget monotonicity (VERIFIED service-enforced):** `luck_service.py` lines 421–430.
   `new_cap >= current_cap` AND `new_cap >= distributed_budget`.
2. **Budget solvency (VERIFIED DB-enforced):** `chk_luck_event_budget_gte_prize` constraint.
3. **Winner capacity (VERIFIED service-enforced):** `luck_service.py` lines 433–442.
   `new_max >= current_max` AND `new_max >= winners_count`.
4. **Winner capacity DB guard:** `chk_luck_event_winners_lte_max` constraint.
5. **Exhaustion is terminal (Model B):** Increasing `budget_cap` on EXHAUSTED event is rejected
   by the terminal-status guard at lines 401–404. Rationale: EXHAUSTED is terminal; no re-run.
6. **`distributed_budget` is monotonically non-decreasing:** Only increased by winning plays
   (`luck_service.py` line 681). No decrease path exists in any Phase 1–3 service.
7. **Refunds:** No refund mechanism in Phase 1–3. Budget metric is utilization, not spend history.

---

## 12. Transaction Ownership

### 12.1 Logical and Physical COMMIT Owner

The Admin router is the **logical transaction owner** AND the **physical COMMIT executor**.
This requires D1 extension to `admin_audit.py` (§27).

```
Admin Router:
  BEGIN (implicit, session-scoped)
  --> get_event_for_update()       Rank 3 lock acquired
  --> validate expected_updated_at
  --> validate fields / permissions
  --> LuckEventService mutation    db.flush() only
  --> log_admin_audit(commit=False) db.flush() only
  --> db.commit()                  single COMMIT — Admin Router owns this
  --> return HTTP response

On failure:
  --> db.rollback()
  --> HTTP error response
```

### 12.2 Audit Failure Is Fatal for Phase 5

If `log_admin_audit(commit=False)` raises (D1 extension re-raises):
- Router catches the exception.
- Router calls `db.rollback()`.
- Event mutation reverted.
- HTTP 500 returned with safe message.
- No HTTP 200/201 with missing audit.

### 12.3 Same-State Path

`update_status()` same-state early return: no flush, no audit, no commit.
Session closed by `get_db()` generator without commit. Correct — no mutation occurred.

### 12.4 Phase 5 Endpoint Structure

```python
@router.patch("/{id}")
async def update_config(id: int, body: LuckEventUpdateRequest,
                        admin: require_superadmin, db: Session = Depends(get_db)):
    try:
        event = luck_service.get_event_for_update(id)    # Rank 3 lock
        # validate expected_updated_at, field permissions, mutability guards
        old_values = capture_old_values(event, body)
        luck_service.update_event_configuration(...)     # db.flush()
        diff = compute_diff(old_values, event)
        if diff:
            log_admin_audit(db, ..., commit=False)       # db.flush() only
            db.commit()                                  # single COMMIT
        # if no diff: no audit, no commit
        return build_response(event)
    except LuckEventConcurrentModificationError:
        db.rollback()
        raise HTTPException(409, headers={"X-Error-Code": "LUCK_EVENT_CONCURRENT_MODIFICATION"})
    except Exception:
        db.rollback()
        logger.error("luck_admin_mutation_failed ...")
        raise HTTPException(500, "An internal error occurred.")
```

---

## 13. Audit Architecture

### 13.1 Audit Action Taxonomy

| Action | Trigger | Details Shape |
| :--- | :--- | :--- |
| `LUCK_EVENT_CREATED` | POST / | Full initial configuration snapshot |
| `LUCK_EVENT_UPDATED` | PATCH /{id} (diff non-empty) | `changed_fields` diff |
| `LUCK_EVENT_ACTIVATED` | POST /{id}/activate | `{old_status, new_status, reconciliation_checked: true}` |
| `LUCK_EVENT_PAUSED` | POST /{id}/pause | `{old_status, new_status}` |
| `LUCK_EVENT_RESUMED` | POST /{id}/resume | `{old_status, new_status, reconciliation_checked: true}` |
| `LUCK_EVENT_COMPLETED` | POST /{id}/complete | `{old_status, new_status}` |
| `LUCK_EVENT_ARCHIVED` | POST /{id}/archive | `{old_status, new_status, reconciliation_bypassed?, reconciliation_valid?, reconciliation_error_count?}` |

### 13.2 Canonical Diff Format

```json
{
  "changed_fields": {
    "budget_cap": {"old": "5000.00", "new": "7500.00"},
    "ends_at":    {"old": "2026-04-15T00:00:00+00:00", "new": "2026-04-20T00:00:00+00:00"},
    "name":       {"old": "Eid Draw", "new": "Eid Draw Extended"}
  }
}
```

Rules:
- Only changed fields included. Empty diff → no `LUCK_EVENT_UPDATED` emitted.
- `Decimal`: `str(value.quantize(Decimal("0.01")))`.
- `datetime`: UTC ISO-8601 with explicit `+00:00`.
- `None`: JSON `null`. Integer: JSON integer. Boolean: `true`/`false`.
- Old/new captured from domain objects before and after `db.flush()`.
- No customer PII, no raw exceptions, no stack traces, no secrets.

### 13.3 Complete/Archive with Reconciliation Bypass

`POST /archive` audit details when reconciliation bypassed:
```json
{"old_status": "ACTIVE", "new_status": "ARCHIVED",
 "reconciliation_bypassed": true, "reconciliation_valid": false, "reconciliation_error_count": 2}
```
No customer PII, no raw error strings, no attempt IDs.

### 13.4 Idempotent Suppression

Same-state lifecycle calls: HTTP 200, zero mutations, zero audit.

---

## 14. Optimistic Concurrency (`expected_updated_at`)

### 14.1 `updated_at` Advancement (VERIFIED FROM REPOSITORY)

| Mutation | Advances `updated_at`? | Evidence |
| :--- | :--- | :--- |
| Status change (non-same-state) | YES | `event.status = new_status; db.flush()` — column dirty |
| Configuration change (any field) | YES | Any `event.X = value; db.flush()` — column dirty |
| Metadata-only change | YES | `event.metadata_ = metadata; db.flush()` — column dirty |
| Same-state lifecycle call | NO | No ORM dirty, no flush (lines 335–336) |
| **Winning play** (`distributed_budget +=`) | **YES** | `luck_service.py` lines 681–682 dirty `distributed_budget` and `winners_count`; subsequent `db.flush()` triggers `onupdate=utc_now` |
| **Losing play** | **NO** | No `LuckEvent` column dirtied on a loss; only `LuckEventAttempt` inserted |
| Raw SQL bypass | NO | `onupdate=utc_now` is application-side only |

**This is the critical finding for Test 7.** Only guaranteed wins advance `updated_at` via play.

### 14.2 Token Semantics

- **REQUIRED** in every `PATCH /{id}` request. HTTP 422 if omitted.
- UTC-normalized microsecond equality check: `_ensure_utc(expected) != _ensure_utc(event.updated_at)` → reject.
- Check performed under Rank 3 lock — no TOCTOU gap.
- Stale: HTTP 409, `X-Error-Code: LUCK_EVENT_CONCURRENT_MODIFICATION`.
- Lifecycle endpoints: do NOT require `expected_updated_at`.

---

## 15. Reconciliation

### 15.1 Diagnostic GET /{id}/reconciliation

- No Rank 3 lock.
- READ COMMITTED isolation — each SQL statement sees its own committed snapshot.
- `reconcile_event()` executes multiple SQL statements (VERIFIED: primary lookup,
  attempts bulk load, N per-attempt CustomerTicket lookups, N WalletTransaction lookups).
- **Not a single point-in-time snapshot.** Concurrent plays committing between statements
  may cause individual statements to see different states.
- Zero mutations, zero commits (VERIFIED).
- Diagnostic only. `is_valid: true` is a good-faith check, not a cryptographic proof.

### 15.2 Lifecycle Gating (activate / resume)

- Under Rank 3 lock, inside the lifecycle transaction (same `db` session).
- No customer play can acquire Rank 3 during reconciliation.
- Attempt records are immutable after insert (DB trigger enforced) — per-row ticket/wallet
  checks are stable under the Rank 3 lock.
- Failure → rollback → HTTP 409 `RECONCILIATION_FAILED`.

### 15.3 Complete / Archive Not Blocked

`POST /complete` and `POST /archive` do NOT gate on reconciliation. Containment tools must
remain available even when drift is detected. Audit records `reconciliation_bypassed: true`.

### 15.4 Reconciliation Does Not Mutate

VERIFIED: no `db.add()`, `db.flush()`, `db.commit()`, `db.rollback()`, no lock acquisitions.

---

## 16. Statistics

### 16.1 `is_win` Semantics (VERIFIED FROM REPOSITORY)

`LuckEventAttempt.is_win: Mapped[bool] = mapped_column(Boolean, nullable=False)` — line 1607.
**`is_win` is guaranteed non-null.** DB constraint `chk_luck_attempt_win_prize_parity`
additionally enforces the parity invariant. ORM trigger blocks any UPDATE.

Statistics query can unconditionally use `is_win = TRUE` / `is_win = FALSE` with no NULL handling.

### 16.2 Single Aggregate Query

```sql
SELECT
    COUNT(id)                                      AS total_attempts,
    COUNT(DISTINCT customer_id)                    AS unique_players,
    COUNT(CASE WHEN is_win = TRUE THEN 1 END)      AS winning_attempts,
    COUNT(CASE WHEN is_win = FALSE THEN 1 END)     AS losing_attempts,
    COALESCE(SUM(tickets_burned), 0)               AS total_tickets_burned,
    COALESCE(SUM(prize_credited), 0.00)            AS total_prize_credited,
    COALESCE(SUM(probability_bps_snapshot), 0)     AS sum_prob_bps_snapshot
FROM luck_event_attempts
WHERE event_id = :event_id;
```

Zero N+1. Single DB round-trip. Covered by index `ix_luck_event_attempts_event_id`.
The implementation must use this index. The actual query plan must be validated with
`EXPLAIN (ANALYZE, BUFFERS)` against representative production-scale data before deployment.
No performance thresholds are pre-defined in this architecture.

### 16.3 Historical `expected_win_rate` (VERIFIED DESIGN)

`probability_bps_snapshot` field confirmed (models.py line 1602, luck_service.py line 700).
`expected_win_rate` uses the **historical aggregate snapshot**, not the current event config:

```
expected_win_rate = SUM(probability_bps_snapshot) / COUNT(*) / 100.0
```

Zero attempts: `expected_win_rate = null`.

**Why not current config?** Current `win_probability_basis_points` represents what future plays
would experience. Historical snapshot represents what customers actually experienced.

### 16.4 `budget_burn_rate`

```
budget_burn_rate = event.distributed_budget / event.budget_cap * 100.0
```

Source: `event.distributed_budget` — counter maintained by `play()` (line 681).
Monotonically non-decreasing. `budget_cap > 0` guaranteed by DB constraint. Safe division.
Current event-state metric (utilization), not a pure attempt-derived metric.

### 16.5 Response Schema and Field Definitions

```json
{
  "event_id": 1,
  "total_attempts": 100,
  "unique_players": 42,
  "winning_attempts": 5,
  "losing_attempts": 95,
  "total_tickets_burned": 500,
  "total_prize_credited": "1250.00",
  "actual_win_rate": 5.0000,
  "expected_win_rate": 10.0000,
  "budget_burn_rate": 25.00,
  "winner_capacity_utilization": 25.00
}
```

| Field | Formula | Zero-attempt | Null when |
| :--- | :--- | :--- | :--- |
| `total_attempts` | COUNT(id) | 0 | — |
| `winning_attempts` | COUNT(is_win=TRUE) | 0 | — |
| `losing_attempts` | COUNT(is_win=FALSE) | 0 | — |
| `unique_players` | COUNT(DISTINCT customer_id) | 0 | — |
| `total_tickets_burned` | SUM(tickets_burned) | 0 | — |
| `total_prize_credited` | SUM(prize_credited) | "0.00" | — |
| `actual_win_rate` | winning / total * 100 | null | total == 0 |
| `expected_win_rate` | SUM(prob_bps_snapshot) / total / 100 | null | total == 0 |
| `budget_burn_rate` | distributed_budget / budget_cap * 100 | 0.00 | — |
| `winner_capacity_utilization` | winners_count / max_winners * 100 | 0.00 or null | max_winners IS NULL |

---

## 17. Attempt Administration

`GET /{id}/attempts` — Auth: `require_admin`. Paginated (`page_size` max 100).
Filters: `is_win: bool | None`, `customer_id: int | None`.

Response item:
```json
{
  "id": 142, "attempt_id": "...", "customer_id": 901,
  "is_win": true, "prize_credited": "250.00", "tickets_burned": 10,
  "currency": "EGP",
  "rng_roll": null, "threshold": null,
  "ticket_id": 881, "wallet_tx_id": 1052,
  "created_at": "2026-04-11T15:22:04+00:00"
}
```

`rng_roll` and `threshold`: null for Standard Admins; actual values for Superadmins.
Backend role check only — no query parameter can elevate privilege.
`customer_id`: integer FK only. No PII joins.

---

## 18. API Contract

All endpoints on `/api/v1/admin/luck-events`.

### GET /
Auth: `require_admin`. Query: `page`, `page_size` (max 100), `status`, `search` (max 128 chars).

### POST /
Auth: `require_superadmin`. CSRF required. Forces `status="DRAFT"`. No `initial_status` in schema.
All financial fields mandatory. Currency must be "EGP". Audit: `LUCK_EVENT_CREATED`.

### GET /{id}
Auth: `require_admin`. Returns event + computed `remaining_budget`, `remaining_capacity`, `has_attempts`.

### PATCH /{id}
Auth: `require_admin` (Tier 3) / `require_superadmin` (Tier 1, Tier 2). CSRF required.
`expected_updated_at` REQUIRED. Under Rank 3 lock: validate token, check `has_attempts`,
check mutability, mutate, flush, audit flush, commit.

### POST /{id}/activate
Auth: `require_superadmin`. CSRF. Preconditions: currency EGP, time window, reconciliation gate.

### POST /{id}/pause
Auth: `require_admin`. CSRF. No reconciliation. Emergency brake.

### POST /{id}/resume
Auth: `require_superadmin`. CSRF. Time window + reconciliation gate.

### POST /{id}/complete
Auth: `require_superadmin`. CSRF. No reconciliation gate.

### POST /{id}/archive
Auth: `require_superadmin`. CSRF. No reconciliation gate.

### GET /{id}/attempts
Auth: `require_admin`. Paginated.

### GET /{id}/statistics
Auth: `require_admin`. Single aggregate query.

### GET /{id}/reconciliation
Auth: `require_admin`. Read-only diagnostic, no lock.

---

## 19. Error Contract

| Condition | HTTP | X-Error-Code | Transaction |
| :--- | :---: | :--- | :--- |
| Event not found | 404 | `LUCK_EVENT_NOT_FOUND` | No mutation |
| Unauthenticated | 401 | `UNAUTHORIZED` | No mutation |
| Insufficient role | 403 | `FORBIDDEN` | No mutation |
| Missing/invalid CSRF | 403 | `CSRF_INVALID` | No mutation |
| Invalid state transition | 409 | `INVALID_LUCK_EVENT_STATE` | Rollback |
| Stale optimistic token | 409 | `LUCK_EVENT_CONCURRENT_MODIFICATION` | Rollback |
| Immutable field | 409 | `IMMUTABLE_FIELD_CONFLICT` | Rollback |
| Time window expired (resume) | 409 | `LUCK_EVENT_TIME_WINDOW_EXPIRED` | Rollback |
| Reconciliation failure | 409 | `RECONCILIATION_FAILED` | Rollback |
| Invalid currency | 422 | `UNSUPPORTED_CURRENCY` | No mutation |
| Invalid configuration | 422 | `INVALID_LUCK_EVENT_CONFIGURATION` | Rollback |
| `expected_updated_at` omitted | 422 | (Pydantic field required) | No mutation |
| Audit persistence failure | 500 | `INTERNAL_ERROR` | Rollback |
| DB constraint violation | 500 | `INTERNAL_ERROR` | Rollback |
| Unexpected server error | 500 | `INTERNAL_ERROR` | Rollback |

No raw PostgreSQL errors. No exception details in HTTP responses. HTTP 500 body is always safe.

---

## 20. Security

| Threat | Risk | Mitigation | Status |
| :--- | :--- | :--- | :--- |
| Unauthenticated access | Critical | `get_current_admin` — session/API key, `is_active` | VERIFIED |
| Standard Admin activates | Critical | `require_superadmin` on activate/resume/complete/archive/create | ARCH. REQUIREMENT |
| CSRF | High | `_validate_csrf` double-submit + Origin | VERIFIED |
| Create → Active bypass | Critical | No `initial_status` in schema; hardcoded DRAFT | ARCH. REQUIREMENT |
| Mass assignment | High | `model_config = ConfigDict(extra="forbid")` on request schemas | ARCH. REQUIREMENT |
| IDOR | Medium | Event lookup under Rank 3 lock; 404 on not-found | ARCH. REQUIREMENT |
| Stale PATCH overwrite | High | `expected_updated_at` required; checked under Rank 3 lock | ARCH. REQUIREMENT |
| RNG privilege escalation | Medium | Backend role gate; query params ignored | ARCH. REQUIREMENT |
| PII exposure | Medium | `customer_id` int FK only; no PII joins | ARCH. REQUIREMENT |
| Silent audit failure | Critical | D1 re-raises; router → HTTP 500; rollback | IMPL. DEPENDENCY (D1) |
| Financial immutability bypass | Critical | Service enforces after attempts; router guards `starts_at`/`ends_at` | VERIFIED + ARCH. REQUIREMENT |
| Audit bypass | High | Flush-then-commit pattern; no commit without audit flush | ARCH. REQUIREMENT |
| Direct endpoint access | Applicable | All auth/CSRF/RBAC at backend, independent of dashboard | VERIFIED |
| Pagination abuse | Low | `page_size` capped at 100 via Pydantic `le=100` | ARCH. REQUIREMENT |

---

## 21. Dashboard Architecture

### List Page
Status pills: ALL, DRAFT, ACTIVE, PAUSED, EXHAUSTED, COMPLETED, ARCHIVED. Search. Pagination.
"Create Luck Event" visible to Superadmin only.

### Detail Page
Five tabs: Overview, Attempts, Statistics, Reconciliation, Audit History.
`updated_at` token from every GET response, sent with every PATCH.

### Dashboard Error Handling

| Response | Dashboard Behavior |
| :--- | :--- |
| 409 `LUCK_EVENT_CONCURRENT_MODIFICATION` | Alert user; refresh event; DO NOT auto-overwrite unsaved changes |
| 409 `INVALID_LUCK_EVENT_STATE` | Refresh event; update displayed status |
| 409 `RECONCILIATION_FAILED` | Show reconciliation report; suggest investigation |
| 422 | Show field-level errors |
| 403 | Show role explanation; disable action |
| 500 | "Something went wrong" — no raw details; offer retry |

Dashboard is NOT a security boundary.

---

## 22. Concurrency Model

### 22.1 Synchronization Primitive Rule (Explicit)

**`threading.Event` (required when):**
The expected final result depends on which worker acquires the lock first or which operation
commits first. Required for:
- Admin-first vs customer-first race.
- Stale-token/optimistic concurrency tests.
- Reconciliation gating race.
- Mutation-vs-play race with deterministic outcome.

**`threading.Barrier` (allowed only when):**
The expected final result is **identical regardless of which worker acquires the lock first**.
Allowed for: N simultaneous same-state lifecycle calls where all workers must converge to
HTTP 200 and exactly one audit is emitted (order is irrelevant to correctness).

**`time.sleep` (forbidden):** Never used for synchronization ordering in Phase 5 concurrency tests.

### 22.2 Lock-Order Inversion Statement (Precise)

> Phase 5 Admin operations acquire only the Rank 3 LuckEvent lock and never acquire Rank 8
> (CustomerTicketBalance) or Rank 9 (UserWallet). Customer play acquires Rank 3 before Rank 8
> and Rank 9. Therefore Phase 5 does not introduce a lock-order inversion between Admin
> operations and Customer play.

This claim is limited to the interactions between Phase 5 Admin operations and Customer play.
It does not constitute a universal PostgreSQL deadlock guarantee.

### 22.3 Lock Hierarchy

```
Admin operations: Rank 3 only
Customer play:    Rank 3 --> Rank 8 --> Rank 9
```

Phase 5 never acquires Rank 8 or Rank 9.

---

## 23. Deterministic Concurrency Test Matrix

All Phase 5 concurrency tests use:
- `pgserver` — standalone PostgreSQL 16 (same infrastructure as `test_luck_postgres_concurrency.py`).
- Module-scoped `pg_session_factory` fixture with all 3 DB triggers installed.
- Independent `Session` per worker (`with pg_session_factory() as s:`).
- `threading.Event` for ordering-sensitive tests.
- `threading.Barrier` only for order-independent idempotency tests.
- `rng_roll_override=1` for guaranteed wins.
- Zero `time.sleep()`.

---

### Test 1: Admin-first pause vs customer play

**Initial State:** Event ACTIVE, customer has tickets, budget sufficient.
**Worker A:** Admin. **Worker B:** Customer (via `LuckEventService.play()`).
**Synchronization:** `a_locked`, `b_attempted`, `a_done` (all `threading.Event`).

| Step | Worker A (Admin) | Worker B (Customer) |
| :--- | :--- | :--- |
| 1 | `get_event_for_update(id)` → Rank 3 acquired | — |
| 2 | `a_locked.set()` | — |
| 3 | `b_attempted.wait()` | `a_locked.wait()` |
| 4 | — | `play()` → Rank 3 blocked |
| 5 | — | `b_attempted.set()` (while blocked) |
| 6 | `update_status(PAUSED)` + flush | — |
| 7 | audit flush + `db.commit()` → Rank 3 released; `a_done.set()` | — |
| 8 | — | Rank 3 acquired; sees PAUSED → `LuckEventNotActiveError` → rollback |

**No deadlock:** B sets `b_attempted` while blocked on Rank 3. A waits only for `b_attempted`,
then commits. B unblocks after A commits. Linear dependency, no cycle.
**Commit Order:** Admin first.
**Expected HTTP:** Admin 200 (PAUSED). Customer 400 (`LuckEventNotActiveError`).
**Expected Final State:** `status='PAUSED'`. Zero attempts. Ticket balance unchanged.
**Expected Audit:** 1 x `LUCK_EVENT_PAUSED`.
**Financial Invariants:** `distributed_budget` unchanged.

---

### Test 2: Customer-first play vs admin pause

**Initial State:** Event ACTIVE.
**Synchronization:** `c_committed`, `a_done` (sequential, no blocking).

**Sequence:** Customer worker: `svc.play(...)` → `s.commit()` (caller-managed; service never commits) → `c_committed.set()`.
Admin worker: `c_committed.wait()` → `get_event_for_update()` → `update_status(PAUSED)` → `s.commit()`.

**Expected HTTP:** Customer 200. Admin 200.
**Expected Final State:** 1 attempt. `status='PAUSED'`.
**Expected Audit:** 1 x `LUCK_EVENT_PAUSED`.

---

### Test 3: Admin-first budget increase vs customer play

**Initial State:** `budget_cap=1000`, `distributed_budget=900`, `prize_amount=100`. `rng_roll_override=1`.
**Synchronization:** `a_committed` (sequential).

Admin worker: acquires Rank 3, `update_event_configuration(budget_cap=2000)` → flush → `s.commit()`, then `a_committed.set()`.
Customer worker: `a_committed.wait()` → `svc.play(rng_roll_override=1)` → wins → `distributed_budget=1000` → `s.commit()` (caller-managed; service never commits).

**Expected Final State:** `budget_cap=2000`, `distributed_budget=1000`. 1 attempt (win).
**Financial Invariants:** `distributed_budget(1000) <= budget_cap(2000)`. DB constraint holds.

---

### Test 4: Customer-first budget exhaustion vs admin budget-cap increase

**Initial State:** `budget_cap=1000`, `distributed_budget=900`, `prize_amount=100`. `rng_roll_override=1`.
**Synchronization:** `c_exhausted`.

**Test 4 scope:** Tests terminal-state protection, NOT the first-play-vs-configuration race.
(The first-play vs financial-configuration race is serialized by the Rank 3 lock; covered sequentially
by Test 7 Scenario B and Test 8.)

Customer worker: `svc.play(rng_roll_override=1)` → wins → `distributed_budget=1000` → EXHAUSTED;
`s.commit()` (caller-managed) → `c_exhausted.set()`.
Admin worker: `c_exhausted.wait()` → `update_event_configuration(budget_cap=2000)` → sees `status=EXHAUSTED`
→ `InvalidLuckEventStateError` (terminal guard, `luck_service.py` lines 401–404) → HTTP 409.

**Expected Final State:** `status='EXHAUSTED'`, `budget_cap=1000`.
**Expected Audit:** 0 (Admin rejected).

---

### Test 5: Admin-first max-winners increase vs customer play

**Initial State:** `max_winners=5`, `winners_count=4`. `rng_roll_override=1`.
**Synchronization:** `a_committed`.

Admin worker: `max_winners=10`, `s.commit()`. Customer worker: `svc.play(rng_roll_override=1)`
→ wins → `winners_count=5 < 10` → ACTIVE continues → `s.commit()` (caller-managed).

**Expected Final State:** `max_winners=10`, `winners_count=5`, `status='ACTIVE'`. 1 win.

---

### Test 6: Customer-first winner-cap exhaustion vs admin max-winners increase

**Initial State:** `max_winners=5`, `winners_count=4`. `rng_roll_override=1`.
**Synchronization:** `c_exhausted`.

Customer worker: `svc.play(rng_roll_override=1)` → wins → `winners_count=5 == max_winners` → EXHAUSTED;
`s.commit()` (caller-managed) → `c_exhausted.set()`.
Admin worker: `c_exhausted.wait()` → `update_event_configuration(max_winners=10)` → terminal guard → HTTP 409.

**Expected Final State:** `status='EXHAUSTED'`, `max_winners=5`.

---

### Test 7: Stale-token from winning play vs Admin PATCH (two scenarios)

**Purpose:** Explicitly separate stale-token protection from has-attempts immutability.

---

#### Scenario A — Stale token caused by guaranteed winning play

**Why a winning play guarantees `updated_at` advancement (VERIFIED):**
`LuckEventService.play()` on a win executes inside a savepoint:
`event.distributed_budget += event.prize_amount` (line 681) and
`event.winners_count += 1` (line 682) dirty the ORM `LuckEvent` object.
The subsequent `db.flush()` (line 710) issues an UPDATE on `luck_events`, which
triggers SQLAlchemy's `onupdate=utc_now` callable (models.py line 1542),
advancing `updated_at` to a new value `T1 > T0`.
A losing play does NOT mutate any `LuckEvent` column — `updated_at` does NOT advance on a loss.
Therefore, using `rng_roll_override=1` (guaranteed win) is the only deterministic approach.

**Initial State:** Event ACTIVE, `has_attempts=False`. Customer has tickets. Budget sufficient.
Capture `T0 = event.updated_at` from setup session.

**Synchronization Events:** `c_locked`, `a_request_started`, `c_committed`, `a_finished`.

| Step | Worker A (Admin) | Worker B (Customer) |
| :--- | :--- | :--- |
| 1 | — | BEGIN; `get_event_for_update(id)` → Rank 3 acquired |
| 2 | — | `c_locked.set()` |
| 3 | `c_locked.wait()` | — |
| 4 | `a_request_started.set()` | `a_request_started.wait()` |
| 5 | PATCH /{id}: `get_event_for_update(id)` → **BLOCKS on Rank 3** | — |
| 6 | — | `play(rng_roll_override=1)` → win: `distributed_budget +=`, `winners_count +=` |
| 7 | — | `db.commit()` → Rank 3 released; `updated_at` advanced to T1 |
| 8 | — | `c_committed.set()` |
| 9 | Rank 3 acquired; `expected_updated_at=T0` vs `event.updated_at=T1` → STALE → rollback | — |
| 10 | `a_finished.set()` | — |

**No deadlock:** B signals `a_request_started` before Admin can block on Rank 3 (A waits for B's
signal, then immediately attempts the lock). B signals `c_committed` after committing. A unblocks
and is rejected. Linear: B→A dependency only.

**Commit Order:** Customer commits first.
**Expected HTTP:** Customer 200 (win). Admin 409 `LUCK_EVENT_CONCURRENT_MODIFICATION`.
**Expected Final State:** `ticket_cost` unchanged (Admin rejected). 1 win attempt. `updated_at=T1 > T0`.
**Expected Audit:** 0 x `LUCK_EVENT_UPDATED`.

**Post-test assertion (in test body):**
```python
with pg_session_factory() as s:
    event = s.get(LuckEvent, eid)
    assert event.updated_at > T0  # guaranteed by winning play mutation
```

---

#### Scenario B — True `has_attempts` field immutability

**Purpose:** After first attempt committed, Admin re-reads event and obtains correct token.
Admin submits financial change with the current `updated_at`. Router checks `has_attempts`:
rejects with HTTP 409 `IMMUTABLE_FIELD_CONFLICT` (not a stale-token error).

**Sequence (sequential — no concurrency needed):**
1. Customer plays (`rng_roll_override=1`), commits. `has_attempts=True`.
2. Admin re-reads event: `GET /{id}` → obtains `updated_at=T1`.
3. Admin PATCH with `expected_updated_at=T1` + `ticket_cost=99`.
4. Router: Rank 3 acquired; `T1 == event.updated_at` → token valid.
5. Router: `has_attempts=True` + `starts_at` not requested → `ticket_cost` passed to service.
6. Service: `ticket_cost != current` → `InvalidConfigurationError` → HTTP 409 `IMMUTABLE_FIELD_CONFLICT`.
7. ROLLBACK.

**Note:** `ticket_cost` immutability after attempts is **service-enforced** (§4). The router
need not check it separately; passing it to the service is sufficient — the service will reject.
The router DOES need to check `starts_at` separately (§4, §10).

**Expected HTTP:** Admin 409 `IMMUTABLE_FIELD_CONFLICT`.
**Expected Audit:** 0 x `LUCK_EVENT_UPDATED`.
**Expected Final State:** `ticket_cost` unchanged.

---

### Test 8: Admin-first financial edit vs first customer play

**Initial State:** Event ACTIVE, `has_attempts=False`, `ticket_cost=5`. `rng_roll_override=1`.
**Synchronization:** `a_committed`.

Admin: PATCH `ticket_cost=10`, commits. `a_committed.set()`.
Customer: `a_committed.wait()` → play → burns 10 tickets (sees `ticket_cost=10`).

**Expected Final State:** 1 attempt with `tickets_burned=10`. `ticket_cost=10`.
**Expected Audit:** 1 x `LUCK_EVENT_UPDATED`.

---

### Test 9: Two admins pause simultaneously (idempotency)

**Initial State:** Event ACTIVE.
**Synchronization:** `a_locked` (`threading.Event`).

Admin A: `get_event_for_update(id)` → Rank 3; `a_locked.set()`. Updates PAUSED; audit flush; commit.
Admin B: `a_locked.wait()` → Rank 3 (blocks); acquires after A commits → sees PAUSED (same-state)
→ no flush, no audit, no commit → HTTP 200.

**Expected HTTP:** Both 200.
**Expected Audit:** Exactly 1 x `LUCK_EVENT_PAUSED`.
**Expected Final State:** `status='PAUSED'`.

---

### Test 10: Two admins concurrent PATCH — stale token

**Initial State:** Event DRAFT. Both read `updated_at=T0`.
**Synchronization:** `a_locked`.

Admin A: Rank 3; `T0==T0` → valid; `name='Draw A'`; flush → `updated_at=T1`; audit flush; commit.
Admin B: Rank 3 (blocked); acquires; `T0 != T1` → HTTP 409 `LUCK_EVENT_CONCURRENT_MODIFICATION`.

**Expected:** A wins. `name='Draw A'`. B gets 409. Exactly 1 `LUCK_EVENT_UPDATED`.

---

### Test 11: Activate vs reconciliation failure gate

**Initial State:** Event DRAFT. Drift injected via direct SQL (bypassing service).
POST /activate → Rank 3 → reconciliation fails → rollback → HTTP 409 `RECONCILIATION_FAILED`.

**Expected Final State:** `status='DRAFT'`. Zero `LUCK_EVENT_ACTIVATED`.

---

### Test 12: Resume vs reconciliation failure gate

Same as Test 11 but from PAUSED status. POST /resume → reconciliation fails → stays PAUSED.

---

### Test 13: Archive vs pending notification (disjoint lock domains)

**Initial State:** Customer won. Notification `status='PENDING'`.
**Synchronization:** `a_committed`.

Admin: POST /archive → Rank 3 → `status='ARCHIVED'` → commit → `a_committed.set()`.
Notification worker: `a_committed.wait()` → claims notification (locks notification row)
→ sends Telegram → `status='SENT'` → commits.

Lock domains are disjoint. No blocking between Admin and Notification worker.
**Expected:** Event ARCHIVED. Notification delivered. Prize in wallet (committed at play time).
Archival does NOT cancel outbox notifications.

---

### Test 14: Complete vs competing lifecycle (Complete wins)

**Initial State:** Event PAUSED.
**Synchronization:** `b_locked`.

Admin B: `get_event_for_update(id)` → Rank 3; `b_locked.set()`. PAUSED→COMPLETED; commit.
Admin A: `b_locked.wait()` → POST /resume → Rank 3 (blocked); acquires; COMPLETED→ACTIVE →
`InvalidLuckEventStateError` → HTTP 409 `INVALID_LUCK_EVENT_STATE`.

**Expected Final State:** `status='COMPLETED'`. 1 `LUCK_EVENT_COMPLETED`. 0 `LUCK_EVENT_RESUMED`.

---

### Test 15: Resume vs complete (both succeed sequentially)

**Initial State:** Event PAUSED.
**Synchronization:** `a_committed`.

Admin A: PAUSED→ACTIVE; commit; `a_committed.set()`.
Admin B: `a_committed.wait()` → ACTIVE→COMPLETED; commit.

**Expected Final State:** `status='COMPLETED'`. 1 `LUCK_EVENT_RESUMED` + 1 `LUCK_EVENT_COMPLETED`.

---

### Test 16: Repeated same-state lifecycle commands (idempotency stress)

**Initial State:** Event PAUSED.
**Synchronization:** `threading.Barrier(5)` — all 5 workers arrive simultaneously.

Barrier allowed here: expected outcome (HTTP 200, zero audit) is identical regardless of which
worker acquires Rank 3 first. All workers serialize on Rank 3 and each sees PAUSED (same-state).

5 workers: `barrier.wait()` → POST /pause → serialized → same-state → no flush, no audit → HTTP 200.

**Expected HTTP:** All 5: 200.
**Expected Audit:** 0 `LUCK_EVENT_PAUSED`. Zero `IntegrityError`.

---

## 24. Audit Failure Tests

### AF1: Audit flush failure → event mutation rolled back, HTTP 500

**Label:** Application failure-path test (mocked).

**Setup:** Mock `log_admin_audit(commit=False)` to raise `SQLAlchemyError` during `db.flush()`.

**Sequence:**
1. Admin PATCH: Rank 3 acquired; `update_event_configuration()` → `db.flush()` (event staged).
2. `log_admin_audit(commit=False)` → `db.flush()` raises `SQLAlchemyError`.
3. D1 extension re-raises. Router catches; `db.rollback()` → event mutation reverted.
4. Router: HTTP 500 (`INTERNAL_ERROR`). Body contains no raw SQL or exception detail.

**Expected Final State:** Event unchanged. Zero `LUCK_EVENT_UPDATED` audit records.

---

### AF2: `db.commit()` failure → event and audit not persisted, HTTP 500

**Label:** Application failure-path test (mocked). Tests router error handling, NOT PostgreSQL
commit atomicity.

**Setup:** Mock `db.commit()` in the Admin router to raise `OperationalError`.

**Sequence:**
1. Admin PATCH: Rank 3 acquired; `update_event_configuration()` → `db.flush()`.
2. `log_admin_audit(commit=False)` → `db.flush()`.
3. Router: `db.commit()` → raises `OperationalError`.
4. Router: exception handler calls `db.rollback()`.
5. Router: HTTP 500.

**What this test verifies:** The router's `except` block correctly handles commit failure.
It does NOT verify PostgreSQL COMMIT atomicity — that is a database guarantee, not an
application property under test.

**Expected Final State (in the mock context):** Both mutations appear rolled back from the
test's perspective due to the mock. The rollback call is verified in the test.

---

### AF3: Successful atomic transaction

**Label:** Happy-path atomicity verification.

**Sequence:**
1. Admin PATCH: Rank 3 acquired; `update_event_configuration()` → `db.flush()`.
2. `log_admin_audit(commit=False)` → `db.flush()`.
3. Router: `db.commit()` → succeeds.
4. HTTP 200/201.

**What to verify:**
- Same `Session` object is used for domain flush, audit flush, and commit.
- After commit: event record updated in DB. Audit record inserted in DB.
- Both are now visible in a separate read-only session.
- No PostgreSQL XID comparison required. Session identity is the architectural invariant.

---

### AF-D1: D1 Backward Compatibility Regression Test

**Label:** Unit test for `log_admin_audit()` helper.

**Purpose:** Verify that D1 extension does not break existing Phase 1–4 callers.

Three sub-cases:

**AF-D1a — `commit=True` (default, existing behavior):**
- Call `log_admin_audit(db, action, ...) ` — no `commit` argument.
- Verifies: `db.commit()` is called. Audit record persisted. Return value is `AdminAuditLog`.
- On exception: `db.rollback()` called; returns `None` (non-fatal, existing behavior preserved).

**AF-D1b — `commit=False` (Phase 5 mode), success:**
- Call `log_admin_audit(db, action, ..., commit=False)`.
- Verifies: `db.flush()` called, NOT `db.commit()`. Return value is `AdminAuditLog`.
- Caller retains commit responsibility.

**AF-D1c — `commit=False` (Phase 5 mode), flush failure:**
- Call `log_admin_audit(db, action, ..., commit=False)` when `db.flush()` raises.
- Verifies: exception PROPAGATES to caller. No swallowing. No `None` return.
- Caller handles rollback and HTTP 500.

No existing admin caller is modified to accommodate D1. Existing routes continue passing their
existing test suites unchanged.

---

## 25. Migration Decision

**No new migration required (VERIFIED).**

| Requirement | Satisfied By |
| :--- | :--- |
| Event creation/update | `luck_events` table — Migration 0033 |
| Status field CHECK | `chk_luck_event_status_valid` — Migration 0033 |
| Optimistic concurrency token | `luck_events.updated_at onupdate=utc_now` — Migration 0033 |
| `probability_bps_snapshot` column | `LuckEventAttempt.probability_bps_snapshot` — Migration 0033 |
| `is_win` non-null | `nullable=False` — Migration 0033 |
| Audit log table | `admin_audit_logs` — Migration 0019 |
| All CHECK constraints | Migration 0033 |
| Immutable ledger triggers | Installed by test fixture; in production by migration 0033 |

---

## 26. File / Scope Matrix

### New Files
See §6 (11 new files).

### Narrow Extensions
1. `app/main.py` — Router mount (2 lines)
2. `admin-dashboard/src/components/layout/AdminSidebar.tsx` — 1 nav item
3. `app/services/admin_audit.py` — `commit: bool = True` parameter (D1)

### FORBIDDEN
See §6 (forbidden list).

---


## 27. Final Authority Matrix

This table defines who owns each behavior in the Phase 5 system. Every row reflects actual repository behavior.

| Domain | Authority | Repository / Architecture Evidence |
| :--- | :--- | :--- |
| Customer play execution | `LuckEventService` | `luck_service.py` lines 512–736 |
| Winner selection (RNG) | `LuckEventService` | `luck_service.py` lines 625–631 |
| Customer play commit | Caller (`customer_api.py` / test worker) | Phase 3 zero-internal-commit design; `play()` never calls `db.commit()` (docstring line 18, VERIFIED) |
| Ticket burn | `TicketService.spend_tickets()` | Called from `play()` line 640 |
| Wallet credit (prize) | `WalletService.credit()` | Called from `play()` line 653 |
| Attempt ledger insert | `LuckEventService` + DB | `play()` line 709; ORM trigger + PG trigger enforce immutability |
| Lifecycle transitions | `LuckEventService.update_status()` | `luck_service.py` lines 317–372 |
| Terminal state protection | `LuckEventService` | `luck_service.py` lines 401–404 (TERMINAL_STATUSES guard) |
| Budget monotonicity enforcement | `LuckEventService` | `luck_service.py` lines 421–430 |
| Winner capacity monotonicity | `LuckEventService` | `luck_service.py` lines 433–442 |
| Financial fields immutable after attempts | `LuckEventService` | `luck_service.py` lines 411–419 (`has_attempts` check) |
| `starts_at` immutable after attempts | Phase 5 Admin Router (D2) | Service applies unconditionally (lines 491–492 — no service guard) |
| `ends_at` extension-only after attempts | Phase 5 Admin Router (D3) | Service applies unconditionally (lines 494–495 — no service guard beyond `starts_at < ends_at`) |
| Admin RBAC | `admin_dependencies.py` + Admin Router | `require_admin` / `require_superadmin` (lines 118–130) |
| Admin CSRF | `admin_dependencies.py` | `_validate_csrf` lines 30–51; double-submit cookie + Origin |
| Presentation governance (Tier 3 fields) | Admin Router | Field classification §9 |
| Reconciliation calculation | `LuckReconciliationService` | `luck_reconciliation.py` (303 lines, read-only, zero commits/flushes) |
| Reconciliation lifecycle gating | Admin Router + Rank 3 lock | Under `get_event_for_update()` in same session before lifecycle mutation |
| Audit persistence (Phase 5) | Admin Router + D1 extension | `log_admin_audit(commit=False)` flush; router calls single `db.commit()` |
| Audit persistence (Phase 1–4 legacy) | Existing admin routers | `log_admin_audit()` internal commit unchanged — 44+ callers unmodified |
| Audit storage | `AdminAuditLog` model | `admin_audit_logs` table — Migration 0019 |
| Financial DB invariants | PostgreSQL constraints | `chk_luck_event_budget_gte_prize`, `chk_luck_attempt_win_prize_parity`, etc. — Migration 0033 |
| Ledger immutability | PostgreSQL triggers + ORM events | `models.py` lines 1626–1699; 3 DB triggers installed in `pg_session_factory` |

---

## 28. Implementation Dependencies

### D1: `app/services/admin_audit.py` — Caller-Managed Mode

**Status: IMPLEMENTATION DEPENDENCY — narrow, backward-compatible, explicitly authorized.**

Extension: Add `commit: bool = True` parameter.

```python
def log_admin_audit(..., commit: bool = True) -> AdminAuditLog | None:
    ...
    try:
        db.add(log_entry)
        if commit:
            db.commit()         # existing: commit + swallow (Phase 1-4 mode)
            db.refresh(log_entry)
            return log_entry
        else:
            db.flush()          # Phase 5 mode: flush only, caller commits
            return log_entry
    except Exception as exc:
        if commit:
            db.rollback()       # existing: isolated rollback
            logger.warning(...)
            return None         # existing: non-fatal
        raise                   # Phase 5 mode: propagate, caller handles
```

**Backward Compatibility Contract:**
- All 44+ existing call sites pass no `commit` argument → `commit=True` → existing behavior.
- No existing caller is modified.
- Existing Phase 1–4 admin tests remain passing without change.
- Regression verified by AF-D1 test suite (§24).

### D2: `starts_at` Immutability Guard (Admin Router Layer)

Router checks `has_attempts` under Rank 3 lock. If `has_attempts==True` and `starts_at` in
request → HTTP 409 `IMMUTABLE_FIELD_CONFLICT`. No service modification.

### D3: `ends_at` Extension Guard (Admin Router Layer)

If `has_attempts==True`: requires `new_ends_at > current_ends_at`.
Always: requires `new_ends_at > utc_now()` when `ends_at` provided.

---

## 29. Observability

Structured logs (no PII, no secrets, no amounts):
```
luck_admin_action      event_id=%s admin_id=%s action=%s old=%s new=%s
luck_admin_concurrency event_id=%s expected_at=%s actual_at=%s
luck_admin_recon_fail  event_id=%s invariant_failures=%d
luck_admin_recon_bypass event_id=%s action=%s
luck_admin_invalid_tx  event_id=%s requested=%s current=%s
luck_admin_audit_fail  event_id=%s action=%s exc_type=%s
luck_admin_patch_reject event_id=%s reason=%s field=%s
```

---

## 30. Architectural Invariant Matrix

| Invariant | Authority | Enforcement | Failure Mode |
| :--- | :--- | :--- | :--- |
| Event + audit atomicity | Phase 5 Architecture | Single Session; service flush; audit flush (D1); router COMMIT | HTTP 500; both rolled back |
| Audit failure visibility | Phase 5 Architecture | D1 re-raises; router → HTTP 500 | No HTTP 200 with missing audit |
| Phase 5 does not introduce lock-order inversion | Phase 3 + Phase 5 Architecture | Admin: Rank 3 only; customer: Rank 3→8→9 | Lock-order preserved |
| Optimistic concurrency | Phase 5 Architecture | `expected_updated_at` required; under Rank 3 lock | HTTP 409 CONCURRENT_MODIFICATION |
| Attempt immutability | Database (ORM events + PostgreSQL triggers) | `models.py` lines 1654–1699 | ImmutableLedgerError / DB exception |
| Financial field immutability after attempts | LuckEventService (Phase 3) | `luck_service.py` lines 411–419 | InvalidConfigurationError → HTTP 409 |
| `starts_at` immutable after attempts | Phase 5 Admin Router | D2 guard; no service modification | HTTP 409 IMMUTABLE_FIELD_CONFLICT |
| `ends_at` extension-only after attempts | Phase 5 Admin Router | D3 guard; no service modification | HTTP 422 INVALID_LUCK_EVENT_CONFIGURATION |
| Terminal event configuration forbidden | LuckEventService | lines 401–404: TERMINAL_STATUSES guard | InvalidLuckEventStateError → HTTP 409 |
| Lifecycle idempotency | LuckEventService | Same-state early return lines 335–336 | HTTP 200, zero side effects |
| Reconciliation gating | Phase 3 + Phase 5 Architecture | Under Rank 3 lock; failure → rollback | HTTP 409 RECONCILIATION_FAILED |
| RBAC | admin_dependencies.py + Phase 5 Router | require_admin / require_superadmin | HTTP 403 |
| Create Draft = Superadmin | Phase 5 Architecture | require_superadmin on POST / | HTTP 403 |
| EGP-only (Phase 5 contract) | Phase 5 Admin Router | currency validation in POST / | HTTP 422 UNSUPPORTED_CURRENCY |
| RNG confidentiality | Phase 5 Architecture | Backend role check; Standard Admin → null | null in response |
| `is_win` non-null | Database | `nullable=False`; parity constraint | DB rejection if attempted null |
| `expected_win_rate` historical accuracy | Phase 5 Architecture | Uses `probability_bps_snapshot` per attempt | Correct even if config changed |
| Metadata isolation | Phase 3 Architecture | `metadata_` never read by play/wallet/ticket | No operational impact |
| PII minimization | Phase 5 Architecture | `customer_id` int FK only; no PII joins | Correct by design |
| No direct financial mutation | Phase 5 Scope | No wallet/ticket/attempt write endpoints | Design boundary |
| Budget monotonicity | LuckEventService | lines 421–430 (increase-only) | InvalidConfigurationError → HTTP 422 |
| Winner capacity monotonicity | LuckEventService | lines 433–442 (increase-only) | InvalidConfigurationError → HTTP 422 |

---

## 31. Final Self-Audit — Revision 6 Semantic Verification

### 31.1 Semantic Verification Table

| Finding | Status | Repository Evidence | Classification |
| :--- | :--- | :--- | :--- |
| Transaction ownership: `play()` never commits | **PASS** | `luck_service.py` lines 512–737: only `begin_nested()` + `flush()` at line 710; no `db.commit()` anywhere | VERIFIED FROM REPOSITORY |
| Transaction ownership: `customer_api.py` commits | **PASS** | `customer_api.py` line 1489: `db.commit()` called by caller after `luck_svc.play()` returns | VERIFIED FROM REPOSITORY |
| Transaction ownership: `update_event_configuration()` | **PASS** | `luck_service.py` line 505: `db.flush()` only; no `db.commit()` | VERIFIED FROM REPOSITORY |
| D1 backward compatibility | **PASS** | `admin_audit.py` lines 66–79: current internal commit; existing callers (`orders.py` line 416, others) all call `db.commit()` BEFORE `log_admin_audit()` — D1 `commit=True` default preserves this | IMPLEMENTATION DEPENDENCY |
| D1 Phase 5 mode | **PASS** | Architecture specifies `commit=False` path: flush-only, propagates exceptions, caller owns single COMMIT | ARCHITECTURAL REQUIREMENT |
| Test 7 guaranteed `updated_at` | **PASS** | `rng_roll_override=1` → `evaluate_luck_outcome(1, bps)` → always True → lines 681–682 dirty ORM row → `flush()` at line 710 → `onupdate=utc_now` (models.py line 1542) → T1 > T0 | VERIFIED FROM REPOSITORY |
| Test 7 Scenario A/B separation | **PASS** | Scenario A: concurrent stale-token (PostgreSQL). Scenario B: sequential current-token + has_attempts immutability. Explicitly distinct and non-merged | ARCHITECTURAL REQUIREMENT |
| Test 4 scope and determinism | **PASS** | Tests terminal-state protection (sequential, deterministic via `c_exhausted`). First-play vs config race serialized by Rank 3 lock; covered by Test 7B + Test 8 | ARCHITECTURAL REQUIREMENT |
| Authority matrix: financial fields after attempts | **PASS** | `luck_service.py` lines 411–419: service enforces ticket_cost/prize_amount/currency/win_prob immutability | VERIFIED FROM REPOSITORY |
| Authority matrix: starts_at/ends_at no service guard | **PASS** | `luck_service.py` lines 491–495: applied unconditionally regardless of has_attempts | VERIFIED FROM REPOSITORY |
| Authority matrix: budget/winner monotonicity | **PASS** | `luck_service.py` lines 421–430 (budget_cap increase-only) and 433–442 (max_winners increase-only) | VERIFIED FROM REPOSITORY |
| Authority matrix: terminal state guard | **PASS** | `luck_service.py` lines 401–404: TERMINAL_STATUSES frozenset gate | VERIFIED FROM REPOSITORY |
| Authority matrix: Rank 3 FOR UPDATE | **PASS** | `get_event_for_update()` lines 203–211: `.with_for_update()` on SELECT | VERIFIED FROM REPOSITORY |
| Time-field policy (starts_at/ends_at) | **PASS** | §10 per-state matrix documented. "PATCH never performs a lifecycle transition" stated | ARCHITECTURAL REQUIREMENT |
| Reconciliation GET read-only | **PASS** | `luck_reconciliation.py`: zero `db.commit`, `db.flush`, `db.rollback`, `with_for_update` | VERIFIED FROM REPOSITORY |
| Reconciliation lifecycle gating | **PASS** | §15.2: under Rank 3 lock, same session, failure → rollback | ARCHITECTURAL REQUIREMENT |
| Optimistic concurrency (`updated_at`) | **PASS** | `updated_at` has `onupdate=utc_now` (line 1542); only ORM-dirty updates advance it; required in every PATCH | VERIFIED FROM REPOSITORY |
| EGP contract — list | **PASS** | `customer_api.py` line 1310: `.where(..., LuckEvent.currency == "EGP")` | VERIFIED FROM REPOSITORY |
| EGP contract — detail | **PASS** | `customer_api.py` line 1348: `event.currency != "EGP"` → 404 | VERIFIED FROM REPOSITORY |
| EGP contract — play | **PASS** | `customer_api.py` line 1395: `event_meta.currency != "EGP"` → 400 | VERIFIED FROM REPOSITORY |
| Financial isolation | **PASS** | Phase 5 has no wallet/ticket/attempt write endpoints. Boundary documented in §6 FORBIDDEN Operations | ARCHITECTURAL REQUIREMENT |
| Audit atomicity: domain flush → audit flush → single COMMIT | **PASS** | §12, §13 specify transaction flow; AF1/AF2/AF3 tests verify failure paths | ARCHITECTURAL REQUIREMENT |
| AF2 label (not PostgreSQL atomicity proof) | **PASS** | §24 AF2 explicitly labeled "Application failure-path test (mocked)" | ARCHITECTURAL REQUIREMENT |
| AF3 no XID requirement | **PASS** | §24 AF3: same Session + single COMMIT; no PostgreSQL XID inspection | ARCHITECTURAL REQUIREMENT |
| RNG security (masked for Standard Admin) | **PASS** | §17 Tier 3 classification; backend role check; params cannot elevate | ARCHITECTURAL REQUIREMENT |
| Statistics: is_win non-null | **PASS** | `models.py` line 1607: `nullable=False`; `chk_luck_attempt_win_prize_parity` constraint lines 1587–1591 | VERIFIED FROM REPOSITORY |
| Statistics: historical expected win rate | **PASS** | `probability_bps_snapshot` line 1602 `nullable=False`; populated at play() line 700 | VERIFIED FROM REPOSITORY |
| Ledger immutability | **PASS** | ORM events lines 1654–1699 block UPDATE/DELETE on LuckEventAttempt, WalletTransaction, CustomerTicket | VERIFIED FROM REPOSITORY |
| Lock ordering: Admin Rank 3 only, no Rank 8/9 | **PASS** | §22.3; admin operations use `get_event_for_update()` only; no TicketService/WalletService calls | ARCHITECTURAL REQUIREMENT |
| Lock ordering: no inversion with customer play | **PASS** | Customer: Rank 3→Rank 8→Rank 9. Admin: Rank 3 only. No cycle possible | ARCHITECTURAL REQUIREMENT |
| Performance claims — no guaranteed query plans | **PASS** | §26: `EXPLAIN (ANALYZE, BUFFERS)` required; no specific plan or row-count threshold stated | ARCHITECTURAL REQUIREMENT |
| Test commit language (Tests 2, 3, 4, 6) | **PASS** (corrected in Rev 6) | All now explicitly show `svc.play()` then `s.commit()` (caller-managed) | TEST REQUIREMENT |
| Test 4 scope annotation | **PASS** (corrected in Rev 6) | Test 4 explicitly annotated as "terminal-state protection test" not "first-play race" | TEST REQUIREMENT |

### 31.2 Invariant Classification Table (Prior Revision — Superseded by §31.1)

All items from the prior Revision 5 self-audit are now superseded by the §31.1 semantic verification
table, which includes repository evidence, source line references, and explicit PASS verdicts from
the Revision 6 semantic audit. Key items carried forward:
- Financial field immutability: VERIFIED (luck_service.py lines 411–419)
- starts_at/ends_at no service guard: VERIFIED (lines 491–495)
- require_superadmin async def: VERIFIED (admin_dependencies.py lines 121–130)
- updated_at does NOT advance on losing play: VERIFIED (play() — no LuckEvent column dirtied)
- No new migration required: VERIFIED (all columns in Migration 0033)

---

## 32. Remaining Open Questions

No critical unresolved architectural questions remain for Phase 5 implementation.

One deferred concern documented for future consideration:
- **Statistics query performance at very large scale:** The single aggregate query is correct and
  indexed-backed. If production measurements at actual scale reveal unacceptable latency,
  denormalization will be considered as a separate optimization task. No pre-defined threshold
  applies at this stage.

---

## 33. Final Implementation Scope (Upon Reviewer Approval)

1. Narrow extension to `app/services/admin_audit.py` — add `commit: bool = True` parameter (D1).
2. Create `app/admin/luck_events.py` — FastAPI Admin router per §18, §12, §19.
3. Mount router in `app/main.py` (2-line change).
4. Add sidebar nav item to `admin-dashboard/src/components/layout/AdminSidebar.tsx`.
5. Implement frontend dashboard components and pages in `admin-dashboard/src/`.
6. Implement `tests/test_luck_admin_api.py` (unit/API tests).
7. Implement `tests/test_luck_admin_postgres_concurrency.py`:
   - 16 concurrency tests (§23) using `pgserver` infrastructure.
   - 3 audit failure tests AF1, AF2, AF3 (§24).
   - 3 D1 regression sub-cases AF-D1a/b/c (§24).
8. Run full regression: all existing Phase 1–4 tests must remain 100% GREEN.

---

```
STATUS:
REVISION 6 — READY FOR IMPLEMENTATION

FINAL SEMANTIC AUDIT: PASSED

Audit scope:
  - Transaction ownership verified from luck_service.py, customer_api.py source
  - D1 backward compatibility verified from admin_audit.py + 44+ existing callers
  - Test 7 updated_at guarantee verified from models.py onupdate + play() mutation path
  - Authority matrix verified from luck_service.py line-level evidence
  - EGP contract verified from customer_api.py lines 1310, 1348, 1395
  - Reconciliation read-only confirmed (zero flush/commit/rollback/FOR UPDATE)
  - is_win non-null verified from models.py line 1607
  - Test commit language corrected for Tests 2, 3, 4, 6
  - Test 4 scope annotated

NO PRODUCTION CODE MODIFIED
NO DATABASE MIGRATION CREATED
NO EXISTING TEST MODIFIED
NO DASHBOARD CODE IMPLEMENTED
```
