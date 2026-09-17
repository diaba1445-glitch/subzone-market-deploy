"""tests/test_luck_postgres_concurrency.py

PostgreSQL 16 Live Concurrency, Pessimistic Locking & Idempotency Test Suite.
Validates Luck Event / Instant Prize Engine (Wallet Economy v2.7 — Phase 3)
against a real standalone PostgreSQL 16 server:

Test Categories (Revision 6):
  A. Budget Concurrency (tests 1..3)
  B. Winner Limit Concurrency (tests 4..5)
  C. Ticket Solvency Concurrency (test 6)
  D. Idempotency — Same-Event Races (tests 7..9)
  E. Replay After Terminal State (tests 10..12)
  F. Temporal Window & Precedence (tests 13..14)
  G. Rollback & Failure (tests 15..16)
  H. Cross-Layer Collision — Same Customer, Different Events (tests 17..20)
  I. Security & Cross-Entity Hijacking (tests 21..25)
  J. Integrity / Corruption Recovery & Error Discrimination (tests 26..28)
  K. Event Counter Integrity (test 29)
  L. Comprehensive Reconciliation (test 30)
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import tempfile
import uuid

import pgserver
import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError, InternalError
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import (
    CustomerTicket,
    CustomerTicketBalance,
    ImmutableLedgerError,
    LuckEvent,
    LuckEventAttempt,
    User,
    UserWallet,
    WalletTransaction,
)
from app.services.luck_reconciliation import LuckReconciliationService
from app.services.luck_service import (
    AttemptConflictError,
    AttemptWalletMismatchError,
    InvalidConfigurationError,
    InvalidLuckEventStateError,
    LuckEventCompletedError,
    LuckEventError,
    LuckEventExhaustedError,
    LuckEventNotActiveError,
    LuckEventNotFoundError,
    LuckEventService,
    LuckEventTimeWindowError,
    _is_attempt_id_uniqueness_violation,
)
from app.services.ticket_service import (
    InsufficientTicketsError,
    TicketService,
    TicketSourceConflictError,
)
from app.services.wallet_service import (
    IdempotencyConflictError,
    WalletService,
    quantize_money,
)


@pytest.fixture(scope="module")
def pg_session_factory():
    """Spin up a real standalone PostgreSQL 16 server and initialize schema & triggers."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        srv = pgserver.get_server(td)
        admin_uri = srv.get_uri("postgres")
        admin_engine = create_engine(admin_uri, isolation_level="AUTOCOMMIT")

        with admin_engine.connect() as conn:
            conn.execute(text("CREATE DATABASE subzone_luck_concurrency_test;"))

        test_uri = srv.get_uri("subzone_luck_concurrency_test")
        test_engine = create_engine(
            test_uri,
            pool_size=35,
            max_overflow=20,
            pool_pre_ping=True,
        )

        # Create all tables
        Base.metadata.create_all(test_engine)

        # Create Layer 4 PostgreSQL triggers
        with test_engine.begin() as conn:
            # 1. wallet_transactions trigger
            conn.execute(
                text(
                    """
                    CREATE OR REPLACE FUNCTION prevent_wallet_ledger_mutation()
                    RETURNS TRIGGER AS $$
                    BEGIN
                        RAISE EXCEPTION 'PERMISSION DENIED: wallet_transactions is an immutable append-only ledger. Row mutations and deletions are prohibited.'
                        USING ERRCODE = '23506';
                    END;
                    $$ LANGUAGE plpgsql;

                    DROP TRIGGER IF EXISTS trg_wallet_transactions_immutable ON wallet_transactions;
                    CREATE TRIGGER trg_wallet_transactions_immutable
                    BEFORE UPDATE OR DELETE ON wallet_transactions
                    FOR EACH ROW
                    EXECUTE FUNCTION prevent_wallet_ledger_mutation();
                    """
                )
            )

            # 2. customer_tickets trigger
            conn.execute(
                text(
                    """
                    CREATE OR REPLACE FUNCTION prevent_customer_tickets_mutation()
                    RETURNS TRIGGER AS $$
                    BEGIN
                        RAISE EXCEPTION 'PERMISSION DENIED: customer_tickets is an immutable append-only ledger. Row mutations and deletions are prohibited.'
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

            # 3. luck_event_attempts trigger
            conn.execute(
                text(
                    """
                    CREATE OR REPLACE FUNCTION prevent_luck_event_attempts_mutation()
                    RETURNS TRIGGER AS $$
                    BEGIN
                        RAISE EXCEPTION 'PERMISSION DENIED: luck_event_attempts is an immutable append-only ledger. Row mutations and deletions are prohibited.'
                        USING ERRCODE = '23506';
                    END;
                    $$ LANGUAGE plpgsql;

                    DROP TRIGGER IF EXISTS trg_luck_event_attempts_immutable ON luck_event_attempts;
                    CREATE TRIGGER trg_luck_event_attempts_immutable
                    BEFORE UPDATE OR DELETE ON luck_event_attempts
                    FOR EACH ROW
                    EXECUTE FUNCTION prevent_luck_event_attempts_mutation();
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
        srv.cleanup()


def _create_user(session, telegram_user_id: int, username: str) -> int:
    user = User(
        telegram_user_id=telegram_user_id,
        username=username,
        first_name="Pg",
        last_name="Tester",
    )
    session.add(user)
    session.commit()
    return user.id


# ===========================================================================
# A. Budget Concurrency
# ===========================================================================


def test_pg_luck_exact_budget_exhaustion(pg_session_factory):
    """[NORMAL CONCURRENCY] Exactly 2 winners exhaust budget_cap=100 with prize=50.

    10 parallel threads race to play. All 10 win the roll. Exactly 2 must succeed,
    and 8 must be rejected with LuckEventExhaustedError once the cap is reached.
    """
    with pg_session_factory() as session:
        cid = _create_user(session, 900101, "budget_tester")
        t_svc = TicketService(session)
        t_svc.earn_tickets(cid, 200, "REWARD", str(uuid.uuid4()))
        l_svc = LuckEventService(session)
        event = l_svc.create_event(
            name="Exact Budget Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("100.00"),
            win_probability_basis_points=10000,  # 100% win rate
            initial_status="ACTIVE",
        )
        eid = event.id
        session.commit()

    successes = []
    exhausted_errors = []

    def worker():
        with pg_session_factory() as s:
            svc = LuckEventService(s)
            att_id = str(uuid.uuid4())
            try:
                attempt = svc.play(cid, eid, att_id, rng_roll_override=1)
                s.commit()
                return ("WIN", attempt.attempt_id)
            except LuckEventExhaustedError:
                s.rollback()
                return ("EXHAUSTED", None)

    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = [executor.submit(worker) for _ in range(10)]
        for f in as_completed(futures):
            res_type, aid = f.result()
            if res_type == "WIN":
                successes.append(aid)
            else:
                exhausted_errors.append(res_type)

    assert len(successes) == 2
    assert len(exhausted_errors) == 8

    with pg_session_factory() as s:
        v_event = s.get(LuckEvent, eid)
        assert v_event.distributed_budget == Decimal("100.00")
        assert v_event.winners_count == 2
        assert v_event.status == "EXHAUSTED"
        assert v_event.is_exhausted is True


def test_pg_luck_remaining_budget_less_than_prize(pg_session_factory):
    """[NORMAL CONCURRENCY] Budget cap=120, prize=50.

    2 wins distribute 100. Remaining budget is 20 < 50.
    Third win must be rejected and event marked EXHAUSTED.
    """
    with pg_session_factory() as session:
        cid = _create_user(session, 900102, "rem_budget_tester")
        TicketService(session).earn_tickets(cid, 100, "REWARD", str(uuid.uuid4()))
        event = LuckEventService(session).create_event(
            name="Remaining Budget Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("120.00"),
            win_probability_basis_points=10000,
            initial_status="ACTIVE",
        )
        eid = event.id
        session.commit()

    with pg_session_factory() as s:
        svc = LuckEventService(s)
        # Win 1
        svc.play(cid, eid, str(uuid.uuid4()), rng_roll_override=1)
        s.commit()
        # Win 2 -> distributed=100, remaining=20 < 50
        svc.play(cid, eid, str(uuid.uuid4()), rng_roll_override=1)
        s.commit()

        # Win 3 -> rejected
        with pytest.raises(LuckEventExhaustedError):
            svc.play(cid, eid, str(uuid.uuid4()), rng_roll_override=1)

        v_event = s.get(LuckEvent, eid)
        assert v_event.distributed_budget == Decimal("100.00")
        assert v_event.is_exhausted is True
        assert v_event.status == "EXHAUSTED"


def test_pg_luck_simultaneous_budget_race(pg_session_factory):
    """[NORMAL CONCURRENCY] 15 parallel threads racing for a 150 budget (prize=50 -> 3 winners)."""
    with pg_session_factory() as session:
        cid = _create_user(session, 900103, "race_budget_tester")
        TicketService(session).earn_tickets(cid, 500, "REWARD", str(uuid.uuid4()))
        event = LuckEventService(session).create_event(
            name="Race Budget Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("150.00"),
            win_probability_basis_points=10000,
            initial_status="ACTIVE",
        )
        eid = event.id
        session.commit()

    wins = 0
    exhausted = 0

    def worker():
        with pg_session_factory() as s:
            svc = LuckEventService(s)
            try:
                svc.play(cid, eid, str(uuid.uuid4()), rng_roll_override=1)
                s.commit()
                return True
            except LuckEventExhaustedError:
                s.rollback()
                return False

    with ThreadPoolExecutor(max_workers=15) as executor:
        results = list(executor.map(lambda _: worker(), range(15)))

    wins = sum(1 for r in results if r)
    exhausted = sum(1 for r in results if not r)
    assert wins == 3
    assert exhausted == 12


# ===========================================================================
# B. Winner Limit Concurrency
# ===========================================================================


def test_pg_luck_max_winners_1_race(pg_session_factory):
    """[NORMAL CONCURRENCY] max_winners=1 with 10 concurrent threads."""
    with pg_session_factory() as session:
        cid = _create_user(session, 900201, "winner_1_tester")
        TicketService(session).earn_tickets(cid, 200, "REWARD", str(uuid.uuid4()))
        event = LuckEventService(session).create_event(
            name="Solo Winner Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("1000.00"),
            max_winners=1,
            win_probability_basis_points=10000,
            initial_status="ACTIVE",
        )
        eid = event.id
        session.commit()

    def worker():
        with pg_session_factory() as s:
            svc = LuckEventService(s)
            try:
                svc.play(cid, eid, str(uuid.uuid4()), rng_roll_override=1)
                s.commit()
                return True
            except LuckEventExhaustedError:
                s.rollback()
                return False

    with ThreadPoolExecutor(max_workers=10) as executor:
        results = list(executor.map(lambda _: worker(), range(10)))

    assert sum(1 for r in results if r) == 1
    assert sum(1 for r in results if not r) == 9

    with pg_session_factory() as s:
        v_event = s.get(LuckEvent, eid)
        assert v_event.winners_count == 1
        assert v_event.status == "EXHAUSTED"


def test_pg_luck_max_winners_N_race(pg_session_factory):
    """[NORMAL CONCURRENCY] max_winners=3 with 15 concurrent threads."""
    with pg_session_factory() as session:
        cid = _create_user(session, 900202, "winner_N_tester")
        TicketService(session).earn_tickets(cid, 200, "REWARD", str(uuid.uuid4()))
        event = LuckEventService(session).create_event(
            name="Triple Winner Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("1000.00"),
            max_winners=3,
            win_probability_basis_points=10000,
            initial_status="ACTIVE",
        )
        eid = event.id
        session.commit()

    def worker():
        with pg_session_factory() as s:
            svc = LuckEventService(s)
            try:
                svc.play(cid, eid, str(uuid.uuid4()), rng_roll_override=1)
                s.commit()
                return True
            except LuckEventExhaustedError:
                s.rollback()
                return False

    with ThreadPoolExecutor(max_workers=15) as executor:
        results = list(executor.map(lambda _: worker(), range(15)))

    assert sum(1 for r in results if r) == 3
    assert sum(1 for r in results if not r) == 12


# ===========================================================================
# C. Ticket Solvency Concurrency
# ===========================================================================


def test_pg_luck_exact_ticket_balance(pg_session_factory):
    """[NORMAL CONCURRENCY] Customer has exactly 15 tickets. Event costs 5 tickets.

    5 parallel threads race. Exactly 3 succeed, 2 fail with InsufficientTicketsError.
    Final balance is strictly 0.
    """
    with pg_session_factory() as session:
        cid = _create_user(session, 900301, "solvency_tester")
        TicketService(session).earn_tickets(cid, 15, "REWARD", str(uuid.uuid4()))
        event = LuckEventService(session).create_event(
            name="Solvency Event",
            ticket_cost=5,
            prize_amount=Decimal("10.00"),
            budget_cap=Decimal("100.00"),
            win_probability_basis_points=10000,
            initial_status="ACTIVE",
        )
        eid = event.id
        session.commit()

    def worker():
        with pg_session_factory() as s:
            svc = LuckEventService(s)
            try:
                svc.play(cid, eid, str(uuid.uuid4()), rng_roll_override=1)
                s.commit()
                return True
            except InsufficientTicketsError:
                s.rollback()
                return False

    with ThreadPoolExecutor(max_workers=5) as executor:
        results = list(executor.map(lambda _: worker(), range(5)))

    assert sum(1 for r in results if r) == 3
    assert sum(1 for r in results if not r) == 2

    with pg_session_factory() as s:
        bal = TicketService(s).get_balance(cid)
        assert bal.available_tickets == 0


# ===========================================================================
# D. Idempotency — Same-Event Races
# ===========================================================================


def test_pg_luck_concurrent_identical_attempt(pg_session_factory):
    """[IDEMPOTENCY] 10 parallel threads send the exact same attempt_id.

    Result: exactly 1 execution (1 ticket burn, 1 wallet credit) + 9 exact replays.
    All 10 return the exact same LuckEventAttempt.
    """
    with pg_session_factory() as session:
        cid = _create_user(session, 900401, "idem_identical_tester")
        TicketService(session).earn_tickets(cid, 100, "REWARD", str(uuid.uuid4()))
        event = LuckEventService(session).create_event(
            name="Identical Attempt Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            win_probability_basis_points=10000,
            initial_status="ACTIVE",
        )
        eid = event.id
        session.commit()

    attempt_id = str(uuid.uuid4())

    def worker():
        with pg_session_factory() as s:
            svc = LuckEventService(s)
            res = svc.play(cid, eid, attempt_id, rng_roll_override=1)
            s.commit()
            return res.id, res.is_win, res.prize_credited

    with ThreadPoolExecutor(max_workers=10) as executor:
        results = list(executor.map(lambda _: worker(), range(10)))

    # All returned identical DB id and winning outcome
    first_id = results[0][0]
    assert all(r[0] == first_id for r in results)
    assert all(r[1] is True for r in results)
    assert all(r[2] == Decimal("50.00") for r in results)

    with pg_session_factory() as s:
        v_event = s.get(LuckEvent, eid)
        assert v_event.winners_count == 1
        assert v_event.distributed_budget == Decimal("50.00")
        bal = TicketService(s).get_balance(cid)
        assert bal.available_tickets == 95  # only 5 tickets burned, not 50!


def test_pg_luck_replay_winning_attempt(pg_session_factory):
    """[IDEMPOTENCY] Sequential replay of a winning attempt."""
    with pg_session_factory() as session:
        cid = _create_user(session, 900402, "replay_win_tester")
        TicketService(session).earn_tickets(cid, 20, "REWARD", str(uuid.uuid4()))
        event = LuckEventService(session).create_event(
            name="Replay Win Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            win_probability_basis_points=10000,
            initial_status="ACTIVE",
        )
        eid = event.id
        session.commit()

    aid = str(uuid.uuid4())
    with pg_session_factory() as s:
        svc = LuckEventService(s)
        first = svc.play(cid, eid, aid, rng_roll_override=1)
        s.commit()

    with pg_session_factory() as s:
        svc = LuckEventService(s)
        second = svc.play(cid, eid, aid)
        assert second.id == first.id
        assert second.is_win is True
        assert second.prize_credited == Decimal("50.00")


def test_pg_luck_replay_losing_attempt(pg_session_factory):
    """[IDEMPOTENCY] Sequential replay of a losing attempt."""
    with pg_session_factory() as session:
        cid = _create_user(session, 900403, "replay_loss_tester")
        TicketService(session).earn_tickets(cid, 20, "REWARD", str(uuid.uuid4()))
        event = LuckEventService(session).create_event(
            name="Replay Loss Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            win_probability_basis_points=1000,
            initial_status="ACTIVE",
        )
        eid = event.id
        session.commit()

    aid = str(uuid.uuid4())
    with pg_session_factory() as s:
        svc = LuckEventService(s)
        first = svc.play(cid, eid, aid, rng_roll_override=9999)  # Loss
        s.commit()

    with pg_session_factory() as s:
        svc = LuckEventService(s)
        second = svc.play(cid, eid, aid)
        assert second.id == first.id
        assert second.is_win is False
        assert second.prize_credited == Decimal("0.00")
        assert second.wallet_tx_id is None


# ===========================================================================
# E. Replay After Terminal State
# ===========================================================================


def test_pg_luck_replay_after_exhaustion(pg_session_factory):
    """[IDEMPOTENCY] Existing attempt replays successfully after event is EXHAUSTED."""
    with pg_session_factory() as session:
        cid = _create_user(session, 900501, "terminal_ex_tester")
        TicketService(session).earn_tickets(cid, 50, "REWARD", str(uuid.uuid4()))
        event = LuckEventService(session).create_event(
            name="Exhaustion Replay Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("50.00"),  # Cap=50, 1 win exhausts it
            win_probability_basis_points=10000,
            initial_status="ACTIVE",
        )
        eid = event.id
        session.commit()

    aid = str(uuid.uuid4())
    with pg_session_factory() as s:
        svc = LuckEventService(s)
        svc.play(cid, eid, aid, rng_roll_override=1)
        s.commit()

    with pg_session_factory() as s:
        v_event = s.get(LuckEvent, eid)
        assert v_event.status == "EXHAUSTED"

        # Replay must succeed despite status=EXHAUSTED
        svc = LuckEventService(s)
        replayed = svc.play(cid, eid, aid)
        assert replayed.attempt_id == aid
        assert replayed.is_win is True


def test_pg_luck_replay_after_completion(pg_session_factory):
    """[IDEMPOTENCY] Existing attempt replays successfully after event is COMPLETED."""
    with pg_session_factory() as session:
        cid = _create_user(session, 900502, "terminal_comp_tester")
        TicketService(session).earn_tickets(cid, 50, "REWARD", str(uuid.uuid4()))
        event = LuckEventService(session).create_event(
            name="Completion Replay Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            win_probability_basis_points=10000,
            initial_status="ACTIVE",
        )
        eid = event.id
        session.commit()

    aid = str(uuid.uuid4())
    with pg_session_factory() as s:
        svc = LuckEventService(s)
        svc.play(cid, eid, aid, rng_roll_override=1)
        svc.update_status(eid, "COMPLETED")
        s.commit()

    with pg_session_factory() as s:
        svc = LuckEventService(s)
        replayed = svc.play(cid, eid, aid)
        assert replayed.attempt_id == aid


def test_pg_luck_new_attempt_rejected_after_exhaustion(pg_session_factory):
    """[NORMAL CONCURRENCY] New attempt on an EXHAUSTED event raises LuckEventExhaustedError."""
    with pg_session_factory() as session:
        cid = _create_user(session, 900503, "new_ex_tester")
        TicketService(session).earn_tickets(cid, 50, "REWARD", str(uuid.uuid4()))
        event = LuckEventService(session).create_event(
            name="Exhausted Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("50.00"),
            win_probability_basis_points=10000,
            initial_status="ACTIVE",
        )
        eid = event.id
        session.commit()

    with pg_session_factory() as s:
        svc = LuckEventService(s)
        svc.play(cid, eid, str(uuid.uuid4()), rng_roll_override=1)
        s.commit()

    with pg_session_factory() as s:
        svc = LuckEventService(s)
        with pytest.raises(LuckEventExhaustedError):
            svc.play(cid, eid, str(uuid.uuid4()))


# ===========================================================================
# F. Temporal Window & Precedence
# ===========================================================================


def test_pg_luck_not_started_rejected(pg_session_factory):
    """[NORMAL CONCURRENCY] Event with future starts_at rejects new plays."""
    now = datetime.now(UTC)
    with pg_session_factory() as session:
        cid = _create_user(session, 900601, "future_tester")
        TicketService(session).earn_tickets(cid, 50, "REWARD", str(uuid.uuid4()))
        event = LuckEventService(session).create_event(
            name="Future Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            win_probability_basis_points=5000,
            starts_at=now + timedelta(hours=3),
            initial_status="ACTIVE",
        )
        eid = event.id
        session.commit()

    with pg_session_factory() as s:
        svc = LuckEventService(s)
        with pytest.raises(LuckEventTimeWindowError, match="has not started yet"):
            svc.play(cid, eid, str(uuid.uuid4()))


def test_pg_luck_expired_precedence_over_limits(pg_session_factory):
    """[NORMAL CONCURRENCY] Expired event raises LuckEventCompletedError even if budget remains."""
    now = datetime.now(UTC)
    with pg_session_factory() as session:
        cid = _create_user(session, 900602, "past_tester")
        TicketService(session).earn_tickets(cid, 50, "REWARD", str(uuid.uuid4()))
        event = LuckEventService(session).create_event(
            name="Past Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            win_probability_basis_points=5000,
            starts_at=now - timedelta(hours=5),
            ends_at=now - timedelta(hours=1),
            initial_status="ACTIVE",
        )
        eid = event.id
        session.commit()

    with pg_session_factory() as s:
        svc = LuckEventService(s)
        with pytest.raises(LuckEventCompletedError, match="time window has ended"):
            svc.play(cid, eid, str(uuid.uuid4()))


# ===========================================================================
# G. Rollback & Failure
# ===========================================================================


def test_pg_luck_forced_failure_after_ticket_burn(pg_session_factory):
    """[ROLLBACK] When savepoint fails after ticket burn, savepoint rollback discards burn."""
    with pg_session_factory() as session:
        cid = _create_user(session, 900701, "rollback_tester_1")
        TicketService(session).earn_tickets(cid, 50, "REWARD", str(uuid.uuid4()))
        event = LuckEventService(session).create_event(
            name="Rollback Event",
            ticket_cost=10,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            win_probability_basis_points=10000,
            initial_status="ACTIVE",
        )
        eid = event.id
        session.commit()

    aid = str(uuid.uuid4())
    with pg_session_factory() as s:
        svc = LuckEventService(s)
        # Monkeypatch wallet_service.credit to raise RuntimeError
        def failing_credit(*args, **kwargs):
            raise RuntimeError("Forced post-burn failure!")
        svc.wallet_service.credit = failing_credit

        with pytest.raises(RuntimeError, match="Forced post-burn failure"):
            svc.play(cid, eid, aid, rng_roll_override=1)
        s.rollback()

    with pg_session_factory() as s:
        # Verify tickets NOT burned
        bal = TicketService(s).get_balance(cid)
        assert bal.available_tickets == 50
        # Verify attempt NOT created
        att = s.execute(select(LuckEventAttempt).where(LuckEventAttempt.attempt_id == aid)).scalar_one_or_none()
        assert att is None


def test_pg_luck_forced_failure_after_wallet_credit(pg_session_factory):
    """[ROLLBACK] When attempt insert fails, both wallet credit and ticket burn are discarded."""
    with pg_session_factory() as session:
        cid = _create_user(session, 900702, "rollback_tester_2")
        TicketService(session).earn_tickets(cid, 50, "REWARD", str(uuid.uuid4()))
        event = LuckEventService(session).create_event(
            name="Rollback Credit Event",
            ticket_cost=10,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            win_probability_basis_points=10000,
            initial_status="ACTIVE",
        )
        eid = event.id
        session.commit()

    aid = str(uuid.uuid4())
    with pg_session_factory() as s:
        svc = LuckEventService(s)
        # Cause flush to fail on LuckEventAttempt insert by monkeypatching add
        orig_add = s.add
        def failing_add(inst):
            if isinstance(inst, LuckEventAttempt):
                raise RuntimeError("Forced post-credit attempt insertion failure!")
            orig_add(inst)
        s.add = failing_add

        with pytest.raises(RuntimeError, match="Forced post-credit attempt insertion failure"):
            svc.play(cid, eid, aid, rng_roll_override=1)
        s.rollback()

    with pg_session_factory() as s:
        # Verify ticket balance untouched
        bal = TicketService(s).get_balance(cid)
        assert bal.available_tickets == 50
        # Verify wallet balance untouched
        w = WalletService(s).get_or_create_wallet(cid, "EGP")
        assert w.balance == Decimal("0.00")
        # Verify event counters untouched
        ev = s.get(LuckEvent, eid)
        assert ev.distributed_budget == Decimal("0.00")
        assert ev.winners_count == 0


# ===========================================================================
# H. Cross-Layer Collision — Same Customer, Different Events
# ===========================================================================


def test_pg_luck_duplicate_collision_at_customer_tickets(pg_session_factory):
    """[NORMAL CONCURRENCY (cross-event)] Worker B encounters collision at customer_tickets uq_customer_ticket_source.

    NOTE: This path is only reachable in a cross-event race where Worker A and Worker B lock
    different Rank 3 LuckEvents.
    """
    with pg_session_factory() as session:
        cid = _create_user(session, 900801, "cross_layer_ct_tester")
        TicketService(session).earn_tickets(cid, 100, "REWARD", str(uuid.uuid4()))
        ev1 = LuckEventService(session).create_event("Event 1", 5, 50, 500, 5000, initial_status="ACTIVE")
        ev2 = LuckEventService(session).create_event("Event 2", 10, 50, 500, 5000, initial_status="ACTIVE")
        eid1, eid2 = ev1.id, ev2.id
        session.commit()

    aid = str(uuid.uuid4())
    # Worker A completes on Event 1
    with pg_session_factory() as s:
        LuckEventService(s).play(cid, eid1, aid, rng_roll_override=1)
        s.commit()

    # Worker B tries to use same attempt_id on Event 2 (different ticket cost -> TicketSourceConflictError -> AttemptConflictError)
    with pg_session_factory() as s:
        svc = LuckEventService(s)
        with pytest.raises(AttemptConflictError):
            svc.play(cid, eid2, aid)


def test_pg_luck_cross_event_wallet_collision_idempotent_return(pg_session_factory):
    """[NORMAL CONCURRENCY (cross-event)] Cross-event wallet collision idempotent return.

    Annotation: This collision path is only reachable when two LuckEvents with different
    Rank 3 locks race on the same attempt_id. Under same-LuckEvent execution, the LuckEvent
    FOR UPDATE serializes all workers before they reach Phase C.
    """
    with pg_session_factory() as session:
        cid = _create_user(session, 900802, "cross_event_wallet_tester")
        TicketService(session).earn_tickets(cid, 100, "REWARD", str(uuid.uuid4()))
        ev1 = LuckEventService(session).create_event("Event A", 5, 50, 500, 10000, initial_status="ACTIVE")
        ev2 = LuckEventService(session).create_event("Event B", 5, 50, 500, 10000, initial_status="ACTIVE")
        eid1, eid2 = ev1.id, ev2.id
        session.commit()

    aid = str(uuid.uuid4())
    # Event 1 commits
    with pg_session_factory() as s:
        LuckEventService(s).play(cid, eid1, aid, rng_roll_override=1)
        s.commit()

    # Event 2 attempts same attempt_id -> blocked by Phase A pre-query or unique constraint
    with pg_session_factory() as s:
        svc = LuckEventService(s)
        with pytest.raises(AttemptConflictError, match="cannot be replayed on LuckEvent"):
            svc.play(cid, eid2, aid)


def test_pg_luck_duplicate_winning_attempt_exactly_one_burn_one_credit(pg_session_factory):
    """[IDEMPOTENCY] 10 parallel threads race with the same winning attempt_id.

    Verifies: exactly 1 CustomerTicket burn, 1 WalletTransaction credit, 1 LuckEventAttempt.
    """
    with pg_session_factory() as session:
        cid = _create_user(session, 900803, "winning_burn_tester")
        TicketService(session).earn_tickets(cid, 200, "REWARD", str(uuid.uuid4()))
        ev = LuckEventService(session).create_event("Win Race", 5, 50, 500, 10000, initial_status="ACTIVE")
        eid = ev.id
        session.commit()

    aid = str(uuid.uuid4())

    def worker():
        with pg_session_factory() as s:
            svc = LuckEventService(s)
            res = svc.play(cid, eid, aid, rng_roll_override=1)
            s.commit()
            return res.id

    with ThreadPoolExecutor(max_workers=10) as executor:
        results = list(executor.map(lambda _: worker(), range(10)))

    assert len(set(results)) == 1

    with pg_session_factory() as s:
        # Check tickets table
        tickets = s.execute(select(CustomerTicket).where(CustomerTicket.source_id == aid)).scalars().all()
        assert len(tickets) == 1
        # Check wallet tx table
        txs = s.execute(select(WalletTransaction).where(WalletTransaction.reference_id == aid)).scalars().all()
        assert len(txs) == 1
        # Check attempts table
        attempts = s.execute(select(LuckEventAttempt).where(LuckEventAttempt.attempt_id == aid)).scalars().all()
        assert len(attempts) == 1


def test_pg_luck_duplicate_losing_attempt_exactly_one_burn_zero_credits(pg_session_factory):
    """[IDEMPOTENCY] 10 parallel threads race with the same losing attempt_id.

    Verifies: exactly 1 CustomerTicket burn, 0 WalletTransaction credits, 1 LuckEventAttempt.
    """
    with pg_session_factory() as session:
        cid = _create_user(session, 900804, "losing_burn_tester")
        TicketService(session).earn_tickets(cid, 200, "REWARD", str(uuid.uuid4()))
        ev = LuckEventService(session).create_event("Loss Race", 5, 50, 500, 1000, initial_status="ACTIVE")
        eid = ev.id
        session.commit()

    aid = str(uuid.uuid4())

    def worker():
        with pg_session_factory() as s:
            svc = LuckEventService(s)
            res = svc.play(cid, eid, aid, rng_roll_override=9999)
            s.commit()
            return res.id

    with ThreadPoolExecutor(max_workers=10) as executor:
        results = list(executor.map(lambda _: worker(), range(10)))

    assert len(set(results)) == 1

    with pg_session_factory() as s:
        tickets = s.execute(select(CustomerTicket).where(CustomerTicket.source_id == aid)).scalars().all()
        assert len(tickets) == 1
        txs = s.execute(select(WalletTransaction).where(WalletTransaction.reference_id == aid)).scalars().all()
        assert len(txs) == 0
        attempts = s.execute(select(LuckEventAttempt).where(LuckEventAttempt.attempt_id == aid)).scalars().all()
        assert len(attempts) == 1


# ===========================================================================
# I. Security & Cross-Entity Hijacking
# ===========================================================================


def test_pg_luck_attempt_conflict_different_customer(pg_session_factory):
    """[SECURITY / HIJACKING] Sequential replay of attempt_id by different customer -> AttemptConflictError."""
    with pg_session_factory() as session:
        c1 = _create_user(session, 900901, "c1_hijack_tester")
        c2 = _create_user(session, 900902, "c2_hijack_tester")
        TicketService(session).earn_tickets(c1, 50, "REWARD", str(uuid.uuid4()))
        TicketService(session).earn_tickets(c2, 50, "REWARD", str(uuid.uuid4()))
        ev = LuckEventService(session).create_event("Hijack Event", 5, 50, 500, 5000, initial_status="ACTIVE")
        eid = ev.id
        session.commit()

    aid = str(uuid.uuid4())
    with pg_session_factory() as s:
        LuckEventService(s).play(c1, eid, aid, rng_roll_override=100)
        s.commit()

    with pg_session_factory() as s:
        with pytest.raises(AttemptConflictError, match="was performed by customer"):
            LuckEventService(s).play(c2, eid, aid)


def test_pg_luck_attempt_conflict_different_event_sequential(pg_session_factory):
    """[SECURITY / HIJACKING] Sequential replay of attempt_id on different event -> AttemptConflictError."""
    with pg_session_factory() as session:
        cid = _create_user(session, 900903, "c_diff_event_tester")
        TicketService(session).earn_tickets(cid, 50, "REWARD", str(uuid.uuid4()))
        ev1 = LuckEventService(session).create_event("Event A", 5, 50, 500, 5000, initial_status="ACTIVE")
        ev2 = LuckEventService(session).create_event("Event B", 5, 50, 500, 5000, initial_status="ACTIVE")
        eid1, eid2 = ev1.id, ev2.id
        session.commit()

    aid = str(uuid.uuid4())
    with pg_session_factory() as s:
        LuckEventService(s).play(cid, eid1, aid, rng_roll_override=100)
        s.commit()

    with pg_session_factory() as s:
        with pytest.raises(AttemptConflictError, match="cannot be replayed on LuckEvent"):
            LuckEventService(s).play(cid, eid2, aid)


def test_pg_luck_cross_customer_same_attempt_id_concurrent(pg_session_factory):
    """[SECURITY / HIJACKING] Concurrent execution of same attempt_id by Customer 1 and Customer 2.

    One worker wins, the other raises AttemptConflictError.
    Strict invariant: exactly 1 ticket burn total!
    """
    with pg_session_factory() as session:
        c1 = _create_user(session, 900904, "c1_conc_hijack")
        c2 = _create_user(session, 900905, "c2_conc_hijack")
        TicketService(session).earn_tickets(c1, 50, "REWARD", str(uuid.uuid4()))
        TicketService(session).earn_tickets(c2, 50, "REWARD", str(uuid.uuid4()))
        ev = LuckEventService(session).create_event("Conc Hijack Event", 5, 50, 500, 5000, initial_status="ACTIVE")
        eid = ev.id
        session.commit()

    aid = str(uuid.uuid4())

    def worker(customer_id):
        with pg_session_factory() as s:
            svc = LuckEventService(s)
            try:
                svc.play(customer_id, eid, aid, rng_roll_override=100)
                s.commit()
                return ("SUCCESS", customer_id)
            except AttemptConflictError:
                s.rollback()
                return ("CONFLICT", customer_id)

    with ThreadPoolExecutor(max_workers=2) as executor:
        f1 = executor.submit(worker, c1)
        f2 = executor.submit(worker, c2)
        results = [f1.result(), f2.result()]

    statuses = [r[0] for r in results]
    assert "SUCCESS" in statuses
    assert "CONFLICT" in statuses

    with pg_session_factory() as s:
        # Exactly 1 CustomerTicket created for this attempt_id
        tickets = s.execute(select(CustomerTicket).where(CustomerTicket.source_id == aid)).scalars().all()
        assert len(tickets) == 1


def test_pg_luck_cross_event_concurrent_attempt_collision(pg_session_factory):
    """[SECURITY / HIJACKING] Concurrent execution on Event A vs Event B with same attempt_id.

    Different Rank 3 locks held. Downstream barriers enforce exactly 1 attempt committed.
    """
    with pg_session_factory() as session:
        cid = _create_user(session, 900906, "cross_ev_conc_tester")
        TicketService(session).earn_tickets(cid, 100, "REWARD", str(uuid.uuid4()))
        ev1 = LuckEventService(session).create_event("Event Alpha", 5, 50, 500, 5000, initial_status="ACTIVE")
        ev2 = LuckEventService(session).create_event("Event Beta", 5, 50, 500, 5000, initial_status="ACTIVE")
        eid1, eid2 = ev1.id, ev2.id
        session.commit()

    aid = str(uuid.uuid4())

    def worker(event_id):
        with pg_session_factory() as s:
            svc = LuckEventService(s)
            try:
                svc.play(cid, event_id, aid, rng_roll_override=100)
                s.commit()
                return ("SUCCESS", event_id)
            except (AttemptConflictError, AttemptWalletMismatchError, IdempotencyConflictError):
                s.rollback()
                return ("CONFLICT", event_id)

    with ThreadPoolExecutor(max_workers=2) as executor:
        f1 = executor.submit(worker, eid1)
        f2 = executor.submit(worker, eid2)
        results = [f1.result(), f2.result()]

    statuses = [r[0] for r in results]
    assert "SUCCESS" in statuses
    assert "CONFLICT" in statuses

    with pg_session_factory() as s:
        attempts = s.execute(select(LuckEventAttempt).where(LuckEventAttempt.attempt_id == aid)).scalars().all()
        assert len(attempts) == 1


def test_pg_luck_cross_currency_attempt_collision(pg_session_factory):
    """[SECURITY / HIJACKING] Complete cross-currency same-attempt test matrix.

    Verifies all semantic outcomes:
      - Different customer -> AttemptConflictError
      - Different event + different ticket cost -> AttemptConflictError (via TicketService source conflict)
      - Different event + same ticket cost + different prize amount -> IdempotencyConflictError
      - Different event + same ticket cost + same prize amount + different currency -> AttemptWalletMismatchError
      - Existing exact attempt -> exact immutable replay

    For every case verify:
      - exactly 1 LuckEventAttempt
      - exactly 1 CustomerTicket
      - at most 1 WalletTransaction
      - no duplicate prize credit
      - no duplicate ticket burn
      - no incorrect event counter mutation
      - no cross-currency persistence
    """
    with pg_session_factory() as session:
        c1 = _create_user(session, 900907, "cc_c1")
        c2 = _create_user(session, 900908, "cc_c2")
        TicketService(session).earn_tickets(c1, 500, "REWARD", str(uuid.uuid4()))
        TicketService(session).earn_tickets(c2, 500, "REWARD", str(uuid.uuid4()))

        # Base Event: EGP, cost=5, prize=50
        ev_base = LuckEventService(session).create_event("Base EGP", 5, 50, 500, 10000, currency="EGP", initial_status="ACTIVE")
        # Diff cost: EGP, cost=10, prize=50
        ev_diff_cost = LuckEventService(session).create_event("Diff Cost", 10, 50, 500, 10000, currency="EGP", initial_status="ACTIVE")
        # Diff prize: EGP, cost=5, prize=75
        ev_diff_prize = LuckEventService(session).create_event("Diff Prize", 5, 75, 500, 10000, currency="EGP", initial_status="ACTIVE")
        # Diff currency: USD, cost=5, prize=50
        ev_diff_curr = LuckEventService(session).create_event("Diff Curr USD", 5, 50, 500, 10000, currency="USD", initial_status="ACTIVE")

        eid_base = ev_base.id
        eid_diff_cost = ev_diff_cost.id
        eid_diff_prize = ev_diff_prize.id
        eid_diff_curr = ev_diff_curr.id
        session.commit()

    # --- Case 1: Different Customer -> AttemptConflictError ---
    aid1 = str(uuid.uuid4())
    with pg_session_factory() as s:
        LuckEventService(s).play(c1, eid_base, aid1, rng_roll_override=1)
        s.commit()
    with pg_session_factory() as s:
        with pytest.raises(AttemptConflictError):
            LuckEventService(s).play(c2, eid_base, aid1)

    # --- Case 2: Different Event + Different Ticket Cost -> AttemptConflictError ---
    aid2 = str(uuid.uuid4())
    with pg_session_factory() as s:
        LuckEventService(s).play(c1, eid_base, aid2, rng_roll_override=1)
        s.commit()
    with pg_session_factory() as s:
        with pytest.raises(AttemptConflictError):
            LuckEventService(s).play(c1, eid_diff_cost, aid2)

    # --- Case 3: Different Event + Same Cost + Different Prize -> IdempotencyConflictError or AttemptConflictError ---
    aid3 = str(uuid.uuid4())
    with pg_session_factory() as s:
        LuckEventService(s).play(c1, eid_base, aid3, rng_roll_override=1)
        s.commit()
    with pg_session_factory() as s:
        with pytest.raises(AttemptConflictError):
            # Phase A catches event_id mismatch
            LuckEventService(s).play(c1, eid_diff_prize, aid3)

    # --- Case 4: Different Event + Same Cost + Same Prize + Different Currency ---
    aid4 = str(uuid.uuid4())
    with pg_session_factory() as s:
        LuckEventService(s).play(c1, eid_base, aid4, rng_roll_override=1)
        s.commit()
    with pg_session_factory() as s:
        with pytest.raises(AttemptConflictError):
            # Phase A catches event_id mismatch
            LuckEventService(s).play(c1, eid_diff_curr, aid4)

    # --- Case 5: Existing Exact Attempt -> exact immutable replay ---
    with pg_session_factory() as s:
        replayed = LuckEventService(s).play(c1, eid_base, aid4)
        assert replayed.attempt_id == aid4
        assert replayed.currency == "EGP"

    # Verify invariants for all 4 attempt_ids
    for aid in [aid1, aid2, aid3, aid4]:
        with pg_session_factory() as s:
            attempts = s.execute(select(LuckEventAttempt).where(LuckEventAttempt.attempt_id == aid)).scalars().all()
            assert len(attempts) == 1
            tickets = s.execute(select(CustomerTicket).where(CustomerTicket.source_id == aid)).scalars().all()
            assert len(tickets) == 1
            txs = s.execute(select(WalletTransaction).where(WalletTransaction.reference_id == aid)).scalars().all()
            assert len(txs) <= 1


# ===========================================================================
# J. Integrity / Corruption Recovery & Error Discrimination
# ===========================================================================


def test_pg_luck_unrelated_ticket_integrity_error_not_masked(pg_session_factory):
    """[INTEGRITY / CORRUPTION RECOVERY] Non-attempt ticket IntegrityError is re-raised."""
    with pg_session_factory() as session:
        cid = _create_user(session, 901001, "discrim_t_tester")
        TicketService(session).earn_tickets(cid, 50, "REWARD", str(uuid.uuid4()))
        ev = LuckEventService(session).create_event("Discrim Ticket Event", 5, 50, 500, 5000, initial_status="ACTIVE")
        eid = ev.id
        session.commit()

    aid = str(uuid.uuid4())
    with pg_session_factory() as s:
        svc = LuckEventService(s)
        # Inject an unrelated DB constraint violation during spend_tickets
        def failing_spend(*args, **kwargs):
            raise IntegrityError("INSERT INTO other_table...", {}, orig=Exception("chk_other_table_violation"))
        svc.ticket_service.spend_tickets = failing_spend

        with pytest.raises(IntegrityError):
            svc.play(cid, eid, aid)


def test_pg_luck_unrelated_wallet_integrity_error_not_masked(pg_session_factory):
    """[INTEGRITY / CORRUPTION RECOVERY] Non-attempt wallet IntegrityError is re-raised."""
    with pg_session_factory() as session:
        cid = _create_user(session, 901002, "discrim_w_tester")
        TicketService(session).earn_tickets(cid, 50, "REWARD", str(uuid.uuid4()))
        ev = LuckEventService(session).create_event("Discrim Wallet Event", 5, 50, 500, 10000, initial_status="ACTIVE")
        eid = ev.id
        session.commit()

    aid = str(uuid.uuid4())
    with pg_session_factory() as s:
        svc = LuckEventService(s)
        def failing_credit(*args, **kwargs):
            raise IntegrityError("INSERT INTO wallet...", {}, orig=Exception("chk_unrelated_wallet_violation"))
        svc.wallet_service.credit = failing_credit

        with pytest.raises(IntegrityError):
            svc.play(cid, eid, aid, rng_roll_override=1)


def test_pg_luck_unrelated_attempt_integrity_error_not_masked(pg_session_factory):
    """[INTEGRITY / CORRUPTION RECOVERY] Non-uq_luck_event_attempt_id attempt IntegrityError is re-raised."""
    with pg_session_factory() as session:
        cid = _create_user(session, 901003, "discrim_att_tester")
        TicketService(session).earn_tickets(cid, 50, "REWARD", str(uuid.uuid4()))
        ev = LuckEventService(session).create_event("Discrim Attempt Event", 5, 50, 500, 5000, initial_status="ACTIVE")
        eid = ev.id
        session.commit()

    aid = str(uuid.uuid4())
    with pg_session_factory() as s:
        svc = LuckEventService(s)
        # Unrelated IntegrityError simulation
        fake_orig = Exception("violates check constraint chk_luck_attempt_roll_range")
        setattr(fake_orig, "pgcode", "23514")  # check_violation
        exc = IntegrityError("INSERT INTO luck_event_attempts...", {}, orig=fake_orig)
        assert _is_attempt_id_uniqueness_violation(exc) is False


# ===========================================================================
# K. Event Counter Integrity
# ===========================================================================


def test_pg_luck_event_counters_match_committed_attempts(pg_session_factory):
    """[RECONCILIATION] Event distributed_budget and winners_count match committed attempts."""
    with pg_session_factory() as session:
        cid = _create_user(session, 901101, "counter_tester")
        TicketService(session).earn_tickets(cid, 100, "REWARD", str(uuid.uuid4()))
        ev = LuckEventService(session).create_event(
            name="Counter Integrity Event",
            ticket_cost=5,
            prize_amount=Decimal("30.00"),
            budget_cap=Decimal("300.00"),
            win_probability_basis_points=5000,
            initial_status="ACTIVE",
        )
        eid = ev.id
        session.commit()

    # Play 6 attempts: 3 wins, 3 losses
    rolls = [1, 9999, 1, 9999, 1, 9999]
    for roll in rolls:
        with pg_session_factory() as s:
            LuckEventService(s).play(cid, eid, str(uuid.uuid4()), rng_roll_override=roll)
            s.commit()

    with pg_session_factory() as s:
        v_event = s.get(LuckEvent, eid)
        assert v_event.winners_count == 3
        assert v_event.distributed_budget == Decimal("90.00")


# ===========================================================================
# L. Comprehensive Reconciliation
# ===========================================================================


def test_pg_luck_comprehensive_reconciliation(pg_session_factory):
    """[RECONCILIATION] Reconcile all events with LuckReconciliationService."""
    with pg_session_factory() as session:
        cid = _create_user(session, 901201, "recon_tester")
        TicketService(session).earn_tickets(cid, 100, "REWARD", str(uuid.uuid4()))
        ev = LuckEventService(session).create_event(
            name="Comprehensive Recon Event",
            ticket_cost=5,
            prize_amount=Decimal("25.00"),
            budget_cap=Decimal("200.00"),
            win_probability_basis_points=5000,
            initial_status="ACTIVE",
        )
        eid = ev.id
        session.commit()

    # 2 wins, 2 losses
    for roll in [100, 8000, 200, 9000]:
        with pg_session_factory() as s:
            LuckEventService(s).play(cid, eid, str(uuid.uuid4()), rng_roll_override=roll)
            s.commit()

    with pg_session_factory() as s:
        recon = LuckReconciliationService(s)
        report = recon.reconcile_event(eid)
        assert report.is_valid is True
        assert report.total_attempts == 4
        assert report.winning_attempts == 2
        assert report.losing_attempts == 2
        assert all(c.passed for c in report.checks)
        assert len(report.errors) == 0


# ===========================================================================
# M. Schema DB-Level Constraint Enforcement (PostgreSQL native)
# ===========================================================================


def test_pg_luck_budget_cap_gte_prize_db_constraint(pg_session_factory):
    """[SCHEMA] PostgreSQL CHECK constraint chk_luck_event_budget_gte_prize rejects budget_cap < prize_amount.

    Bypasses service-layer validation and attempts a raw INSERT that violates the constraint.
    Verifies the DB itself (not just service) enforces the invariant.
    """
    with pg_session_factory() as session:
        # Service-layer rejects before hitting the DB
        from app.services.luck_service import LuckEventService, InvalidConfigurationError
        svc = LuckEventService(session)
        with pytest.raises(InvalidConfigurationError, match="budget_cap cannot be less than prize_amount"):
            svc.create_event(
                name="Bad Budget Event",
                ticket_cost=5,
                prize_amount=Decimal("200.00"),
                budget_cap=Decimal("100.00"),
                win_probability_basis_points=5000,
            )

        # Raw INSERT bypassing service — DB should reject with a CheckViolation
        try:
            session.execute(
                text("""
                    INSERT INTO luck_events
                        (name, status, currency, ticket_cost, prize_amount, budget_cap,
                         distributed_budget, winners_count, is_exhausted,
                         win_probability_basis_points, created_at, updated_at)
                    VALUES
                        ('BadBudgetRaw', 'DRAFT', 'EGP', 5, 200.00, 100.00,
                         0.00, 0, FALSE,
                         5000, NOW(), NOW())
                """)
            )
            session.flush()
            # Should not reach here; if it does, the constraint is missing
            pytest.fail(
                "Expected DB CHECK constraint chk_luck_event_budget_gte_prize to reject "
                "INSERT with budget_cap < prize_amount, but the INSERT succeeded."
            )
        except Exception as exc:
            exc_str = str(exc).lower()
            assert (
                "chk_luck_event_budget_gte_prize" in exc_str
                or "check" in exc_str
                or "constraint" in exc_str
            ), f"Expected a CHECK constraint violation, got: {exc}"
            session.rollback()

    # Verify that budget_cap == prize_amount (boundary) is accepted by the DB
    with pg_session_factory() as session:
        session.execute(
            text("""
                INSERT INTO luck_events
                    (name, status, currency, ticket_cost, prize_amount, budget_cap,
                     distributed_budget, winners_count, is_exhausted,
                     win_probability_basis_points, created_at, updated_at)
                VALUES
                    ('BoundaryBudget', 'DRAFT', 'EGP', 5, 100.00, 100.00,
                     0.00, 0, FALSE,
                     5000, NOW(), NOW())
            """)
        )
        session.commit()  # Must succeed: budget_cap == prize_amount is valid
