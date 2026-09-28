# Scheduled & Periodic Jobs Reference

This document details all background tasks executed within `app/jobs.py:run_periodic_jobs()`.

---

## 1. Periodic Job Register

| Job Name | Frequency | Target Query / Entities | Purpose & Operations |
| :--- | :--- | :--- | :--- |
| **Multi-Provider Catalog Sync** | Every `CATALOG_SYNC_SECONDS` (900s) | `Provider.is_active == True` | Ingests supplier products into `ResourceProduct` and stages `CatalogChange` diffs for admin review. |
| **Fulfillment Poller** | Every `FULFILLMENT_POLL_SECONDS` (60s) | `Order.status IN ('FULFILLMENT_PENDING', 'FULFILLMENT_PROCESSING') LIMIT 100` | Re-checks pending supplier orders or dispatches newly confirmed orders to suppliers. |
| **Payment Confirmation Poller** | Every `FULFILLMENT_POLL_SECONDS` (60s) | `Payment.status == 'PENDING' AND (gateway_reference IS NOT NULL OR gateway_transaction_id IS NOT NULL) LIMIT 100` | Queries `GET /api/v2/payment/info/{reference}` to detect wallet transfers completed without webhook delivery. |
| **Giveaway Lifecycle Sync** | Every 60s | `Giveaway.status IN ('SCHEDULED', 'ACTIVE')` | Transitions `SCHEDULED` giveaways to `ACTIVE` when `starts_at <= now()`, and `ACTIVE` to `ENDED` when `ends_at <= now()`. |
| **Campaign Lifecycle Sync** | Every 60s | `Campaign.status IN ('SCHEDULED', 'ACTIVE', 'ENDED')` | Activates scheduled campaigns, terminates expired campaigns, and triggers `auto_draw_on_end` raffle draws. |
| **Campaign Winner Dispatcher** | Every 60s | `CampaignWinner.notified_at IS NULL` | Sends celebratory winning notifications and claim references to winners via Telegram. |
| **Purchase Notification Worker** | Every 60s | `NotificationDelivery.status IN ('PENDING', 'FAILED')` | Dispatches store purchase announcements to the operator support Telegram supergroup topic. |

---

## 2. Iteration Loop Structure

```python
while not stop_event.is_set():
    now = loop.time()
    
    # 1. Multi-Provider Catalog Sync (900s interval)
    if now - last_sync >= settings.catalog_sync_seconds:
        # sync active providers...
        last_sync = now
        
    # 2. Fulfillment Processing
    # query orders limit 100...
    
    # 3. Payment Polling
    # query pending payments limit 100...
    
    # 4. Giveaway & Campaign Lifecycle Sync
    # sync dates and statuses...
    
    # 5. Delivery Notifications
    # dispatch pending messages...
    
    # Sleep until next poll tick or stop signal
    await asyncio.wait_for(stop_event.wait(), timeout=settings.fulfillment_poll_seconds)
```
