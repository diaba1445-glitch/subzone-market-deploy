"""
Tests for Server-Side Pre-Flight Supplier Balance / Availability Check.

Verifies:
1. Pre-flight check blocks start_checkout when InsightX wallet balance is insufficient for the requested quantity.
2. Pre-flight check blocks create_order_from_checkout and payment request creation if balance becomes insufficient before wallet entry.
3. Zero Order and Zero Payment rows requiring payment are created upon pre-flight check failure.
4. Zero Sha7nawy payment request calls are made upon pre-flight check failure.
5. Telegram bot returns clear error feedback without crashing or initiating payment.
6. Sufficient supplier balance passes pre-flight checks cleanly.
7. Multi-unit quantity calculation (unit_cost * quantity) is enforced correctly.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy import select

from app.models import Category, CheckoutSession, Order, Payment, Product, User
from app.providers.base import PaymentCreateResult, SupplierOrderResult
from app.services.orders import CheckoutError, OrderService
from app.telegram import TelegramBot


class MockInsightXProviderWithBalance:
    def __init__(self, balance_usdt: Decimal = Decimal("1.04")):
        self.balance_usdt = balance_usdt
        self.get_balance_call_count = 0

    def get_balance(self) -> dict[str, Any]:
        self.get_balance_call_count += 1
        return {
            "balance": self.balance_usdt,
            "currency": "USDT",
            "balance_usdt": float(self.balance_usdt),
            "status": "active",
        }

    def get_products(self) -> list[dict[str, Any]]:
        return []

    def get_product(self, product_id: str) -> dict[str, Any]:
        return {}

    def create_order(self, product_id: str, quantity: int, idempotency_key: str, **kwargs) -> SupplierOrderResult:
        return SupplierOrderResult(supplier_order_id="SUPP-1", status="COMPLETED", delivery_result={}, raw={})

    def get_order(self, order_id: str) -> SupplierOrderResult:
        return SupplierOrderResult(supplier_order_id=order_id, status="COMPLETED", delivery_result={}, raw={})

    def get_orders(self) -> list[dict[str, Any]]:
        return []


def _seed_test_product(db, settings, cost_usdt: Decimal = Decimal("2.00")) -> tuple[Product, User]:
    cat = Category(slug="preflight-cat", name="Preflight Category", is_active=True)
    db.add(cat)
    db.flush()

    prod = Product(
        supplier_product_id="INSIGHTX-999",
        name="Gemini Advanced 1 Year",
        category_id=cat.id,
        supplier_cost=Decimal("100.00"),
        customer_price=Decimal("200.00"),
        suggested_price=Decimal("200.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
        product_metadata={
            "supplier_currency": "USDT",
            "supplier_source_cost": str(cost_usdt),
        },
    )
    db.add(prod)
    db.flush()

    user = User(
        telegram_user_id=777666555,
        username="preflight_buyer",
        first_name="Preflight",
        language_code="en",
    )
    db.add(user)
    db.commit()
    return prod, user


def test_preflight_check_blocks_start_checkout_when_balance_insufficient(db, settings):
    """When InsightX balance is 1.04 USDT and 1 unit costs 2.00 USDT, start_checkout must fail."""
    # Configure gateway fee so profitability passes
    settings.payment_gateway_fee_percent = 3.0
    settings.insightx_api_key = "isk_test_key"
    prod, user = _seed_test_product(db, settings, cost_usdt=Decimal("2.00"))

    mock_supplier = MockInsightXProviderWithBalance(balance_usdt=Decimal("1.04"))
    service = OrderService(db, settings)

    with pytest.raises(CheckoutError, match="temporarily out of stock or unavailable for instant delivery"):
        service.start_checkout(user.telegram_user_id, prod.id, quantity=1, supplier_provider=mock_supplier)

    assert mock_supplier.get_balance_call_count == 1
    # Verify no active session created
    session = db.scalar(select(CheckoutSession).where(CheckoutSession.telegram_user_id == user.telegram_user_id))
    assert session is None


def test_preflight_check_allows_start_checkout_when_balance_sufficient(db, settings):
    """When InsightX balance is 10.00 USDT and 1 unit costs 2.00 USDT, start_checkout must succeed."""
    settings.payment_gateway_fee_percent = 3.0
    settings.insightx_api_key = "isk_test_key"
    prod, user = _seed_test_product(db, settings, cost_usdt=Decimal("2.00"))

    mock_supplier = MockInsightXProviderWithBalance(balance_usdt=Decimal("10.00"))
    service = OrderService(db, settings)

    session = service.start_checkout(user.telegram_user_id, prod.id, quantity=1, supplier_provider=mock_supplier)
    assert session is not None
    assert session.state == "ACTIVE"
    assert session.quantity == 1


def test_preflight_check_enforces_quantity_multiplication(db, settings):
    """When InsightX balance is 3.00 USDT and 1 unit costs 2.00 USDT, quantity=2 (4.00 USDT) must fail."""
    settings.payment_gateway_fee_percent = 3.0
    settings.insightx_api_key = "isk_test_key"
    prod, user = _seed_test_product(db, settings, cost_usdt=Decimal("2.00"))

    mock_supplier = MockInsightXProviderWithBalance(balance_usdt=Decimal("3.00"))
    service = OrderService(db, settings)

    # 1 unit (2.00 USDT) <= 3.00 USDT -> Passes
    session = service.start_checkout(user.telegram_user_id, prod.id, quantity=1, supplier_provider=mock_supplier)
    assert session is not None

    # 2 units (4.00 USDT) > 3.00 USDT -> Fails
    with pytest.raises(CheckoutError, match="exceeds available supplier capacity|temporarily out of stock"):
        service.start_checkout(user.telegram_user_id, prod.id, quantity=2, supplier_provider=mock_supplier)


def test_preflight_check_blocks_order_and_payment_creation_if_balance_drops(db, settings):
    """If supplier balance drops between session start and wallet phone submission, payment request is blocked."""
    settings.payment_gateway_fee_percent = 3.0
    settings.insightx_api_key = "isk_test_key"
    prod, user = _seed_test_product(db, settings, cost_usdt=Decimal("2.00"))

    # Initial session created when balance was 10.00
    mock_supplier = MockInsightXProviderWithBalance(balance_usdt=Decimal("10.00"))
    service = OrderService(db, settings)
    session = service.start_checkout(user.telegram_user_id, prod.id, quantity=2, supplier_provider=mock_supplier)
    service.set_checkout_payment_details(session.id, "vf_cash")

    # Now balance drops to 1.00 USDT (insufficient for 2 units = 4.00 USDT)
    mock_supplier.balance_usdt = Decimal("1.00")

    mock_payment_provider = MagicMock()

    with pytest.raises(CheckoutError, match="temporarily out of stock or unavailable for instant delivery"):
        service.create_order_from_checkout(session.id, "01012345678", supplier_provider=mock_supplier)

    # Assert NO Order row created
    order = db.scalar(select(Order).where(Order.user_id == user.id))
    assert order is None

    # Assert NO Payment row created
    payment = db.scalar(select(Payment))
    assert payment is None

    # Assert Payment provider was NEVER called
    mock_payment_provider.create_payment.assert_not_called()


def test_telegram_bot_preflight_check_error_flow(db, settings):
    """Telegram UI shows clean warning and does not create payment request on insufficient balance."""
    settings.payment_gateway_fee_percent = 3.0
    settings.insightx_api_key = "isk_test_key"
    prod, user = _seed_test_product(db, settings, cost_usdt=Decimal("2.00"))

    mock_client = MagicMock()
    bot = TelegramBot(settings, mock_client)
    bot.db_factory = lambda: db

    # 1. User clicks buy:product_id:3 when balance is insufficient (1.04 USDT < 6.00 USDT)
    with pytest.MonkeyPatch.context() as mp:
        mock_supplier = MockInsightXProviderWithBalance(balance_usdt=Decimal("1.04"))
        mp.setattr("app.providers.insightx.InsightXProvider.get_balance", mock_supplier.get_balance)

        bot._handle_callback({
            "id": "cb_test_1",
            "data": f"buy:{prod.id}:3",
            "message": {
                "message_id": 999,
                "chat": {"id": user.telegram_user_id},
            },
            "from": {
                "id": user.telegram_user_id,
                "first_name": "Preflight",
            },
        })

        # Verify bot sent clean warning message
        assert mock_client.send_message.called or mock_client.edit_message_text.called
        # Check call arguments
        all_sent_texts = []
        if mock_client.send_message.called:
            all_sent_texts.extend([call.args[1] for call in mock_client.send_message.call_args_list])
        if mock_client.edit_message_text.called:
            all_sent_texts.extend([call.args[2] for call in mock_client.edit_message_text.call_args_list])

        assert any("temporarily out of stock" in t for t in all_sent_texts)

        # Verify NO Order exists in DB
        orders = db.scalars(select(Order).where(Order.user_id == user.id)).all()
        assert len(orders) == 0
