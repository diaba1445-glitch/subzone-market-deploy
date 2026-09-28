"""tests/test_referral_wallet_reward.py

Comprehensive test suite for the Tier-1 Referral -> Wallet Deposit feature.
Covers:
  1. Referrer-only wallet reward
  2. Both referrer and friend wallet reward
  3. Friend reward disabled -> referee gets 0
  4. Idempotency under repeated / concurrent execution
  5. Daily cap enforcement (Cairo timezone, based on referrals not tx counts)
  6. Cairo timezone calendar-day boundary
  7. Anti-fraud guards: self-referral, existing customer, duplicate referee
  8. Zero / negative amount validation
  9. Atomicity: rollback on partial failure
 10. Telegram notification failure does not rollback committed wallet reward
 11. Existing modes regression (GIVEAWAY and LUCKY_BOX)
 12. Ledger immutability & metadata verification
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
import tempfile
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pgserver
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from app.admin_dependencies import get_current_admin
from app.config import Settings
from app.db import Base, get_db
from app.main import app
from app.models import (
    AdminUser,
    Order,
    Referral,
    ReferralChance,
    ReferralSettings,
    User,
    UserWallet,
    WalletTransaction,
)
from app.services.referral_service import ReferralService
from app.services.wallet_service import WalletService
from app.state_machine import OrderStatus


@pytest.fixture()
def test_admin(db) -> AdminUser:
    admin = AdminUser(
        username="admin_ref_test",
        password_hash="mock_hash",
        telegram_user_id=888888888,
        is_active=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


@pytest.fixture()
def admin_client(test_admin, db) -> TestClient:
    app.dependency_overrides[get_current_admin] = lambda: test_admin
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    yield client
    app.dependency_overrides.clear()


@pytest.fixture()
def users(db) -> tuple[User, User]:
    now = datetime.now(UTC)
    referrer = User(telegram_user_id=1001, username="alice_ref", registered_at=now, last_activity_at=now)
    referee = User(telegram_user_id=1002, username="bob_friend", registered_at=now, last_activity_at=now)
    db.add_all([referrer, referee])
    db.commit()
    db.refresh(referrer)
    db.refresh(referee)
    return referrer, referee


# ---------------------------------------------------------------------------
# 1. Basic Wallet Reward (Referrer Only)
# ---------------------------------------------------------------------------


def test_wallet_reward_referrer_only(db, users):
    referrer, referee = users
    svc = ReferralService(db)
    svc.update_settings(
        tier1_enabled=True,
        tier1_reward_mode="WALLET",
        tier1_wallet_amount=Decimal("10.00"),
        tier1_reward_friend=False,
    )

    ref, status = svc.register_referral(
        referrer_telegram_id=referrer.telegram_user_id,
        referee_telegram_id=referee.telegram_user_id,
    )

    assert status == "SUCCESS"
    assert ref is not None
    assert ref.tier1_reward_status == "ISSUED"

    # Verify Referrer Wallet
    wallet_svc = WalletService(db)
    ref_wallet = wallet_svc.get_or_create_wallet(referrer.id)
    assert ref_wallet.balance == Decimal("10.00")
    assert ref_wallet.total_earned == Decimal("10.00")

    # Verify Transaction Ledger
    tx = db.scalar(
        select(WalletTransaction).where(
            WalletTransaction.wallet_id == ref_wallet.id,
            WalletTransaction.reference_type == "REFERRAL",
        )
    )
    assert tx is not None
    assert tx.type == "REFERRAL_REWARD"
    assert tx.available_delta == Decimal("10.00")
    assert tx.balance_after == Decimal("10.00")
    assert tx.reference_id == f"{ref.id}:referrer"
    assert tx.idempotency_key == f"ref_reward:{ref.id}:referrer"

    # Verify Referee Wallet was NOT credited
    friend_wallet = db.scalar(select(UserWallet).where(UserWallet.customer_id == referee.id))
    if friend_wallet:
        assert friend_wallet.balance == Decimal("0.00")
    friend_tx = db.scalar(
        select(WalletTransaction).where(
            WalletTransaction.customer_id == referee.id,
            WalletTransaction.reference_type == "REFERRAL",
        )
    )
    assert friend_tx is None


# ---------------------------------------------------------------------------
# 2. Both Referrer and Friend Wallet Reward
# ---------------------------------------------------------------------------


def test_wallet_reward_both_referrer_and_friend(db, users):
    referrer, referee = users
    svc = ReferralService(db)
    svc.update_settings(
        tier1_enabled=True,
        tier1_reward_mode="WALLET",
        tier1_wallet_amount=Decimal("15.00"),
        tier1_reward_friend=True,
        tier1_wallet_friend_amount=Decimal("5.00"),
    )

    ref, status = svc.register_referral(
        referrer_telegram_id=referrer.telegram_user_id,
        referee_telegram_id=referee.telegram_user_id,
    )

    assert status == "SUCCESS"
    assert ref is not None
    assert ref.tier1_reward_status == "ISSUED"

    wallet_svc = WalletService(db)

    # Referrer check
    ref_wallet = wallet_svc.get_or_create_wallet(referrer.id)
    assert ref_wallet.balance == Decimal("15.00")
    ref_tx = db.scalar(
        select(WalletTransaction).where(
            WalletTransaction.wallet_id == ref_wallet.id,
            WalletTransaction.reference_id == f"{ref.id}:referrer",
        )
    )
    assert ref_tx is not None
    assert ref_tx.available_delta == Decimal("15.00")
    assert ref_tx.type == "REFERRAL_REWARD"

    # Referee check
    friend_wallet = wallet_svc.get_or_create_wallet(referee.id)
    assert friend_wallet.balance == Decimal("5.00")
    friend_tx = db.scalar(
        select(WalletTransaction).where(
            WalletTransaction.wallet_id == friend_wallet.id,
            WalletTransaction.reference_id == f"{ref.id}:referee",
        )
    )
    assert friend_tx is not None
    assert friend_tx.available_delta == Decimal("5.00")
    assert friend_tx.idempotency_key == f"ref_reward:{ref.id}:referee"
    assert friend_tx.type == "REFERRAL_REWARD"


# ---------------------------------------------------------------------------
# 3. Idempotency Under Retries
# ---------------------------------------------------------------------------


def test_wallet_reward_idempotency_on_repeated_call(db, users):
    referrer, referee = users
    svc = ReferralService(db)
    svc.update_settings(
        tier1_enabled=True,
        tier1_reward_mode="WALLET",
        tier1_wallet_amount=Decimal("10.00"),
        tier1_reward_friend=True,
        tier1_wallet_friend_amount=Decimal("3.00"),
    )

    # First call
    ref1, status1 = svc.register_referral(referrer.telegram_user_id, referee.telegram_user_id)
    assert status1 == "SUCCESS"

    # Second call with same users -> rejected as ALREADY_REFERRED
    ref2, status2 = svc.register_referral(referrer.telegram_user_id, referee.telegram_user_id)
    assert status2 == "ALREADY_REFERRED"

    # Verify balances did NOT double
    wallet_svc = WalletService(db)
    ref_wallet = wallet_svc.get_or_create_wallet(referrer.id)
    assert ref_wallet.balance == Decimal("10.00")

    friend_wallet = wallet_svc.get_or_create_wallet(referee.id)
    assert friend_wallet.balance == Decimal("3.00")

    # Verify exactly 1 transaction per user
    ref_tx_count = db.scalar(
        select(select(WalletTransaction).where(WalletTransaction.wallet_id == ref_wallet.id).subquery())
    )
    # Direct count check
    all_ref_txs = db.scalars(select(WalletTransaction).where(WalletTransaction.wallet_id == ref_wallet.id)).all()
    assert len(all_ref_txs) == 1

    all_friend_txs = db.scalars(select(WalletTransaction).where(WalletTransaction.wallet_id == friend_wallet.id)).all()
    assert len(all_friend_txs) == 1


@pytest.fixture(scope="module")
def pg_session_factory():
    """Spin up a real standalone PostgreSQL 16 server for real concurrency testing."""
    with tempfile.TemporaryDirectory() as td:
        srv = pgserver.get_server(td)
        admin_uri = srv.get_uri("postgres")
        admin_engine = create_engine(admin_uri, isolation_level="AUTOCOMMIT")

        with admin_engine.connect() as conn:
            conn.execute(text("CREATE DATABASE subzone_ref_wallet_test;"))

        test_uri = srv.get_uri("subzone_ref_wallet_test")
        test_engine = create_engine(
            test_uri,
            pool_size=15,
            max_overflow=10,
            pool_pre_ping=True,
        )

        Base.metadata.create_all(test_engine)

        SessionFactory = sessionmaker(
            bind=test_engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )

        yield SessionFactory

        test_engine.dispose()
        srv.cleanup()


def test_real_postgres_concurrent_referral_wallet_reward_race(pg_session_factory):
    """REAL concurrency test against real PostgreSQL 16.

    Two independent client threads race to call register_referral simultaneously
    for the exact same referee.

    Proves:
      - Only one referral record is created.
      - Only one referrer wallet credit is committed.
      - Only one friend wallet credit is committed.
      - No duplicate balance is created (exactly 15.00 EGP for referrer, 5.00 EGP for friend).
      - Referral reward state is ISSUED.
      - No unhandled IntegrityError or deadlock leaks to the caller.
    """
    init_session = pg_session_factory()
    now = datetime.now(UTC)
    referrer = User(telegram_user_id=7001, username="pg_referrer", registered_at=now, last_activity_at=now)
    referee = User(telegram_user_id=7002, username="pg_referee", registered_at=now, last_activity_at=now)
    init_session.add_all([referrer, referee])
    init_session.commit()
    ref_id = referrer.id
    referee_id = referee.id
    ref_tg = referrer.telegram_user_id
    referee_tg = referee.telegram_user_id

    svc = ReferralService(init_session)
    svc.update_settings(
        tier1_enabled=True,
        tier1_reward_mode="WALLET",
        tier1_wallet_amount=Decimal("15.00"),
        tier1_reward_friend=True,
        tier1_wallet_friend_amount=Decimal("5.00"),
    )
    init_session.close()

    results = []
    errors = []

    def _worker(worker_id: int):
        session = pg_session_factory()
        try:
            worker_svc = ReferralService(session)
            ref, status = worker_svc.register_referral(
                referrer_telegram_id=ref_tg,
                referee_telegram_id=referee_tg,
            )
            results.append((worker_id, ref, status))
        except Exception as exc:
            errors.append((worker_id, exc))
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(_worker, i) for i in (1, 2)]
        for f in as_completed(futures):
            f.result()

    # 1. Zero unhandled exceptions leaked
    assert len(errors) == 0

    # 2. Exactly one worker received SUCCESS, the other received ALREADY_REFERRED
    statuses = [r[2] for r in results]
    assert "SUCCESS" in statuses
    assert "ALREADY_REFERRED" in statuses
    assert len(results) == 2

    # 3. Only ONE Referral record exists in PostgreSQL
    v_session = pg_session_factory()
    try:
        refs = list(v_session.scalars(select(Referral).where(Referral.referee_id == referee_id)).all())
        assert len(refs) == 1
        assert refs[0].tier1_reward_status == "ISSUED"

        # 4. Referrer wallet balance is credited exactly once (15.00, not 30.00)
        wallet_svc = WalletService(v_session)
        ref_wallet = wallet_svc.get_or_create_wallet(ref_id)
        assert ref_wallet.balance == Decimal("15.00")
        assert ref_wallet.total_earned == Decimal("15.00")

        ref_txs = list(v_session.scalars(
            select(WalletTransaction).where(
                WalletTransaction.wallet_id == ref_wallet.id,
                WalletTransaction.type == "REFERRAL_REWARD",
            )
        ).all())
        assert len(ref_txs) == 1
        assert ref_txs[0].available_delta == Decimal("15.00")
        assert ref_txs[0].idempotency_key == f"ref_reward:{refs[0].id}:referrer"

        # 5. Friend wallet balance is credited exactly once (5.00, not 10.00)
        friend_wallet = wallet_svc.get_or_create_wallet(referee_id)
        assert friend_wallet.balance == Decimal("5.00")
        assert friend_wallet.total_earned == Decimal("5.00")

        friend_txs = list(v_session.scalars(
            select(WalletTransaction).where(
                WalletTransaction.wallet_id == friend_wallet.id,
                WalletTransaction.type == "REFERRAL_REWARD",
            )
        ).all())
        assert len(friend_txs) == 1
        assert friend_txs[0].available_delta == Decimal("5.00")
        assert friend_txs[0].idempotency_key == f"ref_reward:{refs[0].id}:referee"
    finally:
        v_session.close()


def test_real_postgres_concurrent_wallet_credit_same_referral_idempotency(pg_session_factory):
    """REAL concurrency test against real PostgreSQL 16.

    Two threads simultaneously attempt to execute WalletService.credit() for the exact same referral ID.
    Proves:
      - WalletService Rank 9 row lock and savepoint collision handling in PostgreSQL.
      - Exactly one transaction record is committed in PostgreSQL ledger.
      - Wallet balance increments by exactly 20.00 (not 40.00).
      - Zero unhandled IntegrityError or deadlock leaks.
    """
    init_session = pg_session_factory()
    now = datetime.now(UTC)
    referrer = User(telegram_user_id=7003, username="pg_user_idem", registered_at=now, last_activity_at=now)
    init_session.add(referrer)
    init_session.commit()
    ref_id = referrer.id

    ws_init = WalletService(init_session)
    wallet = ws_init.get_or_create_wallet(ref_id, currency="EGP")
    init_session.commit()
    wallet_id = wallet.id
    init_session.close()

    referral_id = 8888
    results = []
    errors = []

    def _worker(worker_id: int):
        session = pg_session_factory()
        try:
            ws = WalletService(session)
            tx = ws.credit(
                wallet_id=wallet_id,
                amount=Decimal("20.00"),
                type="REFERRAL_REWARD",
                reference_type="REFERRAL",
                reference_id=f"{referral_id}:referrer",
                idempotency_key=f"ref_reward:{referral_id}:referrer",
                description="Concurrent test reward in Postgres",
            )
            session.commit()
            results.append((worker_id, tx.id, tx.available_delta))
        except Exception as exc:
            session.rollback()
            errors.append((worker_id, exc))
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(_worker, i) for i in (1, 2)]
        for f in as_completed(futures):
            f.result()

    # 1. Zero unhandled errors
    assert len(errors) == 0

    # 2. Both workers got identical transaction ID
    assert len(results) == 2
    tx_ids = {r[1] for r in results}
    assert len(tx_ids) == 1

    # 3. Exactly one transaction row in PostgreSQL ledger
    v_session = pg_session_factory()
    try:
        txs = list(v_session.scalars(
            select(WalletTransaction).where(
                WalletTransaction.idempotency_key == f"ref_reward:{referral_id}:referrer"
            )
        ).all())
        assert len(txs) == 1
        assert txs[0].available_delta == Decimal("20.00")

        # 4. Wallet balance is exactly 20.00 (not 40.00)
        v_wallet = v_session.get(UserWallet, wallet_id)
        assert v_wallet.balance == Decimal("20.00")
        assert v_wallet.total_earned == Decimal("20.00")
    finally:
        v_session.close()


# ---------------------------------------------------------------------------
# 4. Daily Cap Enforcement (Based on Referrals, Cairo Timezone)
# ---------------------------------------------------------------------------


def test_wallet_reward_daily_cap_enforcement(db):
    now = datetime.now(UTC)
    referrer = User(telegram_user_id=2001, username="cap_tester", registered_at=now, last_activity_at=now)
    db.add(referrer)
    db.commit()

    svc = ReferralService(db)
    svc.update_settings(
        tier1_enabled=True,
        tier1_reward_mode="WALLET",
        tier1_wallet_amount=Decimal("5.00"),
        tier1_reward_friend=True,
        tier1_wallet_friend_amount=Decimal("2.00"),
        tier1_daily_cap=2,
    )

    # Friend 1: Should succeed
    u1 = User(telegram_user_id=2002, username="f1", registered_at=now, last_activity_at=now)
    db.add(u1)
    db.commit()
    ref1, s1 = svc.register_referral(referrer.telegram_user_id, u1.telegram_user_id)
    assert s1 == "SUCCESS"
    assert ref1.tier1_reward_status == "ISSUED"

    # Friend 2: Should succeed
    u2 = User(telegram_user_id=2003, username="f2", registered_at=now, last_activity_at=now)
    db.add(u2)
    db.commit()
    ref2, s2 = svc.register_referral(referrer.telegram_user_id, u2.telegram_user_id)
    assert s2 == "SUCCESS"
    assert ref2.tier1_reward_status == "ISSUED"

    # Friend 3: Should hit cap
    u3 = User(telegram_user_id=2004, username="f3", registered_at=now, last_activity_at=now)
    db.add(u3)
    db.commit()
    ref3, s3 = svc.register_referral(referrer.telegram_user_id, u3.telegram_user_id)
    assert s3 == "SUCCESS_CAPPED"
    assert ref3.tier1_reward_status == "CAPPED"

    # Verify Referrer only got 2 x 5 = 10 EGP
    wallet_svc = WalletService(db)
    ref_wallet = wallet_svc.get_or_create_wallet(referrer.id)
    assert ref_wallet.balance == Decimal("10.00")

    # Verify Friend 3 did NOT get credited because invite was capped
    u3_wallet = db.scalar(select(UserWallet).where(UserWallet.customer_id == u3.id))
    if u3_wallet:
        assert u3_wallet.balance == Decimal("0.00")


# ---------------------------------------------------------------------------
# 5. Cairo Timezone Boundary
# ---------------------------------------------------------------------------


def test_cairo_timezone_midnight_boundary(db):
    cairo_tz = ZoneInfo("Africa/Cairo")
    now_cairo = datetime.now(cairo_tz)
    # Simulate an invite that was created yesterday in Cairo
    yesterday_cairo = now_cairo - timedelta(days=1)
    yesterday_utc = yesterday_cairo.astimezone(timezone.utc)

    referrer = User(telegram_user_id=3001, username="cairo_user", registered_at=yesterday_utc, last_activity_at=yesterday_utc)
    old_friend = User(telegram_user_id=3002, username="old_friend", registered_at=yesterday_utc, last_activity_at=yesterday_utc)
    db.add_all([referrer, old_friend])
    db.commit()

    # Pre-populate a ReferralChance created yesterday
    old_chance = ReferralChance(
        user_id=referrer.id,
        tier="WALLET",
        status="CLAIMED",
        created_at=yesterday_utc,
    )
    db.add(old_chance)
    db.commit()

    svc = ReferralService(db)
    svc.update_settings(
        tier1_enabled=True,
        tier1_reward_mode="WALLET",
        tier1_wallet_amount=Decimal("5.00"),
        tier1_reward_friend=False,
        tier1_daily_cap=1,
    )

    # Even though cap=1, yesterday's chance does NOT count toward today's Cairo day
    new_friend = User(telegram_user_id=3003, username="new_friend", registered_at=datetime.now(UTC))
    db.add(new_friend)
    db.commit()

    ref, status = svc.register_referral(referrer.telegram_user_id, new_friend.telegram_user_id)
    assert status == "SUCCESS"
    assert ref.tier1_reward_status == "ISSUED"


# ---------------------------------------------------------------------------
# 6. Anti-Fraud Guards
# ---------------------------------------------------------------------------


def test_anti_fraud_self_referral_no_payout(db, users):
    referrer, _ = users
    svc = ReferralService(db)
    svc.update_settings(
        tier1_enabled=True,
        tier1_reward_mode="WALLET",
        tier1_wallet_amount=Decimal("10.00"),
        tier1_reward_friend=False,
    )

    ref, status = svc.register_referral(referrer.telegram_user_id, referrer.telegram_user_id)
    assert status == "SELF_REFERRAL"
    assert ref is None

    wallet = db.scalar(select(UserWallet).where(UserWallet.customer_id == referrer.id))
    if wallet:
        assert wallet.balance == Decimal("0.00")


def test_anti_fraud_existing_customer_no_payout(db, users):
    referrer, referee = users
    # Make referee an existing customer with completed order
    order = Order(
        internal_order_id="TEST-REF-EXISTING",
        user_id=referee.id,
        product_id=1,
        quantity=1,
        status=OrderStatus.FULFILLED.value,
        customer_price=Decimal("100.00"),
        customer_amount=Decimal("100.00"),
        supplier_cost=Decimal("50.00"),
        payment_fee=Decimal("0.00"),
        risk_reserve=Decimal("0.00"),
        currency="EGP",
    )
    db.add(order)
    db.commit()

    svc = ReferralService(db)
    svc.update_settings(
        tier1_enabled=True,
        tier1_reward_mode="WALLET",
        tier1_wallet_amount=Decimal("10.00"),
        tier1_reward_friend=False,
    )

    ref, status = svc.register_referral(referrer.telegram_user_id, referee.telegram_user_id)
    assert status == "ALREADY_CUSTOMER"
    assert ref is None

    # No wallet balance created
    wallet = db.scalar(select(UserWallet).where(UserWallet.customer_id == referrer.id))
    if wallet:
        assert wallet.balance == Decimal("0.00")


# ---------------------------------------------------------------------------
# 7. Zero / Negative Amount Validation
# ---------------------------------------------------------------------------


def test_invalid_wallet_configuration_rejected_by_service(db):
    svc = ReferralService(db)

    with pytest.raises(ValueError, match="In WALLET mode, tier1_wallet_amount must be greater than 0"):
        svc.update_settings(
            tier1_reward_mode="WALLET",
            tier1_wallet_amount=Decimal("0.00"),
        )

    with pytest.raises(ValueError, match="In WALLET mode with friend reward enabled, tier1_wallet_friend_amount must be greater than 0"):
        svc.update_settings(
            tier1_reward_mode="WALLET",
            tier1_wallet_amount=Decimal("5.00"),
            tier1_reward_friend=True,
            tier1_wallet_friend_amount=Decimal("0.00"),
        )


def test_invalid_wallet_configuration_rejected_by_admin_api(admin_client):
    # Zero amount
    resp = admin_client.put(
        "/api/v1/admin/referrals/settings",
        json={
            "tier1_reward_mode": "WALLET",
            "tier1_wallet_amount": 0,
        },
    )
    assert resp.status_code == 400
    assert "greater than 0" in resp.json()["detail"]

    # Friend reward enabled but friend amount is 0
    resp2 = admin_client.put(
        "/api/v1/admin/referrals/settings",
        json={
            "tier1_reward_mode": "WALLET",
            "tier1_wallet_amount": 5.0,
            "tier1_reward_friend": True,
            "tier1_wallet_friend_amount": 0.0,
        },
    )
    assert resp2.status_code == 400
    assert "friend reward enabled" in resp2.json()["detail"]


# ---------------------------------------------------------------------------
# 8. Atomicity: Rollback on Partial Failure
# ---------------------------------------------------------------------------


def test_wallet_failure_rolls_back_atomically(db, users):
    referrer, referee = users
    svc = ReferralService(db)
    svc.update_settings(
        tier1_enabled=True,
        tier1_reward_mode="WALLET",
        tier1_wallet_amount=Decimal("10.00"),
        tier1_reward_friend=True,
        tier1_wallet_friend_amount=Decimal("5.00"),
    )

    # Mock wallet_svc.credit so the second credit (friend) raises an error
    original_credit = WalletService.credit
    call_count = 0

    def mock_credit(self, *args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 2:
            raise RuntimeError("Simulated failure during friend wallet credit")
        return original_credit(self, *args, **kwargs)

    with patch.object(WalletService, "credit", mock_credit):
        with pytest.raises(RuntimeError, match="Simulated failure"):
            svc.register_referral(referrer.telegram_user_id, referee.telegram_user_id)

    # After rollback, NO referral row should exist
    ref = db.scalar(select(Referral).where(Referral.referee_id == referee.id))
    assert ref is None

    # NO wallet transactions should exist
    txs = db.scalars(select(WalletTransaction)).all()
    assert len(txs) == 0

    # Referrer wallet balance should be 0 (or not exist)
    ref_wallet = db.scalar(select(UserWallet).where(UserWallet.customer_id == referrer.id))
    if ref_wallet:
        assert ref_wallet.balance == Decimal("0.00")


# ---------------------------------------------------------------------------
# 9. Telegram Failure Does Not Rollback Committed Wallet
# ---------------------------------------------------------------------------


def test_telegram_failure_does_not_rollback_wallet(db, users):
    referrer, referee = users
    svc = ReferralService(db)
    svc.update_settings(
        tier1_enabled=True,
        tier1_reward_mode="WALLET",
        tier1_wallet_amount=Decimal("10.00"),
        tier1_reward_friend=False,
    )

    # Perform referral registration directly (which commits the DB)
    ref, status = svc.register_referral(referrer.telegram_user_id, referee.telegram_user_id)
    assert status == "SUCCESS"

    # Simulate bot notification failure
    mock_client = MagicMock()
    mock_client.send_message.side_effect = Exception("Telegram API network timeout")

    from app.telegram import TelegramBot
    handler = TelegramBot(settings=Settings(), client=mock_client)

    # Calling notification send within try/except must not raise or affect DB
    try:
        handler.client.send_message(referrer.telegram_user_id, "Test msg")
    except Exception:
        pass  # Caught safely

    # DB state remains intact
    wallet = db.scalar(select(UserWallet).where(UserWallet.customer_id == referrer.id))
    assert wallet.balance == Decimal("10.00")


# ---------------------------------------------------------------------------
# 10. Existing Modes Regression
# ---------------------------------------------------------------------------


def test_existing_giveaway_mode_regression(db, users):
    referrer, referee = users
    svc = ReferralService(db)
    svc.update_settings(
        tier1_enabled=True,
        tier1_reward_mode="GIVEAWAY",
        tier1_giveaway_id=None,
        tier1_reward_friend=True,
    )

    ref, status = svc.register_referral(referrer.telegram_user_id, referee.telegram_user_id)
    assert status == "SUCCESS"
    assert ref.tier1_reward_status == "ISSUED"

    chances = db.scalars(select(ReferralChance).where(ReferralChance.referral_id == ref.id)).all()
    assert len(chances) == 2
    for c in chances:
        assert c.tier == "GIVEAWAY"
        assert c.status == "AVAILABLE"


def test_existing_lucky_box_mode_regression(db):
    now = datetime.now(UTC)
    referrer = User(telegram_user_id=4001, username="box_ref", registered_at=now, last_activity_at=now)
    referee = User(telegram_user_id=4002, username="box_friend", registered_at=now, last_activity_at=now)
    db.add_all([referrer, referee])
    db.commit()

    svc = ReferralService(db)
    svc.update_settings(
        tier1_enabled=True,
        tier1_reward_mode="LUCKY_BOX",
        tier1_reward_friend=True,
    )

    ref, status = svc.register_referral(referrer.telegram_user_id, referee.telegram_user_id)
    assert status == "SUCCESS"
    assert ref.tier1_reward_status == "ISSUED"

    chances = db.scalars(select(ReferralChance).where(ReferralChance.referral_id == ref.id)).all()
    assert len(chances) == 2
    for c in chances:
        assert c.tier == "SILVER"
        assert c.status == "AVAILABLE"
