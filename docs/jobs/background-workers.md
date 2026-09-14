# Background Polling Workers

## 1. Store Bot Polling Worker (`app/telegram.py:TelegramPollingWorker`)

- **Hosting**: Spawns as an `asyncio.Task` within the main FastAPI application process (`app/main.py`).
- **Lifecycle**: Starts automatically during FastAPI lifespan startup if `TELEGRAM_BOT_TOKEN` is configured and `TELEGRAM_MODE == "polling"`.
- **Concurrency & Threads**:
  - Executes long-polling HTTP requests in the asyncio event loop using non-blocking calls.
  - Offloads database-heavy operations to thread pools or invokes lightweight asynchronous handlers.
- **Graceful Shutdown**: Upon container shutdown (`SIGTERM`), calls `worker.stop()`, canceling active polling connections and awaiting in-flight update handlers.

---

## 2. Support Bot Polling Worker (`app/support_bot.py:SupportPollingWorker`)

- **Hosting**: Spawns in an independent standalone process via `python -m app.support_entrypoint`.
- **Process Isolation Rationale**:
  - Ensures customer support messaging remains 100% operational even if the main store bot experiences heavy load or maintenance.
  - Enforces single-consumer polling on `SUPPORT_BOT_TOKEN`, avoiding Telegram 409 conflict errors.
- **Relay Processing**:
  - Handles customer inbound messages &rarr; copies to `SUPPORT_CHAT_ID` under topic `support_topic_id`.
  - Handles operator outbound messages &rarr; copies from support topic to customer private chat.
