# Instant Giveaways & Ticket Drawing

## 1. Giveaway Architecture (`app/models.py:Giveaway`)

The Giveaway system provides instant-win ticket draws where winning numbers are cryptographically pre-selected at the moment of campaign creation:

```text
[ Admin Creates Giveaway ]
- Total Tickets: 1,000
- Total Winners: 5
- Prize: ChatGPT Plus 1M
                 │
                 ▼
[ Cryptographic Pre-Selection via secrets.SystemRandom ]
- Generates exactly 5 unique ticket numbers between 1 and 1,000
- Commits GiveawayTicket rows with is_winner=True
- Zero manual rerolls / Zero operator manipulation
                 │
                 ▼
[ Customer Draws a Ticket Number ]
- Checks user cooldown & participant record
- Assigns available ticket number
                 │
        ┌────────┴────────┐
        ▼                 ▼
   [ IS WINNER ]     [ NOT WINNER ]
        │                 │
        ▼                 ▼
Creates GiveawayWinner   Records GiveawayAttempt (LOSS)
Triggers Automated       Displays cooldown reminder
Winner Broadcast
```

---

## 2. ORM Data Model

### 2.1 `Giveaway`
- `name`: Campaign title.
- `product_id`: Digital prize product.
- `winner_count`: Total winning tickets (`1 <= winner_count <= ticket_count`).
- `ticket_count`: Total pool of tickets (`1` to `1,000,000`).
- `status`: `DRAFT`, `SCHEDULED`, `ACTIVE`, `PAUSED`, `ENDED`, `CANCELLED`.
- `auto_broadcast_winners`: Automatically broadcasts public winner announcements.
- `winner_message`: Optional custom celebratory copy.

### 2.2 `GiveawayTicket`
- `number`: Unique integer ticket index (`1 <= number <= ticket_count`).
- `is_winner`: Boolean flag set upon giveaway creation.
- `claimed_by_user_id`: Customer who picked this ticket.
- `claimed_at`: Claim timestamp.

### 2.3 `GiveawayWinner`
- Records winning claims linked to `ticket_id`, `product_id`, and created `order_id`.
- `fulfillment_status`: `PENDING` &rarr; `FULFILLED`.

---

## 3. Automated Winner Broadcasts (`auto_broadcast_winners`)

When a customer draws a winning ticket:
1. `GiveawayService` records the win.
2. If `auto_broadcast_winners == True`, the system enqueues an asynchronous broadcast task:
   `_dispatch_giveaway_winner_broadcast()`.
3. Dispatches a celebratory announcement across all registered store users:
   ```text
   🎉 تهانينا للفائز!
   قام المستخدم @username بالفوز بـ ChatGPT Plus في سحب "سحب نهاية الأسبوع"!
   مبروك! 🎁
   ```
4. Respects rate limits to prevent Telegram API flood restrictions.
