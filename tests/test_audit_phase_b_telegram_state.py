"""Phase B Regression Tests for AUD-MED-01: Persist Telegram Bot Conversation State.

Verifies:
1. State written to Redis survives local memory resets (multi-worker simulation).
2. Deleting state removes it from both Redis and local memory.
3. In-place dict mutations sync back to Redis automatically.
4. Exact Decimal serialization preservation (e.g. prices, amounts).
5. State isolation between distinct users and between admin vs user namespaces.
6. TTL expiration behavior.
7. Safe recovery from corrupted/malformed JSON payloads.
8. Graceful fallback to in-memory cache when Redis is unavailable.
9. Seamless reconnection when Redis recovers.
10. End-to-end integration with TelegramBot conversational handlers.
"""
from __future__ import annotations

import time
from decimal import Decimal
from unittest.mock import MagicMock, patch

import fakeredis
import pytest
import redis

from app.config import Settings
from app.redis_client import (
    SyncStateDict,
    TelegramStateManager,
    deserialize_state,
    serialize_state,
    set_redis_client,
)
from app.telegram import ADMIN_STATE_TTL_SECONDS, TelegramBot


@pytest.fixture
def fake_redis():
    client = fakeredis.FakeRedis(decode_responses=True)
    set_redis_client(client)
    yield client
    client.flushall()
    set_redis_client(None)


class TestTelegramStatePersistence:
    def test_multi_worker_state_persistence_across_local_reset(self, fake_redis):
        """State written through manager can be read after clearing local memory (multi-worker simulation)."""
        mgr = TelegramStateManager("telegram:state:admin", default_ttl=300, redis_client=fake_redis)
        admin_id = 9901

        # Write state
        mgr[admin_id] = {
            "action": "awaiting_price_input",
            "product_id": 42,
            "created_at": time.time(),
        }

        # Clear process-local memory to simulate reading from another worker process
        mgr._local_cache.clear()
        assert len(mgr._local_cache) == 0

        # Read state back
        assert admin_id in mgr
        st = mgr[admin_id]
        assert st["action"] == "awaiting_price_input"
        assert st["product_id"] == 42

    def test_delete_state_removes_from_redis_and_local(self, fake_redis):
        """Deleting or popping state removes it from both Redis and local cache."""
        mgr = TelegramStateManager("telegram:state:admin", default_ttl=300, redis_client=fake_redis)
        admin_id = 9902

        mgr[admin_id] = {"action": "confirm_broadcast", "text": "Hello"}
        assert admin_id in mgr

        # Pop state
        popped = mgr.pop(admin_id)
        assert popped["action"] == "confirm_broadcast"
        assert admin_id not in mgr

        # Verify Redis key is truly deleted
        assert fake_redis.get(f"telegram:state:admin:{admin_id}") is None

        # Verify reading after local clear also returns None
        mgr._local_cache.clear()
        assert mgr.get(admin_id) is None

    def test_in_place_mutation_synchronization(self, fake_redis):
        """Mutating state dict in-place syncs automatically to Redis via SyncStateDict."""
        mgr = TelegramStateManager("telegram:state:admin", default_ttl=300, redis_client=fake_redis)
        admin_id = 9903

        mgr[admin_id] = {
            "action": "awaiting_price_input",
            "created_at": time.time(),
        }

        # Retrieve state and mutate in-place (common in telegram.py handlers)
        state = mgr[admin_id]
        assert isinstance(state, SyncStateDict)
        state["action"] = "confirm_price_change"
        state["new_price"] = Decimal("199.99")

        # Clear local cache to simulate another worker reading the updated state
        mgr._local_cache.clear()

        reloaded = mgr[admin_id]
        assert reloaded["action"] == "confirm_price_change"
        assert reloaded["new_price"] == Decimal("199.99")
        assert isinstance(reloaded["new_price"], Decimal)

    def test_decimal_serialization_exact_preservation(self, fake_redis):
        """Decimals are serialized and deserialized with full numerical precision without float conversion."""
        mgr = TelegramStateManager("telegram:state:user", default_ttl=300, redis_client=fake_redis)
        user_id = 8801

        original_amount = Decimal("50.00")
        mgr[user_id] = {
            "action": "awaiting_deposit_wallet_number",
            "amount": original_amount,
            "method": "vf_cash",
            "created_at": time.time(),
        }

        # Clear local memory
        mgr._local_cache.clear()

        loaded = mgr.get(user_id)
        assert loaded is not None
        assert isinstance(loaded["amount"], Decimal)
        assert loaded["amount"] == original_amount
        assert str(loaded["amount"]) == "50.00"

    def test_state_isolation_between_admin_and_user_namespaces(self, fake_redis):
        """Admin state and User state cannot collide even if they share the exact same numeric ID."""
        admin_mgr = TelegramStateManager("telegram:state:admin", default_ttl=300, redis_client=fake_redis)
        user_mgr = TelegramStateManager("telegram:state:user", default_ttl=300, redis_client=fake_redis)
        shared_id = 77777

        admin_mgr[shared_id] = {"action": "admin_audit_flow", "role": "admin"}
        user_mgr[shared_id] = {"action": "awaiting_promo_redeem", "role": "customer"}

        # Local cache clear
        admin_mgr._local_cache.clear()
        user_mgr._local_cache.clear()

        # Admin state cannot see user state and vice-versa
        assert admin_mgr[shared_id]["role"] == "admin"
        assert admin_mgr[shared_id]["action"] == "admin_audit_flow"

        assert user_mgr[shared_id]["role"] == "customer"
        assert user_mgr[shared_id]["action"] == "awaiting_promo_redeem"

        # Check distinct Redis keys
        assert fake_redis.get(f"telegram:state:admin:{shared_id}") is not None
        assert fake_redis.get(f"telegram:state:user:{shared_id}") is not None
        assert fake_redis.get(f"telegram:state:admin:{shared_id}") != fake_redis.get(f"telegram:state:user:{shared_id}")

    def test_cross_user_isolation(self, fake_redis):
        """User A and User B states are strictly isolated."""
        mgr = TelegramStateManager("telegram:state:user", default_ttl=300, redis_client=fake_redis)

        mgr[1001] = {"action": "user_1_action"}
        mgr[1002] = {"action": "user_2_action"}

        mgr._local_cache.clear()

        assert mgr[1001]["action"] == "user_1_action"
        assert mgr[1002]["action"] == "user_2_action"

        # Deleting 1001 does not affect 1002
        mgr.pop(1001)
        mgr._local_cache.clear()

        assert 1001 not in mgr
        assert 1002 in mgr
        assert mgr[1002]["action"] == "user_2_action"

    def test_ttl_expiration(self, fake_redis):
        """Expired state key behaves as missing."""
        mgr = TelegramStateManager("telegram:state:admin", default_ttl=2, redis_client=fake_redis)
        admin_id = 9904

        mgr[admin_id] = {"action": "expiring_action", "created_at": time.time()}
        assert admin_id in mgr

        # Expire key in Redis
        fake_redis.delete(f"telegram:state:admin:{admin_id}")
        mgr._local_cache.clear()

        assert admin_id not in mgr
        assert mgr.get(admin_id) is None

    def test_malformed_json_discarded_safely(self, fake_redis):
        """Corrupted JSON payload in Redis does not crash the handler and is discarded cleanly."""
        mgr = TelegramStateManager("telegram:state:admin", default_ttl=300, redis_client=fake_redis)
        admin_id = 9905

        # Manually poison Redis key with invalid JSON
        fake_redis.set(f"telegram:state:admin:{admin_id}", "{broken_json: None")

        # Must not raise exception
        result = mgr.get(admin_id)
        assert result is None
        assert admin_id not in mgr
        # Corrupted key was purged from Redis
        assert fake_redis.get(f"telegram:state:admin:{admin_id}") is None

    def test_redis_unavailable_fallback_to_local(self):
        """When Redis is None or unavailable, operations gracefully use in-memory cache."""
        mgr = TelegramStateManager("telegram:state:admin", default_ttl=300, redis_client=None)
        admin_id = 9906

        mgr[admin_id] = {"action": "in_memory_only"}
        assert admin_id in mgr
        assert mgr[admin_id]["action"] == "in_memory_only"

        # Mutate in-place
        mgr[admin_id]["action"] = "updated_in_memory"
        assert mgr[admin_id]["action"] == "updated_in_memory"

        # Delete
        mgr.pop(admin_id)
        assert admin_id not in mgr

    def test_redis_reconnect_recovery(self, fake_redis):
        """State manager recovers when Redis becomes available after a downtime period."""
        # Start with broken Redis client
        broken_client = MagicMock()
        broken_client.set.side_effect = redis.ConnectionError("Redis down")
        broken_client.get.side_effect = redis.ConnectionError("Redis down")
        broken_client.delete.side_effect = redis.ConnectionError("Redis down")

        mgr = TelegramStateManager("telegram:state:admin", default_ttl=300, redis_client=broken_client)
        admin_id = 9907

        # Should not crash; falls back to local cache
        mgr[admin_id] = {"action": "fallback_action"}
        assert admin_id in mgr
        assert mgr[admin_id]["action"] == "fallback_action"

        # Now Redis reconnects (switch to working fake_redis)
        mgr._custom_redis_client = fake_redis
        mgr[admin_id] = {"action": "redis_restored"}

        # Verify Redis now receives the state
        mgr._local_cache.clear()
        assert admin_id in mgr
        assert mgr[admin_id]["action"] == "redis_restored"


class TestTelegramBotStateIntegration:
    def test_telegram_bot_admin_state_persists_in_redis(self, fake_redis):
        """TelegramBot admin states are backed by Redis and survive memory clearing."""
        settings = Settings(app_env="test", telegram_bot_token="test_token")
        mock_client = MagicMock()
        bot = TelegramBot(settings, mock_client)

        admin_id = 11111
        bot._admin_states[admin_id] = {
            "action": "awaiting_broadcast_text",
            "created_at": time.time(),
        }

        # Clear process memory
        bot._admin_states._local_cache.clear()

        # Bot can still read active admin state
        assert admin_id in bot._admin_states
        state = bot._admin_states[admin_id]
        assert state["action"] == "awaiting_broadcast_text"

    def test_telegram_bot_user_state_persists_in_redis(self, fake_redis):
        """TelegramBot user states are backed by Redis and survive memory clearing."""
        settings = Settings(app_env="test", telegram_bot_token="test_token")
        mock_client = MagicMock()
        bot = TelegramBot(settings, mock_client)

        user_id = 22222
        bot._user_states[user_id] = {
            "action": "awaiting_promo_redeem",
            "created_at": time.time(),
        }

        # Clear process memory
        bot._user_states._local_cache.clear()

        assert user_id in bot._user_states
        state = bot._user_states[user_id]
        assert state["action"] == "awaiting_promo_redeem"
