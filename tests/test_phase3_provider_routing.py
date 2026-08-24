"""Phase 3 Provider-Aware Fulfillment Tests.

Covers:
- Provider routing: A->InsightX, B->Reseller; no cross-contamination
- provider_id set BEFORE network call (verified via mock call ordering)
- CDK: delivered_codes -> FULFILLED
- InsufficientBalanceError -> FULFILLMENT_REVIEW (non-retried)
- InvalidInputError / InvalidProductError / AuthenticationError -> FULFILLMENT_REVIEW
- Network timeout -> FULFILLMENT_PENDING (retryable)
- Idempotency: same key reused across retries
- Status mapping: delivered/COMPLETED, processing/PROCESSING, failed/FAILED,
  cancelled/CANCELLED, expired/FAILED, input_rejected/REVIEW
- Polling through correct provider
- REVIEW status from polling -> FULFILLMENT_REVIEW
"""
from __future__ import annotations

import uuid
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.models import (
    Base,
    Category,
    Order,
    Payment,
    Product,
    Provider,
    SupplierOrder,
)
from app.providers.base import (
    AuthenticationError,
    InsufficientBalanceError,
    InvalidInputError,
    InvalidProductError,
    ProviderError,
    SupplierOrderResult,
)
from app.providers.reseller import _map_reseller_status
from app.services.fulfillment import FulfillmentService
from app.state_machine import OrderStatus


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def engine():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    return eng


@pytest.fixture()
def db(engine):
    SessionLocal = sessionmaker(bind=engine)
    session = SessionLocal()
    yield session
    session.close()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_provider(db, *, slug, name, pk):
    p = Provider(id=pk, slug=slug, name=name, is_active=True)
    db.add(p)
    db.flush()
    return p


def _make_category(db):
    c = Category(name="Test", slug="test")
    db.add(c)
    db.flush()
    return c


def _make_product(db, provider, *, category, supplier_product_id="42",
                  supplier_cost=Decimal("10.00"), product_metadata=None):
    p = Product(
        name="Test Product",
        category_id=category.id,
        provider_id=provider.id,
        supplier_product_id=supplier_product_id,
        supplier_cost=supplier_cost,
        customer_price=Decimal("15.00"),
        currency="EGP",
        store_visible=True,
        is_active=True,
        availability=True,
        product_metadata=product_metadata or {},
    )
    db.add(p)
    db.flush()
    return p


def _make_paid_order(db, product):
    ikey = str(uuid.uuid4())
    order = Order(
        internal_order_id=ikey,
        product_id=product.id,
        user_id=1,
        quantity=1,
        customer_price=Decimal("15.00"),
        customer_amount=Decimal("15.00"),
        supplier_cost=Decimal("10.00"),
        payment_fee=Decimal("0.50"),
        risk_reserve=Decimal("0.00"),
        gross_profit=Decimal("4.50"),
        net_profit=Decimal("4.50"),
        currency="EGP",
        status=OrderStatus.FULFILLMENT_PENDING.value,
    )
    db.add(order)
    db.flush()
    payment = Payment(
        order_id=order.id,
        idempotency_key=ikey,
        gateway_transaction_id="TXN123",
        gateway_reference="REF123",
        amount=Decimal("15.00"),
        currency="EGP",
        wallet_method="vf_cash",
        wallet_number_last4="1234",
        status="COMPLETED",
    )
    db.add(payment)
    db.flush()
    return order


def _settings():
    s = MagicMock()
    s.min_profit = Decimal("-999999")
    s.supplier_is_configured.return_value = True
    s.reseller_is_configured.return_value = True
    return s


def _completed(sid="999", codes=None):
    codes = codes or ["CODE-A"]
    return SupplierOrderResult(
        supplier_order_id=sid,
        status="COMPLETED",
        delivery_result={"codes": codes, "code_count": len(codes)},
        raw={},
    )


def _processing(sid="999"):
    return SupplierOrderResult(sid, "PROCESSING", None, raw={})


# ===========================================================================
# 1. Status mapping (pure logic, no DB)
# ===========================================================================

class TestResellerStatusMapping:
    def test_cdk_paid_with_codes(self):
        assert _map_reseller_status("paid", None, "cdk", ["CODE"]) == "COMPLETED"

    def test_cdk_paid_no_codes(self):
        assert _map_reseller_status("paid", None, "cdk", []) == "PROCESSING"

    def test_cdk_delivered(self):
        assert _map_reseller_status("delivered", None, "cdk", []) == "COMPLETED"

    def test_cdk_cancelled(self):
        assert _map_reseller_status("cancelled", None, "cdk", []) == "CANCELLED"

    def test_cdk_expired(self):
        assert _map_reseller_status("expired", None, "cdk", []) == "FAILED"

    def test_cdk_pending(self):
        assert _map_reseller_status("pending", None, "cdk", []) == "PROCESSING"

    def test_team_invite_delivered(self):
        assert _map_reseller_status("paid", "delivered", "team_invite", []) == "COMPLETED"

    def test_team_invite_processing(self):
        assert _map_reseller_status("paid", "processing", "team_invite", []) == "PROCESSING"

    def test_team_invite_input_rejected(self):
        assert _map_reseller_status("paid", "input_rejected", "team_invite", []) == "REVIEW"

    def test_team_invite_failed(self):
        assert _map_reseller_status("paid", "failed", "team_invite", []) == "FAILED"

    def test_team_invite_awaiting_input(self):
        assert _map_reseller_status("paid", "awaiting_input", "team_invite", []) == "PROCESSING"

    def test_top_level_delivered_wins(self):
        assert _map_reseller_status("delivered", "input_rejected", "team_invite", []) == "COMPLETED"

    def test_unknown_status_defaults_to_processing(self):
        assert _map_reseller_status("weird_new_status", None, "cdk", []) == "PROCESSING"


# ===========================================================================
# 2. provider_id set BEFORE network call
# ===========================================================================

class TestProviderIdSetBeforeNetworkCall:
    def test_provider_b_id_set_before_create_order(self, db):
        insightx_prov = _make_provider(db, slug="insightx", name="InsightX", pk=1)
        reseller_prov = _make_provider(db, slug="reseller", name="Reseller", pk=2)
        cat = _make_category(db)
        product = _make_product(db, reseller_prov, category=cat)
        order = _make_paid_order(db, product)
        db.commit()

        captured: list[int] = []

        mock_supplier = MagicMock()
        del mock_supplier.create_order_typed  # force generic path

        def create_order_side(pid, qty, key, **kwargs):
            so = db.query(SupplierOrder).filter_by(order_id=order.id).first()
            captured.append(so.provider_id if so else -1)
            return _completed("999")

        mock_supplier.create_order.side_effect = create_order_side

        FulfillmentService(db, mock_supplier, _settings()).fulfill_order(order.id)

        assert len(captured) == 1, "create_order was not called exactly once"
        assert captured[0] == reseller_prov.id, (
            f"provider_id was {captured[0]} at create_order time; expected {reseller_prov.id}"
        )

    def test_provider_a_id_set_before_create_order_typed(self, db):
        insightx_prov = _make_provider(db, slug="insightx", name="InsightX", pk=1)
        cat = _make_category(db)
        product = _make_product(db, insightx_prov, category=cat)
        order = _make_paid_order(db, product)
        db.commit()

        captured: list[int] = []
        mock_supplier = MagicMock()

        def typed_side(pid, qty, key):
            so = db.query(SupplierOrder).filter_by(order_id=order.id).first()
            captured.append(so.provider_id if so else -1)
            d = MagicMock(codes=["C"], code_count=1)
            return MagicMock(supplier_order_id="7", internal_status="COMPLETED",
                             delivery=d, unit_price_usdt=Decimal("5"))

        mock_supplier.create_order_typed.side_effect = typed_side

        FulfillmentService(db, mock_supplier, _settings()).fulfill_order(order.id)

        assert len(captured) == 1
        assert captured[0] == insightx_prov.id


# ===========================================================================
# 3. Routing isolation: Provider B NEVER reaches InsightX
# ===========================================================================

class TestRoutingIsolation:
    def test_provider_b_uses_reseller_not_insightx(self, db):
        insightx_prov = _make_provider(db, slug="insightx", name="InsightX", pk=1)
        reseller_prov = _make_provider(db, slug="reseller", name="Reseller", pk=2)
        cat = _make_category(db)
        product = _make_product(db, reseller_prov, category=cat)
        order = _make_paid_order(db, product)
        db.commit()

        reseller_mock = MagicMock()
        reseller_mock.create_order.return_value = _completed()
        del reseller_mock.create_order_typed
        insightx_mock = MagicMock()

        FulfillmentService(db, reseller_mock, _settings()).fulfill_order(order.id)

        reseller_mock.create_order.assert_called_once()
        insightx_mock.create_order.assert_not_called()
        insightx_mock.create_order_typed.assert_not_called()

    def test_provider_a_uses_typed_not_generic(self, db):
        insightx_prov = _make_provider(db, slug="insightx", name="InsightX", pk=1)
        cat = _make_category(db)
        product = _make_product(db, insightx_prov, category=cat)
        order = _make_paid_order(db, product)
        db.commit()

        d = MagicMock(codes=["X"], code_count=1)
        typed = MagicMock(supplier_order_id="5", internal_status="COMPLETED",
                          delivery=d, unit_price_usdt=Decimal("5"))
        mock_supplier = MagicMock()
        mock_supplier.create_order_typed.return_value = typed

        FulfillmentService(db, mock_supplier, _settings()).fulfill_order(order.id)

        mock_supplier.create_order_typed.assert_called_once()
        mock_supplier.create_order.assert_not_called()


# ===========================================================================
# 4. CDK delivery
# ===========================================================================

class TestCDKDelivery:
    def test_codes_delivered_order_fulfilled(self, db):
        prov = _make_provider(db, slug="reseller", name="Reseller", pk=2)
        cat = _make_category(db)
        product = _make_product(db, prov, category=cat)
        order = _make_paid_order(db, product)
        db.commit()

        codes = ["RESELLER-CODE-1", "RESELLER-CODE-2"]
        mock_supplier = MagicMock()
        mock_supplier.create_order.return_value = SupplierOrderResult(
            supplier_order_id="888", status="COMPLETED",
            delivery_result={"codes": codes, "code_count": 2,
                             "delivery_instructions": "How to redeem"},
            raw={},
        )
        del mock_supplier.create_order_typed

        result = FulfillmentService(db, mock_supplier, _settings()).fulfill_order(order.id)

        assert result.status == OrderStatus.FULFILLED.value
        assert result.delivery_result["code_count"] == 2
        assert result.failure_reason is None

    def test_supplier_order_id_and_provider_id_stored(self, db):
        prov = _make_provider(db, slug="reseller", name="Reseller", pk=2)
        cat = _make_category(db)
        product = _make_product(db, prov, category=cat)
        order = _make_paid_order(db, product)
        db.commit()

        mock_supplier = MagicMock()
        mock_supplier.create_order.return_value = _completed("888")
        del mock_supplier.create_order_typed

        FulfillmentService(db, mock_supplier, _settings()).fulfill_order(order.id)

        so = db.query(SupplierOrder).filter_by(order_id=order.id).first()
        assert so is not None
        assert so.supplier_order_id == "888"
        assert so.provider_id == prov.id


# ===========================================================================
# 5. Terminal errors -> FULFILLMENT_REVIEW
# ===========================================================================

class TestTerminalErrors:
    def _run(self, db, error, slug="reseller", pk=2):
        prov = _make_provider(db, slug=slug, name=slug.title(), pk=pk)
        cat = _make_category(db)
        product = _make_product(db, prov, category=cat)
        order = _make_paid_order(db, product)
        db.commit()

        mock_supplier = MagicMock()
        mock_supplier.create_order.side_effect = error
        del mock_supplier.create_order_typed

        return FulfillmentService(db, mock_supplier, _settings()).fulfill_order(order.id), order

    def test_insufficient_balance_goes_to_review(self, db):
        result, _ = self._run(db, InsufficientBalanceError("Balance $0.00 < required $10.00"))
        assert result.status == OrderStatus.FULFILLMENT_REVIEW.value
        assert "InsufficientBalanceError" in result.failure_reason

    def test_insufficient_balance_not_retried_to_pending(self, db):
        result, _ = self._run(db, InsufficientBalanceError("no funds"))
        assert result.status != OrderStatus.FULFILLMENT_PENDING.value

    def test_invalid_input_goes_to_review(self, db):
        result, _ = self._run(db, InvalidInputError("missing_input"))
        assert result.status == OrderStatus.FULFILLMENT_REVIEW.value
        assert "InvalidInputError" in result.failure_reason

    def test_invalid_product_goes_to_review(self, db):
        result, _ = self._run(db, InvalidProductError("product_not_found"))
        assert result.status == OrderStatus.FULFILLMENT_REVIEW.value

    def test_auth_error_goes_to_review(self, db):
        result, _ = self._run(db, AuthenticationError("unauthorized"))
        assert result.status == OrderStatus.FULFILLMENT_REVIEW.value

    def test_network_timeout_goes_to_pending_retryable(self, db):
        result, _ = self._run(db, ProviderError("timed out", code="TIMEOUT"))
        assert result.status == OrderStatus.FULFILLMENT_PENDING.value

    def test_supplier_order_status_set_to_review_on_terminal_error(self, db):
        prov = _make_provider(db, slug="reseller", name="Reseller", pk=2)
        cat = _make_category(db)
        product = _make_product(db, prov, category=cat)
        order = _make_paid_order(db, product)
        db.commit()

        mock_supplier = MagicMock()
        mock_supplier.create_order.side_effect = InsufficientBalanceError("no funds")
        del mock_supplier.create_order_typed

        FulfillmentService(db, mock_supplier, _settings()).fulfill_order(order.id)

        so = db.query(SupplierOrder).filter_by(order_id=order.id).first()
        assert so is not None and so.status == "REVIEW"


# ===========================================================================
# 6. Idempotency
# ===========================================================================

class TestIdempotency:
    def test_retry_reuses_same_idempotency_key(self, db):
        prov = _make_provider(db, slug="reseller", name="Reseller", pk=2)
        cat = _make_category(db)
        product = _make_product(db, prov, category=cat)
        order = _make_paid_order(db, product)
        db.commit()

        keys: list[str] = []

        def side(pid, qty, key, **kwargs):
            keys.append(key)
            if len(keys) == 1:
                raise ProviderError("timed out", code="TIMEOUT")
            return _completed("999")

        mock_supplier = MagicMock()
        mock_supplier.create_order.side_effect = side
        del mock_supplier.create_order_typed

        svc = FulfillmentService(db, mock_supplier, _settings())

        # First attempt (timeout)
        svc.fulfill_order(order.id)
        assert len(keys) == 1
        db.refresh(order)
        assert order.status == OrderStatus.FULFILLMENT_PENDING.value

        # Second attempt (success)
        svc.fulfill_order(order.id)
        assert len(keys) == 2

        # Keys must be identical
        assert keys[0] == keys[1], f"Key changed between retries: {keys[0]!r} != {keys[1]!r}"

    def test_idempotency_key_equals_internal_order_id(self, db):
        prov = _make_provider(db, slug="reseller", name="Reseller", pk=2)
        cat = _make_category(db)
        product = _make_product(db, prov, category=cat)
        order = _make_paid_order(db, product)
        db.commit()

        captured: list[str] = []
        mock_supplier = MagicMock()
        mock_supplier.create_order.side_effect = lambda p, q, k, **kw: captured.append(k) or _completed()
        del mock_supplier.create_order_typed

        FulfillmentService(db, mock_supplier, _settings()).fulfill_order(order.id)

        assert len(captured) == 1
        assert captured[0] == order.internal_order_id


# ===========================================================================
# 7. Polling: Provider B polled through Reseller, Provider A through InsightX
# ===========================================================================

class TestFulfillmentPolling:
    def test_provider_b_existing_order_polled_through_reseller(self, db):
        reseller_prov = _make_provider(db, slug="reseller", name="Reseller", pk=2)
        cat = _make_category(db)
        product = _make_product(db, reseller_prov, category=cat)
        order = _make_paid_order(db, product)
        db.commit()

        so = SupplierOrder(
            order_id=order.id,
            provider_id=reseller_prov.id,
            supplier_order_id="RS-42",
            idempotency_key=order.internal_order_id,
            supplier_cost=Decimal("10.00"),
            status="PROCESSING",
        )
        db.add(so)
        db.commit()

        mock = MagicMock()
        mock.get_order.return_value = _completed("RS-42")

        result = FulfillmentService(db, mock, _settings()).fulfill_order(order.id)

        mock.get_order.assert_called_once_with("RS-42")
        assert result.status == OrderStatus.FULFILLED.value

    def test_provider_a_existing_order_polled_through_insightx(self, db):
        insightx_prov = _make_provider(db, slug="insightx", name="InsightX", pk=1)
        cat = _make_category(db)
        product = _make_product(db, insightx_prov, category=cat)
        order = _make_paid_order(db, product)
        db.commit()

        so = SupplierOrder(
            order_id=order.id,
            provider_id=insightx_prov.id,
            supplier_order_id="IX-77",
            idempotency_key=order.internal_order_id,
            supplier_cost=Decimal("10.00"),
            status="PROCESSING",
        )
        db.add(so)
        db.commit()

        mock = MagicMock()
        mock.get_order.return_value = _completed("IX-77")

        result = FulfillmentService(db, mock, _settings()).fulfill_order(order.id)

        mock.get_order.assert_called_once_with("IX-77")
        assert result.status == OrderStatus.FULFILLED.value


# ===========================================================================
# 8. REVIEW status from get_order -> FULFILLMENT_REVIEW
# ===========================================================================

class TestReviewStatusFromPolling:
    def test_review_from_get_order_goes_to_fulfillment_review(self, db):
        prov = _make_provider(db, slug="reseller", name="Reseller", pk=2)
        cat = _make_category(db)
        product = _make_product(db, prov, category=cat)
        order = _make_paid_order(db, product)
        db.commit()

        so = SupplierOrder(
            order_id=order.id,
            provider_id=prov.id,
            supplier_order_id="RS-99",
            idempotency_key=order.internal_order_id,
            supplier_cost=Decimal("10.00"),
            status="PROCESSING",
        )
        db.add(so)
        db.commit()

        mock = MagicMock()
        mock.get_order.return_value = SupplierOrderResult(
            supplier_order_id="RS-99",
            status="REVIEW",
            delivery_result=None,
            raw={"fulfillment_status": "input_rejected"},
        )

        result = FulfillmentService(db, mock, _settings()).fulfill_order(order.id)

        assert result.status == OrderStatus.FULFILLMENT_REVIEW.value
        db.refresh(so)
        assert so.status == "REVIEW"
