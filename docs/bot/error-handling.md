# Telegram Bot Error Handling & Resilience

## 1. Exception Handling Hierarchy

The Store Bot worker (`TelegramPollingWorker.run()`) encapsulates update consumption in a multi-tiered resilience loop:

```text
+─────────────────────────────────────────────────────────────+
|               TelegramPollingWorker.run() Loop              |
+──────────────────────────────┬──────────────────────────────+
                               │
                               ▼
                    getUpdates HTTP Request
                               │
            ┌──────────────────┴──────────────────┐
            ▼                                     ▼
      Network Timeout                       TelegramApiError
   (Backoff 1s, 2s, 5s)             ┌─────────────┴─────────────┐
                                    ▼                           ▼
                               429 Rate Limit             409 Conflict
                            (Wait retry_after)       (Log CRITICAL & Stop)
```

---

## 2. Telegram API Error Strategies

### 2.1 400 Bad Request: `can't parse entities`
- **Cause**: Unescaped HTML special characters (`<`, `>`, `&`) or malformed `<tg-emoji>` tags.
- **Prevention**:
  - `app/telegram.py:clean_telegram_markup()` sanitizes all user descriptions and product copy before transmitting.
  - Test suite enforces HTML safety via `tests/test_telegram_html_safety.py`.
- **Fallback**: If `TelegramApiError` occurs with `can't parse entities`, the client strips all formatting tags and retries sending as plain text.

### 2.2 403 Forbidden: `bot was blocked by the user`
- **Cause**: A customer has blocked the bot or deleted their Telegram account.
- **Handling**:
  - Catches `TelegramApiError` on `sendMessage` or `sendPhoto`.
  - Logs `telegram_user_blocked` at `INFO` level.
  - Marks pending notifications for this user as `FAILED` with error `user_blocked`.
  - Does NOT crash background dispatch workers or retry in an infinite loop.

### 2.3 429 Too Many Requests: Flood Control
- **Cause**: Broadcasts or high-frequency message bursts exceed Telegram rate limits (e.g. 30 messages/second globally, 1 message/second per chat).
- **Handling**:
  - Inspects `parameters.retry_after` from Telegram's JSON response.
  - Sleeps the worker thread for the exact requested duration plus 1 second jitter.
  - Broadcast engine (`_execute_broadcast`) introduces an intentional 0.05s delay between messages to stay comfortably below flood limits.

### 2.4 409 Conflict: `terminated by other getUpdates request`
- **Cause**: Another process or developer machine is running a polling worker on the same `TELEGRAM_BOT_TOKEN`.
- **Handling**:
  - Logs a high-priority `CRITICAL` alert explaining that another instance is running.
  - Terminates the polling loop to prevent alternating poll thrashing.

---

## 3. User-Facing Error Messages

The bot avoids leaking technical stack traces, database exceptions, or raw provider errors to users.

| Technical Scenario | User-Facing Display Message (Arabic / English) |
| :--- | :--- |
| **Product Out of Stock** | `⚠️ هذا المنتج غير متوفر حالياً. يرجى مراجعة المتجر لاحقاً.`<br>*(This product is currently out of stock. Please check back later.)* |
| **Below Minimum Profit** | `⚠️ لا يمكن إتمام عملية الشراء في الوقت الحالي. تواصل مع الدعم الفني.`<br>*(Unable to complete purchase at this time. Please contact support.)* |
| **Supplier Balance Exhausted**| `⏳ جاري معالجة طلبك حالياً وسيتم تسليمه خلال وقت قصير.`<br>*(Your order is being processed and will be delivered shortly.)* |
| **Invalid Wallet Number** | `⚠️ رقم المحفظة غير صحيح. يرجى إدخال رقم مصري صحيح مكون من 11 رقماً يبدأ بـ 01.`<br>*(Invalid wallet number. Please enter an 11-digit Egyptian mobile number starting with 01.)* |
| **Checkout Session Expired** | `⚠️ انتهت صلاحية جلسة الشراء الحالية. يرجى البدء من جديد.`<br>*(Checkout session has expired. Please start again from the store menu.)* |
| **Promo Code Expired/Used** | `❌ هذا الكود غير صالح أو تم استخدامه مسبقاً.`<br>*(This promo code is invalid or has already been used.)* |
