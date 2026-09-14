# Background Jobs & Asynchronous Workers Overview

## 1. Job Architecture

Subzone implements background work through an asynchronous event-loop cooperative worker (`app/jobs.py:run_periodic_jobs`), combined with long-polling daemon workers:

```text
+─────────────────────────────────────────────────────────────────────────────+
|                    ASYNCIO EVENT LOOP (FastAPI Process)                     |
+─────────────────────────────────────────────────────────────────────────────+
                                       │
         ┌─────────────────────────────┴─────────────────────────────┐
         ▼                                                           ▼
[ Store Bot Polling Task ]                               [ run_periodic_jobs() Loop ]
- getUpdates long-poll (25s)                              - Iterates every 60 seconds
- Handles commands & callbacks                            - Manages periodic jobs
```

---

## 2. Rationale: In-Process Asyncio vs Celery

Subzone uses Python `asyncio` background tasks and database-backed polling rather than an external queue broker (like Celery/RabbitMQ):
1. **Operational Simplicity**: No external Redis or RabbitMQ broker required for baseline deployment.
2. **Crash-Resilience via DB State**: Job state is stored directly in database columns (`Order.status`, `Payment.status`, `NotificationDelivery.status`). If the process restarts, the periodic worker immediately picks up where it left off.
3. **Low Latency**: Fulfillment and payment checks run in lightweight asynchronous tasks without serialization overhead.
