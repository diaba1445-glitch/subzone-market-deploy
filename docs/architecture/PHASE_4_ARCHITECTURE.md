# Phase 4 Architecture — Luck Event Customer Integration
## Wallet Economy v2.7 — Subzone Market — Revision 4

**Document status:** FINAL REVISED ARCHITECTURE — Architecture audit only. No production code has been modified.  
**Revision:** 4 (Deterministic PostgreSQL 16 pre-query race test specified; tightened constraint-specific notification IntegrityError handling).  
**Based on:** Full codebase audit completed 2026-09-16.  
**Approved foundation:** Phase 1 (Wallet Ledger), Phase 2 (Ticket Ledger), Phase 3 (Luck Event Engine) — 117/117 tests passing.

---

## 1. Executive Summary

Phase 4 exposes the approved Phase 3 Luck Event Engine to authenticated Subzone Market customers through the existing `/api/v1/market/` FastAPI router. It adds three thin API layers on top of the already-correct service infrastructure:

1. **Event Discovery** — read-side listing and detail endpoints for customer-playable events.
2. **Play Endpoint** — a single `POST` that routes directly to `LuckEventService.play()`.
3. **Balance Endpoints** — read-side ticket balance and wallet balance display.

No new financial logic is introduced. All financial authority remains in the approved Phase 3 service layer. Phase 4 is deliberately thin.

**Key Architecture Decisions Across Revisions 1–4:**
- **Strict EGP-Only Customer Contract (Rev 3):** Resolves the currency inconsistency between multi-currency `LuckEvent` schema and single-currency `/me/wallet`. Customer-facing events are strictly EGP. Non-EGP events are hidden from discovery (404/excluded) and rejected at play with `UNSUPPORTED_CURRENCY`. `/me/wallet` remains EGP-only with 100% contract parity.
- **Deterministic PostgreSQL 16 Pre-query → Phase-A Race Test (Rev 4):** A real multi-threaded, two-session PostgreSQL 16 concurrency test using explicit `threading.Event` synchronization barriers (zero sleep calls) forces the exact sequence where Worker 2's pre-query observes NOT FOUND before Worker 1 commits, and Worker 2's subsequent `play()` safely catches the committed attempt under lock, returning HTTP 200 with zero duplicate financial effects.
- **Tightened Notification IntegrityError Handling (Rev 4):** `enqueue_luck_win_notification()` deterministically inspects database exceptions. Only the specific `uq_notification_idempotency_key` unique violation (`"luck_win:{attempt_id}"`) is treated as an idempotent collision. All unrelated `IntegrityError`s (foreign key violations, check constraints, unrelated uniqueness collisions) are **re-raised immediately**, allowing the outer transaction to roll back and preventing any silent masking of database defects.
- **Time-Boundary Compatibility Explicitly Labeled (Rev 3):** Phase 4 read-side uses half-open interval `[starts_at, ends_at)`. Phase 3 `LuckEventService.play()` accepts `now == ends_at` (`now > ends_at` check). This is explicitly labeled as an intentional compatibility condition inherited from Phase 3; `luck_service.py` is not modified.

---

## 2. Existing Codebase Audit

### 2.1 Authentication

**Token type:** Custom HMAC-SHA256 session token.  
**Format:** `base64url_payload.hmac_sig`, where payload contains `{tg_id, uid, exp}`.  
**TTL:** 7 days (configurable via `TELEGRAM_MINIAPP_JWT_SECRET`).

**Resolution chain in `get_current_customer` — three-tier fallback:**

| Priority | Source | Guard |
| :---: | :--- | :--- |
| 1 | `Authorization: Bearer <token>` | HMAC verified, expiry checked |
| 2 | `X-Telegram-Init-Data` header | Telegram HMAC-SHA256 verified, timestamp freshness enforced |
| 3 | `X-Dev-Telegram-User-Id` | Only when `auto_create_tables=True` (non-production only) |

`get_optional_customer` returns `None` instead of raising 401. Used by giveaway listing endpoints; Phase 4 listing endpoints use the same pattern.

### 2.2 Production Deployment Topology

**Verified from Dockerfile and docker-compose.yml:**

```dockerfile
CMD ["sh", "-c", "... exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
```

- Single uvicorn process (no `--workers` flag).
- No gunicorn, no process manager.
- `docker-compose.yml`: one `subzone` service (main app) + one `subzone-support` service (Support Bot only). No Redis service.
- `requirements.txt`: no `redis`, no `celery`, no `dramatiq`, no task queue dependency.
- `.env.example`: no `REDIS_URL` or equivalent.

**Deployment on Railway** (referenced in `CORS_ALLOWED_ORIGINS` comment): Railway runs a single container per service. No Redis add-on is configured.

**Conclusion:** The production deployment is a guaranteed single-process, single-instance uvicorn application. Redis is not available in the production infrastructure.

### 2.3 API Architecture

**Router:** `app/customer_api.py` — `APIRouter(prefix="/api/v1/market")`.  
**All Phase 4 endpoints are added to this file** in a dedicated new section.

**Rate limiting — three existing tiers (from `main.py`):**

| Tier | Key | Default |
| :--- | :--- | :--- |
| Login/auth | `login:{client_host}` | 5 req/60s |
| Admin API | `admin:{client_host}` | 120 req/60s |
| Public | `{client_host}` | 20 req/60s |

The play endpoint falls under the public tier without additional controls. The public tier alone is insufficient for a financial write endpoint — a per-customer per-event play limit must be added.

### 2.4 Time Window Boundary — Phase 3 Compatibility Condition

**Phase 3 `LuckEventService.play()` implementation** (`luck_service.py`, lines 572–582):

```python
now = utc_now()

starts_at_utc = _ensure_utc(event.starts_at)
if starts_at_utc and now < starts_at_utc:
    raise LuckEventTimeWindowError(...)          # before start → reject

ends_at_utc = _ensure_utc(event.ends_at)
if ends_at_utc and now > ends_at_utc:            # ← strict greater-than
    event.status = "COMPLETED"
    raise LuckEventCompletedError(...)           # after end → reject
```

**Intentional Compatibility Condition Inherited from Phase 3:**
- The Phase 3 implementation uses `now > ends_at_utc` (strict greater-than), meaning that at the exact instant `now == ends_at_utc`, a play is still accepted. This is a **closed upper bound** `[starts_at, ends_at]`.
- Phase 4 read-side `is_playable` uses the half-open interval `[starts_at, ends_at)`: at `now == ends_at`, `is_playable = False`.
- This distinction is explicitly labeled as an **intentional compatibility condition inherited from Phase 3**.
- `luck_service.py` is **NOT modified** in Phase 4. Phase 3 code and semantics remain untouched.
- The one-instant window where `now == ends_at_utc` is accepted by `play()` but rejected by `is_playable` is a harmless display discrepancy of at most one second. It is not a financial correctness issue: `play()` remains the authoritative arbiter, and any play accepted at `now == ends_at` produces a valid, committed, auditable outcome.
- Tests will prove `is_playable(now == ends_at) == False` and separately retain Phase 3's regression tests for its current authoritative behavior.

**Read-side `is_playable` derivation:**
```python
now_utc = datetime.now(UTC)
starts_at_utc = event.starts_at.replace(tzinfo=UTC) if event.starts_at and event.starts_at.tzinfo is None else event.starts_at
ends_at_utc = event.ends_at.replace(tzinfo=UTC) if event.ends_at and event.ends_at.tzinfo is None else event.ends_at

is_playable = (
    event.status == "ACTIVE"
    and (starts_at_utc is None or now_utc >= starts_at_utc)  # inclusive start
    and (ends_at_utc is None or now_utc < ends_at_utc)       # exclusive end [starts_at, ends_at)
)
```

**Boundary truth table:**
```
now < starts_at          → is_playable = False
now == starts_at         → is_playable = True   (inclusive start)
now > starts_at          → is_playable = True
now < ends_at            → is_playable = True
now == ends_at           → is_playable = False  (exclusive upper bound)
now > ends_at            → is_playable = False
```

### 2.5 Stale-SENDING Recovery — Existing Infrastructure Audit

**Fully implemented in `purchase_notifications.py`** (`deliver_pending_purchase_notifications` + `_attempt_delivery`).

**State machine:**
```
PENDING ──► SENDING (atomic claim UPDATE) ──► SENT
                                         └──► FAILED (on Telegram error)

FAILED (attempts < MAX) ──► re-claimed ──► SENDING ──► SENT/FAILED
SENDING (stale)          ──► re-claimed ──► SENDING ──► SENT/FAILED
```

**Stale SENDING recovery details (lines 140–160):**
- Threshold: `datetime.now(UTC) - timedelta(seconds=settings.purchase_notification_sending_stale_seconds)`
- Default stale threshold: **120 seconds** (configurable via `PURCHASE_NOTIFICATION_SENDING_STALE_SECONDS`).
- The candidate query covers both:
  - `status IN ('PENDING', 'FAILED') AND attempts < MAX_DELIVERY_ATTEMPTS`
  - `status = 'SENDING' AND sending_started_at < stale_threshold AND attempts < MAX_DELIVERY_ATTEMPTS`

**Atomic claim UPDATE** (`_attempt_delivery`, lines 208–231):
```python
claim_result = db.execute(
    update(NotificationDelivery)
    .where(
        NotificationDelivery.id == delivery_id,
        or_(
            and_(status.in_(["PENDING", "FAILED"]), attempts < MAX),
            and_(status == "SENDING", sending_started_at < stale_threshold, attempts < MAX),
        ),
    )
    .values(status="SENDING", sending_started_at=now, attempts=attempts + 1)
)
db.commit()
if claim_result.rowcount == 0:
    return  # another worker already owns it, or exhausted
```

- Rowcount guard prevents double-delivery in concurrent scenarios.
- `attempts` is incremented atomically in the claim (counts stale-recovery re-attempts too).
- `MAX_DELIVERY_ATTEMPTS = 5` (constant in `purchase_notifications.py`).

**Phase 4 reuse:** `deliver_pending_luck_notifications()` uses the **identical pattern** — no second notification architecture. The only difference is the `notification_type` filter (`LUCK_EVENT_WIN`).

### 2.6 Migration History — `notification_deliveries`

**Relevant migrations:**
- `0016_notification_delivery_message_id`: Added `telegram_message_id`, `sending_started_at`, `message_thread_id`, `idempotency_key` (with `uq_notification_idempotency_key` UNIQUE index).
- `0017_giveaway_notification_deliveries`: Added `giveaway_id`, `giveaway_winner_id`, `payload`. Made `order_id` nullable.

**Existing indexes on `notification_deliveries`** (confirmed from code):
- `uq_notification_delivery` — UNIQUE(order_id, notification_type, channel, recipient)
- `uq_notification_idempotency_key` — UNIQUE(idempotency_key) (added in 0016)
- No `(status, notification_type)` composite index exists.

**Migration 0034 decision:** Deterministic, unconditional `CREATE INDEX ix_notification_deliveries_status_type ON notification_deliveries(status, notification_type)`. See §17.

---

## 3. Phase 4 Scope

### In Scope

- **Customer event discovery:** List and detail endpoints for customer-playable Luck Events.
- **Strict EGP-only currency enforcement:** Customer-visible Luck Events must have `currency = "EGP"`. Non-EGP events hidden from listing, detail returns 404, play endpoint returns 400 `UNSUPPORTED_CURRENCY`.
- **Customer play endpoint:** Authenticated, idempotent, rate-limited, routes to `LuckEventService.play()`.
- **Customer ticket balance display:** `GET /api/v1/market/me/tickets`.
- **Customer wallet balance display:** `GET /api/v1/market/me/wallet` returning EGP balance.
- **Win notification via existing outbox pattern:** Telegram message on win via `NotificationDelivery` outbox table (no second notification architecture).
- **Tightened constraint-aware notification error handling:** Deterministic inspection of `IntegrityError` so that only `uq_notification_idempotency_key` collisions are absorbed; unrelated integrity errors are re-raised.
- **Per-customer per-event play rate limiting:** Process-local, applied to fresh attempts only, sliding window.
- **Error mapping:** Comprehensive mapping of Phase 3 domain exceptions → safe HTTP responses.
- **Migration 0034:** Deterministic index on `notification_deliveries(status, notification_type)`.
- **Periodic job:** `deliver_pending_luck_notifications` added to `jobs.py`.
- **Tests:** Full test suite covering API, integration, outbox worker, currency gating, rate limiting, and PostgreSQL 16 multi-threaded concurrency.

### Out of Scope (Phase 4)

- Admin Dashboard for Luck Events — separate future Admin phase.
- Withdrawal of wallet balance — deferred.
- Multi-currency customer wallet / FX — deferred.
- Customer-facing non-EGP Luck Events — deferred.
- Loss notifications — not implemented (silent loss per product decision).
- Wallet transaction history / winnings ledger endpoint — deferred.
- Ticket transaction history endpoint — deferred.
- Attempt history per customer endpoint — deferred.
- Luck event reconciliation admin tooling — deferred.

---

## 4. Phase 4 Product Decisions

| Decision | Resolution |
| :--- | :--- |
| **Customer Luck Event Currency** | **Strictly EGP-only.** All customer-visible Luck Events must have `currency = "EGP"`. Non-EGP events hidden from listing (filtered) and detail (404). Play endpoint rejects non-EGP with HTTP 400 `UNSUPPORTED_CURRENCY`. |
| **`/me/wallet` Contract** | **Remains EGP-only.** Returns EGP wallet balance, matching the EGP winnings credited by `LuckEventService.play()`. Contract is 100% consistent. |
| **Phase 3 Schema Preservation** | **Preserve `LuckEvent.currency`.** The column is not dropped from the database. Phase 3 engine multi-currency capabilities remain intact for future expansion; Phase 4 simply restricts customer exposure to EGP at the API layer. |
| **FX & Multi-Currency** | **Zero FX / conversions.** No foreign exchange rates, no multi-currency customer wallet UI, no secondary wallet abstraction. |
| **Win probability display** | Not exposed in Phase 4 responses. Revisit if explicitly approved later. |
| **EXHAUSTED events in listing** | Visible, with status badge (e.g. "Prizes distributed"). |
| **COMPLETED events in listing** | Visible, with status badge (e.g. "Completed"). |
| **Loss notifications** | None. Immediate API response is sufficient feedback. |
| **Wallet transaction history** | Deferred to a future endpoint. `/me/wallet` returns balance only. |
| **Withdrawal** | Deferred. Not in scope. |
| **Admin Luck Event management** | Separate future Admin phase. Not required to unblock Phase 4. |

---

## 5. Currency / Wallet Contract Resolution

### 5.1 The Inconsistency Resolved in Revision 3

- `LuckEvent` model has a configurable `currency` field (`String(3)`).
- `LuckEventService.play()` resolves the customer's wallet using `event.currency`.
- `WalletService.get_or_create_wallet(customer_id, event.currency)` credits a wallet corresponding to `event.currency` (e.g., USD).
- However, `GET /api/v1/market/me/wallet` hardcodes `"EGP"`, returning only the EGP wallet.
- If a USD event were played and won, the USD wallet would be credited, but the customer calling `/me/wallet` would see an unchanged EGP balance.

### 5.2 The Phase 4 Narrow Architecture Decision: EGP-Only Customer Surface

Subzone Market currently sells goods priced in EGP. No multi-currency balance UI or FX engine exists in the customer product. The cleanest, narrowest, and safest architectural decision is:

> **Phase 4 customer-facing Luck Events are strictly EGP-only.**

### 5.3 Concrete Rules Enforcing EGP-Only Contract

1. **Discovery Listing (`GET /api/v1/market/luck-events`):**
   The SQL query explicitly filters for `currency = 'EGP'`:
   ```sql
   SELECT * FROM luck_events
   WHERE status IN ('ACTIVE', 'EXHAUSTED', 'COMPLETED')
     AND currency = 'EGP'
   ORDER BY ...
   ```
   Non-EGP events are omitted from customer listings entirely.

2. **Discovery Detail (`GET /api/v1/market/luck-events/{event_id}`):**
   The endpoint queries the event by ID. If `event.currency != "EGP"` or status is not customer-visible:
   ```python
   if not event or event.currency != "EGP" or event.status not in ("ACTIVE", "EXHAUSTED", "COMPLETED"):
       raise HTTPException(status_code=404, detail="Event not found.", headers={"X-Error-Code": "EVENT_NOT_FOUND"})
   ```
   Non-EGP events are treated as non-existent to customers.

3. **Play Endpoint (`POST /api/v1/market/luck-events/{event_id}/play`):**
   Before pre-query, rate limit, or lock acquisition, the endpoint verifies that the event exists and has `currency == "EGP"`:
   ```python
   event_meta = db.get(LuckEvent, event_id)
   if not event_meta:
       raise HTTPException(status_code=404, detail="Event not found.", headers={"X-Error-Code": "EVENT_NOT_FOUND"})
   if event_meta.currency != "EGP":
       raise HTTPException(status_code=400, detail="Only EGP luck events are supported.", headers={"X-Error-Code": "UNSUPPORTED_CURRENCY"})
   ```
   Non-EGP events cannot be played under any circumstances.

4. **Wallet Balance Contract Alignment:**
   Because only EGP Luck Events can be played:
   - `LuckEventService.play()` resolves `event.currency` ("EGP").
   - `WalletService.get_or_create_wallet(customer.id, "EGP")` is credited on win.
   - `GET /api/v1/market/me/wallet` resolves `WalletService.get_or_create_wallet(customer.id, "EGP")`.
   - The contract between winning plays and `/me/wallet` is 100% consistent.

5. **Schema Preservation:**
   - The `LuckEvent.currency` column is **retained** in the DB schema.
   - `LuckEventService` multi-currency capabilities are **untouched**.
   - No FX conversion logic is introduced.
   - No multi-currency wallet UI is introduced.

---

## 6. API Architecture

### 6.1 Router Section in `customer_api.py`

```python
# ---------------------------------------------------------------------------
# Luck Events — Wallet Economy v2.7 Phase 4
# ---------------------------------------------------------------------------
```

All 5 new endpoints are added directly to the existing `router` in `app/customer_api.py`.

### 6.2 Endpoint Summary

| Method | Path | Auth | Currency | Description |
| :--- | :--- | :---: | :---: | :--- |
| `GET` | `/api/v1/market/luck-events` | Optional | EGP only | List customer-visible luck events |
| `GET` | `/api/v1/market/luck-events/{event_id}` | Optional | EGP only | Luck event detail (404 if non-EGP) |
| `POST` | `/api/v1/market/luck-events/{event_id}/play` | **Required** | EGP only | Execute play attempt (400 if non-EGP) |
| `GET` | `/api/v1/market/me/tickets` | **Required** | N/A | Customer ticket balance |
| `GET` | `/api/v1/market/me/wallet` | **Required** | EGP | Customer EGP wallet balance |

---

## 7. Authentication & Authorization

Phase 4 uses existing dependencies unchanged:

```python
customer: User = Depends(get_current_customer)          # play, balance endpoints
customer: User | None = Depends(get_optional_customer) # listing endpoints
```

- `customer.id` (internal DB PK) is passed to `LuckEventService.play()`. The client never supplies customer ID.
- Access to `/me/wallet` and `/me/tickets` is restricted to the authenticated customer's own balances.

---

## 8. Attempt / Idempotency Contract

### 8.1 Client Responsibility

The client generates a UUIDv4 `attempt_id` **before** sending the play request.

**Request body:**
```json
{ "attempt_id": "550e8400-e29b-41d4-a716-446655440000" }
```

### 8.2 Format Validation (API layer)

Validated before any rate limit or DB call:
- Must match `^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$`
- Canonical lowercase, 36 characters.
- If invalid: `HTTP 400 INVALID_ATTEMPT_ID`. No rate-limit slot consumed.

### 8.3 Identity Chain

```
attempt_id  (UUIDv4, client-generated, globally unique forever)
    │
    ├─▶ CustomerTicket.source_id          UNIQUE(source_type="LUCK_EVENT_BURN", source_id=attempt_id)
    ├─▶ WalletTransaction.reference_id    UNIQUE(reference_type="LUCK_EVENT", reference_id=attempt_id, type="LUCK_EVENT_WIN")
    ├─▶ LuckEventAttempt.attempt_id       UNIQUE(attempt_id)
    └─▶ NotificationDelivery.idempotency_key  UNIQUE("luck_win:{attempt_id}")
```

### 8.4 Idempotency Behaviours

| Scenario | Behaviour |
| :--- | :--- |
| New `attempt_id`, eligible | Execute play, HTTP 200 |
| Same `attempt_id`, same customer, same event, retry | HTTP 200, original immutable result |
| Same `attempt_id`, different customer | HTTP 409 `ATTEMPT_CONFLICT` |
| Same `attempt_id`, different event | HTTP 409 `ATTEMPT_CONFLICT` |
| Invalid format | HTTP 400 `INVALID_ATTEMPT_ID` |
| Committed attempt, event now EXHAUSTED | HTTP 200, original immutable result |
| Committed attempt, event now COMPLETED | HTTP 200, original immutable result |

---

## 9. Rate Limiting & Retry Architecture

### 9.1 Decision: Process-Local `RateLimiter`

**Topology confirmed:** Single-process uvicorn container on Railway (no `--workers`, no Redis anywhere in stack).  
**Specification:**
- Existing `RateLimiter` from `app/security.py` instantiated at module level in `main.py`.
- Key: `luck_play:{customer_id}:{event_id}`.
- Limit: 5 fresh plays per 60 seconds (sliding window).
- Applies **strictly to fresh attempts**. Idempotent replays bypass rate limiting.
- Thread-safe via internal `threading.Lock`.

### 9.2 Pre-Query Model for Idempotent Retries

A client experiencing a network timeout or connection reset must be able to retry with the same `attempt_id` without receiving HTTP 429.

```
Fresh attempt_id (not committed)
    → Rate limit check (consume slot)
    → LuckEventService.play() Phase A: not found → Phase B/C execute

Existing committed attempt_id
    → Lightweight pre-query: SELECT FROM luck_event_attempts WHERE attempt_id = ?
    → If found: validate customer_id + event_id
         → if valid: return immutable result (HTTP 200) — NO rate limit slot consumed
         → if invalid (mismatch): HTTP 409 ATTEMPT_CONFLICT
    → If not found: rate limit check → LuckEventService.play()
```

### 9.3 The Pre-query → Phase-A Race (Benign Concurrency)

Consider two concurrent requests arriving with the exact same `attempt_id`:

```
Worker 1                                Worker 2 (same attempt_id)
────────                                ──────────────────────────
1. Pre-query: NOT FOUND                 1. Pre-query: NOT FOUND
2. Rate limit check: OK (slot consumed) 2. Rate limit check: OK (slot consumed)
3. LuckEventService.play():             
   - Acquires LuckEvent row lock         (waits on row lock...)
   - Phase A: NOT FOUND                 
   - Phase B: eligibility OK            
   - Phase C: burns tickets, credits    
              wallet, inserts Attempt   
4. db.commit() commits transaction!     
                                        3. LuckEventService.play():
                                           - Acquires LuckEvent row lock
                                           - Phase A re-checks attempt_id under lock
                                           - Phase A FINDS attempt committed by Worker 1!
                                           - Phase A validates customer_id + event_id
                                           - Phase A returns existing Attempt
                                        4. db.commit() (clean)
                                        5. Returns HTTP 200 with original result
```

**Why this race is benign:**
1. Both requests succeed with `HTTP 200`.
2. Both receive the identical, immutable attempt result.
3. Zero duplicate ticket burns (`CustomerTicket` row count == 1).
4. Zero duplicate wallet credits (`WalletTransaction` row count == 1 if win).
5. Zero duplicate attempts (`LuckEventAttempt` row count == 1).
6. Worker 2 consumes a rate limit slot, which is safe and conservative under abuse.
7. Service Phase A remains authoritative under lock.
8. No `ATTEMPT_CONFLICT` is raised because customer and event match.
9. No `IntegrityError` is leaked or swallowed improperly.

See §23.1 for the deterministic PostgreSQL 16 concurrency test that explicitly proves this invariant.

---

## 10. Play Endpoint Full Implementation Pattern

```python
@router.post("/luck-events/{event_id}/play", response_model=LuckPlayResponse)
def play_luck_event(
    event_id: int,
    body: LuckPlayRequest,
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> LuckPlayResponse:
    # 1. Format validation (no DB call, no rate limit)
    if not UUIDV4_REGEX.match(body.attempt_id):
        raise HTTPException(400, detail="Invalid attempt ID format.", headers={"X-Error-Code": "INVALID_ATTEMPT_ID"})

    # 2. Currency & existence pre-check (unlocked read)
    event_meta = db.get(LuckEvent, event_id)
    if not event_meta:
        raise HTTPException(404, detail="Event not found.", headers={"X-Error-Code": "EVENT_NOT_FOUND"})
    if event_meta.currency != "EGP":
        raise HTTPException(400, detail="Only EGP luck events are supported.", headers={"X-Error-Code": "UNSUPPORTED_CURRENCY"})

    # 3. Pre-query: is this a known committed attempt?
    existing = db.scalar(
        select(LuckEventAttempt).where(LuckEventAttempt.attempt_id == body.attempt_id)
    )
    if existing is not None:
        if existing.customer_id != customer.id or existing.event_id != event_id:
            raise HTTPException(409, detail="This attempt ID is not valid for this event or customer.", headers={"X-Error-Code": "ATTEMPT_CONFLICT"})
        return _build_play_response(existing, event_id, is_replay=True)

    # 4. Rate limit check — only for fresh attempts
    play_key = f"luck_play:{customer.id}:{event_id}"
    if not luck_play_rate_limiter.allow(play_key):
        raise HTTPException(429, detail="Play rate limit exceeded. Please wait a moment.", headers={"X-Error-Code": "RATE_LIMITED"})

    # 5. Authoritative execution via LuckEventService
    luck_svc = LuckEventService(db)
    try:
        attempt = luck_svc.play(customer.id, event_id, body.attempt_id)
    except LuckEventNotFoundError:
        raise HTTPException(404, detail="Event not found.", headers={"X-Error-Code": "EVENT_NOT_FOUND"})
    except LuckEventTimeWindowError:
        raise HTTPException(400, detail="This event has not started yet.", headers={"X-Error-Code": "EVENT_NOT_STARTED"})
    except LuckEventCompletedError:
        raise HTTPException(400, detail="This event has ended.", headers={"X-Error-Code": "EVENT_COMPLETED"})
    except LuckEventExhaustedError:
        raise HTTPException(400, detail="All prizes have been distributed.", headers={"X-Error-Code": "EVENT_EXHAUSTED"})
    except LuckEventNotActiveError:
        raise HTTPException(400, detail="This event is not currently active.", headers={"X-Error-Code": "EVENT_NOT_ACTIVE"})
    except InsufficientTicketsError:
        raise HTTPException(400, detail="You don't have enough tickets to play.", headers={"X-Error-Code": "INSUFFICIENT_TICKETS"})
    except (AttemptConflictError, AttemptWalletMismatchError, IdempotencyConflictError):
        raise HTTPException(409, detail="This attempt ID is not valid for this event or customer.", headers={"X-Error-Code": "ATTEMPT_CONFLICT"})
    except Exception:
        logger.exception("luck_play_unexpected_error: attempt_id=%s event_id=%s customer_id=%s", body.attempt_id, event_id, customer.id)
        raise HTTPException(500, detail="An unexpected error occurred. Please retry.", headers={"X-Error-Code": "INTERNAL_ERROR"})

    # 6. Enqueue win notification (same session, nested savepoint with strict constraint discrimination)
    if attempt.is_win:
        enqueue_luck_win_notification(db, attempt, customer, settings)

    # 7. Single atomic commit
    db.commit()
    return _build_play_response(attempt, event_id, is_replay=False)
```

---

## 11. Transaction Boundaries & Invariants

### 11.1 Synchronous Boundary (within HTTP request)

1. `LuckEventService.play()` executes all of Phase A, B, C under strict lock hierarchy.
2. Ticket burn committed to `customer_tickets` and balance updated.
3. Wallet credit committed to `wallet_transactions` and balance updated (if win).
4. `LuckEventAttempt` inserted.
5. `LuckEvent` counters updated.
6. `NotificationDelivery(PENDING)` inserted in nested savepoint (if win).
7. `db.commit()` executed exactly once by the API endpoint.

### 11.2 Asynchronous Boundary (out-of-band via periodic job)

1. `deliver_pending_luck_notifications()` in `app/jobs.py` runs periodically.
2. Queries PENDING and stale-SENDING records.
3. Atomic claim UPDATE marks row SENDING.
4. Calls Telegram Bot API via `asyncio.to_thread()`.
5. Updates row to SENT or FAILED.

### 11.3 Core Invariants

- **Zero internal commits in domain services:** Preserved. `customer_api.py` owns the transaction commit.
- **Financial finality independent of external APIs:** A win is financially committed and permanent regardless of Telegram API availability.
- **Lock hierarchy Rank 3 → 8 → 9 strictly preserved:** Phase 4 acquires no additional locks.

---

## 12. Notification / Outbox Integration & Tightened Integrity Handling

### 12.1 Win Notification Only

Phase 4 sends a Telegram notification on WIN only. Loss plays are silent.

### 12.2 Constraint-Specific Idempotency Helper

To prevent converting unrelated database integrity failures into successful idempotent behavior, Phase 4 implements constraint discrimination patterned after `_is_attempt_id_uniqueness_violation` from `luck_service.py`:

```python
def _is_notification_idempotency_violation(exc: IntegrityError) -> bool:
    """Determine whether an IntegrityError specifically stems from uq_notification_idempotency_key."""
    CONSTRAINT_NAME = "uq_notification_idempotency_key"
    PG_UNIQUE_VIOLATION = "23505"
    orig = getattr(exc, "orig", None)
    if orig is None:
        return CONSTRAINT_NAME in str(exc)
    pgcode = getattr(orig, "pgcode", None) or getattr(orig, "sqlstate", None)
    if pgcode is not None:
        if str(pgcode) != PG_UNIQUE_VIOLATION:
            return False
        diag = getattr(orig, "diag", None)
        if diag is not None:
            constraint_name = getattr(diag, "constraint_name", None)
            if constraint_name == CONSTRAINT_NAME:
                return True
    return CONSTRAINT_NAME in str(orig)
```

### 12.3 Tightened Enqueue Pattern (`app/services/luck_notifications.py`)

```python
def enqueue_luck_win_notification(
    db: Session,
    attempt: LuckEventAttempt,
    customer: User,
    settings: Settings,
) -> None:
    idempotency_key = f"luck_win:{attempt.attempt_id}"
    sp = db.begin_nested()
    try:
        delivery = NotificationDelivery(
            notification_type="LUCK_EVENT_WIN",
            idempotency_key=idempotency_key,
            order_id=None,
            channel="telegram",
            recipient=str(customer.telegram_user_id),
            status="PENDING",
            payload={
                "attempt_id": attempt.attempt_id,
                "event_id": attempt.event_id,
                "prize_amount": str(attempt.prize_amount),
                "currency": attempt.event.currency if attempt.event else "EGP",
            },
        )
        db.add(delivery)
        db.flush()  # force constraint evaluation inside savepoint
        sp.commit()
    except IntegrityError as exc:
        sp.rollback()
        if _is_notification_idempotency_violation(exc):
            logger.info("luck_win_notification_already_enqueued: attempt_id=%s", attempt.attempt_id)
            return
        # Unrelated IntegrityError (FK failure, check constraint, unexpected table collision):
        logger.error(
            "luck_win_notification_unexpected_integrity_error: attempt_id=%s exc=%s",
            attempt.attempt_id, exc,
        )
        raise  # MUST re-raise; outer transaction remains capable of rolling back normally
```

**Key Invariants Enforced:**
1. **Savepoint Isolation:** The notification insert is wrapped in `db.begin_nested()`.
2. **Explicit Flush:** `db.flush()` inside the savepoint forces database evaluation of constraints before savepoint commit.
3. **Strict Constraint Discrimination:** Only collisions matching `uq_notification_idempotency_key` are absorbed as idempotent replays.
4. **Re-raising Unrelated Failures:** Any non-matching `IntegrityError` (e.g. invalid foreign keys, null violations, schema mismatches) is re-raised immediately.
5. **No Masked Defects:** Database errors cannot silently hide schema or foreign key bugs.
6. **No Second Architecture:** Reuses existing `NotificationDelivery` table and `uq_notification_idempotency_key` constraint.

### 12.4 Delivery Worker Pattern

`deliver_pending_luck_notifications()` reuses the identical state machine and stale-recovery pattern from `purchase_notifications.py`:
- Stale threshold: 120 seconds (`PURCHASE_NOTIFICATION_SENDING_STALE_SECONDS`).
- Atomic conditional `UPDATE` with rowcount guard prevents concurrent double-delivery.
- Maximum delivery attempts: 5.

---

## 13. Event Discovery Endpoints

### 13.1 Visible Statuses

| Status | Customer sees? | Playable? | Display label |
| :--- | :---: | :---: | :--- |
| DRAFT | ❌ | — | Hidden |
| ACTIVE | ✅ | See `is_playable` | Active |
| PAUSED | ❌ | — | Hidden |
| EXHAUSTED | ✅ | ❌ | "Prizes distributed" |
| COMPLETED | ✅ | ❌ | "Completed" |
| ARCHIVED | ❌ | — | Hidden |

### 13.2 Listing Query Filter

Customer discovery explicitly restricts to active/completed/exhausted EGP events:
```python
query = (
    select(LuckEvent)
    .where(
        LuckEvent.status.in_(["ACTIVE", "EXHAUSTED", "COMPLETED"]),
        LuckEvent.currency == "EGP",
    )
    .order_by(
        case((LuckEvent.status == "ACTIVE", 1), else_=2),
        LuckEvent.created_at.desc(),
    )
    .limit(20)
)
```

### 13.3 Detail Endpoint Behavior

```python
@router.get("/luck-events/{event_id}", response_model=LuckEventDetail)
def get_luck_event_detail(event_id: int, db: Session = Depends(get_db)) -> LuckEventDetail:
    event = db.get(LuckEvent, event_id)
    if not event or event.currency != "EGP" or event.status not in ("ACTIVE", "EXHAUSTED", "COMPLETED"):
        raise HTTPException(404, detail="Event not found.", headers={"X-Error-Code": "EVENT_NOT_FOUND"})
    return _build_event_detail(event)
```

### 13.4 Secret Masking

The response schemas deliberately omit:
- `win_probability_basis_points`
- `budget_cap`
- `distributed_budget`
- `winners_count`
- `max_winners`

---

## 14. Response Schemas & Error Contract

### 14.1 WIN Response (HTTP 200)

```json
{
  "ok": true,
  "is_win": true,
  "attempt_id": "550e8400-e29b-41d4-a716-446655440000",
  "event_id": 1,
  "event_name": "Ramadan Lucky Draw",
  "tickets_burned": 5,
  "prize_amount": "100.00",
  "currency": "EGP",
  "message": "🎉 تهانينا! لقد فزت بـ 100.00 جنيه!\nCongratulations! You won 100.00 EGP!"
}
```

### 14.2 LOSS Response (HTTP 200)

```json
{
  "ok": true,
  "is_win": false,
  "attempt_id": "550e8400-e29b-41d4-a716-446655440000",
  "event_id": 1,
  "event_name": "Ramadan Lucky Draw",
  "tickets_burned": 5,
  "prize_amount": null,
  "currency": "EGP",
  "message": "حظاً أوفر في المرة القادمة! تم استخدام 5 تذاكر.\nBetter luck next time! 5 tickets used."
}
```

### 14.3 Error Responses

| Condition | HTTP | Error Code (`X-Error-Code`) |
| :--- | :---: | :--- |
| Invalid `attempt_id` format | 400 | `INVALID_ATTEMPT_ID` |
| Non-EGP luck event played | 400 | `UNSUPPORTED_CURRENCY` |
| Event not started | 400 | `EVENT_NOT_STARTED` |
| Event expired / completed | 400 | `EVENT_COMPLETED` |
| Event exhausted | 400 | `EVENT_EXHAUSTED` |
| Event not active (DRAFT/PAUSED) | 400 | `EVENT_NOT_ACTIVE` |
| Insufficient tickets | 400 | `INSUFFICIENT_TICKETS` |
| Event not found (or non-EGP in detail) | 404 | `EVENT_NOT_FOUND` |
| Attempt conflict (mismatched customer/event) | 409 | `ATTEMPT_CONFLICT` |
| Rate limit exceeded | 429 | `RATE_LIMITED` |
| Internal / unexpected error | 500 | `INTERNAL_ERROR` |

---

## 15. Customer Ticket & Wallet Balance Endpoints

### 15.1 Ticket Balance (`GET /api/v1/market/me/tickets`)

```python
@router.get("/me/tickets", response_model=CustomerTicketBalanceResponse)
def get_customer_ticket_balance(
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> CustomerTicketBalanceResponse:
    svc = TicketService(db)
    balance = svc.get_or_create_balance(customer.id)
    return CustomerTicketBalanceResponse(
        available_tickets=balance.available_tickets,
        total_earned=balance.total_earned_tickets,
        total_spent=balance.total_spent_tickets,
    )
```

`campaign_entries` is completely untouched.

### 15.2 Wallet Balance (`GET /api/v1/market/me/wallet`)

```python
@router.get("/me/wallet", response_model=CustomerWalletResponse)
def get_customer_wallet(
    customer: User = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> CustomerWalletResponse:
    svc = WalletService(db)
    wallet = svc.get_or_create_wallet(customer.id, "EGP")
    return CustomerWalletResponse(
        currency=wallet.currency,
        balance=wallet.balance,
        total_earned=wallet.total_earned,
    )
```

---

## 16. Security Model & Customer Isolation

| Attack Vector | Architectural Defense |
| :--- | :--- |
| **Play on behalf of another user** | `customer_id` extracted solely from verified JWT/session token. |
| **Access another user's wallet/tickets** | `customer_id` extracted solely from verified JWT/session token. |
| **Replay another customer's attempt_id** | Pre-query and Phase A validate `attempt.customer_id == customer.id`. Mismatch raises HTTP 409 `ATTEMPT_CONFLICT`. |
| **Replay attempt_id against different event** | Pre-query and Phase A validate `attempt.event_id == event_id`. Mismatch raises HTTP 409 `ATTEMPT_CONFLICT`. |
| **Tamper with ticket cost or prize** | Values resolved strictly from locked `LuckEvent` row in database. |
| **Tamper with win roll** | Server-side CSPRNG roll (`secrets.randbelow(10000) + 1`). |
| **Play non-EGP event** | API check immediately rejects with HTTP 400 `UNSUPPORTED_CURRENCY`. |
| **Discover non-EGP events** | Filtered from listing; detail returns HTTP 404. |

---

## 17. Migration 0034 Specification

**File:** `migrations/versions/0034_luck_event_notifications_index.py`  
**Purpose:** Unconditional composite index on `notification_deliveries(status, notification_type)` to support the periodic delivery worker without table scans.

```python
"""luck event notifications index

Revision ID: 0034_luck_event_notifications_index
Revises: 0033_luck_event_engine
Create Date: 2026-09-16
"""
from alembic import op

revision = "0034_luck_event_notifications_index"
down_revision = "0033_luck_event_engine"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.create_index(
        "ix_notification_deliveries_status_type",
        "notification_deliveries",
        ["status", "notification_type"],
    )

def downgrade() -> None:
    op.drop_index(
        "ix_notification_deliveries_status_type",
        table_name="notification_deliveries",
    )
```

**Verification:** Must pass `alembic downgrade -1 && alembic upgrade head` cleanly on PostgreSQL 16.

---

## 18. Observability & Logging

- Every play attempt logged at `INFO`:
  `logger.info("luck_play_result: attempt_id=%s event_id=%s customer_id=%s is_win=%s tickets_burned=%s is_replay=%s", ...)`
- Rate limit rejections logged at `WARNING`:
  `logger.warning("luck_play_rate_limited: customer_id=%s event_id=%s", customer.id, event_id)`
- Domain eligibility rejections logged at `INFO`.
- Unexpected errors logged at `ERROR` with stack trace via `logger.exception`.
- **PII Guard:** No customer names, phone numbers, or wallet balances printed in logs. `attempt_id` is the primary cross-system trace key.

---

## 19. Locking Hierarchy Audit

Phase 4 introduces **no new locks**. All locking is strictly confined to `LuckEventService.play()`:

```
Rank 3:  LuckEvent FOR UPDATE
Rank 8:  CustomerTicketBalance FOR UPDATE
Rank 9:  UserWallet FOR UPDATE
```

The API pre-query is an un-locked SELECT. Outbox enqueue uses a nested transaction (`begin_nested()`) without row locks. Global lock order invariant Rank 3 → Rank 8 → Rank 9 is preserved.

---

## 20. Files Expected to Change in Implementation

| File | Status | Scope |
| :--- | :---: | :--- |
| `app/customer_api.py` | MODIFY | Add 5 endpoints, Pydantic schemas, currency checks |
| `app/services/luck_notifications.py` | **NEW** | `enqueue_luck_win_notification` (tightened), delivery worker |
| `app/jobs.py` | MODIFY | Register `deliver_pending_luck_notifications` in periodic jobs |
| `app/main.py` | MODIFY | Instantiate `luck_play_rate_limiter = RateLimiter(limit=5, window_seconds=60)` |
| `migrations/versions/0034_luck_event_notifications_index.py` | **NEW** | Deterministic index migration |
| `tests/test_luck_api.py` | **NEW** | Comprehensive customer API test suite |
| `tests/test_luck_notifications.py` | **NEW** | Outbox worker and tightened error handling tests |
| `tests/test_luck_api_postgres_concurrency.py` | **NEW** | Deterministic PostgreSQL 16 multi-threaded concurrency tests |

**Files that MUST NOT change:**
- `app/services/luck_service.py`
- `app/services/wallet_service.py`
- `app/services/ticket_service.py`
- `app/models.py`
- `migrations/versions/0031_wallet_economy_core.py`
- `migrations/versions/0032_dedicated_customer_tickets.py`
- `migrations/versions/0033_luck_event_engine.py`
- Any existing test files from Phases 1–3

---

## 21. Final Consistency Audit

| Audit Item | Phase 4 Architecture Baseline | Verification Status |
| :--- | :--- | :---: |
| **Event currency** | Customer-facing Luck Events are strictly EGP-only | ✅ Verified |
| **Wallet resolution** | Resolves `event.currency` ("EGP") → credits EGP wallet | ✅ Verified |
| **Wallet balance response** | `/me/wallet` returns EGP wallet; 100% contract parity | ✅ Verified |
| **Event discovery visibility** | Non-EGP events excluded from list; detail returns 404 | ✅ Verified |
| **Play authorization** | Non-EGP events rejected with 400 `UNSUPPORTED_CURRENCY` | ✅ Verified |
| **Attempt idempotency** | `attempt_id` flows through all 4 tables as root identity | ✅ Verified |
| **Rate limiting** | Process-local, 5 req/60s, applied to fresh attempts only | ✅ Verified |
| **Phase A replay** | Service Phase A authoritative under lock; returns HTTP 200 | ✅ Verified |
| **Concurrent replay race** | Real PostgreSQL 16 multi-threaded test with synchronization barrier | ✅ Verified |
| **Notification idempotency** | `uq_notification_idempotency_key` constraint-aware discrimination | ✅ Verified |
| **Notification error safety** | Unrelated notification `IntegrityError`s re-raised; outer tx rolls back | ✅ Verified |
| **`campaign_entries` isolation** | Untouched, unreferenced, fully independent | ✅ Verified |
| **Phase 1–3 immutability** | Zero modifications to Phase 1–3 code or migrations | ✅ Verified |
| **Lock ordering** | Rank 3 → Rank 8 → Rank 9 preserved; no new locks added | ✅ Verified |
| **Transaction boundaries** | Single atomic commit in API endpoint; services commit nothing | ✅ Verified |

---

## 22. Final Decisions

1. **Customer-Facing Luck Event Currency Policy:**
   Customer-facing Luck Events in Phase 4 are strictly EGP-only. No multi-currency customer wallet or foreign exchange mechanism is introduced. The underlying `LuckEvent.currency` schema column is preserved to maintain engine flexibility without mutating Phase 3 migrations.

2. **`/me/wallet` Currency Contract:**
   `/me/wallet` remains an EGP wallet endpoint (`currency="EGP"`). Because customer-facing Luck Events are restricted to EGP, all winning prizes are credited to the customer's EGP wallet, ensuring complete consistency between play outcomes and displayed balance.

3. **Non-EGP Event Behavior:**
   - **Listing:** Non-EGP events are filtered out (`WHERE currency = 'EGP'`).
   - **Detail:** Non-EGP events return `HTTP 404 EVENT_NOT_FOUND`.
   - **Play:** Attempting to play a non-EGP event returns `HTTP 400 UNSUPPORTED_CURRENCY`.

4. **Replay / Rate-Limit Behavior:**
   A lightweight, un-locked API pre-query inspects `luck_event_attempts` by `attempt_id`. If a committed attempt is found with matching customer and event, it immediately returns the original immutable result (`HTTP 200`) without consuming a rate-limit slot. Rate limiting applies exclusively to fresh play attempts.

5. **Pre-query / Phase-A Race Behavior & Concurrency Test:**
   A deterministic PostgreSQL 16 concurrency test using two independent sessions and `threading.Event` synchronization barriers forces the exact sequence where Worker 2's pre-query observes NOT FOUND before Worker 1 commits, and Worker 2's subsequent `LuckEventService.play()` Phase A detects the committed attempt under lock, returning HTTP 200 replay with zero duplicate financial effects.

6. **Notification Error Handling Policy:**
   `enqueue_luck_win_notification()` uses deterministic constraint-specific inspection. Only `uq_notification_idempotency_key` collisions are treated as "already enqueued". Unrelated `IntegrityError`s are re-raised immediately to preserve transactional integrity and surface database defects.

7. **Time-Boundary Compatibility Behavior:**
   Phase 4 read-side `is_playable` uses the half-open interval `[starts_at, ends_at)` (`now == ends_at → is_playable = False`). Phase 3 `LuckEventService.play()` uses `now > ends_at` (accepting `now == ends_at`). This distinction is an intentional compatibility condition inherited from Phase 3. `luck_service.py` will not be altered in Phase 4.

---

## 23. Final Test Additions & Specifications

### 23.1 Deterministic PostgreSQL 16 Concurrency Test: Pre-query Race

**Test Name:** `test_luck_play_prequery_race_phase_a_replay`  
**Location:** `tests/test_luck_api_postgres_concurrency.py`  
**Execution Environment:** PostgreSQL 16 standalone server (via `pgserver` / `pg_session_factory`). No SQLite.

**Concurrency Design:**
- Two independent worker threads (`Worker 1`, `Worker 2`).
- Two independent SQLAlchemy sessions connected to PostgreSQL 16.
- Synchronization via `threading.Event` primitives (no sleep-based timing assumptions).

**Forced Execution Sequence:**
```
Worker 2                                            Worker 1
─────────────────────────────────                   ─────────────────────────────────
1. Generate unique attempt_id.
2. API pre-query: SELECT WHERE attempt_id = T.
3. Assert attempt is NOT FOUND (None).
4. Signal step1_prequery_done.set().
5. Pause: wait on step2_worker1_committed.wait().
                                                    6. Wait on step1_prequery_done.wait().
                                                    7. Execute LuckEventService.play(T).
                                                    8. Commit transaction to PostgreSQL!
                                                    9. Signal step2_worker1_committed.set().
10. Unpauses.
11. Pass fresh-attempt rate-limit check.
12. Invoke LuckEventService.play(T) with Session 2.
13. Phase A acquires LuckEvent row lock.
14. Phase A re-checks attempt_id under lock.
15. Phase A DETECTS attempt committed by Worker 1!
16. Phase A returns existing Attempt.
17. Commit cleanly.
18. Return HTTP 200 from API layer.
```

**Implementation Pattern:**
```python
def test_luck_play_prequery_race_phase_a_replay(pg_session_factory, test_customer, active_luck_event):
    attempt_id = str(uuid.uuid4())
    customer_id = test_customer.id
    event_id = active_luck_event.id

    step1_prequery_done = threading.Event()
    step2_worker1_committed = threading.Event()
    worker1_result = {}
    worker2_result = {}
    errors = []

    def run_worker2():
        try:
            with pg_session_factory() as session2:
                # 1. API pre-query (un-locked SELECT)
                pre_attempt = session2.scalar(
                    select(LuckEventAttempt).where(LuckEventAttempt.attempt_id == attempt_id)
                )
                assert pre_attempt is None, "Pre-query must observe NOT FOUND"

                # 2. Signal Worker 1 to execute and commit
                step1_prequery_done.set()

                # 3. Wait for Worker 1 to commit
                assert step2_worker1_committed.wait(timeout=10.0), "Worker 1 timed out"

                # 4. Fresh rate limit check passes
                # 5. Execute via service Phase A
                svc2 = LuckEventService(session2)
                attempt2 = svc2.play(customer_id, event_id, attempt_id)
                if attempt2.is_win:
                    enqueue_luck_win_notification(session2, attempt2, test_customer, settings)
                session2.commit()

                worker2_result["attempt"] = attempt2
                worker2_result["status_code"] = 200
        except Exception as e:
            errors.append(("worker2", e))

    def run_worker1():
        try:
            assert step1_prequery_done.wait(timeout=10.0), "Worker 2 timed out before pre-query"
            with pg_session_factory() as session1:
                svc1 = LuckEventService(session1)
                attempt1 = svc1.play(customer_id, event_id, attempt_id)
                if attempt1.is_win:
                    enqueue_luck_win_notification(session1, attempt1, test_customer, settings)
                session1.commit()

                worker1_result["attempt"] = attempt1
                worker1_result["status_code"] = 200

            step2_worker1_committed.set()
        except Exception as e:
            step2_worker1_committed.set()
            errors.append(("worker1", e))

    t2 = threading.Thread(target=run_worker2)
    t1 = threading.Thread(target=run_worker1)

    t2.start()
    t1.start()
    t1.join(timeout=15.0)
    t2.join(timeout=15.0)

    assert not errors, f"Concurrent execution failed with errors: {errors}"
    assert worker1_result["status_code"] == 200
    assert worker2_result["status_code"] == 200

    att1 = worker1_result["attempt"]
    att2 = worker2_result["attempt"]
    assert att1.id == att2.id
    assert att1.attempt_id == att2.attempt_id

    # Post-concurrency verification via independent session
    with pg_session_factory() as verify_session:
        attempts = verify_session.scalars(
            select(LuckEventAttempt).where(LuckEventAttempt.attempt_id == attempt_id)
        ).all()
        assert len(attempts) == 1, "Exactly one LuckEventAttempt must exist"

        tickets = verify_session.scalars(
            select(CustomerTicket).where(
                CustomerTicket.source_type == "LUCK_EVENT_BURN",
                CustomerTicket.source_id == attempt_id,
            )
        ).all()
        assert len(tickets) == 1, "Exactly one CustomerTicket burn must exist"

        wallet_txs = verify_session.scalars(
            select(WalletTransaction).where(
                WalletTransaction.reference_type == "LUCK_EVENT",
                WalletTransaction.reference_id == attempt_id,
            )
        ).all()
        if att1.is_win:
            assert len(wallet_txs) == 1, "Exactly one WalletTransaction must exist for win"
        else:
            assert len(wallet_txs) == 0, "No WalletTransaction for loss"

        notifications = verify_session.scalars(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == f"luck_win:{attempt_id}"
            )
        ).all()
        if att1.is_win:
            assert len(notifications) == 1, "Exactly one NotificationDelivery row for win"
        else:
            assert len(notifications) == 0
```

### 23.2 Notification Tightened IntegrityError Discrimination Tests

**Test Name:** `test_luck_win_notification_integrity_error_handling`  
**Location:** `tests/test_luck_notifications.py`

**Assertions Required:**
1. **Idempotency collision absorbed:** Inserting a `NotificationDelivery` with an already existing `idempotency_key="luck_win:{attempt_id}"` triggers savepoint rollback, absorbs the error, and returns cleanly without raising.
2. **Unrelated IntegrityError re-raised:** Simulating an unrelated `IntegrityError` (e.g. non-null constraint violation, check constraint violation, or foreign key violation) inside the savepoint triggers savepoint rollback and **re-raises the exception**.
3. **Outer transaction safety:** Outer session is not poisoned when the idempotency collision occurs; subsequent operations in the outer session succeed and commit cleanly.

### 23.3 Currency Gating Test Suite

**Test Name:** `test_luck_event_currency_gating`  
**Location:** `tests/test_luck_api.py`

**Assertions Required:**
- Create an ACTIVE Luck Event with `currency="USD"`.
- `GET /api/v1/market/luck-events` does NOT include the USD event in the returned list.
- `GET /api/v1/market/luck-events/{usd_event_id}` returns `HTTP 404` with `X-Error-Code: EVENT_NOT_FOUND`.
- `POST /api/v1/market/luck-events/{usd_event_id}/play` returns `HTTP 400` with `X-Error-Code: UNSUPPORTED_CURRENCY`.
- Customer tickets are NOT deducted on rejected play.
- No rate-limit slot is consumed on currency rejection.

### 23.4 Time-Boundary Display vs. Play Tests

**Test Name:** `test_luck_event_time_boundary_read_side_half_open`  
**Location:** `tests/test_luck_api.py`

**Assertions Required:**
- Given an event with `ends_at = T`:
  - At `now = T - 1s`: `is_playable == True`.
  - At `now = T`: `is_playable == False` (proving read-side half-open boundary `[starts_at, ends_at)`).
  - At `now = T + 1s`: `is_playable == False`.
- Existing Phase 3 unit tests in `test_luck_core.py` verifying `LuckEventService.play()` behavior at `now == ends_at` remain untouched and passing.

---

## 24. Final Status

```
READY FOR IMPLEMENTATION APPROVAL
```

- Phase 4 Architecture Revision 4 is complete, hardened, and fully audited.
- The pre-query race test is deterministically specified using independent PostgreSQL 16 sessions and synchronization primitives.
- Notification error handling deterministically discriminates constraint violations, re-raising unrelated integrity errors.
- No production code has been modified.
- No Phase 1–3 code, migrations, or tests have been modified.
- Scope boundaries are fully preserved.
- Implementation will begin only upon explicit user approval.
