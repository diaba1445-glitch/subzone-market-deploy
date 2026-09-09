"""tests/test_giveaways_custom_message.py

Tests for Giveaway custom winner message option (without catalog product).
Covers:
  1. Creation of giveaways with prize_type="CUSTOM_MESSAGE" and custom winner_message.
  2. Validation: missing winner_message for CUSTOM_MESSAGE raises ValueError.
  3. Validation: missing product_id for PRODUCT raises ValueError.
  4. Backward compatibility: existing product-based creation works identically.
  5. Ticket attempt: winning ticket on CUSTOM_MESSAGE giveaway records winner with
     fulfillment_status="DELIVERED" and creates ZERO orders/payments.
  6. Prevention of double winning on custom message giveaways.
"""
from __future__ import annotations

from decimal import Decimal
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import Base
from app.models import (
    Category,
    Giveaway,
    GiveawayParticipant,
    GiveawayTicket,
    GiveawayWinner,
    Order,
    Payment,
    Product,
    Provider,
    User,
)
from app.services.giveaway_service import (
    AttemptResultType,
    GiveawayService,
    MIN_TICKETS,
    MAX_TICKETS,
    MIN_WINNERS,
    MAX_WINNERS,
)
from app.state_machine import GiveawayStatus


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
def catalog_setup(test_db):
    user1 = User(telegram_user_id=11111, username="alice", first_name="Alice")
    user2 = User(telegram_user_id=22222, username="bob", first_name="Bob")
    category = Category(name="AI Tools", slug="ai-tools")
    provider = Provider(name="TestProvider", slug="test_prov", is_active=True)
    test_db.add_all([user1, user2, category, provider])
    test_db.flush()

    product = Product(
        name="ChatGPT Plus",
        category_id=category.id,
        provider_id=provider.id,
        supplier_product_id="prod_chatgpt",
        supplier_cost=Decimal("8.00"),
        customer_price=Decimal("10.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
    )
    test_db.add(product)
    test_db.commit()
    return {"user1": user1, "user2": user2, "product": product}


def test_create_custom_message_giveaway(test_db, catalog_setup):
    """Admin can create a giveaway without a catalog product and with a custom winner message."""
    svc = GiveawayService(test_db)
    winner_msg = "Congratulations! Use promo code WINNER2026 on our website to redeem."

    gw = svc.create_giveaway(
        name="Holiday Promo Giveaway",
        prize_type="CUSTOM_MESSAGE",
        product_id=None,
        winner_message=winner_msg,
        ticket_count=10,
        winner_count=2,
        description="Exclusive promo code giveaway!",
    )

    assert gw.id is not None
    assert gw.prize_type == "CUSTOM_MESSAGE"
    assert gw.product_id is None
    assert gw.product is None
    assert gw.winner_message == winner_msg
    assert gw.ticket_count == 10
    assert gw.winner_count == 2
    assert gw.status == GiveawayStatus.DRAFT.value

    # Verify tickets pre-generation
    tickets = test_db.scalars(
        select(GiveawayTicket).where(GiveawayTicket.giveaway_id == gw.id)
    ).all()
    assert len(tickets) == 10
    assert sum(1 for t in tickets if t.is_winner) == 2


def test_custom_message_validation(test_db, catalog_setup):
    """Validation checks for custom winner message option."""
    svc = GiveawayService(test_db)

    # Missing winner_message when prize_type="CUSTOM_MESSAGE"
    with pytest.raises(ValueError, match="Winner message cannot be empty"):
        svc.create_giveaway(
            name="Empty Msg GW",
            prize_type="CUSTOM_MESSAGE",
            product_id=None,
            winner_message="   ",
            ticket_count=10,
            winner_count=1,
        )

    # Missing product_id when prize_type="PRODUCT"
    with pytest.raises(ValueError, match="Product ID is required"):
        svc.create_giveaway(
            name="Missing Product GW",
            prize_type="PRODUCT",
            product_id=None,
            ticket_count=10,
            winner_count=1,
        )


def test_backward_compatibility_product_giveaway(test_db, catalog_setup):
    """Existing product-based creation continues to work identically."""
    svc = GiveawayService(test_db)
    product = catalog_setup["product"]

    gw = svc.create_giveaway(
        name="Classic Product GW",
        product_id=product.id,
        ticket_count=10,
        winner_count=1,
    )

    assert gw.prize_type == "PRODUCT"
    assert gw.product_id == product.id
    assert gw.winner_message is None


def test_custom_message_win_creates_no_order(test_db, catalog_setup):
    """Winning a custom message giveaway grants the prize immediately without creating zero-cost orders."""
    svc = GiveawayService(test_db)
    user1 = catalog_setup["user1"]
    winner_msg = "Your Steam Key: ABCDE-12345-FGHIJ"

    gw = svc.create_giveaway(
        name="Steam Key Giveaway",
        prize_type="CUSTOM_MESSAGE",
        winner_message=winner_msg,
        ticket_count=10,
        winner_count=1,
    )
    svc.activate_giveaway(gw.id)

    # Find the winning ticket
    winning_ticket = test_db.scalar(
        select(GiveawayTicket).where(
            GiveawayTicket.giveaway_id == gw.id,
            GiveawayTicket.is_winner == True,
        )
    )
    assert winning_ticket is not None

    # Pick the winning ticket
    result = svc.process_ticket_attempt(gw.id, user1.id, winning_ticket.number)
    assert result.type == AttemptResultType.WIN

    # Verify GiveawayWinner record
    winner = test_db.scalar(
        select(GiveawayWinner).where(
            GiveawayWinner.giveaway_id == gw.id,
            GiveawayWinner.user_id == user1.id,
        )
    )
    assert winner is not None
    assert winner.product_id is None
    assert winner.order_id is None
    assert winner.fulfillment_status == "DELIVERED"

    # Verify NO orders or payments exist
    order_count = test_db.scalar(select(func.count(Order.id)))
    payment_count = test_db.scalar(select(func.count(Payment.id)))
    assert order_count == 0
    assert payment_count == 0

    # Verify campaign auto-completed
    gw_reloaded = svc.get_giveaway(gw.id)
    assert gw_reloaded.status == GiveawayStatus.ENDED.value

    # Verify cannot win again
    repeat_attempt = svc.process_ticket_attempt(gw.id, user1.id, 2)
    assert repeat_attempt.type in (AttemptResultType.ALREADY_WON, AttemptResultType.EXPIRED_OR_ENDED)


def test_admin_api_custom_message_giveaway(test_db, catalog_setup):
    """Admin API supports creating and retrieving custom winner message giveaways."""
    from fastapi.testclient import TestClient
    from app.main import app
    from app.db import get_db
    from app.admin_dependencies import get_current_admin
    from app.models import AdminUser

    fake_admin = AdminUser(id=1, username="admin_tester", password_hash="fake", role="superadmin", is_active=True)

    app.dependency_overrides[get_db] = lambda: test_db
    app.dependency_overrides[get_current_admin] = lambda: fake_admin

    try:
        client = TestClient(app)
        resp = client.post(
            "/api/v1/admin/giveaways",
            json={
                "name": "API Custom Prize GW",
                "prize_type": "CUSTOM_MESSAGE",
                "winner_message": "Voucher: ABC-XYZ-777",
                "ticket_count": 10,
                "winner_count": 1,
            },
        )
        assert resp.status_code == 201, resp.text
        data = resp.json()
        assert data["name"] == "API Custom Prize GW"
        assert data["prize_type"] == "CUSTOM_MESSAGE"
        assert data["product_id"] is None
        assert data["product_name"] == ""
        assert data["winner_message"] == "Voucher: ABC-XYZ-777"
        assert data["ticket_count"] == 10
        assert data["winner_count"] == 1

        # Retrieve detail
        gw_id = data["id"]
        detail_resp = client.get(f"/api/v1/admin/giveaways/{gw_id}")
        assert detail_resp.status_code == 200
        detail_data = detail_resp.json()
        assert detail_data["prize_type"] == "CUSTOM_MESSAGE"
        assert detail_data["winner_message"] == "Voucher: ABC-XYZ-777"
        assert detail_data["product_id"] is None

        # List endpoint
        list_resp = client.get("/api/v1/admin/giveaways")
        assert list_resp.status_code == 200
        items = list_resp.json()["items"]
        matching = [i for i in items if i["id"] == gw_id]
        assert len(matching) == 1
        assert matching[0]["prize_type"] == "CUSTOM_MESSAGE"
        assert matching[0]["winner_message"] == "Voucher: ABC-XYZ-777"
        assert matching[0]["product_id"] is None
    finally:
        app.dependency_overrides.clear()

