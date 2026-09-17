"""tests/test_phase7a_remediation.py

Remediation Test Suite for Phase 7A Production Gate (Revision 7):
  - FIND-01A & FIND-01B:
      * Wallet referral success when referrer also paid with wallet ("WLLT" not falsely flagged as fraud)
      * Promo failure rollback in checkout_with_wallet (zero partial commit)
      * Referral failure rollback in checkout_with_wallet (zero partial commit)
      * Legacy ReferralService caller_owns_commit=False commits independently
  - FIND-02:
      * Bidirectional reconciliation: wallet-funded order with missing STORE_PURCHASE fails
      * Duplicate STORE_PURCHASE detected and fails
      * Orphan STORE_PURCHASE fails
      * Customer mismatch fails
      * Amount mismatch fails
      * Clean matching order + STORE_PURCHASE passes
"""
from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import (
    Category,
    CheckoutSession,
    Order,
    Payment,
    Product,
    PromoCode,
    Provider,
    Referral,
    ReferralSettings,
    User,
    UserWallet,
    WalletTransaction,
)
from app.services.orders import OrderService
from app.services.reconciliation import ReconciliationService
from app.services.referral_service import ReferralService
from app.services.wallet_service import WalletService


@pytest.fixture()
def setup_remediation_env(db: Session):
    provider = Provider(id=901, slug="remed_provider", name="Remed Provider", is_active=True)
    category = Category(id=901, slug="remed_cat", name="Remed Category", is_active=True)
    db.add_all([provider, category])

    product = Product(
        id=9001,
        provider_id=901,
        supplier_product_id="remed-prod-1",
        name="Remediation Product",
        category_id=901,
        supplier_cost=Decimal("40.00"),
        customer_price=Decimal("100.00"),
        customer_price_override_egp=Decimal("100.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
    )
    db.add(product)

    referrer = User(id=9101, telegram_user_id=999101, username="referrer_user", first_name="Referrer")
    referee = User(id=9102, telegram_user_id=999102, username="referee_user", first_name="Referee")
    buyer = User(id=9103, telegram_user_id=999103, username="buyer_user", first_name="Buyer")
    db.add_all([referrer, referee, buyer])

    # Enable referral settings
    ref_settings = ReferralSettings(
        id=1,
        is_enabled=True,
        tier1_enabled=True,
        tier2_enabled=True,
        tier2_min_order_amount=Decimal("50.00"),
        anti_fraud_same_phone=True,
        tier2_reward_friend=True,
    )
    db.merge(ref_settings)
    db.commit()

    return {
        "product": product,
        "referrer": referrer,
        "referee": referee,
        "buyer": buyer,
    }


# ==============================================================================
# FIND-01 TESTS: Referral Transaction Boundaries & Anti-Fraud Sentinel
# ==============================================================================

def test_wallet_referral_with_wallet_funded_referrer(
    db: Session,
    setup_remediation_env: dict,
    settings: Settings,
):
    """FIND-01: Referrer paid with Subzone Wallet ("WLLT"). Referee also pays with Subzone Wallet.

    Referral MUST NOT be rejected for anti-fraud same-phone matching on "WLLT".
    It must successfully CONVERT and award Tier 2 chances.
    """
    referrer = setup_remediation_env["referrer"]
    referee = setup_remediation_env["referee"]
    product = setup_remediation_env["product"]

    wallet_svc = WalletService(db)
    order_svc = OrderService(db, settings)

    # 1. Setup Referrer's previous wallet purchase with "WLLT"
    ref_wallet = wallet_svc.get_or_create_wallet(referrer.id)
    wallet_svc.credit(ref_wallet.id, Decimal("100.00"), "ADMIN_CREDIT", "admin", "ref_init")
    ref_session = order_svc.start_checkout(referrer.telegram_user_id, product.id, 1)
    order_svc.set_checkout_payment_details(ref_session.id, "subzone_wallet")
    ref_order, ref_pmt = order_svc.checkout_with_wallet(ref_session.id)
    assert ref_pmt.wallet_number_last4 == "WLLT"

    # 2. Setup Referral relationship between Referrer and Referee
    referral = Referral(
        referrer_id=referrer.id,
        referee_id=referee.id,
        status="PENDING",
    )
    db.add(referral)
    db.commit()

    # 3. Referee purchases with Subzone Wallet ("WLLT")
    referee_wallet = wallet_svc.get_or_create_wallet(referee.id)
    wallet_svc.credit(referee_wallet.id, Decimal("100.00"), "ADMIN_CREDIT", "admin", "referee_init")
    referee_session = order_svc.start_checkout(referee.telegram_user_id, product.id, 1)
    order_svc.set_checkout_payment_details(referee_session.id, "subzone_wallet")
    referee_order, referee_pmt = order_svc.checkout_with_wallet(referee_session.id)

    # 4. Verify referral is CONVERTED, NOT REJECTED!
    db.refresh(referral)
    assert referral.status == "CONVERTED", f"Expected CONVERTED but got {referral.status} (Anti-fraud false positive!)"
    assert referral.qualifying_order_id == referee_order.id
    assert referee_wallet.balance == Decimal("0.00")


def test_promo_failure_rolls_back_wallet_checkout(
    db: Session,
    setup_remediation_env: dict,
    settings: Settings,
):
    """FIND-01: When downstream PromoCodeService.record_usage fails, the entire checkout

    transaction (wallet debit, payment, order transition) must roll back. Zero partial commit.
    """
    buyer = setup_remediation_env["buyer"]
    product = setup_remediation_env["product"]

    # Create promo code
    promo = PromoCode(
        code="FAILPROMO10",
        discount_type="FIXED",
        discount_value=Decimal("10.00"),
        is_active=True,
    )
    db.add(promo)
    db.commit()

    wallet_svc = WalletService(db)
    order_svc = OrderService(db, settings)

    wallet = wallet_svc.get_or_create_wallet(buyer.id)
    wallet_svc.credit(wallet.id, Decimal("100.00"), "ADMIN_CREDIT", "admin", "buyer_init")
    assert wallet.balance == Decimal("100.00")

    session = order_svc.start_checkout(buyer.telegram_user_id, product.id, 1)
    order_svc.set_checkout_payment_details(session.id, "subzone_wallet")
    session.promocode_id = promo.id
    db.commit()

    # Simulate PromoCodeService.record_usage throwing an unhandled error
    with patch("app.services.promocode_service.PromoCodeService.record_usage", side_effect=RuntimeError("Simulated Promo Error")):
        with pytest.raises(RuntimeError, match="Simulated Promo Error"):
            order_svc.checkout_with_wallet(session.id)

    # Verify atomic rollback: wallet remains 100.00 EGP, no order committed, no payment
    db.rollback()
    refreshed_wallet = db.get(UserWallet, wallet.id)
    assert refreshed_wallet.balance == Decimal("100.00"), "Wallet debit should have rolled back!"

    # Verify no Order created for this session in DB
    existing_order = db.scalar(select(Order).where(Order.checkout_session_id == session.id))
    assert existing_order is None, "Order should have rolled back!"

    # Verify no STORE_PURCHASE in wallet ledger
    txs = list(db.scalars(select(WalletTransaction).where(WalletTransaction.wallet_id == wallet.id)).all())
    assert len(txs) == 1  # only ADMIN_CREDIT
    assert txs[0].type == "ADMIN_CREDIT"


def test_referral_failure_rolls_back_wallet_checkout(
    db: Session,
    setup_remediation_env: dict,
    settings: Settings,
):
    """FIND-01: When ReferralService.handle_order_completed fails, the checkout

    transaction rolls back completely. Zero partial commit.
    """
    buyer = setup_remediation_env["buyer"]
    product = setup_remediation_env["product"]

    wallet_svc = WalletService(db)
    order_svc = OrderService(db, settings)

    wallet = wallet_svc.get_or_create_wallet(buyer.id)
    wallet_svc.credit(wallet.id, Decimal("100.00"), "ADMIN_CREDIT", "admin", "buyer_init_2")
    assert wallet.balance == Decimal("100.00")

    session = order_svc.start_checkout(buyer.telegram_user_id, product.id, 1)
    order_svc.set_checkout_payment_details(session.id, "subzone_wallet")
    db.commit()

    # Simulate ReferralService throwing an exception
    with patch("app.services.referral_service.ReferralService.handle_order_completed", side_effect=RuntimeError("Simulated Referral Error")):
        with pytest.raises(RuntimeError, match="Simulated Referral Error"):
            order_svc.checkout_with_wallet(session.id)

    # Verify atomic rollback
    db.rollback()
    refreshed_wallet = db.get(UserWallet, wallet.id)
    assert refreshed_wallet.balance == Decimal("100.00"), "Wallet debit should have rolled back!"

    existing_order = db.scalar(select(Order).where(Order.checkout_session_id == session.id))
    assert existing_order is None, "Order should have rolled back!"


def test_legacy_referral_service_commits_when_caller_owns_commit_false(
    db: Session,
    setup_remediation_env: dict,
):
    """FIND-01: Existing callers that omit caller_owns_commit or set it to False

    must preserve legacy behavior (commit takes place).
    """
    referrer = setup_remediation_env["referrer"]
    referee = setup_remediation_env["referee"]
    product = setup_remediation_env["product"]

    referral = Referral(
        referrer_id=referrer.id,
        referee_id=referee.id,
        status="PENDING",
    )
    db.add(referral)
    db.commit()

    order = Order(
        user_id=referee.id,
        product_id=product.id,
        quantity=1,
        internal_order_id="LEGACY_ORD_01",
        customer_price=Decimal("100.00"),
        customer_amount=Decimal("100.00"),
        supplier_cost=Decimal("40.00"),
        currency="EGP",
        status="FULFILLED",
    )
    db.add(order)
    db.commit()

    svc = ReferralService(db)
    chances = svc.handle_order_completed(order, caller_owns_commit=False)

    # Verify changes were committed to DB
    db.rollback()  # If it committed, rollback won't undo referral status
    db.refresh(referral)
    assert referral.status == "CONVERTED"
    assert len(chances) > 0


# ==============================================================================
# FIND-02 TESTS: Bidirectional Cross-Domain Reconciliation
# ==============================================================================

def test_reconciliation_missing_store_purchase_detected(
    db: Session,
    setup_remediation_env: dict,
    settings: Settings,
):
    """FIND-02: A completed wallet order exists, but its STORE_PURCHASE ledger

    transaction is missing. Reverse check MUST detect the corruption and fail.
    """
    buyer = setup_remediation_env["buyer"]
    product = setup_remediation_env["product"]

    wallet_svc = WalletService(db)
    wallet = wallet_svc.get_or_create_wallet(buyer.id)

    # Create a wallet order and completed payment directly WITHOUT creating a STORE_PURCHASE transaction
    order = Order(
        user_id=buyer.id,
        product_id=product.id,
        quantity=1,
        internal_order_id="WALLET_ORD_NO_TX",
        customer_price=Decimal("100.00"),
        customer_amount=Decimal("100.00"),
        supplier_cost=Decimal("40.00"),
        currency="EGP",
        status="FULFILLED",
    )
    db.add(order)
    db.flush()

    payment = Payment(
        order_id=order.id,
        idempotency_key=order.internal_order_id,
        amount=Decimal("100.00"),
        currency="EGP",
        wallet_method="subzone_wallet",
        wallet_number_last4="WLLT",
        status="COMPLETED",
    )
    db.add(payment)
    db.commit()

    recon = ReconciliationService(db)
    report = recon.reconcile_cross_domain(wallet.id)

    assert report.is_valid is False, "Reconciliation must fail when STORE_PURCHASE is missing for wallet order!"
    failed = [c for c in report.checks if not c.passed]
    assert any("Wallet Purchase Transaction Existence" in c.check_name for c in failed)


def test_reconciliation_duplicate_store_purchase_detected(
    db: Session,
    setup_remediation_env: dict,
    settings: Settings,
):
    """FIND-02: Two STORE_PURCHASE transactions exist for the same order.

    Reconciliation MUST flag a duplicate purchase error.
    """
    buyer = setup_remediation_env["buyer"]
    product = setup_remediation_env["product"]

    wallet_svc = WalletService(db)
    order_svc = OrderService(db, settings)

    wallet = wallet_svc.get_or_create_wallet(buyer.id)
    wallet_svc.credit(wallet.id, Decimal("200.00"), "ADMIN_CREDIT", "admin", "b_init_dup")

    session = order_svc.start_checkout(buyer.telegram_user_id, product.id, 1)
    order_svc.set_checkout_payment_details(session.id, "subzone_wallet")
    order, payment = order_svc.checkout_with_wallet(session.id)
    db.commit()

    # Simulate database corruption where duplicate STORE_PURCHASE was inserted
    # (e.g. via direct dump import or constraint bypass)
    real_scalars = db.scalars

    def patched_scalars(stmt, *args, **kwargs):
        res = real_scalars(stmt, *args, **kwargs)
        if hasattr(stmt, "column_descriptions"):
            types = [d.get("type") for d in stmt.column_descriptions]
            if WalletTransaction in types:
                rows = list(res.all())
                if any(getattr(t, "type", None) == "STORE_PURCHASE" for t in rows):
                    dup = WalletTransaction(
                        id=99999,
                        wallet_id=wallet.id,
                        customer_id=wallet.customer_id,
                        currency=wallet.currency,
                        wallet_sequence=99,
                        available_delta=Decimal("-100.00"),
                        locked_delta=Decimal("0.00"),
                        balance_after=Decimal("0.00"),
                        locked_balance_after=Decimal("0.00"),
                        type="STORE_PURCHASE",
                        reference_type="order",
                        reference_id=str(order.id),
                        idempotency_key="dup_purchase_manual",
                        description="Duplicate purchase injected",
                    )
                    class MockResult:
                        def all(self):
                            return rows + [dup]
                    return MockResult()
        return res

    with patch.object(db, "scalars", side_effect=patched_scalars):
        recon = ReconciliationService(db)
        report = recon.reconcile_cross_domain(wallet.id)

    assert report.is_valid is False, "Duplicate STORE_PURCHASE must fail reconciliation!"
    failed = [c for c in report.checks if not c.passed]
    assert any("Store Purchase Duplicate Check" in c.check_name for c in failed)


def test_reconciliation_orphan_store_purchase_detected(
    db: Session,
    setup_remediation_env: dict,
):
    """FIND-02: STORE_PURCHASE exists referencing an order that does not exist."""
    buyer = setup_remediation_env["buyer"]
    wallet_svc = WalletService(db)
    wallet = wallet_svc.get_or_create_wallet(buyer.id)

    wallet_svc.credit(wallet.id, Decimal("100.00"), "ADMIN_CREDIT", "admin", "init_orphan")
    wallet_svc.debit(
        wallet_id=wallet.id,
        amount=Decimal("50.00"),
        type="STORE_PURCHASE",
        reference_type="order",
        reference_id="88888888",
    )
    db.commit()

    recon = ReconciliationService(db)
    report = recon.reconcile_cross_domain(wallet.id)

    assert report.is_valid is False
    failed = [c for c in report.checks if not c.passed]
    assert any("Store Purchase Entity Check" in c.check_name for c in failed)


def test_reconciliation_purchase_customer_mismatch(
    db: Session,
    setup_remediation_env: dict,
    settings: Settings,
):
    """FIND-02: STORE_PURCHASE customer does not match order author."""
    buyer = setup_remediation_env["buyer"]
    referrer = setup_remediation_env["referrer"]
    product = setup_remediation_env["product"]

    wallet_svc = WalletService(db)
    order_svc = OrderService(db, settings)

    wallet = wallet_svc.get_or_create_wallet(buyer.id)
    wallet_svc.credit(wallet.id, Decimal("100.00"), "ADMIN_CREDIT", "admin", "init_mismatch")

    session = order_svc.start_checkout(buyer.telegram_user_id, product.id, 1)
    order_svc.set_checkout_payment_details(session.id, "subzone_wallet")
    order, payment = order_svc.checkout_with_wallet(session.id)
    db.commit()

    # Tamper: switch order author to referrer
    order.user_id = referrer.id
    db.commit()

    recon = ReconciliationService(db)
    report = recon.reconcile_cross_domain(wallet.id)

    assert report.is_valid is False
    failed = [c for c in report.checks if not c.passed]
    assert any("Customer Parity" in c.check_name for c in failed)


def test_reconciliation_purchase_amount_mismatch(
    db: Session,
    setup_remediation_env: dict,
    settings: Settings,
):
    """FIND-02: STORE_PURCHASE amount does not match order customer_amount."""
    buyer = setup_remediation_env["buyer"]
    product = setup_remediation_env["product"]

    wallet_svc = WalletService(db)
    order_svc = OrderService(db, settings)

    wallet = wallet_svc.get_or_create_wallet(buyer.id)
    wallet_svc.credit(wallet.id, Decimal("100.00"), "ADMIN_CREDIT", "admin", "init_amt_mismatch")

    session = order_svc.start_checkout(buyer.telegram_user_id, product.id, 1)
    order_svc.set_checkout_payment_details(session.id, "subzone_wallet")
    order, payment = order_svc.checkout_with_wallet(session.id)
    db.commit()

    # Tamper: modify order customer_amount
    order.customer_amount = Decimal("150.00")
    db.commit()

    recon = ReconciliationService(db)
    report = recon.reconcile_cross_domain(wallet.id)

    assert report.is_valid is False
    failed = [c for c in report.checks if not c.passed]
    assert any("Amount Parity" in c.check_name for c in failed)


def test_reconciliation_wallet_funded_order_valid_pass(
    db: Session,
    setup_remediation_env: dict,
    settings: Settings,
):
    """FIND-02: Full valid lifecycle with wallet-funded order passes bidirectional reconciliation."""
    buyer = setup_remediation_env["buyer"]
    product = setup_remediation_env["product"]

    wallet_svc = WalletService(db)
    order_svc = OrderService(db, settings)

    wallet = wallet_svc.get_or_create_wallet(buyer.id)
    wallet_svc.credit(wallet.id, Decimal("100.00"), "ADMIN_CREDIT", "admin", "init_clean")

    session = order_svc.start_checkout(buyer.telegram_user_id, product.id, 1)
    order_svc.set_checkout_payment_details(session.id, "subzone_wallet")
    order, payment = order_svc.checkout_with_wallet(session.id)
    db.commit()

    recon = ReconciliationService(db)
    report = recon.reconcile_cross_domain(wallet.id)

    assert report.is_valid is True, f"Expected clean pass but got errors: {report.errors}"
    assert len(report.errors) == 0
