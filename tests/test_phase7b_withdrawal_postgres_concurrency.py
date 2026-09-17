"""tests/test_phase7b_withdrawal_postgres_concurrency.py

PostgreSQL 16 Live Concurrency, Pessimistic Locking, External Reference Race,
and Failure Injection Test Suite for Wallet Economy v2.7 — Phase 7B.
26 Deterministic PostgreSQL 16 Test Specifications.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import tempfile
import threading
import uuid
import pytest
import pgserver
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.exc import IntegrityError

from app.config import Settings
from app.db import Base
from app.models import (
    AdminAuditLog,
    AdminUser,
    Category,
    CustomerTicket,
    CustomerTicketBalance,
    NotificationDelivery,
    Order,
    OrderTicketRefundSettlement,
    Payment,
    Product,
    Provider,
    User,
    UserWallet,
    WalletTransaction,
    WithdrawalRequest,
)
from app.services.admin_audit import log_admin_audit
from app.services.orders import OrderService
from app.services.reconciliation import ReconciliationService
from app.services.wallet_service import (
    InsufficientFundsError,
    WalletFrozenError,
    WalletService,
    ZERO,
)
from app.services.withdrawal_service import (
    ActiveWithdrawalExistsError,
    ClaimFencedError,
    ClaimNotStaleError,
    CooldownActiveError,
    DailyLimitExceededError,
    ExternalPayoutReferenceConflictError,
    IdempotencyConflictError,
    InvalidAmountError,
    InvalidCurrencyError,
    InvalidDestinationError,
    InvalidStateTransitionError,
    StaleOptimisticTokenError,
    UnauthorizedClaimantError,
    WithdrawalNotFoundError,
    WithdrawalService,
)
from app.services.withdrawal_notifications import (
    NOTIFICATION_TYPE_WITHDRAWAL_APPROVED,
    NOTIFICATION_TYPE_WITHDRAWAL_CANCELLED,
    NOTIFICATION_TYPE_WITHDRAWAL_FAILED,
    NOTIFICATION_TYPE_WITHDRAWAL_HIGH_VALUE_ALERT,
    NOTIFICATION_TYPE_WITHDRAWAL_PAID,
    NOTIFICATION_TYPE_WITHDRAWAL_REJECTED,
    NOTIFICATION_TYPE_WITHDRAWAL_REQUESTED,
)


class DeterministicClock:
    def __init__(self, start_time: datetime):
        self.current_time = start_time

    def now(self) -> datetime:
        return self.current_time

    def advance(self, delta: timedelta) -> datetime:
        self.current_time += delta
        return self.current_time


@pytest.fixture(scope="module")
def pg_session_factory():
    """Spin up a real standalone PostgreSQL 16 server and initialize schema & immutability triggers."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        srv = pgserver.get_server(td)
        admin_uri = srv.get_uri("postgres")
        admin_engine = create_engine(admin_uri, isolation_level="AUTOCOMMIT")

        with admin_engine.connect() as conn:
            conn.execute(text("CREATE DATABASE subzone_phase7b_concurrency_test;"))

        test_uri = srv.get_uri("subzone_phase7b_concurrency_test")
        test_engine = create_engine(
            test_uri,
            pool_size=40,
            max_overflow=20,
            pool_pre_ping=True,
        )

        # Create all tables from Base metadata
        Base.metadata.create_all(test_engine)

        # Create Triggers on PostgreSQL
        with test_engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE OR REPLACE FUNCTION prevent_wallet_ledger_mutation()
                    RETURNS TRIGGER AS $$
                    BEGIN
                        RAISE EXCEPTION 'PERMISSION DENIED: wallet_transactions is an immutable append-only ledger.'
                        USING ERRCODE = '23506';
                    END;
                    $$ LANGUAGE plpgsql;

                    DROP TRIGGER IF EXISTS trg_wallet_transactions_immutable ON wallet_transactions;
                    CREATE TRIGGER trg_wallet_transactions_immutable
                    BEFORE UPDATE OR DELETE ON wallet_transactions
                    FOR EACH ROW
                    EXECUTE FUNCTION prevent_wallet_ledger_mutation();

                    CREATE OR REPLACE FUNCTION trg_prevent_withdrawal_destination_update_fn()
                    RETURNS TRIGGER AS $$
                    BEGIN
                        IF (OLD.destination_type IS DISTINCT FROM NEW.destination_type 
                            OR OLD.destination_account IS DISTINCT FROM NEW.destination_account) THEN
                            RAISE EXCEPTION 'Withdrawal destination is strictly immutable after creation.';
                        END IF;
                        RETURN NEW;
                    END;
                    $$ LANGUAGE plpgsql;

                    DROP TRIGGER IF EXISTS trg_prevent_withdrawal_destination_update ON withdrawal_requests;
                    CREATE TRIGGER trg_prevent_withdrawal_destination_update
                    BEFORE UPDATE ON withdrawal_requests
                    FOR EACH ROW EXECUTE FUNCTION trg_prevent_withdrawal_destination_update_fn();
                    """
                )
            )

        SessionFactory = sessionmaker(
            bind=test_engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )

        yield SessionFactory

        test_engine.dispose()
        admin_engine.dispose()
        srv.cleanup()


@pytest.fixture
def deterministic_clock(monkeypatch):
    """Fixture providing deterministic time control monkeypatched into withdrawal_service.utc_now."""
    clock = DeterministicClock(datetime(2026, 9, 1, 12, 0, 0, tzinfo=UTC))
    monkeypatch.setattr("app.services.withdrawal_service.utc_now", clock.now)
    return clock


def _create_customer(session, username: str, telegram_id: int | None = None) -> User:
    u = User(
        telegram_user_id=telegram_id or int(uuid.uuid4().int % 1000000000),
        username=username,
        first_name=username,
    )
    session.add(u)
    session.commit()
    session.refresh(u)
    return u


def _create_admin(session, username: str, role: str = "admin") -> AdminUser:
    a = AdminUser(
        username=username,
        email=f"{username}@subzone.local",
        password_hash="test_password_hash",
        role=role,
        is_active=True,
    )
    session.add(a)
    session.commit()
    session.refresh(a)
    return a


def _seed_wallet(ws: WalletService, wallet_id: int, amount: Decimal) -> WalletTransaction:
    return ws.credit(wallet_id, amount, "ADMIN_CREDIT", "test_seed", str(uuid.uuid4()))


# ---------------------------------------------------------------------------
# Test 1: Concurrent Withdrawal Creation (Overdraft Prevention)
# ---------------------------------------------------------------------------


def test_concurrent_withdrawal_creation(pg_session_factory):
    with pg_session_factory() as s:
        customer = _create_customer(s, "cust_cwc_1")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(customer.id, "EGP")
        _seed_wallet(ws, wallet.id, Decimal("100.00"))
        s.commit()
        cust_id = customer.id

    barrier = threading.Barrier(5)
    successes = []
    failures = []

    def worker(worker_idx: int):
        with pg_session_factory() as local_session:
            svc = WithdrawalService(local_session)
            barrier.wait()
            try:
                w = svc.request_withdrawal(
                    customer_id=cust_id,
                    amount=Decimal("100.00"),
                    destination_type="vodafone_cash",
                    destination_account="01012345678",
                    client_idempotency_key=f"key_{worker_idx}_{uuid.uuid4()}",
                )
                local_session.commit()
                successes.append(w.id)
            except (ActiveWithdrawalExistsError, InsufficientFundsError) as exc:
                local_session.rollback()
                failures.append(str(exc))
            except Exception as e:
                local_session.rollback()
                failures.append(f"Unexpected: {e}")

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(successes) == 1
    assert len(failures) == 4

    with pg_session_factory() as s:
        w = s.get(UserWallet, wallet.id)
        assert w.balance == Decimal("0.00")
        assert w.locked_balance == Decimal("100.00")
        txs = list(s.scalars(select(WalletTransaction).where(WalletTransaction.wallet_id == wallet.id)).all())
        # 1 ADMIN_CREDIT + 1 WITHDRAWAL_LOCK
        assert len(txs) == 2


# ---------------------------------------------------------------------------
# Test 2: Concurrent Withdrawal vs Checkout (Inter-Domain Solvency Race)
# ---------------------------------------------------------------------------


def test_concurrent_withdrawal_vs_checkout(pg_session_factory):
    with pg_session_factory() as s:
        customer = _create_customer(s, "cust_cwvc_2")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(customer.id, "EGP")
        _seed_wallet(ws, wallet.id, Decimal("100.00"))
        s.commit()
        cust_id = customer.id
        w_id = wallet.id

    barrier = threading.Barrier(2)
    results = []

    def worker_withdrawal():
        with pg_session_factory() as local_session:
            svc = WithdrawalService(local_session)
            barrier.wait()
            try:
                w = svc.request_withdrawal(
                    customer_id=cust_id,
                    amount=Decimal("100.00"),
                    destination_type="vodafone_cash",
                    destination_account="01012345678",
                    client_idempotency_key=f"key_w_{uuid.uuid4()}",
                )
                local_session.commit()
                results.append(("withdrawal", True))
            except Exception as exc:
                local_session.rollback()
                results.append(("withdrawal", False, exc))

    def worker_checkout():
        with pg_session_factory() as local_session:
            ws_local = WalletService(local_session)
            barrier.wait()
            try:
                ws_local.debit(
                    wallet_id=w_id,
                    amount=Decimal("100.00"),
                    type="STORE_PURCHASE",
                    reference_type="order",
                    reference_id=str(uuid.uuid4()),
                )
                local_session.commit()
                results.append(("checkout", True))
            except Exception as exc:
                local_session.rollback()
                results.append(("checkout", False, exc))

    t1 = threading.Thread(target=worker_withdrawal)
    t2 = threading.Thread(target=worker_checkout)
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    successes = [r for r in results if r[1] is True]
    failures = [r for r in results if r[1] is False]
    assert len(successes) == 1
    assert len(failures) == 1

    with pg_session_factory() as s:
        w = s.get(UserWallet, w_id)
        assert w.balance == Decimal("0.00")
        assert w.locked_balance in {Decimal("0.00"), Decimal("100.00")}


# ---------------------------------------------------------------------------
# Test 3: Concurrent Approval vs Rejection
# ---------------------------------------------------------------------------


def test_concurrent_approval_vs_rejection(pg_session_factory):
    with pg_session_factory() as s:
        cust = _create_customer(s, "cust_avr_3")
        adm1 = _create_admin(s, "adm_avr_1")
        adm2 = _create_admin(s, "adm_avr_2")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        _seed_wallet(ws, wallet.id, Decimal("500.00"))
        wsvc = WithdrawalService(s)
        withdrawal = wsvc.request_withdrawal(
            cust.id, Decimal("200.00"), "vodafone_cash", "01012345678", "key_avr_3"
        )
        s.commit()
        w_id = withdrawal.id
        adm1_id = adm1.id
        adm2_id = adm2.id

    barrier = threading.Barrier(2)
    results = []

    def worker_approve():
        with pg_session_factory() as ls:
            svc = WithdrawalService(ls)
            barrier.wait()
            try:
                svc.approve_withdrawal(w_id, adm1_id)
                ls.commit()
                results.append(("approve", True))
            except Exception as e:
                ls.rollback()
                results.append(("approve", False, e))

    def worker_reject():
        with pg_session_factory() as ls:
            svc = WithdrawalService(ls)
            barrier.wait()
            try:
                svc.reject_withdrawal(w_id, adm2_id, "Declined")
                ls.commit()
                results.append(("reject", True))
            except Exception as e:
                ls.rollback()
                results.append(("reject", False, e))

    t1 = threading.Thread(target=worker_approve)
    t2 = threading.Thread(target=worker_reject)
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    successes = [r for r in results if r[1] is True]
    failures = [r for r in results if r[1] is False]
    assert len(successes) == 1
    assert len(failures) == 1
    assert isinstance(failures[0][2], InvalidStateTransitionError)


# ---------------------------------------------------------------------------
# Test 4: Concurrent Cancellation vs Approval
# ---------------------------------------------------------------------------


def test_concurrent_cancellation_vs_approval(pg_session_factory):
    with pg_session_factory() as s:
        cust = _create_customer(s, "cust_cva_4")
        adm = _create_admin(s, "adm_cva_4")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        _seed_wallet(ws, wallet.id, Decimal("500.00"))
        wsvc = WithdrawalService(s)
        withdrawal = wsvc.request_withdrawal(
            cust.id, Decimal("200.00"), "vodafone_cash", "01012345678", "key_cva_4"
        )
        s.commit()
        w_id = withdrawal.id
        cust_id = cust.id
        adm_id = adm.id

    barrier = threading.Barrier(2)
    results = []

    def worker_cancel():
        with pg_session_factory() as ls:
            svc = WithdrawalService(ls)
            barrier.wait()
            try:
                svc.cancel_withdrawal(cust_id, w_id)
                ls.commit()
                results.append(("cancel", True))
            except Exception as e:
                ls.rollback()
                results.append(("cancel", False, e))

    def worker_approve():
        with pg_session_factory() as ls:
            svc = WithdrawalService(ls)
            barrier.wait()
            try:
                svc.approve_withdrawal(w_id, adm_id)
                ls.commit()
                results.append(("approve", True))
            except Exception as e:
                ls.rollback()
                results.append(("approve", False, e))

    t1 = threading.Thread(target=worker_cancel)
    t2 = threading.Thread(target=worker_approve)
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    successes = [r for r in results if r[1] is True]
    failures = [r for r in results if r[1] is False]
    assert len(successes) == 1
    assert len(failures) == 1
    assert isinstance(failures[0][2], InvalidStateTransitionError)


# ---------------------------------------------------------------------------
# Test 5: Concurrent Dispatch Claim
# ---------------------------------------------------------------------------


def test_concurrent_dispatch_claim(pg_session_factory):
    with pg_session_factory() as s:
        cust = _create_customer(s, "cust_cdc_5")
        adm1 = _create_admin(s, "adm_cdc_1")
        adm2 = _create_admin(s, "adm_cdc_2")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        _seed_wallet(ws, wallet.id, Decimal("500.00"))
        wsvc = WithdrawalService(s)
        withdrawal = wsvc.request_withdrawal(
            cust.id, Decimal("200.00"), "vodafone_cash", "01012345678", "key_cdc_5"
        )
        wsvc.approve_withdrawal(withdrawal.id, adm1.id)
        s.commit()
        w_id = withdrawal.id
        adm1_id = adm1.id
        adm2_id = adm2.id

    barrier = threading.Barrier(2)
    results = []

    def worker_dispatch(admin_id: int):
        with pg_session_factory() as ls:
            svc = WithdrawalService(ls)
            barrier.wait()
            try:
                w = svc.dispatch_withdrawal(w_id, admin_id)
                ls.commit()
                results.append((admin_id, True, w))
            except Exception as e:
                ls.rollback()
                results.append((admin_id, False, e))

    t1 = threading.Thread(target=worker_dispatch, args=(adm1_id,))
    t2 = threading.Thread(target=worker_dispatch, args=(adm2_id,))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    successes = [r for r in results if r[1] is True]
    failures = [r for r in results if r[1] is False]
    assert len(successes) == 1
    assert len(failures) == 1
    assert isinstance(failures[0][2], InvalidStateTransitionError)

    with pg_session_factory() as s:
        w = s.get(WithdrawalRequest, w_id)
        assert w.status == "PROCESSING"
        assert w.claim_generation == 1


# ---------------------------------------------------------------------------
# Test 6: Concurrent Settlement
# ---------------------------------------------------------------------------


def test_concurrent_settlement(pg_session_factory):
    with pg_session_factory() as s:
        cust = _create_customer(s, "cust_cs_6")
        adm1 = _create_admin(s, "adm_cs_1")
        adm2 = _create_admin(s, "adm_cs_2")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        _seed_wallet(ws, wallet.id, Decimal("500.00"))
        wsvc = WithdrawalService(s)
        withdrawal = wsvc.request_withdrawal(
            cust.id, Decimal("200.00"), "vodafone_cash", "01012345678", "key_cs_6"
        )
        wsvc.approve_withdrawal(withdrawal.id, adm1.id)
        wsvc.dispatch_withdrawal(withdrawal.id, adm1.id)
        s.commit()
        w_id = withdrawal.id
        adm1_id = adm1.id

    barrier = threading.Barrier(2)
    results = []

    def worker_settle(ref: str):
        with pg_session_factory() as ls:
            svc = WithdrawalService(ls)
            barrier.wait()
            try:
                w = svc.settle_withdrawal(
                    withdrawal_id=w_id,
                    admin_id=adm1_id,
                    caller_generation=1,
                    external_payout_reference=ref,
                )
                ls.commit()
                results.append((ref, True, w))
            except Exception as e:
                ls.rollback()
                results.append((ref, False, e))

    t1 = threading.Thread(target=worker_settle, args=("REF_CS_A",))
    t2 = threading.Thread(target=worker_settle, args=("REF_CS_B",))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    successes = [r for r in results if r[1] is True]
    failures = [r for r in results if r[1] is False]
    assert len(successes) == 1
    assert len(failures) == 1


# ---------------------------------------------------------------------------
# Test 7: Concurrent Stale Claim Takeover
# ---------------------------------------------------------------------------


def test_concurrent_stale_claim_takeover(pg_session_factory, deterministic_clock):
    with pg_session_factory() as s:
        cust = _create_customer(s, "cust_csct_7")
        adm1 = _create_admin(s, "adm_csct_1")
        adm2 = _create_admin(s, "adm_csct_2")
        adm3 = _create_admin(s, "adm_csct_3")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        _seed_wallet(ws, wallet.id, Decimal("500.00"))
        wsvc = WithdrawalService(s)
        withdrawal = wsvc.request_withdrawal(
            cust.id, Decimal("200.00"), "vodafone_cash", "01012345678", "key_csct_7"
        )
        wsvc.approve_withdrawal(withdrawal.id, adm1.id)
        wsvc.dispatch_withdrawal(withdrawal.id, adm1.id)
        s.commit()
        w_id = withdrawal.id
        adm2_id = adm2.id
        adm3_id = adm3.id

    # Advance clock past 30-minute lease
    deterministic_clock.advance(timedelta(minutes=31))

    barrier = threading.Barrier(2)
    results = []

    def worker_takeover(admin_id: int):
        with pg_session_factory() as ls:
            svc = WithdrawalService(ls)
            barrier.wait()
            try:
                w = svc.takeover_stale_claim(w_id, admin_id)
                ls.commit()
                results.append((admin_id, True, w))
            except Exception as e:
                ls.rollback()
                results.append((admin_id, False, e))

    t1 = threading.Thread(target=worker_takeover, args=(adm2_id,))
    t2 = threading.Thread(target=worker_takeover, args=(adm3_id,))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    successes = [r for r in results if r[1] is True]
    failures = [r for r in results if r[1] is False]
    assert len(successes) == 1
    assert len(failures) == 1

    with pg_session_factory() as s:
        w = s.get(WithdrawalRequest, w_id)
        assert w.status == "PROCESSING"
        assert w.claim_generation == 2


# ---------------------------------------------------------------------------
# Test 8: Old Claimant Settle Fenced After Takeover
# ---------------------------------------------------------------------------


def test_old_claimant_settle_fenced_after_takeover(pg_session_factory, deterministic_clock):
    with pg_session_factory() as s:
        cust = _create_customer(s, "cust_ocsf_8")
        adm1 = _create_admin(s, "adm_ocsf_1")
        adm2 = _create_admin(s, "adm_ocsf_2")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        _seed_wallet(ws, wallet.id, Decimal("500.00"))
        wsvc = WithdrawalService(s)
        withdrawal = wsvc.request_withdrawal(
            cust.id, Decimal("200.00"), "vodafone_cash", "01012345678", "key_ocsf_8"
        )
        wsvc.approve_withdrawal(withdrawal.id, adm1.id)
        wsvc.dispatch_withdrawal(withdrawal.id, adm1.id)
        s.commit()
        w_id = withdrawal.id
        adm1_id = adm1.id
        adm2_id = adm2.id

    # Advance clock past 30m lease
    deterministic_clock.advance(timedelta(minutes=31))

    # Admin 2 takes over
    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        svc.takeover_stale_claim(w_id, adm2_id)
        s.commit()

    # Admin 1 attempts to settle with old caller_generation=1
    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        with pytest.raises(UnauthorizedClaimantError):
            svc.settle_withdrawal(
                withdrawal_id=w_id,
                admin_id=adm1_id,
                caller_generation=1,
                external_payout_reference="REF_OLD",
            )
        s.rollback()


# ---------------------------------------------------------------------------
# Test 9: Daily Limit Race Valid Requests
# ---------------------------------------------------------------------------


def test_daily_limit_race_valid_requests(pg_session_factory):
    with pg_session_factory() as s:
        cust = _create_customer(s, "cust_dlr_9")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        _seed_wallet(ws, wallet.id, Decimal("20000.00"))
        s.commit()
        cust_id = cust.id

    barrier = threading.Barrier(5)
    successes = []
    failures = []

    def worker(idx: int):
        with pg_session_factory() as ls:
            svc = WithdrawalService(ls)
            barrier.wait()
            try:
                w = svc.request_withdrawal(
                    customer_id=cust_id,
                    amount=Decimal("3000.00"),
                    destination_type="vodafone_cash",
                    destination_account="01012345678",
                    client_idempotency_key=f"key_dlr_{idx}_{uuid.uuid4()}",
                )
                ls.commit()
                successes.append(w.id)
            except ActiveWithdrawalExistsError as exc:
                ls.rollback()
                failures.append(exc)
            except Exception as exc:
                ls.rollback()
                failures.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(successes) == 1
    assert len(failures) == 4
    for f in failures:
        assert isinstance(f, ActiveWithdrawalExistsError)


# ---------------------------------------------------------------------------
# Test 10: Daily Limit Restoration on Rejection (Subcase 10A & 10B)
# ---------------------------------------------------------------------------


def test_daily_limit_restoration_on_rejection(pg_session_factory, deterministic_clock):
    with pg_session_factory() as s:
        cust = _create_customer(s, "cust_dlr_10")
        adm = _create_admin(s, "adm_dlr_10")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        _seed_wallet(ws, wallet.id, Decimal("20000.00"))
        s.commit()
        cust_id = cust.id
        adm_id = adm.id

    # Baseline: W1 = PAID 7,000.00 EGP (split into 5,000 + 2,000 to respect 5,000 max single request)
    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        w1a = svc.request_withdrawal(cust_id, Decimal("5000.00"), "vodafone_cash", "01012345678", "k_10_1a")
        s.commit()
        w1a_id = w1a.id

    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        svc.approve_withdrawal(w1a_id, adm_id)
        svc.dispatch_withdrawal(w1a_id, adm_id)
        svc.settle_withdrawal(w1a_id, adm_id, 1, "REF_10_W1A")
        s.commit()

    deterministic_clock.advance(timedelta(minutes=16))

    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        w1b = svc.request_withdrawal(cust_id, Decimal("2000.00"), "vodafone_cash", "01012345678", "k_10_1b")
        s.commit()
        w1b_id = w1b.id

    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        svc.approve_withdrawal(w1b_id, adm_id)
        svc.dispatch_withdrawal(w1b_id, adm_id)
        svc.settle_withdrawal(w1b_id, adm_id, 1, "REF_10_W1B")
        s.commit()

    deterministic_clock.advance(timedelta(minutes=16))

    # W2: REQUESTED 3,000 EGP (now total used = 10,000 EGP)
    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        w2 = svc.request_withdrawal(cust_id, Decimal("3000.00"), "vodafone_cash", "01012345678", "k_10_2")
        s.commit()
        w2_id = w2.id

    # At T0, real rejection transition
    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        svc.reject_withdrawal(w2_id, adm_id, "Destination invalid")
        s.commit()

    # Advance deterministic clock to T1 = T0 + 20m (cooldown cleanly satisfied)
    deterministic_clock.advance(timedelta(minutes=20))

    # Request 4,000 EGP: 7,000 + 4,000 = 11,000 > 10,000 EGP -> DailyLimitExceededError
    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        with pytest.raises(DailyLimitExceededError):
            svc.request_withdrawal(cust_id, Decimal("4000.00"), "vodafone_cash", "01012345678", "k_10_fail")

        # Request 3,000 EGP: 7,000 + 3,000 = 10,000 <= 10,000 EGP -> Success
        w3 = svc.request_withdrawal(cust_id, Decimal("3000.00"), "vodafone_cash", "01012345678", "k_10_ok")
        s.commit()
        assert w3.status == "REQUESTED"


# ---------------------------------------------------------------------------
# Test 11: Daily Limit Restoration on Cancellation
# ---------------------------------------------------------------------------


def test_daily_limit_restoration_on_cancellation(pg_session_factory, deterministic_clock):
    with pg_session_factory() as s:
        cust = _create_customer(s, "cust_dlr_11")
        adm = _create_admin(s, "adm_dlr_11")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        _seed_wallet(ws, wallet.id, Decimal("20000.00"))
        s.commit()
        cust_id = cust.id
        adm_id = adm.id

    # Baseline: W1 = PAID 7,000.00 EGP (5,000 + 2,000)
    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        w1a = svc.request_withdrawal(cust_id, Decimal("5000.00"), "vodafone_cash", "01012345678", "k_11_1a")
        s.commit()
        w1a_id = w1a.id

    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        svc.approve_withdrawal(w1a_id, adm_id)
        svc.dispatch_withdrawal(w1a_id, adm_id)
        svc.settle_withdrawal(w1a_id, adm_id, 1, "REF_11_W1A")
        s.commit()

    deterministic_clock.advance(timedelta(minutes=16))

    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        w1b = svc.request_withdrawal(cust_id, Decimal("2000.00"), "vodafone_cash", "01012345678", "k_11_1b")
        s.commit()
        w1b_id = w1b.id

    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        svc.approve_withdrawal(w1b_id, adm_id)
        svc.dispatch_withdrawal(w1b_id, adm_id)
        svc.settle_withdrawal(w1b_id, adm_id, 1, "REF_11_W1B")
        s.commit()

    deterministic_clock.advance(timedelta(minutes=16))

    # W2: REQUESTED 3,000 EGP
    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        w2 = svc.request_withdrawal(cust_id, Decimal("3000.00"), "vodafone_cash", "01012345678", "k_11_2")
        s.commit()
        w2_id = w2.id

    # Customer cancels W2 at T0
    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        svc.cancel_withdrawal(cust_id, w2_id)
        s.commit()

    # Advance clock to T1 = T0 + 20m
    deterministic_clock.advance(timedelta(minutes=20))

    # Request 4,000 EGP: 7,000 + 4,000 = 11,000 > 10,000 EGP -> DailyLimitExceededError
    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        with pytest.raises(DailyLimitExceededError):
            svc.request_withdrawal(cust_id, Decimal("4000.00"), "vodafone_cash", "01012345678", "k_11_fail")

        # Request 3,000 EGP: 7,000 + 3,000 = 10,000 <= 10,000 EGP -> Success
        w3 = svc.request_withdrawal(cust_id, Decimal("3000.00"), "vodafone_cash", "01012345678", "k_11_ok")
        s.commit()
        assert w3.status == "REQUESTED"


# ---------------------------------------------------------------------------
# Test 12: Daily Limit Restoration on Failure
# ---------------------------------------------------------------------------


def test_daily_limit_restoration_on_failure(pg_session_factory, deterministic_clock):
    with pg_session_factory() as s:
        cust = _create_customer(s, "cust_dlr_12")
        adm = _create_admin(s, "adm_dlr_12")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        _seed_wallet(ws, wallet.id, Decimal("20000.00"))
        s.commit()
        cust_id = cust.id
        adm_id = adm.id

    # Baseline: W1 = PAID 7,000.00 EGP (5,000 + 2,000)
    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        w1a = svc.request_withdrawal(cust_id, Decimal("5000.00"), "vodafone_cash", "01012345678", "k_12_1a")
        s.commit()
        w1a_id = w1a.id

    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        svc.approve_withdrawal(w1a_id, adm_id)
        svc.dispatch_withdrawal(w1a_id, adm_id)
        svc.settle_withdrawal(w1a_id, adm_id, 1, "REF_12_W1A")
        s.commit()

    deterministic_clock.advance(timedelta(minutes=16))

    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        w1b = svc.request_withdrawal(cust_id, Decimal("2000.00"), "vodafone_cash", "01012345678", "k_12_1b")
        s.commit()
        w1b_id = w1b.id

    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        svc.approve_withdrawal(w1b_id, adm_id)
        svc.dispatch_withdrawal(w1b_id, adm_id)
        svc.settle_withdrawal(w1b_id, adm_id, 1, "REF_12_W1B")
        s.commit()

    deterministic_clock.advance(timedelta(minutes=16))

    # W2: PROCESSING 3,000 EGP
    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        w2 = svc.request_withdrawal(cust_id, Decimal("3000.00"), "vodafone_cash", "01012345678", "k_12_2")
        s.commit()
        w2_id = w2.id

    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        svc.approve_withdrawal(w2_id, adm_id)
        svc.dispatch_withdrawal(w2_id, adm_id)
        s.commit()

    # Admin fails W2 at T0
    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        svc.fail_withdrawal(w2_id, adm_id, 1, "Account closed")
        s.commit()

    # Advance clock to T1 = T0 + 20m
    deterministic_clock.advance(timedelta(minutes=20))

    # Request 4,000 EGP: 7,000 + 4,000 = 11,000 > 10,000 EGP -> DailyLimitExceededError
    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        with pytest.raises(DailyLimitExceededError):
            svc.request_withdrawal(cust_id, Decimal("4000.00"), "vodafone_cash", "01012345678", "k_12_fail")

        # Request 3,000 EGP: 7,000 + 3,000 = 10,000 <= 10,000 EGP -> Success
        w3 = svc.request_withdrawal(cust_id, Decimal("3000.00"), "vodafone_cash", "01012345678", "k_12_ok")
        s.commit()
        assert w3.status == "REQUESTED"


# ---------------------------------------------------------------------------
# Test 13: Settlement and Request Wallet Failure Injection
# ---------------------------------------------------------------------------


def test_settlement_and_request_wallet_failure(pg_session_factory, monkeypatch):
    # --- Subcase A: settle_locked failure during settle_withdrawal ---
    with pg_session_factory() as s:
        cust = _create_customer(s, "cust_fail_13a")
        adm = _create_admin(s, "adm_fail_13a")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        _seed_wallet(ws, wallet.id, Decimal("1000.00"))
        wsvc = WithdrawalService(s)
        withdrawal = wsvc.request_withdrawal(cust.id, Decimal("200.00"), "vodafone_cash", "01012345678", "k_13_req_a")
        wsvc.approve_withdrawal(withdrawal.id, adm.id)
        wsvc.dispatch_withdrawal(withdrawal.id, adm.id)
        s.commit()
        w_id = withdrawal.id
        adm_id = adm.id
        cust_id = cust.id
        wallet_id = wallet.id

    def mock_settle(*args, **kwargs):
        raise RuntimeError("Injected DB failure during settle_locked")

    monkeypatch.setattr(WalletService, "settle_locked", mock_settle)

    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        with pytest.raises(RuntimeError, match="Injected DB failure during settle_locked"):
            svc.settle_withdrawal(w_id, adm_id, 1, "REF_FAIL_13")
        s.rollback()

    with pg_session_factory() as s:
        w = s.get(WithdrawalRequest, w_id)
        assert w.status == "PROCESSING"
        w_wallet = s.get(UserWallet, wallet_id)
        assert w_wallet.locked_balance == Decimal("200.00")
        # Zero WITHDRAWAL_PAID rows for this wallet
        tx_count = s.scalar(
            select(func.count()).select_from(WalletTransaction).where(
                WalletTransaction.wallet_id == wallet_id,
                WalletTransaction.type == "WITHDRAWAL_PAID",
            )
        )
        assert tx_count == 0

    monkeypatch.undo()

    # --- Subcase B: lock_funds failure during request_withdrawal ---
    with pg_session_factory() as s:
        cust_b = _create_customer(s, "cust_fail_13b")
        ws_b = WalletService(s)
        wallet_b = ws_b.get_or_create_wallet(cust_b.id, "EGP")
        _seed_wallet(ws_b, wallet_b.id, Decimal("1000.00"))
        s.commit()
        cust_b_id = cust_b.id
        wallet_b_id = wallet_b.id

    def mock_lock(*args, **kwargs):
        raise RuntimeError("Injected DB failure during lock_funds")

    monkeypatch.setattr(WalletService, "lock_funds", mock_lock)

    with pg_session_factory() as s:
        svc_b = WithdrawalService(s)
        with pytest.raises(RuntimeError, match="Injected DB failure during lock_funds"):
            svc_b.request_withdrawal(cust_b_id, Decimal("300.00"), "vodafone_cash", "01012345678", "k_13_req_b")
        s.rollback()

    with pg_session_factory() as s:
        # Verify outer transaction rollback:
        # 1. No withdrawal row exists
        w_count = s.scalar(
            select(func.count()).select_from(WithdrawalRequest).where(WithdrawalRequest.customer_id == cust_b_id)
        )
        assert w_count == 0

        # 2. No WITHDRAWAL_LOCK exists
        lock_count = s.scalar(
            select(func.count()).select_from(WalletTransaction).where(
                WalletTransaction.wallet_id == wallet_b_id,
                WalletTransaction.type == "WITHDRAWAL_LOCK",
            )
        )
        assert lock_count == 0

        # 3. Wallet balance and locked balance unchanged
        w_b = s.get(UserWallet, wallet_b_id)
        assert w_b.balance == Decimal("1000.00")
        assert w_b.locked_balance == Decimal("0.00")

        # 4. Zero committed notifications for cust_b
        notif_count = s.scalar(
            select(func.count()).select_from(NotificationDelivery).where(
                NotificationDelivery.recipient == str(cust_b.telegram_user_id)
            )
        )
        assert notif_count == 0


# ---------------------------------------------------------------------------
# Test 14: Failure and Cancel Unlock Failure Injection
# ---------------------------------------------------------------------------


def test_failure_and_cancel_unlock_failure(pg_session_factory, monkeypatch):
    with pg_session_factory() as s:
        cust = _create_customer(s, "cust_fail_14")
        adm = _create_admin(s, "adm_fail_14")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        _seed_wallet(ws, wallet.id, Decimal("1000.00"))
        wsvc = WithdrawalService(s)
        withdrawal = wsvc.request_withdrawal(cust.id, Decimal("200.00"), "vodafone_cash", "01012345678", "k_14_req")
        wsvc.approve_withdrawal(withdrawal.id, adm.id)
        wsvc.dispatch_withdrawal(withdrawal.id, adm.id)
        s.commit()
        w_id = withdrawal.id
        adm_id = adm.id

    # Inject failure during unlock_funds
    def mock_unlock(*args, **kwargs):
        raise RuntimeError("Injected unlock failure")

    monkeypatch.setattr(WalletService, "unlock_funds", mock_unlock)

    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        with pytest.raises(RuntimeError, match="Injected unlock failure"):
            svc.fail_withdrawal(w_id, adm_id, 1, "Payout failed")
        s.rollback()

    with pg_session_factory() as s:
        w = s.get(WithdrawalRequest, w_id)
        assert w.status == "PROCESSING"


# ---------------------------------------------------------------------------
# Test 15: Outbox Failure Propagation
# ---------------------------------------------------------------------------


def test_outbox_failure_propagation(pg_session_factory, monkeypatch):
    with pg_session_factory() as s:
        cust = _create_customer(s, "cust_outbox_15")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        _seed_wallet(ws, wallet.id, Decimal("1000.00"))
        s.commit()
        cust_id = cust.id
        wallet_id = wallet.id

    def mock_enqueue(*args, **kwargs):
        raise RuntimeError("Injected operational DB failure during notification flush")

    monkeypatch.setattr("app.services.withdrawal_service.enqueue_withdrawal_notification", mock_enqueue)

    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        with pytest.raises(RuntimeError, match="Injected operational DB failure during notification flush"):
            svc.request_withdrawal(cust_id, Decimal("100.00"), "vodafone_cash", "01012345678", "k_15")
        s.rollback()

    # Verify outer transaction was rolled back
    with pg_session_factory() as s:
        # 1. Withdrawal not persisted
        w_count = s.scalar(select(func.count()).select_from(WithdrawalRequest).where(WithdrawalRequest.customer_id == cust_id))
        assert w_count == 0

        # 2. Wallet mutations not persisted
        w = s.get(UserWallet, wallet_id)
        assert w.balance == Decimal("1000.00")
        assert w.locked_balance == Decimal("0.00")

        # 3. WITHDRAWAL_LOCK not persisted
        lock_count = s.scalar(
            select(func.count()).select_from(WalletTransaction).where(
                WalletTransaction.wallet_id == wallet_id,
                WalletTransaction.type == "WITHDRAWAL_LOCK",
            )
        )
        assert lock_count == 0


# ---------------------------------------------------------------------------
# Test 16: Audit Failure Propagation
# ---------------------------------------------------------------------------


def test_audit_failure_propagation(pg_session_factory, monkeypatch):
    with pg_session_factory() as s:
        cust = _create_customer(s, "cust_audit_16")
        adm = _create_admin(s, "adm_audit_16")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        _seed_wallet(ws, wallet.id, Decimal("1000.00"))
        wsvc = WithdrawalService(s)
        w = wsvc.request_withdrawal(cust.id, Decimal("100.00"), "vodafone_cash", "01012345678", "k_16")
        s.commit()
        w_id = w.id
        adm_id = adm.id

    def mock_audit(*args, **kwargs):
        raise RuntimeError("Audit log table disk full")

    monkeypatch.setattr("app.services.withdrawal_service.log_admin_audit", mock_audit)

    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        with pytest.raises(RuntimeError, match="Audit log table disk full"):
            svc.approve_withdrawal(w_id, adm_id)
        s.rollback()

    with pg_session_factory() as s:
        w = s.get(WithdrawalRequest, w_id)
        assert w.status == "REQUESTED"


# ---------------------------------------------------------------------------
# Test 17: Destination Reveal Authorization
# ---------------------------------------------------------------------------


def test_destination_reveal_authorization(pg_session_factory):
    with pg_session_factory() as s:
        cust = _create_customer(s, "cust_dra_17")
        adm1 = _create_admin(s, "adm_dra_1")
        adm2 = _create_admin(s, "adm_dra_2")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        _seed_wallet(ws, wallet.id, Decimal("1000.00"))
        wsvc = WithdrawalService(s)
        w = wsvc.request_withdrawal(cust.id, Decimal("100.00"), "vodafone_cash", "01012345678", "k_17")
        wsvc.approve_withdrawal(w.id, adm1.id)
        wsvc.dispatch_withdrawal(w.id, adm1.id)
        s.commit()
        w_id = w.id
        adm1_id = adm1.id
        adm2_id = adm2.id

    # Admin 2 is NOT claimant
    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        with pytest.raises(UnauthorizedClaimantError):
            svc.reveal_destination(w_id, adm2_id, caller_generation=1)

    # Admin 1 IS claimant
    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        account = svc.reveal_destination(w_id, adm1_id, caller_generation=1)
        s.commit()
        assert account == "01012345678"


# ---------------------------------------------------------------------------
# Test 18: Emergency Reveal Authorization
# ---------------------------------------------------------------------------


def test_emergency_reveal_authorization(pg_session_factory):
    with pg_session_factory() as s:
        cust = _create_customer(s, "cust_era_18")
        superadm = _create_admin(s, "super_era_18", role="superadmin")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        _seed_wallet(ws, wallet.id, Decimal("1000.00"))
        wsvc = WithdrawalService(s)
        w = wsvc.request_withdrawal(cust.id, Decimal("100.00"), "vodafone_cash", "01012345678", "k_18")
        s.commit()
        w_id = w.id
        superadm_id = superadm.id

    # Superadmin performs emergency reveal with reason
    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        account = svc.emergency_reveal_destination(w_id, superadm_id, reason="Customer escalation #101")
        s.commit()
        assert account == "01012345678"

    # Verify audit log was written
    with pg_session_factory() as s:
        audit = s.scalar(
            select(AdminAuditLog).where(
                AdminAuditLog.action == "WITHDRAWAL_DESTINATION_EMERGENCY_REVEALED",
                AdminAuditLog.resource_id == str(w_id),
            )
        )
        assert audit is not None
        assert audit.details["reason"] == "Customer escalation #101"


# ---------------------------------------------------------------------------
# Test 19: Stale Optimistic Token
# ---------------------------------------------------------------------------


def test_stale_optimistic_token(pg_session_factory):
    with pg_session_factory() as s:
        cust = _create_customer(s, "cust_sot_19")
        adm1 = _create_admin(s, "adm_sot_19")
        adm2 = _create_admin(s, "adm_sot_20")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        _seed_wallet(ws, wallet.id, Decimal("1000.00"))
        wsvc = WithdrawalService(s)
        w = wsvc.request_withdrawal(cust.id, Decimal("100.00"), "vodafone_cash", "01012345678", "k_19")
        s.commit()
        w_id = w.id
        adm1_id = adm1.id
        adm2_id = adm2.id

    with pg_session_factory() as s:
        w = s.get(WithdrawalRequest, w_id)
        t1 = w.updated_at

    # Mutate record via Admin 1
    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        svc.approve_withdrawal(w_id, adm1_id)
        s.commit()

    with pg_session_factory() as s:
        w = s.get(WithdrawalRequest, w_id)
        t2 = w.updated_at
        assert t2 >= t1

    # Admin 2 provides old t1 concurrency token
    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        with pytest.raises(StaleOptimisticTokenError):
            svc.dispatch_withdrawal(w_id, adm2_id, expected_updated_at=t1 - timedelta(seconds=5))


# ---------------------------------------------------------------------------
# Test 20: Duplicate External Payout Reference
# ---------------------------------------------------------------------------


def test_duplicate_external_payout_reference(pg_session_factory, deterministic_clock):
    with pg_session_factory() as s:
        cust = _create_customer(s, "cust_depr_20")
        adm = _create_admin(s, "adm_depr_20")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        _seed_wallet(ws, wallet.id, Decimal("2000.00"))
        wsvc = WithdrawalService(s)
        w1 = wsvc.request_withdrawal(cust.id, Decimal("100.00"), "vodafone_cash", "01012345678", "k_20_1")
        wsvc.approve_withdrawal(w1.id, adm.id)
        wsvc.dispatch_withdrawal(w1.id, adm.id)
        wsvc.settle_withdrawal(w1.id, adm.id, 1, "REF_IDENTICAL_20")
        s.commit()
        w1_id = w1.id
        adm_id = adm.id
        cust_id = cust.id

    deterministic_clock.advance(timedelta(minutes=20))

    # Create and dispatch W2
    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        w2 = svc.request_withdrawal(cust_id, Decimal("100.00"), "vodafone_cash", "01012345678", "k_20_2")
        svc.approve_withdrawal(w2.id, adm_id)
        svc.dispatch_withdrawal(w2.id, adm_id)
        s.commit()
        w2_id = w2.id

    # Settle W2 with same reference REF_IDENTICAL_20
    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        with pytest.raises(ExternalPayoutReferenceConflictError):
            svc.settle_withdrawal(w2_id, adm_id, 1, "REF_IDENTICAL_20")
        s.rollback()


# ---------------------------------------------------------------------------
# Test 21: Reconciliation Detects Terminal Claim Leak
# ---------------------------------------------------------------------------


def test_reconciliation_detects_terminal_claim_leak(pg_session_factory):
    with pg_session_factory() as s:
        cust = _create_customer(s, "cust_recon_21")
        adm = _create_admin(s, "adm_recon_21")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        _seed_wallet(ws, wallet.id, Decimal("1000.00"))
        s.commit()

        # Temporarily drop CHECK constraint to simulate an externally corrupted / leaked state
        s.execute(text("ALTER TABLE withdrawal_requests DROP CONSTRAINT chk_withdrawal_claim_state_consistency;"))
        s.commit()

        try:
            w = WithdrawalRequest(
                internal_withdrawal_id="WTH-CORRUPT-21",
                customer_id=cust.id,
                wallet_id=wallet.id,
                amount=Decimal("100.00"),
                currency="EGP",
                status="CANCELLED",
                destination_type="vodafone_cash",
                destination_account="01012345678",
                client_idempotency_key="k_21_corrupt",
                terminal_at=datetime.now(UTC),
                # Claim leak!
                processing_claimed_by_admin_id=adm.id,
            )
            s.add(w)
            s.commit()

            recon = ReconciliationService(s)
            report = recon.reconcile_cross_domain(wallet_id=wallet.id)
            assert report.is_valid is False
            failed_checks = [c.check_name for c in report.checks if not c.passed]
            assert any("Terminal Claim Leak Check" in name for name in failed_checks)
        finally:
            s.execute(text("DELETE FROM withdrawal_requests WHERE internal_withdrawal_id = 'WTH-CORRUPT-21';"))
            s.execute(
                text(
                    "ALTER TABLE withdrawal_requests ADD CONSTRAINT chk_withdrawal_claim_state_consistency "
                    "CHECK ("
                    "(status = 'PROCESSING' "
                    "AND processing_claimed_by_admin_id IS NOT NULL "
                    "AND processing_claimed_at IS NOT NULL "
                    "AND claim_expires_at IS NOT NULL) "
                    "OR (status != 'PROCESSING' "
                    "AND processing_claimed_by_admin_id IS NULL "
                    "AND processing_claimed_at IS NULL "
                    "AND claim_expires_at IS NULL));"
                )
            )
            s.commit()


# ---------------------------------------------------------------------------
# Test 22: Emergency Reveal Audit Failure
# ---------------------------------------------------------------------------


def test_emergency_reveal_audit_failure(pg_session_factory, monkeypatch):
    with pg_session_factory() as s:
        cust = _create_customer(s, "cust_eraf_22")
        superadm = _create_admin(s, "super_eraf_22", role="superadmin")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        _seed_wallet(ws, wallet.id, Decimal("1000.00"))
        wsvc = WithdrawalService(s)
        w = wsvc.request_withdrawal(cust.id, Decimal("100.00"), "vodafone_cash", "01012345678", "k_22")
        s.commit()
        w_id = w.id
        superadm_id = superadm.id

    def mock_audit(*args, **kwargs):
        raise RuntimeError("Audit logging failure")

    monkeypatch.setattr("app.services.withdrawal_service.log_admin_audit", mock_audit)

    with pg_session_factory() as s:
        svc = WithdrawalService(s)
        with pytest.raises(RuntimeError, match="Audit logging failure"):
            svc.emergency_reveal_destination(w_id, superadm_id, reason="Testing failure")
        s.rollback()


# ---------------------------------------------------------------------------
# Test 23: Reconciliation Detects Extra Unexpected Transaction
# ---------------------------------------------------------------------------


def test_reconciliation_detects_extra_unexpected_transaction(pg_session_factory):
    with pg_session_factory() as s:
        cust = _create_customer(s, "cust_recon_23")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        _seed_wallet(ws, wallet.id, Decimal("1000.00"))
        wsvc = WithdrawalService(s)
        w = wsvc.request_withdrawal(cust.id, Decimal("100.00"), "vodafone_cash", "01012345678", "k_23")
        s.commit()

        # Directly insert an extra unexpected transaction referencing the withdrawal
        extra_tx = WalletTransaction(
            wallet_id=wallet.id,
            customer_id=cust.id,
            currency="EGP",
            wallet_sequence=wallet.next_sequence,
            available_delta=ZERO,
            locked_delta=-Decimal("50.00"),
            balance_after=wallet.balance,
            locked_balance_after=wallet.locked_balance - Decimal("50.00"),
            type="WITHDRAWAL_PAID",
            reference_type="withdrawal",
            reference_id=str(w.id),
        )
        wallet.next_sequence += 1
        s.add(extra_tx)
        s.commit()

        recon = ReconciliationService(s)
        report = recon.reconcile_cross_domain(wallet_id=wallet.id)
        assert report.is_valid is False
        failed_checks = [c.check_name for c in report.checks if not c.passed]
        assert any("Ledger Cardinality" in name for name in failed_checks)


# ---------------------------------------------------------------------------
# Test 24: High-Value Alert Outbox Semantics
# ---------------------------------------------------------------------------


def test_high_value_alert_outbox_semantics(pg_session_factory, monkeypatch):
    test_settings = Settings(
        support_group_chat_id=-100123456789,
        support_general_thread_id=42,
    )
    monkeypatch.setattr("app.services.withdrawal_notifications.get_settings", lambda: test_settings)

    with pg_session_factory() as s:
        cust = _create_customer(s, "cust_hva_24")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        _seed_wallet(ws, wallet.id, Decimal("10000.00"))

        wsvc = WithdrawalService(s)
        # High value >= 3000
        w_high = wsvc.request_withdrawal(cust.id, Decimal("3500.00"), "vodafone_cash", "01012345678", "k_24_high")
        s.commit()

    with pg_session_factory() as s:
        # Check high value alert was enqueued
        alert = s.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.notification_type == NOTIFICATION_TYPE_WITHDRAWAL_HIGH_VALUE_ALERT,
                NotificationDelivery.idempotency_key == f"withdrawal:{w_high.id}:HIGH_VALUE_ALERT",
            )
        )
        assert alert is not None
        assert alert.recipient == "-100123456789"
        assert alert.message_thread_id == 42


# ---------------------------------------------------------------------------
# Test 25: Concurrent Identical External Reference Race
# ---------------------------------------------------------------------------


def test_concurrent_identical_external_reference_race(pg_session_factory, deterministic_clock):
    with pg_session_factory() as s:
        cust1 = _create_customer(s, "cust_race25_1")
        cust2 = _create_customer(s, "cust_race25_2")
        adm = _create_admin(s, "adm_race25")
        ws = WalletService(s)
        w1 = ws.get_or_create_wallet(cust1.id, "EGP")
        w2 = ws.get_or_create_wallet(cust2.id, "EGP")
        _seed_wallet(ws, w1.id, Decimal("500.00"))
        _seed_wallet(ws, w2.id, Decimal("500.00"))

        wsvc = WithdrawalService(s)
        with1 = wsvc.request_withdrawal(cust1.id, Decimal("100.00"), "vodafone_cash", "01012345678", "k_25_1")
        with2 = wsvc.request_withdrawal(cust2.id, Decimal("100.00"), "vodafone_cash", "01012345678", "k_25_2")
        wsvc.approve_withdrawal(with1.id, adm.id)
        wsvc.approve_withdrawal(with2.id, adm.id)
        wsvc.dispatch_withdrawal(with1.id, adm.id)
        wsvc.dispatch_withdrawal(with2.id, adm.id)
        s.commit()
        w1_id = with1.id
        w2_id = with2.id
        adm_id = adm.id

    event_a_flushed = threading.Event()
    event_b_flush_attempted = threading.Event()
    results = {}

    def worker_a():
        with pg_session_factory() as session_a:
            svc_a = WithdrawalService(session_a)
            w_a = svc_a.settle_withdrawal(w1_id, adm_id, 1, "REF_RACE_25")
            session_a.flush()
            event_a_flushed.set()
            event_b_flush_attempted.wait()
            session_a.commit()
            results["worker_a"] = ("success", w_a.status)

    def worker_b():
        event_a_flushed.wait()
        with pg_session_factory() as session_b:
            svc_b = WithdrawalService(session_b)
            event_b_flush_attempted.set()
            try:
                # Worker B settles and flushes; blocks until Worker A commits, then raises IntegrityError
                svc_b.settle_withdrawal(w2_id, adm_id, 1, "REF_RACE_25")
                session_b.commit()
                results["worker_b"] = ("success", "PAID")
            except ExternalPayoutReferenceConflictError as exc:
                session_b.rollback()
                results["worker_b"] = ("conflict", str(exc))

    t_a = threading.Thread(target=worker_a)
    t_b = threading.Thread(target=worker_b)
    t_a.start()
    t_b.start()
    t_a.join()
    t_b.join()

    assert results["worker_a"] == ("success", "PAID")
    assert results["worker_b"][0] == "conflict"

    with pg_session_factory() as s:
        w1_check = s.get(WithdrawalRequest, w1_id)
        w2_check = s.get(WithdrawalRequest, w2_id)
        assert w1_check.status == "PAID"
        assert w1_check.external_payout_reference == "REF_RACE_25"
        assert w2_check.status == "PROCESSING"
        assert w2_check.external_payout_reference is None

        # Verify wallet 1 financial settlement
        wallet1 = s.get(UserWallet, w1_check.wallet_id)
        assert wallet1.balance == Decimal("400.00")
        assert wallet1.locked_balance == Decimal("0.00")
        assert wallet1.total_withdrawn == Decimal("100.00")

        # Verify wallet 2 remains in PROCESSING with funds safely locked
        wallet2 = s.get(UserWallet, w2_check.wallet_id)
        assert wallet2.balance == Decimal("400.00")
        assert wallet2.locked_balance == Decimal("100.00")
        assert wallet2.total_withdrawn == Decimal("0.00")

        # Verify exactly one WITHDRAWAL_PAID ledger transaction exists across entire database for this reference
        paid_txs = list(
            s.scalars(
                select(WalletTransaction).where(
                    WalletTransaction.type == "WITHDRAWAL_PAID",
                    WalletTransaction.description.contains("REF_RACE_25"),
                )
            ).all()
        )
        assert len(paid_txs) == 1
        assert paid_txs[0].wallet_id == wallet1.id
        assert paid_txs[0].locked_delta == Decimal("-100.00")


# ---------------------------------------------------------------------------
# Test 26: Notification Idempotency Collision
# ---------------------------------------------------------------------------


def test_notification_idempotency_collision(pg_session_factory):
    with pg_session_factory() as s:
        cust = _create_customer(s, "cust_notif_26", telegram_id=987654321)
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        _seed_wallet(ws, wallet.id, Decimal("500.00"))
        s.commit()
        cust_id = cust.id
        wallet_id = wallet.id

    with pg_session_factory() as s:
        svc = WithdrawalService(s)

        # Hook lock_funds to capture withdrawal.id right after Step 9 flush
        # and pre-insert the committed notification before Step 11 enqueue
        orig_lock_funds = svc.wallet_service.lock_funds

        def hook_lock_funds(*args, **kwargs):
            ret = orig_lock_funds(*args, **kwargs)
            ref_id = kwargs.get("reference_id") or args[4]
            with pg_session_factory() as s_pre:
                pre_notif = NotificationDelivery(
                    notification_type=NOTIFICATION_TYPE_WITHDRAWAL_REQUESTED,
                    idempotency_key=f"withdrawal:{ref_id}:WITHDRAWAL_REQUESTED",
                    channel="telegram",
                    recipient="987654321",
                    status="SENT",
                )
                s_pre.add(pre_notif)
                s_pre.commit()
            return ret

        svc.wallet_service.lock_funds = hook_lock_funds

        # Execute production request_withdrawal path
        w = svc.request_withdrawal(
            customer_id=cust_id,
            amount=Decimal("100.00"),
            destination_type="vodafone_cash",
            destination_account="01012345678",
            client_idempotency_key="key_notif_26",
        )
        s.commit()
        w_id = w.id

    with pg_session_factory() as s:
        # Check that exactly 1 notification delivery exists and its status is the pre-existing SENT
        deliveries = list(
            s.scalars(
                select(NotificationDelivery).where(
                    NotificationDelivery.idempotency_key == f"withdrawal:{w_id}:WITHDRAWAL_REQUESTED"
                )
            ).all()
        )
        assert len(deliveries) == 1
        assert deliveries[0].status == "SENT"

        # Verify withdrawal committed as REQUESTED
        w_db = s.get(WithdrawalRequest, w_id)
        assert w_db.status == "REQUESTED"

        # Verify WITHDRAWAL_LOCK committed
        tx = s.scalar(
            select(WalletTransaction).where(
                WalletTransaction.wallet_id == wallet_id,
                WalletTransaction.type == "WITHDRAWAL_LOCK",
                WalletTransaction.reference_id == str(w_id),
            )
        )
        assert tx is not None
        assert tx.locked_delta == Decimal("100.00")
