from __future__ import annotations

import hashlib
import hmac
import time
from collections import defaultdict, deque
from threading import Lock

from fastapi import Header, HTTPException, Request, status

from .config import get_settings


def extract_client_ip(request: Request) -> str:
    """Client IP as seen by our proxy.

    The first X-Forwarded-For entry is client-supplied (spoofable); the last one is
    appended by the proxy in front of us.
    shortcut: assumes exactly one trusted proxy, count hops if another is added.
    """
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"


def digest_webhook_payload(raw_body: bytes) -> str:
    return hashlib.sha256(raw_body).hexdigest()


def verify_hmac_signature(raw_body: bytes, signature: str | None, secret: str) -> bool:
    if not secret or not signature:
        return False
    supplied = signature.removeprefix("sha256=").strip()
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(supplied, expected)


class RateLimiter:
    def __init__(self, limit: int, window_seconds: int) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._events: dict[str, deque[float]] = {}
        self._lock = Lock()
        self._last_cleanup = 0.0
        self._cleanup_interval = min(60.0, float(window_seconds))

    def _cleanup_unlocked(self, now: float) -> int:
        """Sweep _events, pruning expired timestamps and removing empty deques. Must be called under _lock."""
        removed_count = 0
        stale_keys = []
        for k, dq in self._events.items():
            while dq and now - dq[0] > self.window_seconds:
                dq.popleft()
            if not dq:
                stale_keys.append(k)
        for k in stale_keys:
            self._events.pop(k, None)
            removed_count += 1
        self._last_cleanup = now
        return removed_count

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            # Opportunistic periodic sweep to prevent unbounded memory growth from single-hit keys
            if self._last_cleanup == 0.0:
                self._last_cleanup = now
            elif now - self._last_cleanup >= self._cleanup_interval or now < self._last_cleanup:
                self._cleanup_unlocked(now)

            events = self._events.get(key)
            if events is not None:
                while events and now - events[0] > self.window_seconds:
                    events.popleft()
                if not events:
                    self._events.pop(key, None)
                    events = None

            if events is not None and len(events) >= self.limit:
                return False

            if events is None:
                events = deque()
                self._events[key] = events

            events.append(now)
            return True

    def cleanup_stale(self, now: float | None = None) -> int:
        """Explicitly run a stale key cleanup sweep. Returns number of keys removed."""
        with self._lock:
            ts = now if now is not None else time.monotonic()
            return self._cleanup_unlocked(ts)

    def reset(self) -> None:
        with self._lock:
            self._events.clear()
            self._last_cleanup = time.monotonic()



def admin_api_guard(
    x_admin_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> None:
    settings = get_settings()
    if not settings.admin_api_key:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Admin API is not configured")
    supplied = x_admin_key or ""
    if authorization and authorization.lower().startswith("bearer "):
        supplied = authorization[7:].strip()
    if not hmac.compare_digest(supplied.encode(), settings.admin_api_key.encode()):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized")

