"""Phase B Regression Tests for AUD-MED-02: Security RateLimiter unbounded memory retention.

Verifies:
1. Empty-key cleanup when deque expires.
2. Many unique keys do not accumulate indefinitely in memory.
3. Strict rate-limit semantics (allow up to limit, block excess, restore after window).
4. Key isolation (clearing/cleaning key A does not affect key B).
5. Thread safety under concurrent access.
"""
from __future__ import annotations

import threading
import time
from unittest.mock import patch

import pytest

from app.security import RateLimiter


class TestRateLimiterMemoryRetention:
    def test_empty_key_cleanup_on_allow(self):
        """When events for a key expire, the empty key is removed from _events."""
        limiter = RateLimiter(limit=3, window_seconds=2)
        base_time = 1000.0

        with patch("time.monotonic", return_value=base_time):
            assert limiter.allow("ip_1") is True
            assert "ip_1" in limiter._events
            assert len(limiter._events["ip_1"]) == 1

        # Advance time past window_seconds
        expired_time = base_time + 3.0
        with patch("time.monotonic", return_value=expired_time):
            # Calling allow for ip_2 triggers sweep and cleans up expired ip_1
            assert limiter.allow("ip_2") is True
            assert "ip_1" not in limiter._events
            assert "ip_2" in limiter._events

    def test_empty_key_cleanup_same_key_after_expiration(self):
        """Accessing the same key after expiration clears old empty deque and creates a fresh single entry."""
        limiter = RateLimiter(limit=2, window_seconds=2)
        base_time = 1000.0

        with patch("time.monotonic", return_value=base_time):
            assert limiter.allow("user_x") is True
            assert limiter.allow("user_x") is True
            assert len(limiter._events["user_x"]) == 2

        # Advance time past window
        later_time = base_time + 5.0
        with patch("time.monotonic", return_value=later_time):
            assert limiter.allow("user_x") is True
            # Should have exactly 1 event now, not 3
            assert len(limiter._events["user_x"]) == 1

    def test_many_unique_keys_sweep(self):
        """Stale keys from one-off callers do not accumulate indefinitely."""
        limiter = RateLimiter(limit=5, window_seconds=10)
        start_time = 2000.0

        with patch("time.monotonic", return_value=start_time):
            for i in range(200):
                assert limiter.allow(f"client_{i}") is True
            assert len(limiter._events) == 200

        # Advance time past window_seconds
        future_time = start_time + 15.0
        with patch("time.monotonic", return_value=future_time):
            # Calling allow for a new key triggers opportunistic sweep
            assert limiter.allow("client_fresh") is True
            # All 200 stale keys should have been purged, leaving only client_fresh
            assert len(limiter._events) == 1
            assert "client_fresh" in limiter._events

    def test_explicit_cleanup_stale_method(self):
        """cleanup_stale() explicitly purges all expired keys and returns the count."""
        limiter = RateLimiter(limit=5, window_seconds=10)
        t0 = 1000.0

        with patch("time.monotonic", return_value=t0):
            for i in range(50):
                limiter.allow(f"key_{i}")
            assert len(limiter._events) == 50

        # Run cleanup before expiration -> nothing removed
        with patch("time.monotonic", return_value=t0 + 2.0):
            removed = limiter.cleanup_stale()
            assert removed == 0
            assert len(limiter._events) == 50

        # Run cleanup after expiration -> all 50 removed
        with patch("time.monotonic", return_value=t0 + 11.0):
            removed = limiter.cleanup_stale()
            assert removed == 50
            assert len(limiter._events) == 0

    def test_isolation_between_keys(self):
        """Active key B is NOT purged when stale key A is purged."""
        limiter = RateLimiter(limit=3, window_seconds=5)
        t0 = 1000.0

        with patch("time.monotonic", return_value=t0):
            limiter.allow("key_A")

        # Key B arrives 3 seconds later
        t1 = t0 + 3.0
        with patch("time.monotonic", return_value=t1):
            limiter.allow("key_B")
            assert len(limiter._events) == 2

        # At t0 + 6: key_A is 6s old (expired > 5s), key_B is 3s old (active < 5s)
        t2 = t0 + 6.0
        with patch("time.monotonic", return_value=t2):
            removed = limiter.cleanup_stale()
            assert removed == 1
            assert "key_A" not in limiter._events
            assert "key_B" in limiter._events
            assert len(limiter._events["key_B"]) == 1

    def test_rate_limit_semantics_preserved(self):
        """Preserves exact rate limiting: allowed up to limit, blocked over limit, restored after window."""
        limiter = RateLimiter(limit=3, window_seconds=10)
        t0 = 5000.0

        with patch("time.monotonic", return_value=t0):
            assert limiter.allow("ip_a") is True
            assert limiter.allow("ip_a") is True
            assert limiter.allow("ip_a") is True
            # 4th request must be blocked
            assert limiter.allow("ip_a") is False

        # Still within window -> still blocked
        with patch("time.monotonic", return_value=t0 + 5.0):
            assert limiter.allow("ip_a") is False

        # Past window -> restored
        with patch("time.monotonic", return_value=t0 + 11.0):
            assert limiter.allow("ip_a") is True

    def test_concurrent_access_thread_safety(self):
        """Concurrent calls from multiple threads do not cause race conditions or corrupt memory."""
        limiter = RateLimiter(limit=1000, window_seconds=60)
        threads = []
        errors = []

        def worker(thread_idx: int):
            try:
                for req in range(50):
                    key = f"thread_{thread_idx % 5}_{req % 10}"
                    limiter.allow(key)
            except Exception as e:
                errors.append(e)

        for i in range(10):
            t = threading.Thread(target=worker, args=(i,))
            threads.append(t)
            t.start()

        for t in threads:
            t.join()

        assert not errors
        assert len(limiter._events) > 0
        # Reset cleans all
        limiter.reset()
        assert len(limiter._events) == 0
