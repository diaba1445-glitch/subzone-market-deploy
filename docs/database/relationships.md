# Entity Relationships & ER Diagram

## 1. Relational Entity-Relationship Diagram

```mermaid
erDiagram
    User ||--o{ Order : places
    User ||--o{ Referral : "refers (as referrer)"
    User ||--o{ ReferralChance : holds
    User ||--o{ GiveawayParticipant : enters
    User ||--o{ GiveawayAttempt : tries
    User ||--o{ GiveawayWinner : wins
    User ||--o{ CampaignEntry : earns
    User ||--o{ CampaignParticipant : has_tickets
    User ||--o{ CampaignWinner : wins
    User ||--o{ PromoCodeUsage : redeems

    Provider ||--o{ Product : offers
    Provider ||--o{ ResourceProduct : reports
    Provider ||--o{ CatalogChange : proposes
    Provider ||--o{ SupplierOrder : fulfills

    Category ||--o{ Product : contains

    Product ||--o{ Order : ordered_as
    Product ||--o{ ResourceProduct : mapped_to
    Product ||--o{ CatalogChange : target_of
    Product ||--o{ Giveaway : prize_for
    Product ||--o{ CampaignPrize : offered_as
    Product ||--o{ BroadcastDraft : relates_to

    Order ||--|| Payment : paid_via
    Order ||--|| SupplierOrder : fulfilled_by
    Order ||--o{ PaymentTransaction : generates
    Order ||--o{ SupplierTransaction : incurs
    Order ||--o{ RefundTransaction : refunds
    Order ||--o{ NotificationDelivery : dispatches
    Order ||--o{ AuditLog : audited_by
    Order ||--o| PromoCodeUsage : applies

    CheckoutSession ||--o| Order : initializes
    CheckoutSession ||--o| PromoCode : applies

    Giveaway ||--o{ GiveawayTicket : contains
    Giveaway ||--o{ GiveawayParticipant : tracks
    Giveaway ||--o{ GiveawayWinner : produces
    Giveaway ||--o{ GiveawayAttempt : logs

    GiveawayTicket ||--o| GiveawayWinner : awards

    Campaign ||--o{ CampaignRule : specifies
    Campaign ||--o{ CampaignPrize : offers
    Campaign ||--o{ CampaignEntry : awards
    Campaign ||--o{ CampaignParticipant : aggregates
    Campaign ||--|| CampaignDrawSnapshot : freezes
    Campaign ||--|| CampaignDraw : executes
    Campaign ||--o{ CampaignWinner : produces

    CampaignRule ||--o{ CampaignEntry : validates
    CampaignPrize ||--o{ CampaignWinner : designates

    CampaignDraw ||--o{ CampaignWinner : selects

    Referral ||--o{ ReferralChance : grants

    PromoCode ||--o{ PromoCodeUsage : logs

    AdminUser ||--o{ AdminSession : establishes
    AdminUser ||--o{ AdminAuditLog : generates
    AdminUser ||--o{ AdminTelegramLoginTicket : issues
    AdminUser ||--o{ BroadcastDraft : reviews

    SupportConversation ||--o{ SupportMessage : contains
```

---

## 2. Foreign Key Cascade & Deletion Strategies

| Parent Entity | Child Entity | Foreign Key Column | On-Delete Strategy | Architectural Rationale |
| :--- | :--- | :--- | :--- | :--- |
| `Category` | `Product` | `category_id` | `SET NULL` | Archiving or removing a category must never cascade-delete live products. |
| `Product` | `Order` | `product_id` | `RESTRICT` | Orders preserve immutable product references; products with historical orders cannot be hard-deleted. |
| `Order` | `Payment` | `order_id` | `CASCADE` / 1-to-1 | A payment record belongs strictly to its parent order. |
| `Order` | `SupplierOrder` | `order_id` | `CASCADE` / 1-to-1 | Supplier fulfillment records belong strictly to their parent order. |
| `Giveaway` | `GiveawayTicket` | `giveaway_id` | `CASCADE` | Deleting a draft giveaway cascades to its pre-generated ticket pool. |
| `Campaign` | `CampaignEntry` | `campaign_id` | `CASCADE` | Ticket ledger entries belong to the campaign scope. |
| `AdminUser` | `AdminSession` | `admin_user_id` | `CASCADE` | Deactivating an admin user immediately invalidates all active web sessions. |
