"""tests/test_giveaway_service_phase1b.py

Phase 1B Tests: Giveaway Core Engine
Tests:
  1. Giveaway creation, ticket generation, count validation, product fulfillability
  2. Cryptographic winner selection invariants
  3. Lifecycle transitions (activate, schedule, pause, resume, cancel, end)
  4. Participant acquisition, first-row protocol, locking
  5. Ticket attempt processing: WIN, LOSS, ALREADY_CLAIMED, COOLDOWN_ACTIVE, ALREADY_WON, EXPIRED_OR_ENDED
  6. Auto-completion when all prizes are claimed
  7. Expiration handling and preservation of unclaimed winning tickets
  8. Aggregate statistics computation
  9. Multi-threaded concurrency tests (identical winning ticket race, same-user double-click race, first-row race)
"""
from __future__ import annotations

import concurrent.futures
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import Base
from app.models import (
    Category,
    Giveaway,
    GiveawayAttempt,
    GiveawayParticipant,
    GiveawayTicket,
    GiveawayWinner,
    Product,
    Provider,
    User,
)
from app.services.giveaway_service import (
    AttemptResultType,
    GiveawayService,
    MIN_TICKETS,
    MAX_TICKETS,
    MIN_WINNERS,
    MAX_WINNERS,
)
from app.state_machine import GiveawayStatus, InvalidTransition


@pytest.fixture
def test_db():
    """Create an isolated in-memory SQLite database for sequential tests."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)


@pytest.fixture
def catalog_setup(test_db):
    """Seed test database with valid product, category, provider, and users."""
    user1 = User(telegram_user_id=11111, username="user_one", first_name="Alice")
    user2 = User(telegram_user_id=22222, username="user_two", first_name="Bob")
    user3 = User(telegram_user_id=33333, username="user_three", first_name="Charlie")
    category = Category(name="AI Tools", slug="ai-tools")
    provider = Provider(slug="insightx", name="InsightX Provider", is_active=True)
    test_db.add_all([user1, user2, user3, category, provider])
    test_db.flush()

    product = Product(
        name="Gemini Pro 18 Months",
        provider_id=provider.id,
        supplier_product_id="gemini-18m",
        category_id=category.id,
        supplier_cost=Decimal("500.00"),
        customer_price=Decimal("750.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
    )
    test_db.add(product)
    test_db.commit()

    settings = Settings(
        app_env="test",
        database_url="sqlite://",
        insightx_api_key="mock_key",
        insightx_api_base_url="https://mock.api",
    )
    return {"user1": user1, "user2": user2, "user3": user3, "product": product, "settings": settings}


# ===========================================================================
# 1. Creation, Ticket Generation & Validation
# ===========================================================================

def test_create_giveaway_success(test_db, catalog_setup):
    """Verify giveaway creation creates exact ticket pool and cryptographic winners."""
    svc = GiveawayService(test_db, catalog_setup["settings"])
    product = catalog_setup["product"]

    gw = svc.create_giveaway(
        name="Gemini Pro Giveaway",
        product_id=product.id,
        ticket_count=20,
        winner_count=5,
        description="Community free trial!",
        created_by=9999,
    )
    assert gw.id is not None
    assert gw.status == GiveawayStatus.DRAFT.value
    assert gw.ticket_count == 20
    assert gw.winner_count == 5

    tickets = svc.get_giveaway_tickets(gw.id)
    assert len(tickets) == 20

    numbers = [t.number for t in tickets]
    assert numbers == list(range(1, 21))

    winners = [t for t in tickets if t.is_winner]
    assert len(winners) == 5
    assert len(set(t.number for t in winners)) == 5  # Distinct numbers


def test_create_giveaway_invalid_counts(test_db, catalog_setup):
    """Verify ticket and winner count bounds validation."""
    svc = GiveawayService(test_db, catalog_setup["settings"])
    pid = catalog_setup["product"].id

    with pytest.raises(ValueError, match=f"Ticket count must be between {MIN_TICKETS} and {MAX_TICKETS}"):
        svc.create_giveaway(name="Bad GW", product_id=pid, ticket_count=4, winner_count=1)

    with pytest.raises(ValueError, match=f"Ticket count must be between {MIN_TICKETS} and {MAX_TICKETS}"):
        svc.create_giveaway(name="Bad GW", product_id=pid, ticket_count=51, winner_count=1)

    with pytest.raises(ValueError, match="Winner count must be between"):
        svc.create_giveaway(name="Bad GW", product_id=pid, ticket_count=20, winner_count=0)

    with pytest.raises(ValueError, match="Winner count must be between"):
        svc.create_giveaway(name="Bad GW", product_id=pid, ticket_count=20, winner_count=21)


def test_create_giveaway_invalid_dates(test_db, catalog_setup):
    """Verify ends_at must be strictly after starts_at."""
    svc = GiveawayService(test_db, catalog_setup["settings"])
    pid = catalog_setup["product"].id
    now = datetime.now(UTC)

    with pytest.raises(ValueError, match="end time must be strictly after start time"):
        svc.create_giveaway(
            name="Date Test",
            product_id=pid,
            ticket_count=10,
            winner_count=2,
            starts_at=now + timedelta(days=2),
            ends_at=now + timedelta(days=1),
        )


def test_create_giveaway_unfulfillable_product(test_db, catalog_setup):
    """Verify creating giveaway with deactivated or out-of-stock product is rejected."""
    svc = GiveawayService(test_db, catalog_setup["settings"])
    product = catalog_setup["product"]

    product.is_active = False
    test_db.commit()

    with pytest.raises(ValueError, match="is deactivated"):
        svc.create_giveaway(name="Test", product_id=product.id, ticket_count=10, winner_count=2)

    product.is_active = True
    product.availability = False
    test_db.commit()

    with pytest.raises(ValueError, match="is currently out of stock"):
        svc.create_giveaway(name="Test", product_id=product.id, ticket_count=10, winner_count=2)


# ===========================================================================
# 2. Lifecycle & State Machine
# ===========================================================================

def test_giveaway_lifecycle_flow(test_db, catalog_setup):
    """Verify complete state transition cycle: DRAFT -> ACTIVE -> PAUSED -> ACTIVE -> ENDED."""
    svc = GiveawayService(test_db, catalog_setup["settings"])
    product = catalog_setup["product"]

    gw = svc.create_giveaway(name="Lifecycle GW", product_id=product.id, ticket_count=10, winner_count=2)
    assert gw.status == GiveawayStatus.DRAFT.value

    # Activate
    svc.activate_giveaway(gw.id, admin_user_id=1001)
    assert gw.status == GiveawayStatus.ACTIVE.value

    # Pause
    svc.pause_giveaway(gw.id, admin_user_id=1001)
    assert gw.status == GiveawayStatus.PAUSED.value

    # Resume
    svc.resume_giveaway(gw.id, admin_user_id=1001)
    assert gw.status == GiveawayStatus.ACTIVE.value

    # End
    svc.end_giveaway(gw.id, admin_user_id=1001)
    assert gw.status == GiveawayStatus.ENDED.value
    assert gw.ended_at is not None

    # Cannot transition from ENDED
    with pytest.raises(InvalidTransition):
        svc.activate_giveaway(gw.id, admin_user_id=1001)


def test_schedule_giveaway(test_db, catalog_setup):
    """Verify scheduling a giveaway sets starts_at and SCHEDULED status."""
    svc = GiveawayService(test_db, catalog_setup["settings"])
    product = catalog_setup["product"]
    future_start = datetime.now(UTC) + timedelta(days=1)

    gw = svc.create_giveaway(name="Scheduled GW", product_id=product.id, ticket_count=10, winner_count=2)
    svc.schedule_giveaway(gw.id, starts_at=future_start, admin_user_id=1001)
    assert gw.status == GiveawayStatus.SCHEDULED.value
    assert gw.starts_at == future_start


def test_cancel_giveaway(test_db, catalog_setup):
    """Verify cancelling a giveaway transitions to CANCELLED and records timestamp."""
    svc = GiveawayService(test_db, catalog_setup["settings"])
    product = catalog_setup["product"]

    gw = svc.create_giveaway(name="Cancel GW", product_id=product.id, ticket_count=10, winner_count=2)
    svc.cancel_giveaway(gw.id, admin_user_id=1001)
    assert gw.status == GiveawayStatus.CANCELLED.value
    assert gw.ended_at is not None


# ===========================================================================
# 3. Participation Engine: WIN, LOSS, COOLDOWN, ALREADY_WON, ALREADY_CLAIMED
# ===========================================================================

def test_process_ticket_attempt_not_active(test_db, catalog_setup):
    """Verify attempts on DRAFT or PAUSED giveaways return EXPIRED_OR_ENDED."""
    svc = GiveawayService(test_db, catalog_setup["settings"])
    product = catalog_setup["product"]
    user1 = catalog_setup["user1"]

    gw = svc.create_giveaway(name="Draft GW", product_id=product.id, ticket_count=10, winner_count=2)
    res = svc.process_ticket_attempt(gw.id, user1.id, 1)
    assert res.type == AttemptResultType.EXPIRED_OR_ENDED

    svc.activate_giveaway(gw.id)
    svc.pause_giveaway(gw.id)
    res2 = svc.process_ticket_attempt(gw.id, user1.id, 1)
    assert res2.type == AttemptResultType.EXPIRED_OR_ENDED


def test_process_ticket_attempt_invalid_ticket(test_db, catalog_setup):
    """Verify out-of-bounds ticket number returns INVALID_TICKET without altering cooldown."""
    svc = GiveawayService(test_db, catalog_setup["settings"])
    product = catalog_setup["product"]
    user1 = catalog_setup["user1"]

    gw = svc.create_giveaway(name="Active GW", product_id=product.id, ticket_count=10, winner_count=2)
    svc.activate_giveaway(gw.id)

    res_zero = svc.process_ticket_attempt(gw.id, user1.id, 0)
    assert res_zero.type == AttemptResultType.INVALID_TICKET

    res_overflow = svc.process_ticket_attempt(gw.id, user1.id, 11)
    assert res_overflow.type == AttemptResultType.INVALID_TICKET

    # No attempts recorded
    attempts = list(test_db.scalars(select(GiveawayAttempt).where(GiveawayAttempt.giveaway_id == gw.id)))
    assert len(attempts) == 0


def test_process_ticket_attempt_loss_and_cooldown(test_db, catalog_setup):
    """Verify selecting a losing ticket records LOSS, updates cooldown, and blocks subsequent attempt."""
    svc = GiveawayService(test_db, catalog_setup["settings"])
    product = catalog_setup["product"]
    user1 = catalog_setup["user1"]

    gw = svc.create_giveaway(name="Loss Test GW", product_id=product.id, ticket_count=10, winner_count=1)
    svc.activate_giveaway(gw.id)

    tickets = svc.get_giveaway_tickets(gw.id)
    losing_ticket = next(t for t in tickets if not t.is_winner)

    # First attempt: LOSS
    res1 = svc.process_ticket_attempt(gw.id, user1.id, losing_ticket.number)
    assert res1.type == AttemptResultType.LOSS
    assert res1.ticket_number == losing_ticket.number

    # Verify attempt logged
    attempts = list(test_db.scalars(select(GiveawayAttempt).where(GiveawayAttempt.giveaway_id == gw.id)))
    assert len(attempts) == 1
    assert attempts[0].result == "LOSS"

    # Immediate second attempt: COOLDOWN_ACTIVE
    res2 = svc.process_ticket_attempt(gw.id, user1.id, losing_ticket.number)
    assert res2.type == AttemptResultType.COOLDOWN_ACTIVE
    assert res2.remaining_cooldown_seconds > 0

    # No new attempt logged for blocked cooldown request
    attempts2 = list(test_db.scalars(select(GiveawayAttempt).where(GiveawayAttempt.giveaway_id == gw.id)))
    assert len(attempts2) == 1


def test_process_ticket_attempt_win_flow(test_db, catalog_setup):
    """Verify selecting an unclaimed winning ticket claims it, creates GiveawayWinner, and marks participant."""
    svc = GiveawayService(test_db, catalog_setup["settings"])
    product = catalog_setup["product"]
    user1 = catalog_setup["user1"]

    gw = svc.create_giveaway(name="Win Test GW", product_id=product.id, ticket_count=10, winner_count=2)
    svc.activate_giveaway(gw.id)

    tickets = svc.get_giveaway_tickets(gw.id)
    winning_ticket = next(t for t in tickets if t.is_winner)

    res = svc.process_ticket_attempt(gw.id, user1.id, winning_ticket.number)
    assert res.type == AttemptResultType.WIN
    assert res.winner_id is not None

    # Check database state
    ticket_loaded = test_db.get(GiveawayTicket, winning_ticket.id)
    assert ticket_loaded.claimed_by_user_id == user1.id
    assert ticket_loaded.claimed_at is not None

    winner = test_db.get(GiveawayWinner, res.winner_id)
    assert winner is not None
    assert winner.user_id == user1.id
    assert winner.ticket_id == winning_ticket.id
    assert winner.product_id == product.id
    assert winner.order_id is not None  # Phase 1C contract: zero-cost order created

    participant = svc.get_user_participation(gw.id, user1.id)
    assert participant.is_winner is True

    # Attempting again by the same winner returns ALREADY_WON
    res_repeat = svc.process_ticket_attempt(gw.id, user1.id, winning_ticket.number)
    assert res_repeat.type == AttemptResultType.ALREADY_WON


def test_process_ticket_attempt_already_claimed(test_db, catalog_setup):
    """Verify selecting an already claimed winning ticket returns ALREADY_CLAIMED and triggers cooldown."""
    svc = GiveawayService(test_db, catalog_setup["settings"])
    product = catalog_setup["product"]
    user1 = catalog_setup["user1"]
    user2 = catalog_setup["user2"]

    gw = svc.create_giveaway(name="Claimed Race GW", product_id=product.id, ticket_count=10, winner_count=2)
    svc.activate_giveaway(gw.id)

    winning_ticket = next(t for t in svc.get_giveaway_tickets(gw.id) if t.is_winner)

    # User 1 wins
    res1 = svc.process_ticket_attempt(gw.id, user1.id, winning_ticket.number)
    assert res1.type == AttemptResultType.WIN

    # User 2 selects the exact same ticket
    res2 = svc.process_ticket_attempt(gw.id, user2.id, winning_ticket.number)
    assert res2.type == AttemptResultType.ALREADY_CLAIMED

    # User 2 now has cooldown active
    res3 = svc.process_ticket_attempt(gw.id, user2.id, winning_ticket.number)
    assert res3.type == AttemptResultType.COOLDOWN_ACTIVE


def test_giveaway_auto_completion_on_final_winner(test_db, catalog_setup):
    """Verify campaign automatically transitions to ENDED when all winner_count prizes are claimed."""
    svc = GiveawayService(test_db, catalog_setup["settings"])
    product = catalog_setup["product"]
    user1 = catalog_setup["user1"]
    user2 = catalog_setup["user2"]

    gw = svc.create_giveaway(name="Auto End GW", product_id=product.id, ticket_count=10, winner_count=2)
    svc.activate_giveaway(gw.id)

    winning_tickets = [t for t in svc.get_giveaway_tickets(gw.id) if t.is_winner]
    assert len(winning_tickets) == 2

    # First winner
    res1 = svc.process_ticket_attempt(gw.id, user1.id, winning_tickets[0].number)
    assert res1.type == AttemptResultType.WIN
    gw_loaded1 = svc.get_giveaway(gw.id)
    assert gw_loaded1.status == GiveawayStatus.ACTIVE.value

    # Second (final) winner
    res2 = svc.process_ticket_attempt(gw.id, user2.id, winning_tickets[1].number)
    assert res2.type == AttemptResultType.WIN
    gw_loaded2 = svc.get_giveaway(gw.id)
    assert gw_loaded2.status == GiveawayStatus.ENDED.value
    assert gw_loaded2.ended_at is not None


def test_expired_giveaway_preserves_unclaimed_tickets(test_db, catalog_setup):
    """Verify expired giveaway ends and unclaimed winning tickets remain unclaimed without reassignment."""
    svc = GiveawayService(test_db, catalog_setup["settings"])
    product = catalog_setup["product"]
    user1 = catalog_setup["user1"]
    past_end = datetime.now(UTC) - timedelta(minutes=1)

    gw = svc.create_giveaway(
        name="Expired GW",
        product_id=product.id,
        ticket_count=10,
        winner_count=2,
        ends_at=past_end,
    )
    svc.activate_giveaway(gw.id)

    res = svc.process_ticket_attempt(gw.id, user1.id, 1)
    assert res.type == AttemptResultType.EXPIRED_OR_ENDED

    tickets = svc.get_giveaway_tickets(gw.id)
    unclaimed_winners = [t for t in tickets if t.is_winner and t.claimed_by_user_id is None]
    assert len(unclaimed_winners) == 2  # Preserved as unclaimed


def test_giveaway_statistics(test_db, catalog_setup):
    """Verify aggregate statistics calculation."""
    svc = GiveawayService(test_db, catalog_setup["settings"])
    product = catalog_setup["product"]
    user1 = catalog_setup["user1"]
    user2 = catalog_setup["user2"]

    gw = svc.create_giveaway(name="Stats GW", product_id=product.id, ticket_count=20, winner_count=5)
    svc.activate_giveaway(gw.id)

    tickets = svc.get_giveaway_tickets(gw.id)
    winning_ticket = next(t for t in tickets if t.is_winner)
    losing_ticket = next(t for t in tickets if not t.is_winner)

    # 1 Win, 1 Loss, 1 Already Claimed
    svc.process_ticket_attempt(gw.id, user1.id, winning_ticket.number)
    svc.process_ticket_attempt(gw.id, user2.id, losing_ticket.number)

    stats = svc.get_giveaway_statistics(gw.id)
    assert stats.total_tickets == 20
    assert stats.winner_count == 5
    assert stats.claimed_winners == 1
    assert stats.remaining_prizes == 4
    assert stats.total_attempts == 2
    assert stats.unique_participants == 2
    assert stats.losses == 1
    assert stats.wins == 1
    assert stats.win_probability_percent == 25.0


# ===========================================================================
# 4. Multi-Threaded Concurrency Tests
# ===========================================================================

def create_thread_safe_session_factory():
    """Create a temporary file-based SQLite database with WAL mode for true multi-thread concurrency."""
    import os
    import tempfile
    from sqlalchemy import event

    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)

    engine = create_engine(
        f"sqlite:///{path}",
        connect_args={"timeout": 30.0, "check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.close()

    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)

    def cleanup():
        engine.dispose()
        try:
            if os.path.exists(path):
                os.remove(path)
            for ext in ["-wal", "-shm"]:
                if os.path.exists(path + ext):
                    os.remove(path + ext)
        except OSError:
            pass

    return Session, cleanup


def test_concurrency_same_winning_ticket_race():
    """Test 1: 10 concurrent users claim the exact SAME winning ticket.
    Expected: Exactly 1 WIN, 9 ALREADY_CLAIMED, exactly 1 GiveawayWinner row.
    """
    Session, cleanup = create_thread_safe_session_factory()
    try:
        db = Session()

        category = Category(name="AI Tools", slug="ai-tools")
        provider = Provider(slug="insightx", name="InsightX", is_active=True)
        db.add_all([category, provider])
        db.flush()

        product = Product(
            name="Gemini Pro",
            provider_id=provider.id,
            supplier_product_id="g-18",
            category_id=category.id,
            supplier_cost=Decimal("500"),
            customer_price=Decimal("700"),
            currency="EGP",
            availability=True,
            store_visible=True,
            is_active=True,
        )
        db.add(product)

        users = [User(telegram_user_id=1000 + i, username=f"user_{i}") for i in range(10)]
        db.add_all(users)
        db.commit()

        svc = GiveawayService(db)
        gw = svc.create_giveaway(name="Race GW", product_id=product.id, ticket_count=10, winner_count=5)
        svc.activate_giveaway(gw.id)
        winning_ticket = next(t for t in svc.get_giveaway_tickets(gw.id) if t.is_winner)
        winning_num = winning_ticket.number
        gw_id = gw.id
        user_ids = [u.id for u in users]
        db.close()

        def attempt_claim(user_id: int):
            thread_db = Session()
            try:
                thread_svc = GiveawayService(thread_db)
                return thread_svc.process_ticket_attempt(gw_id, user_id, winning_num)
            finally:
                thread_db.close()

        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
            results = list(executor.map(attempt_claim, user_ids))

        wins = [r for r in results if r.type == AttemptResultType.WIN]
        already_claimed = [r for r in results if r.type == AttemptResultType.ALREADY_CLAIMED]

        assert len(wins) == 1
        assert len(already_claimed) == 9

        # Verify DB state
        verify_db = Session()
        winners_count = verify_db.scalar(select(func.count(GiveawayWinner.id)).where(GiveawayWinner.giveaway_id == gw_id))
        assert winners_count == 1
        verify_db.close()
    finally:
        cleanup()


def test_concurrency_same_user_double_click():
    """Test 2 & 3: 10 concurrent requests from the SAME user on first click.
    Expected: Exactly 1 accepted attempt, 9 COOLDOWN_ACTIVE rejections, exactly 1 GiveawayParticipant row.
    """
    Session, cleanup = create_thread_safe_session_factory()
    try:
        db = Session()

        category = Category(name="AI Tools", slug="ai-tools")
        provider = Provider(slug="insightx", name="InsightX", is_active=True)
        db.add_all([category, provider])
        db.flush()

        product = Product(
            name="Gemini Pro",
            provider_id=provider.id,
            supplier_product_id="g-18",
            category_id=category.id,
            supplier_cost=Decimal("500"),
            customer_price=Decimal("700"),
            currency="EGP",
            availability=True,
            store_visible=True,
            is_active=True,
        )
        db.add(product)
        user = User(telegram_user_id=99999, username="rapid_clicker")
        db.add(user)
        db.commit()

        svc = GiveawayService(db)
        gw = svc.create_giveaway(name="Double Click GW", product_id=product.id, ticket_count=10, winner_count=1)
        svc.activate_giveaway(gw.id)
        losing_num = next(t for t in svc.get_giveaway_tickets(gw.id) if not t.is_winner).number
        gw_id = gw.id
        user_id = user.id
        db.close()

        def attempt_rapid_click(idx: int):
            thread_db = Session()
            try:
                thread_svc = GiveawayService(thread_db)
                return thread_svc.process_ticket_attempt(gw_id, user_id, losing_num)
            finally:
                thread_db.close()

        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
            results = list(executor.map(attempt_rapid_click, range(10)))

        accepted_losses = [r for r in results if r.type == AttemptResultType.LOSS]
        cooldown_blocked = [r for r in results if r.type == AttemptResultType.COOLDOWN_ACTIVE]

        assert len(accepted_losses) == 1
        assert len(cooldown_blocked) == 9

        # Verify DB state
        verify_db = Session()
        participants_count = verify_db.scalar(
            select(func.count(GiveawayParticipant.id)).where(GiveawayParticipant.giveaway_id == gw_id)
        )
        assert participants_count == 1  # Exactly 1 row

        attempts_count = verify_db.scalar(
            select(func.count(GiveawayAttempt.id)).where(GiveawayAttempt.giveaway_id == gw_id)
        )
        assert attempts_count == 1  # Exactly 1 attempt logged

        verify_db.close()
    finally:
        cleanup()


def test_concurrency_multi_user_pick_all_tickets():
    """Test 5: 20 concurrent users select all 20 tickets simultaneously.
    Expected: Exactly winner_count winners created, zero ticket double-claims, zero users win twice.
    """
    Session, cleanup = create_thread_safe_session_factory()
    try:
        db = Session()

        category = Category(name="AI Tools", slug="ai-tools")
        provider = Provider(slug="insightx", name="InsightX", is_active=True)
        db.add_all([category, provider])
        db.flush()

        product = Product(
            name="Gemini Pro",
            provider_id=provider.id,
            supplier_product_id="g-18",
            category_id=category.id,
            supplier_cost=Decimal("500"),
            customer_price=Decimal("700"),
            currency="EGP",
            availability=True,
            store_visible=True,
            is_active=True,
        )
        db.add(product)

        users = [User(telegram_user_id=2000 + i, username=f"picker_{i}") for i in range(20)]
        db.add_all(users)
        db.commit()

        svc = GiveawayService(db)
        gw = svc.create_giveaway(name="All Tickets GW", product_id=product.id, ticket_count=20, winner_count=5)
        svc.activate_giveaway(gw.id)
        gw_id = gw.id
        user_ticket_pairs = [(users[i].id, i + 1) for i in range(20)]
        db.close()

        def pick_ticket(pair):
            u_id, t_num = pair
            thread_db = Session()
            try:
                thread_svc = GiveawayService(thread_db)
                return thread_svc.process_ticket_attempt(gw_id, u_id, t_num)
            finally:
                thread_db.close()

        with concurrent.futures.ThreadPoolExecutor(max_workers=20) as executor:
            results = list(executor.map(pick_ticket, user_ticket_pairs))

        wins = [r for r in results if r.type == AttemptResultType.WIN]
        losses = [r for r in results if r.type == AttemptResultType.LOSS]

        assert len(wins) == 5
        assert len(losses) == 15

        # Verify DB state
        verify_db = Session()
        winners = list(verify_db.scalars(select(GiveawayWinner).where(GiveawayWinner.giveaway_id == gw_id)))
        assert len(winners) == 5

        # Distinct winning tickets and distinct users
        winning_ticket_ids = set(w.ticket_id for w in winners)
        winning_user_ids = set(w.user_id for w in winners)
        assert len(winning_ticket_ids) == 5
        assert len(winning_user_ids) == 5

        # Campaign completed automatically
        gw_final = verify_db.get(Giveaway, gw_id)
        assert gw_final.status == GiveawayStatus.ENDED.value

        verify_db.close()
    finally:
        cleanup()
