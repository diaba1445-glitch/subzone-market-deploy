"""Global concurrency lock for ProdSeller Telegram conversations.

Ensures that only one automated deposit conversation can interact with
the ProdSeller Telegram bot at any given moment, preventing race conditions
and conversational state interleaving on the shared MTProto user account.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from types import TracebackType
from typing import Any

from ...redis_client import get_redis_client
from .exceptions import ProdSellerConcurrencyError

logger = logging.getLogger(__name__)

# Lua script for safe atomic lock release in Redis
_LUA_RELEASE_LOCK = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
else
    return 0
end
"""


class ProdSellerConversationLock:
    """Distributed or process-level mutex serializing ProdSeller bot conversations."""

    DEFAULT_LOCK_KEY = "lock:prodseller:telegram_conversation"
    DEFAULT_TIMEOUT_SECONDS = 120  # Auto-expire after 2 mins to prevent deadlock

    # Process-level fallback lock when Redis is unavailable
    _local_async_lock: asyncio.Lock | None = None
    _local_init_lock = threading.Lock()

    def __init__(
        self,
        lock_key: str = DEFAULT_LOCK_KEY,
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
        redis_client: Any | None = None,
    ) -> None:
        self.lock_key = lock_key
        self.timeout_seconds = int(timeout_seconds)
        self._custom_redis_client = redis_client
        self._token: str | None = None
        self._is_acquired = False

    @classmethod
    def _get_local_lock(cls) -> asyncio.Lock:
        if cls._local_async_lock is None:
            with cls._local_init_lock:
                if cls._local_async_lock is None:
                    cls._local_async_lock = asyncio.Lock()
        return cls._local_async_lock

    def _get_client(self) -> Any | None:
        if self._custom_redis_client is not None:
            return self._custom_redis_client
        return get_redis_client()

    async def acquire(self, wait_seconds: float = 0.0) -> bool:
        """Attempt to acquire the conversation lock.
        
        Args:
            wait_seconds: How long to wait/retry if locked (default 0 = fail immediately).
            
        Returns:
            True if acquired.
            
        Raises:
            ProdSellerConcurrencyError: If the lock cannot be acquired.
        """
        token = str(uuid.uuid4())
        start_time = asyncio.get_running_loop().time()

        while True:
            client = self._get_client()
            if client is not None:
                try:
                    # Atomic SET key token EX timeout_seconds NX
                    res = client.set(self.lock_key, token, ex=self.timeout_seconds, nx=True)
                    if res:
                        self._token = token
                        self._is_acquired = True
                        logger.info("Acquired ProdSeller conversation lock (Redis key: %s)", self.lock_key)
                        return True
                except Exception as exc:
                    logger.warning("Redis error acquiring lock %s: %s; falling back to local lock", self.lock_key, exc)

            # In-memory fallback if Redis is unavailable or errored
            if client is None:
                local_lock = self._get_local_lock()
                if not local_lock.locked():
                    await local_lock.acquire()
                    self._token = token
                    self._is_acquired = True
                    logger.info("Acquired ProdSeller conversation lock (local in-memory lock)")
                    return True

            elapsed = asyncio.get_running_loop().time() - start_time
            if elapsed >= wait_seconds:
                break
            await asyncio.sleep(min(0.5, wait_seconds - elapsed))

        logger.warning("Failed to acquire ProdSeller conversation lock; another conversation is active")
        raise ProdSellerConcurrencyError(
            "Another ProdSeller deposit conversation is currently active. "
            "Conversations must be strictly serialized."
        )

    def is_locked(self) -> bool:
        """Check whether the conversation lock is currently held."""
        client = self._get_client()
        if client is not None:
            try:
                return bool(client.exists(self.lock_key))
            except Exception as exc:
                logger.warning("Redis error checking lock %s: %s", self.lock_key, exc)
        local_lock = self._get_local_lock()
        return local_lock.locked()

    async def release(self) -> None:
        """Release the conversation lock."""
        if not self._is_acquired:
            return

        client = self._get_client()
        if client is not None and self._token:
            try:
                client.eval(_LUA_RELEASE_LOCK, 1, self.lock_key, self._token)
                logger.info("Released ProdSeller conversation lock (Redis key: %s)", self.lock_key)
            except Exception as exc:
                logger.warning("Redis error releasing lock %s: %s", self.lock_key, exc)

        local_lock = self._get_local_lock()
        if local_lock.locked():
            try:
                local_lock.release()
                logger.info("Released ProdSeller conversation lock (local in-memory lock)")
            except RuntimeError:
                pass

        self._is_acquired = False
        self._token = None

    async def __aenter__(self) -> ProdSellerConversationLock:
        await self.acquire()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        await self.release()
