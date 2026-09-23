from __future__ import annotations

from decimal import Decimal
import pytest
from sqlalchemy import select

from app.models import User, UserWallet, WalletDeposit, WalletTransaction
from app.providers.base import PaymentCreateResult, PaymentStatusResult
from app.services.deposit_service import (
    DepositIdempotencyConflictError,
    DepositNotFoundError,
    DepositService,
    DepositStateError,
    InvalidDepositAmountError,
    InvalidDepositMethodError,
    InvalidDepositPhoneError,
)
from app.services.wallet_service import WalletService


class FakePaymentProvider:
    def __init__(self, status="pending", fail_create=False):
        self.status = status
        self.fail_create = fail_create
        self.create_calls = 0
        self.status_calls = 0

    def create_payment(self, **kwargs):
        self.create_calls += 1
        if self.fail_create:
            raise RuntimeError("Gateway connection failed")
        ref_id = 100 if self.create_calls == 1 else (100 + self.create_calls)
        return PaymentCreateResult(
            transaction_id=f"gw-tx-{ref_id}",
            reference=f"SH-REF-{ref_id}",
            status="pending",
            amount=kwargs["amount"],
            message="approve",
            raw={"data": {"id": ref_id}},
        )

    def get_payment_status(self, *, reference):
        self.status_calls += 1
        return PaymentStatusResult(
            transaction_id="gw-tx-100",
            reference=reference,
            status=self.status,
            amount=Decimal("50.00"),
            raw={"status": True, "provider_status": self.status},
        )


@pytest.fixture()
def customer(db):
    user = User(
        telegram_user_id=777123,
        username="deposit_tester",
        first_name="Deposit",
        last_name="Tester",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    # create wallet
    wallet_svc = WalletService(db)
    wallet_svc.get_or_create_wallet(user.id)
    return user


def test_create_deposit_request_success(db, settings, customer):
    svc = DepositService(db, settings)
    provider = FakePaymentProvider()

    deposit, instruction = svc.create_deposit_request(
        customer_id=customer.id,
        amount=Decimal("50.00"),
        wallet_method="vf_cash",
        wallet_number="01012345678",
        client_idempotency_key="idemp-key-1",
        provider=provider,
    )

    assert deposit.id is not None
    assert deposit.customer_id == customer.id
    assert deposit.amount == Decimal("50.00")
    assert deposit.currency == "EGP"
    assert deposit.status == "PENDING"
    assert deposit.wallet_method == "vf_cash"
    assert deposit.wallet_number_last4 == "5678"
    assert deposit.gateway_transaction_id == "gw-tx-100"
    assert deposit.gateway_reference == "SH-REF-100"
    assert deposit.client_idempotency_key == "idemp-key-1"
    assert provider.create_calls == 1
    assert instruction == "approve"


def test_create_deposit_validation_limits(db, settings, customer):
    svc = DepositService(db, settings)
    provider = FakePaymentProvider()

    # Amount < 5 EGP
    with pytest.raises(InvalidDepositAmountError, match="must be at least 5.00 EGP"):
        svc.create_deposit_request(
            customer_id=customer.id,
            amount=Decimal("4.99"),
            wallet_method="vf_cash",
            wallet_number="01012345678",
            client_idempotency_key="k1",
            provider=provider,
        )

    # Amount > 10,000 EGP
    with pytest.raises(InvalidDepositAmountError, match="cannot exceed 10000.00 EGP"):
        svc.create_deposit_request(
            customer_id=customer.id,
            amount=Decimal("10000.01"),
            wallet_method="vf_cash",
            wallet_number="01012345678",
            client_idempotency_key="k2",
            provider=provider,
        )

    # Invalid mobile numbers
    for bad_phone in ["12345", "01312345678", "010123456789", "0101234567a"]:
        with pytest.raises(InvalidDepositPhoneError):
            svc.create_deposit_request(
                customer_id=customer.id,
                amount=Decimal("50.00"),
                wallet_method="vf_cash",
                wallet_number=bad_phone,
                client_idempotency_key=f"k-phone-{bad_phone}",
                provider=provider,
            )

    # Invalid wallet method
    for bad_method in ["instapay", "credit_card", "fawry"]:
        with pytest.raises(InvalidDepositMethodError):
            svc.create_deposit_request(
                customer_id=customer.id,
                amount=Decimal("50.00"),
                wallet_method=bad_method,
                wallet_number="01012345678",
                client_idempotency_key=f"k-method-{bad_method}",
                provider=provider,
            )


def test_create_deposit_idempotency(db, settings, customer):
    svc = DepositService(db, settings)
    provider = FakePaymentProvider()

    dep1, _ = svc.create_deposit_request(
        customer_id=customer.id,
        amount=Decimal("50.00"),
        wallet_method="vf_cash",
        wallet_number="01012345678",
        client_idempotency_key="same-key",
        provider=provider,
    )
    assert provider.create_calls == 1

    # Replay with same parameters returns exact same deposit without calling provider again
    dep2, _ = svc.create_deposit_request(
        customer_id=customer.id,
        amount=Decimal("50.00"),
        wallet_method="vf_cash",
        wallet_number="01012345678",
        client_idempotency_key="same-key",
        provider=provider,
    )
    assert dep2.id == dep1.id
    assert provider.create_calls == 1  # Not called again

    # Conflict: same idempotency key, different amount
    with pytest.raises(DepositIdempotencyConflictError):
        svc.create_deposit_request(
            customer_id=customer.id,
            amount=Decimal("100.00"),
            wallet_method="vf_cash",
            wallet_number="01012345678",
            client_idempotency_key="same-key",
            provider=provider,
        )


def test_get_and_list_deposits_isolation(db, settings, customer):
    svc = DepositService(db, settings)
    provider = FakePaymentProvider()

    # Another customer
    other_user = User(telegram_user_id=777999, username="other_user")
    db.add(other_user)
    db.commit()
    db.refresh(other_user)
    WalletService(db).get_or_create_wallet(other_user.id)

    dep1, _ = svc.create_deposit_request(
        customer_id=customer.id,
        amount=Decimal("50.00"),
        wallet_method="vf_cash",
        wallet_number="01012345678",
        client_idempotency_key="cust1-key1",
        provider=provider,
    )

    # Customer can get their deposit
    fetched = svc.get_deposit(dep1.id, customer.id)
    assert fetched.id == dep1.id

    # Other customer cannot access dep1
    with pytest.raises(DepositNotFoundError):
        svc.get_deposit(dep1.id, other_user.id)

    # List deposits returns only customer's deposits
    items, total = svc.list_deposits(customer.id)
    assert total == 1
    assert items[0].id == dep1.id

    other_items, other_total = svc.list_deposits(other_user.id)
    assert other_total == 0


def test_cancel_deposit(db, settings, customer):
    svc = DepositService(db, settings)
    provider = FakePaymentProvider()

    dep, _ = svc.create_deposit_request(
        customer_id=customer.id,
        amount=Decimal("50.00"),
        wallet_method="vf_cash",
        wallet_number="01012345678",
        client_idempotency_key="cancel-test-key",
        provider=provider,
    )
    assert dep.status == "PENDING"

    cancelled = svc.cancel_deposit(dep.id, customer.id)
    assert cancelled.status == "CANCELLED"

    # Cancelling again is idempotent (returns CANCELLED)
    re_cancelled = svc.cancel_deposit(dep.id, customer.id)
    assert re_cancelled.status == "CANCELLED"


def test_refresh_deposit_status_and_complete(db, settings, customer):
    svc = DepositService(db, settings)
    provider = FakePaymentProvider(status="completed")

    dep, _ = svc.create_deposit_request(
        customer_id=customer.id,
        amount=Decimal("50.00"),
        wallet_method="vf_cash",
        wallet_number="01012345678",
        client_idempotency_key="refresh-complete-key",
        provider=provider,
    )

    # Refresh will check gateway and see "completed", crediting the wallet
    refreshed, msg = svc.refresh_deposit_status(dep.id, customer.id, provider)
    assert refreshed.status == "COMPLETED"
    assert refreshed.completed_at is not None
    assert refreshed.wallet_tx_id is not None

    # Verify wallet balance
    wallet = db.scalars(select(UserWallet).where(UserWallet.customer_id == customer.id)).first()
    assert wallet.balance == Decimal("50.00")
    assert wallet.total_earned == Decimal("0.00")  # Invariant: deposit is funding, not earnings
    assert wallet.total_spent == Decimal("0.00")

    # Re-refreshing completed deposit does not double credit
    re_refreshed, re_msg = svc.refresh_deposit_status(dep.id, customer.id, provider)
    assert re_refreshed.status == "COMPLETED"
    db.refresh(wallet)
    assert wallet.balance == Decimal("50.00")


def test_deposit_reconciliation_invariants(db, settings, customer):
    from app.services.reconciliation import ReconciliationService

    svc = DepositService(db, settings)
    provider = FakePaymentProvider(status="completed")

    dep, _ = svc.create_deposit_request(
        customer_id=customer.id,
        amount=Decimal("150.00"),
        wallet_method="vf_cash",
        wallet_number="01012345678",
        client_idempotency_key="reconcile-dep-key",
        provider=provider,
    )
    svc.complete_deposit(dep, claimed_amount=Decimal("150.00"))
    db.commit()

    wallet = db.scalars(select(UserWallet).where(UserWallet.customer_id == customer.id)).first()
    reconciliation_svc = ReconciliationService(db)
    report = reconciliation_svc.reconcile_wallet(wallet.id)

    assert report.is_valid is True
    assert len(report.errors) == 0
    assert len(report.checks) == 8
    assert all(c.passed for c in report.checks)


def test_comprehensive_multi_domain_wallet_reconciliation(db, settings, customer):
    """Verify wallet with deposits, purchases, refunds, admin credits, withdrawals, and game rewards."""
    from app.services.reconciliation import ReconciliationService

    wallet_svc = WalletService(db)
    wallet = wallet_svc.get_or_create_wallet(customer.id, "EGP")
    db.commit()

    dep_svc = DepositService(db, settings)
    provider = FakePaymentProvider(status="completed")

    # 1. Deposit 500 EGP
    dep, _ = dep_svc.create_deposit_request(
        customer_id=customer.id,
        amount=Decimal("500.00"),
        wallet_method="vf_cash",
        wallet_number="01012345678",
        client_idempotency_key="full-lifecycle-dep",
        provider=provider,
    )
    dep_svc.complete_deposit(dep, claimed_amount=Decimal("500.00"))

    # 2. Luck Event Win (game reward) 100 EGP
    wallet_svc.credit(wallet.id, Decimal("100.00"), "LUCK_EVENT_WIN", "LUCK", "evt-1")

    # 3. Admin Credit 50 EGP
    wallet_svc.credit(wallet.id, Decimal("50.00"), "ADMIN_CREDIT", "ADMIN", "adm-1")

    # 4. Store Purchase 200 EGP
    wallet_svc.debit(wallet.id, Decimal("200.00"), "STORE_PURCHASE", "ORDER", "ord-1")

    # 5. Order Refund 50 EGP
    wallet_svc.credit(wallet.id, Decimal("50.00"), "ORDER_REFUND", "ORDER", "ord-1")

    # 6. Withdrawal Lock 100 EGP
    wallet_svc.lock_funds(wallet.id, Decimal("100.00"), "WITHDRAWAL_LOCK", "WITHDRAWAL", "w-1")

    # 7. Withdrawal Paid (Settle) 100 EGP
    wallet_svc.settle_locked(wallet.id, Decimal("100.00"), "WITHDRAWAL_PAID", "WITHDRAWAL", "w-1")
    db.commit()

    # Reconcile
    reconciliation_svc = ReconciliationService(db)
    report = reconciliation_svc.reconcile_wallet(wallet.id)

    assert report.is_valid is True
    assert len(report.errors) == 0
    assert len(report.checks) == 8
    assert all(c.passed for c in report.checks)

    # Invariant 4 check: WALLET_DEPOSIT must NOT enter lifetime earnings aggregation!
    db.refresh(wallet)
    assert wallet.total_earned == Decimal("150.00")  # Only LUCK_EVENT_WIN (100) + ADMIN_CREDIT (50)
    assert wallet.total_spent == Decimal("200.00")   # STORE_PURCHASE (200.00 gross)
    assert wallet.total_withdrawn == Decimal("100.00")
    assert wallet.balance == Decimal("400.00")       # 500 + 100 + 50 - 200 + 50 - 100 = 400


def test_create_deposit_request_auto_creates_wallet(db, settings):
    """Verify that a brand new user with no wallet row can create a deposit request."""
    new_user = User(
        telegram_user_id=999888111,
        username="no_wallet_user",
        first_name="No",
        last_name="Wallet",
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)

    # Confirm user has no wallet initially
    initial_wallet = db.scalar(select(UserWallet).where(UserWallet.customer_id == new_user.id))
    assert initial_wallet is None

    svc = DepositService(db, settings)
    provider = FakePaymentProvider()

    deposit, instruction = svc.create_deposit_request(
        customer_id=new_user.id,
        amount=Decimal("100.00"),
        wallet_method="vf_cash",
        wallet_number="01003019281",
        client_idempotency_key="auto-create-test-1",
        provider=provider,
    )

    assert deposit.id is not None
    assert deposit.status == "PENDING"
    assert deposit.amount == Decimal("100.00")
    assert deposit.wallet_id is not None

    # Confirm wallet was auto-created
    created_wallet = db.get(UserWallet, deposit.wallet_id)
    assert created_wallet is not None
    assert created_wallet.customer_id == new_user.id
    assert created_wallet.currency == "EGP"
    assert created_wallet.status == "ACTIVE"


def test_deposit_cooldown_enforcement(db, settings, customer):
    from datetime import datetime, timedelta, UTC
    from app.services.deposit_service import DepositCooldownError
    from app.providers.base import ProviderRateLimitError

    svc = DepositService(db, settings)
    provider = FakePaymentProvider()

    # 1. First deposit succeeds
    dep1, _ = svc.create_deposit_request(
        customer_id=customer.id,
        amount=Decimal("50.00"),
        wallet_method="vf_cash",
        wallet_number="01012345678",
        client_idempotency_key="cd-key-1",
        provider=provider,
    )
    assert dep1.id is not None

    # Check cooldown remaining
    rem = svc.get_deposit_cooldown_remaining_seconds(customer.id)
    assert 115 <= rem <= 120

    # 2. Replay with SAME idempotency key must NOT be blocked by cooldown
    dep1_replay, _ = svc.create_deposit_request(
        customer_id=customer.id,
        amount=Decimal("50.00"),
        wallet_method="vf_cash",
        wallet_number="01012345678",
        client_idempotency_key="cd-key-1",
        provider=provider,
    )
    assert dep1_replay.id == dep1.id

    # 3. New deposit with DIFFERENT key within cooldown must raise DepositCooldownError
    with pytest.raises(DepositCooldownError) as exc_info:
        svc.create_deposit_request(
            customer_id=customer.id,
            amount=Decimal("50.00"),
            wallet_method="vf_cash",
            wallet_number="01012345678",
            client_idempotency_key="cd-key-2",
            provider=provider,
        )
    assert 1 <= exc_info.value.retry_after_seconds <= 120

    # 4. Once cooldown has passed (> 120s ago), new deposit succeeds
    dep1.status = "COMPLETED"
    dep1.created_at = datetime.now(UTC) - timedelta(seconds=125)
    db.commit()

    assert svc.get_deposit_cooldown_remaining_seconds(customer.id) == 0

    dep2, _ = svc.create_deposit_request(
        customer_id=customer.id,
        amount=Decimal("50.00"),
        wallet_method="vf_cash",
        wallet_number="01012345678",
        client_idempotency_key="cd-key-2",
        provider=provider,
    )
    assert dep2.id is not None
    assert dep2.id != dep1.id

    # 5. Upstream ProviderRateLimitError translates to DepositCooldownError
    class RateLimitedProvider(FakePaymentProvider):
        def create_payment(self, **kwargs):
            raise ProviderRateLimitError("Gateway rate limit", retry_after_seconds=95)

    # Fast forward dep2
    dep2.status = "COMPLETED"
    dep2.created_at = datetime.now(UTC) - timedelta(seconds=130)
    db.commit()

    with pytest.raises(DepositCooldownError) as exc_info2:
        svc.create_deposit_request(
            customer_id=customer.id,
            amount=Decimal("50.00"),
            wallet_method="vf_cash",
            wallet_number="01012345678",
            client_idempotency_key="cd-key-3",
            provider=RateLimitedProvider(),
        )
    assert exc_info2.value.retry_after_seconds == 95


def test_create_multiple_deposits_without_transaction_id_stores_null(db, settings, customer):
    """Test C (service level): Multiple deposits where transaction_id == '' store SQL NULL in gateway_transaction_id and succeed without IntegrityError."""
    from datetime import datetime, UTC, timedelta

    svc = DepositService(db, settings)

    class EmptyTxProvider:
        def __init__(self):
            self.calls = 0

        def create_payment(self, **kwargs):
            self.calls += 1
            return PaymentCreateResult(
                transaction_id="",
                reference=f"SH-REF-EMPTY-{self.calls}",
                status="pending",
                amount=kwargs["amount"],
                message="approve",
                raw={"data": {"reference": f"SH-REF-EMPTY-{self.calls}"}},
            )

    provider = EmptyTxProvider()

    dep1, _ = svc.create_deposit_request(
        customer_id=customer.id,
        amount=Decimal("50.00"),
        wallet_method="vf_cash",
        wallet_number="01012345678",
        client_idempotency_key="svc-notx-1",
        provider=provider,
    )
    assert dep1.gateway_transaction_id is None

    # Fast forward deposit 1 to completed and older than cooldown
    dep1.status = "COMPLETED"
    dep1.created_at = datetime.now(UTC) - timedelta(seconds=130)
    db.commit()

    dep2, _ = svc.create_deposit_request(
        customer_id=customer.id,
        amount=Decimal("60.00"),
        wallet_method="vf_cash",
        wallet_number="01012345678",
        client_idempotency_key="svc-notx-2",
        provider=provider,
    )
    assert dep2.gateway_transaction_id is None

    # Verify both in DB have NULL
    db.refresh(dep1)
    db.refresh(dep2)
    assert dep1.gateway_transaction_id is None
    assert dep2.gateway_transaction_id is None





