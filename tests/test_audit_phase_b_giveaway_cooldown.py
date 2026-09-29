"""Phase B Regression Tests for AUD-MED-03: Giveaway Promo Cooldown Persistence and Atomicity.

Verifies:
1. First request allowed when no cooldown active.
2. Immediate second request blocked with positive remaining cooldown.
3. Expired cooldown allows subsequent redemption.
4. Concurrent requests for same user allow exactly one request and block the other.
5. Cross-user isolation: User A's cooldown never blocks User B.
6. Graceful in-memory fallback when Redis is unavailable.
7. Memory reset / restart simulation: Cooldown survives local memory clearance.
8. Non-giveaway or invalid promo codes release cooldown immediately.
9. End-to-end TelegramBot handler enforcement.
"""
from __future__ import annotations

import concurrent.futures
import time
from unittest.mock import MagicMock, patch

import fakeredis
import pytest

from app.config import Settings
from app.models import Category, Product, PromoCode, User
from app.redis_client import GiveawayPromoCooldownManager, set_redis_client
from app.telegram import PROMO_GIVEAWAY_COOLDOWN_SECONDS, TelegramBot


@pytest.fixture
def fake_redis():
    client = fakeredis.FakeRedis(decode_responses=True)
    set_redis_client(client)
    yield client
    client.flushall()
    set_redis_client(None)


class TestGiveawayPromoCooldown:
    def test_first_request_allowed(self, fake_redis):
        """When no cooldown exists, the first request is allowed."""
        gw = GiveawayPromoCooldownManager(cooldown_seconds=60, redis_client=fake_redis)
        user_id = 1001

        assert gw.acquire(user_id) is True
        assert gw.get_remaining(user_id) > 0

    def test_immediate_second_request_blocked(self, fake_redis):
        """Immediate subsequent request for the same user is blocked."""
        gw = GiveawayPromoCooldownManager(cooldown_seconds=60, redis_client=fake_redis)
        user_id = 1002

        assert gw.acquire(user_id) is True
        # Second immediate request must fail atomically
        assert gw.acquire(user_id) is False
        assert gw.get_remaining(user_id) > 0

    def test_expired_cooldown_allowed(self, fake_redis):
        """After cooldown expiration, a new request is permitted."""
        gw = GiveawayPromoCooldownManager(cooldown_seconds=2, redis_client=fake_redis)
        user_id = 1003

        assert gw.acquire(user_id) is True
        assert gw.acquire(user_id) is False

        # Expire key in Redis
        fake_redis.delete(f"giveaway:promo:cooldown:{user_id}")
        gw._local_cooldowns.clear()

        assert gw.acquire(user_id) is True

    def test_concurrent_requests_atomic_exact_one(self, fake_redis):
        """Two simultaneous concurrent requests for the same user allow exactly one and block the other."""
        gw = GiveawayPromoCooldownManager(cooldown_seconds=60, redis_client=fake_redis)
        user_id = 1004

        results = []

        def try_acquire():
            return gw.acquire(user_id)

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            f1 = executor.submit(try_acquire)
            f2 = executor.submit(try_acquire)
            results = [f1.result(), f2.result()]

        # Exactly one True, exactly one False
        assert results.count(True) == 1
        assert results.count(False) == 1

    def test_different_users_independent_cooldowns(self, fake_redis):
        """User A's cooldown does not block User B."""
        gw = GiveawayPromoCooldownManager(cooldown_seconds=60, redis_client=fake_redis)
        user_a = 2001
        user_b = 2002

        assert gw.acquire(user_a) is True
        # User B should be completely unrestricted
        assert gw.acquire(user_b) is True
        # Immediate retry for User A remains blocked
        assert gw.acquire(user_a) is False
        # Immediate retry for User B remains blocked
        assert gw.acquire(user_b) is False

    def test_redis_unavailable_fallback_behavior(self):
        """When Redis is None or unavailable, thread-locked in-memory fallback functions correctly."""
        gw = GiveawayPromoCooldownManager(cooldown_seconds=60, redis_client=None)
        user_id = 3001

        assert gw.acquire(user_id) is True
        assert gw.acquire(user_id) is False
        assert gw.get_remaining(user_id) > 0

        # Release cooldown
        gw.release(user_id)
        assert gw.acquire(user_id) is True

    def test_restart_memory_reset_simulation(self, fake_redis):
        """Cooldown survives local memory reset because Redis is the shared authoritative source."""
        gw = GiveawayPromoCooldownManager(cooldown_seconds=60, redis_client=fake_redis)
        user_id = 4001

        # User acquires cooldown
        assert gw.acquire(user_id) is True

        # Clear process memory to simulate process restart or request hitting another worker
        gw._local_cooldowns.clear()
        assert len(gw._local_cooldowns) == 0

        # The user is STILL blocked because Redis key exists
        assert gw.acquire(user_id) is False
        assert gw.get_remaining(user_id) > 0

    def test_release_on_invalid_or_non_giveaway_code(self, fake_redis):
        """Releasing cooldown removes key from both Redis and local memory."""
        gw = GiveawayPromoCooldownManager(cooldown_seconds=60, redis_client=fake_redis)
        user_id = 5001

        assert gw.acquire(user_id) is True
        assert gw.acquire(user_id) is False

        # Release (e.g. after invalid code entry)
        gw.release(user_id)

        # Redis key deleted
        assert fake_redis.get(f"giveaway:promo:cooldown:{user_id}") is None
        # User can now retry immediately
        assert gw.acquire(user_id) is True


class TestTelegramBotGiveawayCooldownIntegration:
    def test_bot_blocks_immediate_second_giveaway_redemption(self, db, fake_redis):
        """TelegramBot blocks rapid back-to-back giveaway promo code redemptions across workers."""
        settings = Settings(app_env="test", telegram_bot_token="test_token")
        mock_client = MagicMock()
        bot = TelegramBot(settings, mock_client, db_factory=lambda: db)

        # Setup user
        tg_uid = 6001
        user = db.scalar(User.__table__.select().where(User.telegram_user_id == tg_uid))
        if not user:
            db_user = User(
                telegram_user_id=tg_uid,
                username="gw_tester",
                first_name="Tester",
                language_code="en",
            )
            db.add(db_user)
            db.commit()

        # Create two valid giveaway promo codes
        code1 = PromoCode(
            code="GWCODE1",
            reward_type="GIVEAWAY_CHANCE",
            giveaway_chance_count=1,
            max_uses=10,
            max_uses_per_user=5,
            is_active=True,
        )
        code2 = PromoCode(
            code="GWCODE2",
            reward_type="GIVEAWAY_CHANCE",
            giveaway_chance_count=1,
            max_uses=10,
            max_uses_per_user=5,
            is_active=True,
        )
        db.add_all([code1, code2])
        db.commit()

        user_dict = {"id": tg_uid, "first_name": "Tester", "language_code": "en"}

        # 1. Redeem first code -> should succeed
        bot._handle_promocode_redemption(db, 12345, user_dict, "GWCODE1")
        assert len(mock_client.send_message.call_args_list) == 1
        call_text = mock_client.send_message.call_args_list[0][0][1]
        assert "Promo Code Redeemed!" in call_text

        # Clear process memory to simulate request hitting another worker container
        bot._giveaway_promo_cooldowns._local_cooldowns.clear()

        # 2. Try redeeming second code immediately -> must be BLOCKED by Redis cooldown
        bot._handle_promocode_redemption(db, 12345, user_dict, "GWCODE2")
        assert len(mock_client.send_message.call_args_list) == 2
        blocked_text = mock_client.send_message.call_args_list[1][0][1]
        assert "Please wait before redeeming another giveaway ticket code" in blocked_text
