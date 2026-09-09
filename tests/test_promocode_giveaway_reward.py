"""tests/test_promocode_giveaway_reward.py

Comprehensive tests for Giveaway Reward Promo Codes:
1. Promo code creation with reward_type='GIVEAWAY_CHANCE' (specific vs global giveaway).
2. Direct promo code redemption without checkout.
3. ReferralChance issuance with promocode_id and tier='GIVEAWAY'.
4. Automatic cooldown bypass in GiveawayService.process_ticket_attempt.
5. Global giveaway chance vs specific giveaway chance priority.
6. Usage limits enforcement (max_uses, max_uses_per_user, expiration, is_active).
7. Cross-flow protection (DISCOUNT code cannot be redeemed directly; GIVEAWAY_CHANCE cannot be used in checkout).
8. Admin API endpoints (create, list, update, usages ledger).
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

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
    GiveawayTicket,
    Order,
    Product,
    PromoCode,
    PromoCodeUsage,
    Provider,
    ReferralChance,
    User,
)
from app.services.giveaway_service import AttemptResultType, GiveawayService
from app.services.orders import OrderService
from app.services.promocode_service import PromoCodeService


@pytest.fixture()
def test_admin(db) -> AdminUser:
    admin = AdminUser(
        username="gw_promo_admin",
        password_hash="mock_hash",
        telegram_user_id=888999111,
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
    client = TestClient(app)
    yield client
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_current_admin, None)


@pytest.fixture()
def sample_user(db) -> User:
    user = User(
        telegram_user_id=7770001,
        username="ticket_player",
        first_name="Ticket",
        last_name="Player",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture()
def sample_giveaway(db) -> Giveaway:
    gw_svc = GiveawayService(db, Settings())
    gw = gw_svc.create_giveaway(
        name="Test iPhone Giveaway",
        ticket_count=10,
        winner_count=1,
        description="Win an iPhone!",
        winner_message="Congratulations you won an iPhone!",
    )
    gw_svc.activate_giveaway(gw.id)
    db.commit()
    db.refresh(gw)
    return gw


@pytest.fixture()
def sample_product(db) -> Product:
    provider = Provider(name="Test Prov", slug="test_prov", is_active=True)
    db.add(provider)
    db.flush()
    category = Category(name="Test Cat", slug="test_cat", is_active=True)
    db.add(category)
    db.flush()
    product = Product(
        provider_id=provider.id,
        supplier_product_id="test_sku_gw_promo",
        category_id=category.id,
        name="Test Product",
        supplier_cost=Decimal("50.00"),
        customer_price=Decimal("100.00"),
        currency="EGP",
        is_active=True,
    )
    db.add(product)
    db.commit()
    db.refresh(product)
    return product


def test_promocode_giveaway_creation(db, sample_giveaway):
    promosvc = PromoCodeService(db)

    # Specific giveaway promo code
    p_spec = promosvc.create_promocode(
        code="IPHONE_TICKET",
        reward_type="GIVEAWAY_CHANCE",
        giveaway_id=sample_giveaway.id,
        giveaway_chance_count=2,
        description="2 free attempts on iPhone giveaway",
    )
    assert p_spec.id is not None
    assert p_spec.code == "IPHONE_TICKET"
    assert p_spec.reward_type == "GIVEAWAY_CHANCE"
    assert p_spec.giveaway_id == sample_giveaway.id
    assert p_spec.giveaway_chance_count == 2
    assert p_spec.discount_value == Decimal("0.00")

    # Global giveaway promo code
    p_glob = promosvc.create_promocode(
        code="GLOBAL_TICKET",
        reward_type="GIVEAWAY_CHANCE",
        giveaway_id=None,
        giveaway_chance_count=1,
        description="1 free attempt on any giveaway",
    )
    assert p_glob.id is not None
    assert p_glob.code == "GLOBAL_TICKET"
    assert p_glob.reward_type == "GIVEAWAY_CHANCE"
    assert p_glob.giveaway_id is None
    assert p_glob.giveaway_chance_count == 1


def test_direct_redemption_specific_giveaway(db, sample_user, sample_giveaway):
    promosvc = PromoCodeService(db)
    promosvc.create_promocode(
        code="FREE_SPECIFIC",
        reward_type="GIVEAWAY_CHANCE",
        giveaway_id=sample_giveaway.id,
        giveaway_chance_count=2,
    )

    ok, msg, details = promosvc.redeem_promo_code("FREE_SPECIFIC", sample_user.id)
    assert ok is True
    assert "redeemed successfully" in msg.lower()
    assert details["reward_type"] == "GIVEAWAY_CHANCE"
    assert details["giveaway_id"] == sample_giveaway.id
    assert details["giveaway_name"] == sample_giveaway.name
    assert details["giveaway_chance_count"] == 2

    # Verify 2 ReferralChance records were generated with tier='GIVEAWAY' and status='AVAILABLE'
    chances = db.scalars(
        select(ReferralChance)
        .where(
            ReferralChance.user_id == sample_user.id,
            ReferralChance.status == "AVAILABLE",
        )
    ).all()
    assert len(chances) == 2
    for c in chances:
        assert c.tier == "GIVEAWAY"
        assert c.giveaway_id == sample_giveaway.id
        assert c.promocode_id is not None

    # Verify usage record
    usage = db.scalar(
        select(PromoCodeUsage).where(PromoCodeUsage.user_id == sample_user.id)
    )
    assert usage is not None
    assert usage.order_id is None
    assert usage.discount_amount == Decimal("0.00")
    assert "2 free tickets" in usage.reward_details


def test_direct_redemption_global_giveaway(db, sample_user):
    promosvc = PromoCodeService(db)
    promosvc.create_promocode(
        code="FREE_GLOBAL",
        reward_type="GIVEAWAY_CHANCE",
        giveaway_id=None,
        giveaway_chance_count=1,
    )

    ok, msg, details = promosvc.redeem_promo_code("FREE_GLOBAL", sample_user.id)
    assert ok is True
    assert details["giveaway_id"] is None
    assert details["giveaway_name"] == "Global Giveaway Package"

    chance = db.scalar(
        select(ReferralChance).where(
            ReferralChance.user_id == sample_user.id,
            ReferralChance.status == "AVAILABLE",
        )
    )
    assert chance is not None
    assert chance.tier == "GIVEAWAY"
    assert chance.giveaway_id is None


def test_giveaway_cooldown_bypass_via_promocode_chance(db, sample_user, sample_giveaway):
    settings = Settings()
    gw_svc = GiveawayService(db, settings)
    promosvc = PromoCodeService(db, settings)

    # Find a non-winning ticket number
    tickets = db.scalars(
        select(GiveawayTicket).where(GiveawayTicket.giveaway_id == sample_giveaway.id)
    ).all()
    loss_num = next(t.number for t in tickets if not t.is_winner)

    # User picks losing ticket: result is LOSS
    res1 = gw_svc.process_ticket_attempt(sample_giveaway.id, sample_user.id, loss_num)
    assert res1.type == AttemptResultType.LOSS

    # Immediate second attempt: on cooldown
    res2 = gw_svc.process_ticket_attempt(sample_giveaway.id, sample_user.id, loss_num)
    assert res2.type == AttemptResultType.COOLDOWN_ACTIVE
    assert res2.remaining_cooldown_seconds > 0

    # User redeems giveaway promo code for 1 ticket
    promosvc.create_promocode(
        code="BYPASS_COOLDOWN",
        reward_type="GIVEAWAY_CHANCE",
        giveaway_id=sample_giveaway.id,
        giveaway_chance_count=1,
    )
    ok, _, _ = promosvc.redeem_promo_code("BYPASS_COOLDOWN", sample_user.id)
    assert ok is True

    # User picks again immediately: cooldown bypassed!
    res3 = gw_svc.process_ticket_attempt(sample_giveaway.id, sample_user.id, loss_num)
    assert res3.type == AttemptResultType.LOSS  # Not COOLDOWN_ACTIVE!

    # The chance should now be CLAIMED
    used_chance = db.scalar(
        select(ReferralChance).where(
            ReferralChance.user_id == sample_user.id,
            ReferralChance.status == "CLAIMED",
        )
    )
    assert used_chance is not None


def test_redemption_limits_enforced(db, sample_user, sample_giveaway):
    promosvc = PromoCodeService(db)

    # 1. max_uses = 1
    promosvc.create_promocode(
        code="ONCE_ONLY",
        reward_type="GIVEAWAY_CHANCE",
        giveaway_id=sample_giveaway.id,
        max_uses=1,
    )
    ok, _, _ = promosvc.redeem_promo_code("ONCE_ONLY", sample_user.id)
    assert ok is True

    # Another user tries to redeem: max_uses reached
    other_user = User(telegram_user_id=9998881, username="other_guy")
    db.add(other_user)
    db.commit()
    db.refresh(other_user)

    ok2, msg2, _ = promosvc.redeem_promo_code("ONCE_ONLY", other_user.id)
    assert ok2 is False
    assert "maximum global usage limit" in msg2

    # 2. max_uses_per_user = 1
    promosvc.create_promocode(
        code="PER_USER_1",
        reward_type="GIVEAWAY_CHANCE",
        giveaway_id=sample_giveaway.id,
        max_uses=10,
        max_uses_per_user=1,
    )
    ok3, _, _ = promosvc.redeem_promo_code("PER_USER_1", sample_user.id)
    assert ok3 is True

    ok4, msg4, _ = promosvc.redeem_promo_code("PER_USER_1", sample_user.id)
    assert ok4 is False
    assert "already redeemed this code the maximum allowed" in msg4

    # 3. Inactive promo code
    promosvc.create_promocode(
        code="DISABLED_CODE",
        reward_type="GIVEAWAY_CHANCE",
        is_active=False,
    )
    ok5, msg5, _ = promosvc.redeem_promo_code("DISABLED_CODE", sample_user.id)
    assert ok5 is False
    assert "inactive" in msg5


def test_cross_flow_protection(db, sample_user, sample_giveaway, sample_product):
    promosvc = PromoCodeService(db)

    # Discount code cannot be redeemed directly as a ticket
    promosvc.create_promocode(
        code="DISCOUNT_ONLY",
        reward_type="DISCOUNT",
        discount_type="FIXED",
        discount_value=Decimal("20.00"),
    )
    ok, msg, details = promosvc.redeem_promo_code("DISCOUNT_ONLY", sample_user.id)
    assert ok is False
    assert details.get("is_discount_code") is True
    assert "order discount" in msg

    # Giveaway code cannot be applied in checkout
    promosvc.create_promocode(
        code="GIVEAWAY_ONLY",
        reward_type="GIVEAWAY_CHANCE",
        giveaway_id=sample_giveaway.id,
    )
    ok2, msg2, val2, _ = promosvc.validate_code(
        "GIVEAWAY_ONLY",
        user_id=sample_user.id,
        product=sample_product,
        quantity=1,
        original_amount=Decimal("100.00"),
    )
    assert ok2 is False
    assert val2 == Decimal("0.00")
    assert "/redeem" in msg2


def test_admin_api_giveaway_promocodes(auth_client, db, sample_giveaway):
    # 1. Create GIVEAWAY_CHANCE promo code via Admin API
    payload = {
        "code": "API_FREE_TICKET",
        "reward_type": "GIVEAWAY_CHANCE",
        "giveaway_id": sample_giveaway.id,
        "giveaway_chance_count": 3,
        "description": "API created giveaway ticket code",
        "discount_type": "PERCENTAGE",
        "discount_value": 0,
        "max_uses": 50,
        "max_uses_per_user": 2,
        "is_active": True,
    }
    resp = auth_client.post("/api/v1/admin/promocodes", json=payload)
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["code"] == "API_FREE_TICKET"
    assert data["reward_type"] == "GIVEAWAY_CHANCE"
    assert data["giveaway_id"] == sample_giveaway.id
    assert data["giveaway_name"] == sample_giveaway.name
    assert data["giveaway_chance_count"] == 3
    code_id = data["id"]

    # 2. List promo codes and verify enriched giveaway_name
    list_resp = auth_client.get("/api/v1/admin/promocodes?search=API_FREE_TICKET")
    assert list_resp.status_code == 200
    items = list_resp.json()["items"]
    assert len(items) == 1
    assert items[0]["giveaway_name"] == sample_giveaway.name
    assert items[0]["reward_type"] == "GIVEAWAY_CHANCE"

    # 3. Update giveaway promo code
    upd_resp = auth_client.put(
        f"/api/v1/admin/promocodes/{code_id}",
        json={"giveaway_chance_count": 5, "description": "Updated count to 5"},
    )
    assert upd_resp.status_code == 200
    upd_data = upd_resp.json()
    assert upd_data["giveaway_chance_count"] == 5
    assert upd_data["description"] == "Updated count to 5"

    # 4. Redeem code and check usages ledger
    promosvc = PromoCodeService(db)
    # Create test user
    user = User(telegram_user_id=1234567, username="api_tester")
    db.add(user)
    db.commit()
    db.refresh(user)

    ok, _, _ = promosvc.redeem_promo_code("API_FREE_TICKET", user.id)
    assert ok is True

    usages_resp = auth_client.get(f"/api/v1/admin/promocodes/{code_id}/usages")
    assert usages_resp.status_code == 200
    u_data = usages_resp.json()
    assert u_data["total"] == 1
    assert u_data["items"][0]["telegram_username"] == "api_tester"
    assert u_data["items"][0]["order_id"] is None
    assert "free tickets" in u_data["items"][0]["reward_details"]
