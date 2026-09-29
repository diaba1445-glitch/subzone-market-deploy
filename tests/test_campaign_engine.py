"""tests/test_campaign_engine.py

Comprehensive test suite for Promotional Campaigns & Weighted Raffle Engine.
Covers all 21 production verification scenarios:
1. campaign lifecycle
2. product prize snapshot
3. custom prize
4. additive qualification
5. minimum spend boundaries (Decimal precision)
6. referral qualification
7. idempotency
8. concurrent idempotency (100 simultaneous executions)
9. atomic participant updates (10 concurrent distinct events)
10. refund voiding
11. post-draw freeze
12. snapshot integrity
13. weighted selection (statistical verification)
14. multiple winners
15. multiple-win disabled
16. multiple-win enabled
17. draw concurrency (20 simultaneous draw requests)
18. draw uniqueness
19. commit/reveal verification & reproducibility
20. notification idempotency
21. claim lifecycle & claim reference
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import re
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.models import (
    Campaign,
    CampaignDraw,
    CampaignDrawSnapshot,
    CampaignEntry,
    CampaignParticipant,
    CampaignPrize,
    CampaignRule,
    CampaignWinner,
    NotificationDelivery,
    Order,
    Product,
    Provider,
    Referral,
    User,
    utc_now,
)
from app.services.campaign_service import (
    ALGORITHM_VERSION,
    CampaignService,
    CampaignServiceError,
    ConcurrencyError,
    NOTIFICATION_TYPE_CAMPAIGN_WINNER,
    deliver_pending_campaign_winner_notifications,
    generate_claim_reference,
    verify_draw_reproducibility,
)
from app.state_machine import (
    CampaignEntryStatus,
    CampaignRuleType,
    CampaignStatus,
    InvalidTransition,
    PrizeType,
    WinnerClaimStatus,
    validate_campaign_transition,
)


def create_thread_safe_session_factory():
    """Create a temporary file-based SQLite database with WAL mode for true multi-thread concurrency."""
    import os
    import tempfile
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker
    from app.db import Base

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


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def sample_provider(db):
    prov = Provider(name="Tech Supplies Ltd", slug="tech-supplies", is_active=True)
    db.add(prov)
    db.flush()
    return prov


@pytest.fixture()
def sample_product(db, sample_provider):
    prod = Product(
        provider_id=sample_provider.id,
        supplier_product_id="PROD-TECH-101",
        name="PlayStation 5 Pro",
        customer_price=Decimal("35000.00"),
        supplier_cost=Decimal("30000.00"),
        is_active=True,
        availability=True,
        display_order=1,
    )
    db.add(prod)
    db.flush()
    return prod


@pytest.fixture()
def sample_user(db):
    u = User(
        telegram_user_id=111111111,
        username="alice_wonder",
        first_name="Alice",
        registered_at=utc_now(),
        last_activity_at=utc_now(),
    )
    db.add(u)
    db.flush()
    return u


@pytest.fixture()
def sample_user_2(db):
    u = User(
        telegram_user_id=222222222,
        username="bob_builder",
        first_name="Bob",
        registered_at=utc_now(),
        last_activity_at=utc_now(),
    )
    db.add(u)
    db.flush()
    return u


@pytest.fixture()
def sample_user_3(db):
    u = User(
        telegram_user_id=333333333,
        username="charlie_brown",
        first_name="Charlie",
        registered_at=utc_now(),
        last_activity_at=utc_now(),
    )
    db.add(u)
    db.flush()
    return u


# ---------------------------------------------------------------------------
# 1. Campaign Lifecycle Transitions
# ---------------------------------------------------------------------------

def test_01_campaign_lifecycle_transitions(db):
    svc = CampaignService(db)
    now = utc_now()

    # Create campaign in DRAFT
    camp = svc.create_campaign(
        title="Spring Gala 2026",
        starts_at=now + timedelta(days=1),
        ends_at=now + timedelta(days=10),
        rules=[{"rule_type": "ANY_PURCHASE", "tickets_awarded": 1}],
        prizes=[{"rank": 1, "prize_type": "CUSTOM", "prize_title": "Grand Prize", "winner_count": 1}],
    )
    assert camp.status == CampaignStatus.DRAFT.value

    # Cannot activate without rules or prizes (test validation)
    empty_camp = svc.create_campaign(
        title="Empty Campaign",
        starts_at=now + timedelta(days=1),
        ends_at=now + timedelta(days=2),
    )
    with pytest.raises(CampaignServiceError, match="at least one qualification rule"):
        svc.activate_campaign(empty_camp.id)

    # Valid activation: future start -> SCHEDULED
    svc.activate_campaign(camp.id)
    assert camp.status == CampaignStatus.SCHEDULED.value

    # Start date arrives -> ACTIVE
    camp.starts_at = now - timedelta(hours=1)
    db.commit()
    svc.sync_campaign_lifecycle()
    db.refresh(camp)
    assert camp.status == CampaignStatus.ACTIVE.value

    # End date passes -> ENDED
    camp.ends_at = now - timedelta(minutes=1)
    db.commit()
    svc.sync_campaign_lifecycle()
    db.refresh(camp)
    assert camp.status == CampaignStatus.ENDED.value

    # Cannot jump from ENDED to invalid status
    with pytest.raises((InvalidTransition, CampaignServiceError)):
        svc.activate_campaign(camp.id)
    with pytest.raises(InvalidTransition):
        validate_campaign_transition(camp.status, CampaignStatus.ACTIVE)

    # Cancellation flow
    camp2 = svc.create_campaign(
        title="To Cancel",
        starts_at=now - timedelta(hours=1),
        ends_at=now + timedelta(days=1),
        rules=[{"rule_type": "ANY_PURCHASE", "tickets_awarded": 1}],
        prizes=[{"rank": 1, "prize_type": "CUSTOM", "prize_title": "P", "winner_count": 1}],
    )
    svc.activate_campaign(camp2.id)
    svc.cancel_campaign(camp2.id)
    assert camp2.status == CampaignStatus.CANCELLED.value


# ---------------------------------------------------------------------------
# 2. Product Prize Snapshot Immutability
# ---------------------------------------------------------------------------

def test_02_product_prize_snapshot_immutability(db, sample_product):
    svc = CampaignService(db)
    now = utc_now()

    camp = svc.create_campaign(
        title="PS5 Giveaway",
        starts_at=now - timedelta(days=1),
        ends_at=now + timedelta(days=5),
        rules=[{"rule_type": "ANY_PURCHASE", "tickets_awarded": 1}],
        prizes=[
            {
                "rank": 1,
                "prize_type": "PRODUCT",
                "product_id": sample_product.id,
                "winner_count": 1,
            }
        ],
    )
    prize = camp.prizes[0]
    assert prize.prize_title == "PlayStation 5 Pro"
    assert prize.product_id == sample_product.id

    # Mutate the store product catalog (rename, archive, re-price)
    sample_product.name = "PlayStation 6 NextGen Edition"
    sample_product.customer_price = Decimal("99999.00")
    sample_product.is_active = False
    db.commit()

    # The campaign prize snapshot remains immutable
    db.refresh(prize)
    assert prize.prize_title == "PlayStation 5 Pro"


# ---------------------------------------------------------------------------
# 3. Custom Prize
# ---------------------------------------------------------------------------

def test_03_custom_prize(db):
    svc = CampaignService(db)
    now = utc_now()

    camp = svc.create_campaign(
        title="Cash & Perks Promo",
        starts_at=now - timedelta(days=1),
        ends_at=now + timedelta(days=5),
        rules=[{"rule_type": "ANY_PURCHASE", "tickets_awarded": 1}],
        prizes=[
            {
                "rank": 1,
                "prize_type": "CUSTOM",
                "prize_title": "1000 EGP Cash via Support",
                "prize_description": "Manual claim at customer support desk",
                "winner_count": 2,
            }
        ],
    )
    prize = camp.prizes[0]
    assert prize.prize_type == "CUSTOM"
    assert prize.product_id is None
    assert prize.prize_title == "1000 EGP Cash via Support"
    assert prize.winner_count == 2


# ---------------------------------------------------------------------------
# 4. Multi-Rule Additive Qualification
# ---------------------------------------------------------------------------

def test_04_additive_qualification(db, sample_user, sample_product):
    svc = CampaignService(db)
    now = utc_now()

    camp = svc.create_campaign(
        title="Additive Rules Test",
        starts_at=now - timedelta(hours=2),
        ends_at=now + timedelta(days=5),
        rules=[
            {"rule_type": "ANY_PURCHASE", "tickets_awarded": 1},
            {"rule_type": "MIN_SPEND", "tickets_awarded": 3, "min_order_amount": 200},
        ],
        prizes=[{"rank": 1, "prize_type": "CUSTOM", "prize_title": "Prize", "winner_count": 1}],
    )
    svc.activate_campaign(camp.id)

    # Order of 250 EGP satisfies BOTH rules: ANY_PURCHASE (+1) and MIN_SPEND >= 200 (+3) = +4 tickets
    order = Order(
        user_id=sample_user.id,
        product_id=sample_product.id,
        internal_order_id="ORD-ADD-1",
        quantity=1,
        customer_price=Decimal("250.00"),
        customer_amount=Decimal("250.00"),
        supplier_cost=Decimal("150.00"),
        currency="EGP",
        status="FULFILLED",
        created_at=now,
    )
    db.add(order)
    db.flush()

    entries = svc.process_order_fulfilled(order)
    assert len(entries) == 2
    assert sum(e.tickets_count for e in entries) == 4

    part = db.scalar(
        select(CampaignParticipant).where(
            CampaignParticipant.campaign_id == camp.id,
            CampaignParticipant.user_id == sample_user.id,
        )
    )
    assert part.total_tickets == 4


# ---------------------------------------------------------------------------
# 5. Minimum Spend Decimal Boundaries
# ---------------------------------------------------------------------------

def test_05_minimum_spend_decimal_boundaries(db, sample_user, sample_product):
    svc = CampaignService(db)
    now = utc_now()

    camp = svc.create_campaign(
        title="Exact Boundary Test",
        starts_at=now - timedelta(hours=2),
        ends_at=now + timedelta(days=5),
        rules=[
            {"rule_type": "MIN_SPEND", "tickets_awarded": 2, "min_order_amount": Decimal("200.00")},
        ],
        prizes=[{"rank": 1, "prize_type": "CUSTOM", "prize_title": "Boundary Prize", "winner_count": 1}],
    )
    svc.activate_campaign(camp.id)

    # 199.99 EGP -> Strictly below threshold -> 0 tickets
    order_below = Order(
        user_id=sample_user.id,
        product_id=sample_product.id,
        internal_order_id="ORD-BOUND-199",
        quantity=1,
        customer_price=Decimal("199.99"),
        customer_amount=Decimal("199.99"),
        supplier_cost=Decimal("100.00"),
        currency="EGP",
        status="FULFILLED",
        created_at=now,
    )
    db.add(order_below)
    db.flush()
    assert len(svc.process_order_fulfilled(order_below)) == 0

    # 200.00 EGP -> Exactly at boundary -> 2 tickets
    order_exact = Order(
        user_id=sample_user.id,
        product_id=sample_product.id,
        internal_order_id="ORD-BOUND-200",
        quantity=1,
        customer_price=Decimal("200.00"),
        customer_amount=Decimal("200.00"),
        supplier_cost=Decimal("100.00"),
        currency="EGP",
        status="FULFILLED",
        created_at=now,
    )
    db.add(order_exact)
    db.flush()
    entries_exact = svc.process_order_fulfilled(order_exact)
    assert len(entries_exact) == 1
    assert entries_exact[0].tickets_count == 2

    # 200.01 EGP -> Strictly above boundary -> 2 tickets
    order_above = Order(
        user_id=sample_user.id,
        product_id=sample_product.id,
        internal_order_id="ORD-BOUND-201",
        quantity=1,
        customer_price=Decimal("200.01"),
        customer_amount=Decimal("200.01"),
        supplier_cost=Decimal("100.00"),
        currency="EGP",
        status="FULFILLED",
        created_at=now,
    )
    db.add(order_above)
    db.flush()
    entries_above = svc.process_order_fulfilled(order_above)
    assert len(entries_above) == 1
    assert entries_above[0].tickets_count == 2


# ---------------------------------------------------------------------------
# 6. Referral Qualification
# ---------------------------------------------------------------------------

def test_06_referral_qualification(db, sample_user, sample_user_2, sample_product):
    svc = CampaignService(db)
    now = utc_now()

    camp = svc.create_campaign(
        title="Referral Rewards",
        starts_at=now - timedelta(hours=1),
        ends_at=now + timedelta(days=7),
        rules=[
            {"rule_type": "REFERRAL_JOIN", "tickets_awarded": 2},
            {"rule_type": "REFERRAL_PURCHASE", "tickets_awarded": 5},
        ],
        prizes=[{"rank": 1, "prize_type": "CUSTOM", "prize_title": "Gift", "winner_count": 1}],
    )
    svc.activate_campaign(camp.id)

    # 1. Referral registers
    ref = Referral(referrer_id=sample_user.id, referee_id=sample_user_2.id, status="PENDING", created_at=now)
    db.add(ref)
    db.flush()

    join_entries = svc.process_referral_registered(ref)
    assert len(join_entries) == 1
    assert join_entries[0].tickets_count == 2
    assert join_entries[0].user_id == sample_user.id

    # 2. Referee purchases
    ref_order = Order(
        user_id=sample_user_2.id,
        product_id=sample_product.id,
        internal_order_id="ORD-REF-PURCHASE",
        quantity=1,
        customer_price=Decimal("300.00"),
        customer_amount=Decimal("300.00"),
        supplier_cost=Decimal("200.00"),
        currency="EGP",
        status="FULFILLED",
        created_at=now,
    )
    db.add(ref_order)
    db.flush()

    purchase_entries = svc.process_referral_purchased(ref, ref_order)
    assert len(purchase_entries) == 1
    assert purchase_entries[0].tickets_count == 5
    assert purchase_entries[0].user_id == sample_user.id

    part = db.scalar(
        select(CampaignParticipant).where(
            CampaignParticipant.campaign_id == camp.id,
            CampaignParticipant.user_id == sample_user.id,
        )
    )
    assert part.total_tickets == 7  # 2 + 5


# ---------------------------------------------------------------------------
# 7. Single-Threaded Idempotency
# ---------------------------------------------------------------------------

def test_07_idempotency(db, sample_user, sample_product):
    svc = CampaignService(db)
    now = utc_now()

    camp = svc.create_campaign(
        title="Idempotency Test",
        starts_at=now - timedelta(hours=1),
        ends_at=now + timedelta(days=1),
        rules=[{"rule_type": "ANY_PURCHASE", "tickets_awarded": 3}],
        prizes=[{"rank": 1, "prize_type": "CUSTOM", "prize_title": "P", "winner_count": 1}],
    )
    svc.activate_campaign(camp.id)

    order = Order(
        user_id=sample_user.id,
        product_id=sample_product.id,
        internal_order_id="ORD-IDEM-1",
        quantity=1,
        customer_price=Decimal("150.00"),
        customer_amount=Decimal("150.00"),
        supplier_cost=Decimal("100.00"),
        currency="EGP",
        status="FULFILLED",
        created_at=now,
    )
    db.add(order)
    db.flush()

    # Repeated calls must award tickets only once
    res1 = svc.process_order_fulfilled(order)
    assert len(res1) == 1
    assert res1[0].tickets_count == 3

    for _ in range(5):
        res_dup = svc.process_order_fulfilled(order)
        assert len(res_dup) == 0

    part = db.scalar(
        select(CampaignParticipant).where(
            CampaignParticipant.campaign_id == camp.id,
            CampaignParticipant.user_id == sample_user.id,
        )
    )
    assert part.total_tickets == 3


# ---------------------------------------------------------------------------
# 8. Real Concurrent Ticket Idempotency (100 Concurrent Executions)
# ---------------------------------------------------------------------------

def test_08_concurrent_idempotency_100_executions():
    Session, cleanup = create_thread_safe_session_factory()
    try:
        init_db = Session()
        now = utc_now()
        user = User(telegram_user_id=888111, username="concur_u8", first_name="ConcurUser8")
        provider = Provider(name="Prov8", slug="prov-8", is_active=True)
        init_db.add_all([user, provider])
        init_db.flush()

        product = Product(
            provider_id=provider.id,
            supplier_product_id="P-88",
            name="Prod 8",
            customer_price=Decimal("100.00"),
            supplier_cost=Decimal("50.00"),
            is_active=True,
        )
        init_db.add(product)
        init_db.flush()

        svc = CampaignService(init_db)
        camp = svc.create_campaign(
            title="Concurrent Idempotency",
            starts_at=now - timedelta(hours=1),
            ends_at=now + timedelta(days=1),
            rules=[{"rule_type": "ANY_PURCHASE", "tickets_awarded": 5}],
            prizes=[{"rank": 1, "prize_type": "CUSTOM", "prize_title": "P", "winner_count": 1}],
        )
        svc.activate_campaign(camp.id)

        order = Order(
            user_id=user.id,
            product_id=product.id,
            internal_order_id="ORD-CONCUR-100",
            quantity=1,
            customer_price=Decimal("500.00"),
            customer_amount=Decimal("500.00"),
            supplier_cost=Decimal("300.00"),
            currency="EGP",
            status="FULFILLED",
            created_at=now,
        )
        init_db.add(order)
        init_db.commit()

        order_id = order.id
        camp_id = camp.id
        user_id = user.id
        init_db.close()

        def worker_attempt():
            thread_db = Session()
            try:
                thread_svc = CampaignService(thread_db)
                thread_order = thread_db.get(Order, order_id)
                entries = thread_svc.process_order_fulfilled(thread_order)
                thread_db.commit()
                return len(entries)
            finally:
                thread_db.close()

        # Run 100 concurrent executions for the exact same order event
        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
            futures = [executor.submit(worker_attempt) for _ in range(100)]
            results = [f.result() for f in futures]

        # Exactly 1 execution must succeed in awarding tickets
        assert sum(results) == 1

        verify_db = Session()
        entries_count = verify_db.scalar(
            select(func.count(CampaignEntry.id)).where(
                CampaignEntry.campaign_id == camp_id,
                CampaignEntry.source_id == str(order_id),
            )
        )
        assert entries_count == 1

        part = verify_db.scalar(
            select(CampaignParticipant).where(
                CampaignParticipant.campaign_id == camp_id,
                CampaignParticipant.user_id == user_id,
            )
        )
        assert part.total_tickets == 5
        verify_db.close()
    finally:
        cleanup()


# ---------------------------------------------------------------------------
# 9. Atomic Participant Aggregation Under Concurrency (No Lost Updates)
# ---------------------------------------------------------------------------

def test_09_atomic_participant_updates():
    Session, cleanup = create_thread_safe_session_factory()
    try:
        init_db = Session()
        now = utc_now()
        user = User(telegram_user_id=999111, username="concur_u9", first_name="ConcurUser9")
        provider = Provider(name="Prov9", slug="prov-9", is_active=True)
        init_db.add_all([user, provider])
        init_db.flush()

        product = Product(
            provider_id=provider.id,
            supplier_product_id="P-99",
            name="Prod 9",
            customer_price=Decimal("100.00"),
            supplier_cost=Decimal("50.00"),
            is_active=True,
        )
        init_db.add(product)
        init_db.flush()

        svc = CampaignService(init_db)
        camp = svc.create_campaign(
            title="Atomic Aggregation Test",
            starts_at=now - timedelta(hours=1),
            ends_at=now + timedelta(days=1),
            rules=[{"rule_type": "ANY_PURCHASE", "tickets_awarded": 2}],
            prizes=[{"rank": 1, "prize_type": "CUSTOM", "prize_title": "P", "winner_count": 1}],
        )
        svc.activate_campaign(camp.id)

        orders = []
        for i in range(10):
            o = Order(
                user_id=user.id,
                product_id=product.id,
                internal_order_id=f"ORD-DISTINCT-{i}",
                quantity=1,
                customer_price=Decimal("100.00"),
                customer_amount=Decimal("100.00"),
                supplier_cost=Decimal("50.00"),
                currency="EGP",
                status="FULFILLED",
                created_at=now,
            )
            init_db.add(o)
            orders.append(o)
        init_db.commit()

        order_ids = [o.id for o in orders]
        camp_id = camp.id
        user_id = user.id
        init_db.close()

        def award_order(order_id: int):
            thread_db = Session()
            try:
                thread_svc = CampaignService(thread_db)
                thread_order = thread_db.get(Order, order_id)
                thread_svc.process_order_fulfilled(thread_order)
                thread_db.commit()
            finally:
                thread_db.close()

        # Process all 10 distinct orders concurrently
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
            futures = [executor.submit(award_order, oid) for oid in order_ids]
            concurrent.futures.wait(futures)

        verify_db = Session()
        part = verify_db.scalar(
            select(CampaignParticipant).where(
                CampaignParticipant.campaign_id == camp_id,
                CampaignParticipant.user_id == user_id,
            )
        )
        # 10 orders * 2 tickets = 20 tickets strictly (no lost updates)
        assert part.total_tickets == 20
        verify_db.close()
    finally:
        cleanup()


# ---------------------------------------------------------------------------
# 10. Refund Voiding
# ---------------------------------------------------------------------------

def test_10_refund_voiding(db, sample_user, sample_product):
    svc = CampaignService(db)
    now = utc_now()

    camp = svc.create_campaign(
        title="Refund Voiding",
        starts_at=now - timedelta(hours=1),
        ends_at=now + timedelta(days=1),
        rules=[{"rule_type": "ANY_PURCHASE", "tickets_awarded": 3}],
        prizes=[{"rank": 1, "prize_type": "CUSTOM", "prize_title": "P", "winner_count": 1}],
    )
    svc.activate_campaign(camp.id)

    order = Order(
        user_id=sample_user.id,
        product_id=sample_product.id,
        internal_order_id="ORD-REFUND-1",
        quantity=1,
        customer_price=Decimal("100.00"),
        customer_amount=Decimal("100.00"),
        supplier_cost=Decimal("50.00"),
        currency="EGP",
        status="FULFILLED",
        created_at=now,
    )
    db.add(order)
    db.flush()
    svc.process_order_fulfilled(order)

    part = db.scalar(select(CampaignParticipant).where(CampaignParticipant.campaign_id == camp.id))
    assert part.total_tickets == 3

    # Void on refund
    order.status = "REFUNDED"
    voided = svc.process_order_voided(order, void_reason="ORDER_REFUNDED")
    assert voided == 1

    entry = db.scalar(select(CampaignEntry).where(CampaignEntry.source_id == str(order.id)))
    assert entry.status == CampaignEntryStatus.VOIDED.value
    assert entry.void_reason == "ORDER_REFUNDED"

    db.refresh(part)
    assert part.total_tickets == 0


# ---------------------------------------------------------------------------
# 11. Post-Draw Freeze Protection
# ---------------------------------------------------------------------------

def test_11_post_draw_freeze(db, sample_user, sample_user_2, sample_product):
    svc = CampaignService(db)
    now = utc_now()

    camp = svc.create_campaign(
        title="Freeze Invariant Test",
        starts_at=now - timedelta(days=2),
        ends_at=now - timedelta(minutes=5),
        rules=[{"rule_type": "ANY_PURCHASE", "tickets_awarded": 10}],
        prizes=[{"rank": 1, "prize_type": "CUSTOM", "prize_title": "P", "winner_count": 1}],
    )
    camp.status = CampaignStatus.ENDED.value
    db.commit()

    order_a = Order(
        user_id=sample_user.id,
        product_id=sample_product.id,
        internal_order_id="ORD-USER-A",
        quantity=1,
        customer_price=Decimal("100.00"),
        customer_amount=Decimal("100.00"),
        supplier_cost=Decimal("50.00"),
        currency="EGP",
        status="FULFILLED",
        created_at=now,
    )
    db.add(order_a)
    db.flush()

    p1 = CampaignParticipant(campaign_id=camp.id, user_id=sample_user.id, total_tickets=10)
    p2 = CampaignParticipant(campaign_id=camp.id, user_id=sample_user_2.id, total_tickets=5)
    entry_a = CampaignEntry(
        campaign_id=camp.id,
        user_id=sample_user.id,
        tickets_count=10,
        source_type="ORDER",
        source_id=str(order_a.id),
        status=CampaignEntryStatus.ACTIVE.value,
        created_at=now,
    )
    db.add_all([p1, p2, entry_a])
    db.commit()

    # Stage 1: commits Campaign=DRAWING + Snapshot (immutable freeze boundary).
    stage1_res = svc.execute_draw(camp.id)
    # Stage 2: winner selection and reveal (needed to complete draw for test integrity).
    svc.execute_draw_stage2(stage1_res["draw_id"])
    snapshot = db.scalar(select(CampaignDrawSnapshot).where(CampaignDrawSnapshot.campaign_id == camp.id))
    original_snapshot_hash = snapshot.snapshot_hash
    original_snapshot_data = list(snapshot.snapshot_data)

    # Post-draw: order A is refunded.
    # Snapshot exists (committed in Stage 1) -> REVERSED (post-snapshot path), NOT silently skipped.
    order_a.status = "REFUNDED"
    reversed_count = svc.process_order_voided(order_a, void_reason="LATE_REFUND")
    assert reversed_count == 1  # Entry is REVERSED (post-snapshot boundary)

    # Historical snapshot is unchanged
    db.refresh(snapshot)
    assert snapshot.snapshot_hash == original_snapshot_hash
    assert snapshot.snapshot_data == original_snapshot_data


# ---------------------------------------------------------------------------
# 12. Snapshot Integrity & Canonical Hashing
# ---------------------------------------------------------------------------

def test_12_snapshot_integrity(db, sample_user, sample_user_2):
    svc = CampaignService(db)
    now = utc_now()

    camp = svc.create_campaign(
        title="Snapshot Integrity",
        starts_at=now - timedelta(days=2),
        ends_at=now - timedelta(minutes=1),
        rules=[{"rule_type": "ANY_PURCHASE", "tickets_awarded": 1}],
        prizes=[{"rank": 1, "prize_type": "CUSTOM", "prize_title": "Prize", "winner_count": 1}],
    )
    camp.status = CampaignStatus.ENDED.value
    db.commit()

    p1 = CampaignParticipant(campaign_id=camp.id, user_id=sample_user.id, total_tickets=3)
    p2 = CampaignParticipant(campaign_id=camp.id, user_id=sample_user_2.id, total_tickets=7)
    db.add_all([p1, p2])
    db.commit()

    stage1_res = svc.execute_draw(camp.id)
    draw_res = svc.execute_draw_stage2(stage1_res["draw_id"])
    snapshot = db.scalar(select(CampaignDrawSnapshot).where(CampaignDrawSnapshot.campaign_id == camp.id))

    # Verify cumulative intervals sorted strictly by user_id
    intervals = snapshot.snapshot_data
    assert len(intervals) == 2
    assert intervals[0]["user_id"] == min(sample_user.id, sample_user_2.id)
    assert intervals[0]["start"] == 1
    assert intervals[1]["end"] == 10

    # Verify canonical SHA-256 hash
    import json
    canonical = json.dumps(intervals, sort_keys=True)
    assert snapshot.snapshot_hash == hashlib.sha256(canonical.encode()).hexdigest()


# ---------------------------------------------------------------------------
# 13. Weighted Selection Statistical Distribution
# ---------------------------------------------------------------------------

def test_13_weighted_selection(db, sample_user, sample_user_2, sample_user_3):
    svc = CampaignService(db)
    now = utc_now()

    camp = svc.create_campaign(
        title="Weighted Probability Test",
        starts_at=now - timedelta(days=1),
        ends_at=now - timedelta(minutes=1),
        rules=[{"rule_type": "ANY_PURCHASE", "tickets_awarded": 1}],
        prizes=[{"rank": 1, "prize_type": "CUSTOM", "prize_title": "Grand Prize", "winner_count": 1}],
    )
    camp.status = CampaignStatus.ENDED.value

    # User 1: 1 ticket (10%)
    # User 2: 9 tickets (90%)
    # User 3: 0 tickets (0%)
    p1 = CampaignParticipant(campaign_id=camp.id, user_id=sample_user.id, total_tickets=1)
    p2 = CampaignParticipant(campaign_id=camp.id, user_id=sample_user_2.id, total_tickets=9)
    p3 = CampaignParticipant(campaign_id=camp.id, user_id=sample_user_3.id, total_tickets=0)
    db.add_all([p1, p2, p3])
    db.commit()

    intervals, total_tickets = svc._build_cumulative_intervals(camp.id)
    assert total_tickets == 10
    # 0-ticket users must NOT be in intervals
    assert len(intervals) == 2
    assert all(i["tickets"] > 0 for i in intervals)

    # Run 200 pseudo-draw selections with distinct entropy seeds
    prize = camp.prizes[0]
    u1_wins = 0
    u2_wins = 0

    for seed_idx in range(200):
        secret = hashlib.sha256(f"seed_{seed_idx}".encode()).hexdigest()
        w = svc._select_winners_in_memory(
            intervals=intervals,
            total_tickets=total_tickets,
            prizes=[prize],
            draw_secret=secret,
            snapshot_hash=f"hash_{seed_idx}",
            allow_multiple_wins=False,
        )
        if w[0]["user_id"] == sample_user.id:
            u1_wins += 1
        elif w[0]["user_id"] == sample_user_2.id:
            u2_wins += 1

    # User 2 has 90% probability, must win significantly more than User 1
    assert u2_wins > 140
    assert u1_wins < 60
    assert u1_wins + u2_wins == 200


# ---------------------------------------------------------------------------
# 14. Multiple Winners
# ---------------------------------------------------------------------------

def test_14_multiple_winners(db, sample_user, sample_user_2, sample_user_3):
    svc = CampaignService(db)
    now = utc_now()

    camp = svc.create_campaign(
        title="Multi-Winner Draw",
        starts_at=now - timedelta(days=1),
        ends_at=now - timedelta(minutes=1),
        rules=[{"rule_type": "ANY_PURCHASE", "tickets_awarded": 1}],
        prizes=[
            {"rank": 1, "prize_type": "CUSTOM", "prize_title": "Top Tier", "winner_count": 3},
        ],
    )
    camp.status = CampaignStatus.ENDED.value

    p1 = CampaignParticipant(campaign_id=camp.id, user_id=sample_user.id, total_tickets=10)
    p2 = CampaignParticipant(campaign_id=camp.id, user_id=sample_user_2.id, total_tickets=10)
    p3 = CampaignParticipant(campaign_id=camp.id, user_id=sample_user_3.id, total_tickets=10)
    db.add_all([p1, p2, p3])
    db.commit()

    stage1_res = svc.execute_draw(camp.id)
    draw_res = svc.execute_draw_stage2(stage1_res["draw_id"])
    assert len(draw_res["winners"]) == 3
    assert len(set(w["user_id"] for w in draw_res["winners"])) == 3


# ---------------------------------------------------------------------------
# 15. Multiple-Win Disabled (Distinct Winners Enforced)
# ---------------------------------------------------------------------------

def test_15_multiple_win_disabled(db, sample_user, sample_user_2):
    svc = CampaignService(db)
    now = utc_now()

    camp = svc.create_campaign(
        title="No Multiple Wins",
        starts_at=now - timedelta(days=1),
        ends_at=now - timedelta(minutes=1),
        rules=[{"rule_type": "ANY_PURCHASE", "tickets_awarded": 1}],
        prizes=[
            {"rank": 1, "prize_type": "CUSTOM", "prize_title": "1st Prize", "winner_count": 1},
            {"rank": 2, "prize_type": "CUSTOM", "prize_title": "2nd Prize", "winner_count": 1},
        ],
        allow_multiple_wins_per_user=False,
    )
    camp.status = CampaignStatus.ENDED.value

    # User 1 has overwhelmingly more tickets (99 vs 1)
    p1 = CampaignParticipant(campaign_id=camp.id, user_id=sample_user.id, total_tickets=99)
    p2 = CampaignParticipant(campaign_id=camp.id, user_id=sample_user_2.id, total_tickets=1)
    db.add_all([p1, p2])
    db.commit()

    stage1_res = svc.execute_draw(camp.id)
    draw_res = svc.execute_draw_stage2(stage1_res["draw_id"])
    winner_users = [w["user_id"] for w in draw_res["winners"]]
    assert len(winner_users) == 2
    # Both users must win exactly once: User 1 cannot win both positions!
    assert set(winner_users) == {sample_user.id, sample_user_2.id}


# ---------------------------------------------------------------------------
# 16. Multiple-Win Enabled
# ---------------------------------------------------------------------------

def test_16_multiple_win_enabled(db, sample_user, sample_user_2):
    svc = CampaignService(db)
    now = utc_now()

    camp = svc.create_campaign(
        title="Allow Multiple Wins",
        starts_at=now - timedelta(days=1),
        ends_at=now - timedelta(minutes=1),
        rules=[{"rule_type": "ANY_PURCHASE", "tickets_awarded": 1}],
        prizes=[
            {"rank": 1, "prize_type": "CUSTOM", "prize_title": "Prize A", "winner_count": 1},
            {"rank": 2, "prize_type": "CUSTOM", "prize_title": "Prize B", "winner_count": 1},
        ],
        allow_multiple_wins_per_user=True,
    )
    camp.status = CampaignStatus.ENDED.value

    # Only User 1 has tickets
    p1 = CampaignParticipant(campaign_id=camp.id, user_id=sample_user.id, total_tickets=50)
    db.add(p1)
    db.commit()

    stage1_res = svc.execute_draw(camp.id)
    draw_res = svc.execute_draw_stage2(stage1_res["draw_id"])
    winner_users = [w["user_id"] for w in draw_res["winners"]]
    assert len(winner_users) == 2
    # User 1 won both prizes because multiple wins are permitted
    assert winner_users == [sample_user.id, sample_user.id]


# ---------------------------------------------------------------------------
# 17. Real Draw Concurrency (20 Simultaneous Requests)
# ---------------------------------------------------------------------------

def test_17_draw_concurrency_20_requests():
    Session, cleanup = create_thread_safe_session_factory()
    try:
        init_db = Session()
        now = utc_now()
        u1 = User(telegram_user_id=777111, username="u17_a", first_name="U17A")
        u2 = User(telegram_user_id=777222, username="u17_b", first_name="U17B")
        init_db.add_all([u1, u2])
        init_db.flush()

        svc = CampaignService(init_db)
        camp = svc.create_campaign(
            title="Draw Concurrency 20",
            starts_at=now - timedelta(days=1),
            ends_at=now - timedelta(minutes=1),
            rules=[{"rule_type": "ANY_PURCHASE", "tickets_awarded": 1}],
            prizes=[{"rank": 1, "prize_type": "CUSTOM", "prize_title": "Jackpot", "winner_count": 1}],
        )
        camp.status = CampaignStatus.ENDED.value

        p1 = CampaignParticipant(campaign_id=camp.id, user_id=u1.id, total_tickets=10)
        p2 = CampaignParticipant(campaign_id=camp.id, user_id=u2.id, total_tickets=10)
        init_db.add_all([p1, p2])
        init_db.commit()

        camp_id = camp.id
        init_db.close()

        def draw_worker(worker_id: int):
            thread_db = Session()
            try:
                thread_svc = CampaignService(thread_db)
                s1 = thread_svc.execute_draw(camp_id, triggered_by=f"WORKER_{worker_id}")
                thread_svc.execute_draw_stage2(s1["draw_id"])
                return ("SUCCESS", s1["draw_id"])
            except ConcurrencyError:
                return ("CONCURRENCY_ERROR", None)
            except Exception as e:
                return ("ERROR", str(e))
            finally:
                thread_db.close()

        # Launch 20 simultaneous draw requests for the exact same campaign
        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
            futures = [executor.submit(draw_worker, i) for i in range(20)]
            results = [f.result() for f in futures]

        successes = [r for r in results if r[0] == "SUCCESS"]
        concurrency_errors = [r for r in results if r[0] == "CONCURRENCY_ERROR"]

        # Exactly 1 request succeeds
        assert len(successes) == 1
        # All 19 other requests cleanly raise ConcurrencyError
        assert len(concurrency_errors) == 19

        # Database has exactly 1 draw record and 1 set of winners
        verify_db = Session()
        draws_count = verify_db.scalar(select(func.count(CampaignDraw.id)).where(CampaignDraw.campaign_id == camp_id))
        assert draws_count == 1

        winners_count = verify_db.scalar(select(func.count(CampaignWinner.id)).where(CampaignWinner.campaign_id == camp_id))
        assert winners_count == 1
        verify_db.close()
    finally:
        cleanup()


# ---------------------------------------------------------------------------
# 18. Draw Uniqueness Enforced by Database
# ---------------------------------------------------------------------------

def test_18_draw_uniqueness_db_constraint(db, sample_user):
    svc = CampaignService(db)
    now = utc_now()

    camp = svc.create_campaign(
        title="Uniqueness Check",
        starts_at=now - timedelta(days=1),
        ends_at=now - timedelta(minutes=1),
        rules=[{"rule_type": "ANY_PURCHASE", "tickets_awarded": 1}],
        prizes=[{"rank": 1, "prize_type": "CUSTOM", "prize_title": "Gold", "winner_count": 1}],
    )
    camp.status = CampaignStatus.ENDED.value
    p = CampaignParticipant(campaign_id=camp.id, user_id=sample_user.id, total_tickets=5)
    db.add(p)
    db.commit()

    # First draw: Stage 1 commits Campaign=DRAWING + snapshot + commitment
    s1 = svc.execute_draw(camp.id)
    assert s1["status"] == "DRAWING"
    # Stage 2: winner selection and reveal -> Campaign=DRAWN
    s2 = svc.execute_draw_stage2(s1["draw_id"])
    assert s2["status"] == "COMPLETED"

    # Subsequent Stage 1 call fails: Campaign is now DRAWN, not ACTIVE/ENDED
    with pytest.raises(ConcurrencyError):
        svc.execute_draw(camp.id)


# ---------------------------------------------------------------------------
# 19. Commit/Reveal Verification & Independent Reproducibility
# ---------------------------------------------------------------------------

def test_19_commit_reveal_reproducibility(db, sample_user, sample_user_2, sample_user_3):
    svc = CampaignService(db)
    now = utc_now()

    camp = svc.create_campaign(
        title="Auditable Commit/Reveal",
        starts_at=now - timedelta(days=3),
        ends_at=now - timedelta(minutes=1),
        rules=[{"rule_type": "ANY_PURCHASE", "tickets_awarded": 1}],
        prizes=[
            {"rank": 1, "prize_type": "CUSTOM", "prize_title": "1st Prize", "winner_count": 1},
            {"rank": 2, "prize_type": "CUSTOM", "prize_title": "2nd Prize", "winner_count": 1},
        ],
        allow_multiple_wins_per_user=False,
    )
    camp.status = CampaignStatus.ENDED.value

    p1 = CampaignParticipant(campaign_id=camp.id, user_id=sample_user.id, total_tickets=15)
    p2 = CampaignParticipant(campaign_id=camp.id, user_id=sample_user_2.id, total_tickets=25)
    p3 = CampaignParticipant(campaign_id=camp.id, user_id=sample_user_3.id, total_tickets=10)
    db.add_all([p1, p2, p3])
    db.commit()

    s1 = svc.execute_draw(camp.id)
    draw_res = svc.execute_draw_stage2(s1["draw_id"])

    commit_hash = draw_res["commit_hash"]
    revealed_secret = draw_res["revealed_secret"]
    snapshot_hash = draw_res["snapshot_hash"]
    algo_version = draw_res["algorithm_version"]

    # 1. Verify commit_hash matches SHA-256(campaign_id:snapshot_hash:revealed_secret:algo)
    expected_commit = hashlib.sha256(f"{camp.id}:{snapshot_hash}:{revealed_secret}:{algo_version}".encode()).hexdigest()
    assert commit_hash == expected_commit

    # 2. Independent verifier re-executes derivation without DB
    snapshot = db.scalar(select(CampaignDrawSnapshot).where(CampaignDrawSnapshot.campaign_id == camp.id))
    prizes_data = [{"id": p.id, "rank": p.rank, "winner_count": p.winner_count} for p in camp.prizes]

    reproduced = verify_draw_reproducibility(
        snapshot_data=snapshot.snapshot_data,
        revealed_secret=revealed_secret,
        snapshot_hash=snapshot_hash,
        prizes_data=prizes_data,
        allow_multiple_wins=False,
        algorithm_version=algo_version,
    )

    # 3. Reproduced winners match executed winners exactly
    actual_winners = draw_res["winners"]
    assert len(reproduced) == len(actual_winners)
    for rep, act in zip(reproduced, actual_winners):
        assert rep["prize_id"] == act["prize_id"]
        assert rep["user_id"] == act["user_id"]
        assert rep["winning_ticket_number"] == act["winning_ticket_number"]


# ---------------------------------------------------------------------------
# 20. Notification Delivery Idempotency
# ---------------------------------------------------------------------------

@pytest.mark.asyncio()
async def test_20_notification_idempotency(db, sample_user):
    svc = CampaignService(db)
    now = utc_now()

    camp = svc.create_campaign(
        title="Notification Idem",
        starts_at=now - timedelta(days=1),
        ends_at=now - timedelta(minutes=1),
        rules=[{"rule_type": "ANY_PURCHASE", "tickets_awarded": 1}],
        prizes=[{"rank": 1, "prize_type": "CUSTOM", "prize_title": "Grand Prize", "winner_count": 1}],
    )
    camp.status = CampaignStatus.ENDED.value
    p = CampaignParticipant(campaign_id=camp.id, user_id=sample_user.id, total_tickets=5)
    db.add(p)
    db.commit()

    _s1 = svc.execute_draw(camp.id)
    draw_res = svc.execute_draw_stage2(_s1["draw_id"])
    winner_id = draw_res["winners"][0]["winner_id"]

    sent_messages: list[tuple[int, str]] = []

    class MockSender:
        def send_message(self, chat_id: int, text: str):
            sent_messages.append((chat_id, text))

        def send_photo(self, chat_id: int, photo: str, caption: str = ""):
            sent_messages.append((chat_id, caption))

    mock_sender = MockSender()
    settings = Settings()

    # Pass 1: Delivers 1 message
    delivered_first = await deliver_pending_campaign_winner_notifications(db, mock_sender, settings)
    assert delivered_first == 1
    assert len(sent_messages) == 1

    # Pass 2 & 3: Worker runs again (simulating duplicate cron jobs or restarts)
    delivered_second = await deliver_pending_campaign_winner_notifications(db, mock_sender, settings)
    assert delivered_second == 0
    delivered_third = await deliver_pending_campaign_winner_notifications(db, mock_sender, settings)
    assert delivered_third == 0

    # Still exactly 1 message was ever sent
    assert len(sent_messages) == 1


# ---------------------------------------------------------------------------
# 21. Claim Lifecycle & Human-Friendly Claim Reference
# ---------------------------------------------------------------------------

def test_21_claim_lifecycle_and_claim_reference(db, sample_user):
    svc = CampaignService(db)
    now = utc_now()

    # Test claim reference generator
    ref = generate_claim_reference()
    assert re.match(r"^[A-Z]{2}-[2-9A-HJ-NP-Z]{6}$", ref)
    assert "0" not in ref and "O" not in ref and "1" not in ref and "I" not in ref

    camp = svc.create_campaign(
        title="Claim Lifecycle Test",
        starts_at=now - timedelta(days=1),
        ends_at=now - timedelta(minutes=1),
        rules=[{"rule_type": "ANY_PURCHASE", "tickets_awarded": 1}],
        prizes=[{"rank": 1, "prize_type": "CUSTOM", "prize_title": "VIP Pass", "winner_count": 1}],
    )
    camp.status = CampaignStatus.ENDED.value
    p = CampaignParticipant(campaign_id=camp.id, user_id=sample_user.id, total_tickets=5)
    db.add(p)
    db.commit()

    _s1 = svc.execute_draw(camp.id)
    draw_res = svc.execute_draw_stage2(_s1["draw_id"])
    winner_id = draw_res["winners"][0]["winner_id"]
    winner = db.get(CampaignWinner, winner_id)

    # Initial state
    assert winner.fulfillment_status == WinnerClaimStatus.PENDING_CLAIM.value
    assert winner.claim_reference is not None
    assert re.match(r"^[A-Z]{2}-[2-9A-HJ-NP-Z]{6}$", winner.claim_reference)
    assert winner.claimed_at is None

    # Transition 1: PENDING_CLAIM -> CONTACTED
    svc.update_winner_claim(winner.id, target_status=WinnerClaimStatus.CONTACTED.value, admin_notes="User sent DM")
    db.refresh(winner)
    assert winner.fulfillment_status == WinnerClaimStatus.CONTACTED.value
    assert winner.admin_notes == "User sent DM"
    assert winner.claimed_at is None

    # Transition 2: CONTACTED -> CLAIMED
    svc.update_winner_claim(winner.id, target_status=WinnerClaimStatus.CLAIMED.value, admin_notes="Prize given")
    db.refresh(winner)
    assert winner.fulfillment_status == WinnerClaimStatus.CLAIMED.value
    assert winner.claimed_at is not None

    # Transition 3: PENDING_CLAIM -> CANCELLED on another winner
    winner2 = CampaignWinner(
        draw_id=winner.draw_id,
        campaign_id=camp.id,
        user_id=sample_user.id,
        prize_id=winner.prize_id,
        winning_ticket_number=99,
        claim_reference=generate_claim_reference(),
        fulfillment_status=WinnerClaimStatus.PENDING_CLAIM.value,
        created_at=now,
    )
    db.add(winner2)
    db.commit()

    svc.update_winner_claim(winner2.id, target_status=WinnerClaimStatus.CANCELLED.value, admin_notes="No response after 14 days")
    db.refresh(winner2)
    assert winner2.fulfillment_status == WinnerClaimStatus.CANCELLED.value
    assert winner2.admin_notes == "No response after 14 days"
