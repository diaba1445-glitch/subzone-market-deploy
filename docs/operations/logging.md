# Structured Logging Standards & Sanitization Architecture

This document specifies the logging architecture, log formatting rules, structured event telemetry, and sanitization filters implemented in Subzone Market.

---

## 1. Structured JSON Logging Architecture

Implemented in [app/logging_config.py](file:///d:/subzone_market/app/logging_config.py), Subzone routes all standard Python `logging` streams through a custom `JsonFormatter` outputting one JSON document per line to `sys.stdout`:

```json
{
  "timestamp": "2026-09-14T13:30:15.123456Z",
  "level": "INFO",
  "logger": "app.services.checkout",
  "message": "ORDER_CREATED",
  "fields": {
    "event_type": "ORDER_CREATED",
    "order_id": 402,
    "product_id": 18,
    "quantity": 1,
    "total_amount": 150.0,
    "currency": "EGP",
    "user_id": 123456789
  }
}
```

### Key Advantages:
- **Cloud Native:** Easily ingested, parsed, and indexed by modern aggregation engines (Loki, Elasticsearch, Datadog, Papertrail, Railway).
- **ISO 8601 UTC Timestamps:** Guarantees precise chronological sorting regardless of host server timezone.
- **Exception Serialization:** When errors occur, full stack traces are formatted cleanly inside the `exception` attribute without corrupting the JSON structure.

---

## 2. Event Logging Standard (`log_event`)

To maintain clean and searchable telemetry, services should avoid free-form string concatenation and instead use the standardized `log_event` helper:

```python
from app.logging_config import log_event

log_event(
    logger,
    "PAYMENT_WEBHOOK_RECEIVED",
    transaction_id="tx_987654",
    status="COMPLETED",
    amount=250.0,
    order_id=402,
)
```

### Standard Event Type Taxonomy:
- `ORDER_CREATED`: Customer initialized order checkout.
- `PAYMENT_WEBHOOK_RECEIVED`: Inbound payment callback delivered by gateway.
- `PAYMENT_VERIFIED`: Double-check HTTP query to gateway succeeded.
- `FULFILLMENT_SUCCESS`: CDK key or Team Invite successfully dispatched.
- `FULFILLMENT_REVIEW`: Supplier error occurred; order queued for manual operator inspection.
- `CATALOG_SYNC_COMPLETED`: Periodic wholesale provider sync finished.
- `ADMIN_LOGIN_SUCCESS`: Administrator logged into dashboard.

---

## 3. Automated Secret & PII Redaction Filter

To ensure absolute adherence to security and privacy guidelines:
1. **Key Name Matching:** Any dictionary key containing substrings `("key", "token", "secret", "password", "authorization", "credential")` has its value replaced with `"[REDACTED]"`.
2. **Bot Token URL Filter:** Telegram Bot URLs matching `/bot[^/\s]+` are automatically transformed into `/bot[REDACTED]` prior to serialization.
3. **HTTP Client Log Suppression:** The verbose `httpx` and `httpcore` loggers are clamped to `WARNING` level to prevent request headers containing authorization tokens from appearing in debug output.
