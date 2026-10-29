from __future__ import annotations

import hashlib
import hmac
import json
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from app.models import Category, Payment, Product, User
from app.providers.base import PaymentCreateResult, PaymentStatusResult
from app.providers.payment_gateway import Sha7nawyPaymentProvider
from app.services.fulfillment import FulfillmentService
from app.services.orders import OrderService
from app.services.payments import PaymentService, PaymentWebhookError


def _make_hmac(body: bytes, secret: str) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def seed_payment(db, settings, amount="20.00", ref="SH-V2-001", tx_id="tx-v2-1"):
    import datetime as dt
    user = User(
        telegram_user_id=7001,
        first_name="V2Tester",
        registered_at=dt.datetime.now(dt.UTC),
        last_activity_at=dt.datetime.now(dt.UTC),
    )
    category = Category(slug="v2-apps", name="V2Apps")
    product = Product(
        supplier_product_id="v2-p1",
        name="V2 Product",
        category=category,
        supplier_cost=Decimal("5"),
        customer_price=Decimal(amount),
        currency="EGP",
        availability=True,
        is_active=True,
    )
    db.add_all([user, category, product])
    db.commit()

    class _FakeProv:
        def create_payment(self, **kwargs):
            return PaymentCreateResult(tx_id, ref, "pending", kwargs["amount"], "ok", {})

        def get_payment_status(self, *, reference):
            return PaymentStatusResult(tx_id, reference, "completed", Decimal(amount), {})

        def confirm_payment(self, **kwargs):
            return PaymentStatusResult(tx_id, ref, "pending", Decimal(amount), {})

    orders = OrderService(db, settings)
    session = orders.start_checkout(user.telegram_user_id, product.id)
    orders.set_checkout_payment_details(session.id, "vf_cash")
    order = orders.create_order_from_checkout(session.id, "01012345678")
    order, payment, _ = orders.create_payment_request(order.id, "01012345678", _FakeProv())
    db.refresh(payment)
    db.refresh(order)
    return order, payment


class FakeSupplier:
    def __init__(self):
        self.create_calls = 0

    def create_order(self, product_id, quantity, idempotency_key, **kwargs):
        self.create_calls += 1
        from app.providers.base import SupplierOrderResult
        return SupplierOrderResult("sup-1", "completed", {"code": "DELIVERED"}, {})

    def get_order(self, order_id):
        from app.providers.base import SupplierOrderResult
        return SupplierOrderResult(order_id, "completed", {"code": "DELIVERED"}, {})


def _fake_provider(amount="20.00", status="completed"):
    class _P:
        def get_payment_status(self, *, reference):
            return PaymentStatusResult("tx-v2-1", reference, status, Decimal(amount), {})

        def create_payment(self, **kw):
            return PaymentCreateResult("tx-v2-1", "SH-V2-001", "pending", kw["amount"], "ok", {})

        def confirm_payment(self, **kw):
            return PaymentStatusResult("tx-v2-1", "SH-V2-001", "pending", Decimal(amount), {})

    return _P()


# ==========================================================================
# Provider adapter unit tests
# ==========================================================================

class TestV2ProviderAdapter:

    def _make_provider(self, monkeypatch):
        settings = MagicMock()
        settings.payment_gateway_base_url = "https://gate.sha7nawy.com"
        settings.payment_gateway_public_key = "pub-key"
        settings.payment_gateway_secret_key = "sec-key"
        return Sha7nawyPaymentProvider(settings)

    def _mock_request(self, monkeypatch, provider, response_body):
        calls = []

        def fake_request(method, url, **kwargs):
            calls.append({"method": method, "url": url, "json": kwargs.get("json")})
            mock = MagicMock()
            mock.status_code = 200
            mock.raise_for_status = lambda: None
            mock.json.return_value = response_body
            return mock

        monkeypatch.setattr(provider.client, "request", fake_request)
        return calls

    def test_v2_create_payment_sends_order_id(self, monkeypatch):
        """create_payment must include order_id in body and call /api/v2/payment/create."""
        provider = self._make_provider(monkeypatch)
        calls = self._mock_request(
            monkeypatch, provider,
            {"status": True, "data": {"reference": "SH-NEW-001", "id": 999, "status": "pending", "amount": 20}},
        )
        result = provider.create_payment(
            order_id="SUBZ-20260923-ABCD1234",
            wallet_number="01012345678",
            amount=Decimal("20"),
            method="vf_cash",
            customer_name="7001",
            description="Subzone order SUBZ-20260923-ABCD1234",
            webhook_url="https://example.com/webhooks/payment",
        )
        assert len(calls) == 1
        assert "/api/v2/payment/create" in calls[0]["url"]
        body = calls[0]["json"]
        assert body["order_id"] == "SUBZ-20260923-ABCD1234"
        assert body["customer_name"] == "7001"
        assert "client" not in body
        assert "details" not in body
        assert result.reference == "SH-NEW-001"

    def test_v2_confirm_sends_reference_field(self, monkeypatch):
        """confirm_payment must POST reference field and call /api/v2/payment/confirm."""
        provider = self._make_provider(monkeypatch)
        calls = self._mock_request(
            monkeypatch, provider,
            {"status": True, "data": {"reference": "SH-001", "transaction_id": "tx-1", "status": "completed", "amount": 20}},
        )
        provider.confirm_payment(reference="SH-001")
        assert len(calls) == 1
        assert "/api/v2/payment/confirm" in calls[0]["url"]
        body = calls[0]["json"]
        assert body["reference"] == "SH-001"
        assert "ref_code" not in body

    def test_v2_get_status_uses_reference_in_url(self, monkeypatch):
        """get_payment_status must call GET /api/v2/payment/info/{reference}."""
        provider = self._make_provider(monkeypatch)
        calls = self._mock_request(
            monkeypatch, provider,
            {"status": True, "data": {"reference": "SH-001", "transaction_id": "tx-1", "status": "completed", "amount": 20}},
        )
        result = provider.get_payment_status(reference="SH-001")
        assert len(calls) == 1
        assert "/api/v2/payment/info/SH-001" in calls[0]["url"]
        assert result.reference == "SH-001"
        assert result.status == "completed"

    def test_v2_create_does_not_use_data_id_as_primary_key(self, monkeypatch):
        """reference, not data.id, must be the primary return value from create."""
        provider = self._make_provider(monkeypatch)
        self._mock_request(
            monkeypatch, provider,
            {"status": True, "data": {"reference": "SH-REF-999", "id": 12345, "status": "pending", "amount": 50}},
        )
        result = provider.create_payment(
            order_id="SUBZ-TEST", wallet_number="01012345678", amount=Decimal("50"),
            method="vf_cash", customer_name="test", description="test", webhook_url="",
        )
        assert result.reference == "SH-REF-999"

    def test_v2_status_uses_transaction_id_field(self, monkeypatch):
        """_status_from_payload must use data.transaction_id, not data.id."""
        provider = self._make_provider(monkeypatch)
        self._mock_request(
            monkeypatch, provider,
            {"status": True, "data": {"reference": "SH-001", "id": 9999, "transaction_id": "correct-tx-id", "status": "completed", "amount": 20}},
        )
        result = provider.get_payment_status(reference="SH-001")
        assert result.transaction_id == "correct-tx-id", "Must use data.transaction_id"

    def test_v2_status_does_not_fall_back_to_data_id(self, monkeypatch):
        """When only data.id is present (no data.transaction_id), transaction_id must be empty — data.id is NOT a V2 tx ID."""
        provider = self._make_provider(monkeypatch)
        self._mock_request(
            monkeypatch, provider,
            {"status": True, "data": {"reference": "SH-002", "id": 9999, "status": "completed", "amount": 20}},
        )
        result = provider.get_payment_status(reference="SH-002")
        assert result.transaction_id == "", (
            "data.id must NOT be used as a fallback V2 transaction_id"
        )

    def test_v2_status_absent_transaction_id_yields_empty_string(self, monkeypatch):
        """Absent data.transaction_id must yield empty string; reference is the required field."""
        provider = self._make_provider(monkeypatch)
        self._mock_request(
            monkeypatch, provider,
            {"status": True, "data": {"reference": "SH-003", "status": "pending", "amount": 20}},
        )
        result = provider.get_payment_status(reference="SH-003")
        assert result.transaction_id == ""
        assert result.reference == "SH-003"  # reference is the required V2 identifier

    def test_v2_gateway_malformed_json_raises(self, monkeypatch):
        provider = self._make_provider(monkeypatch)
        mock = MagicMock()
        mock.status_code = 200
        mock.raise_for_status = lambda: None
        mock.json.side_effect = ValueError("not json")
        monkeypatch.setattr(provider.client, "request", lambda *a, **kw: mock)
        with pytest.raises(Exception):
            provider.get_payment_status(reference="SH-001")

    def test_v2_create_response_without_transaction_id(self, monkeypatch):
        """Test A: create response with only reference yields transaction_id == ''."""
        provider = self._make_provider(monkeypatch)
        self._mock_request(
            monkeypatch, provider,
            {"status": True, "data": {"reference": "SH-849204821", "amount": 100, "status": "pending"}},
        )
        result = provider.create_payment(
            order_id="ORD-10023", wallet_number="01012345678", amount=Decimal("100"),
            method="vf_cash", customer_name="Test User", description="Deposit", webhook_url="",
        )
        assert result.reference == "SH-849204821"
        assert result.transaction_id == ""

    def test_v2_create_ignores_data_id_completely(self, monkeypatch):
        """Test B: data.id must NOT be used as transaction_id."""
        provider = self._make_provider(monkeypatch)
        self._mock_request(
            monkeypatch, provider,
            {"status": True, "data": {"id": "12345", "reference": "SH-849204821", "amount": 100, "status": "pending"}},
        )
        result = provider.create_payment(
            order_id="ORD-10023", wallet_number="01012345678", amount=Decimal("100"),
            method="vf_cash", customer_name="Test User", description="Deposit", webhook_url="",
        )
        assert result.reference == "SH-849204821"
        assert result.transaction_id == ""
        assert result.transaction_id != "12345"

    def test_v2_create_with_valid_transaction_id(self, monkeypatch):
        """When data.transaction_id is returned by gateway, it should be captured."""
        provider = self._make_provider(monkeypatch)
        self._mock_request(
            monkeypatch, provider,
            {"status": True, "data": {"transaction_id": "tx-8888", "reference": "SH-849204821", "amount": 100, "status": "pending"}},
        )
        result = provider.create_payment(
            order_id="ORD-10023", wallet_number="01012345678", amount=Decimal("100"),
            method="vf_cash", customer_name="Test User", description="Deposit", webhook_url="",
        )
        assert result.reference == "SH-849204821"
        assert result.transaction_id == "tx-8888"

    def test_v2_gateway_4xx_preserves_error_details(self, monkeypatch):
        """Test D: Gateway 4xx preserves status_code, code, supplier_message, and sanitized raw."""
        import httpx
        from app.providers.base import ProviderError
        provider = self._make_provider(monkeypatch)
        resp = httpx.Response(
            status_code=400,
            json={"status": False, "code": "SH-4010", "message": "Missing order_id"},
            request=httpx.Request("POST", "https://gate.sha7nawy.com/api/v2/payment/create"),
        )
        monkeypatch.setattr(provider.client, "request", lambda *args, **kwargs: resp)

        with pytest.raises(ProviderError) as exc_info:
            provider.create_payment(
                order_id="ORD-1", wallet_number="01012345678", amount=Decimal("100"),
                method="vf_cash", customer_name="Test", description="Test", webhook_url="",
            )

        err = exc_info.value
        assert err.status_code == 400
        assert err.code == "SH-4010"
        assert err.supplier_message == "Missing order_id"
        assert "400" in str(err)
        assert "Missing order_id" in str(err)
        assert err.raw.get("code") == "SH-4010"

    def test_v2_gateway_5xx_preserves_error_details(self, monkeypatch):
        """Test E: Gateway 5xx preserves status_code, code, and message."""
        import httpx
        from app.providers.base import ProviderError
        provider = self._make_provider(monkeypatch)
        resp = httpx.Response(
            status_code=500,
            json={"status": False, "code": "SH-5000", "message": "Internal gateway failure"},
            request=httpx.Request("POST", "https://gate.sha7nawy.com/api/v2/payment/create"),
        )
        monkeypatch.setattr(provider.client, "request", lambda *args, **kwargs: resp)

        with pytest.raises(ProviderError) as exc_info:
            provider.create_payment(
                order_id="ORD-1", wallet_number="01012345678", amount=Decimal("100"),
                method="vf_cash", customer_name="Test", description="Test", webhook_url="",
            )

        err = exc_info.value
        assert err.status_code == 500
        assert err.code == "SH-5000"
        assert err.supplier_message == "Internal gateway failure"

    def test_v2_create_missing_reference_raises_contract_error(self, monkeypatch):
        """Test F: Missing reference in create response raises ProviderContractError."""
        from app.providers.base import ProviderContractError
        provider = self._make_provider(monkeypatch)
        self._mock_request(
            monkeypatch, provider,
            {"status": True, "data": {"amount": 100, "status": "pending"}},
        )
        with pytest.raises(ProviderContractError, match="missing reference"):
            provider.create_payment(
                order_id="ORD-1", wallet_number="01012345678", amount=Decimal("100"),
                method="vf_cash", customer_name="Test", description="Test", webhook_url="",
            )


# ==========================================================================
# Webhook business logic tests
# ==========================================================================

def test_retry_does_not_create_second_gateway_payment_without_tx_id(db, settings):
    """V2 create may omit transaction_id; a retry must not overwrite the first reference."""
    order, payment = seed_payment(db, settings, ref="SH-V2-FIRST", tx_id="")
    assert payment.gateway_transaction_id is None
    provider = MagicMock()
    _, payment, _ = OrderService(db, settings).create_payment_request(order.id, "01012345678", provider)
    provider.create_payment.assert_not_called()
    assert payment.gateway_reference == "SH-V2-FIRST"


class TestV2WebhookProcessing:

    def test_v2_webhook_transaction_completed(self, db, settings):
        """V2 completed webhook fulfills the order exactly once."""
        order, payment = seed_payment(db, settings)
        supplier = FakeSupplier()
        fulfillment = FulfillmentService(db, supplier, settings)
        svc = PaymentService(db, _fake_provider(), settings, fulfillment)

        payload = {
            "event": "transaction.completed",
            "data": {
                "reference": "SH-V2-001",
                "order_id": order.internal_order_id,
                "transaction_id": "tx-v2-1",
                "status": "completed",
                "amount": "20.00",
            },
        }
        result = svc.process_webhook(payload, b"raw", {})
        assert result["ok"] is True
        assert result["duplicate"] is False
        db.refresh(order)
        assert order.status == "FULFILLED"
        assert supplier.create_calls == 1

    def test_v2_webhook_success_alias_completes_order(self, db, settings):
        """Gateway saying "success" (webhook and status check) counts as completed for orders."""
        order, payment = seed_payment(db, settings)
        supplier = FakeSupplier()
        svc = PaymentService(db, _fake_provider(status="success"), settings, FulfillmentService(db, supplier, settings))
        payload = {
            "event": "transaction.updated",
            "data": {"reference": "SH-V2-001", "order_id": order.internal_order_id, "status": "Success", "amount": "20.00"},
        }
        svc.process_webhook(payload, b"raw", {})
        db.refresh(order)
        assert order.status == "FULFILLED"
        assert supplier.create_calls == 1

    def test_provider_status_success_alias_normalized(self, settings):
        provider = Sha7nawyPaymentProvider(settings, client=MagicMock())
        result = provider._status_from_payload({"data": {"reference": "R1", "status": "successful", "amount": "20"}})
        assert result.status == "completed"

    def test_v2_webhook_transaction_rejected(self, db, settings):
        """V2 rejected webhook marks order and payment as FAILED."""
        order, payment = seed_payment(db, settings)
        svc = PaymentService(db, _fake_provider(status="rejected"), settings)

        payload = {
            "event": "transaction.rejected",
            "data": {
                "reference": "SH-V2-001",
                "order_id": order.internal_order_id,
                "transaction_id": "tx-v2-1",
                "status": "rejected",
                "amount": "20.00",
            },
        }
        result = svc.process_webhook(payload, b"raw", {})
        assert result["ok"] is True
        db.refresh(order)
        assert order.status == "FAILED"
        db.refresh(payment)
        assert payment.status == "FAILED"

    def test_v2_webhook_duplicate_delivery_id_deduplicated(self, db, settings):
        """Same X-Sha7nawy-Delivery UUID must NOT cause duplicate fulfillment."""
        order, payment = seed_payment(db, settings)
        supplier = FakeSupplier()
        fulfillment = FulfillmentService(db, supplier, settings)
        svc = PaymentService(db, _fake_provider(), settings, fulfillment)

        payload = {
            "event": "transaction.completed",
            "data": {
                "reference": "SH-V2-001",
                "order_id": order.internal_order_id,
                "transaction_id": "tx-v2-1",
                "status": "completed",
                "amount": "20.00",
            },
        }
        delivery_id = "550e8400-e29b-41d4-a716-446655440000"
        headers = {"x-sha7nawy-delivery": delivery_id}

        r1 = svc.process_webhook(payload, b"raw", headers)
        assert r1["ok"] is True
        assert r1["event_id"] == "delivery:" + delivery_id

        r2 = svc.process_webhook(payload, b"raw", headers)
        assert r2["duplicate"] is True
        assert supplier.create_calls == 1

    def test_v2_webhook_duplicate_reference_event_deduplicated(self, db, settings):
        """Same reference:event combination must be deduplicated (fallback dedup)."""
        order, payment = seed_payment(db, settings)
        supplier = FakeSupplier()
        svc = PaymentService(db, _fake_provider(), settings, FulfillmentService(db, supplier, settings))

        payload = {
            "event": "transaction.completed",
            "data": {
                "reference": "SH-V2-001",
                "order_id": order.internal_order_id,
                "transaction_id": "tx-v2-1",
                "status": "completed",
                "amount": "20.00",
            },
        }
        r1 = svc.process_webhook(payload, b"raw", {})
        r2 = svc.process_webhook(payload, b"raw", {})
        assert r2["duplicate"] is True
        assert supplier.create_calls == 1

    def test_v2_webhook_order_id_mismatch_blocks_fulfillment(self, db, settings):
        """data.order_id mismatch must raise PaymentWebhookError; no fulfillment."""
        order, payment = seed_payment(db, settings)
        supplier = FakeSupplier()
        svc = PaymentService(db, _fake_provider(), settings, FulfillmentService(db, supplier, settings))

        payload = {
            "event": "transaction.completed",
            "data": {
                "reference": "SH-V2-001",
                "order_id": "WRONG-ORDER-ID",
                "transaction_id": "tx-v2-1",
                "status": "completed",
                "amount": "20.00",
            },
        }
        with pytest.raises(PaymentWebhookError, match="order_id"):
            svc.process_webhook(payload, b"raw", {})
        db.refresh(order)
        assert order.status != "FULFILLED"
        assert supplier.create_calls == 0

    def test_v2_webhook_amount_mismatch_blocks_fulfillment(self, db, settings):
        """Webhook amount mismatch must raise PaymentWebhookError."""
        order, payment = seed_payment(db, settings)
        svc = PaymentService(db, _fake_provider(), settings)

        payload = {
            "event": "transaction.completed",
            "data": {
                "reference": "SH-V2-001",
                "order_id": order.internal_order_id,
                "transaction_id": "tx-v2-1",
                "status": "completed",
                "amount": "99.99",
            },
        }
        with pytest.raises(PaymentWebhookError, match="amount"):
            svc.process_webhook(payload, b"raw", {})

    def test_v2_webhook_unknown_reference_ignored(self, db, settings):
        """Unknown V2 reference must be ignored gracefully."""
        supplier = FakeSupplier()
        svc = PaymentService(db, _fake_provider(), settings, FulfillmentService(db, supplier, settings))

        payload = {
            "event": "transaction.completed",
            "data": {
                "reference": "SH-UNKNOWN-9999",
                "order_id": "SUBZ-NONE",
                "transaction_id": "tx-v2-1",
                "status": "completed",
                "amount": "20.00",
            },
        }
        result = svc.process_webhook(payload, b"raw", {})
        assert result["ignored"] is True
        assert supplier.create_calls == 0

    def test_v2_webhook_event_status_inconsistency_rejected(self, db, settings):
        """transaction.completed + data.status=rejected must raise PaymentWebhookError."""
        order, payment = seed_payment(db, settings)
        svc = PaymentService(db, _fake_provider(), settings)

        payload = {
            "event": "transaction.completed",
            "data": {
                "reference": "SH-V2-001",
                "order_id": order.internal_order_id,
                "transaction_id": "tx-v2-1",
                "status": "rejected",
                "amount": "20.00",
            },
        }
        with pytest.raises(PaymentWebhookError, match="inconsistency"):
            svc.process_webhook(payload, b"raw", {})

    def test_v2_webhook_v1_legacy_body_fallback(self, db, settings):
        """V1 body shape (payload.transaction) still works during migration window."""
        order, payment = seed_payment(db, settings)
        supplier = FakeSupplier()
        svc = PaymentService(db, _fake_provider(), settings, FulfillmentService(db, supplier, settings))

        payload = {
            "event": "transaction.completed",
            "transaction": {
                "id": "tx-v2-1",
                "reference": "SH-V2-001",
                "status": "completed",
                "amount": "20.00",
            },
        }
        result = svc.process_webhook(payload, b"raw", {})
        assert result["ok"] is True
        db.refresh(order)
        assert order.status == "FULFILLED"

    def test_v2_status_legacy_payment_no_reference_raises(self, db, settings):
        """PaymentService.get_payment_status must raise for V1 payments without gateway_reference."""
        order, payment = seed_payment(db, settings)
        payment.gateway_reference = None
        db.commit()

        svc = PaymentService(db, _fake_provider(), settings)
        with pytest.raises(PaymentWebhookError, match="gateway reference"):
            svc.get_payment_status(payment.id)


# ==========================================================================
# HMAC security unit tests
# ==========================================================================

class TestV2HmacSecurity:

    def test_valid_hmac_accepted(self):
        from app.security import verify_hmac_signature
        body = b'{"event":"transaction.completed"}'
        secret = "correct-secret"
        sig = _make_hmac(body, secret)
        assert verify_hmac_signature(body, sig, secret) is True

    def test_invalid_hmac_rejected(self):
        from app.security import verify_hmac_signature
        body = b'{"event":"transaction.completed"}'
        sig = _make_hmac(body, "correct-secret")
        assert verify_hmac_signature(body, sig, "wrong-secret") is False

    def test_hmac_with_sha256_prefix(self):
        from app.security import verify_hmac_signature
        body = b'{"event":"transaction.completed"}'
        sig = "sha256=" + _make_hmac(body, "secret")
        assert verify_hmac_signature(body, sig, "secret") is True

    def test_missing_hmac_returns_false(self):
        from app.security import verify_hmac_signature
        assert verify_hmac_signature(b"body", None, "secret") is False

    def test_secret_key_used_not_webhook_secret(self):
        from app.security import verify_hmac_signature
        body = b'{"event":"transaction.completed"}'
        secret_key = "v2-secret-key"
        old_webhook_secret = "old-v1-webhook-secret"
        correct_sig = _make_hmac(body, secret_key)
        assert verify_hmac_signature(body, correct_sig, secret_key) is True
        assert verify_hmac_signature(body, correct_sig, old_webhook_secret) is False

    def test_empty_secret_returns_false(self):
        from app.security import verify_hmac_signature
        assert verify_hmac_signature(b"body", "anysig", "") is False

    def test_none_secret_returns_false(self):
        from app.security import verify_hmac_signature
        assert verify_hmac_signature(b"body", "anysig", None) is False


class TestSha7nawyRateLimitNormalization:

    def test_rate_limit_detection_429(self, settings, monkeypatch):
        import httpx
        from app.providers.base import ProviderRateLimitError

        settings.payment_gateway_public_key = "test-key"
        settings.payment_gateway_secret_key = "test-secret"
        settings.payment_gateway_base_url = "https://api.sha7nawy.com"
        prov = Sha7nawyPaymentProvider(settings)

        resp = httpx.Response(
            status_code=429,
            json={"status": False, "code": "SH-4030", "message": "You cannot repeat the operation except after two minutes."},
            request=httpx.Request("POST", "https://api.sha7nawy.com/v2/test"),
        )
        monkeypatch.setattr(prov.client, "request", lambda *args, **kwargs: resp)

        with pytest.raises(ProviderRateLimitError) as exc_info:
            prov._request("POST", "/test")

        err = exc_info.value
        assert err.retry_after_seconds == 120
        assert err.status_code == 429
        assert err.code == "SH-4030"

    def test_rate_limit_detection_arabic_message(self, settings, monkeypatch):
        import httpx
        from app.providers.base import ProviderRateLimitError

        settings.payment_gateway_public_key = "test-key"
        settings.payment_gateway_secret_key = "test-secret"
        settings.payment_gateway_base_url = "https://api.sha7nawy.com"
        prov = Sha7nawyPaymentProvider(settings)

        resp = httpx.Response(
            status_code=400,
            json={"status": False, "code": "ERR_LIMIT", "message": "لا يمكن تكرار العملية إلا بعد مرور دقيقتين", "retry_after": 105},
            request=httpx.Request("POST", "https://api.sha7nawy.com/v2/test"),
        )
        monkeypatch.setattr(prov.client, "request", lambda *args, **kwargs: resp)

        with pytest.raises(ProviderRateLimitError) as exc_info:
            prov._request("POST", "/test")

        err = exc_info.value
        assert err.retry_after_seconds == 105


class TestSha7nawyV2PollerDiscovery:
    """Verify that background poller query correctly discovers V2 payments where transaction_id is None."""

    def test_poller_discovers_payment_with_gateway_reference_and_null_tx_id(self, db):
        from sqlalchemy import or_, select
        from app.models import Category, Order, Payment, Product, User
        import datetime as dt

        user = User(telegram_user_id=8801, first_name="PollerTest", registered_at=dt.datetime.now(dt.UTC))
        cat = Category(slug="poller-cat", name="PollerCat")
        prod = Product(
            supplier_product_id="poller-p1",
            name="Poller Prod",
            category=cat,
            supplier_cost=Decimal("10"),
            customer_price=Decimal("50"),
            currency="EGP",
            availability=True,
            is_active=True,
        )
        db.add_all([user, cat, prod])
        db.flush()

        order = Order(
            internal_order_id="SUBZ-POLLER-TEST",
            user_id=user.id,
            product_id=prod.id,
            quantity=1,
            status="PENDING_PAYMENT",
            customer_price=Decimal("50"),
            customer_amount=Decimal("50"),
            supplier_cost=Decimal("10"),
            currency="EGP",
        )
        db.add(order)
        db.flush()

        # V2 payment: gateway_reference is set, but gateway_transaction_id is NULL
        v2_payment = Payment(
            order_id=order.id,
            idempotency_key="SUBZ-POLLER-TEST",
            amount=Decimal("50"),
            currency="EGP",
            wallet_method="vf_cash",
            wallet_number_last4="1234",
            status="PENDING",
            gateway_reference="SH-V2-REF-12345",
            gateway_transaction_id=None,
        )
        db.add(v2_payment)
        db.commit()

        # The updated poller query in app/jobs.py
        poller_query = select(Payment.id).where(
            Payment.status == "PENDING",
            or_(
                Payment.gateway_reference.is_not(None),
                Payment.gateway_transaction_id.is_not(None),
            ),
        )
        discovered_ids = list(db.scalars(poller_query))
        assert v2_payment.id in discovered_ids, "V2 payment with null transaction_id MUST be discovered by poller"

        # Contrast with legacy query which failed to find it:
        legacy_query = select(Payment.id).where(
            Payment.status == "PENDING",
            Payment.gateway_transaction_id.is_not(None),
        )
        legacy_discovered_ids = list(db.scalars(legacy_query))
        assert v2_payment.id not in legacy_discovered_ids, "Demonstrates that legacy query omitted V2 payments"

    def test_poller_discovers_legacy_payment_with_tx_id_only(self, db):
        from sqlalchemy import or_, select
        from app.models import Category, Order, Payment, Product, User
        import datetime as dt

        user = User(telegram_user_id=8802, first_name="LegacyPollerTest", registered_at=dt.datetime.now(dt.UTC))
        cat = Category(slug="poller-cat-2", name="PollerCat2")
        prod = Product(
            supplier_product_id="poller-p2",
            name="Poller Prod 2",
            category=cat,
            supplier_cost=Decimal("10"),
            customer_price=Decimal("50"),
            currency="EGP",
            availability=True,
            is_active=True,
        )
        db.add_all([user, cat, prod])
        db.flush()

        order = Order(
            internal_order_id="SUBZ-POLLER-LEGACY",
            user_id=user.id,
            product_id=prod.id,
            quantity=1,
            status="PENDING_PAYMENT",
            customer_price=Decimal("50"),
            customer_amount=Decimal("50"),
            supplier_cost=Decimal("10"),
            currency="EGP",
        )
        db.add(order)
        db.flush()

        legacy_payment = Payment(
            order_id=order.id,
            idempotency_key="SUBZ-POLLER-LEGACY",
            amount=Decimal("50"),
            currency="EGP",
            wallet_method="vf_cash",
            wallet_number_last4="1234",
            status="PENDING",
            gateway_reference=None,
            gateway_transaction_id="TX-LEGACY-9999",
        )
        db.add(legacy_payment)
        db.commit()

        poller_query = select(Payment.id).where(
            Payment.status == "PENDING",
            or_(
                Payment.gateway_reference.is_not(None),
                Payment.gateway_transaction_id.is_not(None),
            ),
        )
        discovered_ids = list(db.scalars(poller_query))
        assert legacy_payment.id in discovered_ids, "Legacy payment with only transaction_id must still be discovered"


class TestWebhookEndpointHardening:
    def _post(self, db, settings, raw: bytes, sig: str | None):
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        from app.db import get_db
        from app.main import app

        s = settings.model_copy(update={"payment_gateway_secret_key": "sk_test"})
        headers = {"Content-Type": "application/json"}
        if sig is not None:
            headers["x-sha7nawy-signature-256"] = sig
        app.dependency_overrides[get_db] = lambda: db
        try:
            with patch("app.api._providers", return_value=(s, MagicMock(), None)):
                return TestClient(app).post("/webhooks/payment", content=raw, headers=headers)
        finally:
            app.dependency_overrides.clear()

    def test_oversize_body_rejected(self, db, settings):
        assert self._post(db, settings, b"x" * (300 * 1024), None).status_code == 413

    def test_unsigned_garbage_is_401_not_parsed(self, db, settings):
        assert self._post(db, settings, b"not json", None).status_code == 401

    def test_signed_invalid_json_is_400(self, db, settings):
        raw = b"not json"
        assert self._post(db, settings, raw, _make_hmac(raw, "sk_test")).status_code == 400

    def test_updated_events_with_different_status_are_not_duplicates(self, db, settings):
        seed_payment(db, settings)
        svc = PaymentService(db, _fake_provider(status="pending"), settings.model_copy(update={"payment_gateway_webhook_verify_status": False}))
        base = {"event": "transaction.updated", "data": {"reference": "SH-V2-001", "amount": "20.00"}}
        first = svc.process_webhook({**base, "data": {**base["data"], "status": "pending"}}, b"1", {})
        second = svc.process_webhook({**base, "data": {**base["data"], "status": "cancelled"}}, b"2", {})
        assert first["event_id"] != second["event_id"]
        assert second.get("duplicate") is not True

    def test_poller_closes_cancelled_and_expired(self):
        from app.jobs import _POLL_TERMINAL_STATUSES
        assert {"completed", "rejected", "failed", "cancelled", "expired"} <= _POLL_TERMINAL_STATUSES
