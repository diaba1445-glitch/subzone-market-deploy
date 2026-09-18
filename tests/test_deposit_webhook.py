from __future__ import annotations

from decimal import Decimal
import pytest
from sqlalchemy import select

from app.models import PaymentEvent, User, UserWallet, WalletDeposit, WalletTransaction
from app.providers.base import PaymentCreateResult, PaymentStatusResult
from app.services.deposit_service import DepositService
from app.services.payments import PaymentService, PaymentWebhookError
from app.services.wallet_service import WalletService


class FakePaymentProvider:
    def __init__(self, status="completed", amount=Decimal("100.00")):
        self.status = status
        self.amount = amount
        self.status_calls = 0

    def create_payment(self, **kwargs):
        return PaymentCreateResult(
            transaction_id="dep-tx-123",
            reference="SH-DEP-123",
            status="pending",
            amount=kwargs["amount"],
            message="approve",
            raw={"id": 123},
        )

    def get_payment_status(self, *, transaction_id):
        self.status_calls += 1
        return PaymentStatusResult(
            transaction_id=transaction_id,
            reference="SH-DEP-123",
            status=self.status,
            amount=self.amount,
            raw={"status": True, "provider_status": self.status},
        )


@pytest.fixture()
def customer(db):
    user = User(
        telegram_user_id=888123,
        username="webhook_tester",
        first_name="Webhook",
        last_name="Tester",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    WalletService(db).get_or_create_wallet(user.id)
    return user


def seed_deposit(db, settings, customer, amount=Decimal("100.00")):
    provider = FakePaymentProvider(amount=amount)
    svc = DepositService(db, settings)
    deposit, _ = svc.create_deposit_request(
        customer_id=customer.id,
        amount=amount,
        wallet_method="vf_cash",
        wallet_number="01012345678",
        client_idempotency_key=f"idemp-{amount}",
        provider=provider,
    )
    return deposit, provider


def test_completed_webhook_credits_wallet(db, settings, customer):
    deposit, provider = seed_deposit(db, settings, customer, Decimal("100.00"))
    payment_service = PaymentService(db, provider, settings)

    payload = {
        "event": "transaction.updated",
        "transaction": {
            "id": "dep-tx-123",
            "reference": "SH-DEP-123",
            "status": "completed",
            "amount": "100.00",
        },
    }

    result = payment_service.process_webhook(payload, b"raw", {})
    assert result["ok"] is True
    assert result["duplicate"] is False
    assert result["deposit_id"] == deposit.internal_deposit_id

    db.refresh(deposit)
    assert deposit.status == "COMPLETED"
    assert deposit.completed_at is not None
    assert deposit.wallet_tx_id is not None

    wallet = db.scalars(select(UserWallet).where(UserWallet.customer_id == customer.id)).first()
    assert wallet.balance == Decimal("100.00")
    assert wallet.total_earned == Decimal("0.00")  # Deposit is funding, not earnings
    assert wallet.total_spent == Decimal("0.00")

    # Verify transaction record
    tx = db.get(WalletTransaction, deposit.wallet_tx_id)
    assert tx.type == "WALLET_DEPOSIT"
    assert tx.reference_type == "WALLET_DEPOSIT"
    assert tx.reference_id == deposit.internal_deposit_id
    assert tx.available_delta == Decimal("100.00")


def test_duplicate_webhook_does_not_double_credit(db, settings, customer):
    deposit, provider = seed_deposit(db, settings, customer, Decimal("100.00"))
    payment_service = PaymentService(db, provider, settings)

    payload = {
        "event": "transaction.updated",
        "transaction": {
            "id": "dep-tx-123",
            "reference": "SH-DEP-123",
            "status": "completed",
            "amount": "100.00",
        },
    }

    res1 = payment_service.process_webhook(payload, b"raw", {})
    assert res1["ok"] is True

    # Duplicate call
    res2 = payment_service.process_webhook(payload, b"raw", {})
    assert res2["ok"] is True
    assert res2["duplicate"] is True

    wallet = db.scalars(select(UserWallet).where(UserWallet.customer_id == customer.id)).first()
    assert wallet.balance == Decimal("100.00")

    # Only 1 wallet transaction
    tx_count = len(db.scalars(select(WalletTransaction).where(WalletTransaction.wallet_id == wallet.id)).all())
    assert tx_count == 1


def test_mismatched_amount_rejected(db, settings, customer):
    deposit, provider = seed_deposit(db, settings, customer, Decimal("100.00"))
    # Gateway returns 50.00 instead of 100.00
    mismatched_provider = FakePaymentProvider(amount=Decimal("50.00"))
    payment_service = PaymentService(db, mismatched_provider, settings)

    payload = {
        "event": "transaction.updated",
        "transaction": {
            "id": "dep-tx-123",
            "reference": "SH-DEP-123",
            "status": "completed",
            "amount": "50.00",
        },
    }

    with pytest.raises(PaymentWebhookError):
        payment_service.process_webhook(payload, b"raw", {})

    db.refresh(deposit)
    assert deposit.status == "PENDING"
    wallet = db.scalars(select(UserWallet).where(UserWallet.customer_id == customer.id)).first()
    assert wallet.balance == Decimal("0.00")


def test_failed_webhook_marks_deposit_failed(db, settings, customer):
    deposit, _ = seed_deposit(db, settings, customer, Decimal("100.00"))
    failed_provider = FakePaymentProvider(status="failed", amount=Decimal("100.00"))
    payment_service = PaymentService(db, failed_provider, settings)

    payload = {
        "event": "transaction.updated",
        "transaction": {
            "id": "dep-tx-123",
            "reference": "SH-DEP-123",
            "status": "failed",
            "amount": "100.00",
        },
    }

    res = payment_service.process_webhook(payload, b"raw", {})
    assert res["ok"] is True
    db.refresh(deposit)
    assert deposit.status == "FAILED"
    assert deposit.failure_reason == "Payment rejected by gateway"

    wallet = db.scalars(select(UserWallet).where(UserWallet.customer_id == customer.id)).first()
    assert wallet.balance == Decimal("0.00")


def test_rejected_webhook_marks_deposit_failed(db, settings, customer):
    deposit, _ = seed_deposit(db, settings, customer, Decimal("100.00"))
    rejected_provider = FakePaymentProvider(status="rejected", amount=Decimal("100.00"))
    payment_service = PaymentService(db, rejected_provider, settings)

    payload = {
        "event": "transaction.updated",
        "transaction": {
            "id": "dep-tx-123",
            "reference": "SH-DEP-123",
            "status": "rejected",
            "amount": "100.00",
        },
    }

    res = payment_service.process_webhook(payload, b"raw", {})
    assert res["ok"] is True
    db.refresh(deposit)
    assert deposit.status == "FAILED"

    wallet = db.scalars(select(UserWallet).where(UserWallet.customer_id == customer.id)).first()
    assert wallet.balance == Decimal("0.00")


def test_stale_webhook_does_not_corrupt_completed_deposit(db, settings, customer):
    deposit, provider = seed_deposit(db, settings, customer, Decimal("100.00"))
    payment_service = PaymentService(db, provider, settings)

    # First complete it
    payload_ok = {
        "event": "transaction.updated",
        "transaction": {
            "id": "dep-tx-123",
            "reference": "SH-DEP-123",
            "status": "completed",
            "amount": "100.00",
        },
    }
    payment_service.process_webhook(payload_ok, b"raw", {})
    db.refresh(deposit)
    assert deposit.status == "COMPLETED"

    # Now a stale "failed" webhook arrives for the same transaction
    payload_stale = {
        "event": "transaction.updated",
        "transaction": {
            "id": "dep-tx-123",
            "reference": "SH-DEP-123",
            "status": "failed",
            "amount": "100.00",
        },
    }
    res = payment_service.process_webhook(payload_stale, b"raw", {})
    assert res["ok"] is True

    db.refresh(deposit)
    assert deposit.status == "COMPLETED"  # Must remain COMPLETED!
    wallet = db.scalars(select(UserWallet).where(UserWallet.customer_id == customer.id)).first()
    assert wallet.balance == Decimal("100.00")


def test_unknown_gateway_tx_ignored(db, settings, customer):
    provider = FakePaymentProvider()
    payment_service = PaymentService(db, provider, settings)

    payload = {
        "event": "transaction.updated",
        "transaction": {
            "id": "unknown-tx-9999",
            "reference": "unknown-ref-9999",
            "status": "completed",
            "amount": "100.00",
        },
    }

    res = payment_service.process_webhook(payload, b"raw", {})
    assert res["ok"] is True
    assert res.get("ignored") is True

    # No wallet credited
    wallet = db.scalars(select(UserWallet).where(UserWallet.customer_id == customer.id)).first()
    assert wallet.balance == Decimal("0.00")
