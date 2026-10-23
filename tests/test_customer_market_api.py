"""tests/test_customer_market_api.py

Automated tests for the Telegram Mini App customer market API.
Tests cryptographic initData verification, product catalog resolution,
promo validation, checkout creation with server-side pricing, and orders history.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import urllib.parse
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import Base, get_db
from app.main import app
from app.models import Category, Order, Payment, PricingRule, Product, PromoCode, Provider, User
from app.services.customer_auth import (
    create_customer_session_token,
    get_token_secret,
    validate_telegram_init_data,
    verify_customer_session_token,
)
from app.state_machine import OrderStatus


def _build_valid_init_data(
    bot_token: str,
    user_id: int = 123456789,
    first_name: str = "Subzone",
    username: str = "subzone_user",
    language_code: str = "ar",
    auth_date: int | None = None,
) -> str:
    """Helper to construct a cryptographically valid Telegram WebApp initData string."""
    auth_time = auth_date if auth_date is not None else int(time.time())
    user_json = json.dumps(
        {
            "id": user_id,
            "first_name": first_name,
            "username": username,
            "language_code": language_code,
            "allows_write_to_pm": True,
        },
        separators=(",", ":"),
    )
    params = {
        "auth_date": str(auth_time),
        "query_id": "AAHdF6IQAAAAAN0XohD12345",
        "user": user_json,
    }
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(params.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    sig = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    params["hash"] = sig
    return urllib.parse.urlencode(params)


@pytest.fixture
def market_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = TestingSessionLocal()

    # Seed default Provider
    provider = Provider(id=1, slug="insightx", name="InsightX Store", is_active=True)
    session.add(provider)

    # Seed Categories
    cat_ai = Category(id=1, slug="ai-tools", name="AI Tools", is_active=True)
    cat_design = Category(id=2, slug="design", name="Design & Creative", is_active=True)
    session.add_all([cat_ai, cat_design])

    # Seed Products
    prod1 = Product(
        id=1,
        provider_id=1,
        supplier_product_id="gemini-pro-1m",
        name="Gemini Advanced 1 Month",
        custom_name="Gemini Advanced Pro",
        description="Full access to Gemini Advanced & Google One AI Premium",
        category_id=1,
        supplier_cost=Decimal("150.00"),
        customer_price=Decimal("250.00"),
        suggested_price=Decimal("250.00"),
        customer_price_override_egp=Decimal("240.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        display_order=10,
        duration="1 Month",
        delivery_type="instant",
        product_metadata={"image_url": "https://example.com/gemini.png"},
        is_active=True,
    )
    prod2 = Product(
        id=2,
        provider_id=1,
        supplier_product_id="capcut-pro-1y",
        name="CapCut Pro 1 Year",
        custom_name="CapCut Pro Full Year",
        description="CapCut Pro video editor",
        category_id=2,
        supplier_cost=Decimal("300.00"),
        customer_price=Decimal("500.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        display_order=20,
        duration="12 Months",
        delivery_type="team_invite",
        product_metadata={"supplier_raw": {"reseller_product_type": "team_invite"}},
        is_active=True,
    )
    prod_hidden = Product(
        id=3,
        provider_id=1,
        supplier_product_id="hidden-item",
        name="Hidden Product",
        category_id=1,
        supplier_cost=Decimal("10.00"),
        customer_price=Decimal("20.00"),
        currency="EGP",
        availability=True,
        store_visible=False,
        is_active=True,
    )
    session.add_all([prod1, prod2, prod_hidden])

    # Seed active PromoCode
    promo = PromoCode(
        id=1,
        code="SAVE20",
        discount_type="FIXED_AMOUNT",
        discount_value=Decimal("20.00"),
        is_active=True,
        max_uses=100,
        used_count=0,
    )
    session.add(promo)
    session.commit()

    yield session
    session.close()
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def client(market_db: Session, monkeypatch):
    bot_token = "123456789:ABCdefGhIJKlmNoPQRsTUVwxyZ"
    test_settings = Settings(
        telegram_bot_token=bot_token,
        payment_gateway_fee_percent=Decimal("3.00"),
        risk_reserve_egp=Decimal("5.00"),
        min_profit_egp=Decimal("10.00"),
        support_username="SubzoneSupport",
        auto_create_tables=False,
        telegram_miniapp_jwt_secret="super_secret_market_key_2026",
    )
    from app.config import get_settings
    from app.db import get_db
    from app.main import login_rate_limiter, public_rate_limiter

    login_rate_limiter.reset()
    public_rate_limiter.reset()

    app.dependency_overrides[get_db] = lambda: market_db
    app.dependency_overrides[get_settings] = lambda: test_settings

    with TestClient(app) as test_client:
        yield test_client, test_settings

    login_rate_limiter.reset()
    public_rate_limiter.reset()
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Cryptographic Validation Tests
# ---------------------------------------------------------------------------


def test_telegram_init_data_validation_success():
    bot_token = "123456789:ABCdefGhIJKlmNoPQRsTUVwxyZ"
    init_data = _build_valid_init_data(bot_token, user_id=987654, first_name="Ahmed")
    result = validate_telegram_init_data(init_data, bot_token)

    assert result is not None
    assert isinstance(result.get("user"), dict)
    assert result["user"]["id"] == 987654
    assert result["user"]["first_name"] == "Ahmed"


def test_telegram_init_data_validation_tampered_fails():
    bot_token = "123456789:ABCdefGhIJKlmNoPQRsTUVwxyZ"
    init_data = _build_valid_init_data(bot_token, user_id=987654)
    # Tamper with the user ID
    tampered = init_data.replace("987654", "111111")
    assert validate_telegram_init_data(tampered, bot_token) is None


def test_telegram_init_data_validation_expired_fails():
    bot_token = "123456789:ABCdefGhIJKlmNoPQRsTUVwxyZ"
    old_time = int(time.time()) - 100000  # Older than 24h
    init_data = _build_valid_init_data(bot_token, auth_date=old_time)
    assert validate_telegram_init_data(init_data, bot_token, max_age_seconds=86400) is None


def test_customer_session_token_lifecycle():
    secret = "secret_key_subzone"
    token = create_customer_session_token(
        telegram_user_id=123,
        user_id=1,
        secret_key=secret,
        ttl_seconds=3600,
    )
    verified = verify_customer_session_token(token, secret)
    assert verified is not None
    assert verified["tg_id"] == 123
    assert verified["uid"] == 1

    # Tampered token
    assert verify_customer_session_token(token + "bad", secret) is None


# ---------------------------------------------------------------------------
# API Endpoints Integration Tests
# ---------------------------------------------------------------------------


def test_market_auth_endpoint(client, market_db: Session):
    test_client, settings = client
    init_data = _build_valid_init_data(
        settings.telegram_bot_token,
        user_id=55443322,
        first_name="Kareem",
        username="kareem_sub",
        language_code="ar",
    )

    resp = test_client.post("/api/v1/market/auth/telegram", json={"init_data": init_data})
    assert resp.status_code == 200
    data = resp.json()
    assert data["telegram_user_id"] == 55443322
    assert data["first_name"] == "Kareem"
    assert data["token"] is not None

    # Verify user was saved in database
    user = market_db.scalar(select(User).where(User.telegram_user_id == 55443322))
    assert user is not None
    assert user.username == "kareem_sub"


def test_market_config_endpoint(client):
    test_client, _ = client
    resp = test_client.get("/api/v1/market/config")
    assert resp.status_code == 200
    data = resp.json()
    assert data["currency"] == "EGP"
    assert len(data["wallets"]) == 3
    assert any(w["id"] == "vf_cash" for w in data["wallets"])
    assert "effective_usd_to_egp_rate" in data
    assert "rate_mode" in data
    for w in data["wallets"]:
        assert "id" in w and "name" in w and "color" in w


def test_market_categories_endpoint(client):
    test_client, _ = client
    resp = test_client.get("/api/v1/market/categories")
    assert resp.status_code == 200
    cats = resp.json()
    assert len(cats) == 2
    ai_cat = next(c for c in cats if c["slug"] == "ai-tools")
    assert ai_cat["products_count"] == 1  # 1 visible product (Gemini), Hidden is excluded


def test_market_products_endpoint(client):
    test_client, _ = client
    resp = test_client.get("/api/v1/market/products")
    assert resp.status_code == 200
    prods = resp.json()
    assert len(prods) == 2  # Hidden product is omitted
    gemini = next(p for p in prods if p["id"] == 1)
    assert gemini["display_name"] == "Gemini Advanced Pro"
    assert gemini["price"] == "240.00"  # Respects customer_price_override_egp
    assert gemini["platform_key"] == "gemini"
    assert gemini["currency"] == "EGP"

    capcut = next(p for p in prods if p["id"] == 2)
    assert capcut["is_team_invite"] is True


def test_market_product_details_endpoint(client):
    test_client, _ = client
    resp = test_client.get("/api/v1/market/products/2")
    assert resp.status_code == 200
    data = resp.json()
    assert data["is_team_invite"] is True
    assert len(data["required_inputs"]) == 1
    assert data["required_inputs"][0]["field"] == "email"


def test_market_promocode_validation(client, market_db: Session):
    test_client, settings = client
    # First authenticate customer
    init_data = _build_valid_init_data(settings.telegram_bot_token, user_id=778899)
    auth_resp = test_client.post("/api/v1/market/auth/telegram", json={"init_data": init_data})
    token = auth_resp.json()["token"]

    headers = {"Authorization": f"Bearer {token}"}
    resp = test_client.post(
        "/api/v1/market/promocodes/validate",
        headers=headers,
        json={"code": "SAVE20", "product_id": 1, "quantity": 1},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["valid"] is True
    assert data["discount_amount"] == "20.00"
    assert data["original_amount"] == "240.00"
    assert data["final_amount"] == "220.00"


def test_market_checkout_and_orders(client, market_db: Session, monkeypatch):
    test_client, settings = client
    init_data = _build_valid_init_data(settings.telegram_bot_token, user_id=990011)
    auth_resp = test_client.post("/api/v1/market/auth/telegram", json={"init_data": init_data})
    token = auth_resp.json()["token"]

    # Mock payment provider create_payment
    from app.providers.base import PaymentCreateResult

    def mock_create_payment(self, order_id, wallet_number, amount, method, customer_name, description, webhook_url):
        return PaymentCreateResult(
            transaction_id="mock_tx_123",
            reference="REF-MOCK-999",
            status="pending",
            amount=amount,
            message="Please confirm payment on your mobile app",
            raw={},
        )

    from app.providers.payment_gateway import Sha7nawyPaymentProvider
    monkeypatch.setattr(Sha7nawyPaymentProvider, "create_payment", mock_create_payment)

    headers = {"Authorization": f"Bearer {token}"}

    # Checkout product 1 with promo code
    checkout_payload = {
        "product_id": 1,
        "quantity": 1,
        "wallet_method": "vf_cash",
        "wallet_number": "01012345678",
        "promocode": "SAVE20",
    }
    resp = test_client.post("/api/v1/market/checkout", headers=headers, json=checkout_payload)
    assert resp.status_code == 200
    order_data = resp.json()
    assert order_data["order_id"] > 0
    assert order_data["internal_order_id"].startswith("SUBZ-")
    assert order_data["customer_amount"] == "220.00"
    assert order_data["wallet_number"] == "01012345678"

    order_id = order_data["order_id"]

    # List orders for customer
    orders_resp = test_client.get("/api/v1/market/orders", headers=headers)
    assert orders_resp.status_code == 200
    orders = orders_resp.json()
    assert len(orders) == 1
    assert orders[0]["id"] == order_id
    assert orders[0]["customer_amount"] == "220.00"

    # Get single order detail
    detail_resp = test_client.get(f"/api/v1/market/orders/{order_id}", headers=headers)
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["id"] == order_id
    assert detail["gateway_reference"] == "REF-MOCK-999"

    # Get customer account info & referrals
    account_resp = test_client.get("/api/v1/market/account", headers=headers)
    assert account_resp.status_code == 200
    acc = account_resp.json()
    assert acc["orders_count"] == 1
    assert acc["referral_code"] != ""
    assert "ref_" in acc["referral_link"]
    assert "available_silver_boxes" in acc
    assert "available_gold_boxes" in acc


def test_market_giveaways_and_pick_endpoints(client, market_db: Session):
    test_client, settings = client
    init_data = _build_valid_init_data(settings.telegram_bot_token, user_id=1234567)
    auth_resp = test_client.post("/api/v1/market/auth/telegram", json={"init_data": init_data})
    token = auth_resp.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    from app.services.giveaway_service import GiveawayService

    # Create & activate a giveaway
    user = market_db.scalar(select(User).where(User.telegram_user_id == 1234567))
    gw_svc = GiveawayService(market_db, settings)
    gw = gw_svc.create_giveaway(
        name="Summer ChatGPT Plus Giveaway",
        description="Free ChatGPT Plus for 1 lucky winner",
        product_id=1,
        ticket_count=10,
        winner_count=1,
        created_by=user.id,
    )
    gw_svc.activate_giveaway(gw.id)
    market_db.commit()

    # 1. List giveaways
    gw_list_resp = test_client.get("/api/v1/market/giveaways", headers=headers)
    assert gw_list_resp.status_code == 200
    giveaways = gw_list_resp.json()
    assert len(giveaways) >= 1
    target_gw = next(g for g in giveaways if g["id"] == gw.id)
    assert target_gw["name"] == "Summer ChatGPT Plus Giveaway"
    assert target_gw["ticket_count"] == 10
    assert target_gw["win_probability_percent"] == 10.0

    # 2. Get giveaway detail
    detail_resp = test_client.get(f"/api/v1/market/giveaways/{gw.id}", headers=headers)
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["id"] == gw.id
    assert "claimed_ticket_numbers" in detail

    # 3. Pick lucky ticket
    pick_resp = test_client.post(
        f"/api/v1/market/giveaways/{gw.id}/pick",
        headers=headers,
        json={"ticket_number": 3},
    )
    assert pick_resp.status_code == 200
    pick_data = pick_resp.json()
    assert pick_data["ticket_number"] == 3
    assert pick_data["type"] in ["WIN", "LOSS"]


def test_market_standalone_promocode_redeem(client, market_db: Session):
    test_client, settings = client
    init_data = _build_valid_init_data(settings.telegram_bot_token, user_id=4567890)
    auth_resp = test_client.post("/api/v1/market/auth/telegram", json={"init_data": init_data})
    token = auth_resp.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    from app.services.promocode_service import PromoCodeService

    promo_svc = PromoCodeService(market_db)
    promo_svc.create_promocode(
        code="SUBZFREE2026",
        reward_type="MESSAGE",
        reward_message="🎉 Congratulations! Welcome to SubZone VIP.",
        max_uses=10,
        max_uses_per_user=1,
    )
    market_db.commit()

    redeem_resp = test_client.post(
        "/api/v1/market/promocodes/redeem",
        headers=headers,
        json={"code": "SUBZFREE2026"},
    )
    assert redeem_resp.status_code == 200
    data = redeem_resp.json()
    assert data["ok"] is True
    assert "SubZone VIP" in data["message"]


def test_market_referral_boxes_endpoints(client, market_db: Session):
    test_client, settings = client
    init_data = _build_valid_init_data(settings.telegram_bot_token, user_id=77881122)
    auth_resp = test_client.post("/api/v1/market/auth/telegram", json={"init_data": init_data})
    token = auth_resp.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    # 1. Get lucky boxes info
    boxes_resp = test_client.get("/api/v1/market/referrals/boxes", headers=headers)
    assert boxes_resp.status_code == 200
    data = boxes_resp.json()
    assert "available_silver" in data
    assert "available_gold" in data

    # 2. Try to open box without available chances -> returns 400 Bad Request
    open_fail_resp = test_client.post(
        "/api/v1/market/referrals/boxes/open",
        headers=headers,
        json={"tier": "SILVER", "box_number": 1},
    )
    assert open_fail_resp.status_code == 400

    # 3. Seed an available chance and open it
    user = market_db.scalar(select(User).where(User.telegram_user_id == 77881122))
    from app.models import ReferralChance
    chance = ReferralChance(
        user_id=user.id,
        tier="SILVER",
        status="AVAILABLE",
    )
    market_db.add(chance)
    market_db.commit()

    open_ok_resp = test_client.post(
        "/api/v1/market/referrals/boxes/open",
        headers=headers,
        json={"tier": "SILVER", "box_number": 2},
    )
    assert open_ok_resp.status_code == 200
    open_data = open_ok_resp.json()
    assert open_data["ok"] is True
    assert open_data["tier"] == "SILVER"
    assert open_data["box_number"] == 2


def test_referral_link_uses_valid_bot_username_never_numeric_token_prefix(client, market_db: Session):
    test_client, settings = client
    # Simulate a token with numeric prefix like 8824940430:AAH...
    settings.telegram_bot_token = "8824940430:AAH_fake_secret_token_12345"
    settings.telegram_bot_username = "SubZonemarket_bot"

    init_data = _build_valid_init_data(settings.telegram_bot_token, user_id=1042835341)
    auth_resp = test_client.post("/api/v1/market/auth/telegram", json={"init_data": init_data})
    assert auth_resp.status_code == 200
    token = auth_resp.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Config endpoint check
    config_resp = test_client.get("/api/v1/market/config")
    assert config_resp.status_code == 200
    config = config_resp.json()
    assert config["bot_username"] == "SubZonemarket_bot"
    assert not config["bot_username"].isdigit()
    assert config["bot_username"] != "8824940430"

    # Account endpoint check
    account_resp = test_client.get("/api/v1/market/account", headers=headers)
    assert account_resp.status_code == 200
    acc = account_resp.json()
    assert acc["referral_link"] == "https://t.me/SubZonemarket_bot?start=ref_1042835341"
    assert "8824940430" not in acc["referral_link"].split("?")[0]


def test_market_products_includes_unavailable_store_visible_products(client, market_db: Session):
    """Verify active + store_visible products with availability=False appear as sold out at the bottom."""
    test_client, settings = client

    # Seed an active + store-visible product with availability=False
    prod_unavail = Product(
        id=99,
        provider_id=1,
        supplier_product_id="unavail-item-99",
        name="ChatGPT Plus 1 Month",
        category_id=1,
        supplier_cost=Decimal("100.00"),
        customer_price=Decimal("250.00"),
        currency="EGP",
        availability=False,  # Out of stock at source bot
        store_visible=True,  # Operator made it visible
        is_active=True,
        display_order=5,  # Lower display_order than prod1 (10) and prod2 (20)
    )
    market_db.add(prod_unavail)
    market_db.commit()

    # 1 & 5. Verify category product count includes visible products regardless of availability
    cat_resp = test_client.get("/api/v1/market/categories")
    assert cat_resp.status_code == 200
    cats = cat_resp.json()
    ai_cat = next(c for c in cats if c["id"] == 1)
    assert ai_cat["products_count"] == 2  # prod1 (available) + prod_unavail (unavailable but visible)

    # 1 & 2. Product is returned by customer market API, marked in_stock=False, available_quantity=0
    resp = test_client.get("/api/v1/market/products")
    assert resp.status_code == 200
    prods = resp.json()
    unavail_item = next((p for p in prods if p["id"] == 99), None)
    assert unavail_item is not None
    assert unavail_item["in_stock"] is False
    assert unavail_item["available_quantity"] == 0

    # 3. Placed after available products despite lower display_order (5 vs 10, 20)
    item_ids = [p["id"] for p in prods]
    assert item_ids.index(1) < item_ids.index(99)
    assert item_ids.index(2) < item_ids.index(99)

    # 4. Cannot be purchased through checkout
    init_data = _build_valid_init_data(settings.telegram_bot_token, user_id=883322)
    auth_resp = test_client.post("/api/v1/market/auth/telegram", json={"init_data": init_data})
    token = auth_resp.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    checkout_resp = test_client.post(
        "/api/v1/market/checkout",
        headers=headers,
        json={"product_id": 99, "quantity": 1, "wallet_method": "vf_cash", "wallet_number": "01012345678"},
    )
    assert checkout_resp.status_code == 400
    assert "currently unavailable" in checkout_resp.json().get("detail", "").lower()

    # 7. stock_override behavior: setting stock_override overrides in_stock and avail_qty
    prod_unavail.product_metadata = {"stock_override": 7}
    market_db.commit()

    resp_override = test_client.get("/api/v1/market/products")
    prods_override = resp_override.json()
    override_item = next(p for p in prods_override if p["id"] == 99)
    assert override_item["in_stock"] is True
    assert override_item["available_quantity"] == 7

