# Tiered Rate Limiting & Abuse Prevention

This document details the sliding-window rate limiting architecture, quota tiers, and brute-force mitigation mechanisms implemented in Subzone Market.

---

## 1. Rate Limiting Architecture

Rate limiting in Subzone is implemented natively in [app/security.py](file:///d:/subzone_market/app/security.py) using an in-memory sliding-window log algorithm backed by `collections.deque` and thread-safe locking:

```python
class RateLimiter:
    def __init__(self, limit: int, window_seconds: int) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            events = self._events[key]
            while events and now - events[0] > self.window_seconds:
                events.popleft()
            if len(events) >= self.limit:
                return False
            events.append(now)
            return True
```

### Key Architectural Characteristics:
- **Monotonic Clock:** Uses `time.monotonic()` to prevent clock skew or NTP synchronization jumps from corrupting rate limit calculations.
- **Thread Safety:** Enforces critical sections using `threading.Lock` to support concurrent ASGI worker threads safely.
- **Automatic Pruning:** Stale timestamps outside the sliding window are pruned on each evaluation, maintaining minimal memory footprint.

---

## 2. Rate Limiting Quota Tiers

The system enforces three specialized tiers defined in [app/config.py](file:///d:/subzone_market/app/config.py):

| Tier | Default Quota | Sliding Window | Scope & Target Routes | Keying Strategy |
| :--- | :---: | :---: | :--- | :--- |
| **Admin Login Protection** | 5 requests | 60 seconds | `POST /api/v1/admin/auth/login`<br>`POST /api/v1/admin/auth/exchange-ticket` | Client Remote IP |
| **Public Customer Tier** | 20 requests | 60 seconds | `/api/v1/market/*`<br>`/api/v1/orders/create`<br>Telegram bot commands | Client IP or Telegram User ID |
| **Admin API Tier** | 120 requests | 60 seconds | `/api/v1/admin/*` (general dashboard actions) | Admin User ID |

---

## 3. Rejection Behavior & HTTP Headers

When a client breaches their allocated rate limit quota:
- **Status Code:** `429 Too Many Requests`.
- **Response Body:** Standard RFC 7807 problem details:
  ```json
  {
    "error": "rate_limit_exceeded",
    "message": "Too many requests. Please try again later.",
    "retry_after": 60
  }
  ```
- **Telegram Bot In-Chat Feedback:** The bot responds with a rate limit warning message ("You are sending requests too quickly. Please wait a moment.") and pauses state processing until the cooldown window expires.

---

## 4. Reset & Testing Hooks

The `RateLimiter` exposes a `reset()` method utilized during automated integration tests (`tests/conftest.py`) to clear in-memory event queues between test cases, preventing cross-test pollution while preserving production safety.
