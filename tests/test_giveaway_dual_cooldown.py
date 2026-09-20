"""tests/test_giveaway_dual_cooldown.py

End-to-End Dual Giveaway Cooldown System Tests:
1. Free Turn Cooldown (Tests 1-4)
   - First Free Turn succeeds
   - last_free_attempt_at is populated
   - Second Free Turn before cooldown is rejected
   - Free Turn after cooldown succeeds
2. Bonus Ticket Cooldown (Tests 5-9)
   - First Bonus Ticket succeeds
   - last_bonus_attempt_at is populated
   - Bonus before cooldown expires is rejected
   - Bonus after cooldown succeeds
   - bonus_cooldown_seconds = 0 allows immediate reuse subject to ticket rules
3. Decoupling & Independence (Tests 10-12)
   - Free Turn -> Bonus: Bonus behavior follows Bonus cooldown, last_free_attempt_at remains unchanged
   - Bonus -> Free: Free behavior follows Free cooldown, last_bonus_attempt_at does not affect Free cooldown
   - Multiple Bonus Tickets: Each successful Bonus attempt updates only Bonus timestamp
4. Admin Cooldown Management & Validation (Tests 13-18)
   - Admin can update Free cooldown
   - Admin can update Bonus cooldown
   - Invalid values are rejected with 422 / ValueError
   - Audit event is created in AdminAuditLog
   - Updated values are returned
   - Existing giveaways use defaults (3600s / 300s)
5. Dynamic Cooldown Changes (Tests 19-21)
   - Reduce cooldown while player is waiting
   - Increase cooldown while player is waiting
   - Remaining time is dynamically calculated from timestamp + current config
6. Concurrency / Race Condition Protection (Test 22)
   - Simultaneous attempts cannot bypass cooldown
7. API Integration (Customer & Admin APIs)
   - Customer detail exposes decoupled cooldowns and server_time
   - Admin PATCH endpoint updates configuration atomically
"""
from __future__ import annotations

import concurrent.futures
import math
import os
import tempfile
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import Base, get_db
from app.main import admin_api_rate_limiter, app, login_rate_limiter, public_rate_limiter
from app.models import (
    AdminAuditLog,
    AdminUser,
    AuditLog,
    Category,
    Giveaway,
    GiveawayAttempt,
    GiveawayParticipant,
    GiveawayTicket,
    Product,
    Provider,
    Referral,
    ReferralChance,
    User,
)
from app.services.admin_auth import hash_password
from app.services.giveaway_service import (
    DEFAULT_BONUS_COOLDOWN_SECONDS,
    DEFAULT_FREE_COOLDOWN_SECONDS,
    MAX_BONUS_COOLDOWN_SECONDS,
    MAX_FREE_COOLDOWN_SECONDS,
    MIN_BONUS_COOLDOWN_SECONDS,
    MIN_FREE_COOLDOWN_SECONDS,
    AttemptResultType,
    GiveawayService,
    _ensure_utc,
    utc_now,
)
from app.services.referral_service import ReferralService


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def reset_limiters():
    public_rate_limiter.reset()
    admin_api_rate_limiter.reset()
    login_rate_limiter.reset()
    yield
    public_rate_limiter.reset()
    admin_api_rate_limiter.reset()
    login_rate_limiter.reset()


@pytest.fixture
def test_db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)


@pytest.fixture
def env_setup(test_db):
    user = User(telegram_user_id=123456, username="test_player", first_name="PlayerOne")
    referrer = User(telegram_user_id=654321, username="test_referrer", first_name="ReferrerBob")
    category = Category(name="Streaming", slug="streaming")
    provider = Provider(slug="insightx", name="InsightX", is_active=True)
    test_db.add_all([user, referrer, category, provider])
    test_db.flush()

    product = Product(
        name="ChatGPT Plus 1 Month",
        provider_id=provider.id,
        supplier_product_id="gpt-1m",
        category_id=category.id,
        supplier_cost=Decimal("500.00"),
        customer_price=Decimal("700.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
    )
    test_db.add(product)
    test_db.commit()

    settings = Settings(
        app_env="test",
        database_url="sqlite://",
    )
    return {"db": test_db, "user": user, "referrer": referrer, "product": product, "settings": settings}


def grant_bonus_ticket(db, user: User, referrer: User, giveaway_id: int) -> ReferralChance:
    """Helper to grant a user an available bonus referral chance."""
    ref = db.scalar(select(Referral).where(Referral.referee_id == user.id))
    if not ref:
        ref = Referral(
            referrer_id=referrer.id,
            referee_id=user.id,
            status="CONFIRMED",
        )
        db.add(ref)
        db.flush()

    chance = ReferralChance(
        referral_id=ref.id,
        user_id=user.id,
        tier="GIVEAWAY",
        giveaway_id=giveaway_id,
        status="AVAILABLE",
    )
    db.add(chance)
    db.commit()
    return chance


# ===========================================================================
# 1. FREE TURN TESTS (Tests 1 - 4)
# ===========================================================================

def test_01_first_free_turn_succeeds(env_setup):
    """1. First Free Turn succeeds."""
    db = env_setup["db"]
    user = env_setup["user"]
    product = env_setup["product"]
    settings = env_setup["settings"]

    svc = GiveawayService(db, settings)
    gw = svc.create_giveaway(name="Free GW", product_id=product.id, ticket_count=10, winner_count=1)
    svc.activate_giveaway(gw.id)

    # Pick a losing ticket to test cooldown tracking
    losing_ticket = next(t for t in svc.get_giveaway_tickets(gw.id) if not t.is_winner)
    res = svc.process_ticket_attempt(gw.id, user.id, losing_ticket.number)

    assert res.type == AttemptResultType.LOSS
    assert res.attempt_type == "FREE"
    assert res.remaining_free_cooldown_seconds == 3600
    assert res.remaining_bonus_cooldown_seconds == 0


def test_02_last_free_attempt_at_populated(env_setup):
    """2. last_free_attempt_at is populated on participant record."""
    db = env_setup["db"]
    user = env_setup["user"]
    product = env_setup["product"]
    settings = env_setup["settings"]

    svc = GiveawayService(db, settings)
    gw = svc.create_giveaway(name="Free GW", product_id=product.id, ticket_count=10, winner_count=1)
    svc.activate_giveaway(gw.id)

    losing_ticket = next(t for t in svc.get_giveaway_tickets(gw.id) if not t.is_winner)
    svc.process_ticket_attempt(gw.id, user.id, losing_ticket.number)

    participant = db.scalar(
        select(GiveawayParticipant).where(
            GiveawayParticipant.giveaway_id == gw.id,
            GiveawayParticipant.user_id == user.id,
        )
    )
    assert participant is not None
    assert participant.last_free_attempt_at is not None
    assert participant.last_bonus_attempt_at is None
    assert participant.last_attempted_at is not None


def test_03_second_free_turn_before_cooldown_rejected(env_setup):
    """3. Second Free Turn before cooldown is rejected with COOLDOWN_ACTIVE."""
    db = env_setup["db"]
    user = env_setup["user"]
    product = env_setup["product"]
    settings = env_setup["settings"]

    svc = GiveawayService(db, settings)
    gw = svc.create_giveaway(name="Free GW", product_id=product.id, ticket_count=10, winner_count=1)
    svc.activate_giveaway(gw.id)

    losing_tickets = [t for t in svc.get_giveaway_tickets(gw.id) if not t.is_winner]
    res1 = svc.process_ticket_attempt(gw.id, user.id, losing_tickets[0].number)
    assert res1.type == AttemptResultType.LOSS

    # Immediate second attempt with NO bonus tickets
    res2 = svc.process_ticket_attempt(gw.id, user.id, losing_tickets[1].number)
    assert res2.type == AttemptResultType.COOLDOWN_ACTIVE
    assert res2.attempt_type == "FREE"
    assert res2.remaining_free_cooldown_seconds > 0
    assert res2.remaining_cooldown_seconds == res2.remaining_free_cooldown_seconds


def test_04_free_turn_after_cooldown_succeeds(env_setup):
    """4. Free Turn after cooldown expiration succeeds."""
    db = env_setup["db"]
    user = env_setup["user"]
    product = env_setup["product"]
    settings = env_setup["settings"]

    svc = GiveawayService(db, settings)
    gw = svc.create_giveaway(name="Free GW", product_id=product.id, ticket_count=10, winner_count=1)
    svc.activate_giveaway(gw.id)

    losing_tickets = [t for t in svc.get_giveaway_tickets(gw.id) if not t.is_winner]
    res1 = svc.process_ticket_attempt(gw.id, user.id, losing_tickets[0].number)
    assert res1.type == AttemptResultType.LOSS

    # Simulate 3601 seconds passing for Free Turn
    participant = db.scalar(
        select(GiveawayParticipant).where(
            GiveawayParticipant.giveaway_id == gw.id,
            GiveawayParticipant.user_id == user.id,
        )
    )
    participant.last_free_attempt_at = utc_now() - timedelta(seconds=3601)
    db.commit()

    # Now second attempt should succeed
    res2 = svc.process_ticket_attempt(gw.id, user.id, losing_tickets[1].number)
    assert res2.type in (AttemptResultType.WIN, AttemptResultType.LOSS)
    assert res2.attempt_type == "FREE"


# ===========================================================================
# 2. BONUS TICKET TESTS (Tests 5 - 9)
# ===========================================================================

def test_05_first_bonus_ticket_succeeds(env_setup):
    """5. First Bonus Ticket succeeds when user is on Free cooldown and holds a bonus chance."""
    db = env_setup["db"]
    user = env_setup["user"]
    referrer = env_setup["referrer"]
    product = env_setup["product"]
    settings = env_setup["settings"]

    svc = GiveawayService(db, settings)
    gw = svc.create_giveaway(name="Bonus GW", product_id=product.id, ticket_count=10, winner_count=1)
    svc.activate_giveaway(gw.id)

    # First use free turn
    losing_tickets = [t for t in svc.get_giveaway_tickets(gw.id) if not t.is_winner]
    res_free = svc.process_ticket_attempt(gw.id, user.id, losing_tickets[0].number)
    assert res_free.type == AttemptResultType.LOSS
    assert res_free.attempt_type == "FREE"

    # Grant bonus ticket
    chance = grant_bonus_ticket(db, user, referrer, gw.id)

    # Use bonus ticket
    res_bonus = svc.process_ticket_attempt(gw.id, user.id, losing_tickets[1].number)
    assert res_bonus.type == AttemptResultType.LOSS
    assert res_bonus.attempt_type == "BONUS"
    assert res_bonus.remaining_bonus_cooldown_seconds == 300

    # Verify chance consumed
    db.refresh(chance)
    assert chance.status == "CLAIMED"


def test_06_last_bonus_attempt_at_populated(env_setup):
    """6. last_bonus_attempt_at is populated when bonus ticket is consumed."""
    db = env_setup["db"]
    user = env_setup["user"]
    referrer = env_setup["referrer"]
    product = env_setup["product"]
    settings = env_setup["settings"]

    svc = GiveawayService(db, settings)
    gw = svc.create_giveaway(name="Bonus GW", product_id=product.id, ticket_count=10, winner_count=1)
    svc.activate_giveaway(gw.id)

    losing_tickets = [t for t in svc.get_giveaway_tickets(gw.id) if not t.is_winner]
    svc.process_ticket_attempt(gw.id, user.id, losing_tickets[0].number)
    grant_bonus_ticket(db, user, referrer, gw.id)

    svc.process_ticket_attempt(gw.id, user.id, losing_tickets[1].number)

    participant = db.scalar(
        select(GiveawayParticipant).where(
            GiveawayParticipant.giveaway_id == gw.id,
            GiveawayParticipant.user_id == user.id,
        )
    )
    assert participant.last_bonus_attempt_at is not None
    assert participant.last_free_attempt_at is not None


def test_07_bonus_before_cooldown_expires_rejected(env_setup):
    """7. Bonus before cooldown expires (300s) is rejected."""
    db = env_setup["db"]
    user = env_setup["user"]
    referrer = env_setup["referrer"]
    product = env_setup["product"]
    settings = env_setup["settings"]

    svc = GiveawayService(db, settings)
    gw = svc.create_giveaway(name="Bonus GW", product_id=product.id, ticket_count=10, winner_count=1)
    svc.activate_giveaway(gw.id)

    losing_tickets = [t for t in svc.get_giveaway_tickets(gw.id) if not t.is_winner]
    svc.process_ticket_attempt(gw.id, user.id, losing_tickets[0].number)

    # Grant 2 bonus tickets
    grant_bonus_ticket(db, user, referrer, gw.id)
    grant_bonus_ticket(db, user, referrer, gw.id)

    # First bonus attempt succeeds
    res_bonus1 = svc.process_ticket_attempt(gw.id, user.id, losing_tickets[1].number)
    assert res_bonus1.type == AttemptResultType.LOSS
    assert res_bonus1.attempt_type == "BONUS"

    # Immediate second bonus attempt -> REJECTED with BONUS cooldown
    res_bonus2 = svc.process_ticket_attempt(gw.id, user.id, losing_tickets[2].number)
    assert res_bonus2.type == AttemptResultType.COOLDOWN_ACTIVE
    assert res_bonus2.attempt_type == "BONUS"
    assert res_bonus2.remaining_bonus_cooldown_seconds > 0
    assert "Bonus ticket cooldown active" in res_bonus2.message


def test_08_bonus_after_cooldown_succeeds(env_setup):
    """8. Bonus after cooldown expires (300s) succeeds."""
    db = env_setup["db"]
    user = env_setup["user"]
    referrer = env_setup["referrer"]
    product = env_setup["product"]
    settings = env_setup["settings"]

    svc = GiveawayService(db, settings)
    gw = svc.create_giveaway(name="Bonus GW", product_id=product.id, ticket_count=10, winner_count=1)
    svc.activate_giveaway(gw.id)

    losing_tickets = [t for t in svc.get_giveaway_tickets(gw.id) if not t.is_winner]
    svc.process_ticket_attempt(gw.id, user.id, losing_tickets[0].number)

    grant_bonus_ticket(db, user, referrer, gw.id)
    grant_bonus_ticket(db, user, referrer, gw.id)

    # First bonus
    svc.process_ticket_attempt(gw.id, user.id, losing_tickets[1].number)

    # Advance bonus cooldown by 301 seconds
    participant = db.scalar(
        select(GiveawayParticipant).where(
            GiveawayParticipant.giveaway_id == gw.id,
            GiveawayParticipant.user_id == user.id,
        )
    )
    participant.last_bonus_attempt_at = utc_now() - timedelta(seconds=301)
    db.commit()

    # Second bonus attempt now succeeds!
    res_bonus2 = svc.process_ticket_attempt(gw.id, user.id, losing_tickets[2].number)
    assert res_bonus2.type in (AttemptResultType.WIN, AttemptResultType.LOSS)
    assert res_bonus2.attempt_type == "BONUS"


def test_09_bonus_cooldown_zero_allows_immediate_reuse(env_setup):
    """9. bonus_cooldown_seconds = 0 allows immediate reuse of bonus tickets subject to ticket count."""
    db = env_setup["db"]
    user = env_setup["user"]
    referrer = env_setup["referrer"]
    product = env_setup["product"]
    settings = env_setup["settings"]

    svc = GiveawayService(db, settings)
    gw = svc.create_giveaway(
        name="Zero Bonus CD GW",
        product_id=product.id,
        ticket_count=10,
        winner_count=1,
        cooldown_seconds=3600,
        bonus_cooldown_seconds=0,
    )
    svc.activate_giveaway(gw.id)

    losing_tickets = [t for t in svc.get_giveaway_tickets(gw.id) if not t.is_winner]
    # Free attempt
    svc.process_ticket_attempt(gw.id, user.id, losing_tickets[0].number)

    # Grant 2 bonus tickets
    grant_bonus_ticket(db, user, referrer, gw.id)
    grant_bonus_ticket(db, user, referrer, gw.id)

    # First bonus attempt
    res1 = svc.process_ticket_attempt(gw.id, user.id, losing_tickets[1].number)
    assert res1.attempt_type == "BONUS"
    assert res1.remaining_bonus_cooldown_seconds == 0

    # Immediate second bonus attempt succeeds without waiting!
    res2 = svc.process_ticket_attempt(gw.id, user.id, losing_tickets[2].number)
    assert res2.attempt_type == "BONUS"
    assert res2.type == AttemptResultType.LOSS


# ===========================================================================
# 3. DECOUPLING & INDEPENDENCE (Tests 10 - 12)
# ===========================================================================

def test_10_decoupling_free_then_bonus_preserves_free_timestamp(env_setup):
    """10. Free Turn -> Bonus: last_free_attempt_at remains unchanged by Bonus ticket."""
    db = env_setup["db"]
    user = env_setup["user"]
    referrer = env_setup["referrer"]
    product = env_setup["product"]
    settings = env_setup["settings"]

    svc = GiveawayService(db, settings)
    gw = svc.create_giveaway(name="Decoupled GW", product_id=product.id, ticket_count=10, winner_count=1)
    svc.activate_giveaway(gw.id)

    losing_tickets = [t for t in svc.get_giveaway_tickets(gw.id) if not t.is_winner]
    # 1. Use Free Turn
    t0 = utc_now() - timedelta(minutes=10)
    svc.process_ticket_attempt(gw.id, user.id, losing_tickets[0].number)

    participant = db.scalar(
        select(GiveawayParticipant).where(
            GiveawayParticipant.giveaway_id == gw.id,
            GiveawayParticipant.user_id == user.id,
        )
    )
    # Manually lock free timestamp to t0
    participant.last_free_attempt_at = t0
    db.commit()

    # 2. Grant and use Bonus ticket
    grant_bonus_ticket(db, user, referrer, gw.id)
    svc.process_ticket_attempt(gw.id, user.id, losing_tickets[1].number)

    # 3. Verify last_free_attempt_at was NOT modified
    db.refresh(participant)
    assert _ensure_utc(participant.last_free_attempt_at) == t0
    assert _ensure_utc(participant.last_bonus_attempt_at) > t0


def test_11_decoupling_bonus_does_not_affect_free_cooldown(env_setup):
    """11. Bonus -> Free: Free cooldown advances uninterrupted regardless of Bonus ticket activity."""
    db = env_setup["db"]
    user = env_setup["user"]
    referrer = env_setup["referrer"]
    product = env_setup["product"]
    settings = env_setup["settings"]

    svc = GiveawayService(db, settings)
    gw = svc.create_giveaway(name="Decoupled GW", product_id=product.id, ticket_count=10, winner_count=1)
    svc.activate_giveaway(gw.id)

    losing_tickets = [t for t in svc.get_giveaway_tickets(gw.id) if not t.is_winner]
    # Free turn used 3590 seconds ago (10 seconds remaining)
    svc.process_ticket_attempt(gw.id, user.id, losing_tickets[0].number)
    participant = db.scalar(
        select(GiveawayParticipant).where(
            GiveawayParticipant.giveaway_id == gw.id,
            GiveawayParticipant.user_id == user.id,
        )
    )
    participant.last_free_attempt_at = utc_now() - timedelta(seconds=3590)
    db.commit()

    # User uses a Bonus ticket now
    grant_bonus_ticket(db, user, referrer, gw.id)
    svc.process_ticket_attempt(gw.id, user.id, losing_tickets[1].number)

    # Check remaining cooldowns
    rem_free, rem_bonus = svc.get_remaining_cooldowns(gw.id, user.id)
    # Free cooldown is still ~10s or less, not reset to 3600!
    assert rem_free <= 10
    # Bonus cooldown is 300s
    assert rem_bonus > 290


def test_12_multiple_bonus_tickets_update_only_bonus_timestamp(env_setup):
    """12. Multiple Bonus Tickets: Each successful Bonus attempt updates only Bonus timestamp."""
    db = env_setup["db"]
    user = env_setup["user"]
    referrer = env_setup["referrer"]
    product = env_setup["product"]
    settings = env_setup["settings"]

    svc = GiveawayService(db, settings)
    gw = svc.create_giveaway(
        name="Multi Bonus GW",
        product_id=product.id,
        ticket_count=10,
        winner_count=1,
        bonus_cooldown_seconds=0,  # 0s to allow multiple in quick succession
    )
    svc.activate_giveaway(gw.id)

    losing_tickets = [t for t in svc.get_giveaway_tickets(gw.id) if not t.is_winner]
    svc.process_ticket_attempt(gw.id, user.id, losing_tickets[0].number)

    participant = db.scalar(
        select(GiveawayParticipant).where(
            GiveawayParticipant.giveaway_id == gw.id,
            GiveawayParticipant.user_id == user.id,
        )
    )
    original_free_ts = participant.last_free_attempt_at

    for i in range(1, 4):
        grant_bonus_ticket(db, user, referrer, gw.id)
        svc.process_ticket_attempt(gw.id, user.id, losing_tickets[i].number)
        db.refresh(participant)
        assert participant.last_free_attempt_at == original_free_ts
        assert participant.last_bonus_attempt_at is not None


# ===========================================================================
# 4. ADMIN COOLDOWN MANAGEMENT & VALIDATION (Tests 13 - 18)
# ===========================================================================

def test_13_admin_can_update_free_cooldown(env_setup):
    """13. Admin can update Free cooldown."""
    db = env_setup["db"]
    product = env_setup["product"]
    settings = env_setup["settings"]

    svc = GiveawayService(db, settings)
    gw = svc.create_giveaway(name="Admin GW", product_id=product.id, ticket_count=10, winner_count=1)

    updated = svc.update_giveaway_cooldowns(
        giveaway_id=gw.id,
        cooldown_seconds=1800,  # 30 min
        bonus_cooldown_seconds=None,
        admin_user_id=1,
    )
    assert updated.cooldown_seconds == 1800
    assert updated.bonus_cooldown_seconds == 300


def test_14_admin_can_update_bonus_cooldown(env_setup):
    """14. Admin can update Bonus cooldown."""
    db = env_setup["db"]
    product = env_setup["product"]
    settings = env_setup["settings"]

    svc = GiveawayService(db, settings)
    gw = svc.create_giveaway(name="Admin GW", product_id=product.id, ticket_count=10, winner_count=1)

    updated = svc.update_giveaway_cooldowns(
        giveaway_id=gw.id,
        cooldown_seconds=None,
        bonus_cooldown_seconds=600,  # 10 min
        admin_user_id=1,
    )
    assert updated.cooldown_seconds == 3600
    assert updated.bonus_cooldown_seconds == 600


def test_15_invalid_cooldown_bounds_rejected(env_setup):
    """15. Invalid values (<60 or >86400 for free; <0 or >3600 for bonus) are rejected."""
    db = env_setup["db"]
    product = env_setup["product"]
    settings = env_setup["settings"]

    svc = GiveawayService(db, settings)
    gw = svc.create_giveaway(name="Admin GW", product_id=product.id, ticket_count=10, winner_count=1)

    with pytest.raises(ValueError, match="Free turn cooldown must be between"):
        svc.update_giveaway_cooldowns(gw.id, cooldown_seconds=30)  # below 60

    with pytest.raises(ValueError, match="Free turn cooldown must be between"):
        svc.update_giveaway_cooldowns(gw.id, cooldown_seconds=100000)  # above 86400

    with pytest.raises(ValueError, match="Bonus cooldown must be between"):
        svc.update_giveaway_cooldowns(gw.id, bonus_cooldown_seconds=-1)  # below 0

    with pytest.raises(ValueError, match="Bonus cooldown must be between"):
        svc.update_giveaway_cooldowns(gw.id, bonus_cooldown_seconds=5000)  # above 3600


def test_16_admin_update_creates_audit_event(env_setup):
    """16. Admin cooldown update creates GIVEAWAY_COOLDOWNS_UPDATED in AuditLog."""
    db = env_setup["db"]
    product = env_setup["product"]
    settings = env_setup["settings"]

    svc = GiveawayService(db, settings)
    gw = svc.create_giveaway(name="Admin GW", product_id=product.id, ticket_count=10, winner_count=1)

    svc.update_giveaway_cooldowns(
        giveaway_id=gw.id,
        cooldown_seconds=7200,
        bonus_cooldown_seconds=120,
        admin_user_id=42,
    )

    log = db.scalar(
        select(AuditLog).where(
            AuditLog.event_type == "GIVEAWAY_COOLDOWNS_UPDATED",
            AuditLog.actor_id == "42",
        )
    )
    assert log is not None
    assert log.actor_id == "42"
    assert log.details["old_cooldown_seconds"] == 3600
    assert log.details["new_cooldown_seconds"] == 7200
    assert log.details["old_bonus_cooldown_seconds"] == 300
    assert log.details["new_bonus_cooldown_seconds"] == 120


def test_17_updated_values_returned(env_setup):
    """17. update_giveaway_cooldowns returns refreshed Giveaway model."""
    db = env_setup["db"]
    product = env_setup["product"]
    settings = env_setup["settings"]

    svc = GiveawayService(db, settings)
    gw = svc.create_giveaway(name="Admin GW", product_id=product.id, ticket_count=10, winner_count=1)

    res = svc.update_giveaway_cooldowns(
        giveaway_id=gw.id,
        cooldown_seconds=1200,
        bonus_cooldown_seconds=60,
    )
    assert res.id == gw.id
    assert res.cooldown_seconds == 1200
    assert res.bonus_cooldown_seconds == 60


def test_18_existing_giveaways_use_defaults(env_setup):
    """18. Existing giveaways without explicit cooldowns default to 3600s and 300s."""
    db = env_setup["db"]
    product = env_setup["product"]
    settings = env_setup["settings"]

    svc = GiveawayService(db, settings)
    gw = svc.create_giveaway(name="Default GW", product_id=product.id, ticket_count=10, winner_count=1)

    assert gw.cooldown_seconds == DEFAULT_FREE_COOLDOWN_SECONDS  # 3600
    assert gw.bonus_cooldown_seconds == DEFAULT_BONUS_COOLDOWN_SECONDS  # 300


# ===========================================================================
# 5. DYNAMIC COOLDOWN CHANGES (Tests 19 - 21)
# ===========================================================================

def test_19_reduce_cooldown_while_waiting(env_setup):
    """19. Reduce cooldown while player is waiting: player immediately becomes eligible if elapsed >= new cooldown."""
    db = env_setup["db"]
    user = env_setup["user"]
    product = env_setup["product"]
    settings = env_setup["settings"]

    svc = GiveawayService(db, settings)
    gw = svc.create_giveaway(name="Dynamic GW", product_id=product.id, ticket_count=10, winner_count=1)
    svc.activate_giveaway(gw.id)

    losing_tickets = [t for t in svc.get_giveaway_tickets(gw.id) if not t.is_winner]
    svc.process_ticket_attempt(gw.id, user.id, losing_tickets[0].number)

    # Player played 20 minutes (1200 seconds) ago; originally 40 min remaining
    participant = db.scalar(
        select(GiveawayParticipant).where(
            GiveawayParticipant.giveaway_id == gw.id,
            GiveawayParticipant.user_id == user.id,
        )
    )
    ref_now = utc_now()
    participant.last_free_attempt_at = ref_now - timedelta(seconds=1200)
    db.commit()

    rem_before, _ = svc.get_remaining_cooldowns(gw.id, user.id, now=ref_now)
    assert rem_before == 2400  # 3600 - 1200

    # Admin reduces cooldown to 15 minutes (900 seconds)
    svc.update_giveaway_cooldowns(gw.id, cooldown_seconds=900)

    # Remaining time is immediately 0, player is eligible!
    rem_after, _ = svc.get_remaining_cooldowns(gw.id, user.id, now=ref_now)
    assert rem_after == 0


def test_20_increase_cooldown_while_waiting(env_setup):
    """20. Increase cooldown while player is waiting: remaining time increases dynamically."""
    db = env_setup["db"]
    user = env_setup["user"]
    product = env_setup["product"]
    settings = env_setup["settings"]

    svc = GiveawayService(db, settings)
    gw = svc.create_giveaway(name="Dynamic GW", product_id=product.id, ticket_count=10, winner_count=1)
    svc.activate_giveaway(gw.id)

    losing_tickets = [t for t in svc.get_giveaway_tickets(gw.id) if not t.is_winner]
    svc.process_ticket_attempt(gw.id, user.id, losing_tickets[0].number)

    participant = db.scalar(
        select(GiveawayParticipant).where(
            GiveawayParticipant.giveaway_id == gw.id,
            GiveawayParticipant.user_id == user.id,
        )
    )
    ref_now = utc_now()
    participant.last_free_attempt_at = ref_now - timedelta(seconds=600)  # 10 min ago
    db.commit()

    rem_before, _ = svc.get_remaining_cooldowns(gw.id, user.id, now=ref_now)
    assert rem_before == 3000  # 3600 - 600

    # Admin increases cooldown to 2 hours (7200 seconds)
    svc.update_giveaway_cooldowns(gw.id, cooldown_seconds=7200)

    rem_after, _ = svc.get_remaining_cooldowns(gw.id, user.id, now=ref_now)
    assert rem_after == 6600  # 7200 - 600


def test_21_remaining_time_recalculated_dynamically(env_setup):
    """21. Remaining time is calculated dynamically from timestamp + current config (never persisted)."""
    db = env_setup["db"]
    user = env_setup["user"]
    product = env_setup["product"]
    settings = env_setup["settings"]

    svc = GiveawayService(db, settings)
    gw = svc.create_giveaway(name="Dynamic GW", product_id=product.id, ticket_count=10, winner_count=1)
    svc.activate_giveaway(gw.id)

    p = GiveawayParticipant(
        giveaway_id=gw.id,
        user_id=user.id,
        last_free_attempt_at=utc_now() - timedelta(seconds=500),
        last_bonus_attempt_at=utc_now() - timedelta(seconds=100),
    )
    db.add(p)
    db.commit()

    rem_free, rem_bonus = svc.get_remaining_cooldowns(gw.id, user.id)
    assert 3090 <= rem_free <= 3105  # 3600 - 500
    assert 190 <= rem_bonus <= 205   # 300 - 100


# ===========================================================================
# 6. CONCURRENCY TESTS (Test 22)
# ===========================================================================

def create_thread_safe_session_factory():
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    path = tmp.name.replace("\\", "/")

    engine = create_engine(
        f"sqlite:///{path}",
        connect_args={"timeout": 30.0, "check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.close()

    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)

    def cleanup():
        engine.dispose()
        try:
            if os.path.exists(path):
                os.remove(path)
            for ext in ["-wal", "-shm"]:
                if os.path.exists(path + ext):
                    os.remove(path + ext)
        except OSError:
            pass

    return Session, cleanup


def test_22_concurrency_simultaneous_free_attempts_cannot_bypass():
    """22. Simultaneous Free Turn attempts from same user cannot bypass cooldown."""
    Session, cleanup = create_thread_safe_session_factory()
    try:
        db = Session()
        category = Category(name="Tools", slug="tools")
        provider = Provider(slug="prov", name="Prov", is_active=True)
        db.add_all([category, provider])
        db.flush()

        product = Product(
            name="Prod",
            provider_id=provider.id,
            supplier_product_id="p-1",
            category_id=category.id,
            supplier_cost=Decimal("10"),
            customer_price=Decimal("20"),
            currency="EGP",
            availability=True,
            store_visible=True,
            is_active=True,
        )
        user = User(telegram_user_id=777777, username="fast_clicker")
        db.add_all([product, user])
        db.commit()

        svc = GiveawayService(db)
        gw = svc.create_giveaway(name="Race GW", product_id=product.id, ticket_count=10, winner_count=1)
        svc.activate_giveaway(gw.id)
        losing_num = next(t for t in svc.get_giveaway_tickets(gw.id) if not t.is_winner).number
        gw_id = gw.id
        user_id = user.id
        db.close()

        def attempt_rapid(idx: int):
            t_db = Session()
            try:
                t_svc = GiveawayService(t_db)
                return t_svc.process_ticket_attempt(gw_id, user_id, losing_num)
            finally:
                t_db.close()

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(attempt_rapid, range(8)))

        accepted = [r for r in results if r.type == AttemptResultType.LOSS]
        blocked = [r for r in results if r.type == AttemptResultType.COOLDOWN_ACTIVE]

        assert len(accepted) == 1
        assert len(blocked) == 7

        # Verify DB state
        v_db = Session()
        participants_count = v_db.scalar(
            select(func.count(GiveawayParticipant.id)).where(GiveawayParticipant.giveaway_id == gw_id)
        )
        assert participants_count == 1
        p = v_db.scalar(select(GiveawayParticipant).where(GiveawayParticipant.giveaway_id == gw_id))
        assert p.last_free_attempt_at is not None
        v_db.close()
    finally:
        cleanup()


# ===========================================================================
# 7. API INTEGRATION (Customer & Admin APIs)
# ===========================================================================

@pytest.fixture
def auth_admin_client(test_db):
    """TestClient authenticated as superadmin."""
    admin_user = AdminUser(
        username="cooldown_admin",
        email="cooldown_admin@example.com",
        password_hash=hash_password("SuperSecret!123"),
        role="superadmin",
        is_active=True,
    )
    test_db.add(admin_user)
    test_db.commit()

    def _override():
        yield test_db

    app.dependency_overrides[get_db] = _override
    client = TestClient(app, base_url="http://localhost:8000")

    client.get("/api/v1/admin/auth/csrf")
    client.post(
        "/api/v1/admin/auth/login",
        json={"username": "cooldown_admin", "password": "SuperSecret!123"},
    )
    csrf = client.cookies.get("subzone_csrf_token", "")
    client._csrf = csrf

    yield client
    app.dependency_overrides.clear()


def test_admin_patch_cooldowns_endpoint(auth_admin_client, env_setup):
    """Admin PATCH /api/v1/admin/giveaways/{id}/cooldowns updates config and audits."""
    db = env_setup["db"]
    product = env_setup["product"]
    settings = env_setup["settings"]

    svc = GiveawayService(db, settings)
    gw = svc.create_giveaway(name="API GW", product_id=product.id, ticket_count=10, winner_count=1)

    headers = {"X-CSRF-Token": getattr(auth_admin_client, "_csrf", "")}
    resp = auth_admin_client.patch(
        f"/api/v1/admin/giveaways/{gw.id}/cooldowns",
        json={"cooldown_seconds": 1800, "bonus_cooldown_seconds": 120},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["cooldown_seconds"] == 1800
    assert data["bonus_cooldown_seconds"] == 120

    # Also verify detail endpoint exposes both
    detail_resp = auth_admin_client.get(f"/api/v1/admin/giveaways/{gw.id}")
    assert detail_resp.status_code == 200
    detail_data = detail_resp.json()
    assert detail_data["cooldown_seconds"] == 1800
    assert detail_data["bonus_cooldown_seconds"] == 120

    # Verify admin audit log entry was created
    admin_log = db.scalar(
        select(AdminAuditLog).where(
            AdminAuditLog.action == "GIVEAWAY_COOLDOWNS_UPDATED",
            AdminAuditLog.resource_id == str(gw.id),
        )
    )
    assert admin_log is not None
    assert admin_log.resource_id == str(gw.id)
    assert admin_log.details["cooldown_seconds"] == 1800
    assert admin_log.details["bonus_cooldown_seconds"] == 120


def test_customer_giveaway_detail_exposes_decoupled_cooldowns(env_setup):
    """Customer market endpoint exposes decoupled cooldowns and server_time."""
    db = env_setup["db"]
    user = env_setup["user"]
    product = env_setup["product"]
    settings = env_setup["settings"]

    svc = GiveawayService(db, settings)
    gw = svc.create_giveaway(
        name="Market GW",
        product_id=product.id,
        ticket_count=10,
        winner_count=1,
        cooldown_seconds=1800,
        bonus_cooldown_seconds=60,
    )
    svc.activate_giveaway(gw.id)

    def _override():
        yield db

    app.dependency_overrides[get_db] = _override
    client = TestClient(app, base_url="http://localhost:8000")

    resp = client.get(
        f"/api/v1/market/giveaways/{gw.id}",
        headers={"X-Telegram-User-Id": str(user.telegram_user_id)},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["cooldown_seconds"] == 1800
    assert data["bonus_cooldown_seconds"] == 60
    assert data["remaining_free_cooldown_seconds"] == 0
    assert data["remaining_bonus_cooldown_seconds"] == 0
    assert "server_time" in data
    assert data["server_time"] is not None

    app.dependency_overrides.clear()


# ===========================================================================
# 8. AUDIT QA: ADDITIONAL CONCURRENCY & DYNAMIC TESTS
# ===========================================================================

def test_23_concurrency_simultaneous_bonus_attempts_cannot_bypass():
    """23. Explicit Bonus Concurrency: simultaneous Bonus Ticket attempts cannot bypass 300s cooldown.
    No ticket is duplicated, exactly 1 ticket is consumed, 1 remains available, timestamps consistent.
    """
    Session, cleanup = create_thread_safe_session_factory()
    try:
        db = Session()
        category = Category(name="Tools", slug="tools")
        provider = Provider(slug="prov", name="Prov", is_active=True)
        user = User(telegram_user_id=888801, username="bonus_clicker")
        referrer = User(telegram_user_id=888802, username="bonus_referrer")
        db.add_all([category, provider, user, referrer])
        db.flush()

        product = Product(
            name="Prod",
            provider_id=provider.id,
            supplier_product_id="p-bonus",
            category_id=category.id,
            supplier_cost=Decimal("10"),
            customer_price=Decimal("20"),
            currency="EGP",
            availability=True,
            store_visible=True,
            is_active=True,
        )
        db.add(product)
        db.commit()

        svc = GiveawayService(db)
        gw = svc.create_giveaway(name="Bonus Race GW", product_id=product.id, ticket_count=10, winner_count=1)
        svc.activate_giveaway(gw.id)

        # 1. Place user on Free Cooldown
        losing_tickets = [t for t in svc.get_giveaway_tickets(gw.id) if not t.is_winner]
        free_res = svc.process_ticket_attempt(gw.id, user.id, losing_tickets[0].number)
        assert free_res.attempt_type == "FREE"

        # 2. Grant user exactly 2 bonus chances
        grant_bonus_ticket(db, user, referrer, gw.id)
        grant_bonus_ticket(db, user, referrer, gw.id)

        gw_id = gw.id
        user_id = user.id
        num_a = losing_tickets[1].number
        num_b = losing_tickets[2].number
        db.close()

        def attempt_bonus(ticket_num: int):
            t_db = Session()
            try:
                t_svc = GiveawayService(t_db)
                return t_svc.process_ticket_attempt(gw_id, user_id, ticket_num)
            finally:
                t_db.close()

        # Run 2 concurrent Bonus attempts
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            fut1 = executor.submit(attempt_bonus, num_a)
            fut2 = executor.submit(attempt_bonus, num_b)
            results = [fut1.result(), fut2.result()]

        accepted = [r for r in results if r.type == AttemptResultType.LOSS and r.attempt_type == "BONUS"]
        blocked = [r for r in results if r.type == AttemptResultType.COOLDOWN_ACTIVE and r.attempt_type == "BONUS"]

        assert len(accepted) == 1, f"Expected exactly 1 accepted bonus attempt, got: {results}"
        assert len(blocked) == 1, f"Expected exactly 1 blocked bonus attempt, got: {results}"
        assert "Bonus ticket cooldown active" in blocked[0].message

        # Verify DB ticket accounting
        v_db = Session()
        v_ref_svc = ReferralService(v_db)
        claimed_count = v_db.scalar(
            select(func.count(ReferralChance.id)).where(
                ReferralChance.user_id == user_id,
                ReferralChance.giveaway_id == gw_id,
                ReferralChance.status == "CLAIMED",
            )
        )
        avail_count = v_ref_svc.get_available_giveaway_chances_count(user_id, gw_id)
        assert claimed_count == 1
        assert avail_count == 1  # Exactly 1 unconsumed chance remains (no duplicate or negative consumption)

        # Verify timestamps
        p = v_db.scalar(
            select(GiveawayParticipant).where(
                GiveawayParticipant.giveaway_id == gw_id,
                GiveawayParticipant.user_id == user_id,
            )
        )
        assert p.last_bonus_attempt_at is not None
        assert p.last_free_attempt_at is not None
        v_db.close()
    finally:
        cleanup()


def test_24_concurrency_simultaneous_bonus_zero_cooldown_atomic_consumption():
    """24. Simultaneous Bonus requests when bonus_cooldown_seconds = 0:
    Both succeed atomically; exactly 2 chances consumed; zero chance balance remaining; no duplicate consumption.
    """
    Session, cleanup = create_thread_safe_session_factory()
    try:
        db = Session()
        category = Category(name="Tools", slug="tools")
        provider = Provider(slug="prov", name="Prov", is_active=True)
        user = User(telegram_user_id=888803, username="zero_cd_clicker")
        referrer = User(telegram_user_id=888804, username="zero_cd_referrer")
        db.add_all([category, provider, user, referrer])
        db.flush()

        product = Product(
            name="Prod",
            provider_id=provider.id,
            supplier_product_id="p-zero-cd",
            category_id=category.id,
            supplier_cost=Decimal("10"),
            customer_price=Decimal("20"),
            currency="EGP",
            availability=True,
            store_visible=True,
            is_active=True,
        )
        db.add(product)
        db.commit()

        svc = GiveawayService(db)
        gw = svc.create_giveaway(
            name="Zero CD Race GW",
            product_id=product.id,
            ticket_count=10,
            winner_count=1,
            bonus_cooldown_seconds=0,
        )
        svc.activate_giveaway(gw.id)

        # Place user on Free Cooldown
        losing_tickets = [t for t in svc.get_giveaway_tickets(gw.id) if not t.is_winner]
        svc.process_ticket_attempt(gw.id, user.id, losing_tickets[0].number)

        # Grant user exactly 2 bonus tickets
        grant_bonus_ticket(db, user, referrer, gw.id)
        grant_bonus_ticket(db, user, referrer, gw.id)

        gw_id = gw.id
        user_id = user.id
        num_a = losing_tickets[1].number
        num_b = losing_tickets[2].number
        db.close()

        def attempt_bonus(ticket_num: int):
            t_db = Session()
            try:
                t_svc = GiveawayService(t_db)
                return t_svc.process_ticket_attempt(gw_id, user_id, ticket_num)
            finally:
                t_db.close()

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            fut1 = executor.submit(attempt_bonus, num_a)
            fut2 = executor.submit(attempt_bonus, num_b)
            results = [fut1.result(), fut2.result()]

        accepted = [r for r in results if r.type == AttemptResultType.LOSS and r.attempt_type == "BONUS"]
        assert len(accepted) == 2, f"Expected both bonus attempts to succeed with 0s cooldown, got: {results}"

        v_db = Session()
        v_ref_svc = ReferralService(v_db)
        claimed_count = v_db.scalar(
            select(func.count(ReferralChance.id)).where(
                ReferralChance.user_id == user_id,
                ReferralChance.giveaway_id == gw_id,
                ReferralChance.status == "CLAIMED",
            )
        )
        avail_count = v_ref_svc.get_available_giveaway_chances_count(user_id, gw_id)
        assert claimed_count == 2
        assert avail_count == 0  # No negative balance, both chances consumed atomically
        v_db.close()
    finally:
        cleanup()


def test_25_concurrency_cross_free_and_bonus_simultaneous_attempts():
    """25. Free + Bonus Cross-Concurrency:
    Request A (Free Turn) and Request B (Bonus Ticket) arrive simultaneously.
    Both succeed; Free updates only Free timestamp; Bonus updates only Bonus timestamp;
    neither overwrites the other; ticket accounting is exact.
    """
    Session, cleanup = create_thread_safe_session_factory()
    try:
        db = Session()
        category = Category(name="Tools", slug="tools")
        provider = Provider(slug="prov", name="Prov", is_active=True)
        user = User(telegram_user_id=888805, username="cross_clicker")
        referrer = User(telegram_user_id=888806, username="cross_referrer")
        db.add_all([category, provider, user, referrer])
        db.flush()

        product = Product(
            name="Prod",
            provider_id=provider.id,
            supplier_product_id="p-cross",
            category_id=category.id,
            supplier_cost=Decimal("10"),
            customer_price=Decimal("20"),
            currency="EGP",
            availability=True,
            store_visible=True,
            is_active=True,
        )
        db.add(product)
        db.commit()

        svc = GiveawayService(db)
        gw = svc.create_giveaway(name="Cross Race GW", product_id=product.id, ticket_count=10, winner_count=1)
        svc.activate_giveaway(gw.id)

        # User has NOT played Free turn yet, and holds 1 Bonus ticket
        grant_bonus_ticket(db, user, referrer, gw.id)

        losing_tickets = [t for t in svc.get_giveaway_tickets(gw.id) if not t.is_winner]
        gw_id = gw.id
        user_id = user.id
        num_a = losing_tickets[0].number
        num_b = losing_tickets[1].number
        db.close()

        def attempt_pick(ticket_num: int):
            t_db = Session()
            try:
                t_svc = GiveawayService(t_db)
                return t_svc.process_ticket_attempt(gw_id, user_id, ticket_num)
            finally:
                t_db.close()

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            fut1 = executor.submit(attempt_pick, num_a)
            fut2 = executor.submit(attempt_pick, num_b)
            results = [fut1.result(), fut2.result()]

        # Both attempts must succeed: one FREE, one BONUS
        free_attempts = [r for r in results if r.attempt_type == "FREE" and r.type == AttemptResultType.LOSS]
        bonus_attempts = [r for r in results if r.attempt_type == "BONUS" and r.type == AttemptResultType.LOSS]

        assert len(free_attempts) == 1, f"Expected 1 free attempt, got: {results}"
        assert len(bonus_attempts) == 1, f"Expected 1 bonus attempt, got: {results}"

        v_db = Session()
        v_ref_svc = ReferralService(v_db)
        avail_count = v_ref_svc.get_available_giveaway_chances_count(user_id, gw_id)
        assert avail_count == 0  # 1 chance was consumed

        p = v_db.scalar(
            select(GiveawayParticipant).where(
                GiveawayParticipant.giveaway_id == gw_id,
                GiveawayParticipant.user_id == user_id,
            )
        )
        assert p.last_free_attempt_at is not None
        assert p.last_bonus_attempt_at is not None
        v_db.close()
    finally:
        cleanup()


def test_26_dynamic_cooldown_bonus_adjustments(env_setup):
    """26. Dynamic Bonus Cooldown Changes:
    Adjusting bonus_cooldown_seconds while user is waiting immediately recalculates remaining time without rewriting timestamps.
    """
    db = env_setup["db"]
    user = env_setup["user"]
    product = env_setup["product"]
    settings = env_setup["settings"]

    svc = GiveawayService(db, settings)
    gw = svc.create_giveaway(name="Dynamic Bonus GW", product_id=product.id, ticket_count=10, winner_count=1)
    svc.activate_giveaway(gw.id)

    # Simulate participant who used a bonus ticket 120s ago
    ref_now = utc_now()
    p = GiveawayParticipant(
        giveaway_id=gw.id,
        user_id=user.id,
        last_free_attempt_at=ref_now - timedelta(seconds=1200),
        last_bonus_attempt_at=ref_now - timedelta(seconds=120),
    )
    db.add(p)
    db.commit()

    # Initial bonus cooldown is 300s -> 180s remaining
    _, rem_bonus = svc.get_remaining_cooldowns(gw.id, user.id, now=ref_now)
    assert rem_bonus == 180

    # Admin reduces bonus cooldown to 60s -> remaining bonus is immediately 0s (eligible!)
    svc.update_giveaway_cooldowns(gw.id, bonus_cooldown_seconds=60)
    _, rem_bonus_reduced = svc.get_remaining_cooldowns(gw.id, user.id, now=ref_now)
    assert rem_bonus_reduced == 0

    # Admin increases bonus cooldown to 600s -> remaining bonus is immediately 480s
    svc.update_giveaway_cooldowns(gw.id, bonus_cooldown_seconds=600)
    _, rem_bonus_increased = svc.get_remaining_cooldowns(gw.id, user.id, now=ref_now)
    assert rem_bonus_increased == 480

    # Timestamp was never rewritten
    db.refresh(p)
    assert _ensure_utc(p.last_bonus_attempt_at) == ref_now - timedelta(seconds=120)

