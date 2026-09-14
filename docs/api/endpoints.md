# Complete API Endpoint Reference

This index enumerates all HTTP endpoints registered across the Subzone FastAPI backend.

---

## 1. Public & Core Endpoints (`app/api.py`)

| Method | Endpoint | Auth Required | Purpose | Request Body | Response Body |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `GET` | `/health` | None | Service & integration health status | None | `{"status": "ok", "database": true, ...}` |
| `GET` | `/api/catalog` | None | Public products list | None | `list[ProductResponse]` |
| `POST` | `/webhooks/payment` | HMAC / Verify | Payment gateway callback | JSON webhook | `{"status": "ok", ...}` |
| `POST` | `/api/webhooks/payment`| HMAC / Verify | Alias for payment webhook | JSON webhook | `{"status": "ok", ...}` |

---

## 2. Customer Telegram Mini App API (`app/customer_api.py` &rarr; `/api/v1/market`)

| Method | Endpoint | Auth Required | Purpose | Request Body | Response Body |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `POST` | `/auth/telegram` | Telegram initData | Authenticates initData & issues session JWT | `{"init_data": "..."}` | `CustomerProfileResponse` |
| `GET` | `/config` | Optional JWT | Returns public store settings (currency, etc.) | None | `MarketConfigResponse` |
| `GET` | `/categories` | Optional JWT | Lists categories with active product counts | None | `list[MarketCategoryResponse]` |
| `GET` | `/products` | Optional JWT | Searchable catalog with custom emojis & stock | None | `list[MarketProductItemResponse]` |
| `GET` | `/products/{id}` | Optional JWT | Product detail with required input fields | None | `MarketProductDetailResponse` |
| `POST` | `/promocodes/validate`| Optional JWT | Validates promo code discount against cart | `PromoValidateRequest` | `PromoValidateResponse` |
| `POST` | `/checkout` | Required JWT | Initiates purchase and creates gateway payment | `MarketCheckoutRequest` | `MarketCheckoutResponse` |
| `GET` | `/orders` | Required JWT | Customer order history | None | `list[MarketOrderSummaryResponse]` |
| `GET` | `/orders/{id}` | Required JWT | Order detail with digital delivery keys | None | `MarketOrderDetailResponse` |
| `POST` | `/orders/{id}/cancel` | Required JWT | Cancels a pending order | None | `{"status": "CANCELLED"}` |
| `GET` | `/account` | Required JWT | Customer spend metrics & referral stats | None | `MarketAccountResponse` |
| `GET` | `/giveaways` | Optional JWT | Lists active giveaways | None | `list[MarketGiveawaySummary]` |
| `GET` | `/giveaways/{id}` | Optional JWT | Giveaway details, prizes, and ticket chances | None | `MarketGiveawayDetailResponse` |
| `POST` | `/giveaways/{id}/pick`| Required JWT | Draws a ticket in an instant giveaway | None | `GiveawayPickResponse` |
| `POST` | `/promocodes/redeem` | Required JWT | Standalone promo code redemption | `PromoRedeemRequest` | `PromoRedeemResponse` |
| `GET` | `/referrals/boxes` | Required JWT | Returns available lucky boxes count | None | `LuckyBoxesResponse` |
| `POST` | `/referrals/boxes/open`| Required JWT | Opens a lucky box for instant prize | None | `OpenLuckyBoxResponse` |
| `GET` | `/campaigns/active` | Optional JWT | Returns active promotional campaigns | None | `list[MarketCampaignSummary]` |

---

## 3. Administration Authentication API (`app/admin_auth_api.py` &rarr; `/api/v1/admin/auth`)

| Method | Endpoint | Auth Required | Purpose | Request Body | Response Body |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `POST` | `/login` | None (Rate-limited)| Authenticates admin; sets session cookies | `AdminLoginRequest` | `AdminUserResponse` |
| `POST` | `/logout` | Admin Session | Terminates session; clears cookies | None | `AdminLogoutResponse` |
| `GET` | `/me` | Admin Session | Returns current admin profile | None | `AdminUserResponse` |
| `GET` | `/csrf` | None | Returns / sets CSRF cookie | None | `CSRFTokenResponse` |
| `POST` | `/telegram/ticket` | `ADMIN_API_KEY` | Creates 90s single-use login ticket | `TelegramTicketCreateRequest` | `TelegramTicketCreateResponse` |
| `POST` | `/telegram/exchange`| Ticket Hash | Exchanges ticket for session cookie | `TelegramTicketExchangeRequest` | `AdminUserResponse` |

---

## 4. Administration Domain Endpoints (`app/admin/*` &rarr; `/api/v1/admin`)

| Domain | Method | Endpoint | Purpose | Request / Response |
| :--- | :--- | :--- | :--- | :--- |
| **Products** | `GET` | `/products` | Server-side paginated catalog | Query params &rarr; `AdminProductListResponse` |
| **Products** | `GET` | `/products/{id}` | Detailed product inspection | Returns `AdminProductDetailResponse` |
| **Products** | `POST` | `/products` | Creates custom product | `AdminProductCreate` &rarr; `AdminProductDetailResponse` |
| **Products** | `PATCH`| `/products/{id}` | Updates metadata (custom name, etc.) | `AdminProductPatch` &rarr; `AdminProductDetailResponse` |
| **Products** | `PATCH`| `/products/reorder` | Batch updates display sequence | `ProductReorderBatchRequest` &rarr; 200 OK |
| **Products** | `DELETE`| `/products/{id}` | Soft-archives product | Returns 204 No Content |
| **Categories**| `GET` | `/categories` | Lists categories with product counts | Returns `list[AdminCategoryResponse]` |
| **Categories**| `POST` | `/categories` | Creates new category | `AdminCategoryCreate` &rarr; `AdminCategoryResponse` |
| **Categories**| `PATCH`| `/categories/{id}` | Updates category details | `AdminCategoryPatch` &rarr; `AdminCategoryResponse` |
| **Categories**| `DELETE`| `/categories/{id}` | Protected category deletion | Returns 204 No Content (409 if has products) |
| **Pricing** | `GET` | `/pricing/settings` | Gets global pricing parameters | Returns `AdminPricingSettingsResponse` |
| **Pricing** | `PATCH`| `/pricing/settings` | Updates global pricing parameters | `AdminPricingSettingsUpdate` &rarr; Response |
| **Pricing** | `POST` | `/pricing/settings/reset`| Reverts parameters to `.env` | Returns 200 OK |
| **Pricing** | `PATCH`| `/pricing/products/{id}`| Sets/clears product price override | `ProductPriceOverrideUpdate` &rarr; Response |
| **Orders** | `GET` | `/orders` | Searchable, paginated orders | Query params &rarr; `AdminOrderListResponse` |
| **Orders** | `GET` | `/orders/{id}` | Order detail & financial snapshot | Returns `AdminOrderDetailResponse` |
| **Orders** | `PATCH`| `/orders/{id}` | State transition with reason | `AdminOrderPatch` &rarr; `AdminOrderPatchResponse` |
| **Customers** | `GET` | `/customers` | Paginated customer directory | Query params &rarr; `AdminCustomerListResponse` |
| **Customers** | `GET` | `/customers/{id}` | Customer profile & lifetime spend | Returns `AdminCustomerDetailResponse` |
| **Promotions**| `GET` | `/promotions` | Gets current announcement banner | Returns `AdminPromotionsResponse` |
| **Promotions**| `PUT` | `/promotions` | Updates announcement banner text | `AdminPromotionsUpdate` &rarr; Response |
| **Promotions**| `DELETE`| `/promotions` | Reverts banner to default text | Returns `AdminPromotionsResponse` |
| **Promo Codes**| `GET` | `/promocodes` | Lists coupons & usage stats | Returns `PromoCodeListResponse` |
| **Promo Codes**| `POST` | `/promocodes` | Creates discount coupon | `PromoCodeCreateSchema` &rarr; Created |
| **Promo Codes**| `GET` | `/promocodes/{id}/usages`| Historical usage audit ledger | Returns `PromoCodeUsageResponse` |
| **Giveaways** | `GET` | `/giveaways` | Lists giveaways & tickets | Returns `AdminGiveawayListResponse` |
| **Giveaways** | `POST` | `/giveaways` | Creates giveaway with pre-selected tickets | `AdminGiveawayCreate` &rarr; Response |
| **Giveaways** | `PATCH`| `/giveaways/{id}` | Lifecycle transition (activate/pause) | `AdminGiveawayPatch` &rarr; Response |
| **Giveaways** | `GET` | `/giveaways/{id}/winners`| Lists pre-selected winning tickets | Returns `AdminGiveawayWinnersResponse` |
| **Campaigns** | `GET` | `/campaigns` | Lists promotional raffles | Returns `list[AdminCampaignResponse]` |
| **Campaigns** | `POST` | `/campaigns` | Creates campaign & rules | `AdminCampaignCreate` &rarr; Response |
| **Campaigns** | `POST` | `/campaigns/{id}/simulate`| Mock draw without committing | Returns sample distributions |
| **Campaigns** | `POST` | `/campaigns/{id}/draw`| Live commit-reveal CSPRNG draw | Returns `CampaignDrawResultResponse` |
| **Approvals** | `GET` | `/catalog-approvals` | Staged supplier change queue | Returns `list[CatalogChangeResponse]` |
| **Approvals** | `POST` | `/catalog-approvals/{id}/approve`| Approves change & updates catalog | Returns `CatalogChangeResponse` |
| **Approvals** | `POST` | `/catalog-approvals/{id}/reject`| Rejects change with note | Returns `CatalogChangeResponse` |
| **Broadcast** | `GET` | `/broadcast/stats` | Target audience size | Returns `BroadcastStatsResponse` |
| **Broadcast** | `POST` | `/broadcast/preview`| Sends test preview to admin | `BroadcastPreviewRequest` &rarr; Response |
| **Broadcast** | `POST` | `/broadcast` | Sends bulk broadcast to all users | `BroadcastRequest` &rarr; `BroadcastResponse` |
| **Broadcast** | `GET` | `/broadcast/drafts` | Draft approval queue | Returns `BroadcastDraftsListResponse` |
| **Broadcast** | `POST` | `/broadcast/drafts/{id}/approve`| Approves and sends draft | Returns `BroadcastResponse` |
| **Analytics** | `GET` | `/analytics/overview`| High-level store financials | Returns `AdminAnalyticsOverview` |
| **Analytics** | `GET` | `/analytics/sales` | Daily sales time series (max 366d) | Returns `AdminSalesResponse` |
| **Analytics** | `GET` | `/analytics/products`| Top products by revenue | Returns `AdminProductsAnalyticsResponse` |
| **Analytics** | `GET` | `/analytics/customers`| Customer acquisition cohorts | Returns `AdminCustomersAnalyticsResponse` |
