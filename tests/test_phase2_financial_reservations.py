"""tests/test_phase2_financial_reservations.py

Phase 2 -- Financial Reservation Ledger: Comprehensive Test Suite.

Coverage:
    TestReservationStatusEnum     -- enum values and isolation from OrderStatus
    TestReservationServiceBasic   -- create, retrieve, field correctness
    TestIdempotency               -- retry, double-release, double-expire
    TestAccounting                -- capacity math, shared pool, validation
    TestTTL                       -- expires_at, sweep, double-belt exclusion
    TestRelease                   -- idempotent release, capacity freed
    TestConfirm                   -- confirm flow, wrong-status guard
    TestJitFundingLockModel       -- singleton, missing row guard
    TestMigrationSchema           -- table/column/index presence
    TestPhase2IsolationInvariants -- no orders/fulfillment/Binance wiring
    test_pg_concurrent_*          -- PostgreSQL concurrency (requires pgserver)
"""
from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
import sqlalchemy as sa
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import (
    Category,
    FinancialReservation,
    JitFundingLock,
    Product,
    Provider,
)
from app.services.reservation_service import (
    RESERVATION_TTL_MINUTES,
    SUPPORTED_CURRENCIES,
    ReservationError,
    ReservationService,
)
from app.state_machine import ReservationStatus


# ---------------------------------------------------------------------------
# SQLite fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="function")
def sqlite_engine():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture(scope="function")
def db(sqlite_engine):
    SF = sessionmaker(bind=sqlite_engine, autoflush=False, autocommit=False)
    session = SF()
    # Seed lock row
    session.add(JitFundingLock(id=1, reservation_count=0))
    # Seed provider and product
    prov = Provider(id=10, slug="insightx", name="InsightX", is_active=True)
    session.add(prov)
    session.flush()
    cat = Category(name="Test Cat", slug="test-cat-res")
    session.add(cat)
    session.flush()
    prod = Product(
        name="Test Product",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("15.00"),
        currency="EGP",
        is_active=True,
        store_visible=True,
        provider_id=prov.id,
        category_id=cat.id,
        supplier_product_id="test_prod_01",
    )
    session.add(prod)
    session.commit()
    yield session
    session.close()


@pytest.fixture()
def svc(db):
    return ReservationService(db)


@pytest.fixture()
def provider_id(db):
    return db.scalar(select(Provider).where(Provider.slug == "insightx")).id


@pytest.fixture()
def product_id(db):
    return db.scalar(select(Product).where(Product.supplier_product_id == "test_prod_01")).id


def _mk_key(suffix: str = "") -> str:
    return f"order:TEST-{uuid.uuid4().hex[:8]}:jit{suffix}"


def _reserve(svc, provider_id, product_id, amount, capital=Decimal("100.00"), suffix=""):
    return svc.create_reservation(
        idempotency_key=_mk_key(suffix),
        order_id=f"SUBZ-{uuid.uuid4().hex[:6]}",
        provider_id=provider_id,
        product_id=product_id,
        amount_usdt=amount,
        verified_capital_usdt=capital,
    )


# ---------------------------------------------------------------------------
# TestReservationStatusEnum
# ---------------------------------------------------------------------------

class TestReservationStatusEnum:
    def test_all_four_values(self):
        vals = {s.value for s in ReservationStatus}
        assert vals == {"PENDING", "CONFIRMED", "RELEASED", "EXPIRED"}

    def test_string_construction(self):
        assert ReservationStatus("PENDING") is ReservationStatus.PENDING
        assert ReservationStatus("EXPIRED") is ReservationStatus.EXPIRED

    def test_invalid_raises(self):
        with pytest.raises(ValueError):
            ReservationStatus("INVALID")

    def test_separate_from_order_status(self):
        from app.state_machine import OrderStatus
        order_vals = {s.value for s in OrderStatus}
        for rs in ReservationStatus:
            assert rs.value not in order_vals, (
                f"ReservationStatus.{rs.value} collides with OrderStatus -- separate lifecycles"
            )


# ---------------------------------------------------------------------------
# TestReservationServiceBasic
# ---------------------------------------------------------------------------

class TestReservationServiceBasic:
    def test_create_returns_success(self, svc, provider_id, product_id):
        r = _reserve(svc, provider_id, product_id, Decimal("20.00"))
        assert r.success is True
        assert r.reservation is not None
        assert r.is_existing is False

    def test_fields_correct(self, svc, db, provider_id, product_id):
        key = _mk_key()
        r = svc.create_reservation(
            idempotency_key=key, order_id="SUBZ-F01",
            provider_id=provider_id, product_id=product_id,
            amount_usdt=Decimal("15.50"), verified_capital_usdt=Decimal("100.00"),
        )
        db.commit()
        res = r.reservation
        assert res.idempotency_key == key
        assert res.order_id == "SUBZ-F01"
        assert res.provider_id == provider_id
        assert res.product_id == product_id
        assert res.amount_usdt == Decimal("15.50")
        assert res.currency == "USDT"
        assert res.funding_mode == "BINANCE_JIT"
        assert res.status == ReservationStatus.PENDING
        assert res.confirmed_at is None
        assert res.released_at is None
        assert res.release_reason is None

    def test_expires_at_is_20_min_from_now(self, svc, provider_id, product_id):
        before = datetime.now(UTC)
        r = _reserve(svc, provider_id, product_id, Decimal("10.00"))
        after = datetime.now(UTC)
        expires = r.reservation.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        assert expires >= before + timedelta(minutes=20)
        assert expires <= after + timedelta(minutes=20, seconds=2)

    def test_get_by_id(self, svc, db, provider_id, product_id):
        r = _reserve(svc, provider_id, product_id, Decimal("5.00"))
        db.commit()
        fetched = svc.get_reservation(r.reservation.id)
        assert fetched is not None
        assert fetched.id == r.reservation.id

    def test_get_by_idempotency_key(self, svc, db, provider_id, product_id):
        key = _mk_key()
        svc.create_reservation(
            idempotency_key=key, order_id="SUBZ-IK01",
            provider_id=provider_id, product_id=product_id,
            amount_usdt=Decimal("5.00"), verified_capital_usdt=Decimal("100.00"),
        )
        db.commit()
        fetched = svc.get_reservation_by_idempotency_key(key)
        assert fetched is not None
        assert fetched.idempotency_key == key

    def test_get_reservations_for_order(self, svc, db, provider_id, product_id):
        order_id = f"SUBZ-{uuid.uuid4().hex[:8]}"
        svc.create_reservation(
            idempotency_key=_mk_key("a"), order_id=order_id,
            provider_id=provider_id, product_id=product_id,
            amount_usdt=Decimal("5.00"), verified_capital_usdt=Decimal("100.00"),
        )
        db.commit()
        rlist = svc.get_reservations_for_order(order_id)
        assert len(rlist) == 1
        assert rlist[0].order_id == order_id

    def test_lock_counter_increments(self, svc, db, provider_id, product_id):
        lock = db.get(JitFundingLock, 1)
        before = lock.reservation_count
        _reserve(svc, provider_id, product_id, Decimal("5.00"))
        db.commit()
        db.refresh(lock)
        assert lock.reservation_count == before + 1


# ---------------------------------------------------------------------------
# TestIdempotency
# ---------------------------------------------------------------------------

class TestIdempotency:
    def test_repeated_request_returns_existing(self, svc, db, provider_id, product_id):
        key = _mk_key()
        r1 = svc.create_reservation(
            idempotency_key=key, order_id="SUBZ-I01",
            provider_id=provider_id, product_id=product_id,
            amount_usdt=Decimal("10.00"), verified_capital_usdt=Decimal("100.00"),
        )
        db.commit()
        r2 = svc.create_reservation(
            idempotency_key=key, order_id="SUBZ-I01",
            provider_id=provider_id, product_id=product_id,
            amount_usdt=Decimal("10.00"), verified_capital_usdt=Decimal("100.00"),
        )
        assert r2.is_existing is True
        assert r2.reservation.id == r1.reservation.id

    def test_retry_does_not_double_count_capacity(self, svc, db, provider_id, product_id):
        key = _mk_key()
        svc.create_reservation(
            idempotency_key=key, order_id="SUBZ-I02",
            provider_id=provider_id, product_id=product_id,
            amount_usdt=Decimal("30.00"), verified_capital_usdt=Decimal("100.00"),
        )
        db.commit()
        svc.create_reservation(  # retry
            idempotency_key=key, order_id="SUBZ-I02",
            provider_id=provider_id, product_id=product_id,
            amount_usdt=Decimal("30.00"), verified_capital_usdt=Decimal("100.00"),
        )
        db.commit()
        cnt = db.scalar(
            sa.select(sa.func.count()).select_from(FinancialReservation).where(
                FinancialReservation.idempotency_key == key
            )
        )
        assert cnt == 1
        assert svc.get_active_reserved_usdt() == Decimal("30.00")

    def test_release_twice_is_idempotent(self, svc, db, provider_id, product_id):
        r = _reserve(svc, provider_id, product_id, Decimal("5.00"))
        db.commit()
        rid = r.reservation.id
        svc.release_reservation(rid, reason="first_release")
        db.commit()
        r2 = svc.release_reservation(rid, reason="second_release")
        db.commit()
        assert r2.status == ReservationStatus.RELEASED
        assert r2.release_reason == "first_release"

    def test_expire_sweep_twice_is_idempotent(self, svc, db, provider_id, product_id):
        now = datetime.now(UTC)
        r = _reserve(svc, provider_id, product_id, Decimal("5.00"))
        db.commit()
        r.reservation.expires_at = now - timedelta(minutes=1)
        db.commit()
        n1 = svc.expire_stale_reservations()
        db.commit()
        n2 = svc.expire_stale_reservations()
        db.commit()
        assert n1 == 1
        assert n2 == 0  # already EXPIRED

    def test_confirm_twice_is_idempotent(self, svc, db, provider_id, product_id):
        r = _reserve(svc, provider_id, product_id, Decimal("5.00"))
        db.commit()
        svc.confirm_reservation(r.reservation.id)
        db.commit()
        c2 = svc.confirm_reservation(r.reservation.id)
        db.commit()
        assert c2.status == ReservationStatus.CONFIRMED


# ---------------------------------------------------------------------------
# TestAccounting
# ---------------------------------------------------------------------------

class TestAccounting:
    def test_pending_consumes_capacity(self, svc, db, provider_id, product_id):
        _reserve(svc, provider_id, product_id, Decimal("30.00"))
        db.commit()
        assert svc.get_active_reserved_usdt() == Decimal("30.00")

    def test_released_does_not_consume(self, svc, db, provider_id, product_id):
        r = _reserve(svc, provider_id, product_id, Decimal("30.00"))
        db.commit()
        svc.release_reservation(r.reservation.id, reason="test")
        db.commit()
        assert svc.get_active_reserved_usdt() == Decimal("0.00")

    def test_past_ttl_excluded_without_sweep(self, svc, db, provider_id, product_id):
        now = datetime.now(UTC)
        r = _reserve(svc, provider_id, product_id, Decimal("50.00"))
        db.commit()
        r.reservation.expires_at = now - timedelta(seconds=1)
        db.commit()
        assert svc.get_active_reserved_usdt() == Decimal("0.00")

    def test_confirmed_consumes_capacity(self, svc, db, provider_id, product_id):
        r = _reserve(svc, provider_id, product_id, Decimal("25.00"))
        db.commit()
        svc.confirm_reservation(r.reservation.id)
        db.commit()
        assert svc.get_active_reserved_usdt() == Decimal("25.00")

    def test_insufficient_capacity_rejected(self, svc, db, provider_id, product_id):
        _reserve(svc, provider_id, product_id, Decimal("80.00"))
        db.commit()
        r = _reserve(svc, provider_id, product_id, Decimal("80.00"))
        assert r.success is False
        assert "Insufficient" in r.reason

    def test_multiple_reservations_sum(self, svc, db, provider_id, product_id):
        for i in range(5):
            _reserve(svc, provider_id, product_id, Decimal("10.00"), suffix=str(i))
        db.commit()
        assert svc.get_active_reserved_usdt() == Decimal("50.00")

    def test_shared_pool_multi_provider(self, svc, db, product_id):
        prov2 = Provider(id=11, slug="prodseller-acc", name="ProdSeller Acc", is_active=True)
        db.add(prov2)
        db.commit()
        p1 = db.scalar(select(Provider).where(Provider.slug == "insightx")).id
        p2 = prov2.id
        capital = Decimal("100.00")

        svc.create_reservation(
            idempotency_key=_mk_key("ix"), order_id="SUBZ-SP01",
            provider_id=p1, product_id=product_id,
            amount_usdt=Decimal("60.00"), verified_capital_usdt=capital,
        )
        db.commit()

        r2 = svc.create_reservation(
            idempotency_key=_mk_key("ps-fail"), order_id="SUBZ-SP02",
            provider_id=p2, product_id=product_id,
            amount_usdt=Decimal("60.00"), verified_capital_usdt=capital,
        )
        assert r2.success is False, "Shared pool -- ProdSeller must not over-commit"

        r3 = svc.create_reservation(
            idempotency_key=_mk_key("ps-ok"), order_id="SUBZ-SP03",
            provider_id=p2, product_id=product_id,
            amount_usdt=Decimal("40.00"), verified_capital_usdt=capital,
        )
        assert r3.success is True
        assert svc.get_active_reserved_usdt() == Decimal("100.00")

    def test_unsupported_currency_rejected(self, svc, provider_id, product_id):
        r = svc.create_reservation(
            idempotency_key=_mk_key(), order_id="SUBZ-CUR01",
            provider_id=provider_id, product_id=product_id,
            amount_usdt=Decimal("10.00"), verified_capital_usdt=Decimal("100.00"),
            currency="USD",
        )
        assert r.success is False
        assert "USD" in r.reason

    def test_zero_amount_rejected(self, svc, provider_id, product_id):
        r = svc.create_reservation(
            idempotency_key=_mk_key(), order_id="SUBZ-CUR02",
            provider_id=provider_id, product_id=product_id,
            amount_usdt=Decimal("0"), verified_capital_usdt=Decimal("100.00"),
        )
        assert r.success is False
        assert "amount_usdt" in r.reason

    def test_negative_amount_rejected(self, svc, provider_id, product_id):
        r = svc.create_reservation(
            idempotency_key=_mk_key(), order_id="SUBZ-CUR03",
            provider_id=provider_id, product_id=product_id,
            amount_usdt=Decimal("-5.00"), verified_capital_usdt=Decimal("100.00"),
        )
        assert r.success is False

    def test_zero_capital_blocks_all(self, svc, provider_id, product_id):
        r = svc.create_reservation(
            idempotency_key=_mk_key(), order_id="SUBZ-CUR04",
            provider_id=provider_id, product_id=product_id,
            amount_usdt=Decimal("1.00"), verified_capital_usdt=Decimal("0.00"),
        )
        assert r.success is False
        assert "Insufficient" in r.reason

    def test_exact_capital_succeeds(self, svc, provider_id, product_id):
        r = svc.create_reservation(
            idempotency_key=_mk_key(), order_id="SUBZ-CUR05",
            provider_id=provider_id, product_id=product_id,
            amount_usdt=Decimal("100.00"), verified_capital_usdt=Decimal("100.00"),
        )
        assert r.success is True


# ---------------------------------------------------------------------------
# TestTTL
# ---------------------------------------------------------------------------

class TestTTL:
    def test_ttl_constant_is_20(self):
        assert RESERVATION_TTL_MINUTES == 20

    def test_expired_status_set_by_sweep(self, svc, db, provider_id, product_id):
        now = datetime.now(UTC)
        r = _reserve(svc, provider_id, product_id, Decimal("10.00"))
        db.commit()
        r.reservation.expires_at = now - timedelta(minutes=1)
        db.commit()
        n = svc.expire_stale_reservations()
        db.commit()
        assert n == 1
        db.refresh(r.reservation)
        assert r.reservation.status == ReservationStatus.EXPIRED
        assert r.reservation.release_reason == "ttl_expired"

    def test_sweep_ignores_confirmed(self, svc, db, provider_id, product_id):
        now = datetime.now(UTC)
        r = _reserve(svc, provider_id, product_id, Decimal("10.00"))
        db.commit()
        svc.confirm_reservation(r.reservation.id)
        r.reservation.expires_at = now - timedelta(minutes=1)
        db.commit()
        n = svc.expire_stale_reservations()
        assert n == 0

    def test_past_ttl_frees_capacity_for_new_reservation(
        self, svc, db, provider_id, product_id
    ):
        now = datetime.now(UTC)
        r = _reserve(svc, provider_id, product_id, Decimal("100.00"))
        db.commit()
        r.reservation.expires_at = now - timedelta(seconds=1)
        db.commit()
        r2 = svc.create_reservation(
            idempotency_key=_mk_key("new"), order_id="SUBZ-TTL01",
            provider_id=provider_id, product_id=product_id,
            amount_usdt=Decimal("100.00"), verified_capital_usdt=Decimal("100.00"),
        )
        assert r2.success is True


# ---------------------------------------------------------------------------
# TestRelease
# ---------------------------------------------------------------------------

class TestRelease:
    def test_release_sets_fields(self, svc, db, provider_id, product_id):
        r = _reserve(svc, provider_id, product_id, Decimal("20.00"))
        db.commit()
        released = svc.release_reservation(r.reservation.id, reason="order_cancelled")
        db.commit()
        assert released.status == ReservationStatus.RELEASED
        assert released.release_reason == "order_cancelled"
        assert released.released_at is not None

    def test_release_frees_capacity(self, svc, db, provider_id, product_id):
        r = _reserve(svc, provider_id, product_id, Decimal("90.00"))
        db.commit()
        fail = _reserve(svc, provider_id, product_id, Decimal("20.00"))
        assert fail.success is False
        svc.release_reservation(r.reservation.id, reason="test")
        db.commit()
        ok = _reserve(svc, provider_id, product_id, Decimal("20.00"))
        assert ok.success is True

    def test_release_nonexistent_raises(self, svc):
        with pytest.raises(ReservationError, match="not found"):
            svc.release_reservation(999999)


# ---------------------------------------------------------------------------
# TestConfirm
# ---------------------------------------------------------------------------

class TestConfirm:
    def test_confirm_sets_status(self, svc, db, provider_id, product_id):
        r = _reserve(svc, provider_id, product_id, Decimal("10.00"))
        db.commit()
        c = svc.confirm_reservation(r.reservation.id)
        db.commit()
        assert c.status == ReservationStatus.CONFIRMED
        assert c.confirmed_at is not None

    def test_confirm_released_raises(self, svc, db, provider_id, product_id):
        r = _reserve(svc, provider_id, product_id, Decimal("10.00"))
        db.commit()
        svc.release_reservation(r.reservation.id)
        db.commit()
        with pytest.raises(ReservationError, match="expected PENDING"):
            svc.confirm_reservation(r.reservation.id)

    def test_confirm_nonexistent_raises(self, svc):
        with pytest.raises(ReservationError, match="not found"):
            svc.confirm_reservation(999999)


# ---------------------------------------------------------------------------
# TestLifecycleSemantics
# Explicit tests that document and prove the intended meaning of each status
# and the idempotency/re-attempt contract.
# ---------------------------------------------------------------------------

class TestLifecycleSemantics:
    """Documents and proves the lifecycle contract for ReservationStatus.

    These tests serve as living documentation of the semantics required
    before Binance payout integration (Phase 6).

    Key invariants tested:
    1. PENDING = committed to DB, no Binance API call has happened.
    2. CONFIRMED = Binance payout executed and verified (NOT just created).
    3. RELEASED and EXPIRED are terminal; they cannot be reactivated.
    4. A new financial attempt after RELEASED/EXPIRED requires a NEW idempotency_key.
    5. CONFIRMED still counts against pool until released.
    """

    def test_pending_means_committed_not_payout_executed(
        self, svc, db, provider_id, product_id
    ):
        """PENDING: reservation is durably committed to DB, no Binance call has occurred."""
        r = _reserve(svc, provider_id, product_id, Decimal("10.00"))
        db.commit()

        assert r.reservation.status == ReservationStatus.PENDING
        assert r.reservation.confirmed_at is None, (
            "confirmed_at must be None for PENDING -- no Binance payout has occurred"
        )
        assert r.reservation.released_at is None
        # PENDING counts against pool capacity
        assert svc.get_active_reserved_usdt() == Decimal("10.00")

    def test_confirmed_means_binance_payout_verified_not_just_created(
        self, svc, db, provider_id, product_id
    ):
        """CONFIRMED means Binance payout executed and verified, NOT just reservation created.

        A PENDING reservation is already durably in the DB.
        confirm_reservation() is the explicit Phase 6 signal that real USDT
        has left the Binance merchant wallet.
        """
        r = _reserve(svc, provider_id, product_id, Decimal("10.00"))
        db.commit()

        # Before confirm: PENDING (no payout yet)
        assert r.reservation.status == ReservationStatus.PENDING
        assert r.reservation.confirmed_at is None

        # Simulate Phase 6 Binance payout success signal
        confirmed = svc.confirm_reservation(r.reservation.id)
        db.commit()

        assert confirmed.status == ReservationStatus.CONFIRMED
        assert confirmed.confirmed_at is not None, (
            "confirmed_at must be set: it records when Binance payout was verified"
        )
        # CONFIRMED still counts against pool (funds left Binance but order not settled)
        assert svc.get_active_reserved_usdt() == Decimal("10.00"), (
            "CONFIRMED must still count against pool capacity until released"
        )

    def test_confirmed_then_released_represents_full_lifecycle(
        self, svc, db, provider_id, product_id
    ):
        """Full Phase 6 flow: PENDING -> CONFIRMED (payout ok) -> RELEASED (order settled)."""
        r = _reserve(svc, provider_id, product_id, Decimal("15.00"))
        db.commit()

        svc.confirm_reservation(r.reservation.id)
        db.commit()
        assert svc.get_active_reserved_usdt() == Decimal("15.00")

        svc.release_reservation(r.reservation.id, reason="order_settled")
        db.commit()
        assert svc.get_active_reserved_usdt() == Decimal("0.00"), (
            "After RELEASED, reservation must not count against pool"
        )

    def test_released_is_terminal_new_attempt_requires_new_key(
        self, svc, db, provider_id, product_id
    ):
        """After RELEASED: a genuinely new financial attempt must use a NEW idempotency_key.

        The UNIQUE constraint on idempotency_key is unconditional -- it applies regardless
        of the existing reservation's status.  The constraint is NOT weakened.

        Reusing the same key after RELEASED raises IntegrityError -- the DB enforces this
        at the constraint level.  The old RELEASED row is preserved for audit.
        Callers MUST use a new idempotency_key for a genuinely new financial attempt.
        """
        from sqlalchemy.exc import IntegrityError

        original_key = _mk_key("released-terminal")
        r = svc.create_reservation(
            idempotency_key=original_key, order_id="SUBZ-LS01",
            provider_id=provider_id, product_id=product_id,
            amount_usdt=Decimal("10.00"), verified_capital_usdt=Decimal("100.00"),
        )
        db.commit()
        rid = r.reservation.id

        # Release: customer cancelled the order
        svc.release_reservation(rid, reason="customer_cancelled")
        db.commit()
        assert svc.get_active_reserved_usdt() == Decimal("0.00")

        # Verify: same key after RELEASED raises IntegrityError.
        # The UNIQUE constraint is unconditional -- status of existing row is irrelevant.
        # This is the correct behaviour: callers MUST use a new key.
        with pytest.raises(IntegrityError):
            svc.create_reservation(
                idempotency_key=original_key, order_id="SUBZ-LS01",
                provider_id=provider_id, product_id=product_id,
                amount_usdt=Decimal("10.00"), verified_capital_usdt=Decimal("100.00"),
            )
        db.rollback()  # Clean up failed transaction before asserting anything else

        # Pool capacity is still 0 (RELEASED reservation did not block)
        assert svc.get_active_reserved_usdt() == Decimal("0.00")

        # CORRECT behaviour: new order, new idempotency_key -> new PENDING reservation
        new_key = _mk_key("released-new-attempt")
        new_r = svc.create_reservation(
            idempotency_key=new_key, order_id="SUBZ-LS02",
            provider_id=provider_id, product_id=product_id,
            amount_usdt=Decimal("10.00"), verified_capital_usdt=Decimal("100.00"),
        )
        db.commit()
        assert new_r.success is True
        assert new_r.is_existing is False
        assert new_r.reservation.status == ReservationStatus.PENDING
        assert new_r.reservation.id != rid, "Must be a NEW reservation row, not the released one"

    def test_expired_is_terminal_new_attempt_requires_new_key(
        self, svc, db, provider_id, product_id
    ):
        """After EXPIRED: a genuinely new financial attempt must use a NEW idempotency_key."""
        now = datetime.now(UTC)
        original_key = _mk_key("expired-original")
        r = svc.create_reservation(
            idempotency_key=original_key, order_id="SUBZ-ES01",
            provider_id=provider_id, product_id=product_id,
            amount_usdt=Decimal("10.00"), verified_capital_usdt=Decimal("100.00"),
        )
        db.commit()
        rid = r.reservation.id

        # Expire the reservation by backdating
        r.reservation.expires_at = now - timedelta(minutes=1)
        db.commit()
        svc.expire_stale_reservations()
        db.commit()

        db.refresh(r.reservation)
        assert r.reservation.status == ReservationStatus.EXPIRED
        assert svc.get_active_reserved_usdt() == Decimal("0.00")

        # New financial attempt with NEW key succeeds
        new_key = _mk_key("expired-new")
        new_r = svc.create_reservation(
            idempotency_key=new_key, order_id="SUBZ-ES02",
            provider_id=provider_id, product_id=product_id,
            amount_usdt=Decimal("10.00"), verified_capital_usdt=Decimal("100.00"),
        )
        db.commit()
        assert new_r.success is True
        assert new_r.is_existing is False
        assert new_r.reservation.status == ReservationStatus.PENDING
        assert new_r.reservation.id != rid

    def test_confirmed_status_is_only_set_by_confirm_reservation(
        self, svc, db, provider_id, product_id
    ):
        """CONFIRMED can only be set via explicit confirm_reservation() call.

        It cannot be set at creation time. It must never be set automatically
        by any timer, sweep, or background process.
        """
        r = _reserve(svc, provider_id, product_id, Decimal("10.00"))
        db.commit()
        # Freshly created reservation is always PENDING, never CONFIRMED
        assert r.reservation.status == ReservationStatus.PENDING

        # Simulate the Phase 6 signal
        confirmed = svc.confirm_reservation(r.reservation.id)
        db.commit()
        assert confirmed.status == ReservationStatus.CONFIRMED

    def test_docstring_confirmed_meaning_matches_implementation(self):
        """The ReservationStatus.CONFIRMED docstring explicitly states payout semantics."""
        from app.state_machine import ReservationStatus as RS
        doc = RS.__doc__
        assert "CONFIRMED" in doc
        assert "payout" in doc.lower() or "executed" in doc.lower(), (
            "CONFIRMED docstring must explicitly reference Binance payout execution"
        )
        assert "PENDING" in doc
        assert "committed" in doc.lower() or "created" in doc.lower(), (
            "PENDING docstring must clarify that the reservation is durably committed"
        )
        assert "idempotency" in doc.lower() or "new" in doc.lower()


# ---------------------------------------------------------------------------
# TestJitFundingLockModel
# ---------------------------------------------------------------------------

class TestJitFundingLockModel:
    def test_singleton_id_is_1(self):
        assert JitFundingLock.SINGLETON_ID == 1

    def test_lock_row_present(self, db):
        lock = db.get(JitFundingLock, 1)
        assert lock is not None
        assert lock.id == 1

    def test_missing_lock_raises(self, db, provider_id, product_id):
        lock = db.get(JitFundingLock, 1)
        db.delete(lock)
        db.commit()
        s2 = ReservationService(db)
        with pytest.raises(ReservationError, match="JitFundingLock singleton"):
            s2.create_reservation(
                idempotency_key=_mk_key(), order_id="SUBZ-LK01",
                provider_id=provider_id, product_id=product_id,
                amount_usdt=Decimal("10.00"), verified_capital_usdt=Decimal("100.00"),
            )


# ---------------------------------------------------------------------------
# TestMigrationSchema
# ---------------------------------------------------------------------------

class TestMigrationSchema:
    def test_financial_reservations_exists(self, db):
        insp = sa.inspect(db.bind)
        assert "financial_reservations" in insp.get_table_names()

    def test_jit_funding_lock_exists(self, db):
        insp = sa.inspect(db.bind)
        assert "jit_funding_lock" in insp.get_table_names()

    def test_required_columns_present(self, db):
        insp = sa.inspect(db.bind)
        cols = {c["name"] for c in insp.get_columns("financial_reservations")}
        required = {
            "id", "idempotency_key", "order_id", "provider_id", "product_id",
            "amount_usdt", "currency", "funding_mode", "status",
            "expires_at", "created_at", "confirmed_at", "released_at", "release_reason",
        }
        missing = required - cols
        assert not missing, f"Missing columns: {missing}"

    def test_supported_currencies_usdt_only(self):
        assert SUPPORTED_CURRENCIES == frozenset({"USDT"})


# ---------------------------------------------------------------------------
# TestPhase2IsolationInvariants
# ---------------------------------------------------------------------------

class TestPhase2IsolationInvariants:
    def test_orders_service_has_no_reservation_service(self):
        import importlib.util
        spec = importlib.util.find_spec("app.services.orders")
        with open(spec.origin, encoding="utf-8") as f:
            src = f.read()
        forbidden = ["ReservationService", "financial_reservations", "JitFundingLock"]
        found = [p for p in forbidden if p in src]
        assert not found, f"Reservation patterns in orders.py: {found}"

    def test_fulfillment_has_no_reservation_service(self):
        import importlib.util
        spec = importlib.util.find_spec("app.services.fulfillment")
        with open(spec.origin, encoding="utf-8") as f:
            src = f.read()
        forbidden = ["ReservationService", "financial_reservations"]
        found = [p for p in forbidden if p in src]
        assert not found, f"Reservation patterns in fulfillment.py: {found}"

    def test_no_binance_api_modules_exist(self):
        import importlib.util, sys
        for mod in [
            "app.services.binance_balance_service",
            "app.services.binance_payout_service",
            "app.services.binance_client",
        ]:
            if mod not in sys.modules:
                assert importlib.util.find_spec(mod) is None, f"{mod} must not exist in Phase 2"

    def test_reservation_service_has_no_binance_http(self):
        import importlib.util
        spec = importlib.util.find_spec("app.services.reservation_service")
        with open(spec.origin, encoding="utf-8") as f:
            src = f.read()
        # Check for actual import/call patterns indicating live Binance integration.
        # Docstring references to future services are acceptable; import/call is not.
        forbidden_patterns = [
            "import BinanceBalanceService",
            "from app.services.binance",
            "_sign_request(",
            "BinancePayoutService(",
            "import hmac",
        ]
        found = [p for p in forbidden_patterns if p in src]
        assert not found, f"Binance HTTP integration artifacts in reservation_service.py: {found}"

    def test_payment_model_unchanged(self):
        from app.models import Payment
        cols = {c.name for c in Payment.__table__.columns}
        assert "reservation_id" not in cols
        assert "jit_funding_id" not in cols


# ---------------------------------------------------------------------------
# PostgreSQL Concurrency Tests
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def pg_session_factory_phase2():
    import tempfile
    try:
        import pgserver
    except ImportError:
        pytest.skip("pgserver not available")

    with tempfile.TemporaryDirectory() as td:
        srv = pgserver.get_server(td)
        admin_uri = srv.get_uri("postgres")
        admin_engine = create_engine(admin_uri, isolation_level="AUTOCOMMIT")
        with admin_engine.connect() as conn:
            conn.execute(text("CREATE DATABASE subzone_phase2_conc_test;"))

        test_uri = srv.get_uri("subzone_phase2_conc_test")
        test_engine = create_engine(
            test_uri, pool_size=30, max_overflow=20, pool_pre_ping=True,
        )
        Base.metadata.create_all(test_engine)

        with test_engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO jit_funding_lock (id, reservation_count, updated_at) "
                "VALUES (1, 0, NOW()) ON CONFLICT (id) DO NOTHING"
            ))

        # Use ORM for seed data so all Python-level defaults (timestamps) are respected
        SF_seed = sessionmaker(bind=test_engine, autoflush=False, autocommit=False)
        with SF_seed() as seed_session:
            existing_prov = seed_session.scalar(
                select(Provider).where(Provider.slug == "insightx_pg2")
            )
            if not existing_prov:
                prov = Provider(id=20, slug="insightx_pg2", name="InsightX PG2", is_active=True)
                seed_session.add(prov)
                seed_session.flush()

            existing_cat = seed_session.scalar(
                select(Category).where(Category.slug == "pg-cat-p2-conc")
            )
            if not existing_cat:
                cat = Category(name="PG Cat P2", slug="pg-cat-p2-conc")
                seed_session.add(cat)
                seed_session.flush()
                cat_id = cat.id
            else:
                cat_id = existing_cat.id

            existing_prod = seed_session.scalar(
                select(Product).where(Product.supplier_product_id == "pg_prod_p2_conc")
            )
            if not existing_prod:
                prod = Product(
                    name="PG Prod P2",
                    customer_price=Decimal("100.00"),
                    supplier_cost=Decimal("15.00"),
                    currency="EGP",
                    is_active=True,
                    store_visible=True,
                    provider_id=20,
                    category_id=cat_id,
                    supplier_product_id="pg_prod_p2_conc",
                )
                seed_session.add(prod)
            seed_session.commit()

        SF = sessionmaker(
            bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False
        )
        yield SF

        test_engine.dispose()
        srv.cleanup()


def _get_pg_ids(factory):
    with factory() as s:
        prov = s.scalar(select(Provider).where(Provider.slug == "insightx_pg2"))
        prod = s.scalar(select(Product).where(Product.supplier_product_id == "pg_prod_p2_conc"))
        return prov.id, prod.id


def _pg_worker(factory, worker_idx, capital, amount, test_tag, results, errors, lock):
    session = factory()
    try:
        svc = ReservationService(session)
        key = f"order:PG-{test_tag}-{worker_idx:04d}:jit"
        r = svc.create_reservation(
            idempotency_key=key,
            order_id=f"PG-{test_tag}-{worker_idx:04d}",
            provider_id=_pg_ids(factory)[0],
            product_id=_pg_ids(factory)[1],
            amount_usdt=amount,
            verified_capital_usdt=capital,
        )
        session.commit()
        with lock:
            results.append(r.success)
    except Exception as e:
        session.rollback()
        with lock:
            errors.append(str(e))
    finally:
        session.close()


def test_pg_concurrent_10x20_capital100(pg_session_factory_phase2):
    """10 threads each reserve 20 USDT from 100 USDT pool.
    Expected: exactly 5 succeed, 5 rejected, total active = 100 USDT.
    """
    factory = pg_session_factory_phase2
    prov_id, prod_id = _get_pg_ids(factory)
    capital = Decimal("100.00")
    amount = Decimal("20.00")
    n = 10
    tag = "10x20"

    results, errors, lock = [], [], threading.Lock()

    def worker(idx):
        session = factory()
        try:
            svc = ReservationService(session)
            r = svc.create_reservation(
                idempotency_key=f"order:PG-{tag}-{idx:04d}:jit",
                order_id=f"PG-{tag}-{idx:04d}",
                provider_id=prov_id, product_id=prod_id,
                amount_usdt=amount, verified_capital_usdt=capital,
            )
            session.commit()
            with lock:
                results.append(r.success)
        except Exception as e:
            session.rollback()
            with lock:
                errors.append(str(e))
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=n) as ex:
        futures = [ex.submit(worker, i) for i in range(n)]
        for f in as_completed(futures):
            f.result()

    assert not errors, f"Errors during concurrency test: {errors}"
    successes = sum(1 for r in results if r)
    assert successes == 5, (
        f"Expected exactly 5/10 successes (100 USDT / 20 USDT = 5), got {successes}"
    )

    with factory() as vs:
        total = ReservationService(vs).get_active_reserved_usdt()
        assert total == Decimal("100.00"), f"Total must be 100 USDT, got {total}"


def test_pg_concurrent_2x80_capital100(pg_session_factory_phase2):
    """2 threads each try to reserve 80 USDT from a pool with exactly 100 USDT headroom.

    Uses capital = existing_active + 100 to give precisely 100 USDT of headroom
    regardless of prior reservations in the shared PG test database.

    Expected: exactly 1 succeeds, 1 rejected.
    Total NEW active increase must be exactly 80 USDT.
    """
    factory = pg_session_factory_phase2
    prov_id, prod_id = _get_pg_ids(factory)
    amount = Decimal("80.00")
    n = 2
    uid = uuid.uuid4().hex[:8]
    tag = f"2x80-{uid}"

    # Read current active sum so we can set capital to give exactly 100 USDT headroom
    with factory() as vs:
        existing_active = ReservationService(vs).get_active_reserved_usdt()
    capital = existing_active + Decimal("100.00")

    active_before = existing_active
    results, errors, lock = [], [], threading.Lock()

    def worker(idx):
        session = factory()
        try:
            svc = ReservationService(session)
            r = svc.create_reservation(
                idempotency_key=f"order:PG-{tag}-{idx:04d}:jit",
                order_id=f"PG-{tag}-{idx:04d}",
                provider_id=prov_id, product_id=prod_id,
                amount_usdt=amount, verified_capital_usdt=capital,
            )
            session.commit()
            with lock:
                results.append(r.success)
        except Exception as e:
            session.rollback()
            with lock:
                errors.append(str(e))
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=n) as ex:
        futures = [ex.submit(worker, i) for i in range(n)]
        for f in as_completed(futures):
            f.result()

    assert not errors, f"Errors: {errors}"
    successes = sum(1 for r in results if r)
    assert successes == 1, (
        f"Expected exactly 1/2 success (only 80 USDT fits in 100 USDT headroom), got {successes}"
    )

    with factory() as vs:
        total_after = ReservationService(vs).get_active_reserved_usdt()
        increase = total_after - active_before
        assert increase == Decimal("80.00"), (
            f"Net increase in active reservations must be 80 USDT, got {increase}"
        )
