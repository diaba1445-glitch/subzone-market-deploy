# Promotional Campaigns & Raffle Engine

## 1. Subsystem Architecture (Migration 0030)

The Promotional Campaigns subsystem enables time-delimited marketing raffles where customers earn tickets through real-world actions, culminating in a cryptographically auditable raffle draw:

```text
[ Campaign Setup: Draft -> Scheduled -> Active ]
                     │
                     ▼
       [ Customer Ticket Accumulation ]
       - Rule A: ANY_PURCHASE (1 Ticket)
       - Rule B: MIN_SPEND >= 500 EGP (3 Tickets)
       - Rule C: REFERRAL_PURCHASE (2 Tickets)
                     │
                     ▼
       [ Cumulative Ticket Snapshot Frozen ]
       (SHA-256 Hash Committed to Database)
                     │
                     ▼
       [ Cryptographic CSPRNG Draw Execution ]
       (Winner Selection with Commit-Reveal Audit Trail)
                     │
                     ▼
       [ Multi-Tier Winner Prize Fulfillment ]
       - 1st Place: Store Product / Custom Prize
       - 2nd Place: Digital Subscription Key
       - 3rd Place: Discount Coupon Voucher
```

---

## 2. Campaign Lifecycle States (`app/state_machine.py:CampaignStatus`)

```python
class CampaignStatus(StrEnum):
    DRAFT       = "DRAFT"
    SCHEDULED   = "SCHEDULED"
    ACTIVE      = "ACTIVE"
    ENDED       = "ENDED"
    DRAWING     = "DRAWING"
    DRAWN       = "DRAWN"
    CANCELLED   = "CANCELLED"
```

### Transition Rules (`CAMPAIGN_ALLOWED_TRANSITIONS`)
- `DRAFT` &rarr; `SCHEDULED`, `ACTIVE`, `CANCELLED`
- `SCHEDULED` &rarr; `ACTIVE`, `CANCELLED`
- `ACTIVE` &rarr; `ENDED`, `DRAWING`, `CANCELLED`
- `ENDED` &rarr; `DRAWING`, `CANCELLED`
- `DRAWING` &rarr; `DRAWN`, `ENDED` (on error recovery)
- `DRAWN` &rarr; Terminal state (no transitions allowed)

---

## 3. Cryptographic Commit-Reveal Protocol (BR-019)

To ensure absolute fairness and eliminate operator manipulation:

### Stage 1: The Snapshot Commit
1. Prior to drawing, `CampaignService` compiles all active `CampaignEntry` rows into cumulative ticket ranges:
   `[{"user_id": 10, "start": 1, "end": 5}, {"user_id": 12, "start": 6, "end": 10}]`.
2. Computes the canonical JSON string of this array.
3. Computes the SHA-256 hash: `snapshot_hash = hashlib.sha256(canonical_json).hexdigest()`.
4. Persists the record in `campaign_draw_snapshots`. The snapshot is now immutable.

### Stage 2: CSPRNG Secret Generation & Draw
1. Generates a 256-bit cryptographically secure random secret using `secrets.token_hex(32)`.
2. Computes `commit_hash = hashlib.sha256(secret.encode()).hexdigest()`.
3. Commits `CampaignDraw(status="DRAWING", commit_hash=commit_hash)`.
4. Derives pseudo-random ticket indices using the secret seed.
5. Maps selected indices to users using binary search over the snapshot intervals.

### Stage 3: The Reveal
1. Saves selected winners into `campaign_winners`.
2. Publishes the secret seed in `CampaignDraw.revealed_secret`.
3. Sets `CampaignDraw.status = "COMPLETED"`.
4. Any auditor can independently verify that:
   - `hashlib.sha256(revealed_secret) == commit_hash`.
   - The winners produced match the snapshot intervals deterministically.

---

## 4. Administrative Endpoints (`app/admin/campaigns.py`)

- `GET /api/v1/admin/campaigns`: Lists campaigns with ticket and participant stats.
- `POST /api/v1/admin/campaigns`: Creates campaign with rules and tiered prizes.
- `GET /api/v1/admin/campaigns/{id}`: Returns detailed overview and prize ranking.
- `PUT /api/v1/admin/campaigns/{id}`: Updates campaign details and schedule.
- `POST /api/v1/admin/campaigns/{id}/activate`: Sets campaign to `ACTIVE`.
- `POST /api/v1/admin/campaigns/{id}/simulate`: Performs a mock draw without committing winners (returns sample distributions).
- `POST /api/v1/admin/campaigns/{id}/draw`: Executes the live cryptographic commit-reveal draw.
- `GET /api/v1/admin/campaigns/{id}/winners`: Lists winning tickets, claim references, and fulfillment states.
- `PUT /api/v1/admin/campaigns/winners/{id}/claim-status`: Updates claim status (`PENDING_CLAIM` &rarr; `CLAIMED`).
