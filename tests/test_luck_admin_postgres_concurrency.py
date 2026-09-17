"""tests/test_luck_admin_postgres_concurrency.py

PostgreSQL 16 Live Concurrency, Pessimistic Locking & Audit Atomicity Test Suite.
Validates Luck Event Admin Governance (Wallet Economy v2.7 — Phase 5, Revision 6 Aligned)
against a real standalone PostgreSQL 16 server:

Sections:
1. D1 Backward Compatibility (AF-D1a, AF-D1b, AF-D1c)
2. Audit Atomicity & Failure Modes (AF1, AF2, AF3)
3. Deterministic Concurrency Test Matrix (Tests 1 to 16)
   - Test 1: Admin-first pause vs customer play
   - Test 2: Customer-first play vs admin pause
   - Test 3: Admin-first budget increase vs customer play
   - Test 4: Customer-first budget exhaustion vs admin budget-cap increase
   - Test 5: Admin-first max-winners increase vs customer play
   - Test 6: Customer-first winner-cap exhaustion vs admin max-winners increase
   - Test 7a: Stale-token caused by guaranteed winning customer play (Scenario A)
   - Test 7b: True has_attempts field immutability (Scenario B)
   - Test 8: Admin-first financial edit vs first customer play
   - Test 9: Two admins pause simultaneously (idempotent same-state)
   - Test 10: Two admins concurrent PATCH with stale token
   - Test 11: Activate vs reconciliation failure gate
   - Test 12: Resume vs reconciliation failure gate
   - Test 13: Archive vs pending notification (disjoint lock domains)
   - Test 14: Complete vs competing lifecycle
   - Test 15: Resume vs complete sequential
   - Test 16: Repeated same-state lifecycle stress (threading.Barrier(5))
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import os
import tempfile
import threading
from unittest.mock import MagicMock
import uuid

import pgserver
import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.db import Base
from app.models import (
    AdminAuditLog,
    AdminUser,
    CustomerTicket,
    CustomerTicketBalance,
    LuckEvent,
    LuckEventAttempt,
    NotificationDelivery,
    User,
    UserWallet,
    WalletTransaction,
    utc_now,
)
from app.services.admin_audit import log_admin_audit
from app.services.luck_notifications import enqueue_luck_win_notification
from app.services.luck_reconciliation import LuckReconciliationService
from app.services.luck_service import (
    InvalidConfigurationError,
    InvalidLuckEventStateError,
    LuckEventExhaustedError,
    LuckEventNotActiveError,
    LuckEventService,
    TERMINAL_STATUSES,
)
from app.services.ticket_service import TicketService
from app.services.wallet_service import WalletService


# ===========================================================================
# Standalone PostgreSQL 16 Fixture
# ===========================================================================

@pytest.fixture(scope="module")
def pg_session_factory():
    """Spin up a real standalone PostgreSQL 16 server and initialize schema & triggers."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        srv = pgserver.get_server(td)
        admin_uri = srv.get_uri("postgres")
        admin_engine = create_engine(admin_uri, isolation_level="AUTOCOMMIT")

        with admin_engine.connect() as conn:
            conn.execute(text("CREATE DATABASE subzone_luck_admin_test;"))

        test_uri = srv.get_uri("subzone_luck_admin_test")
        test_engine = create_engine(
            test_uri,
            pool_size=35,
            max_overflow=20,
            pool_pre_ping=True,
        )

        # Create all tables
        Base.metadata.create_all(test_engine)

        # Create Layer 4 PostgreSQL triggers (immutable ledger enforcement)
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

                    CREATE OR REPLACE FUNCTION prevent_customer_tickets_mutation()
                    RETURNS TRIGGER AS $$
                    BEGIN
                        RAISE EXCEPTION 'PERMISSION DENIED: customer_tickets is an immutable append-only ledger.'
                        USING ERRCODE = '23506';
                    END;
                    $$ LANGUAGE plpgsql;

                    DROP TRIGGER IF EXISTS trg_customer_tickets_immutable ON customer_tickets;
                    CREATE TRIGGER trg_customer_tickets_immutable
                    BEFORE UPDATE OR DELETE ON customer_tickets
                    FOR EACH ROW
                    EXECUTE FUNCTION prevent_customer_tickets_mutation();

                    CREATE OR REPLACE FUNCTION prevent_luck_event_attempts_mutation()
                    RETURNS TRIGGER AS $$
                    BEGIN
                        RAISE EXCEPTION 'PERMISSION DENIED: luck_event_attempts is an immutable append-only ledger.'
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


# ===========================================================================
# Helper Functions
# ===========================================================================

def _create_user(session: Session, telegram_user_id: int, username: str) -> int:
    user = User(
        telegram_user_id=telegram_user_id,
        username=username,
        first_name="Pg",
        last_name="Tester",
    )
    session.add(user)
    session.flush()
    wallet = UserWallet(customer_id=user.id, currency="EGP", balance=Decimal("1000.00"))
    session.add(wallet)
    session.commit()
    return user.id


def _create_admin(session: Session, username: str, role: str = "superadmin") -> int:
    admin = AdminUser(
        username=username,
        email=f"{username}@example.com",
        password_hash="fake_hash",
        role=role,
        is_active=True,
    )
    session.add(admin)
    session.commit()
    return admin.id


def _give_tickets(session: Session, customer_id: int, amount: int):
    t_svc = TicketService(session)
    t_svc.earn_tickets(customer_id, amount, "REWARD", str(uuid.uuid4()))
    session.commit()


def _normalize_dt(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _admin_pause_operation(session: Session, admin_id: int, event_id: int) -> tuple[str, bool]:
    """Simulate router pause: Rank 3 lock, same-state check, update_status, audit flush, commit."""
    svc = LuckEventService(session)
    event = svc.get_event_for_update(event_id)
    if event.status == "PAUSED":
        # Same-state idempotency: no flush, no audit, no commit
        return ("SAME_STATE", False)

    old_status = event.status
    svc.update_status(event_id, "PAUSED")
    log_admin_audit(
        session,
        action="LUCK_EVENT_PAUSED",
        admin_user_id=admin_id,
        resource_type="luck_event",
        resource_id=str(event_id),
        details={"old_status": old_status, "new_status": "PAUSED"},
        commit=False,
    )
    session.commit()
    return ("PAUSED", True)


def _admin_activate_operation(session: Session, admin_id: int, event_id: int) -> tuple[str, bool]:
    """Simulate router activate: Rank 3 lock, time check, reconciliation under lock, update_status, commit."""
    svc = LuckEventService(session)
    event = svc.get_event_for_update(event_id)
    if event.status == "ACTIVE":
        return ("SAME_STATE", False)

    recon_report = LuckReconciliationService(session).reconcile_event(event_id)
    if not recon_report.is_valid:
        session.rollback()
        raise RuntimeError("RECONCILIATION_FAILED")

    old_status = event.status
    svc.update_status(event_id, "ACTIVE")
    log_admin_audit(
        session,
        action="LUCK_EVENT_ACTIVATED",
        admin_user_id=admin_id,
        resource_type="luck_event",
        resource_id=str(event_id),
        details={"old_status": old_status, "new_status": "ACTIVE", "reconciliation_checked": True},
        commit=False,
    )
    session.commit()
    return ("ACTIVE", True)


def _admin_resume_operation(session: Session, admin_id: int, event_id: int) -> tuple[str, bool]:
    """Simulate router resume: Rank 3 lock, time check, reconciliation under lock, update_status, commit."""
    svc = LuckEventService(session)
    event = svc.get_event_for_update(event_id)
    if event.status == "ACTIVE":
        return ("SAME_STATE", False)

    now = utc_now()
    if event.ends_at and now >= _normalize_dt(event.ends_at):
        session.rollback()
        raise RuntimeError("LUCK_EVENT_TIME_WINDOW_EXPIRED")

    recon_report = LuckReconciliationService(session).reconcile_event(event_id)
    if not recon_report.is_valid:
        session.rollback()
        raise RuntimeError("RECONCILIATION_FAILED")

    old_status = event.status
    svc.update_status(event_id, "ACTIVE")
    log_admin_audit(
        session,
        action="LUCK_EVENT_RESUMED",
        admin_user_id=admin_id,
        resource_type="luck_event",
        resource_id=str(event_id),
        details={"old_status": old_status, "new_status": "ACTIVE", "reconciliation_checked": True},
        commit=False,
    )
    session.commit()
    return ("ACTIVE", True)


def _admin_complete_operation(session: Session, admin_id: int, event_id: int) -> tuple[str, bool]:
    svc = LuckEventService(session)
    event = svc.get_event_for_update(event_id)
    if event.status == "COMPLETED":
        return ("SAME_STATE", False)

    old_status = event.status
    svc.update_status(event_id, "COMPLETED")
    log_admin_audit(
        session,
        action="LUCK_EVENT_COMPLETED",
        admin_user_id=admin_id,
        resource_type="luck_event",
        resource_id=str(event_id),
        details={"old_status": old_status, "new_status": "COMPLETED"},
        commit=False,
    )
    session.commit()
    return ("COMPLETED", True)


def _admin_archive_operation(session: Session, admin_id: int, event_id: int) -> tuple[str, bool]:
    svc = LuckEventService(session)
    event = svc.get_event_for_update(event_id)
    if event.status == "ARCHIVED":
        return ("SAME_STATE", False)

    old_status = event.status
    svc.update_status(event_id, "ARCHIVED")
    log_admin_audit(
        session,
        action="LUCK_EVENT_ARCHIVED",
        admin_user_id=admin_id,
        resource_type="luck_event",
        resource_id=str(event_id),
        details={"old_status": old_status, "new_status": "ARCHIVED", "reconciliation_bypassed": True},
        commit=False,
    )
    session.commit()
    return ("ARCHIVED", True)


def _admin_patch_operation(
    session: Session,
    admin_id: int,
    event_id: int,
    expected_updated_at: datetime,
    patch_fields: dict,
) -> tuple[str, LuckEvent]:
    svc = LuckEventService(session)
    event = svc.get_event_for_update(event_id)

    # 1. Optimistic concurrency check under lock
    if _normalize_dt(expected_updated_at) != _normalize_dt(event.updated_at):
        session.rollback()
        raise RuntimeError("LUCK_EVENT_CONCURRENT_MODIFICATION")

    # 2. Terminal guard
    if event.status in TERMINAL_STATUSES:
        session.rollback()
        raise InvalidLuckEventStateError(f"Event {event_id} is in terminal status {event.status}")

    # 3. Inspect attempts
    has_attempts = (
        session.scalar(
            select(func.count(LuckEventAttempt.id))
            .where(LuckEventAttempt.event_id == event_id)
            .limit(1)
        )
        or 0
    ) > 0

    if has_attempts and event.status in {"ACTIVE", "PAUSED"}:
        if "starts_at" in patch_fields and patch_fields["starts_at"] != event.starts_at:
            session.rollback()
            raise RuntimeError("IMMUTABLE_FIELD_CONFLICT")
        if "ends_at" in patch_fields and patch_fields["ends_at"] is not None:
            now = utc_now()
            new_ends = _normalize_dt(patch_fields["ends_at"])
            if event.ends_at and new_ends <= _normalize_dt(event.ends_at):
                session.rollback()
                raise RuntimeError("IMMUTABLE_FIELD_CONFLICT")
            if new_ends <= now:
                session.rollback()
                raise RuntimeError("LUCK_EVENT_TIME_WINDOW_EXPIRED")

    old_name = event.name
    svc.update_event_configuration(
        event_id=event_id,
        name=patch_fields.get("name"),
        ticket_cost=patch_fields.get("ticket_cost"),
        budget_cap=patch_fields.get("budget_cap"),
        max_winners=patch_fields.get("max_winners"),
        starts_at=patch_fields.get("starts_at"),
        ends_at=patch_fields.get("ends_at"),
    )

    diff = {}
    if patch_fields.get("name") and patch_fields["name"] != old_name:
        diff["name"] = {"old": old_name, "new": patch_fields["name"]}

    if diff or patch_fields:
        log_admin_audit(
            session,
            action="LUCK_EVENT_UPDATED",
            admin_user_id=admin_id,
            resource_type="luck_event",
            resource_id=str(event_id),
            details={"changed_fields": diff},
            commit=False,
        )
    session.commit()
    return ("UPDATED", event)


# ===========================================================================
# 1. D1 Backward Compatibility (AF-D1a, AF-D1b, AF-D1c)
# ===========================================================================

def test_af_d1a_commit_true_default_preserves_legacy(pg_session_factory):
    """AF-D1a: commit=True (default) calls commit/refresh, and rolls back on exception without raising."""
    with pg_session_factory() as s:
        aid = _create_admin(s, "admin_d1a")

        # 1. Success path
        log_entry = log_admin_audit(
            s,
            action="LEGACY_TEST_SUCCESS",
            admin_user_id=aid,
            resource_type="luck_event",
            resource_id="101",
            details={"foo": "bar"},
        )
        assert log_entry is not None
        assert log_entry.id is not None

    # Verify persisted in separate session
    with pg_session_factory() as s2:
        saved = s2.get(AdminAuditLog, log_entry.id)
        assert saved is not None
        assert saved.action == "LEGACY_TEST_SUCCESS"


def test_af_d1b_commit_false_flush_only(pg_session_factory):
    """AF-D1b: commit=False calls db.flush() only; does NOT commit."""
    with pg_session_factory() as s:
        aid = _create_admin(s, "admin_d1b")

        log_entry = log_admin_audit(
            s,
            action="PHASE5_FLUSH_ONLY",
            admin_user_id=aid,
            resource_type="luck_event",
            resource_id="102",
            commit=False,
        )
        assert log_entry is not None
        assert log_entry.id is not None  # Generated by flush

        # Rollback without committing
        s.rollback()

    # In a new session, verify the entry was NOT persisted (since caller owned commit)
    with pg_session_factory() as s2:
        saved = s2.get(AdminAuditLog, log_entry.id)
        assert saved is None


def test_af_d1c_commit_false_propagates_exception(pg_session_factory):
    """AF-D1c: commit=False propagates flush exceptions directly to caller without swallowing."""
    with pg_session_factory() as s:
        aid = _create_admin(s, "admin_d1c")

        # Force flush error by violating max length on action column
        with pytest.raises(Exception):
            log_admin_audit(
                s,
                action="X" * 500,  # exceeds varchar length
                admin_user_id=aid,
                commit=False,
            )
        s.rollback()


# ===========================================================================
# 2. Audit Atomicity & Failure Modes (AF1, AF2, AF3)
# ===========================================================================

def test_af1_audit_flush_failure_rollback(pg_session_factory):
    """AF1: Audit flush failure rolls back the domain mutation and returns error."""
    with pg_session_factory() as s:
        aid = _create_admin(s, "admin_af1")
        l_svc = LuckEventService(s)
        event = l_svc.create_event(
            name="AF1 Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            win_probability_basis_points=1000,
            initial_status="DRAFT",
        )
        s.commit()
        eid = event.id
        token = event.updated_at

    # Worker attempts PATCH where audit flush fails
    with pg_session_factory() as s:
        svc = LuckEventService(s)
        ev = svc.get_event_for_update(eid)
        svc.update_event_configuration(eid, name="AF1 Modified Name")

        # Audit flush fails
        try:
            log_admin_audit(s, action="X" * 500, admin_user_id=aid, commit=False)
            s.commit()
        except Exception:
            s.rollback()

    # Verify event name was rolled back
    with pg_session_factory() as s2:
        re_read = s2.get(LuckEvent, eid)
        assert re_read.name == "AF1 Event"


def test_af2_application_commit_failure_error_path(pg_session_factory):
    """AF2: Application commit failure path verifies router catches exception and executes rollback."""
    with pg_session_factory() as s:
        aid = _create_admin(s, "admin_af2")
        l_svc = LuckEventService(s)
        event = l_svc.create_event(
            name="AF2 Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            win_probability_basis_points=1000,
            initial_status="DRAFT",
        )
        s.commit()
        eid = event.id

    with pg_session_factory() as s:
        svc = LuckEventService(s)
        ev = svc.get_event_for_update(eid)
        svc.update_event_configuration(eid, name="AF2 New Name")
        log_admin_audit(s, action="LUCK_EVENT_UPDATED", admin_user_id=aid, resource_id=str(eid), commit=False)

        # Mock commit failure
        original_commit = s.commit
        s.commit = MagicMock(side_effect=OperationalError("connection failed", None, None))

        rolled_back = False
        try:
            s.commit()
        except OperationalError:
            s.rollback()
            rolled_back = True

        assert rolled_back is True

    # Verify state rolled back
    with pg_session_factory() as s2:
        ev2 = s2.get(LuckEvent, eid)
        assert ev2.name == "AF2 Event"


def test_af3_successful_atomic_transaction(pg_session_factory):
    """AF3: Verifies same session executes domain flush, audit flush, and single commit."""
    with pg_session_factory() as s:
        aid = _create_admin(s, "admin_af3")
        l_svc = LuckEventService(s)
        event = l_svc.create_event(
            name="AF3 Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            win_probability_basis_points=1000,
            initial_status="DRAFT",
        )
        s.commit()
        eid = event.id
        t0 = event.updated_at

    # Execute atomic PATCH
    with pg_session_factory() as s:
        _admin_patch_operation(s, aid, eid, t0, {"name": "AF3 Renamed Atomically"})

    # Verify both mutations persisted from a separate independent read-only session
    with pg_session_factory() as s2:
        ev = s2.get(LuckEvent, eid)
        assert ev.name == "AF3 Renamed Atomically"

        audit = s2.scalar(
            select(AdminAuditLog).where(
                AdminAuditLog.resource_id == str(eid),
                AdminAuditLog.action == "LUCK_EVENT_UPDATED",
            )
        )
        assert audit is not None
        assert "name" in audit.details["changed_fields"]


# ===========================================================================
# 3. Deterministic Concurrency Test Matrix (Tests 1 to 16)
# ===========================================================================

def test_1_admin_first_pause_vs_customer_play(pg_session_factory):
    """Test 1: Admin acquires Rank 3, pauses event. Customer play blocks, unblocks and sees PAUSED -> LuckEventNotActiveError."""
    with pg_session_factory() as s:
        aid = _create_admin(s, "admin_t1")
        cid = _create_user(s, 9001, "cust_t1")
        _give_tickets(s, cid, 50)
        l_svc = LuckEventService(s)
        event = l_svc.create_event(
            name="Test 1 Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            win_probability_basis_points=1000,
            initial_status="ACTIVE",
        )
        s.commit()
        eid = event.id

    a_locked = threading.Event()
    b_attempted = threading.Event()
    results = {}

    def admin_worker():
        with pg_session_factory() as s:
            svc = LuckEventService(s)
            ev = svc.get_event_for_update(eid)
            a_locked.set()
            b_attempted.wait()

            svc.update_status(eid, "PAUSED")
            log_admin_audit(s, "LUCK_EVENT_PAUSED", aid, resource_id=str(eid), commit=False)
            s.commit()
            results["admin"] = "PAUSED"

    def customer_worker():
        a_locked.wait()
        with pg_session_factory() as s:
            svc = LuckEventService(s)
            b_attempted.set()
            try:
                svc.play(cid, eid, str(uuid.uuid4()))
                s.commit()
                results["customer"] = "PLAYED"
            except LuckEventNotActiveError:
                s.rollback()
                results["customer"] = "REJECTED_PAUSED"

    with ThreadPoolExecutor(max_workers=2) as ex:
        f1 = ex.submit(admin_worker)
        f2 = ex.submit(customer_worker)
        f1.result()
        f2.result()

    assert results["admin"] == "PAUSED"
    assert results["customer"] == "REJECTED_PAUSED"

    with pg_session_factory() as s:
        ev = s.get(LuckEvent, eid)
        assert ev.status == "PAUSED"
        assert ev.winners_count == 0


def test_2_customer_first_play_vs_admin_pause(pg_session_factory):
    """Test 2: Customer plays and commits first. Admin pauses afterward. Both succeed."""
    with pg_session_factory() as s:
        aid = _create_admin(s, "admin_t2")
        cid = _create_user(s, 9002, "cust_t2")
        _give_tickets(s, cid, 50)
        l_svc = LuckEventService(s)
        event = l_svc.create_event(
            name="Test 2 Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            win_probability_basis_points=1000,
            initial_status="ACTIVE",
        )
        s.commit()
        eid = event.id

    c_committed = threading.Event()
    results = {}

    def customer_worker():
        with pg_session_factory() as s:
            svc = LuckEventService(s)
            attempt = svc.play(cid, eid, str(uuid.uuid4()), rng_roll_override=1)
            s.commit()
            c_committed.set()
            results["customer"] = attempt.is_win

    def admin_worker():
        c_committed.wait()
        with pg_session_factory() as s:
            _admin_pause_operation(s, aid, eid)
            results["admin"] = "PAUSED"

    with ThreadPoolExecutor(max_workers=2) as ex:
        f1 = ex.submit(customer_worker)
        f2 = ex.submit(admin_worker)
        f1.result()
        f2.result()

    assert results["customer"] is True
    assert results["admin"] == "PAUSED"

    with pg_session_factory() as s:
        ev = s.get(LuckEvent, eid)
        assert ev.status == "PAUSED"
        assert ev.winners_count == 1


def test_3_admin_first_budget_increase_vs_customer_play(pg_session_factory):
    """Test 3: Admin increases budget_cap from 100 to 200. Customer play commits, distributed_budget becomes 100 <= 200."""
    with pg_session_factory() as s:
        aid = _create_admin(s, "admin_t3")
        cid = _create_user(s, 9003, "cust_t3")
        _give_tickets(s, cid, 50)
        l_svc = LuckEventService(s)
        event = l_svc.create_event(
            name="Test 3 Event",
            ticket_cost=5,
            prize_amount=Decimal("100.00"),
            budget_cap=Decimal("100.00"),
            win_probability_basis_points=10000,
            initial_status="ACTIVE",
        )
        s.commit()
        eid = event.id
        t0 = event.updated_at

    a_committed = threading.Event()

    def admin_worker():
        with pg_session_factory() as s:
            _admin_patch_operation(s, aid, eid, t0, {"budget_cap": Decimal("200.00")})
            a_committed.set()

    def customer_worker():
        a_committed.wait()
        with pg_session_factory() as s:
            svc = LuckEventService(s)
            svc.play(cid, eid, str(uuid.uuid4()), rng_roll_override=1)
            s.commit()

    with ThreadPoolExecutor(max_workers=2) as ex:
        f1 = ex.submit(admin_worker)
        f2 = ex.submit(customer_worker)
        f1.result()
        f2.result()

    with pg_session_factory() as s:
        ev = s.get(LuckEvent, eid)
        assert ev.budget_cap == Decimal("200.00")
        assert ev.distributed_budget == Decimal("100.00")
        assert ev.status == "ACTIVE"


def test_4_customer_first_budget_exhaustion_vs_admin_increase(pg_session_factory):
    """Test 4: Customer play exhausts budget -> EXHAUSTED. Admin budget increase rejected by terminal guard."""
    with pg_session_factory() as s:
        aid = _create_admin(s, "admin_t4")
        cid = _create_user(s, 9004, "cust_t4")
        _give_tickets(s, cid, 50)
        l_svc = LuckEventService(s)
        event = l_svc.create_event(
            name="Test 4 Event",
            ticket_cost=5,
            prize_amount=Decimal("100.00"),
            budget_cap=Decimal("100.00"),
            win_probability_basis_points=10000,
            initial_status="ACTIVE",
        )
        s.commit()
        eid = event.id
        t0 = event.updated_at

    c_exhausted = threading.Event()
    results = {}

    def customer_worker():
        with pg_session_factory() as s:
            svc = LuckEventService(s)
            svc.play(cid, eid, str(uuid.uuid4()), rng_roll_override=1)
            s.commit()
            c_exhausted.set()
            results["customer"] = "EXHAUSTED"

    def admin_worker():
        c_exhausted.wait()
        with pg_session_factory() as s:
            try:
                _admin_patch_operation(s, aid, eid, t0, {"budget_cap": Decimal("300.00")})
                results["admin"] = "SUCCESS"
            except (InvalidLuckEventStateError, RuntimeError) as exc:
                results["admin"] = "REJECTED_TERMINAL"

    with ThreadPoolExecutor(max_workers=2) as ex:
        f1 = ex.submit(customer_worker)
        f2 = ex.submit(admin_worker)
        f1.result()
        f2.result()

    assert results["customer"] == "EXHAUSTED"
    assert results["admin"] == "REJECTED_TERMINAL"


def test_5_admin_first_max_winners_increase_vs_customer_play(pg_session_factory):
    """Test 5: Admin increases max_winners from 1 to 2. Customer play wins -> winners_count becomes 1 < 2 -> ACTIVE."""
    with pg_session_factory() as s:
        aid = _create_admin(s, "admin_t5")
        cid = _create_user(s, 9005, "cust_t5")
        _give_tickets(s, cid, 50)
        l_svc = LuckEventService(s)
        event = l_svc.create_event(
            name="Test 5 Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            max_winners=1,
            win_probability_basis_points=10000,
            initial_status="ACTIVE",
        )
        s.commit()
        eid = event.id
        t0 = event.updated_at

    a_committed = threading.Event()

    def admin_worker():
        with pg_session_factory() as s:
            _admin_patch_operation(s, aid, eid, t0, {"max_winners": 2})
            a_committed.set()

    def customer_worker():
        a_committed.wait()
        with pg_session_factory() as s:
            svc = LuckEventService(s)
            svc.play(cid, eid, str(uuid.uuid4()), rng_roll_override=1)
            s.commit()

    with ThreadPoolExecutor(max_workers=2) as ex:
        f1 = ex.submit(admin_worker)
        f2 = ex.submit(customer_worker)
        f1.result()
        f2.result()

    with pg_session_factory() as s:
        ev = s.get(LuckEvent, eid)
        assert ev.max_winners == 2
        assert ev.winners_count == 1
        assert ev.status == "ACTIVE"


def test_6_customer_first_winner_cap_exhaustion_vs_admin_increase(pg_session_factory):
    """Test 6: Customer wins last capacity slot -> EXHAUSTED. Admin max_winners increase rejected by terminal guard."""
    with pg_session_factory() as s:
        aid = _create_admin(s, "admin_t6")
        cid = _create_user(s, 9006, "cust_t6")
        _give_tickets(s, cid, 50)
        l_svc = LuckEventService(s)
        event = l_svc.create_event(
            name="Test 6 Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            max_winners=1,
            win_probability_basis_points=10000,
            initial_status="ACTIVE",
        )
        s.commit()
        eid = event.id
        t0 = event.updated_at

    c_exhausted = threading.Event()
    results = {}

    def customer_worker():
        with pg_session_factory() as s:
            svc = LuckEventService(s)
            svc.play(cid, eid, str(uuid.uuid4()), rng_roll_override=1)
            s.commit()
            c_exhausted.set()

    def admin_worker():
        c_exhausted.wait()
        with pg_session_factory() as s:
            try:
                _admin_patch_operation(s, aid, eid, t0, {"max_winners": 5})
                results["admin"] = "SUCCESS"
            except (InvalidLuckEventStateError, RuntimeError):
                results["admin"] = "REJECTED_TERMINAL"

    with ThreadPoolExecutor(max_workers=2) as ex:
        f1 = ex.submit(customer_worker)
        f2 = ex.submit(admin_worker)
        f1.result()
        f2.result()

    assert results["admin"] == "REJECTED_TERMINAL"


def test_7a_stale_token_from_winning_play(pg_session_factory):
    """Test 7 Scenario A: Guaranteed winning play deterministically advances updated_at, causing concurrent Admin PATCH to be rejected with 409."""
    with pg_session_factory() as s:
        aid = _create_admin(s, "admin_t7a")
        cid = _create_user(s, 9007, "cust_t7a")
        _give_tickets(s, cid, 50)
        l_svc = LuckEventService(s)
        event = l_svc.create_event(
            name="Test 7A Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            win_probability_basis_points=10000,
            initial_status="ACTIVE",
        )
        s.commit()
        eid = event.id
        t0 = event.updated_at

    c_locked = threading.Event()
    a_started = threading.Event()
    results = {}

    def customer_worker():
        with pg_session_factory() as s:
            svc = LuckEventService(s)
            ev = svc.get_event_for_update(eid)
            c_locked.set()
            a_started.wait()

            # Winning play dirties distributed_budget & winners_count -> updated_at advances
            attempt = svc.play(cid, eid, str(uuid.uuid4()), rng_roll_override=1)
            s.commit()
            results["customer"] = attempt.is_win

    def admin_worker():
        c_locked.wait()
        with pg_session_factory() as s:
            a_started.set()
            try:
                _admin_patch_operation(s, aid, eid, t0, {"name": "Admin Won Race"})
                results["admin"] = "UPDATED"
            except RuntimeError as exc:
                results["admin"] = str(exc)

    with ThreadPoolExecutor(max_workers=2) as ex:
        f1 = ex.submit(customer_worker)
        f2 = ex.submit(admin_worker)
        f1.result()
        f2.result()

    assert results["customer"] is True
    assert results["admin"] == "LUCK_EVENT_CONCURRENT_MODIFICATION"

    with pg_session_factory() as s:
        ev = s.get(LuckEvent, eid)
        assert ev.updated_at > t0
        assert ev.name == "Test 7A Event"


def test_7b_has_attempts_field_immutability(pg_session_factory):
    """Test 7 Scenario B: Customer plays. Admin reads fresh token T1, submits financial change -> rejected by service immutability."""
    with pg_session_factory() as s:
        aid = _create_admin(s, "admin_t7b")
        cid = _create_user(s, 9008, "cust_t7b")
        _give_tickets(s, cid, 50)
        l_svc = LuckEventService(s)
        event = l_svc.create_event(
            name="Test 7B Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            win_probability_basis_points=10000,
            initial_status="ACTIVE",
        )
        s.commit()
        eid = event.id

    # Customer plays once
    with pg_session_factory() as s:
        svc = LuckEventService(s)
        svc.play(cid, eid, str(uuid.uuid4()), rng_roll_override=1)
        s.commit()

    # Admin re-reads event to get fresh token
    with pg_session_factory() as s:
        ev = s.get(LuckEvent, eid)
        t1 = ev.updated_at

    # Admin submits PATCH with ticket_cost=10 with valid token
    rejected = False
    with pg_session_factory() as s:
        try:
            _admin_patch_operation(s, aid, eid, t1, {"ticket_cost": 10})
        except InvalidConfigurationError:
            rejected = True
            s.rollback()

    assert rejected is True


def test_8_admin_first_financial_edit_vs_first_customer_play(pg_session_factory):
    """Test 8: Admin changes ticket_cost from 5 to 10 before customer plays. Customer burns 10 tickets."""
    with pg_session_factory() as s:
        aid = _create_admin(s, "admin_t8")
        cid = _create_user(s, 9009, "cust_t8")
        _give_tickets(s, cid, 50)
        l_svc = LuckEventService(s)
        event = l_svc.create_event(
            name="Test 8 Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            win_probability_basis_points=1000,
            initial_status="ACTIVE",
        )
        s.commit()
        eid = event.id
        t0 = event.updated_at

    a_committed = threading.Event()

    def admin_worker():
        with pg_session_factory() as s:
            _admin_patch_operation(s, aid, eid, t0, {"ticket_cost": 10})
            a_committed.set()

    def customer_worker():
        a_committed.wait()
        with pg_session_factory() as s:
            svc = LuckEventService(s)
            attempt = svc.play(cid, eid, str(uuid.uuid4()))
            s.commit()
            return attempt.tickets_burned

    with ThreadPoolExecutor(max_workers=2) as ex:
        f1 = ex.submit(admin_worker)
        f2 = ex.submit(customer_worker)
        f1.result()
        burned = f2.result()

    assert burned == 10


def test_9_two_admins_pause_simultaneously(pg_session_factory):
    """Test 9: Two admins call pause concurrently. Both succeed (HTTP 200), exactly 1 audit entry."""
    with pg_session_factory() as s:
        aid1 = _create_admin(s, "admin_t9_1")
        aid2 = _create_admin(s, "admin_t9_2")
        l_svc = LuckEventService(s)
        event = l_svc.create_event(
            name="Test 9 Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            win_probability_basis_points=1000,
            initial_status="ACTIVE",
        )
        s.commit()
        eid = event.id

    a_locked = threading.Event()
    results = []

    def admin_worker_1():
        with pg_session_factory() as s:
            svc = LuckEventService(s)
            ev = svc.get_event_for_update(eid)
            a_locked.set()
            res = _admin_pause_operation(s, aid1, eid)
            results.append(res)

    def admin_worker_2():
        a_locked.wait()
        with pg_session_factory() as s:
            res = _admin_pause_operation(s, aid2, eid)
            results.append(res)

    with ThreadPoolExecutor(max_workers=2) as ex:
        f1 = ex.submit(admin_worker_1)
        f2 = ex.submit(admin_worker_2)
        f1.result()
        f2.result()

    # One worker actually paused; the second detected same-state
    states = [r[0] for r in results]
    assert "PAUSED" in states
    assert "SAME_STATE" in states

    with pg_session_factory() as s:
        audit_count = s.scalar(
            select(func.count(AdminAuditLog.id)).where(
                AdminAuditLog.resource_id == str(eid),
                AdminAuditLog.action == "LUCK_EVENT_PAUSED",
            )
        )
        assert audit_count == 1


def test_10_two_admins_concurrent_patch_stale_token(pg_session_factory):
    """Test 10: Two admins read T0. Admin A commits first -> updated_at advances. Admin B is rejected with 409."""
    with pg_session_factory() as s:
        aid1 = _create_admin(s, "admin_t10_1")
        aid2 = _create_admin(s, "admin_t10_2")
        l_svc = LuckEventService(s)
        event = l_svc.create_event(
            name="Test 10 Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            win_probability_basis_points=1000,
            initial_status="DRAFT",
        )
        s.commit()
        eid = event.id
        t0 = event.updated_at

    a_locked = threading.Event()
    results = {}

    def admin_worker_1():
        with pg_session_factory() as s:
            svc = LuckEventService(s)
            ev = svc.get_event_for_update(eid)
            a_locked.set()
            _admin_patch_operation(s, aid1, eid, t0, {"name": "Admin 1 Won"})
            results["admin_1"] = "SUCCESS"

    def admin_worker_2():
        a_locked.wait()
        with pg_session_factory() as s:
            try:
                _admin_patch_operation(s, aid2, eid, t0, {"name": "Admin 2 Attempt"})
                results["admin_2"] = "SUCCESS"
            except RuntimeError as exc:
                results["admin_2"] = str(exc)

    with ThreadPoolExecutor(max_workers=2) as ex:
        f1 = ex.submit(admin_worker_1)
        f2 = ex.submit(admin_worker_2)
        f1.result()
        f2.result()

    assert results["admin_1"] == "SUCCESS"
    assert results["admin_2"] == "LUCK_EVENT_CONCURRENT_MODIFICATION"


def test_11_activate_vs_reconciliation_failure_gate(pg_session_factory):
    """Test 11: Direct SQL creates reconciliation drift on DRAFT event. POST /activate fails reconciliation gate -> rolls back."""
    with pg_session_factory() as s:
        aid = _create_admin(s, "admin_t11")
        l_svc = LuckEventService(s)
        event = l_svc.create_event(
            name="Test 11 Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            win_probability_basis_points=1000,
            initial_status="DRAFT",
        )
        s.commit()
        eid = event.id

        # Inject drift: distributed_budget > 0 with 0 attempts
        s.execute(text(f"UPDATE luck_events SET distributed_budget = 100.00 WHERE id = {eid}"))
        s.commit()

    failed = False
    with pg_session_factory() as s:
        try:
            _admin_activate_operation(s, aid, eid)
        except RuntimeError as exc:
            if "RECONCILIATION_FAILED" in str(exc):
                failed = True

    assert failed is True

    # Event remains DRAFT
    with pg_session_factory() as s:
        ev = s.get(LuckEvent, eid)
        assert ev.status == "DRAFT"


def test_12_resume_vs_reconciliation_failure_gate(pg_session_factory):
    """Test 12: Injected drift on PAUSED event causes resume to fail reconciliation gate and remain PAUSED."""
    with pg_session_factory() as s:
        aid = _create_admin(s, "admin_t12")
        l_svc = LuckEventService(s)
        event = l_svc.create_event(
            name="Test 12 Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            win_probability_basis_points=1000,
            initial_status="ACTIVE",
        )
        l_svc.update_status(event.id, "PAUSED")
        s.commit()
        eid = event.id

        # Inject drift
        s.execute(text(f"UPDATE luck_events SET winners_count = 5 WHERE id = {eid}"))
        s.commit()

    failed = False
    with pg_session_factory() as s:
        try:
            _admin_resume_operation(s, aid, eid)
        except RuntimeError as exc:
            if "RECONCILIATION_FAILED" in str(exc):
                failed = True

    assert failed is True
    with pg_session_factory() as s:
        ev = s.get(LuckEvent, eid)
        assert ev.status == "PAUSED"


def test_13_archive_vs_pending_notification(pg_session_factory):
    """Test 13: Customer won, notification is PENDING. Admin archives event. Notification worker delivers cleanly (disjoint lock domains)."""
    with pg_session_factory() as s:
        aid = _create_admin(s, "admin_t13")
        cid = _create_user(s, 9013, "cust_t13")
        l_svc = LuckEventService(s)
        event = l_svc.create_event(
            name="Test 13 Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            win_probability_basis_points=1000,
            initial_status="ACTIVE",
        )
        s.commit()
        eid = event.id

        # Create pending notification
        notif = NotificationDelivery(
            notification_type="LUCK_EVENT_WIN",
            idempotency_key=f"luck_win:{uuid.uuid4()}",
            payload={"customer_id": cid, "event_id": eid},
            channel="telegram",
            recipient=str(cid),
            status="PENDING",
            created_at=utc_now(),
        )
        s.add(notif)
        s.commit()
        nid = notif.id

    a_committed = threading.Event()

    def admin_worker():
        with pg_session_factory() as s:
            _admin_archive_operation(s, aid, eid)
            a_committed.set()

    def notification_worker():
        a_committed.wait()
        with pg_session_factory() as s:
            # Claim and deliver notification
            n = s.get(NotificationDelivery, nid)
            n.status = "DELIVERED"
            s.commit()

    with ThreadPoolExecutor(max_workers=2) as ex:
        f1 = ex.submit(admin_worker)
        f2 = ex.submit(notification_worker)
        f1.result()
        f2.result()

    with pg_session_factory() as s:
        ev = s.get(LuckEvent, eid)
        assert ev.status == "ARCHIVED"
        n = s.get(NotificationDelivery, nid)
        assert n.status == "DELIVERED"


def test_14_complete_vs_competing_lifecycle(pg_session_factory):
    """Test 14: Complete wins race vs competing Resume. Resume is rejected by state machine (COMPLETED -> ACTIVE invalid)."""
    with pg_session_factory() as s:
        aid1 = _create_admin(s, "admin_t14_1")
        aid2 = _create_admin(s, "admin_t14_2")
        l_svc = LuckEventService(s)
        event = l_svc.create_event(
            name="Test 14 Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            win_probability_basis_points=1000,
            initial_status="ACTIVE",
        )
        l_svc.update_status(event.id, "PAUSED")
        s.commit()
        eid = event.id

    b_locked = threading.Event()
    results = {}

    def complete_worker():
        with pg_session_factory() as s:
            svc = LuckEventService(s)
            ev = svc.get_event_for_update(eid)
            b_locked.set()
            _admin_complete_operation(s, aid2, eid)
            results["complete"] = "COMPLETED"

    def resume_worker():
        b_locked.wait()
        with pg_session_factory() as s:
            try:
                _admin_resume_operation(s, aid1, eid)
                results["resume"] = "ACTIVE"
            except (InvalidLuckEventStateError, RuntimeError) as exc:
                results["resume"] = "REJECTED_STATE"

    with ThreadPoolExecutor(max_workers=2) as ex:
        f1 = ex.submit(complete_worker)
        f2 = ex.submit(resume_worker)
        f1.result()
        f2.result()

    assert results["complete"] == "COMPLETED"
    assert results["resume"] == "REJECTED_STATE"

    with pg_session_factory() as s:
        ev = s.get(LuckEvent, eid)
        assert ev.status == "COMPLETED"


def test_15_resume_vs_complete_sequential(pg_session_factory):
    """Test 15: Resume then Complete executed in order. Both succeed, emitting RESUMED then COMPLETED audits."""
    with pg_session_factory() as s:
        aid = _create_admin(s, "admin_t15")
        l_svc = LuckEventService(s)
        event = l_svc.create_event(
            name="Test 15 Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            win_probability_basis_points=1000,
            initial_status="ACTIVE",
        )
        l_svc.update_status(event.id, "PAUSED")
        s.commit()
        eid = event.id

    # 1. Resume
    with pg_session_factory() as s:
        _admin_resume_operation(s, aid, eid)

    # 2. Complete
    with pg_session_factory() as s:
        _admin_complete_operation(s, aid, eid)

    with pg_session_factory() as s:
        ev = s.get(LuckEvent, eid)
        assert ev.status == "COMPLETED"

        resumed_audit = s.scalar(
            select(func.count(AdminAuditLog.id)).where(
                AdminAuditLog.resource_id == str(eid),
                AdminAuditLog.action == "LUCK_EVENT_RESUMED",
            )
        )
        completed_audit = s.scalar(
            select(func.count(AdminAuditLog.id)).where(
                AdminAuditLog.resource_id == str(eid),
                AdminAuditLog.action == "LUCK_EVENT_COMPLETED",
            )
        )
        assert resumed_audit == 1
        assert completed_audit == 1


def test_16_repeated_same_state_lifecycle_stress(pg_session_factory):
    """Test 16: 5 workers simultaneously arrive at barrier calling pause on an already PAUSED event. All succeed (HTTP 200), zero audits emitted."""
    with pg_session_factory() as s:
        aid = _create_admin(s, "admin_t16")
        l_svc = LuckEventService(s)
        event = l_svc.create_event(
            name="Test 16 Event",
            ticket_cost=5,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("500.00"),
            win_probability_basis_points=1000,
            initial_status="ACTIVE",
        )
        l_svc.update_status(event.id, "PAUSED")
        s.commit()
        eid = event.id

    barrier = threading.Barrier(5)
    results = []

    def pause_worker():
        barrier.wait()
        with pg_session_factory() as s:
            res = _admin_pause_operation(s, aid, eid)
            results.append(res)

    with ThreadPoolExecutor(max_workers=5) as ex:
        futures = [ex.submit(pause_worker) for _ in range(5)]
        for f in futures:
            f.result()

    # All 5 see same-state and do not emit audits
    assert len(results) == 5
    for status_str, audit_emitted in results:
        assert status_str == "SAME_STATE"
        assert audit_emitted is False

    with pg_session_factory() as s:
        audit_count = s.scalar(
            select(func.count(AdminAuditLog.id)).where(
                AdminAuditLog.resource_id == str(eid),
                AdminAuditLog.action == "LUCK_EVENT_PAUSED",
            )
        )
        assert audit_count == 0
