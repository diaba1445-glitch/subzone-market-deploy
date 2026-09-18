"""tests/test_referrals.py

Comprehensive test suite for the Hybrid Referral System with Instant Giveaway Chances.
Covers:
  - Settings singleton & admin updates
  - Referral registration, self-referral, duplicate referral, and daily caps
  - Order completion qualification, conversion, and anti-fraud wallet deduplication
  - Atomic lucky box claiming and zero-cost reward order generation
  - Customer referral dashboard metrics
  - Admin REST API endpoints (/api/v1/admin/referrals)
"""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.admin_dependencies import get_current_admin
from app.config import Settings
from app.db import get_db
from app.main import app
from app.models import (
    AdminUser,
    Category,
    Giveaway,
    GiveawayParticipant,
    GiveawayTicket,
    Order,
    Payment,
    Product,
    Provider,
    Referral,
    ReferralChance,
    ReferralSettings,
    User,
)
from app.services.giveaway_service import AttemptResultType, GiveawayService
from app.services.orders import OrderService
from app.services.referral_service import ReferralService
from app.state_machine import GiveawayStatus, OrderStatus


@pytest.fixture()
def test_admin(db) -> AdminUser:
    admin = AdminUser(
        username="ref_admin",
        password_hash="mock_hash",
        telegram_user_id=999999999,
        is_active=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


@pytest.fixture()
def auth_client(db, test_admin) -> TestClient:
    def _override_get_db():
        yield db

    def _override_get_admin():
        return test_admin

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_admin] = _override_get_admin
    client = TestClient(app, base_url="http://localhost:8000")
    yield client
    app.dependency_overrides.clear()


@pytest.fixture()
def provider(db) -> Provider:
    prov = Provider(id=1, slug="insightx", name="InsightX Store", is_active=True)
    db.add(prov)
    db.commit()
    return prov


@pytest.fixture()
def sample_product(db, provider) -> Product:
    cat = Category(id=1, slug="digital", name="Digital Goods")
    db.add(cat)
    db.flush()
    prod = Product(
        id=10,
        provider_id=provider.id,
        supplier_product_id="SUP-10",
        category_id=cat.id,
        name="1-Month Subscription",
        description="Test description",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("50.00"),
        currency="EGP",
        is_active=True,
        store_visible=True,
    )
    db.add(prod)
    db.commit()
    return prod


# ---------------------------------------------------------------------------
# Core Domain Tests
# ---------------------------------------------------------------------------


def test_referral_settings_singleton(db):
    svc = ReferralService(db)
    cfg = svc.get_settings()
    assert cfg.id == 1
    assert cfg.is_enabled is True
    assert cfg.tier1_daily_cap == 3
    assert float(cfg.tier1_win_rate_percent) == 15.00
    assert float(cfg.tier2_min_order_amount) == 50.00

    # Update settings
    svc.update_settings(tier1_daily_cap=5, tier1_win_rate_percent=Decimal("25.00"))
    refreshed = svc.get_settings()
    assert refreshed.tier1_daily_cap == 5
    assert float(refreshed.tier1_win_rate_percent) == 25.00


def test_register_referral_success(db):
    user_a = User(telegram_user_id=1001, first_name="Alice")
    db.add(user_a)
    db.commit()

    svc = ReferralService(db)
    ref, status = svc.register_referral(referrer_telegram_id=1001, referee_telegram_id=2002)

    assert status == "SUCCESS"
    assert ref is not None
    assert ref.referrer_id == user_a.id
    assert ref.status == "PENDING"

    # Verify 1 Silver chance granted to User A
    chances = db.scalars(
        select(ReferralChance).where(ReferralChance.user_id == user_a.id)
    ).all()
    assert len(chances) == 1
    assert chances[0].tier == "SILVER"
    assert chances[0].status == "AVAILABLE"


def test_register_referral_self_referral_blocked(db):
    svc = ReferralService(db)
    ref, status = svc.register_referral(referrer_telegram_id=1001, referee_telegram_id=1001)
    assert status == "SELF_REFERRAL"
    assert ref is None


def test_register_referral_already_referred(db):
    user_a = User(telegram_user_id=1001, first_name="Alice")
    user_b = User(telegram_user_id=1002, first_name="Bob")
    user_c = User(telegram_user_id=2002, first_name="Charlie")
    db.add_all([user_a, user_b, user_c])
    db.commit()

    svc = ReferralService(db)
    # Alice refers Charlie
    ref1, status1 = svc.register_referral(referrer_telegram_id=1001, referee_telegram_id=2002)
    assert status1 == "SUCCESS"

    # Bob tries to refer Charlie too
    ref2, status2 = svc.register_referral(referrer_telegram_id=1002, referee_telegram_id=2002)
    assert status2 == "ALREADY_REFERRED"


def test_register_referral_already_customer(db, sample_product):
    user_a = User(telegram_user_id=1001, first_name="Alice")
    user_b = User(telegram_user_id=2002, first_name="Bob")
    db.add_all([user_a, user_b])
    db.commit()

    # Bob already has a completed order
    order = Order(
        internal_order_id="TEST-ORD-1",
        user_id=user_b.id,
        product_id=sample_product.id,
        quantity=1,
        status=OrderStatus.FULFILLED.value,
        customer_price=Decimal("100.00"),
        customer_amount=Decimal("100.00"),
        supplier_cost=Decimal("50.00"),
        payment_fee=Decimal("0.00"),
        risk_reserve=Decimal("0.00"),
        currency="EGP",
    )
    db.add(order)
    db.commit()

    svc = ReferralService(db)
    ref, status = svc.register_referral(referrer_telegram_id=1001, referee_telegram_id=2002)
    assert status == "ALREADY_CUSTOMER"
    assert ref is None


def test_register_referral_daily_cap(db):
    user_a = User(telegram_user_id=1001, first_name="Alice")
    db.add(user_a)
    db.commit()

    svc = ReferralService(db)
    # Cap is 3 by default
    for i in range(1, 4):
        ref, status = svc.register_referral(referrer_telegram_id=1001, referee_telegram_id=3000 + i)
        assert status == "SUCCESS"

    # 4th referral should be SUCCESS_CAPPED
    ref, status = svc.register_referral(referrer_telegram_id=1001, referee_telegram_id=3004)
    assert status == "SUCCESS_CAPPED"

    # User A should only have 3 silver chances
    chances_count = db.scalar(
        select(ReferralChance).where(ReferralChance.user_id == user_a.id)
    )
    all_chances = db.scalars(
        select(ReferralChance).where(ReferralChance.user_id == user_a.id)
    ).all()
    assert len(all_chances) == 3


def test_handle_order_completed_qualification(db, sample_product):
    user_a = User(telegram_user_id=1001, first_name="Alice")
    db.add(user_a)
    db.commit()

    svc = ReferralService(db)
    ref, _ = svc.register_referral(referrer_telegram_id=1001, referee_telegram_id=2002)
    referee = db.get(User, ref.referee_id)

    # Order 1: 30 EGP (below 50 EGP threshold)
    order_low = Order(
        internal_order_id="ORD-LOW-1",
        user_id=referee.id,
        product_id=sample_product.id,
        quantity=1,
        status=OrderStatus.PAYMENT_CONFIRMED.value,
        customer_price=Decimal("30.00"),
        customer_amount=Decimal("30.00"),
        supplier_cost=Decimal("20.00"),
        currency="EGP",
    )
    db.add(order_low)
    db.commit()

    chances = svc.handle_order_completed(order_low)
    assert len(chances) == 0
    db.refresh(ref)
    assert ref.status == "PENDING"

    # Order 2: 120 EGP (meets threshold)
    order_high = Order(
        internal_order_id="ORD-HIGH-1",
        user_id=referee.id,
        product_id=sample_product.id,
        quantity=1,
        status=OrderStatus.PAYMENT_CONFIRMED.value,
        customer_price=Decimal("120.00"),
        customer_amount=Decimal("120.00"),
        supplier_cost=Decimal("60.00"),
        currency="EGP",
    )
    db.add(order_high)
    db.commit()

    chances = svc.handle_order_completed(order_high)
    assert len(chances) == 2  # Referrer + Referee
    db.refresh(ref)
    assert ref.status == "CONVERTED"
    assert ref.qualifying_order_id == order_high.id


def test_anti_fraud_same_phone_detected(db, sample_product):
    user_a = User(telegram_user_id=1001, first_name="Alice")
    db.add(user_a)
    db.commit()

    svc = ReferralService(db)
    ref, _ = svc.register_referral(referrer_telegram_id=1001, referee_telegram_id=2002)
    referee = db.get(User, ref.referee_id)

    # User A previously made an order with wallet 01012345678 (last4: 5678)
    order_a = Order(
        internal_order_id="ORD-A-1",
        user_id=user_a.id,
        product_id=sample_product.id,
        quantity=1,
        status=OrderStatus.FULFILLED.value,
        customer_price=Decimal("100.00"),
        customer_amount=Decimal("100.00"),
        supplier_cost=Decimal("50.00"),
        currency="EGP",
    )
    db.add(order_a)
    db.flush()
    payment_a = Payment(
        order_id=order_a.id,
        idempotency_key="ORD-A-1",
        amount=Decimal("100.00"),
        currency="EGP",
        wallet_method="vodafone",
        wallet_number_last4="5678",
        status="COMPLETED",
    )
    db.add(payment_a)

    # Referee Bob attempts to qualify using the SAME wallet number last4 (5678)
    order_b = Order(
        internal_order_id="ORD-B-1",
        user_id=referee.id,
        product_id=sample_product.id,
        quantity=1,
        status=OrderStatus.PAYMENT_CONFIRMED.value,
        customer_price=Decimal("100.00"),
        customer_amount=Decimal("100.00"),
        supplier_cost=Decimal("50.00"),
        currency="EGP",
    )
    db.add(order_b)
    db.flush()
    payment_b = Payment(
        order_id=order_b.id,
        idempotency_key="ORD-B-1",
        amount=Decimal("100.00"),
        currency="EGP",
        wallet_method="vodafone",
        wallet_number_last4="5678",
        status="COMPLETED",
    )
    db.add(payment_b)
    db.commit()

    chances = svc.handle_order_completed(order_b)
    assert len(chances) == 0
    db.refresh(ref)
    assert ref.status == "REJECTED"


from app.config import Settings

def test_claim_chance_and_reward_order(db, sample_product):
    user_a = User(telegram_user_id=1001, first_name="Alice")
    db.add(user_a)
    db.commit()

    settings = Settings()
    svc = ReferralService(db, settings=settings)
    ref, _ = svc.register_referral(referrer_telegram_id=1001, referee_telegram_id=2002)

    # Configure Tier 2 to award sample_product with 100% win rate
    svc.update_settings(
        tier2_product_id=sample_product.id,
        tier2_win_rate_percent=Decimal("100.00"),
    )

    gold_chance = ReferralChance(
        user_id=user_a.id,
        referral_id=ref.id,
        tier="GOLD",
        status="AVAILABLE",
    )
    db.add(gold_chance)
    db.commit()

    # Claim lucky box #2
    result = svc.claim_chance(user_id=user_a.id, chance_id=gold_chance.id, chosen_box=2)
    assert result["result"] == "WIN"
    assert result["claimed_box"] == 2
    assert result["reward_order_id"] is not None

    # Verify zero-cost reward order was created
    reward_order = db.get(Order, result["reward_order_id"])
    assert reward_order is not None
    assert reward_order.customer_price == Decimal("0.00")
    assert reward_order.product_id == sample_product.id

    # Trying to claim again should fail
    with pytest.raises(ValueError, match="not available"):
        svc.claim_chance(user_id=user_a.id, chance_id=gold_chance.id, chosen_box=1)


def test_user_dashboard(db):
    user_a = User(telegram_user_id=1001, first_name="Alice")
    db.add(user_a)
    db.commit()

    svc = ReferralService(db)
    # 2 friends join
    svc.register_referral(referrer_telegram_id=1001, referee_telegram_id=2001)
    svc.register_referral(referrer_telegram_id=1001, referee_telegram_id=2002)

    dash = svc.get_user_dashboard(1001)
    assert dash["friends_joined"] == 2
    assert dash["friends_purchased"] == 0
    assert dash["available_silver"] == 2
    assert dash["available_gold"] == 0


# ---------------------------------------------------------------------------
# Admin API Tests
# ---------------------------------------------------------------------------


def test_admin_get_and_update_settings(auth_client, db, sample_product):
    # GET settings
    resp = auth_client.get("/api/v1/admin/referrals/settings")
    assert resp.status_code == 200
    data = resp.json()
    assert data["is_enabled"] is True

    # PUT settings
    update_payload = {
        "tier1_daily_cap": 8,
        "tier2_min_order_amount": 75.0,
        "tier2_product_id": sample_product.id,
        "tier1_win_rate_percent": 30.0,
    }
    put_resp = auth_client.put("/api/v1/admin/referrals/settings", json=update_payload)
    assert put_resp.status_code == 200
    updated = put_resp.json()
    assert updated["tier1_daily_cap"] == 8
    assert updated["tier2_min_order_amount"] == 75.0
    assert updated["tier2_product_id"] == sample_product.id
    assert updated["tier2_product_name"] == sample_product.name


def test_admin_stats_and_list(auth_client, db):
    user_a = User(telegram_user_id=1001, first_name="Alice")
    db.add(user_a)
    db.commit()

    svc = ReferralService(db)
    svc.register_referral(referrer_telegram_id=1001, referee_telegram_id=2001)

    # Stats
    stats_resp = auth_client.get("/api/v1/admin/referrals/stats")
    assert stats_resp.status_code == 200
    stats = stats_resp.json()
    assert stats["total_referrals"] >= 1
    assert stats["total_chances_issued"] >= 1

    # List
    list_resp = auth_client.get("/api/v1/admin/referrals/list?page=1&page_size=10")
    assert list_resp.status_code == 200
    res = list_resp.json()
    assert res["total"] >= 1
    assert len(res["items"]) >= 1
    assert res["items"][0]["referrer_name"] == "Alice"


# ---------------------------------------------------------------------------
# Telegram UI & Interaction Tests
# ---------------------------------------------------------------------------


class MockTelegramClient:
    def __init__(self) -> None:
        self.sent_messages: list[dict] = []
        self.edited_messages: list[dict] = []
        self.answered_callbacks: list[dict] = []

    def get_me(self) -> dict:
        return {"id": 123456, "username": "MockSubZoneBot"}

    def send_message(self, telegram_user_id: int, text: str, reply_markup: dict | None = None) -> dict:
        msg = {
            "message_id": len(self.sent_messages) + 1,
            "chat_id": telegram_user_id,
            "text": text,
            "reply_markup": reply_markup,
        }
        self.sent_messages.append(msg)
        return msg

    def edit_message_text(self, chat_id: int, message_id: int, text: str, reply_markup: dict | None = None) -> dict:
        msg = {
            "message_id": message_id,
            "chat_id": chat_id,
            "text": text,
            "reply_markup": reply_markup,
        }
        self.edited_messages.append(msg)
        return msg

    def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> dict:
        ans = {"callback_query_id": callback_query_id, "text": text}
        self.answered_callbacks.append(ans)
        return ans


def test_telegram_referral_deep_link_and_hub(db):
    from app.telegram import TelegramBot

    settings = Settings()
    mock_client = MockTelegramClient()
    service = TelegramBot(settings, client=mock_client)
    service.db_factory = lambda: db

    # User A exists
    user_a = User(telegram_user_id=1001, first_name="Alice")
    db.add(user_a)
    db.commit()

    # User B joins with /start ref_1001
    user_b_payload = {"id": 2002, "username": "bob_user", "first_name": "Bob"}
    service._handle_command(db, chat_id=2002, user=user_b_payload, text="/start ref_1001")

    # Verify welcome message to referee and notification to Alice
    referee_msgs = [m for m in mock_client.sent_messages if m["chat_id"] == 2002]
    referrer_msgs = [m for m in mock_client.sent_messages if m["chat_id"] == 1001]
    assert len(referee_msgs) >= 1
    assert "Welcome to SubZone Market" in referee_msgs[0]["text"]
    assert len(referrer_msgs) >= 1
    assert "New Referral" in referrer_msgs[0]["text"]

    # User A opens /referral
    mock_client.sent_messages.clear()
    user_a_payload = {"id": 1001, "username": "alice_user", "first_name": "Alice"}
    service._handle_command(db, chat_id=1001, user=user_a_payload, text="/referral")

    hub_msg = mock_client.sent_messages[-1]
    assert "Invite Friends & Win Prizes" in hub_msg["text"]
    assert "ref_1001" in hub_msg["text"]
    assert "Silver Boxes" in hub_msg["text"]

    # User A opens lucky box picker
    mock_client.sent_messages.clear()
    service._handle_callback(
        {
            "id": "cb1",
            "from": user_a_payload,
            "message": {"chat": {"id": 1001}, "message_id": 99},
            "data": "ref_open:SILVER",
        }
    )
    picker_msg = mock_client.edited_messages[-1]
    assert "Silver Lucky Box" in picker_msg["text"]
    assert "Box 1" in str(picker_msg["reply_markup"])

    # User A picks Box 2
    chance = db.scalar(select(ReferralChance).where(ReferralChance.user_id == user_a.id))
    assert chance is not None

    mock_client.edited_messages.clear()
    service._handle_callback(
        {
            "id": "cb2",
            "from": user_a_payload,
            "message": {"chat": {"id": 1001}, "message_id": 99},
            "data": f"ref_pick:{chance.id}:2",
        }
    )
    result_msg = mock_client.edited_messages[-1]
    assert "Revealed" in result_msg["text"]

    db.refresh(chance)
    assert chance.status == "CLAIMED"
    assert chance.claimed_box == 2


def test_referral_giveaway_dual_reward(db, sample_product):
    """When tier1_reward_mode is GIVEAWAY and tier1_reward_friend is True,
    both referrer and referee receive 1 free ticket chance in the linked giveaway."""
    gw_svc = GiveawayService(db, Settings())
    gw = gw_svc.create_giveaway(
        name="Community Mega Giveaway",
        product_id=sample_product.id,
        ticket_count=20,
        winner_count=2,
        description="Referral test giveaway",
    )
    gw_svc.activate_giveaway(gw.id)

    ref_svc = ReferralService(db)
    ref_svc.update_settings(
        tier1_reward_mode="GIVEAWAY",
        tier1_giveaway_id=gw.id,
        tier1_reward_friend=True,
    )

    user_a = User(telegram_user_id=8801, first_name="Sharer")
    user_b = User(telegram_user_id=8802, first_name="Joiner")
    db.add_all([user_a, user_b])
    db.commit()

    ref, status = ref_svc.register_referral(
        referrer_telegram_id=user_a.telegram_user_id,
        referee_telegram_id=user_b.telegram_user_id,
    )
    assert status == "SUCCESS"
    assert ref is not None

    # Both users should have 1 available giveaway chance
    count_a = ref_svc.get_available_giveaway_chances_count(user_a.id, gw.id)
    count_b = ref_svc.get_available_giveaway_chances_count(user_b.id, gw.id)
    assert count_a == 1
    assert count_b == 1

    # Check dashboard representation
    dash_a = ref_svc.get_user_dashboard(user_a.telegram_user_id)
    assert len(dash_a["available_giveaways"]) == 1
    assert dash_a["available_giveaways"][0]["giveaway_id"] == gw.id
    assert dash_a["available_giveaways"][0]["available_chances"] == 1


def test_referral_giveaway_bypass_cooldown(db, sample_product):
    """A user holding an earned referral giveaway chance can immediately pick a ticket,
    bypassing the public cooldown."""
    gw_svc = GiveawayService(db, Settings())
    gw = gw_svc.create_giveaway(
        name="Fast Ticket Giveaway",
        product_id=sample_product.id,
        ticket_count=10,
        winner_count=1,
    )
    gw_svc.activate_giveaway(gw.id)

    user = User(telegram_user_id=8803, first_name="Eager")
    friend = User(telegram_user_id=8804, first_name="Friend")
    db.add_all([user, friend])
    db.commit()

    ref = Referral(
        referrer_id=user.id,
        referee_id=friend.id,
        status="PENDING",
    )
    db.add(ref)
    db.commit()

    # Place user on cooldown by creating participant with last_attempted_at = now
    part = GiveawayParticipant(
        giveaway_id=gw.id,
        user_id=user.id,
        last_attempted_at=datetime.now(UTC),
    )
    db.add(part)

    # Grant 1 referral chance for this giveaway
    chance = ReferralChance(
        referral_id=ref.id,
        user_id=user.id,
        tier="GIVEAWAY",
        giveaway_id=gw.id,
        status="AVAILABLE",
    )
    db.add(chance)
    db.commit()

    # Attempt ticket 1 - without chance this would fail with COOLDOWN_ACTIVE.
    # With chance, it should succeed!
    res = gw_svc.process_ticket_attempt(giveaway_id=gw.id, user_id=user.id, ticket_number=1)
    assert res.type in [AttemptResultType.WIN, AttemptResultType.LOSS]

    # Verify chance was consumed
    db.refresh(chance)
    assert chance.status == "CLAIMED"


def test_admin_referral_giveaway_settings_endpoint(auth_client, db, sample_product):
    """Admin endpoint PUT /api/v1/admin/referrals/settings saves and returns giveaway config."""
    gw_svc = GiveawayService(db, Settings())
    gw = gw_svc.create_giveaway(
        name="Dashboard Linked Giveaway",
        product_id=sample_product.id,
        ticket_count=15,
        winner_count=1,
    )

    resp = auth_client.put(
        "/api/v1/admin/referrals/settings",
        json={
            "tier1_reward_mode": "GIVEAWAY",
            "tier1_giveaway_id": gw.id,
            "tier1_reward_friend": True,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["tier1_reward_mode"] == "GIVEAWAY"
    assert data["tier1_giveaway_id"] == gw.id
    assert data["tier1_giveaway_name"] == "Dashboard Linked Giveaway"
    assert data["tier1_reward_friend"] is True

    # Check GET reflects it
    get_resp = auth_client.get("/api/v1/admin/referrals/settings")
    assert get_resp.status_code == 200
    assert get_resp.json()["tier1_giveaway_id"] == gw.id
    assert get_resp.json()["tier1_reward_friend"] is True


def test_referral_global_giveaway_dual_reward(db):
    """When tier1_reward_mode is GIVEAWAY and tier1_giveaway_id is None,
    both referrer and referee receive a Global Giveaway chance (giveaway_id=None)."""
    ref_svc = ReferralService(db)
    ref_svc.update_settings(
        tier1_reward_mode="GIVEAWAY",
        tier1_giveaway_id=None,
        tier1_reward_friend=True,
    )

    user_a = User(telegram_user_id=9901, first_name="GlobalSharer")
    user_b = User(telegram_user_id=9902, first_name="GlobalJoiner")
    db.add_all([user_a, user_b])
    db.commit()

    ref, status = ref_svc.register_referral(
        referrer_telegram_id=user_a.telegram_user_id,
        referee_telegram_id=user_b.telegram_user_id,
    )
    assert status == "SUCCESS"
    assert ref is not None

    # Both users should have 1 available global giveaway chance
    count_a = ref_svc.get_available_giveaway_chances_count(user_a.id)
    count_b = ref_svc.get_available_giveaway_chances_count(user_b.id)
    assert count_a == 1
    assert count_b == 1

    # Check dashboard reports global giveaway
    dash_a = ref_svc.get_user_dashboard(user_a.telegram_user_id)
    assert len(dash_a["available_giveaways"]) == 1
    assert dash_a["available_giveaways"][0]["giveaway_id"] is None
    assert dash_a["available_giveaways"][0]["giveaway_name"] == "🌐 Global (Any Active Giveaway)"
    assert dash_a["available_giveaways"][0]["available_chances"] == 1


def test_referral_global_giveaway_consumes_on_any_active_giveaway(db, sample_product):
    """A global giveaway chance can be used on any active campaign to bypass cooldown."""
    gw_svc = GiveawayService(db, Settings())
    gw1 = gw_svc.create_giveaway(name="Campaign Alpha", product_id=sample_product.id, ticket_count=10, winner_count=1)
    gw2 = gw_svc.create_giveaway(name="Campaign Beta", product_id=sample_product.id, ticket_count=10, winner_count=1)
    gw_svc.activate_giveaway(gw1.id)
    gw_svc.activate_giveaway(gw2.id)

    user = User(telegram_user_id=9903, first_name="MultiCampaignUser")
    friend = User(telegram_user_id=9904, first_name="Friend")
    db.add_all([user, friend])
    db.commit()

    ref = Referral(referrer_id=user.id, referee_id=friend.id, status="PENDING")
    db.add(ref)
    db.commit()

    # User has a global giveaway chance (giveaway_id is None)
    chance = ReferralChance(
        referral_id=ref.id,
        user_id=user.id,
        tier="GIVEAWAY",
        giveaway_id=None,
        status="AVAILABLE",
    )
    # User is on cooldown for Campaign Beta
    part = GiveawayParticipant(
        giveaway_id=gw2.id,
        user_id=user.id,
        last_attempted_at=datetime.now(UTC),
    )
    db.add_all([chance, part])
    db.commit()

    # Check count for Campaign Beta correctly reports 1 chance (via global fallback)
    ref_svc = ReferralService(db)
    assert ref_svc.get_available_giveaway_chances_count(user.id, gw2.id) == 1

    # Attempt ticket 1 on Campaign Beta -> should succeed bypassing cooldown and consume the global chance!
    res = gw_svc.process_ticket_attempt(giveaway_id=gw2.id, user_id=user.id, ticket_number=1)
    assert res.type in [AttemptResultType.WIN, AttemptResultType.LOSS]

    db.refresh(chance)
    assert chance.status == "CLAIMED"
    assert ref_svc.get_available_giveaway_chances_count(user.id, gw2.id) == 0


def test_admin_referral_global_giveaway_settings_endpoint(auth_client, db):
    """Setting tier1_giveaway_id to None in GIVEAWAY mode configures Global mode."""
    resp = auth_client.put(
        "/api/v1/admin/referrals/settings",
        json={
            "tier1_reward_mode": "GIVEAWAY",
            "tier1_giveaway_id": None,
            "tier1_reward_friend": True,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["tier1_reward_mode"] == "GIVEAWAY"
    assert data["tier1_giveaway_id"] is None
    assert data["tier1_giveaway_name"] == "Global (Any Active Giveaway)"
    assert data["tier1_reward_friend"] is True


def test_get_bot_username_resolution(settings):
    from app.telegram import get_bot_username

    # 1. Configured telegram_bot_username takes precedence and strips '@'
    settings.telegram_bot_username = "@MySpecialBot"
    assert get_bot_username(settings) == "MySpecialBot"

    # 2. Purely numeric bot username is rejected
    settings.telegram_bot_username = "8824940430"
    client = MockTelegramClient()
    assert get_bot_username(settings, client=client) == "MockSubZoneBot"

    # 3. When no token or client is configured, safe fallback is SubZonemarket_bot (never numeric)
    settings.telegram_bot_username = ""
    settings.telegram_bot_token = ""
    import app.telegram as tg_mod
    tg_mod._cached_bot_username = None
    assert get_bot_username(settings, client=None) == "SubZonemarket_bot"
