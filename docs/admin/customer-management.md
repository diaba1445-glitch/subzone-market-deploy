# Customer Management

## 1. Customer Directory (`/customers`)

The Customer Directory (`admin-dashboard/src/app/(dashboard)/customers/page.tsx`) provides a searchable, paginated registry of all registered Telegram users:

- **Search**: Fast lookup by Telegram user ID, username, or name.
- **Registration Filter**: Filter by date registered (`date_from`, `date_to`).
- **Table Columns**:
  - Customer ID & Telegram Numeric ID (`telegram_user_id`).
  - Username (`@username`) or full name.
  - Registration Date (UTC).
  - Lifetime Spend in EGP (computed server-side over completed orders).
  - Total Orders Placed.
  - Action: View Customer Profile.

---

## 2. Customer Profile View (`/customers/[id]`)

Clicking a customer row opens their profile inspection view (`admin-dashboard/src/app/(dashboard)/customers/[id]/page.tsx`):

### 2.1 Server-Computed Metric Cards
- **Lifetime Value (LTV)**: `SUM(customer_amount)` for paid/fulfilled orders.
- **Completed Orders**: Count of fulfilled orders.
- **Average Order Value (AOV)**: Lifetime spend divided by completed orders.
- **Last Active**: Timestamp of customer's most recent interaction.

### 2.2 Telegram Identity Summary
- Telegram User ID.
- Language Code.
- Registration Date.
- Profile link directly opening Telegram chat.

### 2.3 Order History Table
- Displays the customer's last 50 orders with status badges, dates, amounts, and direct links to `/orders/[id]`.

---

## 3. Read-Only Governance Policy

> [!NOTE]
> **Read-Only Customer Domain**:
> Customer records (`User`) are synchronized automatically from incoming Telegram bot interactions. Operators cannot manually create, alter, or fabricate customer profiles. All customer metrics are server-computed aggregations over historical transactions.
