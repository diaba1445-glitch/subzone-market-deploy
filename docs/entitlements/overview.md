# Entitlements & Access Management Overview

## 1. Domain Definition

In the Subzone Store Bot architecture, **entitlements** describe the authorization and access granted to customers upon purchasing products, redeeming promotional codes, or participating in campaigns:

```text
+─────────────────────────────────────────────────────────────────────────────+
|                         CUSTOMER ENTITLEMENT MODELS                         |
+─────────────────────────────────────────────────────────────────────────────+
                                       │
         ┌─────────────────────────────┼─────────────────────────────┐
         ▼                             ▼                             ▼
[ Digital Goods Delivery ]    [ Promotional Tickets ]       [ Referral Chances ]
- CDK Activation Codes        - Campaign Entries (Raffle)   - Tier-1 Lucky Boxes
- Team Invite Email Seats     - Giveaway Draw Tickets       - Tier-2 Order Rewards
- Lifetime Order Access       - Winner Prize Claims         - Promo Vouchers
```

---

## 2. Fulfillment vs Access Entitlements

1. **Digital Good Entitlements (CDK / Keys)**:
   - Synchronously delivered digital tokens granting external software licenses (e.g. software keys, game keys).
   - Once fulfilled, the entitlement is immutable and accessible permanently via `/orders` or the Mini App order screen.
2. **Account Provisioning Entitlements (Team Invites)**:
   - Account-linked access (e.g. ChatGPT Plus Team Workspace, Canva Pro Team).
   - Granted by transmitting customer email credentials to the supplier API.
3. **Marketing & Event Entitlements (Campaigns & Giveaways)**:
   - Customers earn lottery/raffle tickets through qualifying purchases (`CampaignEntry`) or friend invitations (`ReferralChance`).
   - Winning tickets grant direct product entitlements or custom support claims.
