# Support-Assisted Purchases

Products can use either `DIRECT` purchase mode or `SUPPORT_ASSISTED` purchase mode.

## Support-Assisted Flow

1. The customer chooses a support-assisted product marked `AVAILABLE` and quantity. Products marked `SOLD_OUT` remain visible but cannot be requested.
2. The store records a `SupportPurchaseInquiry` and returns a reference such as `SPI-000123`.
3. The customer opens Support using a Telegram deep link that carries the inquiry ID. The Support Bot posts the product, quantity, customer ID, and reference into the support chat, then connects the conversation to the normal reply relay.
4. Support confirms availability and final price, arranges payment, and delivers the product manually.
5. Staff update the request in Admin Dashboard → Purchase Requests. The staff note records the quote, payment reference, and delivery details; the status moves through `NEW`, `IN_PROGRESS`, and a terminal `COMPLETED` or `CANCELLED` state.

The inquiry is intentionally not a checkout session or an `Order`: the store has not collected payment when the inquiry is created. Direct checkout endpoints reject support-assisted products so they cannot accidentally start automatic fulfillment.

## Administration

Edit a product and set **Purchase Process** to **Contact support and manual delivery**. Set **Support Sale Status** to `AVAILABLE` or `SOLD_OUT` to control whether customers can request it. Customers can request it only when the admin status is `AVAILABLE` and the latest provider catalog sync reports the product available. Provider wallet balance does not affect this status. If the provider marks the product unavailable or omits it from a successful non-empty catalog sync, the customer Mini App and Telegram Store Bot show it as sold out. If a later sync reports it available again, it becomes requestable automatically as long as the admin status remains `AVAILABLE`. Returning the purchase process to **Direct checkout and automatic delivery** restores the normal purchase flow.

Support contact must be configured through `SUPPORT_USERNAME`. When the contact is unavailable, the store does not create a request that the customer cannot take to support.
