# Own-stock products

Own-stock products use the normal direct checkout and payment flow, then deliver one administrator-provided code or link for each purchased unit. They do not use supplier stock or supplier wallet capacity.

## Set up a product

In the admin product form, choose **Direct checkout and automatic delivery** and set **Delivery Source** to **My own stock**. Add an optional default delivery message. The product is purchasable only while its own-stock inventory contains enough available items for the requested quantity.

Open the product's admin page to manage inventory. Add items one at a time with **Add one item manually**, or use **Import from Excel**.

## Excel format

Download the workbook template from the product page. In the first worksheet, use these columns:

| Column | Required | Purpose |
| --- | --- | --- |
| `delivery_value` | Yes | One code or link to deliver for a single unit. Store it as text to preserve leading zeros. |
| `delivery_message` | No | Optional message for this item. If blank, the product's default delivery message is used. |

Each non-empty row adds one item. Imports accept `.xlsx` workbooks up to 5 MB and 5,000 items. Preview checks the whole import; if any row is invalid or duplicated, no rows are imported.

## Inventory and delivery

- **Available** items can be reserved by checkout and removed from inventory.
- **Reserved** items are held for an active checkout or unpaid order. Expired checkouts, cancelled orders, and failed payments release their items.
- **Delivered** items are retained as history and cannot be removed from the admin inventory screen.
- After payment confirmation, fulfillment marks the reserved items delivered and stores their codes or links on the order. The customer sees the code or link and the applicable message in the order details.
- Admin inventory views mask delivery values. The code or link is shown only in the delivery view for the customer who owns the order.
