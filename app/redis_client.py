from __future__ import annotations

import json
import logging
import math
import threading
import time
from collections.abc import Iterator, MutableMapping
from decimal import Decimal
from typing import Any

try:
    import redis
    from redis.exceptions import RedisError
    REDIS_AVAILABLE = True
except ImportError:
    class _DummyRedis:
        Redis = Any
    redis = _DummyRedis()  # type: ignore[assignment]
    RedisError = OSError  # type: ignore[misc, assignment]
    REDIS_AVAILABLE = False

from .config import get_settings

logger = logging.getLogger(__name__)

# Global singleton client reference
_redis_client_instance: redis.Redis | None = None
_redis_init_lock = threading.Lock()


def get_redis_client(redis_url: str | None = None) -> redis.Redis | None:
    """Return a shared Redis client instance if configured and reachable.

    Falls back to None gracefully if redis is uninstalled, or if redis_url
    is empty, unconfigured, or unreachable.
    """
    if not REDIS_AVAILABLE:
        return None

    global _redis_client_instance
    if _redis_client_instance is not None:
        return _redis_client_instance

    target_url = redis_url if redis_url is not None else get_settings().redis_url
    if not target_url or not target_url.strip():
        return None

    with _redis_init_lock:
        if _redis_client_instance is not None:
            return _redis_client_instance
        try:
            client = redis.from_url(
                target_url.strip(),
                decode_responses=True,
                socket_connect_timeout=2.0,
                socket_timeout=2.0,
            )
            # Lightweight ping verification
            client.ping()
            _redis_client_instance = client
            logger.info("Connected to Redis at %s", target_url.split("@")[-1])
            return _redis_client_instance
        except (RedisError, OSError) as exc:
            logger.warning("Failed to connect to Redis (%s); running with in-memory fallback", exc)
            return None


def set_redis_client(client: redis.Redis | None) -> None:
    """Override or inject the Redis client singleton (used for testing or custom setups)."""
    global _redis_client_instance
    with _redis_init_lock:
        _redis_client_instance = client


def close_redis_client() -> None:
    """Close the active Redis connection and reset singleton."""
    global _redis_client_instance
    with _redis_init_lock:
        if _redis_client_instance is not None:
            try:
                _redis_client_instance.close()
            except Exception:
                pass
            _redis_client_instance = None


# ---------------------------------------------------------------------------
# State Serialization with Type-Safe Decimal Preservation
# ---------------------------------------------------------------------------

class StateJSONEncoder(json.JSONEncoder):
    def default(self, o: Any) -> Any:
        if isinstance(o, Decimal):
            return {"__decimal__": str(o)}
        return super().default(o)


def state_json_hook(d: dict[str, Any]) -> Any:
    if "__decimal__" in d and len(d) == 1:
        return Decimal(d["__decimal__"])
    return d


def serialize_state(data: dict[str, Any]) -> str:
    """Serialize dictionary state to JSON with exact Decimal preservation."""
    return json.dumps(data, cls=StateJSONEncoder)


def deserialize_state(raw: str | bytes | None) -> dict[str, Any] | None:
    """Safely deserialize JSON string to dictionary. Discards malformed state."""
    if not raw:
        return None
    try:
        loaded = json.loads(raw, object_hook=state_json_hook)
        if isinstance(loaded, dict):
            return loaded
        return None
    except (json.JSONDecodeError, ValueError, TypeError) as exc:
        logger.warning("Corrupted Telegram state payload discarded: %s", exc)
        return None


# ---------------------------------------------------------------------------
# Synchronizing State Dictionary
# ---------------------------------------------------------------------------

class SyncStateDict(dict):
    """Dictionary proxy that syncs mutations back to its parent TelegramStateManager."""

    def __init__(self, initial_data: dict[str, Any], manager: TelegramStateManager, user_id: int) -> None:
        super().__init__(initial_data)
        self._manager = manager
        self._user_id = user_id

    def __setitem__(self, key: str, value: Any) -> None:
        super().__setitem__(key, value)
        self._sync()

    def __delitem__(self, key: str) -> None:
        super().__delitem__(key)
        self._sync()

    def pop(self, key: str, *args: Any) -> Any:
        res = super().pop(key, *args)
        self._sync()
        return res

    def setdefault(self, key: str, default: Any = None) -> Any:
        res = super().setdefault(key, default)
        self._sync()
        return res

    def update(self, *args: Any, **kwargs: Any) -> None:
        super().update(*args, **kwargs)
        self._sync()

    def _sync(self) -> None:
        if self._manager is not None:
            self._manager.set_state(self._user_id, dict(self))


# ---------------------------------------------------------------------------
# Redis-Backed Telegram State Manager (with in-memory fallback)
# ---------------------------------------------------------------------------

class TelegramStateManager(MutableMapping):
    """Distributed state manager for Telegram conversational state.

    - Namespaced key format: `{namespace}:{user_id}`
    - Redis is authoritative when available; falls back to process-local cache.
    - Preserves exact configured TTL (default 300s).
    - SyncStateDict wraps read states so in-place mutations write back to Redis.
    """

    def __init__(
        self,
        namespace: str,
        default_ttl: int = 300,
        redis_client: redis.Redis | None = None,
    ) -> None:
        self.namespace = namespace.rstrip(":")
        self.default_ttl = default_ttl
        self._custom_redis_client = redis_client
        self._local_cache: dict[int, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def _get_client(self) -> redis.Redis | None:
        if self._custom_redis_client is not None:
            return self._custom_redis_client
        return get_redis_client()

    def _make_key(self, user_id: int) -> str:
        return f"{self.namespace}:{user_id}"

    def set_state(self, user_id: int, state: dict[str, Any], ttl: int | None = None) -> None:
        """Write state with TTL to Redis and update local fallback cache."""
        effective_ttl = ttl if ttl is not None else self.default_ttl
        with self._lock:
            # Always update local cache for fallback
            self._local_cache[user_id] = dict(state)

        client = self._get_client()
        if client is not None:
            try:
                serialized = serialize_state(state)
                client.set(self._make_key(user_id), serialized, ex=effective_ttl)
            except (RedisError, OSError) as exc:
                logger.warning("Redis set_state failed for key %s: %s; using local fallback", self._make_key(user_id), exc)

    def get_state(self, user_id: int) -> SyncStateDict | None:
        """Fetch state from Redis (or local cache) and return wrapped SyncStateDict."""
        client = self._get_client()
        if client is not None:
            try:
                raw = client.get(self._make_key(user_id))
                if raw is not None:
                    data = deserialize_state(raw)
                    if data is not None:
                        with self._lock:
                            self._local_cache[user_id] = dict(data)
                        return SyncStateDict(data, manager=self, user_id=user_id)
                    else:
                        # Corrupted state payload; remove from Redis
                        client.delete(self._make_key(user_id))
                        with self._lock:
                            self._local_cache.pop(user_id, None)
                        return None
                else:
                    # Key does not exist in Redis; ensure local cache is evicted if Redis was authoritatively reached
                    with self._lock:
                        self._local_cache.pop(user_id, None)
                    return None
            except (RedisError, OSError) as exc:
                logger.warning("Redis get_state failed for key %s: %s; falling back to local cache", self._make_key(user_id), exc)

        # Fallback to local cache
        with self._lock:
            st = self._local_cache.get(user_id)
            if st is not None:
                return SyncStateDict(dict(st), manager=self, user_id=user_id)
            return None

    def delete_state(self, user_id: int) -> None:
        """Delete state from Redis and local cache."""
        with self._lock:
            self._local_cache.pop(user_id, None)

        client = self._get_client()
        if client is not None:
            try:
                client.delete(self._make_key(user_id))
            except (RedisError, OSError) as exc:
                logger.warning("Redis delete_state failed for key %s: %s", self._make_key(user_id), exc)

    # --- MutableMapping Interface ---

    def __getitem__(self, user_id: int) -> SyncStateDict:
        val = self.get_state(user_id)
        if val is None:
            raise KeyError(user_id)
        return val

    def __setitem__(self, user_id: int, value: dict[str, Any]) -> None:
        self.set_state(user_id, value)

    def __delitem__(self, user_id: int) -> None:
        if user_id not in self:
            raise KeyError(user_id)
        self.delete_state(user_id)

    def __contains__(self, user_id: object) -> bool:
        if not isinstance(user_id, int):
            return False
        return self.get_state(user_id) is not None

    def __iter__(self) -> Iterator[int]:
        with self._lock:
            return iter(list(self._local_cache.keys()))

    def __len__(self) -> int:
        with self._lock:
            return len(self._local_cache)

    def get(self, user_id: int, default: Any = None) -> Any:
        res = self.get_state(user_id)
        return res if res is not None else default

    def pop(self, user_id: int, default: Any = None) -> Any:
        res = self.get_state(user_id)
        if res is not None:
            self.delete_state(user_id)
            return res
        return default

    def clear(self) -> None:
        with self._lock:
            self._local_cache.clear()
        client = self._get_client()
        if client is not None:
            try:
                pattern = f"{self.namespace}:*"
                keys = client.keys(pattern)
                if keys:
                    client.delete(*keys)
            except Exception as exc:
                logger.warning("Redis clear failed for pattern %s: %s", self.namespace, exc)


# ---------------------------------------------------------------------------
# Redis-Backed Giveaway Promo Cooldown Manager (AUD-MED-03)
# ---------------------------------------------------------------------------

class GiveawayPromoCooldownManager:
    """Authoritative Redis-backed cooldown manager for giveaway promo redemptions.

    Uses atomic SET NX EX 60 semantics to prevent concurrent redemption races.
    Gracefully falls back to thread-locked in-memory cooldown if Redis is unavailable.
    """

    KEY_PREFIX = "giveaway:promo:cooldown"

    def __init__(
        self,
        cooldown_seconds: int = 60,
        redis_client: redis.Redis | None = None,
    ) -> None:
        self.cooldown_seconds = cooldown_seconds
        self._custom_redis_client = redis_client
        self._local_cooldowns: dict[int, float] = {}
        self._lock = threading.Lock()

    def _get_client(self) -> redis.Redis | None:
        if self._custom_redis_client is not None:
            return self._custom_redis_client
        return get_redis_client()

    def _make_key(self, user_id: int) -> str:
        return f"{self.KEY_PREFIX}:{user_id}"

    def acquire(self, user_id: int) -> bool:
        """Atomically test and set cooldown.

        Returns True if cooldown was NOT active and is now acquired (allowed).
        Returns False if cooldown IS already active (blocked).
        """
        client = self._get_client()
        if client is not None:
            try:
                # SET key "1" EX cooldown_seconds NX -> returns True if key was set, None if existed
                res = client.set(self._make_key(user_id), "1", ex=self.cooldown_seconds, nx=True)
                if res:
                    with self._lock:
                        self._local_cooldowns[user_id] = time.time()
                    return True
                return False
            except (RedisError, OSError) as exc:
                logger.warning("Redis cooldown check failed: %s; falling back to in-memory", exc)

        # Fallback to local in-memory lock
        with self._lock:
            now = time.time()
            last = self._local_cooldowns.get(user_id, 0.0)
            if now - last < self.cooldown_seconds:
                return False
            self._local_cooldowns[user_id] = now
            return True

    def get_remaining(self, user_id: int) -> int:
        """Return remaining cooldown seconds for user."""
        client = self._get_client()
        if client is not None:
            try:
                ttl = client.ttl(self._make_key(user_id))
                if ttl > 0:
                    return ttl
                if ttl == -1:
                    return self.cooldown_seconds
                if ttl == -2:
                    return 0
            except (RedisError, OSError) as exc:
                logger.warning("Redis ttl check failed: %s; falling back to local remaining calculation", exc)

        with self._lock:
            last = self._local_cooldowns.get(user_id, 0.0)
            elapsed = time.time() - last
            if elapsed < self.cooldown_seconds:
                return max(1, math.ceil(self.cooldown_seconds - elapsed))
            return 0

    def release(self, user_id: int) -> None:
        """Release/delete the cooldown (e.g. if code was invalid or not a giveaway chance)."""
        with self._lock:
            self._local_cooldowns.pop(user_id, None)

        client = self._get_client()
        if client is not None:
            try:
                client.delete(self._make_key(user_id))
            except (RedisError, OSError) as exc:
                logger.warning("Redis delete cooldown failed for user %s: %s", user_id, exc)

    def set_cooldown(self, user_id: int, ttl: int | None = None) -> None:
        """Explicitly set/refresh the cooldown TTL (e.g. after successful giveaway redemption)."""
        eff_ttl = ttl if ttl is not None else self.cooldown_seconds
        with self._lock:
            self._local_cooldowns[user_id] = time.time()

        client = self._get_client()
        if client is not None:
            try:
                client.set(self._make_key(user_id), "1", ex=eff_ttl)
            except (RedisError, OSError) as exc:
                logger.warning("Redis set_cooldown failed for user %s: %s", user_id, exc)

    # --- Backward compatibility with dict-like usages ---

    def get(self, user_id: int, default: float = 0.0) -> float:
        remaining = self.get_remaining(user_id)
        if remaining > 0:
            # Synthesize a timestamp that reflects remaining time
            return time.time() - (self.cooldown_seconds - remaining)
        return default

    def pop(self, user_id: int, default: Any = None) -> Any:
        rem = self.get_remaining(user_id)
        self.release(user_id)
        return rem if rem > 0 else default

    def clear(self) -> None:
        with self._lock:
            self._local_cooldowns.clear()
        client = self._get_client()
        if client is not None:
            try:
                pattern = f"{self.KEY_PREFIX}:*"
                keys = client.keys(pattern)
                if keys:
                    client.delete(*keys)
            except Exception as exc:
                logger.warning("Redis clear cooldowns failed: %s", exc)

    def __contains__(self, user_id: object) -> bool:
        if not isinstance(user_id, int):
            return False
        return self.get_remaining(user_id) > 0

    def __getitem__(self, user_id: int) -> float:
        res = self.get(user_id)
        if res == 0.0:
            raise KeyError(user_id)
        return res

    def __setitem__(self, user_id: int, timestamp: float) -> None:
        # Interpret as setting cooldown with appropriate remaining TTL
        elapsed = max(0.0, time.time() - timestamp)
        remaining = max(1, math.ceil(self.cooldown_seconds - elapsed))
        self.set_cooldown(user_id, ttl=remaining)
