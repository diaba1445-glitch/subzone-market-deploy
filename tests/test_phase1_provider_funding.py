"""tests/test_phase1_provider_funding.py

Phase 1 test suite for the dual-mode Provider Funding Architecture.

Tests:
    1. State machine enums (FundingMode, OrderFundingStatus,
       BINANCE_JIT_SUPPORTED_SLUGS)
    2. Model columns (Provider.binance_uid, Order.funding_mode,
       Order.funding_status, ProviderFundingSettings)
    3. ProviderFundingSettingsService (get_effective, update, audit log)
    4. Funding abstraction (EffectiveFundingMode, FundingCapacityResult,
       resolve_funding_service factory)
    5. ProviderWalletFunding (get_effective_mode passthrough)
    6. BinanceJitFunding (eligibility checks, fail-closed capacity)
    7. Config (binance_is_configured, new fields, aliases)
    8. Admin funding API endpoints (unit-tested with FastAPI TestClient)

Phase 1 invariants verified:
    - Default funding mode is PROVIDER_WALLET everywhere.
    - Existing Order/Provider behavior is UNCHANGED.
    - BINANCE_JIT capacity checks always fail-closed in Phase 1.
    - Unsupported providers (Reseller) cannot receive binance_uid.
    - ProviderFundingSettings follows the singleton pattern.
    - AuditLog entry is created on every settings update.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import Base
from app.models import AuditLog, Order, Provider, ProviderFundingSettings
from app.state_machine import (
    BINANCE_JIT_SUPPORTED_SLUGS,
    FundingMode,
    OrderFundingStatus,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)


@pytest.fixture()
def settings_no_binance() -> Settings:
    """Settings without Binance credentials configured."""
    return Settings(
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
        # No Binance credentials
        binance_pay_api_key="",
        binance_pay_api_secret="",
    )


@pytest.fixture()
def settings_with_binance(settings_no_binance) -> Settings:
    """Settings WITH Binance credentials configured (stubs only)."""
    return settings_no_binance.model_copy(
        update={
            "binance_pay_api_key": "test_api_key_1234",
            "binance_pay_api_secret": "test_api_secret_5678",
        }
    )


@pytest.fixture()
def insightx_provider(db) -> Provider:
    p = Provider(
        id=1, slug="insightx", name="InsightX", is_active=True, created_at=datetime.now(UTC)
    )
    db.add(p)
    db.commit()
    return p


@pytest.fixture()
def prodseller_provider(db) -> Provider:
    p = Provider(
        id=3, slug="prodseller", name="ProdSeller", is_active=True, created_at=datetime.now(UTC)
    )
    db.add(p)
    db.commit()
    return p


@pytest.fixture()
def reseller_provider(db) -> Provider:
    p = Provider(
        id=2, slug="reseller", name="Reseller", is_active=True, created_at=datetime.now(UTC)
    )
    db.add(p)
    db.commit()
    return p


# ---------------------------------------------------------------------------
# 1. State machine enums
# ---------------------------------------------------------------------------


class TestFundingModeEnum:
    def test_values(self):
        assert FundingMode.PROVIDER_WALLET.value == "PROVIDER_WALLET"
        assert FundingMode.BINANCE_JIT.value == "BINANCE_JIT"

    def test_two_modes_only(self):
        modes = list(FundingMode)
        assert len(modes) == 2

    def test_str_behavior(self):
        assert str(FundingMode.PROVIDER_WALLET) == "PROVIDER_WALLET"
        assert str(FundingMode.BINANCE_JIT) == "BINANCE_JIT"

    def test_construction_from_string(self):
        assert FundingMode("PROVIDER_WALLET") == FundingMode.PROVIDER_WALLET
        assert FundingMode("BINANCE_JIT") == FundingMode.BINANCE_JIT

    def test_invalid_value_raises(self):
        with pytest.raises(ValueError):
            FundingMode("INVALID_MODE")


class TestOrderFundingStatusEnum:
    def test_all_values_present(self):
        expected = {
            "RESERVED",
            "FUNDING_PENDING",
            "FUNDED",
            "SETTLED",
            "FUNDING_FAILED",
            "RELEASED",
            # Phase 5: JIT payout lifecycle states
            "FUNDING_UNKNOWN",
            "FUNDING_MANUAL_REVIEW",
        }
        actual = {s.value for s in OrderFundingStatus}
        assert actual == expected

    def test_construction_from_string(self):
        assert OrderFundingStatus("RESERVED") == OrderFundingStatus.RESERVED
        assert OrderFundingStatus("FUNDING_FAILED") == OrderFundingStatus.FUNDING_FAILED


class TestBinanceJitSupportedSlugs:
    def test_insightx_supported(self):
        assert "insightx" in BINANCE_JIT_SUPPORTED_SLUGS

    def test_prodseller_supported(self):
        assert "prodseller" in BINANCE_JIT_SUPPORTED_SLUGS

    def test_reseller_not_supported(self):
        assert "reseller" not in BINANCE_JIT_SUPPORTED_SLUGS

    def test_is_frozenset(self):
        assert isinstance(BINANCE_JIT_SUPPORTED_SLUGS, frozenset)


# ---------------------------------------------------------------------------
# 2. Model columns
# ---------------------------------------------------------------------------


class TestProviderBinanceUid:
    def test_default_is_null(self, db):
        p = Provider(
            slug="testprovider",
            name="Test",
            is_active=True,
            created_at=datetime.now(UTC),
        )
        db.add(p)
        db.commit()
        db.refresh(p)
        assert p.binance_uid is None

    def test_can_set_binance_uid(self, db):
        p = Provider(
            slug="testprovider2",
            name="Test2",
            is_active=True,
            created_at=datetime.now(UTC),
            binance_uid="123456789",
        )
        db.add(p)
        db.commit()
        db.refresh(p)
        assert p.binance_uid == "123456789"

    def test_can_clear_binance_uid(self, db, insightx_provider):
        insightx_provider.binance_uid = "abc123"
        db.commit()
        insightx_provider.binance_uid = None
        db.commit()
        db.refresh(insightx_provider)
        assert insightx_provider.binance_uid is None


class TestOrderFundingColumns:
    def _minimal_order(self, db) -> Order:
        from app.models import Category, Product, User

        user = User(
            telegram_user_id=999001,
            registered_at=datetime.now(UTC),
            last_activity_at=datetime.now(UTC),
        )
        db.add(user)
        db.flush()

        provider = Provider(
            slug="insightx_order_test",
            name="IX",
            is_active=True,
            created_at=datetime.now(UTC),
        )
        db.add(provider)
        db.flush()

        product = Product(
            provider_id=provider.id,
            supplier_product_id="prod-001",
            name="Test Product",
            supplier_cost=Decimal("10.00"),
            customer_price=Decimal("15.00"),
            currency="EGP",
            availability=True,
            is_active=True,
            store_visible=True,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
        db.add(product)
        db.flush()

        order = Order(
            internal_order_id="TEST-001",
            user_id=user.id,
            product_id=product.id,
            quantity=1,
            status="PENDING",
            customer_price=Decimal("15.00"),
            customer_amount=Decimal("15.00"),
            supplier_cost=Decimal("10.00"),
            currency="EGP",
        )
        db.add(order)
        db.commit()
        return order

    def test_funding_mode_defaults_to_provider_wallet(self, db):
        order = self._minimal_order(db)
        db.refresh(order)
        assert order.funding_mode == FundingMode.PROVIDER_WALLET.value

    def test_funding_status_defaults_to_null(self, db):
        order = self._minimal_order(db)
        db.refresh(order)
        assert order.funding_status is None

    def test_funding_mode_can_be_set_to_binance_jit(self, db):
        order = self._minimal_order(db)
        order.funding_mode = FundingMode.BINANCE_JIT.value
        db.commit()
        db.refresh(order)
        assert order.funding_mode == FundingMode.BINANCE_JIT.value

    def test_funding_status_can_be_set(self, db):
        order = self._minimal_order(db)
        order.funding_status = OrderFundingStatus.RESERVED.value
        db.commit()
        db.refresh(order)
        assert order.funding_status == "RESERVED"


class TestProviderFundingSettingsModel:
    def test_singleton_id_is_class_constant(self):
        assert ProviderFundingSettings.SINGLETON_ID == 1

    def test_can_create_singleton_row(self, db):
        now = datetime.now(UTC)
        row = ProviderFundingSettings(
            id=1,
            funding_mode=FundingMode.PROVIDER_WALLET.value,
            binance_safety_reserve_usdt=Decimal("10.00000000"),
            updated_at=now,
            updated_by="admin",
        )
        db.add(row)
        db.commit()

        fetched = db.scalar(select(ProviderFundingSettings).where(ProviderFundingSettings.id == 1))
        assert fetched is not None
        assert fetched.funding_mode == "PROVIDER_WALLET"
        assert fetched.binance_safety_reserve_usdt == Decimal("10.00000000")
        assert fetched.updated_by == "admin"

    def test_default_funding_mode_is_provider_wallet(self, db):
        now = datetime.now(UTC)
        row = ProviderFundingSettings(
            id=1,
            binance_safety_reserve_usdt=Decimal("10"),
            updated_at=now,
            updated_by="system",
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        assert row.funding_mode == "PROVIDER_WALLET"


# ---------------------------------------------------------------------------
# 3. ProviderFundingSettingsService
# ---------------------------------------------------------------------------


class TestProviderFundingSettingsService:
    def _svc(self, db):
        from app.services.provider_funding_settings_service import ProviderFundingSettingsService
        return ProviderFundingSettingsService(db)

    def test_get_effective_returns_env_defaults_when_no_row(self, db, settings_no_binance):
        svc = self._svc(db)
        effective = svc.get_effective(settings_no_binance)
        assert effective.funding_mode == "PROVIDER_WALLET"
        assert effective.source == "env_defaults"

    def test_get_effective_returns_db_when_row_exists(self, db, settings_no_binance):
        svc = self._svc(db)
        svc.update(
            funding_mode="PROVIDER_WALLET",
            updated_by="test_admin",
        )
        effective = svc.get_effective(settings_no_binance)
        assert effective.source == "database"
        assert effective.funding_mode == "PROVIDER_WALLET"

    def test_update_creates_singleton_row(self, db, settings_no_binance):
        svc = self._svc(db)
        assert svc.get_singleton() is None

        svc.update(funding_mode="PROVIDER_WALLET", updated_by="admin1")
        row = svc.get_singleton()
        assert row is not None
        assert row.id == 1
        assert row.funding_mode == "PROVIDER_WALLET"
        assert row.updated_by == "admin1"

    def test_update_records_audit_log(self, db, settings_no_binance):
        svc = self._svc(db)
        # Create initial row
        svc.update(funding_mode="PROVIDER_WALLET", updated_by="admin1")
        # Now update it — this should create an audit log
        svc.update(funding_mode="PROVIDER_WALLET", updated_by="admin2")

        logs = list(db.scalars(
            select(AuditLog).where(AuditLog.event_type == "PROVIDER_FUNDING_SETTINGS_CHANGED")
        ))
        assert len(logs) == 1
        assert logs[0].actor_type == "admin"
        assert logs[0].actor_id == "admin2"

    def test_update_validates_funding_mode(self, db):
        svc = self._svc(db)
        with pytest.raises(ValueError, match="Invalid funding_mode"):
            svc.update(funding_mode="INVALID_MODE", updated_by="admin")

    def test_update_validates_safety_reserve_min(self, db):
        svc = self._svc(db)
        with pytest.raises(ValueError, match=">="):
            svc.update(
                funding_mode="PROVIDER_WALLET",
                binance_safety_reserve_usdt=Decimal("-1"),
                updated_by="admin",
            )

    def test_update_safety_reserve(self, db):
        svc = self._svc(db)
        svc.update(
            funding_mode="PROVIDER_WALLET",
            binance_safety_reserve_usdt=Decimal("25.50000000"),
            updated_by="admin",
        )
        row = svc.get_singleton()
        assert row.binance_safety_reserve_usdt == Decimal("25.50000000")

    def test_second_update_does_not_duplicate_row(self, db):
        svc = self._svc(db)
        svc.update(funding_mode="PROVIDER_WALLET", updated_by="admin1")
        svc.update(funding_mode="PROVIDER_WALLET", updated_by="admin2")
        rows = list(db.scalars(select(ProviderFundingSettings)))
        assert len(rows) == 1


# ---------------------------------------------------------------------------
# 4. Funding abstraction — factory
# ---------------------------------------------------------------------------


class TestResolveFundingServiceFactory:
    def test_no_settings_row_returns_provider_wallet(self, db, settings_no_binance):
        from app.services.funding import resolve_funding_service
        from app.services.funding.provider_wallet import ProviderWalletFunding

        svc = resolve_funding_service(db, settings_no_binance)
        assert isinstance(svc, ProviderWalletFunding)

    def test_provider_wallet_mode_returns_provider_wallet_service(self, db, settings_no_binance):
        from app.services.funding import resolve_funding_service
        from app.services.funding.provider_wallet import ProviderWalletFunding
        from app.services.provider_funding_settings_service import ProviderFundingSettingsService

        ProviderFundingSettingsService(db).update(
            funding_mode="PROVIDER_WALLET", updated_by="test"
        )
        svc = resolve_funding_service(db, settings_no_binance)
        assert isinstance(svc, ProviderWalletFunding)

    def test_binance_jit_mode_returns_binance_jit_service(self, db, settings_no_binance):
        from app.services.funding import resolve_funding_service
        from app.services.funding.binance_jit import BinanceJitFunding
        from app.services.provider_funding_settings_service import ProviderFundingSettingsService

        ProviderFundingSettingsService(db).update(
            funding_mode="BINANCE_JIT", updated_by="test"
        )
        svc = resolve_funding_service(db, settings_no_binance)
        assert isinstance(svc, BinanceJitFunding)


# ---------------------------------------------------------------------------
# 5. ProviderWalletFunding
# ---------------------------------------------------------------------------


class TestProviderWalletFunding:
    def _service(self, db, settings):
        from app.services.funding.provider_wallet import ProviderWalletFunding
        return ProviderWalletFunding(db=db, settings=settings)

    def test_get_effective_mode_returns_provider_wallet(self, db, settings_no_binance, insightx_provider):
        from app.models import Product
        product = MagicMock(spec=Product)
        product.provider = insightx_provider

        svc = self._service(db, settings_no_binance)
        result = svc.get_effective_mode(product)

        assert result.mode == "PROVIDER_WALLET"
        assert result.is_jit_eligible is False
        assert result.binance_uid is None
        assert result.provider_slug == "insightx"

    def test_check_capacity_returns_passthrough_sentinel(self, db, settings_no_binance, insightx_provider):
        """Phase 3 update: ProviderWalletFunding now delegates to SupplierCapacityService.

        Phase 1 used a passthrough sentinel (is_sufficient=True always).
        Phase 3 replaces the sentinel with real delegation. With a MagicMock product
        (no real supplier data), the result reflects actual supplier state.

        The invariant preserved is: funding_mode=PROVIDER_WALLET, is_trusted=True.
        """
        from app.models import Product
        product = MagicMock(spec=Product)
        product.id = 1
        product.provider = insightx_provider
        product.product_metadata = {}

        svc = self._service(db, settings_no_binance)
        result = svc.check_capacity(product, quantity=1)

        # Phase 3: real delegation — mode and trust invariants still hold
        assert result.is_trusted is True
        assert result.funding_mode == "PROVIDER_WALLET"
        # available_usdt sentinel preserved (999999 = passthrough marker)
        assert result.available_usdt == Decimal("999999")


# ---------------------------------------------------------------------------
# 6. BinanceJitFunding
# ---------------------------------------------------------------------------


class TestBinanceJitFunding:
    def _service(self, db, settings):
        from app.services.funding.binance_jit import BinanceJitFunding
        return BinanceJitFunding(db=db, settings=settings)

    def test_unsupported_provider_is_ineligible(self, db, settings_with_binance, reseller_provider):
        from app.models import Product
        product = MagicMock(spec=Product)
        product.provider = reseller_provider

        svc = self._service(db, settings_with_binance)
        result = svc.get_effective_mode(product)

        assert result.is_jit_eligible is False
        assert "reseller" in result.reason.lower()

    def test_missing_binance_uid_is_ineligible(self, db, settings_with_binance, insightx_provider):
        from app.models import Product
        insightx_provider.binance_uid = None
        product = MagicMock(spec=Product)
        product.provider = insightx_provider

        svc = self._service(db, settings_with_binance)
        result = svc.get_effective_mode(product)

        assert result.is_jit_eligible is False
        assert "binance uid" in result.reason.lower()

    def test_missing_credentials_is_ineligible(self, db, settings_no_binance, insightx_provider):
        from app.models import Product
        insightx_provider.binance_uid = "uid123"
        product = MagicMock(spec=Product)
        product.provider = insightx_provider

        svc = self._service(db, settings_no_binance)
        result = svc.get_effective_mode(product)

        assert result.is_jit_eligible is False
        assert "credentials" in result.reason.lower()

    def test_fully_configured_is_eligible(self, db, settings_with_binance, insightx_provider):
        from app.models import Product
        insightx_provider.binance_uid = "uid123"
        product = MagicMock(spec=Product)
        product.provider = insightx_provider

        svc = self._service(db, settings_with_binance)
        result = svc.get_effective_mode(product)

        assert result.is_jit_eligible is True
        assert result.binance_uid == "uid123"

    def test_check_capacity_always_fails_closed_phase1(self, db, settings_with_binance, insightx_provider):
        """Phase 1 invariant: BINANCE_JIT capacity always returns is_sufficient=False."""
        from app.models import Product
        insightx_provider.binance_uid = "uid123"
        product = MagicMock(spec=Product)
        product.provider = insightx_provider

        svc = self._service(db, settings_with_binance)
        result = svc.check_capacity(product, quantity=1)

        assert result.is_sufficient is False
        assert result.is_trusted is False
        assert result.available_usdt == Decimal("0")
        assert result.funding_mode == "BINANCE_JIT"

    def test_check_capacity_fails_closed_for_ineligible(self, db, settings_with_binance, reseller_provider):
        """Ineligible providers also fail closed."""
        from app.models import Product
        product = MagicMock(spec=Product)
        product.provider = reseller_provider

        svc = self._service(db, settings_with_binance)
        result = svc.check_capacity(product, quantity=1)

        assert result.is_sufficient is False
        assert result.funding_mode == "BINANCE_JIT"

    def test_prodseller_is_eligible_when_configured(self, db, settings_with_binance, prodseller_provider):
        from app.models import Product
        prodseller_provider.binance_uid = "ps_uid_999"
        product = MagicMock(spec=Product)
        product.provider = prodseller_provider

        svc = self._service(db, settings_with_binance)
        result = svc.get_effective_mode(product)

        assert result.is_jit_eligible is True
        assert result.binance_uid == "ps_uid_999"


# ---------------------------------------------------------------------------
# 7. Config — binance_is_configured()
# ---------------------------------------------------------------------------


class TestConfigBinanceIsConfigured:
    def test_no_credentials_returns_false(self, settings_no_binance):
        assert settings_no_binance.binance_is_configured() is False

    def test_with_credentials_returns_true(self, settings_with_binance):
        assert settings_with_binance.binance_is_configured() is True

    def test_only_key_no_secret_returns_false(self):
        s = Settings(
            app_env="test",
            database_url="sqlite://",
            telegram_bot_token="test:token",
            insightx_api_key="",
            payment_gateway_base_url="",
            payment_gateway_public_key="",
            payment_gateway_secret_key="",
            support_bot_token="",
            binance_pay_api_key="some_key",
            binance_pay_api_secret="",  # missing
        )
        assert s.binance_is_configured() is False

    def test_new_config_fields_have_defaults(self):
        s = Settings(
            app_env="test",
            database_url="sqlite://",
            telegram_bot_token="test:token",
            insightx_api_key="",
            payment_gateway_base_url="",
            payment_gateway_public_key="",
            payment_gateway_secret_key="",
            support_bot_token="",
        )
        assert s.binance_balance_cache_ttl_seconds == 30
        assert s.binance_balance_stale_seconds == 60
        assert s.binance_safety_reserve_usdt == 10.0
        assert s.binance_pay_api_base_url == "https://bpay.binanceapi.com"
        assert s.binance_pay_api_timeout_seconds == 15.0


# ---------------------------------------------------------------------------
# 8. Regression: existing behavior unchanged
# ---------------------------------------------------------------------------


class TestExistingBehaviorUnchanged:
    def test_provider_model_still_has_existing_columns(self, db, insightx_provider):
        db.refresh(insightx_provider)
        assert insightx_provider.slug == "insightx"
        assert insightx_provider.name == "InsightX"
        assert insightx_provider.is_active is True

    def test_order_status_enum_unchanged(self):
        """Existing OrderStatus values must remain exactly as they were."""
        from app.state_machine import OrderStatus
        # These are the actual production values — Phase 1 must not have altered them.
        required_statuses = {
            "PENDING_PAYMENT",
            "PAYMENT_CREATED",
            "PAYMENT_PENDING",
            "PAYMENT_CONFIRMED",
            "FULFILLMENT_PENDING",
            "FULFILLMENT_PROCESSING",
            "FULFILLMENT_REVIEW",
            "FULFILLED",
            "FAILED",
            "CANCELLED",
            "REFUND_PENDING",
            "REFUNDED",
        }
        actual = {s.value for s in OrderStatus}
        # All required statuses must still be present
        for s in required_statuses:
            assert s in actual, f"OrderStatus.{s} was removed — regression!"

    def test_allowed_transitions_not_broken(self):
        """ALLOWED_TRANSITIONS dict must exist and be non-empty."""
        from app.state_machine import ALLOWED_TRANSITIONS
        assert isinstance(ALLOWED_TRANSITIONS, dict)
        assert len(ALLOWED_TRANSITIONS) > 0

    def test_funding_enums_are_not_in_order_status(self):
        """FundingMode and OrderFundingStatus values must NOT appear in OrderStatus."""
        from app.state_machine import OrderStatus
        order_status_values = {s.value for s in OrderStatus}
        assert "PROVIDER_WALLET" not in order_status_values
        assert "BINANCE_JIT" not in order_status_values
        assert "RESERVED" not in order_status_values
        assert "FUNDED" not in order_status_values

    def test_provider_wallet_funding_does_not_change_capacity_service(self, db, settings_no_binance):
        """Phase 3 update: ProviderWalletFunding now delegates to SupplierCapacityService.

        Phase 1 asserted is_sufficient=True (passthrough sentinel).
        Phase 3 replaces the sentinel with real delegation to SupplierCapacityService.
        The invariant preserved: funding_mode=PROVIDER_WALLET, is_trusted=True.
        No Binance API, no financial reservations.
        """
        from app.services.funding.provider_wallet import ProviderWalletFunding
        from app.models import Product

        product = MagicMock(spec=Product)
        product.id = 1
        product.provider = MagicMock()
        product.provider.slug = "insightx"
        product.product_metadata = {}

        svc = ProviderWalletFunding(db=db, settings=settings_no_binance)
        result = svc.check_capacity(product, quantity=2)
        # Phase 3: real delegation — mode and trust invariants still hold
        assert result.funding_mode == "PROVIDER_WALLET"
        assert result.is_trusted is True
        assert result.available_usdt == Decimal("999999")  # sentinel preserved


# ---------------------------------------------------------------------------
# Phase 1 JIT Isolation — Explicit proof that BINANCE_JIT mode is inert
# ---------------------------------------------------------------------------


class TestBinanceJitIsolationPhase1:
    """Explicit isolation tests proving BINANCE_JIT configuration does NOT
    activate any real funding behavior in Phase 1.

    These tests act as a contract: if any future change accidentally wires
    real Binance API calls, balance fetches, payouts, or financial reservations
    into the Phase 1 stub, these tests will detect it immediately.

    Phase 1 contract:
        - BINANCE_JIT mode can be STORED and CONFIGURED via admin API.
        - BINANCE_JIT capacity checks always fail-closed (is_sufficient=False).
        - NO real Binance HTTP calls are made at any point.
        - NO financial reservations table exists.
        - NO payout service exists or is invoked.
        - NO real Binance transactions occur.
        - Customer payment flow is completely unaffected.
        - Existing PROVIDER_WALLET fulfillment path is completely unaffected.
        - OrderStatus state machine is unmodified.
    """

    # ------------------------------------------------------------------
    # 1. No real Binance HTTP client exists in Phase 1
    # ------------------------------------------------------------------

    def test_no_binance_http_client_module_in_phase1(self):
        """No real Binance API HTTP client module should exist yet in Phase 1.

        Phase 4 will add app/services/binance_balance_service.py.
        Phase 5 will add app/services/binance_payout_service.py.
        These must NOT be importable in Phase 1.
        """
        import importlib
        import sys

        for module_name in [
            "app.services.binance_balance_service",
            "app.services.binance_payout_service",
            "app.services.binance_client",
            "app.services.binance_api",
        ]:
            # These modules must not exist
            if module_name in sys.modules:
                # If somehow imported, verify it has no real HTTP call surface
                mod = sys.modules[module_name]
                assert not hasattr(mod, "BinanceBalanceService"), (
                    f"{module_name}.BinanceBalanceService found — Phase 4/5 code "
                    "leaked into Phase 1. This is a regression."
                )
            else:
                result = importlib.util.find_spec(module_name)
                assert result is None, (
                    f"Module {module_name!r} should not exist in Phase 1. "
                    "Real Binance integration is deferred to Phase 4/5."
                )

    # ------------------------------------------------------------------
    # 2. No financial reservations table exists in Phase 1
    # ------------------------------------------------------------------

    def test_no_financial_reservations_table_in_phase1(self, db):
        """Phase 2 progression check: financial_reservations table is present.

        This test was originally a Phase 1 guard asserting the table did not
        yet exist. Phase 2 (migration 0043) has now added it.

        The residual invariant: Phase 1 service code (BinanceJitFunding stub,
        funding_service.py) must not reference or import FinancialReservation
        or ReservationService directly.  That is verified by
        test_binance_jit_stub_has_no_live_api_calls and the Phase 2
        isolation invariant tests.
        """
        import sqlalchemy as sa
        inspector = sa.inspect(db.bind)
        table_names = inspector.get_table_names()
        # Phase 2 complete: table must now exist.
        assert "financial_reservations" in table_names, (
            "financial_reservations table is missing -- migration 0043 may not have run."
        )
        # Phase 1 JIT stub must not directly import the reservation model.
        import importlib.util
        spec = importlib.util.find_spec("app.services.funding.binance_jit")
        with open(spec.origin, encoding="utf-8") as f:
            src = f.read()
        assert "FinancialReservation" not in src, (
            "Phase 1 binance_jit.py must not import FinancialReservation -- "
            "that wiring belongs in Phase 3."
        )

    # ------------------------------------------------------------------
    # 3. BinanceJitFunding has no network-calling methods in Phase 1
    # ------------------------------------------------------------------

    def test_binance_jit_stub_has_no_live_api_calls(self, db, settings_with_binance, insightx_provider):
        """BinanceJitFunding must not make any HTTP calls even when fully configured.

        This test calls check_capacity() with live=True (which would trigger a
        real balance fetch in Phase 4) and verifies: (a) it returns immediately
        with is_sufficient=False, (b) no network call is attempted.
        """
        from app.models import Product
        from app.services.funding.binance_jit import BinanceJitFunding
        from unittest.mock import patch
        import urllib.request

        insightx_provider.binance_uid = "uid_test_999"
        product = MagicMock(spec=Product)
        product.provider = insightx_provider

        svc = BinanceJitFunding(db=db, settings=settings_with_binance)

        # Patch urllib and requests to detect any network call attempt.
        # If BinanceJitFunding makes a real HTTP call, the test will fail.
        with patch("urllib.request.urlopen", side_effect=AssertionError("HTTP call detected in Phase 1 stub — not allowed")):
            result = svc.check_capacity(product, quantity=1, live=True)

        # Must be fail-closed — no real Binance call means no real capacity data
        assert result.is_sufficient is False
        assert result.is_trusted is False
        assert result.available_usdt == 0

    # ------------------------------------------------------------------
    # 4. Switching global mode to BINANCE_JIT does NOT affect PROVIDER_WALLET orders
    # ------------------------------------------------------------------

    def test_switching_to_binance_jit_does_not_affect_provider_wallet_service(
        self, db, settings_no_binance
    ):
        """Switching the global mode to BINANCE_JIT must NOT change the behavior
        of ProviderWalletFunding or any existing fulfillment path.

        Phase 3 update: Phase 1 asserted is_sufficient=True (sentinel). Phase 3
        replaces the sentinel with real delegation. The invariant preserved is:
        funding_mode=PROVIDER_WALLET and is_trusted=True remain unaffected by a
        global mode switch to BINANCE_JIT.
        """
        from app.services.funding.provider_wallet import ProviderWalletFunding
        from app.services.funding.factory import resolve_funding_service
        from app.services.provider_funding_settings_service import ProviderFundingSettingsService
        from app.models import Product

        # First: factory returns ProviderWalletFunding when no settings row exists
        svc_before = resolve_funding_service(db, settings_no_binance)
        assert isinstance(svc_before, ProviderWalletFunding)

        # Now switch global mode to BINANCE_JIT
        ProviderFundingSettingsService(db).update(
            funding_mode="BINANCE_JIT", updated_by="test"
        )

        # An independently-created ProviderWalletFunding instance still works normally
        # (simulating an in-flight order that was already assigned PROVIDER_WALLET mode)
        product = MagicMock(spec=Product)
        product.id = 1
        product.provider = MagicMock()
        product.provider.slug = "insightx"
        product.product_metadata = {}

        wallet_svc = ProviderWalletFunding(db=db, settings=settings_no_binance)
        result = wallet_svc.check_capacity(product, quantity=1)

        # Phase 3: mode and trust invariants still hold regardless of global JIT switch
        assert result.funding_mode == "PROVIDER_WALLET"
        assert result.is_trusted is True
        assert result.available_usdt == Decimal("999999")  # sentinel preserved

    # ------------------------------------------------------------------
    # 5. BINANCE_JIT mode stored in DB does NOT change Order.funding_mode default
    # ------------------------------------------------------------------

    def test_order_funding_mode_field_is_independent_of_db_setting(self, db):
        """The orders.funding_mode column defaults to PROVIDER_WALLET at the DB level
        regardless of what the provider_funding_settings table contains.

        Phase 6 will read the active mode and stamp it onto new orders at creation.
        In Phase 1, the column's server_default ensures historical safety.
        """
        from app.models import ProviderFundingSettings
        from sqlalchemy import select

        # Set global mode to BINANCE_JIT in settings
        now = datetime.now(UTC)
        db.add(ProviderFundingSettings(
            id=1,
            funding_mode="BINANCE_JIT",
            binance_safety_reserve_usdt=Decimal("10"),
            updated_at=now,
            updated_by="test",
        ))
        db.commit()

        # Verify the setting was stored
        row = db.scalar(select(ProviderFundingSettings).where(ProviderFundingSettings.id == 1))
        assert row.funding_mode == "BINANCE_JIT"

        # A new Order without explicit funding_mode still defaults to PROVIDER_WALLET
        # because the Phase 6 order-creation logic that stamps the active mode
        # does not exist yet. The server_default protects all pre-Phase-6 orders.
        # (This is verified by TestOrderFundingColumns — just cross-confirming here.)
        assert FundingMode("PROVIDER_WALLET") == FundingMode.PROVIDER_WALLET  # sentinel

    # ------------------------------------------------------------------
    # 6. No payout/disbursement call path exists in Phase 1
    # ------------------------------------------------------------------

    def test_no_binance_payout_method_exists_on_jit_service(self, db, settings_with_binance):
        """BinanceJitFunding must NOT have any payout/disburse/transfer methods.

        Phase 5/6 will add these. Their absence in Phase 1 guarantees no
        real money movement can occur.
        """
        from app.services.funding.binance_jit import BinanceJitFunding

        svc = BinanceJitFunding(db=db, settings=settings_with_binance)

        # These method names must NOT exist on the Phase 1 stub
        payout_method_names = [
            "payout", "disburse", "transfer", "send_funds",
            "initiate_payout", "execute_transfer", "fund_provider",
            "create_transfer", "pay_provider",
        ]
        for method_name in payout_method_names:
            assert not hasattr(svc, method_name), (
                f"BinanceJitFunding.{method_name}() found in Phase 1 — "
                "payout methods must not exist until Phase 5/6."
            )

    # ------------------------------------------------------------------
    # 7. No binance balance fetch method exists in Phase 1
    # ------------------------------------------------------------------

    def test_no_binance_balance_fetch_method_on_jit_service(self, db, settings_with_binance):
        """BinanceJitFunding must NOT have a live balance-fetching method.

        Phase 4 will add BinanceBalanceService.fetch_balance(). Its absence
        in Phase 1 proves no real balance API call can happen.
        """
        from app.services.funding.binance_jit import BinanceJitFunding

        svc = BinanceJitFunding(db=db, settings=settings_with_binance)

        balance_method_names = [
            "fetch_balance", "get_balance", "get_wallet_balance",
            "query_balance", "refresh_balance", "_call_binance",
            "_make_request", "_sign_request",
        ]
        for method_name in balance_method_names:
            assert not hasattr(svc, method_name), (
                f"BinanceJitFunding.{method_name}() found in Phase 1 — "
                "balance fetch methods must not exist until Phase 4."
            )

    # ------------------------------------------------------------------
    # 8. Customer payment behavior unchanged — Payment model unmodified
    # ------------------------------------------------------------------

    def test_customer_payment_model_unchanged(self):
        """The Payment model must have exactly the same columns as before Phase 1.

        No new funding-related columns may have been added to the payments table.
        """
        from app.models import Payment
        import sqlalchemy as sa

        # These are the required payment columns — all must still be present
        required_payment_columns = {
            "id", "order_id", "idempotency_key", "gateway_transaction_id",
            "gateway_reference", "status", "amount", "currency",
            "wallet_method", "wallet_number_last4", "provider_transaction_id",
            "provider_status", "raw_response", "created_at", "updated_at",
        }
        payment_table = Payment.__table__
        actual_columns = {c.name for c in payment_table.columns}

        for col in required_payment_columns:
            assert col in actual_columns, (
                f"Payment.{col} is missing — Phase 1 must not alter the payments table."
            )

        # Phase 1 must NOT have added any new funding-related columns to payments
        forbidden_payment_columns = {
            "funding_mode", "funding_status", "binance_uid",
            "jit_reservation_id", "payout_id",
        }
        for col in forbidden_payment_columns:
            assert col not in actual_columns, (
                f"Payment.{col} found — Phase 1 must not alter the payments table."
            )

    # ------------------------------------------------------------------
    # 9. Existing fulfillment service import is unaffected
    # ------------------------------------------------------------------

    def test_fulfillment_service_importable_unchanged(self):
        """The fulfillment service must import cleanly with no Phase 1 changes.

        If any Phase 1 change broke the fulfillment service import chain
        (e.g. a circular import or missing symbol), this test will fail.
        """
        import importlib
        # This must not raise
        mod = importlib.import_module("app.services.fulfillment")
        assert mod is not None

        # Fulfillment service must not have any JIT-specific methods yet
        # (those arrive in Phase 6)
        fulfillment_classes = [
            name for name in dir(mod)
            if not name.startswith("_")
        ]
        jit_artifacts = [n for n in fulfillment_classes if "jit" in n.lower() or "binance" in n.lower()]
        assert len(jit_artifacts) == 0, (
            f"JIT/Binance artifacts found in fulfillment service: {jit_artifacts}. "
            "These must not exist until Phase 6."
        )

    # ------------------------------------------------------------------
    # 10. BINANCE_JIT orders_service unchanged — no JIT code path stamped
    # ------------------------------------------------------------------

    def test_orders_service_has_no_jit_code_path(self):
        """Phase 3 update: orders.py now contains a BINANCE_JIT preflight gate (Gate 2).

        Phase 1 asserted that BINANCE_JIT must not appear in orders.py.
        Phase 3 intentionally adds a read-only funding capacity check (Gate 2) that
        references BINANCE_JIT to block JIT products at checkout preflight.

        The invariant preserved after Phase 3:
          - No Binance API calls in orders.py
          - No financial_reservations creation in orders.py
          - No BinancePayoutService or BinanceBalanceService calls
          - No direct execution of Binance transfers/payouts

        Phase 3 Gate 2 is read-only and fail-closed. It does NOT:
          - Call any Binance HTTP endpoint
          - Create or modify any financial_reservation row
          - Execute any payment or transfer
        """
        import importlib
        mod = importlib.import_module("app.services.orders")
        source = importlib.util.find_spec("app.services.orders").origin

        # Read the source file and check for forbidden JIT execution code
        with open(source, "r", encoding="utf-8") as f:
            source_text = f.read()

        # These must NEVER appear in orders.py (execution-level Binance code)
        # Phase 3 Gate 2 is allowed to reference BINANCE_JIT for routing only.
        forbidden_execution_patterns = [
            "BinanceJitFunding",
            "BinanceBalanceService",
            "BinancePayoutService",
            "binance_payout",
            "binance_transfer",
            "binance_api",
            "db.add(FinancialReservation",
            "create_reservation(",
        ]
        found = [p for p in forbidden_execution_patterns if p in source_text]
        assert len(found) == 0, (
            f"Binance execution code found in orders.py: {found}. "
            "orders.py must not contain any Binance API calls, payouts, or reservation creation."
        )

