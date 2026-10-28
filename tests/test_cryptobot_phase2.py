"""Comprehensive tests for CryptoBot Phase 2: USDT Payments End-to-End.

Covers:
  1. Crypto Pay API client (app/providers/cryptobot.py)
  2. Exchange-rate provider fetching (app/services/exchange_rate_service.py)
  3. Webhook endpoint (POST /api/v1/webhooks/cryptobot and /webhooks/cryptobot)
  4. Checkout invoice creation (OrderService)
  5. Wallet deposits (DepositService)
  6. Durable processing & late payment handling
  7. Admin pricing APIs & Telegram controls
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
import hashlib
import hmac
import json
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import select

from app.admin_dependencies import get_current_admin
from app.config import Settings, get_settings
from app.db import get_db
from app.main import app
from app.models import (
    AdminAuditLog,
    AdminUser,
    Category,
    CheckoutSession,
    Order,
    Payment,
    PaymentEvent,
    PricingSettings,
    Product,
    User,
    UserWallet,
    WalletDeposit,
)
from app.providers.base import ProviderError
from app.providers.cryptobot import CryptoBotProvider, CryptoInvoiceResult
from app.services.customer_auth import get_current_customer
from app.services.deposit_service import DepositService
from app.services.exchange_rate_service import ExchangeRateService
from app.services.orders import CheckoutError, OrderService
from app.services.pricing_settings_service import PricingSettingsService
from app.state_machine import OrderStatus


# ---------------------------------------------------------------------------
# Helpers & Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def cryptobot_settings():
    return Settings(
        cryptobot_api_token="12345:TEST_TOKEN",
        cryptobot_network="testnet",
        cryptobot_enabled=True,
        cryptobot_invoice_expire_seconds=3600,
        fx_provider_url="https://api.exchangerate-api.com/v4/latest/USD",
        fx_provider_timeout_seconds=5.0,
        fx_rate_min_egp=Decimal("10.00"),
        fx_rate_max_egp=Decimal("200.00"),
        fx_stale_threshold_hours=4,
        payment_gateway_min_amount=Decimal("5.00"),
        payment_gateway_max_amount=Decimal("10000.00"),
    )


def compute_signature(token: str, raw_body: bytes) -> str:
    secret = hashlib.sha256(token.encode("utf-8")).digest()
    return hmac.new(secret, raw_body, hashlib.sha256).hexdigest()


def seed_pricing_settings(db, mode="MANUAL", manual_rate="50.00", live_rate=None, updated_at=None, spread="0.00"):
    pricing = db.get(PricingSettings, PricingSettings.SINGLETON_ID)
    if not pricing:
        pricing = PricingSettings(
            id=PricingSettings.SINGLETON_ID,
            default_markup_percent=Decimal("20.00"),
            min_profit_egp=Decimal("3.00"),
            estimated_gateway_fee_percent=Decimal("2.00"),
            risk_reserve_egp=Decimal("0.00"),
        )
        db.add(pricing)
    pricing.rate_mode = mode
    pricing.manual_usd_to_egp_rate = Decimal(manual_rate) if manual_rate else None
    pricing.live_usd_to_egp_rate = Decimal(live_rate) if live_rate else None
    pricing.live_rate_updated_at = updated_at
    pricing.admin_spread_egp = Decimal(spread)
    db.commit()
    return pricing


def seed_test_user(db, telegram_id=999888):
    user = db.scalar(select(User).where(User.telegram_user_id == telegram_id))
    if not user:
        user = User(
            telegram_user_id=telegram_id,
            first_name="CryptoTester",
            registered_at=datetime.now(UTC),
            last_activity_at=datetime.now(UTC),
        )
        db.add(user)
        db.commit()
    return user


def seed_test_product(db, name="VPN 1 Month", supplier_cost="30.00", customer_price="50.00", manual_usdt=None):
    category = db.scalar(select(Category).where(Category.slug == "crypto-cat"))
    if not category:
        category = Category(slug="crypto-cat", name="Crypto Category")
        db.add(category)
        db.flush()

    prod = Product(
        supplier_product_id=f"p-{datetime.now(UTC).timestamp()}",
        name=name,
        category_id=category.id,
        supplier_cost=Decimal(supplier_cost),
        customer_price=Decimal(customer_price),
        currency="EGP",
        availability=True,
        is_active=True,
        store_visible=True,
        manual_usdt_price=Decimal(manual_usdt) if manual_usdt else None,
    )
    db.add(prod)
    db.commit()
    return prod


def make_dummy_invoice_result(invoice_id=1001, amount=Decimal("2.00"), payload="order:SUB-1"):
    return CryptoInvoiceResult(
        invoice_id=invoice_id,
        status="active",
        hash="hash123",
        asset="USDT",
        amount=amount,
        pay_url=f"https://t.me/CryptoBot?start={invoice_id}",
        bot_invoice_url=f"https://t.me/CryptoBot?start={invoice_id}",
        mini_app_invoice_url=f"https://t.me/CryptoBot/app?startapp={invoice_id}",
        web_app_invoice_url=f"https://t.me/CryptoBot/app?startapp={invoice_id}",
        description="Subzone test invoice",
        payload=payload,
        expiration_date="2026-10-14T05:00:00Z",
        raw={"ok": True, "result": {"invoice_id": invoice_id}},
    )


# ---------------------------------------------------------------------------
# 1. Crypto Pay API Client Tests
# ---------------------------------------------------------------------------

def test_cryptobot_provider_headers_and_network_url(cryptobot_settings):
    provider = CryptoBotProvider(cryptobot_settings)
    assert provider.base_url == "https://testnet-pay.crypt.bot/api/"
    headers = provider._headers()
    assert headers["Crypto-Pay-API-Token"] == "12345:TEST_TOKEN"
    assert headers["Content-Type"] == "application/json"

    mainnet_settings = cryptobot_settings.model_copy(update={"cryptobot_network": "mainnet"})
    mainnet_provider = CryptoBotProvider(mainnet_settings)
    assert mainnet_provider.base_url == "https://pay.crypt.bot/api/"


@patch("httpx.Client.request")
def test_cryptobot_provider_create_invoice_success(mock_request, cryptobot_settings):
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "ok": True,
        "result": {
            "invoice_id": 98765,
            "hash": "abc123hash",
            "currency_type": "crypto",
            "asset": "USDT",
            "amount": "10.50",
            "pay_url": "https://t.me/CryptoBot?start=IVabc123",
            "bot_invoice_url": "https://t.me/CryptoBot?start=IVabc123",
            "mini_app_invoice_url": "https://t.me/CryptoBot/app?startapp=invoice_98765",
            "web_app_invoice_url": "https://t.me/CryptoBot/app?startapp=invoice_98765",
            "status": "active",
            "created_at": "2026-10-14T00:00:00Z",
            "payload": "order:SUB-100",
        },
    }
    mock_request.return_value = mock_response

    provider = CryptoBotProvider(cryptobot_settings)
    inv = provider.create_invoice(
        amount=Decimal("10.50"),
        asset="USDT",
        description="Test Invoice",
        payload="order:SUB-100",
    )

    assert inv.invoice_id == 98765
    assert inv.amount == Decimal("10.50")
    assert inv.asset == "USDT"
    assert inv.status == "active"
    assert inv.pay_url == "https://t.me/CryptoBot?start=IVabc123"

    mock_request.assert_called_once()
    call_args = mock_request.call_args
    assert call_args[1]["json"]["amount"] == "10.50"
    assert call_args[1]["json"]["asset"] == "USDT"
    assert call_args[1]["json"]["payload"] == "order:SUB-100"
    assert call_args[1]["json"]["expires_in"] == 3600


@patch("httpx.Client.request")
def test_cryptobot_provider_get_invoices_and_get_invoice(mock_request, cryptobot_settings):
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "ok": True,
        "result": {
            "items": [
                {
                    "invoice_id": 111,
                    "asset": "USDT",
                    "amount": "5.00",
                    "status": "paid",
                    "pay_url": "https://pay.url",
                    "payload": "order:SUB-111",
                }
            ]
        },
    }
    mock_request.return_value = mock_response

    provider = CryptoBotProvider(cryptobot_settings)
    invoices = provider.get_invoices(invoice_ids=[111])
    assert len(invoices) == 1
    assert invoices[0].invoice_id == 111
    assert invoices[0].status == "paid"

    # Single invoice lookup
    single = provider.get_invoice(111)
    assert single is not None
    assert single.invoice_id == 111


@patch("httpx.Client.request")
def test_cryptobot_provider_api_error_handling(mock_request, cryptobot_settings):
    mock_response = MagicMock()
    mock_response.status_code = 400
    mock_response.json.return_value = {
        "ok": False,
        "error": {"code": 400, "name": "AMOUNT_TOO_SMALL"},
    }
    mock_request.return_value = mock_response

    provider = CryptoBotProvider(cryptobot_settings)
    with pytest.raises(ProviderError) as exc_info:
        provider.create_invoice(amount=Decimal("0.001"), asset="USDT")
    assert "AMOUNT_TOO_SMALL" in str(exc_info.value)


@patch("httpx.Client.request")
def test_cryptobot_provider_timeout_handling(mock_request, cryptobot_settings):
    mock_request.side_effect = httpx.TimeoutException("Connection timed out")
    provider = CryptoBotProvider(cryptobot_settings)
    with pytest.raises(ProviderError) as exc_info:
        provider.create_invoice(amount=Decimal("10.00"), asset="USDT")
    assert "timeout" in str(exc_info.value).lower()


def test_cryptobot_signature_verification(cryptobot_settings):
    provider = CryptoBotProvider(cryptobot_settings)
    raw_body = b'{"update_id":1,"update_type":"invoice_paid","payload":{"invoice_id":123}}'
    token = cryptobot_settings.cryptobot_api_token
    valid_sig = compute_signature(token, raw_body)

    assert provider.verify_webhook_signature(raw_body, valid_sig) is True
    assert provider.verify_webhook_signature(raw_body, "wrong_signature") is False
    assert provider.verify_webhook_signature(raw_body + b"tampered", valid_sig) is False
    assert provider.verify_webhook_signature(raw_body, "") is False


# ---------------------------------------------------------------------------
# 2. Exchange Rate Service Tests
# ---------------------------------------------------------------------------

@patch("httpx.Client.get")
def test_exchange_rate_fetch_success(mock_get, db, cryptobot_settings):
    seed_pricing_settings(db, mode="MANUAL", manual_rate="50.00")
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "base": "USD",
        "date": "2026-10-14",
        "rates": {"EGP": 49.25, "EUR": 0.92},
    }
    mock_get.return_value = mock_response

    svc = ExchangeRateService(db, cryptobot_settings)
    rate = svc.refresh_live_rate(admin_telegram_id=123)

    assert rate == Decimal("49.25")

    # Verify PricingSettings was updated without overwriting manual rate
    row = db.get(PricingSettings, PricingSettings.SINGLETON_ID)
    assert row.live_usd_to_egp_rate == Decimal("49.25")
    assert row.manual_usd_to_egp_rate == Decimal("50.00")
    assert row.live_rate_updated_at is not None


@patch("httpx.Client.get")
def test_exchange_rate_validation_failures(mock_get, db, cryptobot_settings):
    seed_pricing_settings(db, mode="AUTO_LIVE", manual_rate="50.00", live_rate="48.00")
    svc = ExchangeRateService(db, cryptobot_settings)

    # 1. Non-USD base
    mock_get.return_value.status_code = 200
    mock_get.return_value.json.return_value = {"base": "EUR", "rates": {"EGP": 52.00}}
    with pytest.raises(Exception):
        svc.refresh_live_rate()

    # 2. Missing EGP
    mock_get.return_value.json.return_value = {"base": "USD", "rates": {"EUR": 0.92}}
    with pytest.raises(Exception):
        svc.refresh_live_rate()

    # 3. Out-of-bounds rate (e.g. 5.00 < min 10.00)
    mock_get.return_value.json.return_value = {"base": "USD", "rates": {"EGP": 5.00}}
    with pytest.raises(Exception):
        svc.refresh_live_rate()

    # Verify last known live rate was preserved
    row = db.get(PricingSettings, PricingSettings.SINGLETON_ID)
    assert row.live_usd_to_egp_rate == Decimal("48.00")


@patch("httpx.Client.get")
def test_exchange_rate_network_timeout_preserves_rate(mock_get, db, cryptobot_settings):
    initial_time = datetime.now(UTC) - timedelta(minutes=30)
    seed_pricing_settings(db, mode="AUTO_LIVE", manual_rate="50.00", live_rate="49.00", updated_at=initial_time)
    mock_get.side_effect = httpx.TimeoutException("Timeout")

    svc = ExchangeRateService(db, cryptobot_settings)
    with pytest.raises(Exception):
        svc.refresh_live_rate()

    row = db.get(PricingSettings, PricingSettings.SINGLETON_ID)
    assert row.live_usd_to_egp_rate == Decimal("49.00")
    assert row.live_rate_updated_at is not None
    row_time = row.live_rate_updated_at if row.live_rate_updated_at.tzinfo else row.live_rate_updated_at.replace(tzinfo=UTC)
    assert abs((row_time - initial_time).total_seconds()) < 2.0


def test_exchange_rate_modes_and_fail_closed(db, cryptobot_settings):
    pricing_svc = PricingSettingsService(db)

    # MANUAL mode: uses manual rate
    seed_pricing_settings(db, mode="MANUAL", manual_rate="51.50")
    assert pricing_svc.get_effective_fx_rate(cryptobot_settings) == Decimal("51.50")

    # AUTO_LIVE mode: fresh rate + spread
    now = datetime.now(UTC)
    seed_pricing_settings(db, mode="AUTO_LIVE", live_rate="49.00", updated_at=now, spread="1.50")
    assert pricing_svc.get_effective_fx_rate(cryptobot_settings) == Decimal("50.50")

    # AUTO_LIVE mode: stale rate (> 4h) fails closed (returns None)
    stale_time = now - timedelta(hours=5)
    seed_pricing_settings(db, mode="AUTO_LIVE", live_rate="49.00", updated_at=stale_time, spread="1.50")
    assert pricing_svc.get_effective_fx_rate(cryptobot_settings) is None

    # AUTO_LIVE mode: missing live rate fails closed
    seed_pricing_settings(db, mode="AUTO_LIVE", live_rate=None, updated_at=now)
    assert pricing_svc.get_effective_fx_rate(cryptobot_settings) is None


# ---------------------------------------------------------------------------
# 3. Order Checkout & Invoice Creation Tests
# ---------------------------------------------------------------------------

@patch("app.providers.cryptobot.CryptoBotProvider.create_invoice")
def test_order_checkout_cryptobot_egp_conversion(mock_create_inv, db, cryptobot_settings):
    seed_pricing_settings(db, mode="MANUAL", manual_rate="50.00")
    user = seed_test_user(db)
    product = seed_test_product(db, customer_price="105.00")

    mock_create_inv.return_value = make_dummy_invoice_result(5001, amount=Decimal("2.10"), payload="order:SUB-1")

    orders = OrderService(db, cryptobot_settings)
    session = orders.start_checkout(user.telegram_user_id, product.id, quantity=1)
    orders.set_checkout_payment_details(session.id, "cryptobot")
    order = orders.create_order_from_checkout(session.id, None)

    provider = CryptoBotProvider(cryptobot_settings)
    order, payment, pay_url = orders.create_payment_request(order.id, "", provider)

    # Invariants verification:
    # 1. Payment.amount & Payment.currency strictly EGP
    assert payment.amount == Decimal("105.00")
    assert payment.currency == "EGP"
    assert payment.wallet_number_last4 is None

    # 2. Crypto snapshot fields
    assert payment.crypto_amount == Decimal("2.10")
    assert payment.crypto_currency == "USDT"
    assert payment.exchange_rate_snapshot == Decimal("50.00")
    assert payment.rate_source == "MANUAL_PINNED"

    # 3. Provider invocation
    mock_create_inv.assert_called_once()
    assert mock_create_inv.call_args[1]["amount"] == Decimal("2.10")
    assert mock_create_inv.call_args[1]["asset"] == "USDT"
    assert pay_url == "https://t.me/CryptoBot?start=5001"


@patch("app.providers.cryptobot.CryptoBotProvider.create_invoice")
def test_order_checkout_manual_usdt_override(mock_create_inv, db, cryptobot_settings):
    seed_pricing_settings(db, mode="MANUAL", manual_rate="50.00")
    user = seed_test_user(db)
    # EGP price is 200, but manual_usdt_price is set to 3.50 USDT
    product = seed_test_product(db, customer_price="200.00", manual_usdt="3.50")

    mock_create_inv.return_value = make_dummy_invoice_result(5002, amount=Decimal("7.00"), payload="order:SUB-2")

    orders = OrderService(db, cryptobot_settings)
    session = orders.start_checkout(user.telegram_user_id, product.id, quantity=2)
    orders.set_checkout_payment_details(session.id, "cryptobot")
    order = orders.create_order_from_checkout(session.id, None)

    provider = CryptoBotProvider(cryptobot_settings)
    order, payment, pay_url = orders.create_payment_request(order.id, "", provider)

    assert payment.amount == Decimal("400.00")  # EGP preserved
    assert payment.currency == "EGP"
    assert payment.crypto_amount == Decimal("7.00")  # 3.50 * 2
    assert payment.crypto_currency == "USDT"
    assert payment.rate_source == "PRODUCT_USDT_OVERRIDE"


def test_order_checkout_missing_fx_fails_closed(db, cryptobot_settings):
    seed_pricing_settings(db, mode="AUTO_LIVE", live_rate=None)  # missing live rate
    user = seed_test_user(db)
    product = seed_test_product(db, customer_price="100.00")

    orders = OrderService(db, cryptobot_settings)
    session = orders.start_checkout(user.telegram_user_id, product.id, quantity=1)
    orders.set_checkout_payment_details(session.id, "cryptobot")
    order = orders.create_order_from_checkout(session.id, None)

    provider = CryptoBotProvider(cryptobot_settings)
    with pytest.raises(CheckoutError) as exc_info:
        orders.create_payment_request(order.id, "", provider)
    assert "USDT pricing is currently unavailable" in str(exc_info.value)


# ---------------------------------------------------------------------------
# 4. Webhook Processing Tests
# ---------------------------------------------------------------------------

@patch("app.providers.cryptobot.CryptoBotProvider.create_invoice")
def test_webhook_order_fulfillment_pending_atomic(mock_create_inv, db, cryptobot_settings):
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: cryptobot_settings

    try:
        seed_pricing_settings(db, mode="MANUAL", manual_rate="50.00")
        user = seed_test_user(db)
        product = seed_test_product(db, customer_price="100.00")

        mock_create_inv.return_value = make_dummy_invoice_result(7777, amount=Decimal("2.00"), payload="order:SUB-777")

        orders = OrderService(db, cryptobot_settings)
        session = orders.start_checkout(user.telegram_user_id, product.id, quantity=1)
        orders.set_checkout_payment_details(session.id, "cryptobot")
        order = orders.create_order_from_checkout(session.id, None)
        provider = CryptoBotProvider(cryptobot_settings)
        order, payment, _ = orders.create_payment_request(order.id, "", provider)

        client = TestClient(app)

        # 1. Invalid signature rejected with 401
        webhook_payload = {
            "update_id": 1,
            "update_type": "invoice_paid",
            "request_date": "2026-10-14T00:00:00Z",
            "payload": {
                "invoice_id": 7777,
                "hash": "h7",
                "currency_type": "crypto",
                "asset": "USDT",
                "amount": "2.00",
                "status": "paid",
                "payload": f"order:{order.internal_order_id}",
                "paid_at": "2026-10-14T00:05:00Z",
            },
        }
        raw_body = json.dumps(webhook_payload).encode("utf-8")
        resp_invalid = client.post(
            "/api/v1/webhooks/cryptobot",
            content=raw_body,
            headers={"crypto-pay-api-signature": "bad_sig", "Content-Type": "application/json"},
        )
        assert resp_invalid.status_code == 401

        # 2. Valid signature accepted -> order transitions to FULFILLMENT_PENDING
        valid_sig = compute_signature(cryptobot_settings.cryptobot_api_token, raw_body)
        resp_valid = client.post(
            "/api/v1/webhooks/cryptobot",
            content=raw_body,
            headers={"crypto-pay-api-signature": valid_sig, "Content-Type": "application/json"},
        )
        assert resp_valid.status_code == 200
        assert resp_valid.json()["ok"] is True

        # Verify order state in DB
        db.refresh(order)
        db.refresh(payment)
        assert order.status == OrderStatus.FULFILLMENT_PENDING.value
        assert payment.status == "COMPLETED"
        assert payment.provider_status == "paid"

        # PaymentEvent recorded
        events = list(db.scalars(select(PaymentEvent).where(PaymentEvent.payment_id == payment.id)))
        assert len(events) >= 1
        assert any(e.event_type == "PAID" for e in events)

        # 3. Duplicate delivery is idempotent
        resp_dup = client.post(
            "/api/v1/webhooks/cryptobot",
            content=raw_body,
            headers={"crypto-pay-api-signature": valid_sig, "Content-Type": "application/json"},
        )
        assert resp_dup.status_code == 200
        assert resp_dup.json()["ok"] is True
        assert resp_dup.json()["duplicate"] is True
    finally:
        app.dependency_overrides.clear()


@patch("app.providers.cryptobot.CryptoBotProvider.create_invoice")
def test_webhook_wrong_amount_or_asset_rejected(mock_create_inv, db, cryptobot_settings):
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: cryptobot_settings

    try:
        seed_pricing_settings(db, mode="MANUAL", manual_rate="50.00")
        user = seed_test_user(db)
        product = seed_test_product(db, customer_price="100.00")

        mock_create_inv.return_value = make_dummy_invoice_result(8888, amount=Decimal("2.00"), payload="order:SUB-888")

        orders = OrderService(db, cryptobot_settings)
        session = orders.start_checkout(user.telegram_user_id, product.id, quantity=1)
        orders.set_checkout_payment_details(session.id, "cryptobot")
        order = orders.create_order_from_checkout(session.id, None)
        provider = CryptoBotProvider(cryptobot_settings)
        order, payment, _ = orders.create_payment_request(order.id, "", provider)

        client = TestClient(app)

        # Webhook claims paid only 1.00 USDT (expected 2.00)
        payload_bad_amount = {
            "update_id": 2,
            "update_type": "invoice_paid",
            "payload": {
                "invoice_id": 8888,
                "asset": "USDT",
                "amount": "1.00",
                "status": "paid",
                "payload": f"order:{order.internal_order_id}",
            },
        }
        raw = json.dumps(payload_bad_amount).encode("utf-8")
        sig = compute_signature(cryptobot_settings.cryptobot_api_token, raw)

        resp = client.post(
            "/api/v1/webhooks/cryptobot",
            content=raw,
            headers={"crypto-pay-api-signature": sig, "Content-Type": "application/json"},
        )
        assert resp.status_code == 400

        db.refresh(order)
        db.refresh(payment)
        assert order.status != OrderStatus.FULFILLMENT_PENDING.value
        assert payment.status == "FAILED"
    finally:
        app.dependency_overrides.clear()


@patch("app.providers.cryptobot.CryptoBotProvider.create_invoice")
def test_webhook_cancelled_order_late_payment(mock_create_inv, db, cryptobot_settings):
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: cryptobot_settings

    try:
        seed_pricing_settings(db, mode="MANUAL", manual_rate="50.00")
        user = seed_test_user(db)
        product = seed_test_product(db, customer_price="100.00")

        mock_create_inv.return_value = make_dummy_invoice_result(9999, amount=Decimal("2.00"), payload="order:SUB-999")

        orders = OrderService(db, cryptobot_settings)
        session = orders.start_checkout(user.telegram_user_id, product.id, quantity=1)
        orders.set_checkout_payment_details(session.id, "cryptobot")
        order = orders.create_order_from_checkout(session.id, None)
        provider = CryptoBotProvider(cryptobot_settings)
        order, payment, _ = orders.create_payment_request(order.id, "", provider)

        # Admin/system cancelled the order
        order.status = OrderStatus.CANCELLED.value
        db.commit()

        client = TestClient(app)
        webhook_data = {
            "update_id": 3,
            "update_type": "invoice_paid",
            "payload": {
                "invoice_id": 9999,
                "asset": "USDT",
                "amount": "2.00",
                "status": "paid",
                "payload": f"order:{order.internal_order_id}",
            },
        }
        raw = json.dumps(webhook_data).encode("utf-8")
        sig = compute_signature(cryptobot_settings.cryptobot_api_token, raw)

        resp = client.post(
            "/api/v1/webhooks/cryptobot",
            content=raw,
            headers={"crypto-pay-api-signature": sig, "Content-Type": "application/json"},
        )
        assert resp.status_code == 200

        db.refresh(order)
        # Order must remain CANCELLED — never fulfill late payments automatically!
        assert order.status == OrderStatus.CANCELLED.value

        # PaymentEvent recorded for late payment
        events = list(db.scalars(select(PaymentEvent).where(PaymentEvent.payment_id == payment.id)))
        assert any(e.event_type == "LATE_PAYMENT_ON_CANCELLED_ORDER" for e in events)
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 5. Wallet Deposit & Idempotency Tests
# ---------------------------------------------------------------------------

@patch("app.providers.cryptobot.CryptoBotProvider.create_invoice")
def test_wallet_deposit_creation_and_webhook_credit(mock_create_inv, db, cryptobot_settings):
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: cryptobot_settings

    try:
        seed_pricing_settings(db, mode="MANUAL", manual_rate="50.00")
        user = seed_test_user(db, telegram_id=333222)
        wallet = db.scalar(select(UserWallet).where(UserWallet.customer_id == user.id, UserWallet.currency == "EGP"))
        if not wallet:
            wallet = UserWallet(customer_id=user.id, currency="EGP", balance=Decimal("0.00"), locked_balance=Decimal("0.00"))
            db.add(wallet)
            db.commit()

        mock_create_inv.return_value = make_dummy_invoice_result(6001, amount=Decimal("2.00"), payload="deposit:DEP-100")

        dep_svc = DepositService(db, cryptobot_settings)
        provider = CryptoBotProvider(cryptobot_settings)

        deposit, pay_url = dep_svc.create_deposit_request(
            customer_id=user.id,
            amount=Decimal("100.00"),
            wallet_method="cryptobot",
            wallet_number="",
            client_idempotency_key="key-dep-1",
            provider=provider,
        )

        # Invariants verification
        assert deposit.amount == Decimal("100.00")
        assert deposit.currency == "EGP"
        assert deposit.crypto_amount == Decimal("2.00")
        assert deposit.crypto_currency == "USDT"
        assert deposit.exchange_rate_snapshot == Decimal("50.00")
        assert deposit.wallet_number_last4 is None

        # Process Webhook
        client = TestClient(app)
        webhook_data = {
            "update_id": 4,
            "update_type": "invoice_paid",
            "payload": {
                "invoice_id": 6001,
                "asset": "USDT",
                "amount": "2.00",
                "status": "paid",
                "payload": f"deposit:{deposit.internal_deposit_id}",
            },
        }
        raw = json.dumps(webhook_data).encode("utf-8")
        sig = compute_signature(cryptobot_settings.cryptobot_api_token, raw)

        resp = client.post(
            "/api/v1/webhooks/cryptobot",
            content=raw,
            headers={"crypto-pay-api-signature": sig, "Content-Type": "application/json"},
        )
        assert resp.status_code == 200

        # User wallet credited exactly 100.00 EGP
        db.refresh(wallet)
        db.refresh(deposit)
        assert deposit.status == "COMPLETED"
        assert wallet.balance == Decimal("100.00")

        # Duplicate delivery does NOT credit wallet twice
        resp_dup = client.post(
            "/api/v1/webhooks/cryptobot",
            content=raw,
            headers={"crypto-pay-api-signature": sig, "Content-Type": "application/json"},
        )
        assert resp_dup.status_code == 200
        db.refresh(wallet)
        assert wallet.balance == Decimal("100.00")
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 6. Admin Pricing API & Product Override Tests
# ---------------------------------------------------------------------------

def test_admin_pricing_settings_api(db, cryptobot_settings):
    seed_pricing_settings(db, mode="MANUAL", manual_rate="48.50")
    admin = AdminUser(username="testadmin", password_hash="hash", is_active=True)
    db.add(admin)
    db.commit()

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: cryptobot_settings
    app.dependency_overrides[get_current_admin] = lambda: admin
    client = TestClient(app)

    try:
        # 1. GET /settings
        r_get = client.get("/api/v1/admin/pricing/settings")
        assert r_get.status_code == 200
        data = r_get.json()
        assert Decimal(str(data["manual_usd_to_egp_rate"])) == Decimal("48.50")
        assert data["rate_mode"] == "MANUAL"

        # 2. PATCH /settings (update manual rate and spread)
        r_patch = client.patch(
            "/api/v1/admin/pricing/settings",
            json={
                "manual_usd_to_egp_rate": 52.00,
                "rate_mode": "MANUAL",
                "admin_spread_egp": 1.25,
            },
        )
        assert r_patch.status_code == 200
        patch_data = r_patch.json()
        assert Decimal(str(patch_data["manual_usd_to_egp_rate"])) == Decimal("52.00")
        assert Decimal(str(patch_data["admin_spread_egp"])) == Decimal("1.25")

        # 3. Product price override with manual_usdt_price
        product = seed_test_product(db, customer_price="80.00")
        r_override = client.patch(
            f"/api/v1/admin/pricing/products/{product.id}",
            json={"manual_usdt_price": 2.50},
        )
        assert r_override.status_code == 200
        assert Decimal(str(r_override.json()["manual_usdt_price"])) == Decimal("2.50")

        # Clear manual_usdt_price
        r_clear = client.patch(
            f"/api/v1/admin/pricing/products/{product.id}",
            json={"clear_manual_usdt_price": True},
        )
        assert r_clear.status_code == 200
        assert r_clear.json()["manual_usdt_price"] is None

    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 7. Customer API Tests (Checkout & Deposits)
# ---------------------------------------------------------------------------

def test_customer_checkout_cryptobot_api(db, cryptobot_settings):
    seed_pricing_settings(db, mode="MANUAL", manual_rate="50.00")
    user = seed_test_user(db, telegram_id=888111)
    product = seed_test_product(db, customer_price="100.00")

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: cryptobot_settings
    app.dependency_overrides[get_current_customer] = lambda: user
    client = TestClient(app)

    try:
        with patch.object(
            CryptoBotProvider,
            "create_invoice",
            return_value=CryptoInvoiceResult(
                invoice_id=991122,
                status="active",
                pay_url="https://t.me/CryptoBot?start=IVapi123",
                amount=Decimal("2.00"),
                asset="USDT",
            ),
        ):
            resp = client.post(
                "/api/v1/market/checkout",
                json={
                    "product_id": product.id,
                    "quantity": 1,
                    "wallet_method": "cryptobot",
                },
            )
            assert resp.status_code == 200, resp.text
            data = resp.json()
            assert data["wallet_method"] == "cryptobot"
            assert Decimal(str(data["customer_amount"])) == Decimal("100.00")
            assert data["currency"] == "EGP"
            assert data["pay_url"] == "https://t.me/CryptoBot?start=IVapi123"
            assert Decimal(str(data["crypto_amount"])) == Decimal("2.00")
            assert data["crypto_currency"] == "USDT"

            # Check DB payment record
            order_id = data["order_id"]
            order = db.get(Order, order_id)
            assert order.status == "PAYMENT_PENDING"
            assert order.payment is not None
            assert order.payment.wallet_method == "cryptobot"
            assert order.payment.amount == Decimal("100.00")
            assert order.payment.currency == "EGP"
            assert order.payment.crypto_amount == Decimal("2.00")
            assert order.payment.crypto_currency == "USDT"
            assert order.payment.status == "PENDING"
    finally:
        app.dependency_overrides.clear()


def test_customer_deposit_cryptobot_api(db, cryptobot_settings):
    seed_pricing_settings(db, mode="MANUAL", manual_rate="50.00")
    user = seed_test_user(db, telegram_id=888222)
    wallet = db.scalar(select(UserWallet).where(UserWallet.customer_id == user.id))
    if not wallet:
        wallet = UserWallet(customer_id=user.id, currency="EGP", balance=Decimal("0.00"))
        db.add(wallet)
        db.commit()

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: cryptobot_settings
    app.dependency_overrides[get_current_customer] = lambda: user
    client = TestClient(app)

    try:
        with patch.object(
            CryptoBotProvider,
            "create_invoice",
            return_value=CryptoInvoiceResult(
                invoice_id=993344,
                status="active",
                pay_url="https://t.me/CryptoBot?start=IVdepapi123",
                amount=Decimal("3.00"),
                asset="USDT",
            ),
        ):
            resp = client.post(
                "/api/v1/market/me/wallet/deposits",
                json={
                    "amount": 150.00,
                    "wallet_method": "cryptobot",
                    "idempotency_key": "cust-dep-test-1",
                },
            )
            assert resp.status_code == 201, resp.text
            data = resp.json()
            assert data["wallet_method"] == "cryptobot"
            assert Decimal(str(data["amount"])) == Decimal("150.00")
            assert data["currency"] == "EGP"
            assert Decimal(str(data["deposit_amount_crypto"])) == Decimal("3.00")
            assert data["crypto_asset"] == "USDT"

            # Check DB deposit
            dep_id = data["id"]
            deposit = db.get(WalletDeposit, dep_id)
            assert deposit is not None
            assert deposit.wallet_method == "cryptobot"
            assert deposit.amount == Decimal("150.00")
            assert deposit.currency == "EGP"
            assert deposit.deposit_amount_crypto == Decimal("3.00")
            assert deposit.crypto_asset == "USDT"
            assert deposit.status == "PENDING"
            assert deposit.wallet_number_last4 is None
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 8. Telegram Bot UI & Callback Flow Tests
# ---------------------------------------------------------------------------

class FakeTelegramClient:
    def __init__(self):
        self.sent_messages = []

    def send_message(self, chat_id, text, reply_markup=None, **kwargs):
        self.sent_messages.append({
            "chat_id": chat_id,
            "text": text,
            "reply_markup": reply_markup,
            "kwargs": kwargs,
        })
        return {"ok": True, "result": {"message_id": len(self.sent_messages)}}

    def edit_message_text(self, text, chat_id=None, message_id=None, reply_markup=None, **kwargs):
        self.sent_messages.append({
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
            "reply_markup": reply_markup,
            "kwargs": kwargs,
        })
        return {"ok": True, "result": {"message_id": message_id}}


def test_telegram_customer_checkout_cryptobot_button(db, cryptobot_settings):
    from app.telegram import TelegramBot

    seed_pricing_settings(db, mode="MANUAL", manual_rate="50.00")
    user = seed_test_user(db, telegram_id=777111)
    product = seed_test_product(db, customer_price="100.00")

    session = CheckoutSession(
        id="tg-session-test-cb",
        telegram_user_id=user.telegram_user_id,
        product_id=product.id,
        quantity=1,
        state="ACTIVE",
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
    )
    db.add(session)
    db.commit()

    bot = TelegramBot.__new__(TelegramBot)
    bot.settings = cryptobot_settings
    fake_client = FakeTelegramClient()
    bot.client = fake_client

    bot._choose_wallet(chat_id=user.telegram_user_id, session_id=session.id, db=db)

    assert len(fake_client.sent_messages) == 1
    msg = fake_client.sent_messages[0]
    markup = msg["reply_markup"]
    assert markup is not None
    # Check that one of the buttons has callback_data for cryptobot
    button_callbacks = [
        btn.get("callback_data")
        for row in markup.get("inline_keyboard", [])
        for btn in row
    ]
    expected_cb = f"wallet:{session.id}:cryptobot"
    assert expected_cb in button_callbacks


def test_telegram_customer_deposit_cryptobot_flow(db, cryptobot_settings):
    from app.telegram import TelegramBot

    seed_pricing_settings(db, mode="MANUAL", manual_rate="50.00")
    user = seed_test_user(db, telegram_id=777222)
    wallet = db.scalar(select(UserWallet).where(UserWallet.customer_id == user.id))
    if not wallet:
        wallet = UserWallet(customer_id=user.id, currency="EGP", balance=Decimal("0.00"))
        db.add(wallet)
        db.commit()

    bot = TelegramBot.__new__(TelegramBot)
    bot.settings = cryptobot_settings
    fake_client = FakeTelegramClient()
    bot.client = fake_client
    bot._user_states = {}

    # 1. Method picker includes CryptoBot
    bot._show_deposit_method_picker(
        chat_id=user.telegram_user_id,
        amount=Decimal("100.00"),
        uid=user.telegram_user_id,
        user={"id": user.telegram_user_id},
        db=db,
    )
    assert len(fake_client.sent_messages) == 1
    msg1 = fake_client.sent_messages[0]
    callbacks = [
        btn.get("callback_data")
        for row in msg1["reply_markup"].get("inline_keyboard", [])
        for btn in row
    ]
    assert "wallet:dep_method:cryptobot:100.00" in callbacks

    # 2. Selecting CryptoBot creates invoice & sends payment message
    with patch.object(
        CryptoBotProvider,
        "create_invoice",
        return_value=CryptoInvoiceResult(
            invoice_id=995566,
            status="active",
            pay_url="https://t.me/CryptoBot?start=IVtgdep123",
            amount=Decimal("2.00"),
            asset="USDT",
        ),
    ):
        bot._handle_wallet_deposit_method(
            chat_id=user.telegram_user_id,
            db=db,
            user={"id": user.telegram_user_id},
            data_val="cryptobot:100.00",
        )

    assert len(fake_client.sent_messages) == 2
    msg2 = fake_client.sent_messages[1]
    assert "CryptoBot" in msg2["text"]
    # Check that the button has the pay_url
    url_buttons = [
        btn.get("url")
        for row in msg2["reply_markup"].get("inline_keyboard", [])
        for btn in row
        if btn.get("url")
    ]
    assert "https://t.me/CryptoBot?start=IVtgdep123" in url_buttons

    # Verify DB deposit
    dep = db.scalar(
        select(WalletDeposit)
        .where(WalletDeposit.customer_id == user.id)
        .order_by(WalletDeposit.id.desc())
    )
    assert dep is not None
    assert dep.wallet_method == "cryptobot"
    assert dep.amount == Decimal("100.00")
    assert dep.deposit_amount_crypto == Decimal("2.00")
    assert dep.crypto_asset == "USDT"
    assert dep.status == "PENDING"


# ---------------------------------------------------------------------------
# 9. Security Audit & Concrete Defect Regression Tests
# ---------------------------------------------------------------------------

def seed_order_with_payment(db, cryptobot_settings, order_ref="ORD-1", crypto_amount="2.00", gateway_ref="11111"):
    seed_pricing_settings(db, mode="MANUAL", manual_rate="50.00")
    user = seed_test_user(db)
    product = seed_test_product(db, customer_price="100.00")
    orders = OrderService(db, cryptobot_settings)
    session = orders.start_checkout(user.telegram_user_id, product.id, quantity=1)
    orders.set_checkout_payment_details(session.id, "cryptobot")
    order = orders.create_order_from_checkout(session.id, None)
    payment = order.payment
    payment.crypto_amount = Decimal(str(crypto_amount))
    payment.crypto_currency = "USDT"
    payment.gateway_transaction_id = str(gateway_ref)
    payment.gateway_reference = str(gateway_ref)
    payment.status = "PENDING"
    order.status = "PAYMENT_PENDING"
    db.commit()
    return order, payment


def test_server_side_killswitch_checkout_and_deposit_blocks(db, cryptobot_settings):
    """When cryptobot_enabled is False, backend rejects checkout and deposit creation."""
    cryptobot_settings.cryptobot_enabled = False
    user = seed_test_user(db, telegram_id=888333)
    product = seed_test_product(db, customer_price="100.00")
    seed_pricing_settings(db, mode="MANUAL", manual_rate="50.00")

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: cryptobot_settings
    app.dependency_overrides[get_current_customer] = lambda: user
    client = TestClient(app)

    try:
        # 1. Customer Checkout API fails
        resp = client.post(
            "/api/v1/market/checkout",
            json={"product_id": product.id, "quantity": 1, "wallet_method": "cryptobot"},
        )
        assert resp.status_code == 400
        assert "disabled" in resp.json()["detail"].lower()

        # 2. Customer Deposit API fails
        resp = client.post(
            "/api/v1/market/me/wallet/deposits",
            json={"amount": 100.0, "wallet_method": "cryptobot", "idempotency_key": "killswitch-dep"},
        )
        assert resp.status_code == 400
        assert "disabled" in resp.json()["detail"].lower()
    finally:
        app.dependency_overrides.clear()
        cryptobot_settings.cryptobot_enabled = True


def test_webhook_invoice_id_mismatch_rejected(db, cryptobot_settings):
    """Webhook with invoice_id different from payment.gateway_reference is rejected."""
    order, payment = seed_order_with_payment(
        db,
        cryptobot_settings,
        order_ref="ORD-MISMATCH-1",
        crypto_amount="2.00",
        gateway_ref="11111",
    )
    provider = CryptoBotProvider(cryptobot_settings)

    # Webhook claims invoice_id=99999 for order ORD-MISMATCH-1
    body_data = {
        "update_id": 771,
        "update_type": "invoice_paid",
        "payload": {
            "invoice_id": 99999,
            "status": "paid",
            "asset": "USDT",
            "amount": "2.00",
            "payload": f"order:{order.internal_order_id}",
        },
    }
    raw = json.dumps(body_data).encode("utf-8")
    secret = hashlib.sha256(cryptobot_settings.cryptobot_api_token.encode("utf-8")).digest()
    sig = hmac.new(secret, raw, hashlib.sha256).hexdigest()

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: cryptobot_settings
    client = TestClient(app)

    try:
        resp = client.post(
            "/api/v1/webhooks/cryptobot",
            content=raw,
            headers={
                "crypto-pay-api-signature": sig,
                "Content-Type": "application/json",
            },
        )
        assert resp.status_code == 400
        assert "Invoice ID mismatch" in resp.json()["detail"]

        # Assert no fulfillment or payment completion occurred
        db.refresh(order)
        db.refresh(payment)
        assert order.status != OrderStatus.FULFILLMENT_PENDING.value
        assert payment.status == "PENDING"
    finally:
        app.dependency_overrides.clear()


def test_webhook_anti_poisoning_recovery(db, cryptobot_settings):
    """Failed webhook (amount mismatch) does NOT poison idempotency, allowing subsequent correct delivery."""
    order, payment = seed_order_with_payment(
        db,
        cryptobot_settings,
        order_ref="ORD-RECOVER-1",
        crypto_amount="2.00",
        gateway_ref="55555",
    )
    secret = hashlib.sha256(cryptobot_settings.cryptobot_api_token.encode("utf-8")).digest()

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: cryptobot_settings
    client = TestClient(app)

    try:
        # Step 1: Webhook with wrong amount (1.00 USDT instead of 2.00 USDT)
        bad_body = {
            "update_id": 881,
            "update_type": "invoice_paid",
            "payload": {
                "invoice_id": 55555,
                "status": "paid",
                "asset": "USDT",
                "amount": "1.00",
                "payload": f"order:{order.internal_order_id}",
            },
        }
        bad_raw = json.dumps(bad_body).encode("utf-8")
        bad_sig = hmac.new(secret, bad_raw, hashlib.sha256).hexdigest()

        resp = client.post(
            "/api/v1/webhooks/cryptobot",
            content=bad_raw,
            headers={
                "crypto-pay-api-signature": bad_sig,
                "Content-Type": "application/json",
            },
        )
        assert resp.status_code == 400
        assert "mismatch" in resp.json()["detail"].lower()

        # Verify event was recorded but processed_at is None (not poisoned)
        event = db.scalar(
            select(PaymentEvent).where(PaymentEvent.event_id == "cryptobot_55555_881")
        )
        assert event is not None
        assert event.status == "FAILED_AMOUNT_MISMATCH"
        assert event.processed_at is None

        # Step 2: Corrected webhook arrives with update_id 882 and 2.00 USDT
        good_body = {
            "update_id": 882,
            "update_type": "invoice_paid",
            "payload": {
                "invoice_id": 55555,
                "status": "paid",
                "asset": "USDT",
                "amount": "2.00",
                "payload": f"order:{order.internal_order_id}",
            },
        }
        good_raw = json.dumps(good_body).encode("utf-8")
        good_sig = hmac.new(secret, good_raw, hashlib.sha256).hexdigest()

        resp = client.post(
            "/api/v1/webhooks/cryptobot",
            content=good_raw,
            headers={
                "crypto-pay-api-signature": good_sig,
                "Content-Type": "application/json",
            },
        )
        assert resp.status_code == 200
        assert resp.json()["ok"] is True

        db.refresh(order)
        db.refresh(payment)
        assert order.status == OrderStatus.FULFILLMENT_PENDING.value
        assert payment.status == "COMPLETED"
    finally:
        app.dependency_overrides.clear()


def test_cannot_initiate_payment_on_terminal_order(db, cryptobot_settings):
    """Payment initiation on a CANCELLED or FAILED order is blocked."""
    order, payment = seed_order_with_payment(
        db,
        cryptobot_settings,
        order_ref="ORD-TERMINAL-BLOCKED-1",
        crypto_amount="2.00",
        gateway_ref="",
    )
    order.status = OrderStatus.CANCELLED.value
    db.commit()

    order_svc = OrderService(db, cryptobot_settings)
    provider = CryptoBotProvider(cryptobot_settings)

    with pytest.raises(CheckoutError, match="Cannot initiate payment for order in status"):
        order_svc.create_payment_request(order.id, "01000000000", provider)


def test_customer_order_detail_cryptobot_fields(db, cryptobot_settings):
    """Verify customer order list and order detail APIs expose crypto amounts, exchange rate, and pay_url."""
    seed_pricing_settings(db, mode="MANUAL", manual_rate="50.00")
    user = seed_test_user(db, telegram_id=888555)
    order, payment = seed_order_with_payment(
        db,
        cryptobot_settings,
        order_ref="ORD-DETAIL-CRYPTO-1",
        crypto_amount="4.50",
        gateway_ref="778899",
    )
    order.user_id = user.id
    payment.exchange_rate_snapshot = Decimal("50.00")
    payment.raw_response = {
        "invoice_id": 778899,
        "bot_invoice_url": "https://t.me/CryptoBot?start=IVdetail778899",
    }
    db.commit()

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: cryptobot_settings
    app.dependency_overrides[get_current_customer] = lambda: user
    client = TestClient(app)

    try:
        # 1. Orders summary list
        res_list = client.get("/api/v1/market/orders")
        assert res_list.status_code == 200
        items = res_list.json()
        matching = [i for i in items if i["id"] == order.id]
        assert len(matching) == 1
        assert Decimal(str(matching[0]["crypto_amount"])) == Decimal("4.50")
        assert matching[0]["crypto_currency"] == "USDT"
        assert Decimal(str(matching[0]["exchange_rate_snapshot"])) == Decimal("50.00")

        # 2. Order detail
        res_detail = client.get(f"/api/v1/market/orders/{order.id}")
        assert res_detail.status_code == 200
        detail = res_detail.json()
        assert Decimal(str(detail["crypto_amount"])) == Decimal("4.50")
        assert detail["crypto_currency"] == "USDT"
        assert Decimal(str(detail["exchange_rate_snapshot"])) == Decimal("50.00")
        assert detail["pay_url"] == "https://t.me/CryptoBot?start=IVdetail778899"
        assert "CryptoBot" in detail["payment_instructions"]
        assert "4.5" in detail["payment_instructions"]
    finally:
        app.dependency_overrides.clear()


def test_order_checkout_manual_usdt_with_discount(db, cryptobot_settings):
    """When a manual_usdt_price is configured and an order receives a discount, crypto_amount is proportionally discounted."""
    seed_pricing_settings(db, mode="MANUAL", manual_rate="50.00")
    prod = seed_test_product(db, customer_price="100.00", manual_usdt="10.00")
    user = seed_test_user(db, telegram_id=888666)

    order = Order(
        internal_order_id="ORD-DISCOUNT-USDT-1",
        user_id=user.id,
        product_id=prod.id,
        quantity=1,
        status=OrderStatus.PENDING_PAYMENT.value,
        customer_price=Decimal("100.00"),
        customer_amount=Decimal("80.00"),  # 20% discount applied
        original_amount=Decimal("100.00"),
        discount_amount=Decimal("20.00"),
        supplier_cost=Decimal("50.00"),
        payment_fee=Decimal("0.00"),
        risk_reserve=Decimal("0.00"),
        gross_profit=Decimal("30.00"),
        net_profit=Decimal("30.00"),
        currency="EGP",
    )
    db.add(order)
    db.flush()
    payment = Payment(
        order_id=order.id,
        idempotency_key=order.internal_order_id,
        amount=order.customer_amount,
        currency="EGP",
        wallet_method="cryptobot",
        status="PENDING",
    )
    db.add(payment)
    db.commit()

    order_svc = OrderService(db, cryptobot_settings)
    provider = CryptoBotProvider(cryptobot_settings)

    with patch.object(
        CryptoBotProvider,
        "create_invoice",
        return_value=CryptoInvoiceResult(
            invoice_id=992233,
            status="active",
            pay_url="https://t.me/CryptoBot?start=IVdiscount",
            amount=Decimal("8.00"),
            asset="USDT",
        ),
    ):
        ord_res, pay_res, pay_url = order_svc.create_payment_request(order.id, "", provider)
        # Base manual was 10.00 USDT. With 20% discount, crypto_amount must be 8.00 USDT
        assert pay_res.crypto_amount == Decimal("8.00")
        assert pay_res.crypto_currency == "USDT"
        assert pay_res.rate_source == "PRODUCT_USDT_OVERRIDE"






def test_webhook_missing_expected_crypto_amount_rejected(db, cryptobot_settings):
    """A payment with no stored expected crypto amount must fail closed, not accept any paid amount."""
    order, payment = seed_order_with_payment(db, cryptobot_settings, order_ref="ORD-NOAMT", gateway_ref="33333")
    payment.crypto_amount = None
    db.commit()

    raw = json.dumps({
        "update_id": 880,
        "update_type": "invoice_paid",
        "payload": {"invoice_id": 33333, "status": "paid", "asset": "USDT", "amount": "0.01",
                    "payload": f"order:{order.internal_order_id}"},
    }).encode("utf-8")
    secret = hashlib.sha256(cryptobot_settings.cryptobot_api_token.encode("utf-8")).digest()
    sig = hmac.new(secret, raw, hashlib.sha256).hexdigest()

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: cryptobot_settings
    try:
        resp = TestClient(app).post(
            "/api/v1/webhooks/cryptobot", content=raw,
            headers={"crypto-pay-api-signature": sig, "Content-Type": "application/json"},
        )
        assert resp.status_code == 400
        db.refresh(order)
        assert order.status != OrderStatus.FULFILLMENT_PENDING.value
    finally:
        app.dependency_overrides.clear()
