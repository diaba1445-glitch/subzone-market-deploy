"""tests/test_luck_api_postgres_concurrency.py

PostgreSQL 16 Live Concurrency, Pre-Query Race, and Migration 0034 Test Suite.
Validates Luck Event Customer Integration (Wallet Economy v2.7 — Phase 4):

Test Categories:
  1. Migration 0034 Roundtrip on PostgreSQL 16 (upgrade head -> downgrade -1 -> upgrade head).
  2. Pre-Query Race Condition & Phase A Replay (Deterministic 2-Worker Race):
     - Worker 2 executes un-locked pre-query -> NOT FOUND
     - Worker 1 executes full play() -> commits attempt, ticket burn, wallet credit, notification
     - Worker 2 resumes -> calls play() -> Phase A under lock catches committed attempt
     - Notification enqueue catches idempotency collision -> absorbed safely
     - Verifies:
       * Exactly 1 LuckEventAttempt row
       * Exactly 1 CustomerTicket burn row
       * Exactly 1 WalletTransaction credit row
       * Exactly 1 NotificationDelivery row
       * Exact ledger invariant reconciliation
       * Zero IntegrityError / AttemptConflictError leaks
  3. Concurrent Notification Delivery Claim:
     - Atomic conditional claim ensures exactly one worker delivers pending notification.
"""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import os
import tempfile
import threading
import uuid
from unittest.mock import MagicMock

import pgserver
import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from alembic.config import Config
from alembic import command

from app.config import get_settings
from app.db import Base
from app.models import (
    CustomerTicket,
    CustomerTicketBalance,
    LuckEvent,
    LuckEventAttempt,
    NotificationDelivery,
    User,
    UserWallet,
    WalletTransaction,
)
from app.services.luck_notifications import (
    enqueue_luck_win_notification,
    deliver_pending_luck_notifications,
)
from app.services.luck_service import LuckEventService
from app.services.ticket_service import TicketService
from app.services.wallet_service import WalletService
from scripts.widen_alembic_version import _ensure_version_table_wide


@pytest.fixture(scope="module")
def pg_server_and_factory():
    """Spin up a real standalone PostgreSQL 16 server with tables and triggers."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        srv = pgserver.get_server(td)
        admin_uri = srv.get_uri("postgres")
        admin_engine = create_engine(admin_uri, isolation_level="AUTOCOMMIT")

        db_name = "subzone_phase4_concurrency_test"
        with admin_engine.connect() as conn:
            conn.execute(text(f"CREATE DATABASE {db_name};"))

        test_uri = srv.get_uri(db_name)
        test_engine = create_engine(
            test_uri,
            pool_size=20,
            max_overflow=10,
            pool_pre_ping=True,
        )

        Base.metadata.create_all(test_engine)

        # Apply Layer 4 immutability triggers
        with test_engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE OR REPLACE FUNCTION prevent_wallet_ledger_mutation()
                    RETURNS TRIGGER AS $$
                    BEGIN
                        RAISE EXCEPTION 'PERMISSION DENIED: wallet_transactions is immutable'
                        USING ERRCODE = '23506';
                    END;
                    $$ LANGUAGE plpgsql;

                    DROP TRIGGER IF EXISTS trg_wallet_transactions_immutable ON wallet_transactions;
                    CREATE TRIGGER trg_wallet_transactions_immutable
                    BEFORE UPDATE OR DELETE ON wallet_transactions
                    FOR EACH ROW
                    EXECUTE FUNCTION prevent_wallet_ledger_mutation();

                    CREATE OR REPLACE FUNCTION prevent_customer_tickets_mutation()
                    RETURNS TRIGGER AS $$
                    BEGIN
                        RAISE EXCEPTION 'PERMISSION DENIED: customer_tickets is immutable'
                        USING ERRCODE = '23506';
                    END;
                    $$ LANGUAGE plpgsql;

                    DROP TRIGGER IF EXISTS trg_customer_tickets_immutable ON customer_tickets;
                    CREATE TRIGGER trg_customer_tickets_immutable
                    BEFORE UPDATE OR DELETE ON customer_tickets
                    FOR EACH ROW
                    EXECUTE FUNCTION prevent_customer_tickets_mutation();
                    """
                )
            )

        factory = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
        yield srv, test_uri, test_engine, factory


def test_migration_0034_postgres_roundtrip(pg_server_and_factory):
    """Verify Alembic migration 0034 upgrade, downgrade, and re-upgrade on PostgreSQL 16."""
    srv, test_uri, test_engine, factory = pg_server_and_factory

    # Create a separate database for clean migration testing
    admin_uri = srv.get_uri("postgres")
    admin_engine = create_engine(admin_uri, isolation_level="AUTOCOMMIT")
    mig_db_name = "subzone_mig_0034_test"
    with admin_engine.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {mig_db_name};"))
        conn.execute(text(f"CREATE DATABASE {mig_db_name};"))

    mig_uri = srv.get_uri(mig_db_name)
    mig_engine = create_engine(mig_uri)

    # Pre-widen alembic_version table as per repository deployment standard
    with mig_engine.connect() as conn:
        _ensure_version_table_wide(conn, "postgresql")

    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", mig_uri)

    old_env_db = os.environ.get("DATABASE_URL")
    try:
        os.environ["DATABASE_URL"] = mig_uri
        get_settings.cache_clear()

        # Upgrade to 0034 (includes 0034)
        command.upgrade(alembic_cfg, "0034_luck_event_notifications_index")

        with mig_engine.connect() as conn:
            indexes = conn.execute(
                text(
                    """
                    SELECT indexname FROM pg_indexes
                    WHERE tablename = 'notification_deliveries'
                    AND indexname = 'ix_notification_deliveries_status_type';
                    """
                )
            ).fetchall()
            assert len(indexes) == 1, "Expected ix_notification_deliveries_status_type to exist after upgrade 0034"

        # Downgrade 1 revision (reverts 0034 to 0033)
        command.downgrade(alembic_cfg, "-1")

        with mig_engine.connect() as conn:
            indexes_after_down = conn.execute(
                text(
                    """
                    SELECT indexname FROM pg_indexes
                    WHERE tablename = 'notification_deliveries'
                    AND indexname = 'ix_notification_deliveries_status_type';
                    """
                )
            ).fetchall()
            assert len(indexes_after_down) == 0, "Expected ix_notification_deliveries_status_type to be dropped on downgrade -1"

        # Re-upgrade to 0034
        command.upgrade(alembic_cfg, "0034_luck_event_notifications_index")

        with mig_engine.connect() as conn:
            indexes_reup = conn.execute(
                text(
                    """
                    SELECT indexname FROM pg_indexes
                    WHERE tablename = 'notification_deliveries'
                    AND indexname = 'ix_notification_deliveries_status_type';
                    """
                )
            ).fetchall()
            assert len(indexes_reup) == 1, "Expected ix_notification_deliveries_status_type to exist after re-upgrade head"
    finally:
        if old_env_db is not None:
            os.environ["DATABASE_URL"] = old_env_db
        else:
            os.environ.pop("DATABASE_URL", None)
        get_settings.cache_clear()


def test_luck_play_prequery_race_phase_a_replay(pg_server_and_factory):
    """Deterministic PostgreSQL 16 concurrency test for the un-locked pre-query race.

    Race sequence:
    1. Worker 2 issues pre-query SELECT -> NOT FOUND (attempt_id does not exist).
    2. Worker 1 then invokes LuckEventService.play() -> commits attempt, ticket burn, wallet credit, notification.
    3. Worker 2 unblocks, proceeds past rate-limiting, and invokes LuckEventService.play().
    4. Phase A under luck_events lock detects the committed attempt from Worker 1.
    5. Phase A validates attempt matches customer + event, returns the original immutable attempt.
    6. Notification enqueue safely absorbs uq_notification_idempotency_key collision.
    7. Both workers receive identical results.
    8. Exactly one financial effect occurred across the entire ledger.
    """
    srv, test_uri, test_engine, factory = pg_server_and_factory

    user_id = 901
    telegram_user_id = 90001
    event_id = 901
    event_name = "Postgres Race Event"
    currency = "EGP"
    ticket_cost = 10
    prize_amount = Decimal("250.00")

    # Setup test event and customer
    setup_session = factory()
    user = User(
        id=user_id,
        telegram_user_id=telegram_user_id,
        username="race_winner",
        first_name="RaceWinner",
    )
    setup_session.add(user)

    event = LuckEvent(
        id=event_id,
        name=event_name,
        status="ACTIVE",
        ticket_cost=ticket_cost,
        prize_amount=prize_amount,
        currency=currency,
        win_probability_basis_points=10000,  # 100% win for test determinism
        budget_cap=Decimal("2500.00"),
        distributed_budget=Decimal("0.00"),
        winners_count=0,
        starts_at=datetime.now(UTC) - timedelta(days=1),
        ends_at=datetime.now(UTC) + timedelta(days=1),
    )
    setup_session.add(event)
    setup_session.commit()

    # Credit tickets
    ticket_svc = TicketService(setup_session)
    ticket_svc.earn_tickets(user_id, 100, "TEST_SEED", "race_init")
    setup_session.commit()
    setup_session.close()

    attempt_id = str(uuid.uuid4())

    w2_prequery_done = threading.Event()
    w1_committed = threading.Event()

    w1_result: dict = {}
    w2_result: dict = {}

    def worker_1():
        """Worker 1 waits for Worker 2 to complete pre-query, then executes play & commits."""
        session = factory()
        try:
            # Wait until Worker 2 has verified attempt_id is NOT FOUND in DB
            w2_prequery_done.wait(timeout=10.0)

            # Pre-query check
            pre = session.execute(
                select(LuckEventAttempt).where(LuckEventAttempt.attempt_id == attempt_id)
            ).scalar_one_or_none()
            assert pre is None

            # Execute Phase 3 play
            luck_svc = LuckEventService(session)
            play_res = luck_svc.play(user_id, event_id, attempt_id)

            # Notification enqueue if win
            if play_res.is_win:
                customer = session.get(User, user_id)
                enqueue_luck_win_notification(
                    db=session,
                    attempt=play_res,
                    customer=customer,
                )

            # Single commit at the API boundary
            session.commit()

            w1_result["success"] = True
            w1_result["attempt_id"] = play_res.attempt_id
            w1_result["is_win"] = play_res.is_win
            w1_result["prize_amount"] = play_res.prize_credited
            w1_result["user_tickets_spent"] = play_res.tickets_burned
        except Exception as exc:
            session.rollback()
            w1_result["error"] = exc
        finally:
            session.close()
            w1_committed.set()

    def worker_2():
        """Worker 2 checks pre-query (NOT FOUND), waits for Worker 1 commit, then plays."""
        session = factory()
        try:
            # 1. Un-locked pre-query: MUST BE NOT FOUND
            pre = session.execute(
                select(LuckEventAttempt).where(LuckEventAttempt.attempt_id == attempt_id)
            ).scalar_one_or_none()
            assert pre is None, "Worker 2 must see NOT FOUND in pre-query"

            # Signal that pre-query finished with NOT FOUND
            w2_prequery_done.set()

            # Wait for Worker 1 to commit the attempt
            w1_committed.wait(timeout=10.0)

            # 2. Worker 2 now proceeds as if rate-limiting passed, and calls play()
            luck_svc = LuckEventService(session)
            play_res = luck_svc.play(user_id, event_id, attempt_id)

            # 3. Notification enqueue (must absorb idempotency collision safely)
            if play_res.is_win:
                customer = session.get(User, user_id)
                enqueue_luck_win_notification(
                    db=session,
                    attempt=play_res,
                    customer=customer,
                )

            # Commit at API boundary
            session.commit()

            w2_result["success"] = True
            w2_result["attempt_id"] = play_res.attempt_id
            w2_result["is_win"] = play_res.is_win
            w2_result["prize_amount"] = play_res.prize_credited
            w2_result["user_tickets_spent"] = play_res.tickets_burned
        except Exception as exc:
            session.rollback()
            w2_result["error"] = exc
        finally:
            session.close()

    t1 = threading.Thread(target=worker_1, name="Worker1")
    t2 = threading.Thread(target=worker_2, name="Worker2")

    t1.start()
    t2.start()

    t1.join(timeout=15.0)
    t2.join(timeout=15.0)

    # Verify neither thread raised an exception
    assert "error" not in w1_result, f"Worker 1 failed: {w1_result.get('error')}"
    assert "error" not in w2_result, f"Worker 2 failed: {w2_result.get('error')}"
    assert w1_result.get("success") is True
    assert w2_result.get("success") is True

    # Both workers must receive identical immutable replay results
    assert w1_result["attempt_id"] == w2_result["attempt_id"] == attempt_id
    assert w1_result["is_win"] == w2_result["is_win"] is True
    assert w1_result["prize_amount"] == w2_result["prize_amount"] == prize_amount
    assert w1_result["user_tickets_spent"] == w2_result["user_tickets_spent"] == ticket_cost

    # Verification in fresh session
    verify_session = factory()
    try:
        # 1. Exactly one LuckEventAttempt
        attempts = verify_session.execute(
            select(LuckEventAttempt).where(LuckEventAttempt.attempt_id == attempt_id)
        ).scalars().all()
        assert len(attempts) == 1

        # 2. Exactly one CustomerTicket burn row
        ticket_burns = verify_session.execute(
            select(CustomerTicket).where(
                CustomerTicket.source_id == attempt_id,
                CustomerTicket.source_type == "LUCK_EVENT_BURN",
            )
        ).scalars().all()
        assert len(ticket_burns) == 1
        assert ticket_burns[0].delta == -ticket_cost

        # Ticket balance correctly decremented by ticket_cost (100 -> 90)
        bal = verify_session.execute(
            select(CustomerTicketBalance).where(CustomerTicketBalance.customer_id == user_id)
        ).scalar_one()
        assert bal.available_tickets == 90
        assert bal.total_spent_tickets == ticket_cost

        # 3. Exactly one WalletTransaction credit row
        wallet_txs = verify_session.execute(
            select(WalletTransaction).where(
                WalletTransaction.reference_id == attempt_id,
                WalletTransaction.reference_type == "LUCK_EVENT",
            )
        ).scalars().all()
        assert len(wallet_txs) == 1
        assert wallet_txs[0].available_delta == prize_amount

        # Wallet balance correctly credited with 250 EGP
        wallet = verify_session.execute(
            select(UserWallet).where(UserWallet.customer_id == user_id, UserWallet.currency == currency)
        ).scalar_one()
        assert wallet.balance == prize_amount
        assert wallet.total_earned == prize_amount

        # 4. Exactly one NotificationDelivery row
        notifications = verify_session.execute(
            select(NotificationDelivery).where(
                NotificationDelivery.idempotency_key == f"luck_win:{attempt_id}"
            )
        ).scalars().all()
        assert len(notifications) == 1
        assert notifications[0].status == "PENDING"
        assert notifications[0].notification_type == "LUCK_EVENT_WIN"

        # 5. LuckEvent counters incremented exactly once
        ev = verify_session.execute(
            select(LuckEvent).where(LuckEvent.id == event_id)
        ).scalar_one()
        assert ev.distributed_budget == prize_amount
        assert ev.winners_count == 1
    finally:
        verify_session.close()


def test_concurrent_luck_notification_claim_postgres(pg_server_and_factory):
    """Verify atomic conditional claim for notification delivery under PostgreSQL 16 concurrency.

    When multiple workers run concurrently, only one worker transitions PENDING -> SENDING.
    The other worker receives 0 claimed rows, preventing duplicate Telegram notifications.
    """
    srv, test_uri, test_engine, factory = pg_server_and_factory

    session = factory()
    session.execute(text("DELETE FROM notification_deliveries;"))
    session.commit()

    notif = NotificationDelivery(
        channel="telegram",
        recipient="90001",
        notification_type="LUCK_EVENT_WIN",
        idempotency_key=f"luck_win:{uuid.uuid4()}",
        status="PENDING",
        attempts=0,
        payload={"message": "You won 100 EGP!"},
    )
    session.add(notif)
    session.commit()
    notif_id = notif.id
    session.close()

    mock_sender = MagicMock()
    mock_sender.send_message.return_value = True

    settings = MagicMock()
    settings.purchase_notification_sending_stale_seconds = 120

    results = []

    def worker_deliver():
        s = factory()
        try:
            delivered = asyncio.run(deliver_pending_luck_notifications(s, mock_sender, settings))
            results.append(delivered)
        finally:
            s.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        futs = [executor.submit(worker_deliver), executor.submit(worker_deliver)]
        for f in futs:
            f.result()

    # Across both workers, exactly 1 notification was delivered
    assert sum(results) == 1
    assert mock_sender.send_message.call_count == 1

    # Verify record in DB is SENT
    s_verify = factory()
    try:
        updated = s_verify.execute(
            select(NotificationDelivery).where(NotificationDelivery.id == notif_id)
        ).scalar_one()
        assert updated.status == "SENT"
        assert updated.attempts == 1
    finally:
        s_verify.close()


def test_end_to_end_concurrent_plays_postgres(pg_server_and_factory):
    """Verify concurrent plays from 5 distinct customers competing for limited event budget.

    Budget cap is 300 EGP, prize is 100 EGP. Exactly 3 plays can win before budget exhaustion.
    Remaining plays must fail with LuckEventExhaustedError without corrupting counters.
    """
    srv, test_uri, test_engine, factory = pg_server_and_factory

    setup_session = factory()
    event_id = 999
    event = LuckEvent(
        id=event_id,
        name="Limited Budget Concurrency Event",
        status="ACTIVE",
        ticket_cost=5,
        prize_amount=Decimal("100.00"),
        currency="EGP",
        win_probability_basis_points=10000,  # 100% win rate
        budget_cap=Decimal("300.00"),
        distributed_budget=Decimal("0.00"),
        winners_count=0,
        starts_at=datetime.now(UTC) - timedelta(days=1),
        ends_at=datetime.now(UTC) + timedelta(days=1),
    )
    setup_session.add(event)

    customer_ids = [801, 802, 803, 804, 805]
    for cid in customer_ids:
        u = User(id=cid, telegram_user_id=80000 + cid, username=f"cust_{cid}", first_name=f"Customer{cid}")
        setup_session.add(u)
    setup_session.commit()

    ticket_svc = TicketService(setup_session)
    for cid in customer_ids:
        ticket_svc.earn_tickets(cid, 20, "SEED", f"init_{cid}")
    setup_session.commit()
    setup_session.close()

    results = {}
    from app.services.luck_service import LuckEventExhaustedError

    def play_worker(cid: int):
        s = factory()
        attempt_id = str(uuid.uuid4())
        try:
            luck_svc = LuckEventService(s)
            res = luck_svc.play(cid, event_id, attempt_id)
            if res.is_win:
                cust = s.get(User, cid)
                enqueue_luck_win_notification(s, res, cust)
            s.commit()
            results[cid] = ("SUCCESS", res.is_win)
        except LuckEventExhaustedError:
            s.rollback()
            results[cid] = ("EXHAUSTED", None)
        except Exception as exc:
            s.rollback()
            results[cid] = ("ERROR", str(exc))
        finally:
            s.close()

    with ThreadPoolExecutor(max_workers=5) as executor:
        futs = [executor.submit(play_worker, cid) for cid in customer_ids]
        for f in futs:
            f.result()

    successes = [cid for cid, (status, is_win) in results.items() if status == "SUCCESS"]
    exhausted = [cid for cid, (status, is_win) in results.items() if status == "EXHAUSTED"]
    errors = [cid for cid, (status, is_win) in results.items() if status == "ERROR"]

    assert len(errors) == 0, f"Unexpected errors: {errors}"
    assert len(successes) == 3, f"Expected 3 wins before exhaustion, got {len(successes)}"
    assert len(exhausted) == 2, f"Expected 2 exhausted rejections, got {len(exhausted)}"

    # Final DB audit
    verify_s = factory()
    try:
        ev = verify_s.get(LuckEvent, event_id)
        assert ev.distributed_budget == Decimal("300.00")
        assert ev.winners_count == 3
        assert ev.status == "EXHAUSTED"

        # Exactly 3 attempts recorded
        attempts = verify_s.execute(
            select(LuckEventAttempt).where(LuckEventAttempt.event_id == event_id)
        ).scalars().all()
        assert len(attempts) == 3

        # Exactly 3 ticket burns
        ticket_burns = verify_s.execute(
            select(CustomerTicket).where(
                CustomerTicket.source_type == "LUCK_EVENT_BURN",
                CustomerTicket.customer_id.in_(customer_ids),
            )
        ).scalars().all()
        assert len(ticket_burns) == 3

        # Exactly 3 wallet credits
        wallet_credits = verify_s.execute(
            select(WalletTransaction).where(
                WalletTransaction.reference_type == "LUCK_EVENT",
                WalletTransaction.customer_id.in_(customer_ids),
            )
        ).scalars().all()
        assert len(wallet_credits) == 3
    finally:
        verify_s.close()

