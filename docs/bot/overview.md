# Telegram Bot Architecture — Overview

## 1. Dual-Bot Architecture

Subzone implements a dual-bot design separating high-volume customer commerce from dedicated support interactions:

```text
+─────────────────────────────────────────────────────────────────────────────+
|                            TELEGRAM BOT PLATFORM                            |
+───────────────────────┬─────────────────────────────┬───────────────────────+
                        │                             │
                        ▼                             ▼
        +──────────────────────────────+  +──────────────────────────────+
        |       Store Bot Token        |  |       Support Bot Token      |
        |    (TELEGRAM_BOT_TOKEN)      |  |      (SUPPORT_BOT_TOKEN)     |
        +───────────────┬──────────────+  +──────────────┬───────────────+
                        │                                │
                        ▼                                ▼
        +──────────────────────────────+  +──────────────────────────────+
        |   TelegramPollingWorker      |  |     SupportPollingWorker     |
        |   (Runs in FastAPI App)      |  |  (Runs in Standalone Worker) |
        +───────────────┬──────────────+  +──────────────┬───────────────+
                        │                                │
                        ▼                                ▼
        +──────────────────────────────+  +──────────────────────────────+
        | - Catalog & Categories       |  | - Private Customer Chat      |
        | - Checkout Sessions          |  | - Forum Topic Message Relay  |
        | - Inline Keyboards & Menus   |  | - Thread-safe Outbound Reply |
        | - Admin Commands & Tools     |  | - Close Conversation Flow    |
        +──────────────────────────────+  +──────────────────────────────+
```

---

## 2. Store Bot Responsibilities (`app/telegram.py`)

1. **Catalog Browsing**: Real-time category listing, product pagination with page jump controls, custom emoji rendering, and out-of-stock badges.
2. **Interactive Checkout**: Conversational checkout session management, quantity selection, buyer detail collection for team invites, and Egyptian wallet instructions.
3. **Customer Self-Service**:
   - Order history lookup with live delivery status (`/orders`).
   - Profile overview and referral statistics (`/account`).
   - Giveaway ticket attempts and lucky box rewards (`/giveaways`).
   - Discount coupon redemption (`/redeem`).
4. **In-Chat Administration**: Quick operational controls for authorized administrators (`/admin`, `/pricing`, `/hideproduct`, `/sync`, `/broadcast`, `/dashboard`).
5. **Mini App Launchpad**: Direct button launch into the Next.js Telegram Mini App (`/market` or Chat Menu Button).

---

## 3. Support Bot Responsibilities (`app/support_bot.py`)

1. **Isolation from Commerce Updates**: Support conversations do not share state or update queues with the store bot.
2. **Forum Topic Management**: Dynamically provisions a dedicated Telegram forum topic for each customer inside the operator's support supergroup (`SUPPORT_CHAT_ID`).
3. **Bidirectional Relay**: Copies customer text and media into the topic; copies agent replies from the topic back to the customer's private chat.
4. **Audit Trail**: Logs all relayed updates into `SupportMessage` with `(support_chat_id, support_message_id)` indexing for reliable reply mapping.
