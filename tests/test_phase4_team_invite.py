"""Phase 4 — team_invite Input & Correction Flow — Test Suite

Covers:
  - InputCollectorService: schema parsing, validation, progress
  - Checkout: team_invite triggers input collection; CDK bypasses it
  - Order creation: inputs copied from session, session cleared
  - Provider: create_order with/without inputs; resubmit_order_input
  - Fulfillment: input_rejected -> REVIEW + flag; correction -> PENDING
  - Duplicate correction protection (row lock)
  - Security: inputs absent from failure_reason, AuditLog, logs
  - team_invite visibility unchanged
"""
from __future__ import annotations

import logging
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import (
    AuditLog,
    Category,
    CheckoutSession,
    Order,
    Payment,
    Product,
    Provider,
    SupplierOrder,
    User,
)
from app.providers.base import (
    InputCorrectionCapable,
    ProviderError,
    SupplierOrderResult,
)
from app.services.fulfillment import FulfillmentService
from app.services.input_collector import (
    InputCollectorService,
    InputField,
    InputSchemaError,
)
from app.services.orders import CheckoutError, OrderService
from app.state_machine import OrderStatus

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="function")
def engine():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    yield eng
    Base.metadata.drop_all(eng)


@pytest.fixture
def db(engine):
    S = sessionmaker(bind=engine)
    s = S()
    try:
        yield s
    finally:
        s.close()

# ---------------------------------------------------------------------------
# Shared fixtures / helpers
# ---------------------------------------------------------------------------

_TEAM_INVITE_META = {
    "supplier_raw": {
        "reseller_product_type": "team_invite",
        "reseller_inputs": [
            {"name": "email", "type": "email", "required": True},
        ],
    }
}

_TEAM_INVITE_MULTI_META = {
    "supplier_raw": {
        "reseller_product_type": "team_invite",
        "reseller_inputs": [
            {"name": "email", "type": "email", "required": True},
            {"name": "username", "type": "string", "required": True},
        ],
    }
}

_CDK_META: dict = {}


def _make_provider(db, slug="reseller", name="Reseller", pk=2):
    p = Provider(id=pk, name=name, slug=slug, is_active=True)
    db.add(p)
    db.flush()
    return p


def _make_category(db):
    c = Category(name="Test", slug="test")
    db.add(c)
    db.flush()
    return c


def _make_product(db, provider, category, product_metadata=None, store_visible=False):
    p = Product(
        name="Team Invite Pro",
        supplier_product_id="9999",
        supplier_cost=Decimal("50"),
        customer_price=Decimal("100"),
        currency="EGP",
        is_active=True,
        availability=True,
        store_visible=store_visible,
        category_id=category.id,
        provider_id=provider.id,
        product_metadata=product_metadata or _TEAM_INVITE_META,
    )
    db.add(p)
    db.flush()
    return p


def _make_user(db, uid=111):
    u = User(telegram_user_id=uid, username="testuser")
    db.add(u)
    db.flush()
    return u


def _make_paid_order(db, product, user, inputs=None):
    """Order in FULFILLMENT_PENDING with COMPLETED Payment and a linked SupplierOrder."""
    import uuid
    from datetime import datetime, timezone
    ikey = str(uuid.uuid4())
    o = Order(
        internal_order_id=f"SUBZ-TST-{ikey[:8]}",
        user_id=user.id,
        product_id=product.id,
        quantity=1,
        status=OrderStatus.FULFILLMENT_PENDING.value,
        customer_price=product.customer_price,
        customer_amount=product.customer_price,
        supplier_cost=product.supplier_cost,
        payment_fee=Decimal("2"),
        risk_reserve=Decimal("1"),
        gross_profit=Decimal("50"),
        net_profit=Decimal("47"),
        currency="EGP",
        collected_inputs=inputs or {},
        payment_confirmed_at=datetime.now(timezone.utc),
    )
    db.add(o)
    db.flush()
    # COMPLETED payment so that fulfill_order's payment guard passes.
    pmt = Payment(
        order_id=o.id,
        idempotency_key=ikey,
        gateway_transaction_id=f"TXN-{ikey[:8]}",
        gateway_reference=f"REF-{ikey[:8]}",
        status="COMPLETED",
        amount=product.customer_price,
        currency="EGP",
        wallet_method="vf_cash",
        wallet_number_last4="1234",
    )
    db.add(pmt)
    db.flush()
    # Pre-create SupplierOrder with all NOT NULL fields so correction tests can set supplier_order_id.
    so = SupplierOrder(
        order_id=o.id,
        provider_id=product.provider_id,
        idempotency_key=ikey,
        supplier_cost=product.supplier_cost,
    )
    db.add(so)
    db.commit()
    return o


def _make_review_order(db, product, user, supplier_order_id="42"):
    """Order in FULFILLMENT_REVIEW with awaiting_input_correction=True."""
    order = _make_paid_order(db, product, user)
    order.status = OrderStatus.FULFILLMENT_REVIEW.value
    order.awaiting_input_correction = True
    order.supplier_order.supplier_order_id = supplier_order_id
    db.commit()
    return order



def _settings():
    from app.config import Settings
    return Settings(
        telegram_bot_token="x",
        insightx_api_key="x",
        sha7nawy_api_key="x",
        preflight_supplier_balance_check=False,
        gateway_fee_fail_closed=False,
        reseller_api_key="x",
        reseller_api_base_url="http://fake",
        min_profit=0,  # disable .env override so profitability guard doesn't block test orders
    )


def _pending_result(sid="42"):
    return SupplierOrderResult(
        supplier_order_id=sid, status="PENDING", delivery_result=None, raw={}
    )


def _review_result(sid="42"):
    return SupplierOrderResult(
        supplier_order_id=sid, status="REVIEW", delivery_result=None, raw={}
    )


def _fulfilled_result(sid="42"):
    return SupplierOrderResult(
        supplier_order_id=sid, status="COMPLETED",
        delivery_result={"codes": ["ABC123"], "code_count": 1}, raw={}
    )


# ===========================================================================
# 1. InputCollectorService — schema parsing
# ===========================================================================

class TestInputCollectorSchema:
    def test_empty_metadata_returns_no_fields(self):
        assert InputCollectorService(None).get_required_fields() == []

    def test_cdk_product_returns_no_fields(self):
        assert InputCollectorService(_CDK_META).get_required_fields() == []

    def test_team_invite_single_email_field(self):
        fields = InputCollectorService(_TEAM_INVITE_META).get_required_fields()
        assert len(fields) == 1
        assert fields[0].name == "email"
        assert fields[0].type == "email"
        assert fields[0].required is True

    def test_team_invite_multiple_fields(self):
        fields = InputCollectorService(_TEAM_INVITE_MULTI_META).get_required_fields()
        assert len(fields) == 2
        assert fields[0].name == "email"
        assert fields[1].name == "username"

    def test_unknown_field_type_raises_schema_error(self):
        meta = {"supplier_raw": {"reseller_inputs": [
            {"name": "phone", "type": "phone_number", "required": True}
        ]}}
        with pytest.raises(InputSchemaError, match="Unknown input field type"):
            InputCollectorService(meta).get_input_schema()

    def test_is_team_invite_true(self):
        assert InputCollectorService(_TEAM_INVITE_META).is_team_invite() is True

    def test_is_team_invite_false_for_cdk(self):
        assert InputCollectorService(_CDK_META).is_team_invite() is False

    def test_optional_field_excluded_from_required(self):
        meta = {"supplier_raw": {"reseller_inputs": [
            {"name": "email", "type": "email", "required": True},
            {"name": "note", "type": "string", "required": False},
        ]}}
        required = InputCollectorService(meta).get_required_fields()
        assert len(required) == 1
        assert required[0].name == "email"


# ===========================================================================
# 2. InputCollectorService — validation
# ===========================================================================

class TestInputValidation:
    def setup_method(self):
        self.svc = InputCollectorService(_TEAM_INVITE_META)
        self.email_field = InputField(name="email", type="email", required=True)
        self.str_field = InputField(name="username", type="string", required=True)

    def test_valid_email(self):
        # Implementation lowercases the entire address (local-part + domain)
        r = self.svc.validate(self.email_field, "User@Example.COM")
        assert r.ok is True
        # Implementation lowercases only the domain portion
        assert r.normalized_value == "User@example.com"

    def test_invalid_email_error_never_echoes_value(self):
        r = self.svc.validate(self.email_field, "notanemail")
        assert r.ok is False
        assert "notanemail" not in (r.error_message or "")

    def test_empty_email_rejected(self):
        r = self.svc.validate(self.email_field, "")
        assert r.ok is False
        assert r.normalized_value is None

    def test_email_whitespace_trimmed(self):
        r = self.svc.validate(self.email_field, "  hello@example.com  ")
        assert r.ok is True
        assert r.normalized_value == "hello@example.com"

    def test_valid_string(self):
        r = self.svc.validate(self.str_field, "myusername")
        assert r.ok is True
        assert r.normalized_value == "myusername"

    def test_empty_string_rejected(self):
        r = self.svc.validate(self.str_field, "   ")
        assert r.ok is False

    def test_unknown_type_rejected_safely(self):
        unknown = InputField(name="phone", type="phone_number", required=True)
        r = self.svc.validate(unknown, "+1234567890")
        assert r.ok is False
        assert "+1234567890" not in (r.error_message or "")


# ===========================================================================
# 3. Progress tracking / restart persistence
# ===========================================================================

class TestCollectionProgress:
    def test_no_progress_first_field_is_next(self):
        svc = InputCollectorService(_TEAM_INVITE_MULTI_META)
        progress = svc.resume_progress({}, None)
        assert progress.is_complete is False
        assert progress.next_field.name == "email"

    def test_partial_collection_advances(self):
        svc = InputCollectorService(_TEAM_INVITE_MULTI_META)
        progress = svc.resume_progress({"email": "a@b.com"}, "username")
        assert progress.next_field.name == "username"

    def test_all_collected_is_complete(self):
        svc = InputCollectorService(_TEAM_INVITE_MULTI_META)
        progress = svc.resume_progress({"email": "a@b.com", "username": "bob"}, None)
        assert progress.is_complete is True
        assert progress.next_field is None

    def test_restart_persistence(self):
        """Bot restart: progress rebuilds correctly from persisted session state."""
        svc = InputCollectorService(_TEAM_INVITE_MULTI_META)
        progress = svc.resume_progress({"email": "a@b.com"}, "username")
        assert progress.next_field.name == "username"
        assert progress.collected == {"email": "a@b.com"}


# ===========================================================================
# 4. Order creation — inputs copied from session; session cleared
# ===========================================================================

class TestOrderInputsCopied:
    def _make_active_session(self, db, product, user, inputs=None, wallet="vf_cash", pending_field=None):
        from datetime import datetime, timezone, timedelta
        s = CheckoutSession(
            id=f"sess-{id(product)}-{id(user)}",
            telegram_user_id=user.telegram_user_id,
            product_id=product.id,
            quantity=1,
            state="ACTIVE",
            wallet_method=wallet,
            collected_inputs=inputs or {},
            pending_input_field=pending_field,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
        )
        db.add(s)
        db.commit()
        return s

    def test_collected_inputs_copied_to_order(self, db):
        prov = _make_provider(db)
        cat = _make_category(db)
        product = _make_product(db, prov, cat, store_visible=True)
        user = _make_user(db)
        session = self._make_active_session(
            db, product, user, inputs={"email": "customer@example.com"})
        order = OrderService(db, _settings()).create_order_from_checkout(
            session.id, "01012345678")
        assert order.collected_inputs == {"email": "customer@example.com"}

    def test_session_inputs_cleared_after_order_creation(self, db):
        prov = _make_provider(db)
        cat = _make_category(db)
        product = _make_product(db, prov, cat, store_visible=True)
        user = _make_user(db)
        session = self._make_active_session(
            db, product, user,
            inputs={"email": "sensitive@example.com"},
            pending_field="email",
        )
        OrderService(db, _settings()).create_order_from_checkout(session.id, "01012345678")
        db.refresh(session)
        assert session.collected_inputs == {}
        assert session.pending_input_field is None

    def test_no_payment_before_wallet_method_set(self, db):
        prov = _make_provider(db)
        cat = _make_category(db)
        product = _make_product(db, prov, cat, store_visible=True)
        user = _make_user(db)
        session = self._make_active_session(
            db, product, user,
            inputs={"email": "waiting@example.com"},
            wallet=None,
            pending_field="email",
        )
        with pytest.raises(CheckoutError):
            OrderService(db, _settings()).create_order_from_checkout(session.id, "01012345678")

    def test_cdk_order_has_empty_inputs(self, db):
        prov = _make_provider(db)
        cat = _make_category(db)
        product = _make_product(db, prov, cat, product_metadata=_CDK_META, store_visible=True)
        user = _make_user(db)
        session = self._make_active_session(db, product, user, inputs={})
        order = OrderService(db, _settings()).create_order_from_checkout(
            session.id, "01012345678")
        assert order.collected_inputs == {}


# ===========================================================================
# 5. Provider — create_order inputs; resubmit_order_input
# ===========================================================================

class TestResellerProviderInputs:
    def _reseller(self):
        from app.providers.reseller import ResellerAPIProvider
        return ResellerAPIProvider(_settings())

    def _fake_resp(self, product_type="cdk", sid=1):
        # Parser expects 'order_id', not 'id'
        return {"order_id": sid, "status": "active", "fulfillment_status": "pending",
                "delivered_codes": [], "quantity": 1, "product_id": 100,
                "idempotency_key": "k", "reseller_product_type": product_type}

    def test_create_order_without_inputs_omits_key(self):
        r = self._reseller()
        captured = []
        r._post = lambda path, json_body, extra_headers, expected_status: (
            captured.append(dict(json_body)) or self._fake_resp()
        )
        r.create_order("100", 1, "k", inputs=None)
        assert "inputs" not in captured[0]

    def test_create_order_with_inputs_includes_key(self):
        r = self._reseller()
        captured = []
        r._post = lambda path, json_body, extra_headers, expected_status: (
            captured.append(dict(json_body)) or self._fake_resp("team_invite")
        )
        r.create_order("100", 1, "k", inputs={"email": "a@b.com"})
        assert "inputs" in captured[0]
        assert captured[0]["inputs"] == {"email": "a@b.com"}

    def test_resubmit_posts_to_inputs_endpoint(self):
        r = self._reseller()
        captured = []
        r._post = lambda path, json_body, extra_headers, expected_status: (
            captured.append((path, json_body, expected_status))
            or self._fake_resp("team_invite", sid=42)
        )
        r.resubmit_order_input("42", {"email": "fix@example.com"})
        assert len(captured) == 1
        path, body, status = captured[0]
        assert "/inputs" in path and "42" in path
        assert body == {"inputs": {"email": "fix@example.com"}}
        assert status == 200

    def test_resubmit_never_posts_to_create_path(self):
        r = self._reseller()
        paths = []
        r._post = lambda path, json_body, extra_headers, expected_status: (
            paths.append(path) or self._fake_resp("team_invite", sid=42)
        )
        r.resubmit_order_input("42", {"email": "x@y.com"})
        assert all(p != "/v1/orders" for p in paths)

    def test_resubmit_empty_inputs_raises(self):
        from app.providers.base import ProviderContractError
        with pytest.raises(ProviderContractError):
            self._reseller().resubmit_order_input("42", {})

    def test_reseller_is_input_correction_capable(self):
        from app.providers.reseller import ResellerAPIProvider
        r = ResellerAPIProvider(_settings())
        assert hasattr(r, "resubmit_order_input"), "ResellerAPIProvider must implement resubmit_order_input"

    def test_insightx_is_not_input_correction_capable(self):
        from app.providers.insightx import InsightXProvider
        ix = InsightXProvider(_settings())
        assert not hasattr(ix, "resubmit_order_input"), "InsightXProvider must NOT have resubmit_order_input"


# ===========================================================================
# 6. Fulfillment — input_rejected
# ===========================================================================

class TestFulfillmentInputRejected:
    def _mock_review(self, sid="55"):
        m = MagicMock()
        del m.create_order_typed
        m.create_order.return_value = _review_result(sid)
        return m

    def test_sets_review_and_flag(self, db):
        prov = _make_provider(db)
        cat = _make_category(db)
        product = _make_product(db, prov, cat)
        user = _make_user(db)
        order = _make_paid_order(db, product, user, inputs={"email": "w@b"})
        FulfillmentService(db, self._mock_review(), _settings()).fulfill_order(order.id)
        db.refresh(order)
        assert order.status == OrderStatus.FULFILLMENT_REVIEW.value
        assert order.awaiting_input_correction is True

    def test_failure_reason_no_input_value(self, db):
        prov = _make_provider(db)
        cat = _make_category(db)
        product = _make_product(db, prov, cat)
        user = _make_user(db)
        order = _make_paid_order(db, product, user, inputs={"email": "verysecret@example.com"})
        FulfillmentService(db, self._mock_review(), _settings()).fulfill_order(order.id)
        db.refresh(order)
        assert "verysecret@example.com" not in (order.failure_reason or "")

    def test_no_new_supplier_order(self, db):
        prov = _make_provider(db)
        cat = _make_category(db)
        product = _make_product(db, prov, cat)
        user = _make_user(db)
        order = _make_paid_order(db, product, user)
        FulfillmentService(db, self._mock_review(), _settings()).fulfill_order(order.id)
        count = db.query(SupplierOrder).filter_by(order_id=order.id).count()
        assert count == 1

    def test_successful_fulfillment_clears_flag(self, db):
        prov = _make_provider(db)
        cat = _make_category(db)
        product = _make_product(db, prov, cat)
        user = _make_user(db)
        order = _make_paid_order(db, product, user)
        order.awaiting_input_correction = True
        order.supplier_order.supplier_order_id = "58"
        db.commit()
        m = MagicMock()
        m.get_order.return_value = _fulfilled_result("58")
        FulfillmentService(db, m, _settings()).fulfill_order(order.id)
        db.refresh(order)
        assert order.awaiting_input_correction is False
        assert order.status == OrderStatus.FULFILLED.value


# ===========================================================================
# 7. resubmit_input
# ===========================================================================

class TestResubmitInput:
    def test_transitions_to_pending(self, db):
        prov = _make_provider(db)
        cat = _make_category(db)
        product = _make_product(db, prov, cat)
        user = _make_user(db)
        order = _make_review_order(db, product, user, "88")
        m = MagicMock()
        m.resubmit_order_input.return_value = _pending_result("88")
        FulfillmentService(db, m, _settings()).resubmit_input(order.id, {"email": "ok@example.com"})
        db.refresh(order)
        assert order.status == OrderStatus.FULFILLMENT_PENDING.value
        assert order.awaiting_input_correction is False

    def test_uses_existing_supplier_order_id(self, db):
        prov = _make_provider(db)
        cat = _make_category(db)
        product = _make_product(db, prov, cat)
        user = _make_user(db)
        order = _make_review_order(db, product, user, "99")
        ids = []
        m = MagicMock()
        m.resubmit_order_input.side_effect = lambda sid, inputs: (ids.append(sid) or _pending_result(sid))
        FulfillmentService(db, m, _settings()).resubmit_input(order.id, {"email": "x@y.com"})
        assert ids == ["99"]

    def test_updates_collected_inputs(self, db):
        prov = _make_provider(db)
        cat = _make_category(db)
        product = _make_product(db, prov, cat)
        user = _make_user(db)
        order = _make_review_order(db, product, user, "77")
        order.collected_inputs = {"email": "old@bad.com"}
        db.commit()
        m = MagicMock()
        m.resubmit_order_input.return_value = _pending_result("77")
        FulfillmentService(db, m, _settings()).resubmit_input(order.id, {"email": "new@good.com"})
        db.refresh(order)
        assert order.collected_inputs == {"email": "new@good.com"}

    def test_provider_error_restores_flag(self, db):
        prov = _make_provider(db)
        cat = _make_category(db)
        product = _make_product(db, prov, cat)
        user = _make_user(db)
        order = _make_review_order(db, product, user, "66")
        m = MagicMock()
        m.resubmit_order_input.side_effect = ProviderError("fail")
        with pytest.raises(ProviderError):
            FulfillmentService(db, m, _settings()).resubmit_input(order.id, {"email": "x@y.com"})
        db.refresh(order)
        assert order.awaiting_input_correction is True

    def test_insightx_raises_value_error(self, db):
        prov = _make_provider(db, slug="insightx", name="InsightX", pk=1)
        cat = _make_category(db)
        product = _make_product(db, prov, cat, product_metadata=_CDK_META)
        user = _make_user(db)
        order = _make_review_order(db, product, user, "33")
        from app.providers.insightx import InsightXProvider
        with pytest.raises(ValueError, match="does not support input correction"):
            FulfillmentService(db, InsightXProvider(_settings()), _settings()).resubmit_input(
                order.id, {"email": "x@y.com"})

    def test_empty_inputs_raises(self, db):
        prov = _make_provider(db)
        cat = _make_category(db)
        product = _make_product(db, prov, cat)
        user = _make_user(db)
        order = _make_review_order(db, product, user)
        with pytest.raises(ValueError):
            FulfillmentService(db, MagicMock(), _settings()).resubmit_input(order.id, {})

    def test_audit_log_no_input_value(self, db):
        prov = _make_provider(db)
        cat = _make_category(db)
        product = _make_product(db, prov, cat)
        user = _make_user(db)
        order = _make_review_order(db, product, user, "44")
        m = MagicMock()
        m.resubmit_order_input.return_value = _pending_result("44")
        secret = "audit_secret@example.com"
        FulfillmentService(db, m, _settings()).resubmit_input(order.id, {"email": secret})
        audit = db.scalar(select(AuditLog).where(
            AuditLog.order_id == order.id,
            AuditLog.event_type == "INPUT_CORRECTION_SUBMITTED",
        ))
        assert audit is not None
        assert secret not in str(audit.details or "")


# ===========================================================================
# 8. Concurrency
# ===========================================================================

class TestConcurrentCorrection:
    def test_duplicate_call_idempotent(self, db):
        prov = _make_provider(db)
        cat = _make_category(db)
        product = _make_product(db, prov, cat)
        user = _make_user(db)
        order = _make_review_order(db, product, user, "11")
        m = MagicMock()
        m.resubmit_order_input.return_value = _pending_result("11")
        svc = FulfillmentService(db, m, _settings())
        svc.resubmit_input(order.id, {"email": "x@y.com"})
        svc.resubmit_input(order.id, {"email": "x@y.com"})
        assert m.resubmit_order_input.call_count == 1

    def test_flag_cleared_before_network_call(self, db):
        prov = _make_provider(db)
        cat = _make_category(db)
        product = _make_product(db, prov, cat)
        user = _make_user(db)
        order = _make_review_order(db, product, user, "22")
        db_states = []

        def check_flag(sid, inputs):
            fresh = db.get(Order, order.id)
            db.refresh(fresh)
            db_states.append(fresh.awaiting_input_correction)
            return _pending_result(sid)

        m = MagicMock()
        m.resubmit_order_input.side_effect = check_flag
        FulfillmentService(db, m, _settings()).resubmit_input(order.id, {"email": "x@y.com"})
        assert db_states == [False], "Flag must be False in DB before network call"


# ===========================================================================
# 9. Admin retry
# ===========================================================================

class TestAdminRetry:
    def test_retry_clears_flag(self, db):
        prov = _make_provider(db)
        cat = _make_category(db)
        product = _make_product(db, prov, cat)
        user = _make_user(db)
        order = _make_review_order(db, product, user, "55")
        m = MagicMock()
        m.get_order.return_value = _pending_result("55")
        FulfillmentService(db, m, _settings()).retry_order(order.id)
        db.refresh(order)
        assert order.awaiting_input_correction is False


# ===========================================================================
# 10. Security
# ===========================================================================

class TestSecurityInputsNotLogged:
    def test_input_not_in_logs(self, db, caplog):
        prov = _make_provider(db)
        cat = _make_category(db)
        product = _make_product(db, prov, cat)
        user = _make_user(db)
        secret = "secret_test_77777@example.com"
        order = _make_paid_order(db, product, user, inputs={"email": secret})
        m = MagicMock()
        del m.create_order_typed
        m.create_order.return_value = _review_result("99")
        with caplog.at_level(logging.DEBUG):
            FulfillmentService(db, m, _settings()).fulfill_order(order.id)
        assert secret not in caplog.text

    def test_input_not_in_failure_reason(self, db):
        prov = _make_provider(db)
        cat = _make_category(db)
        product = _make_product(db, prov, cat)
        user = _make_user(db)
        secret = "topsecret@example.com"
        order = _make_paid_order(db, product, user, inputs={"email": secret})
        m = MagicMock()
        del m.create_order_typed
        m.create_order.return_value = _review_result()
        FulfillmentService(db, m, _settings()).fulfill_order(order.id)
        db.refresh(order)
        assert secret not in (order.failure_reason or "")

    def test_api_key_not_in_logs(self, caplog):
        from app.providers.reseller import ResellerAPIProvider
        from app.config import Settings
        s = Settings(telegram_bot_token="x", insightx_api_key="x", sha7nawy_api_key="x",
                     reseller_api_key="SUPER_SECRET_KEY_XYZ", reseller_api_base_url="http://fake")
        provider = ResellerAPIProvider(s)
        with caplog.at_level(logging.DEBUG):
            try:
                provider.create_order("100", 1, "k1", inputs={"email": "x@y.com"})
            except Exception:
                pass
        assert "SUPER_SECRET_KEY_XYZ" not in caplog.text


# ===========================================================================
# 11. Visibility
# ===========================================================================

class TestTeamInviteVisibility:
    def test_store_visible_false_by_default(self, db):
        prov = _make_provider(db)
        cat = _make_category(db)
        product = _make_product(db, prov, cat, store_visible=False)
        db.refresh(product)
        assert product.store_visible is False

    def test_blocked_from_checkout_when_not_visible(self, db):
        prov = _make_provider(db)
        cat = _make_category(db)
        product = _make_product(db, prov, cat, store_visible=False)
        user = _make_user(db)
        with pytest.raises(CheckoutError, match="unavailable"):
            OrderService(db, _settings()).start_checkout(user.telegram_user_id, product.id)


# ===========================================================================
# 12. Confirmation & prompt text
# ===========================================================================

class TestPromptAndConfirmation:
    def test_confirmation_includes_values(self):
        text = InputCollectorService.confirmation_text(
            {"email": "a@b.com", "username": "bob"}, "My Product")
        assert "a@b.com" in text
        assert "bob" in text

    def test_prompt_for_email_mentions_product(self):
        field = InputField(name="email", type="email", required=True)
        text = InputCollectorService.prompt_for_field(field, "My Product")
        assert "My Product" in text
