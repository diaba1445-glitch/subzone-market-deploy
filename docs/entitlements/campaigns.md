# Campaign Ticket Entitlements & Qualification

## 1. Ticket Qualification Architecture (`app/services/campaign_service.py`)

Promotional campaigns award raffle ticket entitlements to customers upon completing designated qualifying actions:

```text
       Qualifying Event Trigger
  (Order Paid / Friend Referred)
                 │
                 ▼
[ Evaluate Active Campaign Rules (CampaignRule) ]
- ANY_PURCHASE: Awards fixed tickets on any fulfilled order
- MIN_SPEND: Awards tickets if order amount >= min_order_amount
- REFERRAL_JOIN: Awards tickets when friend joins via /start ref_...
- REFERRAL_PURCHASE: Awards tickets when referred friend places first order
                 │
                 ▼
[ Check Per-User Ticket Caps (max_tickets_per_user) ]
                 │
                 ▼
[ Insert Immutable CampaignEntry (status="ACTIVE") ]
(UniqueConstraint: campaign_id, source_type, source_id, rule_id)
                 │
                 ▼
[ Increment Materialized Counter: CampaignParticipant.total_tickets ]
```

---

## 2. Ticket Ledger Entities (`app/models.py`)

### 2.1 `CampaignEntry` (Immutable Audit Ledger)
Every ticket awarded is recorded with full provenance:
- `campaign_id`: Linked campaign.
- `user_id`: Owning customer.
- `rule_id`: Rule that granted the tickets.
- `tickets_count`: Number of tickets issued (e.g. 1, 5).
- `source_type`: Originating domain (`ORDER`, `REFERRAL`, `MANUAL_ADMIN`, `PROMO_CODE`).
- `source_id`: Originating record ID (e.g. `order.id` or `referral.id`).
- `status`:
  - `ACTIVE`: Eligible for upcoming raffle draws.
  - `VOIDED`: Cancelled by administrator.
  - `REVERSED`: Deducted due to order refund or cancelled referral.

### 2.2 `CampaignParticipant` (Materialized Aggregate Cache)
To ensure high-performance ticket range calculations during draw execution, the total active tickets per user are materialized in `campaign_participants`:
- `total_tickets`: Cumulative count of active tickets.
- `last_ticket_at`: Timestamp of most recent ticket award.

---

## 3. Winning Entitlement & Claim Lifecycle

When a campaign executes its cryptographic draw:
1. Winning tickets generate `CampaignWinner` records.
2. Each winner is assigned a cryptographically unique `claim_reference` (e.g. `CLM-9824-ABCD`).
3. For digital store prizes (`PrizeType.PRODUCT`), an automatic order or delivery code is provisioned.
4. For custom physical/cash prizes (`PrizeType.CUSTOM`), the winner presents the `claim_reference` to support agents.
5. Lifecycle states: `PENDING_CLAIM` &rarr; `CONTACTED` &rarr; `CLAIMED` (or `CANCELLED`).
