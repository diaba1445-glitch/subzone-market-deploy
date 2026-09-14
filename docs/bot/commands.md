# Telegram Bot Commands Reference

This document catalogs every Telegram command registered in the Subzone Store Bot codebase (`app/telegram.py:_handle_command`).

---

## 1. Customer Commands Matrix

| Trigger | Aliases | Handler Function | Permission | Arguments | Description & Side Effects |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `/start` | `/store`, `/menu`, `/home`, `/cancel` | `_show_store()` | Public | Optional `ref_<id>` | Clears active conversation states, abandons pending checkouts, and opens the main store category menu. If `ref_` argument is present, registers a referral relation. |
| `/market` | `/app` | `_show_market_miniapp()` | Public | None | Displays a banner and an inline button configured with `web_app={"url": miniapp_url}` to open the Telegram Mini App. |
| `/orders` | `/myorders` | `_show_orders()` | Public | None | Renders paginated list of the customer's orders with status badges and digital delivery access. |
| `/payments` | `/wallet` | `_show_payments()` | Public | None | Displays accepted payment methods (Vodafone Cash, Orange Cash, Etisalat Cash) and transfer guidelines. |
| `/offers` | `/promotions` | `_show_offers()` | Public | None | Displays the store promotion banner configured in `PromotionsSettings`. |
| `/giveaways` | `/giveaway` | `_show_giveaways()` | Public | None | Displays active instant-win giveaways with prize descriptions and ticket attempt buttons. |
| `/redeem` | `/promocode`, `/code` | `_handle_promocode_redemption()` | Public | Optional `<code>` | Prompts for or applies a standalone promo code for discounts or giveaway tickets. |
| `/referral` | `/referrals`, `/invite`, `/share` | `_show_referral_hub()` | Public | None | Displays customer's referral link, friend count, and lucky box reward status. |
| `/account` | `/profile` | `_show_account()` | Public | None | Shows customer registration date, lifetime spend, order count, and language. |
| `/support` | `/help` | `_show_support()` | Public | None | Displays support instructions and direct link to the Subzone Support Bot. |

---

## 2. Administrator Commands Matrix

> [!IMPORTANT]
> All commands in this section require `telegram_user_id` to be present in `settings.admin_telegram_ids`. Unauthorized users executing these commands are silently routed to `_show_store()`.

| Trigger | Aliases | Handler Function | Arguments | Description & Side Effects |
| :--- | :--- | :--- | :--- | :--- |
| `/admin` | — | `_show_admin_menu()` | None | Opens the in-chat admin control center with operational action buttons. |
| `/dashboard` | `/admin_dashboard` | `_handle_command()` | None | Generates a 90-second single-use login ticket and sends a Web App button launching the Next.js Web Admin Dashboard. |
| `/catmgr` | `/catalogs`, `/catalog` | `_render_catmgr_providers()` | None | Opens the multi-provider catalog management menu to inspect supplier products. |
| `/reorder` | `/reorderproducts` | `_render_admin_reorder_list()` | None | Opens paginated interface to adjust the `display_order` sequence of products. |
| `/pricing` | — | `_render_pricing_settings()` | None | Displays current global pricing parameters (`default_markup`, `min_profit`, `gateway_fee`, `risk_reserve`). |
| `/setmarkup` | — | `_handle_command()` | `<percent>` (e.g. `20`) | Updates `PricingSettings.default_markup_percent` for future catalog calculations. |
| `/setminprofit` | — | `_handle_command()` | `<egp>` (e.g. `50`) | Updates `PricingSettings.min_profit_egp` threshold. |
| `/setgatewayfee` | — | `_handle_command()` | `<percent>` (e.g. `2.5`) | Updates `PricingSettings.estimated_gateway_fee_percent`. |
| `/setriskreserve` | — | `_handle_command()` | `<egp>` (e.g. `5`) | Updates `PricingSettings.risk_reserve_egp`. |
| `/setprice` | `/changeprice` | `_handle_command()` | `<product_id> <price>` | Sets a manual customer price override with server-side profitability validation. |
| `/clearprice` | — | `_handle_command()` | `<product_id>` | Removes manual price override, reverting product to calculated suggested price. |
| `/priceinfo` | — | `_handle_command()` | `<product_id>` | Returns full mathematical price breakdown: supplier cost, markup, fee, margin, profit. |
| `/hideproduct` | — | `_handle_command()` | `[product_id]` | Sets `Product.store_visible = False`, hiding the product from the customer catalog. |
| `/showproduct` | — | `_handle_command()` | `[product_id]` | Sets `Product.store_visible = True`, restoring customer catalog visibility. |
| `/renameproduct` | `/rename` | `_handle_command()` | `[product_id]` | Sets or prompts for `Product.custom_name` override for presentation. |
| `/sync` | `/syncall` | `_handle_command()` | `[insightx \| reseller]` | Triggers manual catalog synchronization for one or all active configured providers. |
| `/export_sales` | `/exportsales` | `_handle_command()` | `[today \| 7d \| 30d]` | Generates and sends a formatted `.xlsx` Excel sales report directly in chat. |
| `/broadcast` | — | `_handle_command()` | `[text]` | Prompts for or validates an announcement message, showing preview before bulk delivery. |
