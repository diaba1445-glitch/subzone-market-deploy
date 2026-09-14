# Access Packs & Bundled Entitlements Analysis

## 1. Architectural Audit Status

> [!IMPORTANT]
> **STATUS: NOT IMPLEMENTED / UNKNOWN CONCEPT IN CURRENT REPOSITORY**
> 
> A thorough inspection of all SQLAlchemy models (`app/models.py`), Alembic migrations (`migrations/versions/0001` through `0030`), and service logic confirms that **no entity named `AccessPack`, `Access_Pack`, or `EntitlementPack` exists** in the Subzone codebase.

---

## 2. Current Implementation: How Access Is Actually Granted

In lieu of an abstract "Access Pack" table, Subzone implements direct digital product delivery and campaign reward structures:

| Feature | Code Representation | How Access Is Delivered |
| :--- | :--- | :--- |
| **Single Digital Key** | `Product.delivery_type = "CDK"` | Direct supplier license key returned in `delivery_result["codes"]`. |
| **Multi-Quantity Licenses** | `Order.quantity > 1` | Multiple keys returned in the `codes[]` array corresponding to quantity. |
| **Team Invite Seat** | `Product.delivery_type = "team_invite"` | External supplier invites customer email address to organization workspace. |
| **Campaign Reward Prize** | `CampaignPrize.prize_type = "PRODUCT"` | Winning ticket generates an order or manual claim reference for the product. |
| **Referral Lucky Box** | `ReferralChance.tier = "LUCKY_BOX"` | Instant-win spin grants discount voucher or giveaway ticket chance. |

---

## 3. Design Blueprint: Implementing "Access Packs" in Future Sprints

If product owners require bundled subscription packs (e.g. "Creator Pack: ChatGPT + Canva + Midjourney"):

1. **Recommended Schema**:
   ```text
   access_packs:
     id, name, slug, price_egp, is_active
   
   access_pack_items:
     id, pack_id (FK), product_id (FK), quantity
   
   user_pack_entitlements:
     id, user_id (FK), pack_id (FK), order_id (FK), status, expires_at
   ```
2. **Fulfillment Orchestration**:
   - `FulfillmentService` would expand the pack into individual supplier orders for each item in `access_pack_items`.
   - Each supplier order would fulfill independently, aggregating activation keys into a unified customer delivery card.
