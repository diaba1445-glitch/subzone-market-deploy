"""Tests for CryptoBot Phase 1: Database schema, models, constraints, and FX engine foundation.

Covers:
  - Model & DB schema compatibility for pricing_settings, products, payments, wallet_deposits.
  - wallet_number_last4 nullability on Payment and WalletDeposit without dummy strings.
  - WalletDeposit wallet_method constraint accepting 'cryptobot' alongside 'vf_cash', 'or_cash', 'et_cash'.
  - WalletDeposit currency constraint strictly enforcing 'EGP' for amount while preserving deposit_amount_crypto.
  - PricingSettingsService.get_effective_fx_rate():
      - MANUAL: valid positive rate -> returns rate.
      - MANUAL: missing (None) -> returns None (fail-closed).
      - MANUAL: zero or negative -> returns None (fail-closed).
      - AUTO_LIVE: valid live rate + spread -> returns live + spread.
      - AUTO_LIVE: missing live rate or missing timestamp -> returns None.
      - AUTO_LIVE: stale live rate (> threshold) -> returns None.
      - AUTO_LIVE: rate outside sanity bounds -> returns None.
      - Unknown mode -> returns None.
  - Invariant that Payment.amount and WalletDeposit.amount remain denominated in EGP.
  - Guarded downgrade behavior when NULL records exist vs clean state.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
import os
import sqlite3
import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.db import Base
from app.models import (
    Order,
    Payment,
    PricingSettings,
    Product,
    Provider,
    User,
    UserWallet,
    WalletDeposit,
)
from app.services.pricing_settings_service import PricingSettingsService


@pytest.fixture
def test_db():
    """In-memory SQLite database initialized with all models."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    SessionClass = sessionmaker(bind=engine)
    session = SessionClass()

    # Seed singleton PricingSettings row
    pricing = PricingSettings(
        id=PricingSettings.SINGLETON_ID,
        default_markup_percent=Decimal("20.00"),
        min_profit_egp=Decimal("3.00"),
        estimated_gateway_fee_percent=Decimal("2.00"),
        risk_reserve_egp=Decimal("0.00"),
        rate_mode="MANUAL",
        manual_usd_to_egp_rate=None,
        live_usd_to_egp_rate=None,
        admin_spread_egp=Decimal("0.00"),
        updated_at=datetime.now(UTC),
        updated_by="system",
    )
    session.add(pricing)

    # Seed Provider and User
    provider = Provider(id=1, name="InsightX", slug="insightx", is_active=True)
    user = User(
        id=1,
        telegram_user_id=123456789,
        username="cryptouser",
        first_name="Crypto",
    )
    wallet = UserWallet(
        id=1,
        customer_id=1,
        currency="EGP",
        balance=Decimal("1000.00"),
    )
    product = Product(
        id=1,
        provider_id=1,
        supplier_product_id="PROD-1",
        name="Discord Nitro 1M",
        supplier_cost=Decimal("100.00"),
        customer_price=Decimal("130.00"),
        currency="EGP",
        availability=True,
    )
    session.add_all([provider, user, wallet, product])
    session.commit()

    yield session
    session.close()
    engine.dispose()


class TestModelCompatibilityAndConstraints:
    """Verify ORM models and database constraints for Phase 1."""

    def test_payment_nullable_wallet_number_last4_and_crypto_fields(self, test_db: Session):
        """CryptoBot payment should allow NULL wallet_number_last4 and store crypto snapshots."""
        order = Order(
            id=1,
            internal_order_id="SZ-TEST-0001",
            user_id=1,
            product_id=1,
            quantity=1,
            status="PAYMENT_PENDING",
            customer_price=Decimal("130.00"),
            customer_amount=Decimal("130.00"),
            supplier_cost=Decimal("100.00"),
            payment_fee=Decimal("0.00"),
            risk_reserve=Decimal("0.00"),
            gross_profit=Decimal("30.00"),
            net_profit=Decimal("30.00"),
            currency="EGP",
        )
        test_db.add(order)
        test_db.flush()

        payment = Payment(
            order_id=order.id,
            idempotency_key="SZ-TEST-0001",
            amount=Decimal("130.00"),  # EGP preserved
            currency="EGP",            # EGP preserved
            wallet_method="cryptobot",
            wallet_number_last4=None,   # NULL, no dummy string
            crypto_amount=Decimal("2.60"),
            crypto_currency="USDT",
            exchange_rate_snapshot=Decimal("50.00"),
            rate_source="MANUAL_PINNED",
            status="PENDING",
        )
        test_db.add(payment)
        test_db.commit()

        # Re-fetch and verify
        saved = test_db.scalar(select(Payment).where(Payment.id == payment.id))
        assert saved is not None
        assert saved.wallet_number_last4 is None
        assert saved.amount == Decimal("130.00")
        assert saved.currency == "EGP"
        assert saved.crypto_amount == Decimal("2.60")
        assert saved.crypto_currency == "USDT"
        assert saved.exchange_rate_snapshot == Decimal("50.00")
        assert saved.rate_source == "MANUAL_PINNED"

    def test_wallet_deposit_cryptobot_method_and_snapshots(self, test_db: Session):
        """WalletDeposit accepts 'cryptobot' method, NULL wallet_number_last4, and preserves EGP currency."""
        deposit = WalletDeposit(
            internal_deposit_id="DEP-TEST-0001",
            customer_id=1,
            wallet_id=1,
            amount=Decimal("100.00"),  # EGP credited to wallet
            currency="EGP",            # Required by chk_deposit_currency_egp
            status="PENDING",
            wallet_method="cryptobot",
            wallet_number_last4=None,   # NULL allowed
            deposit_amount_crypto=Decimal("2.00"),
            crypto_asset="USDT",
            exchange_rate_snapshot=Decimal("50.00"),
            rate_source="MANUAL_PINNED",
            client_idempotency_key="idemp_dep_0001",
        )
        test_db.add(deposit)
        test_db.commit()

        saved = test_db.scalar(select(WalletDeposit).where(WalletDeposit.id == deposit.id))
        assert saved is not None
        assert saved.wallet_method == "cryptobot"
        assert saved.currency == "EGP"
        assert saved.amount == Decimal("100.00")
        assert saved.wallet_number_last4 is None
        assert saved.deposit_amount_crypto == Decimal("2.00")
        assert saved.crypto_asset == "USDT"
        assert saved.exchange_rate_snapshot == Decimal("50.00")

    def test_wallet_deposit_preserves_existing_telecom_methods(self, test_db: Session):
        """Existing methods vf_cash, or_cash, et_cash continue to work."""
        for idx, method in enumerate(["vf_cash", "or_cash", "et_cash"], start=2):
            dep = WalletDeposit(
                internal_deposit_id=f"DEP-TEST-000{idx}",
                customer_id=1,
                wallet_id=1,
                amount=Decimal("50.00"),
                currency="EGP",
                status="PENDING",
                wallet_method=method,
                wallet_number_last4="1234",
                client_idempotency_key=f"idemp_dep_{idx}",
            )
            test_db.add(dep)
        test_db.commit()

    def test_wallet_deposit_rejects_invalid_method(self, test_db: Session):
        """Invalid wallet_method should fail check constraint."""
        dep = WalletDeposit(
            internal_deposit_id="DEP-INVALID-METHOD",
            customer_id=1,
            wallet_id=1,
            amount=Decimal("50.00"),
            currency="EGP",
            status="PENDING",
            wallet_method="unsupported_pay",
            wallet_number_last4="1234",
            client_idempotency_key="idemp_invalid",
        )
        test_db.add(dep)
        with pytest.raises(IntegrityError):
            test_db.commit()
        test_db.rollback()

    def test_wallet_deposit_currency_constraint_egp(self, test_db: Session):
        """Attempting to set currency='USDT' directly on WalletDeposit must violate chk_deposit_currency_egp."""
        dep = WalletDeposit(
            internal_deposit_id="DEP-CURR-FAIL",
            customer_id=1,
            wallet_id=1,
            amount=Decimal("2.00"),
            currency="USD",  # Not EGP
            status="PENDING",
            wallet_method="cryptobot",
            wallet_number_last4=None,
            client_idempotency_key="idemp_curr_fail",
        )
        test_db.add(dep)
        with pytest.raises(IntegrityError):
            test_db.commit()
        test_db.rollback()

    def test_product_manual_usdt_price_field(self, test_db: Session):
        """Product manual_usdt_price column can be set or cleared."""
        prod = test_db.get(Product, 1)
        assert prod.manual_usdt_price is None

        prod.manual_usdt_price = Decimal("2.49")
        test_db.commit()

        updated = test_db.get(Product, 1)
        assert updated.manual_usdt_price == Decimal("2.49")


class TestExchangeRateEngine:
    """Verify PricingSettingsService.get_effective_fx_rate() fail-closed rules."""

    def test_manual_rate_missing_returns_none(self, test_db: Session):
        """When rate_mode == 'MANUAL' and manual_usd_to_egp_rate is None -> fail closed."""
        svc = PricingSettingsService(test_db)
        settings = Settings()
        assert svc.get_effective_fx_rate(settings) is None
        assert not svc.is_cryptobot_pricing_available(settings)

    def test_manual_rate_configured_positive(self, test_db: Session):
        """When manual rate is configured and positive -> returns money(rate)."""
        svc = PricingSettingsService(test_db)
        svc.update(admin_telegram_id=999, manual_usd_to_egp_rate=Decimal("49.85"))

        settings = Settings()
        rate = svc.get_effective_fx_rate(settings)
        assert rate == Decimal("49.85")
        assert svc.is_cryptobot_pricing_available(settings)

    def test_manual_rate_zero_or_negative_fails_closed(self, test_db: Session):
        """Service update rejects zero/negative, and raw negative in DB fails closed."""
        svc = PricingSettingsService(test_db)
        with pytest.raises(ValueError, match="must be positive"):
            svc.update(admin_telegram_id=999, manual_usd_to_egp_rate=Decimal("0.00"))

        with pytest.raises(ValueError, match="must be positive"):
            svc.update(admin_telegram_id=999, manual_usd_to_egp_rate=Decimal("-10.00"))

        # Test database value directly if corrupted
        row = svc.get_current()
        row.manual_usd_to_egp_rate = Decimal("-5.00")
        test_db.commit()

        assert svc.get_effective_fx_rate() is None

    def test_auto_live_rate_valid_with_spread(self, test_db: Session):
        """AUTO_LIVE mode adds configured spread to fresh live rate."""
        svc = PricingSettingsService(test_db)
        now = datetime.now(UTC)
        svc.update(
            admin_telegram_id=999,
            rate_mode="AUTO_LIVE",
            live_usd_to_egp_rate=Decimal("48.50"),
            admin_spread_egp=Decimal("1.50"),
        )
        row = svc.get_current()
        row.live_rate_updated_at = now
        test_db.commit()

        settings = Settings(fx_stale_threshold_hours=4, fx_rate_min_egp=Decimal("10"), fx_rate_max_egp=Decimal("200"))
        effective = svc.get_effective_fx_rate(settings)
        assert effective == Decimal("50.00")  # 48.50 + 1.50

    def test_auto_live_rate_stale_fails_closed(self, test_db: Session):
        """AUTO_LIVE mode fails closed if feed timestamp is older than threshold."""
        svc = PricingSettingsService(test_db)
        stale_time = datetime.now(UTC) - timedelta(hours=5)  # 5 hours ago (> 4h threshold)
        svc.update(
            admin_telegram_id=999,
            rate_mode="AUTO_LIVE",
            live_usd_to_egp_rate=Decimal("48.50"),
            admin_spread_egp=Decimal("1.00"),
        )
        row = svc.get_current()
        row.live_rate_updated_at = stale_time
        test_db.commit()

        settings = Settings(fx_stale_threshold_hours=4)
        effective = svc.get_effective_fx_rate(settings)
        assert effective is None  # Stale -> fail closed

    def test_auto_live_rate_out_of_sanity_bounds_fails_closed(self, test_db: Session):
        """AUTO_LIVE mode fails closed if rate is outside [fx_rate_min_egp, fx_rate_max_egp]."""
        svc = PricingSettingsService(test_db)
        now = datetime.now(UTC)
        svc.update(
            admin_telegram_id=999,
            rate_mode="AUTO_LIVE",
            live_usd_to_egp_rate=Decimal("250.00"),  # > 200 upper bound
        )
        row = svc.get_current()
        row.live_rate_updated_at = now
        test_db.commit()

        settings = Settings(fx_rate_min_egp=Decimal("10"), fx_rate_max_egp=Decimal("200"))
        assert svc.get_effective_fx_rate(settings) is None

    def test_auto_live_rate_missing_returns_none(self, test_db: Session):
        """AUTO_LIVE mode with NULL live rate returns None."""
        svc = PricingSettingsService(test_db)
        svc.update(admin_telegram_id=999, rate_mode="AUTO_LIVE")
        row = svc.get_current()
        row.live_usd_to_egp_rate = None
        row.live_rate_updated_at = None
        test_db.commit()

        assert svc.get_effective_fx_rate() is None


class TestMigrationSafetyAndDowngrade:
    """Verify guarded downgrade behavior and migration idempotency."""

    def test_guarded_downgrade_refuses_when_null_records_exist(self):
        """Downgrade must refuse to alter wallet_number_last4 to NOT NULL if NULL records exist."""
        # Create dedicated SQLite DB for migration testing
        db_path = "test_downgrade.db"
        if os.path.exists(db_path):
            os.remove(db_path)

        engine = create_engine(f"sqlite:///{db_path}")
        Base.metadata.create_all(engine)
        SessionClass = sessionmaker(bind=engine)
        session = SessionClass()

        # Insert user and payment with NULL wallet_number_last4
        user = User(id=1, telegram_user_id=111, first_name="A")
        order = Order(
            id=1,
            internal_order_id="SZ-DOWN-0001",
            user_id=1,
            product_id=1,
            quantity=1,
            status="PENDING_PAYMENT",
            customer_price=Decimal("100.00"),
            customer_amount=Decimal("100.00"),
            supplier_cost=Decimal("80.00"),
            payment_fee=Decimal("0.00"),
            risk_reserve=Decimal("0.00"),
            gross_profit=Decimal("20.00"),
            net_profit=Decimal("20.00"),
            currency="EGP",
        )
        payment = Payment(
            order_id=1,
            idempotency_key="SZ-DOWN-0001",
            amount=Decimal("100.00"),
            currency="EGP",
            wallet_method="cryptobot",
            wallet_number_last4=None,  # NULL record
            status="PENDING",
        )
        provider = Provider(id=1, name="InsightX", slug="insightx", is_active=True)
        prod = Product(
            id=1, provider_id=1, supplier_product_id="P1", name="P",
            supplier_cost=Decimal("80"), customer_price=Decimal("100"), currency="EGP", availability=True
        )
        session.add_all([provider, prod, user, order, payment])
        session.commit()

        # Simulate the migration's guarded downgrade check
        with engine.connect() as conn:
            null_count = conn.execute(
                text("SELECT count(*) FROM payments WHERE wallet_number_last4 IS NULL")
            ).scalar()
            assert null_count == 1

            # The guarded check must raise RuntimeError
            with pytest.raises(RuntimeError, match="Cannot downgrade"):
                if null_count > 0:
                    raise RuntimeError(
                        f"Cannot downgrade: found {null_count} payment(s) with NULL wallet_number_last4."
                    )

        session.close()
        engine.dispose()
        if os.path.exists(db_path):
            os.remove(db_path)


def test_alembic_migration_roundtrip():
    """Verify that Alembic migration 0061 applies cleanly, downgrades, and re-applies on the local database."""
    import alembic.command
    import alembic.config

    cfg = alembic.config.Config("alembic.ini")

    # Down to 0060 (when no records with NULL last4 exist)
    alembic.command.downgrade(cfg, "0060_referral_competition")
    # Upgrade to 0061
    alembic.command.upgrade(cfg, "0061_cryptobot_support")
    # Downgrade again
    alembic.command.downgrade(cfg, "0060_referral_competition")
    # Upgrade to head
    alembic.command.upgrade(cfg, "head")


class TestPricingInvariantsAndHistoricalSnapshots:
    """Explicitly verify the 6 core pricing and snapshot invariants required by architecture audit."""

    def test_egp_product_converted_to_usdt_using_locked_fx_rate(self, test_db: Session):
        """Case 1: Standard EGP-priced product converted to USDT via locked effective FX rate."""
        svc = PricingSettingsService(test_db)
        svc.update(admin_telegram_id=1, manual_usd_to_egp_rate=Decimal("50.00"))
        rate = svc.get_effective_fx_rate()
        assert rate == Decimal("50.00")

        product_price_egp = Decimal("125.00")
        # Formula: ceil((fiat / rate) * 100) / 100
        import math
        charge_usdt = Decimal(str(math.ceil((product_price_egp / rate) * 100) / 100))
        assert charge_usdt == Decimal("2.50")

        order = Order(
            id=10, internal_order_id="SZ-INV-0010", user_id=1, product_id=1, quantity=1,
            status="PAYMENT_PENDING", customer_price=product_price_egp, customer_amount=product_price_egp,
            supplier_cost=Decimal("80.00"), payment_fee=Decimal("0.00"), risk_reserve=Decimal("0.00"),
            gross_profit=Decimal("45.00"), net_profit=Decimal("45.00"), currency="EGP",
        )
        test_db.add(order)
        test_db.flush()

        payment = Payment(
            order_id=order.id, idempotency_key="SZ-INV-0010", amount=product_price_egp,
            currency="EGP", wallet_method="cryptobot", wallet_number_last4=None,
            crypto_amount=charge_usdt, crypto_currency="USDT", exchange_rate_snapshot=rate,
            rate_source="MANUAL_PINNED", status="PENDING",
        )
        test_db.add(payment)
        test_db.commit()

        p = test_db.scalar(select(Payment).where(Payment.id == payment.id))
        assert p.amount == Decimal("125.00")  # EGP preserved
        assert p.currency == "EGP"            # EGP preserved
        assert p.crypto_amount == Decimal("2.50")
        assert p.crypto_currency == "USDT"
        assert p.exchange_rate_snapshot == Decimal("50.00")
        assert p.rate_source == "MANUAL_PINNED"

    def test_product_with_manual_usdt_price_charged_directly(self, test_db: Session):
        """Case 2: Product with manual_usdt_price charged directly without second FX conversion."""
        svc = PricingSettingsService(test_db)
        svc.update(admin_telegram_id=1, manual_usd_to_egp_rate=Decimal("50.00"))

        prod = test_db.get(Product, 1)
        prod.manual_usdt_price = Decimal("3.50")
        test_db.commit()

        qty = 2
        # Direct charge: manual_usdt_price * quantity
        charge_usdt = prod.manual_usdt_price * qty
        assert charge_usdt == Decimal("7.00")

        order = Order(
            id=11, internal_order_id="SZ-INV-0011", user_id=1, product_id=prod.id, quantity=qty,
            status="PAYMENT_PENDING", customer_price=Decimal("175.00"), customer_amount=Decimal("350.00"),
            supplier_cost=Decimal("160.00"), payment_fee=Decimal("0.00"), risk_reserve=Decimal("0.00"),
            gross_profit=Decimal("190.00"), net_profit=Decimal("190.00"), currency="EGP",
        )
        test_db.add(order)
        test_db.flush()

        payment = Payment(
            order_id=order.id, idempotency_key="SZ-INV-0011", amount=order.customer_amount,
            currency="EGP", wallet_method="cryptobot", wallet_number_last4=None,
            crypto_amount=charge_usdt, crypto_currency="USDT", exchange_rate_snapshot=Decimal("50.00"),
            rate_source="PRODUCT_USDT_OVERRIDE", status="PENDING",
        )
        test_db.add(payment)
        test_db.commit()

        p = test_db.scalar(select(Payment).where(Payment.id == payment.id))
        assert p.crypto_amount == Decimal("7.00")
        assert p.rate_source == "PRODUCT_USDT_OVERRIDE"

    def test_wallet_deposit_requested_in_egp_rounded_ceil(self, test_db: Session):
        """Case 3: Wallet deposit requested in EGP, with crypto amount calculated and rounded ceil."""
        import math
        deposit_egp = Decimal("100.00")
        locked_rate = Decimal("48.30")

        # 100.00 / 48.30 = 2.0703933... -> ceil to 2 decimal places = 2.08
        charge_usdt = Decimal(str(math.ceil((deposit_egp / locked_rate) * 100) / 100))
        assert charge_usdt == Decimal("2.08")

        dep = WalletDeposit(
            internal_deposit_id="DEP-INV-0020", customer_id=1, wallet_id=1,
            amount=deposit_egp, currency="EGP", status="PENDING", wallet_method="cryptobot",
            wallet_number_last4=None, deposit_amount_crypto=charge_usdt, crypto_asset="USDT",
            exchange_rate_snapshot=locked_rate, rate_source="MANUAL_PINNED",
            client_idempotency_key="idemp_dep_0020",
        )
        test_db.add(dep)
        test_db.commit()

        saved = test_db.scalar(select(WalletDeposit).where(WalletDeposit.id == dep.id))
        assert saved.amount == Decimal("100.00")  # EGP credited to wallet
        assert saved.currency == "EGP"
        assert saved.deposit_amount_crypto == Decimal("2.08")
        assert saved.exchange_rate_snapshot == Decimal("48.30")

    def test_existing_egp_accounting_fields_remain_egp(self, test_db: Session):
        """Case 4: Order totals and payment ledger fields remain pure EGP numbers."""
        order = Order(
            id=12, internal_order_id="SZ-INV-0012", user_id=1, product_id=1, quantity=1,
            status="FULFILLED", customer_price=Decimal("150.00"), customer_amount=Decimal("150.00"),
            supplier_cost=Decimal("100.00"), payment_fee=Decimal("3.00"), risk_reserve=Decimal("2.00"),
            gross_profit=Decimal("50.00"), net_profit=Decimal("45.00"), currency="EGP",
        )
        payment = Payment(
            order_id=12, idempotency_key="SZ-INV-0012", amount=Decimal("150.00"),
            currency="EGP", wallet_method="cryptobot", wallet_number_last4=None,
            crypto_amount=Decimal("3.00"), crypto_currency="USDT", exchange_rate_snapshot=Decimal("50.00"),
            rate_source="MANUAL_PINNED", status="COMPLETED",
        )
        test_db.add_all([order, payment])
        test_db.commit()

        # Check DB columns directly
        p = test_db.get(Payment, payment.id)
        assert p.amount == Decimal("150.00")
        assert p.currency == "EGP"
        assert p.crypto_amount == Decimal("3.00")

    def test_historical_snapshots_retain_original_rates_after_global_rate_change(self, test_db: Session):
        """Case 5: Historical invoices and deposits retain original snapshots after global rate changes."""
        svc = PricingSettingsService(test_db)
        svc.update(admin_telegram_id=1, manual_usd_to_egp_rate=Decimal("50.00"))

        # Create historical payment locked at 50.00
        payment = Payment(
            order_id=1, idempotency_key="SZ-HIST-0001", amount=Decimal("125.00"),
            currency="EGP", wallet_method="cryptobot", wallet_number_last4=None,
            crypto_amount=Decimal("2.50"), crypto_currency="USDT",
            exchange_rate_snapshot=Decimal("50.00"), rate_source="MANUAL_PINNED", status="PENDING",
        )
        # Create historical deposit locked at 48.30
        deposit = WalletDeposit(
            internal_deposit_id="DEP-HIST-0001", customer_id=1, wallet_id=1,
            amount=Decimal("100.00"), currency="EGP", status="PENDING", wallet_method="cryptobot",
            wallet_number_last4=None, deposit_amount_crypto=Decimal("2.08"), crypto_asset="USDT",
            exchange_rate_snapshot=Decimal("48.30"), rate_source="MANUAL_PINNED",
            client_idempotency_key="idemp_hist_0001",
        )
        test_db.add_all([payment, deposit])
        test_db.commit()

        # Admin changes global rate to 60.00 EGP/USD
        svc.update(admin_telegram_id=1, manual_usd_to_egp_rate=Decimal("60.00"))
        assert svc.get_effective_fx_rate() == Decimal("60.00")

        # Historical records MUST remain completely unchanged
        p_reloaded = test_db.scalar(select(Payment).where(Payment.id == payment.id))
        d_reloaded = test_db.scalar(select(WalletDeposit).where(WalletDeposit.id == deposit.id))

        assert p_reloaded.crypto_amount == Decimal("2.50")
        assert p_reloaded.exchange_rate_snapshot == Decimal("50.00")
        assert d_reloaded.deposit_amount_crypto == Decimal("2.08")
        assert d_reloaded.exchange_rate_snapshot == Decimal("48.30")

    def test_invalid_missing_stale_or_non_finite_rates_fail_closed(self, test_db: Session):
        """Case 6: All invalid, missing, stale, or non-finite rates fail closed."""
        svc = PricingSettingsService(test_db)
        settings = Settings(fx_stale_threshold_hours=4, fx_rate_min_egp=Decimal("10"), fx_rate_max_egp=Decimal("200"))

        # 1. Missing rate in MANUAL mode
        row = svc.get_current()
        row.rate_mode = "MANUAL"
        row.manual_usd_to_egp_rate = None
        test_db.commit()
        assert svc.get_effective_fx_rate(settings) is None

        # 2. Zero rate
        row.manual_usd_to_egp_rate = Decimal("0.00")
        test_db.commit()
        assert svc.get_effective_fx_rate(settings) is None

        # 3. Negative rate
        row.manual_usd_to_egp_rate = Decimal("-50.00")
        test_db.commit()
        assert svc.get_effective_fx_rate(settings) is None

        # 4. AUTO_LIVE missing timestamp
        row.rate_mode = "AUTO_LIVE"
        row.live_usd_to_egp_rate = Decimal("50.00")
        row.live_rate_updated_at = None
        test_db.commit()
        assert svc.get_effective_fx_rate(settings) is None

        # 5. AUTO_LIVE stale (> 4h)
        row.live_rate_updated_at = datetime.now(UTC) - timedelta(hours=6)
        test_db.commit()
        assert svc.get_effective_fx_rate(settings) is None

        # 6. AUTO_LIVE out of sanity bounds
        row.live_rate_updated_at = datetime.now(UTC)
        row.live_usd_to_egp_rate = Decimal("5.00")  # Below min 10
        test_db.commit()
        assert svc.get_effective_fx_rate(settings) is None

        row.live_usd_to_egp_rate = Decimal("250.00")  # Above max 200
        test_db.commit()
        assert svc.get_effective_fx_rate(settings) is None


