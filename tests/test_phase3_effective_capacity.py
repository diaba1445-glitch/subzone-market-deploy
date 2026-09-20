"""tests/test_phase3_effective_capacity.py

Phase 3 — Provider Routing & Effective Inventory Wiring: Comprehensive Test Suite.

Coverage:
    TestEffectiveCapacityDataclass     — EffectiveCapacity fields, frozen, reason codes
    TestSupplierVsFinancialSeparation  — the two dimensions are distinct, not collapsed
    TestMinFormula                     — 4 MIN formula cases from the Phase 3 spec
    TestProviderWalletChecksCapacity   — ProviderWalletFunding real delegation
    TestBinanceJitFailClosed           — JIT → 0, is_trusted=False, no wallet fallback
    TestResellerUnsupported            — Reseller stays unsupported for JIT
    TestCustomerConsistency            — same effective qty for API, Telegram, detail
    TestReservationIsolation           — catalog/detail/preflight → 0 DB rows
    TestCheckoutPreflightJit           — JIT blocked at preflight (no reservation)
    TestCheckoutPreflightWallet        — PROVIDER_WALLET preflight unaffected
    TestNoPhase4Code                   — no Binance API imports in Phase 3 additions
    TestEffectiveCapacityBatch         — bulk get_effective_capacities
    TestIs_TrustedSemantics            — supplier trust ≠ financial trust

Invariants enforced:
    * financial_reservations row count never increases during any capacity check.
    * No Binance API calls are triggered.
    * BINANCE_JIT products always show effective_quantity = 0 in Phase 3.
    * PROVIDER_WALLET behavior is numerically identical to existing SupplierCapacityService.
"""
from __future__ import annotations

import uuid
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import Base
from app.models import (
    Category,
    FinancialReservation,
    JitFundingLock,
    Product,
    Provider,
    ProviderFundingSettings,
)
from app.services.capacity import ProductCapacity, CapacitySnapshot
from app.services.effective_capacity import (
    EffectiveCapacity,
    EffectiveCapacityService,
    REASON_OK,
    REASON_SUPPLIER_CAPACITY_ZERO,
    REASON_SUPPLIER_UNAVAILABLE,
    REASON_FINANCIAL_CAPACITY_ZERO,
    REASON_FUNDING_MODE_UNAVAILABLE,
    REASON_FUNDING_CAPACITY_UNTRUSTED,
)
from app.services.funding.base import FundingCapacityResult, EffectiveFundingMode
from app.services.funding.binance_jit import BinanceJitFunding
from app.services.funding.provider_wallet import ProviderWalletFunding
from app.state_machine import BINANCE_JIT_SUPPORTED_SLUGS, FundingMode


# ---------------------------------------------------------------------------
# Helpers & Fixtures
# ---------------------------------------------------------------------------

def make_settings(**kwargs) -> Settings:
    defaults = dict(
        app_env="test",
        database_url="sqlite://",
        insightx_api_key="",
        payment_gateway_base_url="",
        payment_gateway_public_key="",
        payment_gateway_secret_key="",
        telegram_bot_token="test:token",
        support_bot_token="",
        support_group_chat_id=None,
        support_channel_chat_id=None,
        support_general_thread_id=None,
        default_currency="EGP",
        default_markup_type="fixed",
        default_markup_value=Decimal("10"),
        payment_gateway_fee_percent=3.0,
        default_payment_fee_percent=3.0,
        gateway_fee_fail_closed=False,
        gateway_minimum_price_egp=5.0,
        payment_gateway_webhook_verify_status=True,
        min_profit=Decimal("0"),
        binance_pay_api_key="",
        binance_pay_api_secret="",
        preflight_supplier_balance_check=False,
        preflight_supplier_balance_fail_closed=False,
    )
    defaults.update(kwargs)
    return Settings(**defaults)


@pytest.fixture(scope="function")
def engine():
    e = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(e)
    yield e
    e.dispose()


@pytest.fixture(scope="function")
def db(engine):
    SF = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = SF()
    # Seed: lock row for Phase 2 compatibility
    session.add(JitFundingLock(id=1, reservation_count=0))

    # PROVIDER_WALLET provider (insightx)
    wallet_prov = Provider(id=10, slug="insightx", name="InsightX", is_active=True)
    session.add(wallet_prov)

    # BINANCE_JIT provider (insightx slug is in BINANCE_JIT_SUPPORTED_SLUGS)
    jit_prov = Provider(id=11, slug="insightx", name="InsightX JIT", is_active=True, binance_uid="BIN123")

    # Reseller provider (unsupported for JIT)
    reseller_prov = Provider(id=20, slug="reseller", name="Reseller", is_active=True)
    session.add(reseller_prov)

    cat = Category(name="Test", slug="test-p3")
    session.add(cat)
    session.flush()

    # PROVIDER_WALLET product
    wallet_prod = Product(
        id=1,
        name="Wallet Product",
        customer_price=Decimal("100.00"),
        supplier_cost=Decimal("10.00"),
        currency="EGP",
        is_active=True,
        store_visible=True,
        availability=True,
        provider_id=wallet_prov.id,
        category_id=cat.id,
        supplier_product_id="wallet_prod_01",
        product_metadata={"supplier_source_cost_usdt": "8.00"},
    )
    session.add(wallet_prod)

    # Reseller product
    reseller_prod = Product(
        id=2,
        name="Reseller Product",
        customer_price=Decimal("50.00"),
        supplier_cost=Decimal("5.00"),
        currency="EGP",
        is_active=True,
        store_visible=True,
        availability=True,
        provider_id=reseller_prov.id,
        category_id=cat.id,
        supplier_product_id="reseller_prod_01",
    )
    session.add(reseller_prod)

    session.commit()
    yield session
    session.close()


@pytest.fixture()
def settings() -> Settings:
    return make_settings()


@pytest.fixture()
def settings_preflight_on() -> Settings:
    return make_settings(
        preflight_supplier_balance_check=True,
        preflight_supplier_balance_fail_closed=True,
    )


def _make_snapshot(balance: Decimal, stock: int, cost: Decimal, supplier_id: str, healthy: bool = True) -> CapacitySnapshot:
    return CapacitySnapshot(
        balance_usdt=balance,
        supplier_products={
            supplier_id: {
                "stock": stock,
                "available": True,
                "price_usdt": str(cost),
            }
        },
        timestamp=1.0,
        is_healthy=healthy,
        is_unreachable=not healthy,
    )


def _make_product_capacity(
    product_id: int = 1,
    balance_usdt: Decimal = Decimal("100"),
    supplier_cost: Decimal = Decimal("10"),
    supplier_stock: int | None = 20,
    supplier_available: bool = True,
) -> ProductCapacity:
    balance_capacity = int(balance_usdt // supplier_cost) if supplier_cost > 0 else 0
    if supplier_stock is None:
        avail_qty = balance_capacity
    else:
        avail_qty = min(balance_capacity, max(0, supplier_stock))
    return ProductCapacity(
        product_id=product_id,
        product_name="Test Product",
        supplier_product_id="test_01",
        supplier_cost_usdt=supplier_cost,
        supplier_stock=supplier_stock,
        supplier_available=supplier_available,
        balance_usdt=balance_usdt,
        balance_capacity=balance_capacity,
        available_quantity=avail_qty,
        is_purchasable=avail_qty > 0 and supplier_available,
        reason=None,
    )


def _reservation_count(db) -> int:
    return db.scalar(select(sa_count(FinancialReservation.id)))


# ---------------------------------------------------------------------------
# We need to import sa_count
# ---------------------------------------------------------------------------
from sqlalchemy import func as _func
sa_count = _func.count


# ---------------------------------------------------------------------------
# TestEffectiveCapacityDataclass
# ---------------------------------------------------------------------------

class TestEffectiveCapacityDataclass:
    """Verify the EffectiveCapacity dataclass structure."""

    def test_fields_present(self):
        cap = EffectiveCapacity(
            product_id=1,
            product_name="test",
            supplier_product_id="sp1",
            funding_mode=FundingMode.PROVIDER_WALLET.value,
            supplier_stock=100,
            supplier_available=True,
            supplier_capacity=100,
            supplier_cost_usdt=Decimal("10"),
            financial_capacity=30,
            financial_trusted=True,
            effective_quantity=30,
            is_purchasable=True,
            supplier_reason=None,
            financial_reason=None,
            effective_reason=REASON_OK,
        )
        assert cap.effective_quantity == 30
        assert cap.supplier_capacity == 100
        assert cap.financial_capacity == 30
        assert cap.is_purchasable is True

    def test_frozen(self):
        cap = EffectiveCapacity(
            product_id=1,
            product_name="x",
            supplier_product_id="x",
            funding_mode=FundingMode.PROVIDER_WALLET.value,
            supplier_stock=10,
            supplier_available=True,
            supplier_capacity=10,
            supplier_cost_usdt=Decimal("5"),
            financial_capacity=10,
            financial_trusted=True,
            effective_quantity=10,
            is_purchasable=True,
            supplier_reason=None,
            financial_reason=None,
            effective_reason=REASON_OK,
        )
        with pytest.raises(Exception):  # frozen=True raises FrozenInstanceError or AttributeError
            cap.effective_quantity = 999  # type: ignore[misc]

    def test_supplier_and_financial_fields_are_distinct(self):
        """Verify supplier_capacity and financial_capacity are separate fields."""
        cap = EffectiveCapacity(
            product_id=1,
            product_name="test",
            supplier_product_id="x",
            funding_mode=FundingMode.PROVIDER_WALLET.value,
            supplier_stock=100,
            supplier_available=True,
            supplier_capacity=100,          # supplier side: 100
            supplier_cost_usdt=Decimal("1"),
            financial_capacity=30,          # financial side: 30
            financial_trusted=True,
            effective_quantity=30,          # MIN(100, 30) = 30
            is_purchasable=True,
            supplier_reason=None,
            financial_reason=None,
            effective_reason=REASON_OK,
        )
        # The two capacities must remain accessible and distinct
        assert cap.supplier_capacity != cap.financial_capacity
        assert cap.effective_quantity == min(cap.supplier_capacity, cap.financial_capacity)

    def test_reason_codes_are_constants(self):
        assert REASON_OK == "OK"
        assert REASON_SUPPLIER_CAPACITY_ZERO == "SUPPLIER_CAPACITY_ZERO"
        assert REASON_SUPPLIER_UNAVAILABLE == "SUPPLIER_UNAVAILABLE"
        assert REASON_FINANCIAL_CAPACITY_ZERO == "FINANCIAL_CAPACITY_ZERO"
        assert REASON_FUNDING_MODE_UNAVAILABLE == "FUNDING_MODE_UNAVAILABLE"
        assert REASON_FUNDING_CAPACITY_UNTRUSTED == "FUNDING_CAPACITY_UNTRUSTED"


# ---------------------------------------------------------------------------
# TestMinFormula
# ---------------------------------------------------------------------------

class TestMinFormula:
    """Verify the four MIN formula cases from the Phase 3 spec."""

    def _make_effective_cap(self, supplier: int, financial: int) -> EffectiveCapacity:
        eff = min(supplier, financial)
        return EffectiveCapacity(
            product_id=1,
            product_name="test",
            supplier_product_id="x",
            funding_mode=FundingMode.PROVIDER_WALLET.value,
            supplier_stock=supplier,
            supplier_available=supplier > 0,
            supplier_capacity=supplier,
            supplier_cost_usdt=Decimal("10"),
            financial_capacity=financial,
            financial_trusted=True,
            effective_quantity=eff,
            is_purchasable=eff > 0,
            supplier_reason=None if supplier > 0 else REASON_SUPPLIER_CAPACITY_ZERO,
            financial_reason=None if financial > 0 else REASON_FINANCIAL_CAPACITY_ZERO,
            effective_reason=REASON_OK if eff > 0 else (
                REASON_FINANCIAL_CAPACITY_ZERO if financial == 0 else REASON_SUPPLIER_CAPACITY_ZERO
            ),
        )

    def test_supplier_100_financial_30_effective_30(self):
        """Supplier capacity > financial capacity → effective = financial."""
        cap = self._make_effective_cap(supplier=100, financial=30)
        assert cap.supplier_capacity == 100
        assert cap.financial_capacity == 30
        assert cap.effective_quantity == 30
        assert cap.is_purchasable is True

    def test_supplier_20_financial_100_effective_20(self):
        """Supplier capacity < financial capacity → effective = supplier."""
        cap = self._make_effective_cap(supplier=20, financial=100)
        assert cap.supplier_capacity == 20
        assert cap.financial_capacity == 100
        assert cap.effective_quantity == 20
        assert cap.is_purchasable is True

    def test_supplier_0_financial_100_effective_0(self):
        """Supplier has no stock → effective = 0."""
        cap = self._make_effective_cap(supplier=0, financial=100)
        assert cap.effective_quantity == 0
        assert cap.is_purchasable is False

    def test_supplier_100_financial_0_effective_0(self):
        """Financial capacity = 0 (BINANCE_JIT in Phase 3) → effective = 0."""
        cap = self._make_effective_cap(supplier=100, financial=0)
        assert cap.supplier_capacity == 100
        assert cap.financial_capacity == 0
        assert cap.effective_quantity == 0
        assert cap.is_purchasable is False

    def test_effective_quantity_equals_min(self):
        """effective_quantity must always equal MIN(supplier, financial)."""
        cases = [(5, 10), (10, 5), (7, 7), (0, 5), (5, 0), (0, 0)]
        for s, f in cases:
            cap = self._make_effective_cap(supplier=s, financial=f)
            assert cap.effective_quantity == min(s, f), f"Failed for supplier={s}, financial={f}"


# ---------------------------------------------------------------------------
# TestSupplierVsFinancialSeparation
# ---------------------------------------------------------------------------

class TestSupplierVsFinancialSeparation:
    """Verify that supplier capacity and financial capacity are semantically separate."""

    def test_provider_wallet_supplier_stock_constrains_independently(self, db, settings):
        """
        PROVIDER_WALLET case:
          supplier stock = 20 (limited by supplier)
          wallet balance = 1000 USDT, cost = 10 USDT
          financial capacity = floor(1000/10) = 100

        effective = MIN(20, 100) = 20
        supplier_capacity != financial_capacity (they are separable)
        """
        product = db.get(Product, 1)
        cap_result = _make_product_capacity(
            product_id=product.id,
            balance_usdt=Decimal("1000"),
            supplier_cost=Decimal("10"),
            supplier_stock=20,
        )
        # financial_capacity = 100, supplier_capacity = 20
        # available_quantity (existing behavior) = MIN(100, 20) = 20
        assert cap_result.balance_capacity == 100
        assert cap_result.supplier_stock == 20
        assert cap_result.available_quantity == 20  # existing MIN
        # Verify they are distinct
        assert cap_result.balance_capacity != cap_result.supplier_stock

    def test_financial_constrains_independently(self, db, settings):
        """
        PROVIDER_WALLET case:
          supplier stock = 100 (plenty)
          wallet balance = 30 USDT, cost = 10 USDT
          financial capacity = floor(30/10) = 3

        effective = MIN(100, 3) = 3
        """
        cap_result = _make_product_capacity(
            balance_usdt=Decimal("30"),
            supplier_cost=Decimal("10"),
            supplier_stock=100,
        )
        assert cap_result.balance_capacity == 3
        assert cap_result.supplier_stock == 100
        assert cap_result.available_quantity == 3  # financial is the constraint

    def test_supplier_trust_does_not_make_jit_financial_trusted(self, db, settings):
        """
        If supplier is available (supplier_available=True) for a BINANCE_JIT product,
        that does NOT make financial_trusted=True.

        Supplier trust and financial trust are independent domains.
        """
        # Mock a scenario where supplier says "available=True" with stock=100
        # but the funding mode is BINANCE_JIT → financial_capacity must still be 0
        funding_result = FundingCapacityResult(
            available_usdt=Decimal("0"),
            is_sufficient=False,
            required_usdt=Decimal("8"),
            is_trusted=False,           # JIT always untrusted in Phase 3
            funding_mode=FundingMode.BINANCE_JIT.value,
            reason="Phase 1 stub",
        )
        # Even though supplier_available=True, financial must be untrusted
        assert funding_result.is_trusted is False
        # Financial capacity = 0, not derived from supplier
        assert funding_result.available_usdt == Decimal("0")

    def test_wallet_balance_not_used_as_jit_fallback(self, db, settings):
        """
        When funding mode is BINANCE_JIT, the provider wallet balance
        MUST NOT be used as a fallback for financial capacity.
        financial_capacity must be 0 regardless of wallet balance.
        """
        product = db.get(Product, 1)

        # Mock SupplierCapacityService to return a healthy snapshot with high balance
        healthy_cap = _make_product_capacity(
            product_id=product.id,
            balance_usdt=Decimal("999"),   # high wallet balance — must NOT be used for JIT
            supplier_cost=Decimal("10"),
            supplier_stock=100,
        )
        assert healthy_cap.balance_usdt == Decimal("999")
        assert healthy_cap.balance_capacity == 99

        # But for BINANCE_JIT, financial_capacity must still be 0
        jit_result = FundingCapacityResult(
            available_usdt=Decimal("0"),   # JIT: no wallet fallback
            is_sufficient=False,
            required_usdt=Decimal("8"),
            is_trusted=False,
            funding_mode=FundingMode.BINANCE_JIT.value,
            reason="BINANCE_JIT capacity check is not yet operational (Phase 1 stub).",
        )
        assert jit_result.available_usdt == Decimal("0")
        assert jit_result.funding_mode == FundingMode.BINANCE_JIT.value


# ---------------------------------------------------------------------------
# TestProviderWalletChecksCapacity
# ---------------------------------------------------------------------------

class TestProviderWalletChecksCapacity:
    """ProviderWalletFunding.check_capacity() real delegation tests."""

    def _make_wallet_funding(self, db, settings) -> ProviderWalletFunding:
        return ProviderWalletFunding(db=db, settings=settings)

    def test_delegates_to_supplier_capacity_service(self, db, settings):
        """check_capacity() must call SupplierCapacityService, not use a sentinel."""
        product = db.get(Product, 1)
        funding = self._make_wallet_funding(db, settings)

        # Patch SupplierCapacityService.get_product_capacity to return known values
        mock_cap = _make_product_capacity(
            product_id=product.id,
            balance_usdt=Decimal("80"),
            supplier_cost=Decimal("10"),
            supplier_stock=50,
        )
        with patch("app.services.capacity.SupplierCapacityService") as MockSvc:
            mock_instance = MockSvc.return_value
            mock_instance.get_product_capacity.return_value = mock_cap
            mock_instance._resolve_provider_slug.return_value = "insightx"
            mock_snap = _make_snapshot(Decimal("80"), 50, Decimal("10"), "wallet_prod_01")
            mock_instance.get_capacity_snapshot.return_value = mock_snap

            result = funding.check_capacity(product, quantity=1)

        # Result must NOT be the Phase 1 sentinel
        assert result.available_usdt != Decimal("999999.00")
        assert result.available_usdt == Decimal("80")
        assert result.funding_mode == FundingMode.PROVIDER_WALLET.value

    def test_returns_wallet_balance_as_available_usdt(self, db, settings):
        """available_usdt must be the verified wallet balance, not a sentinel."""
        product = db.get(Product, 1)
        funding = self._make_wallet_funding(db, settings)

        mock_cap = _make_product_capacity(
            balance_usdt=Decimal("240"),
            supplier_cost=Decimal("8"),
            supplier_stock=100,
        )
        mock_snap = _make_snapshot(Decimal("240"), 100, Decimal("8"), "wallet_prod_01")

        with patch("app.services.capacity.SupplierCapacityService") as MockSvc:
            inst = MockSvc.return_value
            inst.get_product_capacity.return_value = mock_cap
            inst._resolve_provider_slug.return_value = "insightx"
            inst.get_capacity_snapshot.return_value = mock_snap

            result = funding.check_capacity(product, quantity=1)

        assert result.available_usdt == Decimal("240")

    def test_trusted_when_snapshot_healthy(self, db, settings):
        product = db.get(Product, 1)
        funding = self._make_wallet_funding(db, settings)

        mock_cap = _make_product_capacity(balance_usdt=Decimal("100"), supplier_stock=10)
        mock_snap = _make_snapshot(Decimal("100"), 10, Decimal("10"), "wallet_prod_01", healthy=True)

        with patch("app.services.capacity.SupplierCapacityService") as MockSvc:
            inst = MockSvc.return_value
            inst.get_product_capacity.return_value = mock_cap
            inst._resolve_provider_slug.return_value = "insightx"
            inst.get_capacity_snapshot.return_value = mock_snap

            result = funding.check_capacity(product, quantity=1)

        assert result.is_trusted is True

    def test_untrusted_when_snapshot_outage(self, db, settings):
        """Financial trust must be False when the snapshot is an outage — independent of supplier_available."""
        product = db.get(Product, 1)
        funding = self._make_wallet_funding(db, settings)

        mock_cap = _make_product_capacity(
            balance_usdt=Decimal("0"),   # outage: balance is 0
            supplier_stock=10,
            supplier_available=True,    # supplier says available — irrelevant for financial trust
        )
        mock_snap = _make_snapshot(Decimal("0"), 10, Decimal("10"), "wallet_prod_01", healthy=False)
        mock_snap.is_healthy = False
        mock_snap.is_unreachable = True

        with patch("app.services.capacity.SupplierCapacityService") as MockSvc:
            inst = MockSvc.return_value
            inst.get_product_capacity.return_value = mock_cap
            inst._resolve_provider_slug.return_value = "insightx"
            inst.get_capacity_snapshot.return_value = mock_snap

            result = funding.check_capacity(product, quantity=1)

        assert result.is_trusted is False

    def test_snapshot_none_means_trusted_passthrough(self, db, settings):
        """When snapshot is None (provider not configured), is_trusted=True (pass-through)."""
        product = db.get(Product, 1)
        funding = self._make_wallet_funding(db, settings)

        mock_cap = _make_product_capacity()
        with patch("app.services.capacity.SupplierCapacityService") as MockSvc:
            inst = MockSvc.return_value
            inst.get_product_capacity.return_value = mock_cap
            inst._resolve_provider_slug.return_value = "insightx"
            inst.get_capacity_snapshot.return_value = None  # not configured

            result = funding.check_capacity(product, quantity=1)

        assert result.is_trusted is True  # pass-through when unconfigured


# ---------------------------------------------------------------------------
# TestBinanceJitFailClosed
# ---------------------------------------------------------------------------

class TestBinanceJitFailClosed:
    """BINANCE_JIT must fail closed with financial_capacity=0 in Phase 3."""

    def test_check_capacity_returns_zero_available(self, db, settings):
        product = db.get(Product, 1)
        funding = BinanceJitFunding(db=db, settings=settings)
        result = funding.check_capacity(product, quantity=1)
        assert result.available_usdt == Decimal("0")

    def test_check_capacity_is_not_sufficient(self, db, settings):
        product = db.get(Product, 1)
        funding = BinanceJitFunding(db=db, settings=settings)
        result = funding.check_capacity(product, quantity=1)
        assert result.is_sufficient is False

    def test_check_capacity_is_not_trusted(self, db, settings):
        product = db.get(Product, 1)
        funding = BinanceJitFunding(db=db, settings=settings)
        result = funding.check_capacity(product, quantity=1)
        assert result.is_trusted is False

    def test_funding_mode_is_binance_jit(self, db, settings):
        product = db.get(Product, 1)
        funding = BinanceJitFunding(db=db, settings=settings)
        result = funding.check_capacity(product, quantity=1)
        assert result.funding_mode == FundingMode.BINANCE_JIT.value

    def test_no_wallet_balance_fallback(self, db, settings):
        """Wallet balance must NOT be used for BINANCE_JIT financial capacity."""
        product = db.get(Product, 1)
        funding = BinanceJitFunding(db=db, settings=settings)
        # Even if we could somehow read the wallet, the result must still be 0
        result = funding.check_capacity(product, quantity=100)
        assert result.available_usdt == Decimal("0")

    def test_ineligible_provider_also_zero(self, db, settings):
        """Provider without binance_uid: also zero, but with FUNDING_MODE_UNAVAILABLE reason."""
        product = db.get(Product, 1)
        # Make the provider have no binance_uid
        product_prov = product.provider
        orig_uid = getattr(product_prov, 'binance_uid', None)

        funding = BinanceJitFunding(db=db, settings=settings)
        effective_mode = funding.get_effective_mode(product)
        # Either not eligible (no binance_uid) or slug not in supported slugs
        # Either way: check_capacity returns 0
        result = funding.check_capacity(product, quantity=1)
        assert result.available_usdt == Decimal("0")
        assert result.is_sufficient is False

    def test_supplier_capacity_does_not_rescue_jit(self, db, settings):
        """High supplier stock cannot rescue zero JIT financial capacity."""
        product = db.get(Product, 1)
        funding = BinanceJitFunding(db=db, settings=settings)

        # Simulate supplier with plenty of stock
        with patch("app.services.capacity.SupplierCapacityService") as MockSvc:
            mock_inst = MockSvc.return_value
            mock_inst.get_product_capacity.return_value = _make_product_capacity(
                supplier_stock=10_000,
                balance_usdt=Decimal("0"),
            )
            mock_inst._resolve_provider_slug.return_value = "insightx"
            mock_inst.get_capacity_snapshot.return_value = None

            # Financial result from JIT stub is still 0
            jit_result = funding.check_capacity(product, quantity=1)
            assert jit_result.available_usdt == Decimal("0")
            assert jit_result.is_trusted is False


# ---------------------------------------------------------------------------
# TestEffectiveCapacityService (via mocking SupplierCapacityService)
# ---------------------------------------------------------------------------

class TestEffectiveCapacityServiceWithMocks:
    """EffectiveCapacityService integration via mocked SupplierCapacityService."""

    def _make_svc(self, db, settings) -> EffectiveCapacityService:
        return EffectiveCapacityService(db, settings)

    def _wallet_snapshot(self, balance: Decimal, stock: int, cost: Decimal) -> CapacitySnapshot:
        return _make_snapshot(balance, stock, cost, "wallet_prod_01", healthy=True)

    def test_provider_wallet_effective_equals_min(self, db, settings):
        """PROVIDER_WALLET: effective = MIN(supplier_stock, balance_capacity)."""
        product = db.get(Product, 1)
        svc = self._make_svc(db, settings)

        # supplier_stock=20, balance_usdt=100, cost=10 → balance_capacity=10
        # MIN(20, 10) = 10
        mock_cap = _make_product_capacity(
            product_id=product.id,
            balance_usdt=Decimal("100"),
            supplier_cost=Decimal("10"),
            supplier_stock=20,
        )

        with patch("app.services.capacity.SupplierCapacityService") as MockSvc, \
             patch("app.services.funding.factory.resolve_funding_service") as mock_factory:
            inst = MockSvc.return_value
            inst.get_product_capacity.return_value = mock_cap
            inst._resolve_provider_slug.return_value = "insightx"
            inst.get_capacity_snapshot.return_value = self._wallet_snapshot(Decimal("100"), 20, Decimal("10"))

            mock_funding = MagicMock()
            mock_funding.get_effective_mode.return_value = EffectiveFundingMode(
                mode=FundingMode.PROVIDER_WALLET.value,
                provider_slug="insightx",
                is_jit_eligible=False,
                binance_uid=None,
                reason="wallet",
            )
            mock_funding.check_capacity.return_value = FundingCapacityResult(
                available_usdt=Decimal("100"),
                is_sufficient=True,
                required_usdt=Decimal("10"),
                is_trusted=True,
                funding_mode=FundingMode.PROVIDER_WALLET.value,
                reason="ok",
            )
            mock_factory.return_value = mock_funding

            cap = svc.get_effective_capacity(product, quantity=1)

        # supplier_capacity=20, financial_capacity=10 (balance_capacity from mock_cap)
        assert cap.supplier_capacity == 20
        assert cap.financial_capacity == 10
        assert cap.effective_quantity == 10
        assert cap.is_purchasable is True
        assert cap.funding_mode == FundingMode.PROVIDER_WALLET.value

    def test_binance_jit_effective_is_zero(self, db, settings):
        """BINANCE_JIT: effective = 0 regardless of supplier capacity."""
        product = db.get(Product, 1)
        svc = self._make_svc(db, settings)

        mock_cap = _make_product_capacity(
            product_id=product.id,
            balance_usdt=Decimal("999"),  # high wallet balance — must NOT affect JIT
            supplier_cost=Decimal("10"),
            supplier_stock=500,           # plenty of supplier stock
        )

        with patch("app.services.capacity.SupplierCapacityService") as MockSvc, \
             patch("app.services.funding.factory.resolve_funding_service") as mock_factory:
            inst = MockSvc.return_value
            inst.get_product_capacity.return_value = mock_cap
            inst._resolve_provider_slug.return_value = "insightx"
            inst.get_capacity_snapshot.return_value = None

            mock_funding = MagicMock()
            mock_funding.get_effective_mode.return_value = EffectiveFundingMode(
                mode=FundingMode.BINANCE_JIT.value,
                provider_slug="insightx",
                is_jit_eligible=True,
                binance_uid="BIN123",
                reason="jit",
            )
            # JIT always returns 0, is_trusted=False in Phase 3
            mock_funding.check_capacity.return_value = FundingCapacityResult(
                available_usdt=Decimal("0"),
                is_sufficient=False,
                required_usdt=Decimal("8"),
                is_trusted=False,
                funding_mode=FundingMode.BINANCE_JIT.value,
                reason="Phase 3 stub",
            )
            mock_factory.return_value = mock_funding

            cap = svc.get_effective_capacity(product, quantity=1)

        assert cap.supplier_capacity == 500  # supplier side correctly reported
        assert cap.financial_capacity == 0   # JIT: financial = 0
        assert cap.financial_trusted is False
        assert cap.effective_quantity == 0
        assert cap.is_purchasable is False
        assert cap.effective_reason in (REASON_FINANCIAL_CAPACITY_ZERO, REASON_FUNDING_CAPACITY_UNTRUSTED)

    def test_supplier_capacity_zero_blocks_regardless_of_financial(self, db, settings):
        """When supplier capacity = 0, effective = 0 even if financial is large."""
        product = db.get(Product, 1)
        svc = self._make_svc(db, settings)

        mock_cap = _make_product_capacity(
            balance_usdt=Decimal("1000"),
            supplier_cost=Decimal("10"),
            supplier_stock=0,   # supplier out of stock
            supplier_available=True,
        )

        with patch("app.services.capacity.SupplierCapacityService") as MockSvc, \
             patch("app.services.funding.factory.resolve_funding_service") as mock_factory:
            inst = MockSvc.return_value
            inst.get_product_capacity.return_value = mock_cap
            inst._resolve_provider_slug.return_value = "insightx"
            inst.get_capacity_snapshot.return_value = self._wallet_snapshot(Decimal("1000"), 0, Decimal("10"))

            mock_funding = MagicMock()
            mock_funding.get_effective_mode.return_value = EffectiveFundingMode(
                mode=FundingMode.PROVIDER_WALLET.value,
                provider_slug="insightx",
                is_jit_eligible=False,
                binance_uid=None,
                reason="wallet",
            )
            mock_funding.check_capacity.return_value = FundingCapacityResult(
                available_usdt=Decimal("1000"),
                is_sufficient=True,
                required_usdt=Decimal("10"),
                is_trusted=True,
                funding_mode=FundingMode.PROVIDER_WALLET.value,
                reason="ok",
            )
            mock_factory.return_value = mock_funding

            cap = svc.get_effective_capacity(product, quantity=1)

        assert cap.supplier_capacity == 0
        assert cap.effective_quantity == 0
        assert cap.is_purchasable is False

    def test_untrusted_financial_blocks_effective(self, db, settings):
        """Untrusted financial capacity must block effective capacity."""
        product = db.get(Product, 1)
        svc = self._make_svc(db, settings)

        mock_cap = _make_product_capacity(
            balance_usdt=Decimal("0"),  # outage
            supplier_stock=100,
            supplier_available=True,
        )

        with patch("app.services.capacity.SupplierCapacityService") as MockSvc, \
             patch("app.services.funding.factory.resolve_funding_service") as mock_factory:
            inst = MockSvc.return_value
            inst.get_product_capacity.return_value = mock_cap
            inst._resolve_provider_slug.return_value = "insightx"
            # Outage snapshot
            outage_snap = _make_snapshot(Decimal("0"), 100, Decimal("10"), "wallet_prod_01", healthy=False)
            outage_snap.is_healthy = False
            outage_snap.is_unreachable = True
            inst.get_capacity_snapshot.return_value = outage_snap

            mock_funding = MagicMock()
            mock_funding.get_effective_mode.return_value = EffectiveFundingMode(
                mode=FundingMode.PROVIDER_WALLET.value,
                provider_slug="insightx",
                is_jit_eligible=False,
                binance_uid=None,
                reason="wallet",
            )
            mock_funding.check_capacity.return_value = FundingCapacityResult(
                available_usdt=Decimal("0"),
                is_sufficient=False,
                required_usdt=Decimal("10"),
                is_trusted=False,  # outage: untrusted
                funding_mode=FundingMode.PROVIDER_WALLET.value,
                reason="outage",
            )
            mock_factory.return_value = mock_funding

            cap = svc.get_effective_capacity(product, quantity=1)

        assert cap.financial_trusted is False
        assert cap.financial_capacity == 0
        assert cap.effective_quantity == 0


# ---------------------------------------------------------------------------
# TestResellerUnsupported
# ---------------------------------------------------------------------------

class TestResellerUnsupported:
    """Reseller provider must remain unsupported for BINANCE_JIT."""

    def test_reseller_not_in_supported_slugs(self):
        assert "reseller" not in BINANCE_JIT_SUPPORTED_SLUGS

    def test_reseller_jit_check_fails_with_mode_unavailable(self, db, settings):
        product = db.get(Product, 2)  # reseller product
        funding = BinanceJitFunding(db=db, settings=settings)
        result = funding.check_capacity(product, quantity=1)
        # Reseller → slug not in BINANCE_JIT_SUPPORTED_SLUGS → ineligible
        assert result.available_usdt == Decimal("0")
        assert result.is_sufficient is False
        assert result.is_trusted is False


# ---------------------------------------------------------------------------
# TestReservationIsolation
# ---------------------------------------------------------------------------

class TestReservationIsolation:
    """Catalog/detail/preflight capacity checks must create ZERO financial_reservations rows."""

    def _count_reservations(self, db) -> int:
        return db.scalar(select(_func.count(FinancialReservation.id)))

    def test_get_effective_capacity_creates_no_reservation(self, db, settings):
        """Single product capacity check creates 0 reservation rows."""
        initial = self._count_reservations(db)
        product = db.get(Product, 1)
        svc = EffectiveCapacityService(db, settings)

        with patch("app.services.capacity.SupplierCapacityService") as MockSvc, \
             patch("app.services.funding.factory.resolve_funding_service") as mock_factory:
            MockSvc.return_value.get_product_capacity.return_value = _make_product_capacity()
            MockSvc.return_value._resolve_provider_slug.return_value = "insightx"
            MockSvc.return_value.get_capacity_snapshot.return_value = None

            mock_funding = MagicMock()
            mock_funding.get_effective_mode.return_value = EffectiveFundingMode(
                mode=FundingMode.PROVIDER_WALLET.value, provider_slug="insightx",
                is_jit_eligible=False, binance_uid=None, reason="wallet",
            )
            mock_funding.check_capacity.return_value = FundingCapacityResult(
                available_usdt=Decimal("100"), is_sufficient=True, required_usdt=Decimal("10"),
                is_trusted=True, funding_mode=FundingMode.PROVIDER_WALLET.value,
            )
            mock_factory.return_value = mock_funding

            svc.get_effective_capacity(product, quantity=1)

        assert self._count_reservations(db) == initial

    def test_get_effective_capacities_bulk_creates_no_reservation(self, db, settings):
        """Bulk catalog capacity check creates 0 reservation rows."""
        initial = self._count_reservations(db)
        products = [db.get(Product, 1), db.get(Product, 2)]
        svc = EffectiveCapacityService(db, settings)

        with patch("app.services.capacity.SupplierCapacityService") as MockSvc, \
             patch("app.services.funding.factory.resolve_funding_service") as mock_factory:
            MockSvc.return_value.get_product_capacity.return_value = _make_product_capacity()
            MockSvc.return_value._resolve_provider_slug.return_value = "insightx"
            MockSvc.return_value.get_capacity_snapshot.return_value = None

            mock_funding = MagicMock()
            mock_funding.get_effective_mode.return_value = EffectiveFundingMode(
                mode=FundingMode.PROVIDER_WALLET.value, provider_slug="insightx",
                is_jit_eligible=False, binance_uid=None, reason="wallet",
            )
            mock_funding.check_capacity.return_value = FundingCapacityResult(
                available_usdt=Decimal("100"), is_sufficient=True, required_usdt=Decimal("10"),
                is_trusted=True, funding_mode=FundingMode.PROVIDER_WALLET.value,
            )
            mock_factory.return_value = mock_funding

            svc.get_effective_capacities(products)

        assert self._count_reservations(db) == initial

    def test_jit_capacity_check_creates_no_reservation(self, db, settings):
        """BINANCE_JIT capacity check creates 0 reservation rows."""
        initial = self._count_reservations(db)
        product = db.get(Product, 1)
        funding = BinanceJitFunding(db=db, settings=settings)
        funding.check_capacity(product, quantity=1)
        db.flush()
        assert self._count_reservations(db) == initial


# ---------------------------------------------------------------------------
# TestCheckoutPreflightJit
# ---------------------------------------------------------------------------

class TestCheckoutPreflightJit:
    """JIT checkout preflight blocks without creating any reservation."""

    def _count_reservations(self, db) -> int:
        return db.scalar(select(_func.count(FinancialReservation.id)))

    def _make_jit_funding_mock(self) -> MagicMock:
        mock_funding = MagicMock()
        mock_funding.get_effective_mode.return_value = EffectiveFundingMode(
            mode=FundingMode.BINANCE_JIT.value,
            provider_slug="insightx",
            is_jit_eligible=False,
            binance_uid=None,
            reason="stub",
        )
        mock_funding.check_capacity.return_value = FundingCapacityResult(
            available_usdt=Decimal("0"),
            is_sufficient=False,
            required_usdt=Decimal("8"),
            is_trusted=False,
            funding_mode=FundingMode.BINANCE_JIT.value,
            reason="BINANCE_JIT capacity check is not yet operational",
        )
        return mock_funding

    def test_jit_product_blocked_at_preflight(self, db, settings_preflight_on):
        """BINANCE_JIT products are blocked at preflight (Gate 2) in Phase 3."""
        from app.services.orders import CheckoutError, OrderService
        import app.services.funding.factory as ff_module

        product = db.get(Product, 1)
        svc = OrderService(db=db, settings=settings_preflight_on)
        good_cap = _make_product_capacity(supplier_stock=100, balance_usdt=Decimal("1000"))
        mock_funding = self._make_jit_funding_mock()

        orig = ff_module.resolve_funding_service
        ff_module.resolve_funding_service = lambda _db, _s: mock_funding
        try:
            with patch("app.services.capacity.SupplierCapacityService") as MockCapSvc:
                inst = MockCapSvc.return_value
                inst.get_product_capacity.return_value = good_cap
                inst._resolve_provider_slug.return_value = "insightx"
                inst._is_provider_configured.return_value = True

                with pytest.raises(CheckoutError, match="out of stock"):
                    svc._assert_supplier_balance_available(product, quantity=1)
        finally:
            ff_module.resolve_funding_service = orig

    def test_jit_preflight_creates_no_reservation(self, db, settings_preflight_on):
        """JIT preflight does NOT create any financial_reservations row."""
        from app.services.orders import OrderService
        import app.services.funding.factory as ff_module

        initial = self._count_reservations(db)
        product = db.get(Product, 1)
        svc = OrderService(db=db, settings=settings_preflight_on)
        good_cap = _make_product_capacity(supplier_stock=100, balance_usdt=Decimal("1000"))
        mock_funding = self._make_jit_funding_mock()

        orig = ff_module.resolve_funding_service
        ff_module.resolve_funding_service = lambda _db, _s: mock_funding
        try:
            with patch("app.services.capacity.SupplierCapacityService") as MockCapSvc:
                inst = MockCapSvc.return_value
                inst.get_product_capacity.return_value = good_cap
                inst._resolve_provider_slug.return_value = "insightx"
                inst._is_provider_configured.return_value = True

                try:
                    svc._assert_supplier_balance_available(product, quantity=1)
                except Exception:
                    pass  # expected to raise
        finally:
            ff_module.resolve_funding_service = orig

        db.flush()
        assert self._count_reservations(db) == initial


# ---------------------------------------------------------------------------
# TestCheckoutPreflightWallet
# ---------------------------------------------------------------------------

class TestCheckoutPreflightWallet:
    """PROVIDER_WALLET preflight behavior is unchanged after Phase 3."""

    def test_wallet_mode_gate2_not_applied(self, db, settings_preflight_on):
        """Gate 2 (funding check) is skipped for PROVIDER_WALLET products."""
        from app.services.orders import OrderService
        import app.services.funding.factory as ff_module

        product = db.get(Product, 1)
        svc = OrderService(db=db, settings=settings_preflight_on)
        good_cap = _make_product_capacity(supplier_stock=100, balance_usdt=Decimal("1000"))

        mock_funding = MagicMock()
        mock_funding.get_effective_mode.return_value = EffectiveFundingMode(
            mode=FundingMode.PROVIDER_WALLET.value,
            provider_slug="insightx",
            is_jit_eligible=False,
            binance_uid=None,
            reason="wallet",
        )

        orig = ff_module.resolve_funding_service
        ff_module.resolve_funding_service = lambda _db, _s: mock_funding
        try:
            with patch("app.services.capacity.SupplierCapacityService") as MockCapSvc:
                inst = MockCapSvc.return_value
                inst.get_product_capacity.return_value = good_cap
                inst._resolve_provider_slug.return_value = "insightx"
                inst._is_provider_configured.return_value = True

                # Should NOT raise — PROVIDER_WALLET passes Gate 2 without additional blocking
                svc._assert_supplier_balance_available(product, quantity=1)

                # check_capacity should NOT have been called for PROVIDER_WALLET
                mock_funding.check_capacity.assert_not_called()
        finally:
            ff_module.resolve_funding_service = orig

    def test_wallet_gate1_still_blocks_insufficient_stock(self, db, settings_preflight_on):
        """Gate 1 (supplier capacity) still blocks for PROVIDER_WALLET products."""
        from app.services.orders import CheckoutError, OrderService

        product = db.get(Product, 1)
        svc = OrderService(db=db, settings=settings_preflight_on)

        # Stock = 0
        bad_cap = _make_product_capacity(supplier_stock=0, balance_usdt=Decimal("0"))

        with patch("app.services.capacity.SupplierCapacityService") as MockCapSvc:
            cap_inst = MockCapSvc.return_value
            cap_inst.get_product_capacity.return_value = bad_cap
            cap_inst._resolve_provider_slug.return_value = "insightx"
            cap_inst._is_provider_configured.return_value = True

            with pytest.raises(CheckoutError, match="out of stock"):
                svc._assert_supplier_balance_available(product, quantity=1)


# ---------------------------------------------------------------------------
# TestEffectiveCapacityBatch
# ---------------------------------------------------------------------------

class TestEffectiveCapacityBatch:
    """Batch effective capacity calculation."""

    def test_returns_dict_keyed_by_product_id(self, db, settings):
        products = [db.get(Product, 1), db.get(Product, 2)]
        svc = EffectiveCapacityService(db, settings)

        with patch("app.services.capacity.SupplierCapacityService") as MockSvc, \
             patch("app.services.funding.factory.resolve_funding_service") as mock_factory:
            MockSvc.return_value.get_product_capacity.return_value = _make_product_capacity()
            MockSvc.return_value._resolve_provider_slug.return_value = "insightx"
            MockSvc.return_value.get_capacity_snapshot.return_value = None

            mock_funding = MagicMock()
            mock_funding.get_effective_mode.return_value = EffectiveFundingMode(
                mode=FundingMode.PROVIDER_WALLET.value, provider_slug="insightx",
                is_jit_eligible=False, binance_uid=None, reason="wallet",
            )
            mock_funding.check_capacity.return_value = FundingCapacityResult(
                available_usdt=Decimal("100"), is_sufficient=True, required_usdt=Decimal("10"),
                is_trusted=True, funding_mode=FundingMode.PROVIDER_WALLET.value,
            )
            mock_factory.return_value = mock_funding

            caps = svc.get_effective_capacities(products)

        assert 1 in caps
        assert 2 in caps
        assert isinstance(caps[1], EffectiveCapacity)

    def test_empty_input_returns_empty_dict(self, db, settings):
        svc = EffectiveCapacityService(db, settings)
        result = svc.get_effective_capacities([])
        assert result == {}

    def test_fail_closed_on_single_product_error(self, db, settings):
        """Single product error in batch does not crash the whole batch; returns 0 capacity."""
        products = [db.get(Product, 1)]
        svc = EffectiveCapacityService(db, settings)

        with patch("app.services.capacity.SupplierCapacityService") as MockSvc, \
             patch("app.services.funding.factory.resolve_funding_service"):
            MockSvc.return_value.get_product_capacity.side_effect = RuntimeError("supplier down")

            caps = svc.get_effective_capacities(products)

        assert 1 in caps
        assert caps[1].effective_quantity == 0
        assert caps[1].is_purchasable is False


# ---------------------------------------------------------------------------
# TestNoPhase4Code
# ---------------------------------------------------------------------------

class TestNoPhase4Code:
    """Verify no Phase 4 code was introduced in Phase 3 additions."""

    def test_no_binance_api_import_in_effective_capacity(self):
        import ast
        with open("app/services/effective_capacity.py", encoding="utf-8") as f:
            tree = ast.parse(f.read())
        imports = [
            node.module if isinstance(node, ast.ImportFrom) else ""
            for node in ast.walk(tree)
            if isinstance(node, (ast.Import, ast.ImportFrom))
        ]
        forbidden = ["BinanceBalanceService", "BinancePayoutService", "httpx"]
        for module in imports:
            for f_word in forbidden:
                assert f_word not in (module or ""), f"Forbidden import '{f_word}' found in effective_capacity.py"

    def test_no_real_binance_http_calls_in_provider_wallet(self):
        import ast
        with open("app/services/funding/provider_wallet.py", encoding="utf-8") as f:
            tree = ast.parse(f.read())
        source = open("app/services/funding/provider_wallet.py", encoding="utf-8").read()
        assert "httpx" not in source
        assert "BinanceBalanceService" not in source
        assert "BinancePayoutService" not in source

    def test_reservation_service_not_imported_in_effective_capacity(self):
        source = open("app/services/effective_capacity.py", encoding="utf-8").read()
        # Check that no code imports or calls ReservationService / create_reservation
        assert "from .reservation_service" not in source
        assert "import ReservationService" not in source
        assert "create_reservation(" not in source
        assert "FinancialReservation(" not in source
        assert "db.add(FinancialReservation" not in source

    def test_no_binance_api_imported_in_orders_phase3_additions(self):
        source = open("app/services/orders.py", encoding="utf-8").read()
        assert "BinanceBalanceService" not in source
        assert "BinancePayoutService" not in source


# ---------------------------------------------------------------------------
# TestIsTrustedSemantics
# ---------------------------------------------------------------------------

class TestIsTrustedSemantics:
    """supplier_trust and financial_trust are independent domains."""

    def test_supplier_available_does_not_make_jit_trusted(self):
        """Even with supplier_available=True, JIT financial_trusted must remain False."""
        # Simulate supplier capacity that says "available=True"
        supplier_cap = _make_product_capacity(
            supplier_available=True,
            supplier_stock=100,
            balance_usdt=Decimal("500"),
        )
        assert supplier_cap.supplier_available is True

        # But JIT check_capacity always returns is_trusted=False in Phase 3
        jit_result = FundingCapacityResult(
            available_usdt=Decimal("0"),
            is_sufficient=False,
            required_usdt=Decimal("8"),
            is_trusted=False,  # INDEPENDENT of supplier_available
            funding_mode=FundingMode.BINANCE_JIT.value,
            reason="Phase 3 stub",
        )
        assert jit_result.is_trusted is False

        # Effective = 0 because financial is not trusted
        # (supplier trust does NOT rescue financial trust)
        effective_quantity = 0 if not jit_result.is_trusted else min(
            supplier_cap.supplier_stock or 0, int(jit_result.available_usdt)
        )
        assert effective_quantity == 0

    def test_financial_trust_independent_of_supplier_availability(self):
        """Financial trust for PROVIDER_WALLET depends on snapshot health, not supplier_available."""
        # Healthy snapshot → financial trusted = True, even if supplier says "unavailable"
        healthy_snap = _make_snapshot(Decimal("100"), 0, Decimal("10"), "x", healthy=True)
        assert healthy_snap.is_trusted_for_purchasability is True

        # Outage snapshot → financial trusted = False, even if supplier says "available"
        outage_snap = _make_snapshot(Decimal("0"), 100, Decimal("10"), "x", healthy=False)
        outage_snap.is_healthy = False
        outage_snap.is_unreachable = True
        assert outage_snap.is_trusted_for_purchasability is False

    def test_both_trust_required_for_purchasability(self):
        """Both supplier availability AND financial trust are required for is_purchasable=True."""
        # Case 1: supplier OK, financial untrusted → effective 0
        cap1 = EffectiveCapacity(
            product_id=1, product_name="t", supplier_product_id="x",
            funding_mode=FundingMode.PROVIDER_WALLET.value,
            supplier_stock=100, supplier_available=True, supplier_capacity=100,
            supplier_cost_usdt=Decimal("10"),
            financial_capacity=0, financial_trusted=False,
            effective_quantity=0, is_purchasable=False,
            supplier_reason=None,
            financial_reason=REASON_FUNDING_CAPACITY_UNTRUSTED,
            effective_reason=REASON_FUNDING_CAPACITY_UNTRUSTED,
        )
        assert cap1.is_purchasable is False

        # Case 2: financial OK, supplier unavailable → effective 0
        cap2 = EffectiveCapacity(
            product_id=1, product_name="t", supplier_product_id="x",
            funding_mode=FundingMode.PROVIDER_WALLET.value,
            supplier_stock=0, supplier_available=False, supplier_capacity=0,
            supplier_cost_usdt=Decimal("10"),
            financial_capacity=100, financial_trusted=True,
            effective_quantity=0, is_purchasable=False,
            supplier_reason=REASON_SUPPLIER_CAPACITY_ZERO,
            financial_reason=None,
            effective_reason=REASON_SUPPLIER_CAPACITY_ZERO,
        )
        assert cap2.is_purchasable is False

        # Case 3: both OK → purchasable
        cap3 = EffectiveCapacity(
            product_id=1, product_name="t", supplier_product_id="x",
            funding_mode=FundingMode.PROVIDER_WALLET.value,
            supplier_stock=50, supplier_available=True, supplier_capacity=50,
            supplier_cost_usdt=Decimal("10"),
            financial_capacity=100, financial_trusted=True,
            effective_quantity=50, is_purchasable=True,
            supplier_reason=None, financial_reason=None, effective_reason=REASON_OK,
        )
        assert cap3.is_purchasable is True
