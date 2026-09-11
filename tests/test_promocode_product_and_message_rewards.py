"""tests/test_promocode_product_and_message_rewards.py

Comprehensive tests for Product & Custom Message Reward Promo Codes:
1. Creation and validation of PRODUCT and MESSAGE promo codes (including missing field validations).
2. Cart cross-flow protection (PRODUCT and MESSAGE codes cannot be applied at checkout cart).
3. Direct redemption of PRODUCT promo code:
   - Order creation (SUBZ-PROMO-...) with zero cost and completed zero-cost Payment.
   - PromoCodeUsage recorded and linked to order_id.
   - Inclusion of admin custom message alongside product grant.
4. Direct redemption of MESSAGE promo code:
   - Delivers admin custom message cleanly.
   - Records PromoCodeUsage without creating an order.
5. Custom message attached as an option to GIVEAWAY_CHANCE codes.
6. Usage limits enforcement (max_uses, max_uses_per_user, expiration, is_active).
7. Admin REST API endpoints (create, list with product name resolution, update, usages).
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
    Order,
    Payment,
    Product,
    PromoCode,
    PromoCodeUsage,
    Provider,
    User,
)
from app.services.giveaway_service import GiveawayService
from app.services.orders import OrderService
from app.services.promocode_service import PromoCodeService


@pytest.fixture()
def test_admin(db) -> AdminUser:
    admin = AdminUser(
        username="prod_msg_promo_admin",
        password_hash="mock_hash",
        telegram_user_id=999888777,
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
        telegram_user_id=8880001,
        username="reward_collector",
        first_name="Reward",
        last_name="Collector",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture()
def sample_product(db) -> Product:
    provider = Provider(name="Mock Reward Prov", slug="mock_reward_prov", is_active=True)
    db.add(provider)
    db.flush()

    category = Category(name="Gift Subscriptions", slug="gift_subs", is_active=True)
    db.add(category)
    db.flush()

    product = Product(
        provider_id=provider.id,
        supplier_product_id="test_sku_tg_prem",
        category_id=category.id,
        name="Telegram Premium 1 Month",
        custom_name="Telegram Premium 1 Month",
        supplier_cost=Decimal("120.00"),
        customer_price=Decimal("150.00"),
        currency="EGP",
        availability=True,
        is_active=True,
    )
    db.add(product)
    db.commit()
    db.refresh(product)
    return product


# ==============================================================================
# 1. Creation & Validation Tests
# ==============================================================================

def test_promocode_product_and_message_creation_validation(db, sample_product):
    svc = PromoCodeService(db)

    # Valid PRODUCT promo code with optional message
    code_prod = svc.create_promocode(
        code="FREEPREMIUM",
        reward_type="PRODUCT",
        reward_product_id=sample_product.id,
        reward_message="Enjoy your complimentary Telegram Premium 1 Month subscription!",
        max_uses=10,
        max_uses_per_user=1,
    )
    assert code_prod.id is not None
    assert code_prod.reward_type == "PRODUCT"
    assert code_prod.reward_product_id == sample_product.id
    assert "complimentary" in (code_prod.reward_message or "")

    # Invalid PRODUCT promo code (missing reward_product_id)
    with pytest.raises(ValueError, match="reward_product_id is required"):
        svc.create_promocode(
            code="FAILPROD",
            reward_type="PRODUCT",
            reward_product_id=None,
        )

    # Valid MESSAGE promo code
    code_msg = svc.create_promocode(
        code="WELCOME2026",
        reward_type="MESSAGE",
        reward_message="Welcome to Subzone! Check our VIP announcement channel for weekly drops.",
    )
    assert code_msg.id is not None
    assert code_msg.reward_type == "MESSAGE"
    assert code_msg.reward_product_id is None
    assert "Welcome to Subzone" in (code_msg.reward_message or "")

    # Invalid MESSAGE promo code (empty message)
    with pytest.raises(ValueError, match="reward_message is required"):
        svc.create_promocode(
            code="FAILMSG",
            reward_type="MESSAGE",
            reward_message="   ",
        )


# ==============================================================================
# 2. Cart Cross-Flow Protection Tests
# ==============================================================================

def test_cart_cross_flow_protection_product_and_message(db, sample_user, sample_product):
    svc = PromoCodeService(db)

    svc.create_promocode(
        code="PRODGIFT",
        reward_type="PRODUCT",
        reward_product_id=sample_product.id,
    )
    svc.create_promocode(
        code="MSGINFO",
        reward_type="MESSAGE",
        reward_message="Secret community link: https://t.me/subzone",
    )

    # Attempt to apply PRODUCT code in checkout cart
    is_valid_p, reason_p, _, _ = svc.validate_code(
        code="PRODGIFT",
        user_id=sample_user.id,
        product=sample_product,
        quantity=1,
        original_amount=Decimal("150.00"),
    )
    assert is_valid_p is False
    assert "/redeem" in reason_p.lower()

    # Attempt to apply MESSAGE code in checkout cart
    is_valid_m, reason_m, _, _ = svc.validate_code(
        code="MSGINFO",
        user_id=sample_user.id,
        product=sample_product,
        quantity=1,
        original_amount=Decimal("150.00"),
    )
    assert is_valid_m is False
    assert "/redeem" in reason_m.lower()


# ==============================================================================
# 3. Direct Redemption: PRODUCT Reward (Order & Payment Generation)
# ==============================================================================

def test_direct_redemption_product_reward(db, sample_user, sample_product):
    svc = PromoCodeService(db)

    promo = svc.create_promocode(
        code="CLAIMPRODUCT",
        reward_type="PRODUCT",
        reward_product_id=sample_product.id,
        reward_message="Here is your gift! Contact support if you need any assistance.",
        max_uses=5,
        max_uses_per_user=1,
    )

    ok, msg, details = svc.redeem_promo_code("CLAIMPRODUCT", sample_user.id)

    assert ok is True
    assert details["reward_type"] == "PRODUCT"
    assert details["product_id"] == sample_product.id
    assert details["product_name"] == sample_product.name
    assert details["order_id"] is not None
    assert "Here is your gift!" in details["reward_message"]

    # Verify zero-cost Order was created
    order = db.get(Order, details["order_id"])
    assert order is not None
    assert order.user_id == sample_user.id
    assert order.product_id == sample_product.id
    assert order.customer_price == Decimal("0.00")
    assert order.customer_amount == Decimal("0.00")
    assert order.currency == "EGP"
    assert order.internal_order_id.startswith("SUBZ-PROMO-")

    # Verify completed zero-cost Payment
    stmt = select(Payment).where(Payment.order_id == order.id)
    payment = db.scalars(stmt).first()
    assert payment is not None
    assert payment.status == "COMPLETED"
    assert payment.amount == Decimal("0.00")
    assert payment.wallet_method == "promocode"
    assert payment.wallet_number_last4 == "FREE"

    # Verify PromoCodeUsage record
    usage = db.scalars(select(PromoCodeUsage).where(PromoCodeUsage.promocode_id == promo.id)).first()
    assert usage is not None
    assert usage.user_id == sample_user.id
    assert usage.order_id == order.id

    # Verify PromoCode counters
    db.refresh(promo)
    assert promo.used_count == 1


# ==============================================================================
# 4. Direct Redemption: MESSAGE Reward
# ==============================================================================

def test_direct_redemption_message_reward(db, sample_user):
    svc = PromoCodeService(db)

    secret_msg = "Exclusive Discord Invite: https://discord.gg/subzone-vip\nUse role key #VIP99."
    promo = svc.create_promocode(
        code="DISCORDVIP",
        reward_type="MESSAGE",
        reward_message=secret_msg,
        max_uses=20,
        max_uses_per_user=1,
    )

    ok, msg, details = svc.redeem_promo_code("DISCORDVIP", sample_user.id)

    assert ok is True
    assert details["reward_type"] == "MESSAGE"
    assert details["reward_message"] == secret_msg
    assert secret_msg in msg

    # Verify usage was tracked
    usage = db.scalars(select(PromoCodeUsage).where(PromoCodeUsage.promocode_id == promo.id)).first()
    assert usage is not None
    assert usage.user_id == sample_user.id
    assert usage.order_id == None

    db.refresh(promo)
    assert promo.used_count == 1


# ==============================================================================
# 5. Optional Custom Message with GIVEAWAY_CHANCE
# ==============================================================================

def test_giveaway_reward_with_custom_message(db, sample_user):
    settings = Settings()
    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(
        name="Summer iPad Giveaway",
        ticket_count=10,
        winner_count=1,
        prize_type="CUSTOM_MESSAGE",
        winner_message="You won an iPad voucher!",
    )
    gw_svc.activate_giveaway(gw.id)
    db.commit()

    svc = PromoCodeService(db)
    promo = svc.create_promocode(
        code="IPADLUCK",
        reward_type="GIVEAWAY_CHANCE",
        giveaway_id=gw.id,
        reward_message="Best of luck in the iPad draw! Results will be announced on Friday.",
        max_uses=10,
    )

    ok, msg, details = svc.redeem_promo_code("IPADLUCK", sample_user.id)

    assert ok is True
    assert details["reward_type"] == "GIVEAWAY_CHANCE"
    assert details["giveaway_id"] == gw.id
    assert details["reward_message"] == "Best of luck in the iPad draw! Results will be announced on Friday."
    assert "Best of luck" in msg


# ==============================================================================
# 6. Usage Limits Enforcement for PRODUCT and MESSAGE
# ==============================================================================

def test_usage_limits_enforced_product_and_message(db, sample_user, sample_product):
    svc = PromoCodeService(db)

    # 1. Per-user limit on PRODUCT
    svc.create_promocode(
        code="ONEPROD",
        reward_type="PRODUCT",
        reward_product_id=sample_product.id,
        max_uses_per_user=1,
        max_uses=10,
    )
    # First redemption succeeds
    ok1, msg1, _ = svc.redeem_promo_code("ONEPROD", sample_user.id)
    assert ok1 is True

    # Second redemption by same user fails
    ok2, msg2, _ = svc.redeem_promo_code("ONEPROD", sample_user.id)
    assert ok2 is False
    assert "already redeemed" in msg2.lower() or "maximum" in msg2.lower()

    # 2. Global max_uses limit on MESSAGE
    user2 = User(telegram_user_id=8880002, username="second_user")
    db.add(user2)
    db.commit()

    svc.create_promocode(
        code="ONEMSG",
        reward_type="MESSAGE",
        reward_message="One-time secret message",
        max_uses=1,
    )
    # First user succeeds
    ok_m1, _, _ = svc.redeem_promo_code("ONEMSG", sample_user.id)
    assert ok_m1 is True

    # Second user fails because max_uses reached
    ok_m2, msg_m2, _ = svc.redeem_promo_code("ONEMSG", user2.id)
    assert ok_m2 is False
    assert "maximum total usage limit" in msg_m2.lower() or "maximum" in msg_m2.lower()

    # 3. Inactive promo code fails
    svc.create_promocode(
        code="INACTIVEMSG",
        reward_type="MESSAGE",
        reward_message="Hello",
        is_active=False,
    )
    ok_inact, msg_inact, _ = svc.redeem_promo_code("INACTIVEMSG", sample_user.id)
    assert ok_inact is False
    assert "inactive" in msg_inact.lower()

    # 4. Expired promo code fails
    svc.create_promocode(
        code="EXPIREDPROD",
        reward_type="PRODUCT",
        reward_product_id=sample_product.id,
        valid_until=datetime.now(UTC) - timedelta(days=1),
    )
    ok_exp, msg_exp, _ = svc.redeem_promo_code("EXPIREDPROD", sample_user.id)
    assert ok_exp is False
    assert "expired" in msg_exp.lower()


# ==============================================================================
# 7. Admin REST API Endpoints Tests
# ==============================================================================

def test_admin_api_product_and_message_promocodes(auth_client: TestClient, sample_product):
    # 1. Create PRODUCT Promo Code via Admin API
    payload_prod = {
        "code": "API-PROD-GIFT",
        "reward_type": "PRODUCT",
        "reward_product_id": sample_product.id,
        "reward_message": "Redeemed via API! Enjoy.",
        "max_uses": 50,
        "max_uses_per_user": 2,
        "is_active": True,
    }
    r = auth_client.post("/api/v1/admin/promocodes", json=payload_prod)
    assert r.status_code == 201, r.text
    data_prod = r.json()
    assert data_prod["code"] == "API-PROD-GIFT"
    assert data_prod["reward_type"] == "PRODUCT"
    assert data_prod["reward_product_id"] == sample_product.id
    assert data_prod["reward_product_name"] == sample_product.name
    assert data_prod["reward_message"] == "Redeemed via API! Enjoy."
    code_id = data_prod["id"]

    # 2. Create MESSAGE Promo Code via Admin API
    payload_msg = {
        "code": "API-MSG-HINT",
        "reward_type": "MESSAGE",
        "reward_message": "Hint: The grand prize drops tomorrow at 6 PM.",
        "max_uses": 100,
        "is_active": True,
    }
    r_msg = auth_client.post("/api/v1/admin/promocodes", json=payload_msg)
    assert r_msg.status_code == 201, r_msg.text
    data_msg = r_msg.json()
    assert data_msg["code"] == "API-MSG-HINT"
    assert data_msg["reward_type"] == "MESSAGE"
    assert data_msg["reward_message"] == "Hint: The grand prize drops tomorrow at 6 PM."

    # 3. List Promo Codes via Admin API & verify reward fields are populated
    r_list = auth_client.get("/api/v1/admin/promocodes")
    assert r_list.status_code == 200
    items = r_list.json()["items"]
    prod_item = next(p for p in items if p["code"] == "API-PROD-GIFT")
    assert prod_item["reward_product_name"] == sample_product.name
    assert prod_item["reward_message"] == "Redeemed via API! Enjoy."

    msg_item = next(p for p in items if p["code"] == "API-MSG-HINT")
    assert msg_item["reward_type"] == "MESSAGE"
    assert "Hint: The grand prize" in msg_item["reward_message"]

    # 4. Update Promo Code via Admin API
    update_payload = {
        "reward_message": "Updated congratulatory message!",
        "exhausted_message": "Custom exhausted note: All gone!",
        "max_uses": 75,
    }
    r_upd = auth_client.put(f"/api/v1/admin/promocodes/{code_id}", json=update_payload)
    assert r_upd.status_code == 200
    data_upd = r_upd.json()
    assert data_upd["reward_message"] == "Updated congratulatory message!"
    assert data_upd["exhausted_message"] == "Custom exhausted note: All gone!"
    assert data_upd["max_uses"] == 75

    # 5. Check Usages Endpoint
    r_usages = auth_client.get(f"/api/v1/admin/promocodes/{code_id}/usages")
    assert r_usages.status_code == 200
    assert "items" in r_usages.json()


# ==============================================================================
# 8. Exhausted & Not Found Promocode Error Handling Tests
# ==============================================================================

def test_exhausted_promocode_custom_and_default_messages(db, sample_user):
    svc = PromoCodeService(db)

    # 1. Code with custom exhausted_message
    custom_exhausted = "⚠️ Sorry! All 1 redemptions for this drop have been claimed. Follow @subzone for next round!"
    promo_custom = svc.create_promocode(
        code="EXHAUST1",
        reward_type="MESSAGE",
        reward_message="First customer secret!",
        exhausted_message=custom_exhausted,
        max_uses=1,
    )
    assert promo_custom.exhausted_message == custom_exhausted

    # User 1 claims successfully
    ok1, msg1, _ = svc.redeem_promo_code("EXHAUST1", sample_user.id)
    assert ok1 is True

    # User 2 claims -> fails with exact custom exhausted message
    user2 = User(telegram_user_id=8880003, username="user_two")
    db.add(user2)
    db.commit()

    ok2, msg2, details2 = svc.redeem_promo_code("EXHAUST1", user2.id)
    assert ok2 is False
    assert details2.get("is_exhausted") is True
    assert details2.get("exhausted_message") == custom_exhausted
    assert msg2 == custom_exhausted

    # 2. Code without custom exhausted_message -> default informative message
    svc.create_promocode(
        code="EXHAUST2",
        reward_type="MESSAGE",
        reward_message="Another secret!",
        max_uses=1,
    )
    ok3, _, _ = svc.redeem_promo_code("EXHAUST2", sample_user.id)
    assert ok3 is True

    ok4, msg4, details4 = svc.redeem_promo_code("EXHAUST2", user2.id)
    assert ok4 is False
    assert details4.get("is_exhausted") is True
    assert "maximum" in msg4.lower() or "limit" in msg4.lower()


def test_invalid_or_non_existent_promocode(db, sample_user):
    svc = PromoCodeService(db)

    ok, msg, details = svc.redeem_promo_code("NONEXISTENT_CODE_123", sample_user.id)
    assert ok is False
    assert details.get("is_not_found") is True
    assert details.get("error_type") == "NOT_FOUND"
    assert "wrong or does not exist" in msg.lower() or "not exist" in msg.lower()

