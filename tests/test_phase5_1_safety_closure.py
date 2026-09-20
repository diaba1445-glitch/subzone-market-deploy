"""tests/test_phase5_1_safety_closure.py — Phase 5.1 Safety Closure Tests.

Test classes:
  TestFulfillmentGate          - JIT fulfillment gate (all funding statuses)
  TestProviderWalletUnchanged  - PROVIDER_WALLET orders bypass gate exactly
  TestProviderUidSnapshot      - UID immutability on payout attempt
  TestMigration0046Semantics   - Migration 0046 chain / index documentation
  TestPhase4ServiceBoundary    - Phase-4 services must not reference payout ops
"""
from __future__ import annotations

import importlib.util
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import (
    BinancePayoutAttempt,
    FinancialReservation,
    JitFundingLock,
    Order,
    Payment,
    Product,
    Provider,
)
from app.services.fulfillment import FulfillmentService
from app.state_machine import (
    FundingMode,
    OrderFundingStatus,
    OrderStatus,
    ReservationStatus,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

_p51_order_ctr = 0
_p51_user_ctr  = 0

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)


def _make_provider(db, slug="prodseller", binance_uid="111222333"):
    p = Provider(name=slug, slug=slug, is_active=True, binance_uid=binance_uid)
    db.add(p)
    db.flush()
    return p


def _make_product(db, provider):
    p = Product(
        name="Safety Test Product",
        supplier_product_id=f"sp-safety-{id(provider)}",
        provider_id=provider.id,
        supplier_cost=Decimal("5.00"),
        customer_price=Decimal("10.00"),
        currency="EGP",
        is_active=True,
        store_visible=True,
    )
    db.add(p)
    db.flush()
    return p


def _make_user(db):
    global _p51_user_ctr
    _p51_user_ctr += 1
    from app.models import User
    u = User(
        telegram_user_id=800000 + _p51_user_ctr,
        username=f"p51u{_p51_user_ctr}",
    )
    db.add(u)
    db.flush()
    return u


def _make_order(
    db, product, provider,
    *,
    funding_mode=FundingMode.BINANCE_JIT.value,
    funding_status=None,
    order_status=OrderStatus.FULFILLMENT_PENDING.value,
):
    global _p51_order_ctr
    _p51_order_ctr += 1
    user = _make_user(db)
    o = Order(
        internal_order_id=f"ORD51-{_p51_order_ctr:06d}",
        user_id=user.id,
        product_id=product.id,
        quantity=1,
        customer_price=Decimal("10.00"),
        customer_amount=Decimal("10.00"),
        supplier_cost=Decimal("5.00"),
        currency="EGP",
        status=order_status,
        funding_mode=funding_mode,
        funding_status=funding_status,
    )
    db.add(o)
    db.flush()
    pay = Payment(
        order_id=o.id,
        idempotency_key=f"p51pay-idem-{o.id}",
        amount=Decimal("10.00"),
        currency="EGP",
        status="COMPLETED",
        wallet_method="vodafone",
        wallet_number_last4="1234",
        gateway_transaction_id=f"p51tx-{o.id}",
        gateway_reference=f"p51ref-{o.id}",
    )
    db.add(pay)
    db.flush()
    return o


def _make_fulfillment_svc(db, supplier=None):
    from app.config import Settings
    settings = MagicMock(spec=Settings)
    settings.min_profit = 0
    return FulfillmentService(db=db, supplier=supplier or MagicMock(), settings=settings)


def _supplier_returning(status="COMPLETED", sid="SUPP-001", codes=None):
    """A mock supplier whose create_order returns a successful result."""
    mock = MagicMock()
    r = MagicMock()
    r.supplier_order_id = sid
    r.status = status
    r.delivery_result = {"codes": codes or ["CODE1"]}
    mock.create_order.return_value = r
    return mock


# ---------------------------------------------------------------------------
# TestFulfillmentGate
# ---------------------------------------------------------------------------


class TestFulfillmentGate:
    """Verify the Phase 5.1 centralized fulfillment gate for BINANCE_JIT orders."""

    def _blocked_order(self, db, funding_status):
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        return _make_order(
            db, product, provider,
            funding_mode=FundingMode.BINANCE_JIT.value,
            funding_status=funding_status,
        )

    def _assert_blocked(self, db, order):
        """Supplier API must NOT be called; order status is unchanged."""
        mock_supplier = MagicMock()
        svc = _make_fulfillment_svc(db, supplier=mock_supplier)
        result = svc.fulfill_order(order.id)
        mock_supplier.create_order.assert_not_called()
        return result

    # ---- Each blocked status ----

    def test_jit_funding_pending_is_blocked(self, db):
        """FUNDING_PENDING: payout in-flight, fulfillment must be blocked."""
        order = self._blocked_order(db, OrderFundingStatus.FUNDING_PENDING.value)
        result = self._assert_blocked(db, order)
        assert result.status == OrderStatus.FULFILLMENT_PENDING.value

    def test_jit_funding_unknown_is_blocked(self, db):
        """FUNDING_UNKNOWN: payout outcome uncertain, fulfillment must be blocked."""
        order = self._blocked_order(db, OrderFundingStatus.FUNDING_UNKNOWN.value)
        result = self._assert_blocked(db, order)
        assert result.status == OrderStatus.FULFILLMENT_PENDING.value

    def test_jit_funding_manual_review_is_blocked(self, db):
        """FUNDING_MANUAL_REVIEW: admin resolution pending, fulfillment must be blocked."""
        order = self._blocked_order(db, OrderFundingStatus.FUNDING_MANUAL_REVIEW.value)
        result = self._assert_blocked(db, order)
        assert result.status == OrderStatus.FULFILLMENT_PENDING.value

    def test_jit_funding_failed_is_blocked(self, db):
        """FUNDING_FAILED: payout definitively failed, fulfillment must be blocked."""
        order = self._blocked_order(db, OrderFundingStatus.FUNDING_FAILED.value)
        result = self._assert_blocked(db, order)
        assert result.status == OrderStatus.FULFILLMENT_PENDING.value

    def test_jit_released_is_blocked(self, db):
        """RELEASED: reservation released without payout, fulfillment must be blocked."""
        order = self._blocked_order(db, OrderFundingStatus.RELEASED.value)
        result = self._assert_blocked(db, order)
        assert result.status == OrderStatus.FULFILLMENT_PENDING.value

    def test_jit_null_funding_status_is_blocked(self, db):
        """NULL funding_status on a JIT order: unresolved -> fulfillment blocked."""
        order = self._blocked_order(db, None)
        result = self._assert_blocked(db, order)
        assert result.status == OrderStatus.FULFILLMENT_PENDING.value

    def test_jit_reserved_status_is_blocked(self, db):
        """RESERVED: reservation held, payout not yet initiated, fulfillment blocked."""
        order = self._blocked_order(db, OrderFundingStatus.RESERVED.value)
        result = self._assert_blocked(db, order)
        assert result.status == OrderStatus.FULFILLMENT_PENDING.value

    # ---- FUNDED allows fulfillment ----

    def test_jit_funded_allows_fulfillment(self, db):
        """FUNDED: payout confirmed, fulfillment must proceed to supplier API."""
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(
            db, product, provider,
            funding_mode=FundingMode.BINANCE_JIT.value,
            funding_status=OrderFundingStatus.FUNDED.value,
        )
        mock_supplier = _supplier_returning()
        svc = _make_fulfillment_svc(db, supplier=mock_supplier)
        result = svc.fulfill_order(order.id)

        # Gate did NOT block: supplier was called
        mock_supplier.create_order.assert_called_once()
        assert result.status == OrderStatus.FULFILLED.value

    # ---- Log event assertions ----

    def test_jit_unknown_gate_logs_block_event(self, db):
        """When blocked by the gate, fulfillment_blocked_jit_not_funded must be logged."""
        order = self._blocked_order(db, OrderFundingStatus.FUNDING_UNKNOWN.value)
        with patch("app.services.fulfillment.log_event") as mock_log:
            _make_fulfillment_svc(db).fulfill_order(order.id)
        events = [c.args[1] for c in mock_log.call_args_list]
        assert "fulfillment_blocked_jit_not_funded" in events

    def test_jit_manual_review_gate_logs_block_event(self, db):
        """FUNDING_MANUAL_REVIEW gate also logs the block event."""
        order = self._blocked_order(db, OrderFundingStatus.FUNDING_MANUAL_REVIEW.value)
        with patch("app.services.fulfillment.log_event") as mock_log:
            _make_fulfillment_svc(db).fulfill_order(order.id)
        events = [c.args[1] for c in mock_log.call_args_list]
        assert "fulfillment_blocked_jit_not_funded" in events

    def test_jit_funded_does_not_log_block_event(self, db):
        """FUNDED path must NOT log the block event."""
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(
            db, product, provider,
            funding_mode=FundingMode.BINANCE_JIT.value,
            funding_status=OrderFundingStatus.FUNDED.value,
        )
        mock_supplier = _supplier_returning()
        with patch("app.services.fulfillment.log_event") as mock_log:
            _make_fulfillment_svc(db, supplier=mock_supplier).fulfill_order(order.id)
        events = [c.args[1] for c in mock_log.call_args_list]
        assert "fulfillment_blocked_jit_not_funded" not in events


# ---------------------------------------------------------------------------
# TestProviderWalletUnchanged
# ---------------------------------------------------------------------------


class TestProviderWalletUnchanged:
    """PROVIDER_WALLET orders must bypass the JIT gate completely."""

    def test_provider_wallet_proceeds_without_funding_status(self, db):
        """PROVIDER_WALLET + NULL funding_status must still be fulfilled normally."""
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(
            db, product, provider,
            funding_mode=FundingMode.PROVIDER_WALLET.value,
            funding_status=None,
        )
        mock_supplier = _supplier_returning()
        svc = _make_fulfillment_svc(db, supplier=mock_supplier)
        result = svc.fulfill_order(order.id)

        # Supplier called — gate did not block PROVIDER_WALLET
        mock_supplier.create_order.assert_called_once()
        assert result.status == OrderStatus.FULFILLED.value

    def test_provider_wallet_gate_not_triggered(self, db):
        """fulfillment_blocked_jit_not_funded must NOT be logged for PROVIDER_WALLET."""
        provider = _make_provider(db)
        product  = _make_product(db, provider)
        order    = _make_order(
            db, product, provider,
            funding_mode=FundingMode.PROVIDER_WALLET.value,
            funding_status=None,
        )
        mock_supplier = _supplier_returning()
        with patch("app.services.fulfillment.log_event") as mock_log:
            _make_fulfillment_svc(db, supplier=mock_supplier).fulfill_order(order.id)
        events = [c.args[1] for c in mock_log.call_args_list]
        assert "fulfillment_blocked_jit_not_funded" not in events


# ---------------------------------------------------------------------------
# TestProviderUidSnapshot
# ---------------------------------------------------------------------------


class TestProviderUidSnapshot:
    """recipient_uid on BinancePayoutAttempt is an immutable snapshot.

    Changing Provider.binance_uid after an attempt is created must NOT affect
    the attempt's stored UID or the reconciliation query body.
    """

    def test_uid_snapshot_is_immutable_after_provider_uid_changes(self, db):
        from app.services.binance_payout import BinancePayoutService

        provider = Provider(
            name="InsightX",
            slug="insightx",
            is_active=True,
            binance_uid="ORIGINAL_UID_111",
        )
        db.add(provider)
        db.flush()

        product = _make_product(db, provider)
        order   = _make_order(
            db, product, provider,
            funding_mode=FundingMode.BINANCE_JIT.value,
            funding_status=OrderFundingStatus.RESERVED.value,
        )
        if not db.get(JitFundingLock, 1):
            db.add(JitFundingLock(id=1, reservation_count=0))
            db.flush()

        reservation = FinancialReservation(
            idempotency_key=f"res-uid-snap-{order.internal_order_id}",
            order_id=order.internal_order_id,
            provider_id=provider.id,
            product_id=product.id,
            amount_usdt=Decimal("5.00"),
            currency="USDT",
            funding_mode="BINANCE_JIT",
            status=ReservationStatus.PENDING,
            payout_locked=False,
            expires_at=datetime.now(UTC) + timedelta(minutes=20),
        )
        db.add(reservation)
        db.flush()

        s = MagicMock()
        s.binance_payout_is_configured.return_value = True
        s.binance_payout_fee_buffer.return_value = Decimal("0")
        s.binance_payout_fee_buffer_pct = 0.0

        mock_client = MagicMock()
        mock_client.initiate_payout.return_value = {
            "status": "SUCCESS", "data": {"status": "ACCEPTED"},
        }

        svc = BinancePayoutService(db, s, client=mock_client)
        attempt = svc.initiate_payout(
            order=order, reservation=reservation, provider=provider
        )

        # Snapshot captured at creation
        assert attempt.recipient_uid == "ORIGINAL_UID_111"

        # Admin changes provider UID
        provider.binance_uid = "CHANGED_UID_999"
        db.flush()
        db.refresh(attempt)

        # Existing attempt retains original UID
        assert attempt.recipient_uid == "ORIGINAL_UID_111", (
            "recipient_uid is a write-once snapshot — "
            "Provider.binance_uid change must not retroactively affect it"
        )

        # Reconciliation query uses attempt.request_id (not the changed UID)
        captured = {}
        def capture_query(body):
            captured.update(body)
            return {"status": "SUCCESS", "data": {"batchStatus": "PROCESSING"}}
        mock_client.query_payout.side_effect = capture_query

        svc.query_attempt(attempt)
        assert captured["requestId"] == attempt.request_id
        assert "CHANGED_UID_999" not in str(captured)


# ---------------------------------------------------------------------------
# TestMigration0046Semantics
# ---------------------------------------------------------------------------


def _load_0046():
    path = os.path.join(
        _REPO_ROOT, "migrations", "versions", "0046_payout_attempt_uniqueness.py",
    )
    spec = importlib.util.spec_from_file_location("m0046", path)
    mod  = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestMigration0046Semantics:
    """Verify migration 0046 is correctly wired."""

    def test_down_revision_is_0045(self):
        m = _load_0046()
        assert m.down_revision == "0045_binance_payout_attempts"

    def test_revision_id_is_correct(self):
        m = _load_0046()
        assert m.revision == "0046_payout_attempt_uniqueness"

    def test_index_name_constant(self):
        m = _load_0046()
        assert m._INDEX_NAME == "uq_payout_attempts_one_active_per_order"

    def test_upgrade_excludes_terminal_statuses(self):
        """The partial index must exclude SUCCESS and FAILED."""
        import inspect
        m = _load_0046()
        src = inspect.getsource(m.upgrade)
        assert "SUCCESS" in src
        assert "FAILED" in src
        assert "NOT IN" in src

    def test_sqlite_is_noop(self):
        """_is_postgresql(sqlite_conn) must return False — upgrade is a no-op on SQLite."""
        m = _load_0046()
        conn = MagicMock()
        conn.dialect.name = "sqlite"
        assert m._is_postgresql(conn) is False

    def test_postgresql_detected(self):
        """_is_postgresql(pg_conn) must return True."""
        m = _load_0046()
        conn = MagicMock()
        conn.dialect.name = "postgresql"
        assert m._is_postgresql(conn) is True

    def test_migration_file_exists(self):
        path = os.path.join(
            _REPO_ROOT, "migrations", "versions", "0046_payout_attempt_uniqueness.py"
        )
        assert os.path.isfile(path), "Migration 0046 file must exist"


# ---------------------------------------------------------------------------
# TestPhase4ServiceBoundary
# ---------------------------------------------------------------------------


class TestPhase4ServiceBoundary:
    """Phase-4 services must not reference payout service operations."""

    def _read(self, rel_path: str) -> str:
        with open(os.path.join(_REPO_ROOT, rel_path), encoding="utf-8") as f:
            return f.read()

    def test_binance_balance_has_no_payout_service_import(self):
        src = self._read("app/services/binance_balance.py")
        assert "BinancePayoutService" not in src, (
            "binance_balance.py must not import BinancePayoutService"
        )
        assert "initiate_payout" not in src, (
            "binance_balance.py must not call initiate_payout()"
        )

    def test_binance_jit_has_no_payout_service_import(self):
        src = self._read("app/services/funding/binance_jit.py")
        assert "BinancePayoutService" not in src, (
            "binance_jit.py must not import BinancePayoutService"
        )
        assert "initiate_payout" not in src, (
            "binance_jit.py must not call initiate_payout()"
        )

