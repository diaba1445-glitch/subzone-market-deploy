# Marketing, Promotions & Incentives Overview

## 1. Subsystem Architecture

Subzone features an interconnected suite of promotional, loyalty, and incentive mechanisms designed to drive customer acquisition and retention:

```text
+─────────────────────────────────────────────────────────────────────────────+
|                        PROMOTIONS & INCENTIVES SUITE                        |
+─────────────────────────────────────────────────────────────────────────────+
                                       │
         ┌───────────────────┬─────────┴─────────┬───────────────────┐
         ▼                   ▼                   ▼                   ▼
   [ Promo Codes ]     [ Campaigns ]      [ Giveaways ]       [ Referrals ]
   - Percentage /      - Purchase /       - Pre-selected      - Tier-1 joins
     Fixed discounts     Referral rules     random tickets    - Tier-2 purchases
   - Non-monetary      - CSPRNG commit-   - Instant luck      - Anti-fraud
     rewards (keys)      reveal draw        ticket picks        guards
   - Below-cost        - Multi-tier       - Automatic winner  - Lucky box
     safeguards          prize ranks        broadcasts          opening
```

---

## 2. Core Functional Pillars

1. **Promo Code Engine (`PromoCode`, `PromoCodeUsage`)**:
   - Vouchers offering monetary discounts (`PERCENTAGE`, `FIXED_AMOUNT`) or non-monetary rewards (`GIVEAWAY_CHANCE`, `PRODUCT`, `MESSAGE`).
   - Enforces per-user usage limits and below-cost safeguards.
2. **Promotional Campaigns & Raffle Engine (`Campaign`, `CampaignDraw`)**:
   - Multi-week or multi-month marketing campaigns with tiered prizes (1st, 2nd, 3rd place).
   - Cryptographically auditable CSPRNG-SHA256 commit-reveal raffle draw.
3. **Instant Giveaways (`Giveaway`, `GiveawayTicket`)**:
   - Instant-win ticket draws where winning numbers are pre-selected at creation time.
4. **Referral Program (`Referral`, `ReferralChance`, `ReferralSettings`)**:
   - Two-tier referral tree incentivizing friend invitations and first orders.
5. **Pricing Engine (`PricingSettings`, `PricingRule`)**:
   - Global markup, gateway fee, and risk reserve calculation with admin overrides.
