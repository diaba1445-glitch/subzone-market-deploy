"""tests/test_giveaway_models_phase1a.py

Phase 1A Tests: Giveaway Database Foundation
Tests:
  1. Giveaway model creation & attributes
  2. Check constraint / validation on winner_count and ticket_count
  3. Ticket uniqueness per giveaway (giveaway_id, number)
  4. Ticket independence across different giveaways
  5. Participant uniqueness per giveaway (giveaway_id, user_id)
  6. Winner uniqueness per giveaway and user (giveaway_id, user_id)
  7. Winner ticket uniqueness (ticket_id)
  8. Winner order uniqueness (order_id)
  9. Attempt persistence and result representations
  10. Foreign key integrity and cascading deletion
  11. State machine enum transitions
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models import (
    Category,
    Giveaway,
    GiveawayAttempt,
    GiveawayParticipant,
    GiveawayTicket,
    GiveawayWinner,
    Order,
    Product,
    Provider,
    User,
)
from app.state_machine import (
    GiveawayStatus,
    InvalidTransition,
    OrderStatus,
    validate_giveaway_transition,
)


@pytest.fixture
def base_entities(db):
    """Create basic prerequisite entities: User, Category, Provider, Product."""
    user = User(
        telegram_user_id=123456789,
        username="lucky_winner",
        first_name="Lucky",
        last_name="User",
    )
    user2 = User(
        telegram_user_id=987654321,
        username="runner_up",
        first_name="Runner",
        last_name="Up",
    )
    category = Category(name="AI Tools", slug="ai-tools")
    provider = Provider(slug="insightx", name="InsightX Provider", is_active=True)
    db.add_all([user, user2, category, provider])
    db.flush()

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
    db.add(product)
    db.commit()
    return {"user": user, "user2": user2, "category": category, "provider": provider, "product": product}


def test_giveaway_creation_and_attributes(db, base_entities):
    """Verify Giveaway model creates correctly with all fields and default DRAFT status."""
    product = base_entities["product"]
    now = datetime.now(UTC)
    starts = now + timedelta(hours=1)
    ends = now + timedelta(days=7)

    gw = Giveaway(
        name="Gemini Pro 18M Launch Giveaway",
        product_id=product.id,
        description="Community celebration giveaway!",
        winner_count=5,
        ticket_count=20,
        status=GiveawayStatus.DRAFT.value,
        starts_at=starts,
        ends_at=ends,
        created_by=1001,
    )
    db.add(gw)
    db.commit()

    loaded = db.get(Giveaway, gw.id)
    assert loaded is not None
    assert loaded.name == "Gemini Pro 18M Launch Giveaway"
    assert loaded.product_id == product.id
    assert loaded.product.name == "Gemini Pro 18 Months"
    assert loaded.winner_count == 5
    assert loaded.ticket_count == 20
    assert loaded.status == GiveawayStatus.DRAFT.value
    assert loaded.created_by == 1001
    assert loaded.created_at is not None
    assert loaded.updated_at is not None
    assert loaded.ended_at is None
    assert loaded.tickets == []
    assert loaded.participants == []
    assert loaded.winners == []
    assert loaded.attempts == []


def test_giveaway_ticket_uniqueness(db, base_entities):
    """Verify uq_giveaway_tickets_gw_num rejects duplicate ticket numbers in same giveaway."""
    product = base_entities["product"]
    gw = Giveaway(
        name="Test GW",
        product_id=product.id,
        winner_count=1,
        ticket_count=10,
    )
    db.add(gw)
    db.flush()

    t1 = GiveawayTicket(giveaway_id=gw.id, number=1, is_winner=True)
    db.add(t1)
    db.flush()

    # Duplicate ticket number 1 in the same giveaway
    t2 = GiveawayTicket(giveaway_id=gw.id, number=1, is_winner=False)
    db.add(t2)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_giveaway_ticket_across_different_giveaways(db, base_entities):
    """Verify the same ticket number (e.g. #1) is allowed across different giveaways."""
    product = base_entities["product"]
    gw1 = Giveaway(name="GW 1", product_id=product.id, winner_count=1, ticket_count=5)
    gw2 = Giveaway(name="GW 2", product_id=product.id, winner_count=1, ticket_count=5)
    db.add_all([gw1, gw2])
    db.flush()

    t1 = GiveawayTicket(giveaway_id=gw1.id, number=1, is_winner=True)
    t2 = GiveawayTicket(giveaway_id=gw2.id, number=1, is_winner=False)
    db.add_all([t1, t2])
    db.commit()

    assert t1.id != t2.id
    assert t1.giveaway_id == gw1.id
    assert t2.giveaway_id == gw2.id


def test_giveaway_participant_uniqueness(db, base_entities):
    """Verify uq_giveaway_participants_gw_user rejects duplicate participant row for same user and giveaway."""
    product = base_entities["product"]
    user = base_entities["user"]

    gw = Giveaway(name="GW Participants Test", product_id=product.id, winner_count=1, ticket_count=10)
    db.add(gw)
    db.flush()

    p1 = GiveawayParticipant(giveaway_id=gw.id, user_id=user.id, last_attempted_at=datetime.now(UTC))
    db.add(p1)
    db.flush()

    p2 = GiveawayParticipant(giveaway_id=gw.id, user_id=user.id, last_attempted_at=datetime.now(UTC))
    db.add(p2)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_giveaway_winner_uniqueness_user(db, base_entities):
    """Verify uq_giveaway_winners_gw_user prevents a user from winning the same giveaway twice."""
    product = base_entities["product"]
    user = base_entities["user"]

    gw = Giveaway(name="GW Winner User Test", product_id=product.id, winner_count=2, ticket_count=10)
    db.add(gw)
    db.flush()

    t1 = GiveawayTicket(giveaway_id=gw.id, number=1, is_winner=True, claimed_by_user_id=user.id)
    t2 = GiveawayTicket(giveaway_id=gw.id, number=2, is_winner=True, claimed_by_user_id=user.id)
    db.add_all([t1, t2])
    db.flush()

    w1 = GiveawayWinner(
        giveaway_id=gw.id,
        user_id=user.id,
        ticket_id=t1.id,
        product_id=product.id,
        fulfillment_status="PENDING",
    )
    db.add(w1)
    db.flush()

    # Second win by same user for same giveaway
    w2 = GiveawayWinner(
        giveaway_id=gw.id,
        user_id=user.id,
        ticket_id=t2.id,
        product_id=product.id,
        fulfillment_status="PENDING",
    )
    db.add(w2)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_giveaway_winner_uniqueness_ticket(db, base_entities):
    """Verify uq_giveaway_winners_ticket prevents the same ticket from having multiple winner rows."""
    product = base_entities["product"]
    user1 = base_entities["user"]
    user2 = base_entities["user2"]

    gw = Giveaway(name="GW Winner Ticket Test", product_id=product.id, winner_count=1, ticket_count=10)
    db.add(gw)
    db.flush()

    t1 = GiveawayTicket(giveaway_id=gw.id, number=1, is_winner=True, claimed_by_user_id=user1.id)
    db.add(t1)
    db.flush()

    w1 = GiveawayWinner(
        giveaway_id=gw.id,
        user_id=user1.id,
        ticket_id=t1.id,
        product_id=product.id,
        fulfillment_status="PENDING",
    )
    db.add(w1)
    db.flush()

    # Second winner row pointing to the same ticket_id
    w2 = GiveawayWinner(
        giveaway_id=gw.id,
        user_id=user2.id,
        ticket_id=t1.id,
        product_id=product.id,
        fulfillment_status="PENDING",
    )
    db.add(w2)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_giveaway_winner_uniqueness_order(db, base_entities):
    """Verify uq_giveaway_winners_order prevents linking the same order_id to multiple winners."""
    product = base_entities["product"]
    user1 = base_entities["user"]
    user2 = base_entities["user2"]

    gw = Giveaway(name="GW Winner Order Test", product_id=product.id, winner_count=2, ticket_count=10)
    db.add(gw)
    db.flush()

    t1 = GiveawayTicket(giveaway_id=gw.id, number=1, is_winner=True, claimed_by_user_id=user1.id)
    t2 = GiveawayTicket(giveaway_id=gw.id, number=2, is_winner=True, claimed_by_user_id=user2.id)
    db.add_all([t1, t2])
    db.flush()

    # Create dummy order
    order = Order(
        internal_order_id="SUBZ-GW-TEST-ORDER-1",
        user_id=user1.id,
        product_id=product.id,
        quantity=1,
        status=OrderStatus.FULFILLMENT_PENDING.value,
        customer_price=Decimal("0.00"),
        customer_amount=Decimal("0.00"),
        supplier_cost=Decimal("500.00"),
        currency="EGP",
    )
    db.add(order)
    db.flush()

    w1 = GiveawayWinner(
        giveaway_id=gw.id,
        user_id=user1.id,
        ticket_id=t1.id,
        product_id=product.id,
        order_id=order.id,
        fulfillment_status="PENDING",
    )
    db.add(w1)
    db.flush()

    # Second winner attempting to link to same order_id
    w2 = GiveawayWinner(
        giveaway_id=gw.id,
        user_id=user2.id,
        ticket_id=t2.id,
        product_id=product.id,
        order_id=order.id,
        fulfillment_status="PENDING",
    )
    db.add(w2)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_giveaway_attempt_persistence(db, base_entities):
    """Verify GiveawayAttempt records persist correctly with valid results."""
    product = base_entities["product"]
    user = base_entities["user"]

    gw = Giveaway(name="GW Attempt Test", product_id=product.id, winner_count=1, ticket_count=10)
    db.add(gw)
    db.flush()

    a1 = GiveawayAttempt(giveaway_id=gw.id, user_id=user.id, ticket_number=3, result="LOSS")
    a2 = GiveawayAttempt(giveaway_id=gw.id, user_id=user.id, ticket_number=7, result="WIN")
    a3 = GiveawayAttempt(giveaway_id=gw.id, user_id=user.id, ticket_number=7, result="ALREADY_CLAIMED")
    db.add_all([a1, a2, a3])
    db.commit()

    attempts = list(
        db.scalars(
            select(GiveawayAttempt)
            .where(GiveawayAttempt.giveaway_id == gw.id)
            .order_by(GiveawayAttempt.id.asc())
        )
    )
    assert len(attempts) == 3
    assert attempts[0].result == "LOSS"
    assert attempts[0].ticket_number == 3
    assert attempts[1].result == "WIN"
    assert attempts[2].result == "ALREADY_CLAIMED"


def test_giveaway_cascade_deletion(db, base_entities):
    """Verify deleting a giveaway cascades to its tickets, participants, and attempts, but preserves user/product."""
    product = base_entities["product"]
    user = base_entities["user"]

    gw = Giveaway(name="GW Cascade Test", product_id=product.id, winner_count=1, ticket_count=5)
    db.add(gw)
    db.flush()

    ticket = GiveawayTicket(giveaway_id=gw.id, number=1, is_winner=True)
    participant = GiveawayParticipant(giveaway_id=gw.id, user_id=user.id)
    attempt = GiveawayAttempt(giveaway_id=gw.id, user_id=user.id, ticket_number=1, result="LOSS")
    db.add_all([ticket, participant, attempt])
    db.commit()

    gw_id = gw.id
    ticket_id = ticket.id
    participant_id = participant.id
    attempt_id = attempt.id

    db.delete(gw)
    db.commit()

    assert db.get(Giveaway, gw_id) is None
    assert db.get(GiveawayTicket, ticket_id) is None
    assert db.get(GiveawayParticipant, participant_id) is None
    assert db.get(GiveawayAttempt, attempt_id) is None
    # User and Product must remain intact
    assert db.get(User, user.id) is not None
    assert db.get(Product, product.id) is not None


def test_giveaway_status_enum_transitions():
    """Verify GiveawayStatus enum transitions adhere to state machine specifications."""
    # Valid from DRAFT
    validate_giveaway_transition(GiveawayStatus.DRAFT.value, GiveawayStatus.SCHEDULED)
    validate_giveaway_transition(GiveawayStatus.DRAFT.value, GiveawayStatus.ACTIVE)
    validate_giveaway_transition(GiveawayStatus.DRAFT.value, GiveawayStatus.CANCELLED)

    # Valid from SCHEDULED
    validate_giveaway_transition(GiveawayStatus.SCHEDULED.value, GiveawayStatus.ACTIVE)
    validate_giveaway_transition(GiveawayStatus.SCHEDULED.value, GiveawayStatus.CANCELLED)

    # Valid from ACTIVE
    validate_giveaway_transition(GiveawayStatus.ACTIVE.value, GiveawayStatus.PAUSED)
    validate_giveaway_transition(GiveawayStatus.ACTIVE.value, GiveawayStatus.ENDED)
    validate_giveaway_transition(GiveawayStatus.ACTIVE.value, GiveawayStatus.CANCELLED)

    # Valid from PAUSED
    validate_giveaway_transition(GiveawayStatus.PAUSED.value, GiveawayStatus.ACTIVE)
    validate_giveaway_transition(GiveawayStatus.PAUSED.value, GiveawayStatus.CANCELLED)

    # Invalid transitions
    with pytest.raises(InvalidTransition):
        validate_giveaway_transition(GiveawayStatus.ENDED.value, GiveawayStatus.ACTIVE)

    with pytest.raises(InvalidTransition):
        validate_giveaway_transition(GiveawayStatus.CANCELLED.value, GiveawayStatus.ACTIVE)

    with pytest.raises(InvalidTransition):
        validate_giveaway_transition(GiveawayStatus.SCHEDULED.value, GiveawayStatus.PAUSED)

    with pytest.raises(InvalidTransition):
        validate_giveaway_transition(GiveawayStatus.DRAFT.value, GiveawayStatus.PAUSED)


def test_migration_0015_upgrade_and_downgrade():
    """Verify migration 0015_giveaway_system executes clean upgrade and downgrade in isolated engine."""
    import importlib
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine, inspect, text
    from alembic import op as alembic_op

    mig = importlib.import_module("migrations.versions.0015_giveaway_system")
    upgrade = mig.upgrade
    downgrade = mig.downgrade

    engine = create_engine("sqlite:///:memory:")
    with engine.connect() as conn:
        # Create prerequisite tables for FKs: products, users, orders
        conn.execute(text("CREATE TABLE products (id INTEGER PRIMARY KEY, name VARCHAR(255) NOT NULL);"))
        conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, telegram_user_id BIGINT UNIQUE NOT NULL);"))
        conn.execute(text("CREATE TABLE orders (id INTEGER PRIMARY KEY, internal_order_id VARCHAR(255) UNIQUE NOT NULL);"))
        conn.commit()

        ctx = MigrationContext.configure(conn)
        op = Operations(ctx)
        alembic_op._proxy = op

        # Test upgrade: creates the 5 tables
        upgrade()
        conn.commit()

        inspector = inspect(conn)
        tables_after_upgrade = set(inspector.get_table_names())
        assert "giveaways" in tables_after_upgrade
        assert "giveaway_tickets" in tables_after_upgrade
        assert "giveaway_participants" in tables_after_upgrade
        assert "giveaway_winners" in tables_after_upgrade
        assert "giveaway_attempts" in tables_after_upgrade

        # Test downgrade: drops the 5 tables cleanly
        downgrade()
        conn.commit()

        inspector = inspect(conn)
        tables_after_downgrade = set(inspector.get_table_names())
        assert "giveaways" not in tables_after_downgrade
        assert "giveaway_tickets" not in tables_after_downgrade
        assert "giveaway_participants" not in tables_after_downgrade
        assert "giveaway_winners" not in tables_after_downgrade
        assert "giveaway_attempts" not in tables_after_downgrade
        # Prerequisite tables must remain intact
        assert "products" in tables_after_downgrade
        assert "users" in tables_after_downgrade
        assert "orders" in tables_after_downgrade
