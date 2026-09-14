# Telegram Inline Keyboard Callbacks

This document catalogs all inline keyboard callback query patterns handled by `app/telegram.py:_handle_callback()`.

---

## 1. Customer Store & Checkout Callbacks

| Callback Pattern | Parameters | Handler / Target | Permission | DB Effects & Side Effects |
| :--- | :--- | :--- | :--- | :--- |
| `store` | None | `_show_store()` | Public | Abandons pending checkout session; renders root store category menu. |
| `cat:{cat_id}` | `cat_id: int` | `_show_category()` | Public | Renders page 1 of products belonging to category `cat_id`. |
| `cat_page:{cat_id}:{page}` | `cat_id: int, page: int` | `_show_category()` | Public | Renders specific page of products in category without full cache flush. |
| `cat_refresh:{cat_id}:{page}`| `cat_id: int, page: int` | `_show_category()` | Public | Bypasses local product cache, forces DB re-fetch, and answers callback with "Catalog refreshed". |
| `prod:{prod_id}:{page}` | `prod_id: int, page: int` | `_show_product()` | Public | Displays product detail view with description, price, and quantity selectors. |
| `prod_qty:{pid}:{qty}:{page}`| `pid: int, qty: int, page: int`| `_show_product()` | Public | Updates selected quantity on the product card without reloading the entire view. |
| `buy:{pid}:{qty}` | `pid: int, qty: int` | `_start_checkout()` | Public | Creates/refreshes `CheckoutSession`. If `is_team_invite`, initiates input collection; otherwise opens wallet selection. |
| `input_confirm:{session_id}`| `session_id: str` | `_choose_wallet()` | Public | Confirms collected buyer inputs; proceeds to wallet selection menu. |
| `input_reenter:{session_id}`| `session_id: str` | `_send_field_prompt()`| Public | Clears `CheckoutSession.collected_inputs` and prompts for the first field again. |
| `input_cancel:{session_id}` | `session_id: str` | `_abandon_active_checkout_session()` | Public | Cancels input collection and marks `CheckoutSession` as ABANDONED. |
| `wallet:{session_id}:{method}`| `session_id: str, method: str` | `_handle_wallet_selection()` | Public | Records `wallet_method` (`vf_cash`, `or_cash`, `et_cash`) and prompts customer to send their wallet number. |
| `wallet_cancel:{session_id}`| `session_id: str` | `_show_store()` | Public | Abandons checkout session and returns customer to the store menu. |

---

## 2. Customer Self-Service Callbacks

| Callback Pattern | Parameters | Handler / Target | Permission | DB Effects & Side Effects |
| :--- | :--- | :--- | :--- | :--- |
| `orders` | None | `_show_orders()` | Public | Renders page 1 of customer's historical orders. |
| `orders_page:{page}` | `page: int` | `_show_orders()` | Public | Navigates to page `page` of the customer's order history. |
| `order:{order_id}` | `order_id: int` | `_show_order_detail()`| Owner only | Displays detailed order breakdown, delivery credentials (if fulfilled), and support link. |
| `correction_prompt:{order_id}`| `order_id: int` | `_prompt_input_correction()` | Owner only | Initiates interactive correction loop for an order stuck in `FULFILLMENT_REVIEW`. |
| `correction_cancel:{order_id}`| `order_id: int` | `_show_order_detail()`| Owner only | Cancels interactive input correction and returns to order detail. |
| `giveaways` | None | `_show_giveaways()` | Public | Displays active store giveaways. |
| `gw_detail:{giveaway_id}` | `giveaway_id: int` | `_show_giveaway_detail()` | Public | Displays giveaway prize information, win probability, and "Try My Luck" button. |
| `gw_pick:{giveaway_id}` | `giveaway_id: int` | `_handle_giveaway_pick()` | Public | Records a ticket draw attempt in `GiveawayAttempt`. If winning ticket, creates `GiveawayWinner`. |
| `referral_hub` | None | `_show_referral_hub()` | Public | Renders customer's referral dashboard, stats, and active lucky box count. |
| `lucky_open` | None | `_handle_open_lucky_box()` | Public | Consumes an available `ReferralChance` and grants instant prize/discount. |

---

## 3. Administrator Callbacks

> [!IMPORTANT]
> Handlers verify `_is_admin(user["id"])` before executing. Unauthorized callbacks are rejected.

| Callback Pattern | Parameters | Handler / Target | DB Effects & Side Effects |
| :--- | :--- | :--- | :--- |
| `admin_menu` | None | `_show_admin_menu()` | Returns to root administrator menu. |
| `admin:catmgr` | None | `_render_catmgr_providers()` | Renders provider list (InsightX, Reseller) with product counts. |
| `admin:catmgr:prov:{slug}:{page}` | `slug: str, page: int` | `_render_catmgr_product_list()` | Renders provider's products with visibility and price override indicators. |
| `admin:catmgr:prod:{id}:{slug}:{page}`| `id: int, slug: str, page: int` | `_render_catmgr_product_detail()`| Renders admin product inspection card with price and rename actions. |
| `admin:catmgr:hide:{id}:{slug}:{page}`| `id: int, slug: str, page: int` | `_handle_catmgr_hide()` | Toggles `Product.store_visible = False` and updates card. |
| `admin:catmgr:pub:{id}:{slug}:{page}` | `id: int, slug: str, page: int` | `_handle_catmgr_publish()` | Toggles `Product.store_visible = True` and updates card. |
| `admin:catmgr:price:{id}:{slug}:{page}`| `id: int, slug: str, page: int`| `_handle_catmgr_prod_price_prompt()`| Prompts admin to type a new customer price override in EGP. |
| `admin:catmgr:reset_price:{id}:{slug}:{page}`| `id: int, slug: str, page: int`| `_handle_catmgr_prod_reset_price()`| Clears price override, reverting to calculated suggested price. |
| `admin:catmgr:rename:{id}:{slug}:{page}`| `id: int, slug: str, page: int`| `_handle_catmgr_rename_prompt()`| Prompts admin to type a custom presentation name. |
| `admin:catmgr:reset_name:{id}:{slug}:{page}`| `id: int, slug: str, page: int`| `_handle_catmgr_reset_name()`| Clears `Product.custom_name`, reverting to canonical supplier name. |
| `admin:broadcast:confirm` | None | `_execute_broadcast()` | Dispatches confirmed broadcast message to all registered users. |
| `admin:reorder:page:{page}` | `page: int` | `_render_admin_reorder_list()` | Paginated interface to adjust `Product.display_order`. |
| `admin:reorder:move:{id}:{dir}` | `id: int, dir: up\|down` | `_handle_admin_reorder_move()`| Swaps `display_order` with adjacent product in catalog sequence. |
