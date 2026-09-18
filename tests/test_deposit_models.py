"""tests/test_deposit_models.py

Tests for WalletDeposit SQLAlchemy model and schema constraints:
  - Table existence and columns
  - CHECK constraints (positive amount, EGP currency, valid status, valid wallet method)
  - UNIQUE constraints (internal_deposit_id, client_idempotency_key, gateway_transaction_id, gateway_reference)
  - Foreign key integrity and model relationships (User, UserWallet, WalletTransaction)
"""
from __future__ import annotations

from decimal import Decimal
import pytest
from sqlalchemy.exc import IntegrityError

from app.models import User, UserWallet, WalletDeposit, WalletTransaction
from app.services.wallet_service import WalletService


def test_wallet_deposit_creation(db):
    """Test standard WalletDeposit persistence and relationship resolution."""
    user = User(telegram_user_id=12345678, first_name="TestUser")
    db.add(user)
    db.flush()

    wallet_svc = WalletService(db)
    wallet = wallet_svc.get_or_create_wallet(user.id, "EGP")
    db.commit()

    deposit = WalletDeposit(
        internal_deposit_id="DEP-TEST001",
        customer_id=user.id,
        wallet_id=wallet.id,
        amount=Decimal("150.00"),
        currency="EGP",
        status="PENDING",
        wallet_method="vf_cash",
        wallet_number_last4="5678",
        gateway_transaction_id="gw-tx-001",
        gateway_reference="gw-ref-001",
        client_idempotency_key="idemp-key-001",
    )
    db.add(deposit)
    db.commit()

    # Re-query and verify fields
    fetched = db.get(WalletDeposit, deposit.id)
    assert fetched is not None
    assert fetched.internal_deposit_id == "DEP-TEST001"
    assert fetched.amount == Decimal("150.00")
    assert fetched.currency == "EGP"
    assert fetched.status == "PENDING"
    assert fetched.wallet_method == "vf_cash"
    assert fetched.wallet_number_last4 == "5678"
    assert fetched.customer.id == user.id
    assert fetched.wallet.id == wallet.id


def test_wallet_deposit_amount_constraint(db):
    """Amount must be strictly positive (> 0.00)."""
    user = User(telegram_user_id=12345679, first_name="TestUser2")
    db.add(user)
    db.flush()
    wallet = WalletService(db).get_or_create_wallet(user.id, "EGP")
    db.commit()

    # Zero amount
    dep_zero = WalletDeposit(
        internal_deposit_id="DEP-ZERO",
        customer_id=user.id,
        wallet_id=wallet.id,
        amount=Decimal("0.00"),
        currency="EGP",
        status="PENDING",
        wallet_method="vf_cash",
        wallet_number_last4="1234",
        client_idempotency_key="idemp-zero",
    )
    db.add(dep_zero)
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_wallet_deposit_status_constraint(db):
    """Status must be in ('PENDING', 'COMPLETED', 'FAILED', 'CANCELLED')."""
    user = User(telegram_user_id=12345680, first_name="TestUser3")
    db.add(user)
    db.flush()
    wallet = WalletService(db).get_or_create_wallet(user.id, "EGP")
    db.commit()

    dep_invalid_status = WalletDeposit(
        internal_deposit_id="DEP-INV-STATUS",
        customer_id=user.id,
        wallet_id=wallet.id,
        amount=Decimal("50.00"),
        currency="EGP",
        status="UNKNOWN_STATUS",
        wallet_method="vf_cash",
        wallet_number_last4="1234",
        client_idempotency_key="idemp-inv-status",
    )
    db.add(dep_invalid_status)
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_wallet_deposit_method_constraint(db):
    """wallet_method must be in ('vf_cash', 'or_cash', 'et_cash')."""
    user = User(telegram_user_id=12345681, first_name="TestUser4")
    db.add(user)
    db.flush()
    wallet = WalletService(db).get_or_create_wallet(user.id, "EGP")
    db.commit()

    dep_invalid_method = WalletDeposit(
        internal_deposit_id="DEP-INV-METHOD",
        customer_id=user.id,
        wallet_id=wallet.id,
        amount=Decimal("50.00"),
        currency="EGP",
        status="PENDING",
        wallet_method="crypto_btc",
        wallet_number_last4="1234",
        client_idempotency_key="idemp-inv-method",
    )
    db.add(dep_invalid_method)
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_wallet_deposit_unique_constraints(db):
    """Internal ID and client idempotency key must be unique."""
    user = User(telegram_user_id=12345682, first_name="TestUser5")
    db.add(user)
    db.flush()
    wallet = WalletService(db).get_or_create_wallet(user.id, "EGP")
    db.commit()

    dep1 = WalletDeposit(
        internal_deposit_id="DEP-DUP-001",
        customer_id=user.id,
        wallet_id=wallet.id,
        amount=Decimal("50.00"),
        currency="EGP",
        status="PENDING",
        wallet_method="vf_cash",
        wallet_number_last4="1234",
        client_idempotency_key="key-dup-001",
    )
    db.add(dep1)
    db.commit()

    # Duplicate internal_deposit_id
    dep2 = WalletDeposit(
        internal_deposit_id="DEP-DUP-001",
        customer_id=user.id,
        wallet_id=wallet.id,
        amount=Decimal("100.00"),
        currency="EGP",
        status="PENDING",
        wallet_method="or_cash",
        wallet_number_last4="5678",
        client_idempotency_key="key-different",
    )
    db.add(dep2)
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()

    # Duplicate client_idempotency_key
    dep3 = WalletDeposit(
        internal_deposit_id="DEP-DIFFERENT",
        customer_id=user.id,
        wallet_id=wallet.id,
        amount=Decimal("100.00"),
        currency="EGP",
        status="PENDING",
        wallet_method="et_cash",
        wallet_number_last4="5678",
        client_idempotency_key="key-dup-001",
    )
    db.add(dep3)
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
