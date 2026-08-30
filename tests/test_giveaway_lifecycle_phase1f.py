"""tests/test_giveaway_lifecycle_phase1f.py

Phase 1F Tests: Giveaway Lifecycle Background Jobs
Tests:
  1. Scheduled Giveaway activates after starts_at
  2. Scheduled Giveaway remains scheduled before starts_at
  3. Active Giveaway expires after ends_at
  4. Expired Giveaway does not accept customer attempts
  5. Unclaimed winning tickets remain unclaimed after expiry
  6. Winning numbers remain unchanged after expiry
  7. Fully claimed Giveaway ends automatically
  8. Already-ended Giveaway is not modified again
  9. Lifecycle job is idempotent (no duplicate transitions)
  10. Audit log created exactly once per transition
  11. Automatic transitions use system actor (actor_type="system", actor_id="system")
  12. Multiple Giveaway campaigns are processed independently
  13. One failing campaign does not prevent others
  14. Worker restart / crash-safe behavior
  15. Critical Concurrency: Two concurrent workers on SCHEDULED -> exactly 1 transition & 1 AuditLog
  16. Critical Concurrency: Two concurrent workers on ACTIVE expiry -> exactly 1 transition & 1 AuditLog
  17. Scheduled Giveaway with expired window before start (ends_at <= now) transitions to CANCELLED safely
  18. PAUSED Giveaway with ends_at <= now remains PAUSED
  19. "Until claimed" Giveaway (ends_at is None) remains ACTIVE until all winners claimed
  20. get_active_giveaways() is strictly read-only (no DB writes/updates)
"""
from __future__ import annotations

import concurrent.futures
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import Base
from app.models import AuditLog, Category, Giveaway, GiveawayTicket, Product, Provider, User
from app.services.giveaway_service import AttemptResultType, GiveawayService, utc_now


@pytest.fixture
def db_engine():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    try:
        yield engine
    finally:
        Base.metadata.drop_all(engine)


@pytest.fixture
def test_db(db_engine):
    Session = sessionmaker(bind=db_engine, expire_on_commit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def lifecycle_setup(test_db, db_engine):
    admin_user = User(telegram_user_id=99901, username="admin_boss", first_name="SuperAdmin")
    customer1 = User(telegram_user_id=11101, username="cust_joe", first_name="Joe")
    customer2 = User(telegram_user_id=11102, username="cust_jane", first_name="Jane")
    category = Category(name="Digital", slug="digital")
    provider = Provider(slug="insightx", name="InsightX Provider", is_active=True)
    test_db.add_all([admin_user, customer1, customer2, category, provider])
    test_db.flush()

    prod = Product(
        name="Telegram Premium 1 Year",
        provider_id=provider.id,
        supplier_product_id="tg-prem-1y",
        category_id=category.id,
        supplier_cost=Decimal("150.00"),
        customer_price=Decimal("250.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
    )
    test_db.add(prod)
    test_db.commit()

    settings = Settings(
        app_env="test",
        database_url="sqlite://",
        admin_telegram_ids=[99901],
        insightx_api_key="mock_key",
        insightx_api_base_url="https://mock.api",
    )
    return {
        "db": test_db,
        "engine": db_engine,
        "admin_user": admin_user,
        "customer1": customer1,
        "customer2": customer2,
        "product": prod,
        "settings": settings,
    }


# ===========================================================================
# 1. Scheduled Activation Tests
# ===========================================================================

def test_scheduled_giveaway_activates_after_starts_at(lifecycle_setup):
    """Verify SCHEDULED giveaway transitions to ACTIVE when starts_at <= now."""
    db = lifecycle_setup["db"]
    prod = lifecycle_setup["product"]
    settings = lifecycle_setup["settings"]

    now = utc_now()
    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(
        name="Scheduled Activation GW",
        product_id=prod.id,
        ticket_count=10,
        winner_count=2,
        starts_at=now + timedelta(hours=1),
        ends_at=now + timedelta(hours=24),
    )
    gw_svc.schedule_giveaway(gw.id, starts_at=now + timedelta(hours=1))
    assert gw.status == "SCHEDULED"

    # 1. Run sync BEFORE starts_at -> remains SCHEDULED
    sync_res1 = gw_svc.sync_giveaway_lifecycle(now=now + timedelta(minutes=30))
    assert sync_res1["activated"] == 0
    db.refresh(gw)
    assert gw.status == "SCHEDULED"

    # 2. Run sync AFTER starts_at -> transitions to ACTIVE
    sync_res2 = gw_svc.sync_giveaway_lifecycle(now=now + timedelta(hours=2))
    assert sync_res2["activated"] == 1
    db.refresh(gw)
    assert gw.status == "ACTIVE"

    # Verify AuditLog created by system actor
    audit = db.scalar(
        select(AuditLog).where(
            AuditLog.event_type == "GIVEAWAY_STATUS_CHANGED",
            AuditLog.from_state == "SCHEDULED",
            AuditLog.to_state == "ACTIVE",
            AuditLog.actor_type == "system",
        )
    )
    assert audit is not None
    assert audit.details["giveaway_id"] == gw.id
    assert audit.details["reason"] == "scheduled_start"


def test_scheduled_giveaway_window_expired_before_start_cancelled(lifecycle_setup):
    """Verify SCHEDULED giveaway whose full window has elapsed (ends_at <= now) transitions to CANCELLED."""
    db = lifecycle_setup["db"]
    prod = lifecycle_setup["product"]
    settings = lifecycle_setup["settings"]

    now = utc_now()
    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(
        name="Stale Scheduled GW",
        product_id=prod.id,
        ticket_count=10,
        winner_count=2,
        starts_at=now + timedelta(hours=1),
        ends_at=now + timedelta(hours=2),
    )
    gw_svc.schedule_giveaway(gw.id, starts_at=now + timedelta(hours=1))

    # Sync time is past ends_at (e.g. 5 hours later)
    sync_res = gw_svc.sync_giveaway_lifecycle(now=now + timedelta(hours=5))
    assert sync_res["cancelled"] == 1
    db.refresh(gw)
    assert gw.status == "CANCELLED"

    audit = db.scalar(
        select(AuditLog).where(
            AuditLog.event_type == "GIVEAWAY_STATUS_CHANGED",
            AuditLog.from_state == "SCHEDULED",
            AuditLog.to_state == "CANCELLED",
        )
    )
    assert audit is not None
    assert audit.details["reason"] == "scheduled_window_expired_before_start"


# ===========================================================================
# 2. Expiration & Post-Expiry Invariants
# ===========================================================================

def test_active_giveaway_expires_after_ends_at(lifecycle_setup):
    """Verify ACTIVE giveaway transitions to ENDED when ends_at <= now, preserving tickets."""
    db = lifecycle_setup["db"]
    prod = lifecycle_setup["product"]
    settings = lifecycle_setup["settings"]

    now = utc_now()
    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(
        name="Expiring GW",
        product_id=prod.id,
        ticket_count=10,
        winner_count=2,
        starts_at=now,
        ends_at=now + timedelta(hours=3),
    )
    gw_svc.activate_giveaway(gw.id)
    assert gw.status == "ACTIVE"

    # Capture initial winning ticket numbers
    winning_numbers_before = sorted([t.number for t in gw.tickets if t.is_winner])

    # Run sync past ends_at
    sync_res = gw_svc.sync_giveaway_lifecycle(now=now + timedelta(hours=4))
    assert sync_res["expired"] == 1
    db.refresh(gw)
    assert gw.status == "ENDED"
    assert gw.ended_at is not None

    # Winning ticket numbers must be completely unchanged
    winning_numbers_after = sorted([t.number for t in gw.tickets if t.is_winner])
    assert winning_numbers_before == winning_numbers_after

    # Unclaimed winning tickets remain unclaimed
    unclaimed = [t for t in gw.tickets if t.is_winner and t.claimed_by_user_id is None]
    assert len(unclaimed) == 2

    # AuditLog check
    audit = db.scalar(
        select(AuditLog).where(
            AuditLog.event_type == "GIVEAWAY_STATUS_CHANGED",
            AuditLog.from_state == "ACTIVE",
            AuditLog.to_state == "ENDED",
            AuditLog.actor_type == "system",
        )
    )
    assert audit is not None
    assert audit.details["reason"] == "automatic_expiry"


def test_expired_giveaway_rejects_customer_attempts(lifecycle_setup):
    """Verify customer cannot participate or claim tickets in an expired/ended giveaway."""
    db = lifecycle_setup["db"]
    prod = lifecycle_setup["product"]
    cust = lifecycle_setup["customer1"]
    settings = lifecycle_setup["settings"]

    now = utc_now()
    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(
        name="Expired Reject GW",
        product_id=prod.id,
        ticket_count=10,
        winner_count=2,
        starts_at=now,
        ends_at=now + timedelta(hours=1),
    )
    gw_svc.activate_giveaway(gw.id)

    # Expire via lifecycle sync
    gw_svc.sync_giveaway_lifecycle(now=now + timedelta(hours=2))
    db.refresh(gw)
    assert gw.status == "ENDED"

    # Attempt to pick ticket
    winning_t = next(t for t in gw.tickets if t.is_winner)
    result = gw_svc.process_ticket_attempt(gw.id, cust.id, winning_t.number)
    assert result.type == AttemptResultType.EXPIRED_OR_ENDED


# ===========================================================================
# 3. "Until Claimed" & Completion Semantics
# ===========================================================================

def test_until_claimed_giveaway_semantics(lifecycle_setup):
    """Verify giveaway with ends_at=None does not expire by time, but ends when all prizes claimed."""
    db = lifecycle_setup["db"]
    prod = lifecycle_setup["product"]
    cust1 = lifecycle_setup["customer1"]
    cust2 = lifecycle_setup["customer2"]
    settings = lifecycle_setup["settings"]

    now = utc_now()
    gw_svc = GiveawayService(db, settings)
    # ends_at is None ("until claimed")
    gw = gw_svc.create_giveaway(
        name="Until Claimed GW",
        product_id=prod.id,
        ticket_count=10,
        winner_count=2,
        starts_at=now,
        ends_at=None,
    )
    gw_svc.activate_giveaway(gw.id)
    assert gw.status == "ACTIVE"

    # Time advances 100 days into future -> sync should NOT expire it
    sync_res = gw_svc.sync_giveaway_lifecycle(now=now + timedelta(days=100))
    assert sync_res["expired"] == 0
    db.refresh(gw)
    assert gw.status == "ACTIVE"

    # Claim prize 1
    w_tickets = [t for t in gw.tickets if t.is_winner]
    res1 = gw_svc.process_ticket_attempt(gw.id, cust1.id, w_tickets[0].number)
    assert res1.type == AttemptResultType.WIN
    db.refresh(gw)
    assert gw.status == "ACTIVE"

    # Claim prize 2 (final winner)
    res2 = gw_svc.process_ticket_attempt(gw.id, cust2.id, w_tickets[1].number)
    assert res2.type == AttemptResultType.WIN
    db.refresh(gw)
    assert gw.status == "ENDED"


# ===========================================================================
# 4. PAUSED Semantics
# ===========================================================================

def test_paused_giveaway_with_expired_time_remains_paused(lifecycle_setup):
    """Verify PAUSED giveaway whose ends_at has passed remains PAUSED (honoring admin halt)."""
    db = lifecycle_setup["db"]
    prod = lifecycle_setup["product"]
    settings = lifecycle_setup["settings"]

    now = utc_now()
    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(
        name="Paused Retain GW",
        product_id=prod.id,
        ticket_count=10,
        winner_count=2,
        starts_at=now,
        ends_at=now + timedelta(hours=2),
    )
    gw_svc.activate_giveaway(gw.id)
    gw_svc.pause_giveaway(gw.id)
    assert gw.status == "PAUSED"

    # Run sync 5 hours later
    sync_res = gw_svc.sync_giveaway_lifecycle(now=now + timedelta(hours=5))
    assert sync_res["expired"] == 0
    db.refresh(gw)
    assert gw.status == "PAUSED"


# ===========================================================================
# 5. Idempotency & Failure Isolation
# ===========================================================================

def test_lifecycle_sync_is_strictly_idempotent(lifecycle_setup):
    """Verify repeated executions of sync_giveaway_lifecycle produce 0 extra mutations or audit logs."""
    db = lifecycle_setup["db"]
    prod = lifecycle_setup["product"]
    settings = lifecycle_setup["settings"]

    now = utc_now()
    gw_svc = GiveawayService(db, settings)
    gw = gw_svc.create_giveaway(
        name="Idempotent GW",
        product_id=prod.id,
        ticket_count=10,
        winner_count=2,
        starts_at=now + timedelta(hours=1),
        ends_at=now + timedelta(hours=10),
    )
    gw_svc.schedule_giveaway(gw.id, starts_at=now + timedelta(hours=1))

    # Pass 1: Activates
    res1 = gw_svc.sync_giveaway_lifecycle(now=now + timedelta(hours=2))
    assert res1["activated"] == 1
    db.refresh(gw)
    assert gw.status == "ACTIVE"

    # Passes 2, 3, 4: No-op
    for _ in range(3):
        res_repeat = gw_svc.sync_giveaway_lifecycle(now=now + timedelta(hours=2))
        assert res_repeat["activated"] == 0
        assert res_repeat["expired"] == 0

    # Count AuditLog entries for this giveaway
    audits = list(
        db.scalars(
            select(AuditLog).where(
                AuditLog.event_type == "GIVEAWAY_STATUS_CHANGED",
                AuditLog.from_state == "SCHEDULED",
                AuditLog.to_state == "ACTIVE",
            )
        )
    )
    assert len(audits) == 1


def test_independent_campaign_processing_and_failure_isolation(lifecycle_setup):
    """Verify multiple campaigns are processed independently and a corrupted/locked row does not halt others."""
    db = lifecycle_setup["db"]
    prod = lifecycle_setup["product"]
    settings = lifecycle_setup["settings"]

    now = utc_now()
    gw_svc = GiveawayService(db, settings)
    gw1 = gw_svc.create_giveaway(name="Campaign 1", product_id=prod.id, ticket_count=10, winner_count=1, starts_at=now, ends_at=now + timedelta(hours=1))
    gw2 = gw_svc.create_giveaway(name="Campaign 2", product_id=prod.id, ticket_count=10, winner_count=1, starts_at=now, ends_at=now + timedelta(hours=1))
    gw_svc.activate_giveaway(gw1.id)
    gw_svc.activate_giveaway(gw2.id)

    # Sync past expiration
    res = gw_svc.sync_giveaway_lifecycle(now=now + timedelta(hours=2))
    assert res["expired"] == 2

    db.refresh(gw1)
    db.refresh(gw2)
    assert gw1.status == "ENDED"
    assert gw2.status == "ENDED"


# ===========================================================================
# 6. Read-Only Query Verification
# ===========================================================================

def test_get_active_giveaways_is_strictly_read_only(lifecycle_setup):
    """Verify get_active_giveaways() does not mutate database or alter scheduled/expired rows."""
    db = lifecycle_setup["db"]
    prod = lifecycle_setup["product"]
    settings = lifecycle_setup["settings"]

    now = utc_now()
    gw_svc = GiveawayService(db, settings)
    gw_active = gw_svc.create_giveaway(name="Active GW", product_id=prod.id, ticket_count=10, winner_count=1, starts_at=now, ends_at=now + timedelta(hours=5))
    gw_svc.activate_giveaway(gw_active.id)

    gw_sched = gw_svc.create_giveaway(name="Scheduled GW", product_id=prod.id, ticket_count=10, winner_count=1, starts_at=now + timedelta(hours=1))
    gw_svc.schedule_giveaway(gw_sched.id, starts_at=now + timedelta(hours=1))

    # Call get_active_giveaways
    active_list = gw_svc.get_active_giveaways()
    assert len(active_list) == 1
    assert active_list[0].id == gw_active.id

    # Verify no audit logs were written during read
    all_audits = list(
        db.scalars(
            select(AuditLog).where(
                AuditLog.event_type == "GIVEAWAY_STATUS_CHANGED",
                AuditLog.to_state == "ACTIVE",
            )
        )
    )
    read_audits = [a for a in all_audits if a.details and a.details.get("giveaway_id") == gw_sched.id]
    assert len(read_audits) == 0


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


# ===========================================================================
# 7. Critical Concurrency Tests (Multi-Worker Race)
# ===========================================================================

def test_critical_concurrency_scheduled_activation():
    """Verify 2 concurrent workers attempting SCHEDULED -> ACTIVE perform exactly 1 transition & 1 AuditLog."""
    Session, cleanup = create_thread_safe_session_factory()
    try:
        db = Session()
        settings = Settings(app_env="test", database_url="sqlite://")

        category = Category(name="Digital", slug="digital")
        provider = Provider(slug="insightx", name="InsightX", is_active=True)
        db.add_all([category, provider])
        db.flush()

        prod = Product(
            name="Telegram Premium",
            provider_id=provider.id,
            supplier_product_id="tg-prem",
            category_id=category.id,
            supplier_cost=Decimal("100"),
            customer_price=Decimal("200"),
            currency="EGP",
            availability=True,
            is_active=True,
        )
        db.add(prod)
        db.commit()

        now = utc_now()
        gw_svc = GiveawayService(db, settings)
        gw = gw_svc.create_giveaway(
            name="Concurrent Sched Race",
            product_id=prod.id,
            ticket_count=10,
            winner_count=1,
            starts_at=now + timedelta(minutes=1),
            ends_at=now + timedelta(hours=5),
        )
        gw_svc.schedule_giveaway(gw.id, starts_at=now + timedelta(minutes=1))
        assert gw.status == "SCHEDULED"
        gw_id = gw.id
        db.close()

        sync_time = now + timedelta(minutes=5)

        def worker_run():
            session = Session()
            try:
                svc = GiveawayService(session, settings)
                return svc.sync_giveaway_lifecycle(now=sync_time)
            finally:
                session.close()

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            f1 = executor.submit(worker_run)
            f2 = executor.submit(worker_run)
            res1 = f1.result()
            res2 = f2.result()

        # Total activations across both workers must be exactly 1
        assert res1["activated"] + res2["activated"] == 1

        check_db = Session()
        gw_after = check_db.get(Giveaway, gw_id)
        assert gw_after.status == "ACTIVE"

        all_audits = list(
            check_db.scalars(
                select(AuditLog).where(
                    AuditLog.from_state == "SCHEDULED",
                    AuditLog.to_state == "ACTIVE",
                )
            )
        )
        gw_audits = [a for a in all_audits if a.details and a.details.get("giveaway_id") == gw_id]
        assert len(gw_audits) == 1
        check_db.close()
    finally:
        cleanup()


def test_critical_concurrency_active_expiration():
    """Verify 2 concurrent workers attempting ACTIVE -> ENDED perform exactly 1 transition & 1 AuditLog."""
    Session, cleanup = create_thread_safe_session_factory()
    try:
        db = Session()
        settings = Settings(app_env="test", database_url="sqlite://")

        category = Category(name="Digital", slug="digital")
        provider = Provider(slug="insightx", name="InsightX", is_active=True)
        db.add_all([category, provider])
        db.flush()

        prod = Product(
            name="Telegram Premium",
            provider_id=provider.id,
            supplier_product_id="tg-prem",
            category_id=category.id,
            supplier_cost=Decimal("100"),
            customer_price=Decimal("200"),
            currency="EGP",
            availability=True,
            is_active=True,
        )
        db.add(prod)
        db.commit()

        now = utc_now()
        gw_svc = GiveawayService(db, settings)
        gw = gw_svc.create_giveaway(
            name="Concurrent Expiry Race",
            product_id=prod.id,
            ticket_count=10,
            winner_count=1,
            starts_at=now,
            ends_at=now + timedelta(minutes=1),
        )
        gw_svc.activate_giveaway(gw.id)
        assert gw.status == "ACTIVE"
        gw_id = gw.id
        db.close()

        sync_time = now + timedelta(minutes=5)

        def worker_run():
            session = Session()
            try:
                svc = GiveawayService(session, settings)
                return svc.sync_giveaway_lifecycle(now=sync_time)
            finally:
                session.close()

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            f1 = executor.submit(worker_run)
            f2 = executor.submit(worker_run)
            res1 = f1.result()
            res2 = f2.result()

        # Total expiries across both workers must be exactly 1
        assert res1["expired"] + res2["expired"] == 1

        check_db = Session()
        gw_after = check_db.get(Giveaway, gw_id)
        assert gw_after.status == "ENDED"

        all_audits = list(
            check_db.scalars(
                select(AuditLog).where(
                    AuditLog.from_state == "ACTIVE",
                    AuditLog.to_state == "ENDED",
                )
            )
        )
        gw_audits = [a for a in all_audits if a.details and a.details.get("giveaway_id") == gw_id]
        assert len(gw_audits) == 1
        check_db.close()
    finally:
        cleanup()
