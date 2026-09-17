"""tests/test_luck_api.py

Automated tests for the customer Luck Events API (Wallet Economy v2.7 — Phase 4).
Validates:
1. Authentication guards (optional for discovery, required for play and balances).
2. Strict EGP customer contract:
   - Listing filters out non-EGP events.
   - Detail returns 404 for non-EGP events.
   - Play returns 400 UNSUPPORTED_CURRENCY for non-EGP events.
   - Wallet returns currency="EGP".
3. Event discovery, visibility, and half-open time boundary [starts_at, ends_at).
4. Play attempt format validation, error mappings, rate limiting, and replay safety.
5. Customer and event isolation (ATTEMPT_CONFLICT).
6. Balances (/me/tickets and /me/wallet).
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import Base, get_db
from app.main import app, luck_play_rate_limiter, public_rate_limiter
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
from app.services.customer_auth import create_customer_session_token
from app.services.ticket_service import TicketService
from app.services.wallet_service import WalletService


@pytest.fixture
def api_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = TestingSessionLocal()

    # Seed customers
    user_a = User(id=1, telegram_user_id=10001, first_name="Alice", username="alice_user")
    user_b = User(id=2, telegram_user_id=10002, first_name="Bob", username="bob_user")
    session.add_all([user_a, user_b])

    # Seed active EGP event
    event_egp = LuckEvent(
        id=1,
        name="Ramadan Lucky Draw",
        description="Win 100 EGP",
        status="ACTIVE",
        ticket_cost=5,
        prize_amount=Decimal("100.00"),
        currency="EGP",
        win_probability_basis_points=10000,  # 100% win for test
        budget_cap=Decimal("1000.00"),
        distributed_budget=Decimal("0.00"),
        winners_count=0,
        starts_at=datetime.now(UTC) - timedelta(days=1),
        ends_at=datetime.now(UTC) + timedelta(days=1),
    )

    # Seed USD event (non-EGP)
    event_usd = LuckEvent(
        id=2,
        name="USD Global Draw",
        description="Win 50 USD",
        status="ACTIVE",
        ticket_cost=5,
        prize_amount=Decimal("50.00"),
        currency="USD",
        win_probability_basis_points=5000,
        budget_cap=Decimal("500.00"),
        distributed_budget=Decimal("0.00"),
        winners_count=0,
        starts_at=datetime.now(UTC) - timedelta(days=1),
        ends_at=datetime.now(UTC) + timedelta(days=1),
    )

    # Seed hidden statuses
    event_draft = LuckEvent(
        id=3,
        name="Draft Draw",
        status="DRAFT",
        ticket_cost=5,
        prize_amount=Decimal("50.00"),
        currency="EGP",
        win_probability_basis_points=5000,
        budget_cap=Decimal("500.00"),
    )
    event_paused = LuckEvent(
        id=4,
        name="Paused Draw",
        status="PAUSED",
        ticket_cost=5,
        prize_amount=Decimal("50.00"),
        currency="EGP",
        win_probability_basis_points=5000,
        budget_cap=Decimal("500.00"),
    )
    event_exhausted = LuckEvent(
        id=5,
        name="Exhausted Draw",
        status="EXHAUSTED",
        ticket_cost=5,
        prize_amount=Decimal("50.00"),
        currency="EGP",
        win_probability_basis_points=5000,
        budget_cap=Decimal("50.00"),
        distributed_budget=Decimal("50.00"),
    )
    event_completed = LuckEvent(
        id=6,
        name="Completed Draw",
        status="COMPLETED",
        ticket_cost=5,
        prize_amount=Decimal("50.00"),
        currency="EGP",
        win_probability_basis_points=5000,
        budget_cap=Decimal("500.00"),
        ends_at=datetime.now(UTC) - timedelta(days=1),
    )

    session.add_all([event_egp, event_usd, event_draft, event_paused, event_exhausted, event_completed])
    session.commit()

    # Credit Alice with 50 tickets
    ticket_svc = TicketService(session)
    ticket_svc.earn_tickets(user_a.id, 50, "INITIAL_CREDIT", "init_a")

    session.commit()

    yield session
    session.close()
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def client_env(api_db: Session):
    test_settings = Settings(
        telegram_bot_token="123456:TEST_BOT_TOKEN",
        telegram_miniapp_jwt_secret="test_jwt_secret_phase4_2026",
        auto_create_tables=False,
    )
    luck_play_rate_limiter.reset()
    public_rate_limiter.reset()

    from app.config import get_settings
    from app.db import get_db

    app.dependency_overrides[get_db] = lambda: api_db
    app.dependency_overrides[get_settings] = lambda: test_settings

    test_client = TestClient(app)
    yield test_client, test_settings, api_db

    app.dependency_overrides.clear()
    luck_play_rate_limiter.reset()
    public_rate_limiter.reset()


def _auth_headers(user: User, settings: Settings) -> dict[str, str]:
    from app.services.customer_auth import create_customer_session_token, get_token_secret
    secret = get_token_secret(settings)
    token = create_customer_session_token(
        telegram_user_id=user.telegram_user_id,
        user_id=user.id,
        secret_key=secret,
    )
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# 1. Authentication Tests
# ---------------------------------------------------------------------------

def test_auth_guards(client_env):
    client, settings, db = client_env
    user = db.get(User, 1)
    attempt_id = str(uuid.uuid4())

    # Play requires auth
    res_play = client.post(f"/api/v1/market/luck-events/1/play", json={"attempt_id": attempt_id})
    assert res_play.status_code == 401

    # Tickets requires auth
    res_tix = client.get("/api/v1/market/me/tickets")
    assert res_tix.status_code == 401

    # Wallet requires auth
    res_wal = client.get("/api/v1/market/me/wallet")
    assert res_wal.status_code == 401

    # Discovery endpoints work without auth
    res_list = client.get("/api/v1/market/luck-events")
    assert res_list.status_code == 200

    res_detail = client.get("/api/v1/market/luck-events/1")
    assert res_detail.status_code == 200


# ---------------------------------------------------------------------------
# 2. Strict EGP Customer Contract & Discovery
# ---------------------------------------------------------------------------

def test_luck_events_listing_egp_only_and_visible_statuses(client_env):
    client, settings, db = client_env

    res = client.get("/api/v1/market/luck-events")
    assert res.status_code == 200
    data = res.json()

    # Only EGP events: event_egp (id=1), event_exhausted (id=5), event_completed (id=6)
    event_ids = [e["id"] for e in data]
    assert 1 in event_ids
    assert 5 in event_ids
    assert 6 in event_ids

    # USD event (id=2) MUST NOT appear
    assert 2 not in event_ids

    # DRAFT (id=3) and PAUSED (id=4) MUST NOT appear
    assert 3 not in event_ids
    assert 4 not in event_ids

    # All returned events have currency EGP
    for item in data:
        assert item["currency"] == "EGP"

    # ACTIVE is ordered first
    assert data[0]["status"] == "ACTIVE"


def test_luck_events_detail_egp_only_and_sensitive_masking(client_env):
    client, settings, db = client_env

    # 1. EGP event details
    res_egp = client.get("/api/v1/market/luck-events/1")
    assert res_egp.status_code == 200
    detail = res_egp.json()
    assert detail["id"] == 1
    assert detail["name"] == "Ramadan Lucky Draw"
    assert detail["currency"] == "EGP"
    assert detail["is_playable"] is True
    assert detail["is_exhausted"] is False

    # Sensitive fields MUST NOT be exposed
    assert "win_probability_basis_points" not in detail
    assert "budget_cap" not in detail
    assert "distributed_budget" not in detail
    assert "winners_count" not in detail
    assert "max_winners" not in detail

    # 2. Non-EGP event (USD id=2) returns 404
    res_usd = client.get("/api/v1/market/luck-events/2")
    assert res_usd.status_code == 404
    assert res_usd.headers.get("X-Error-Code") == "EVENT_NOT_FOUND"

    # 3. Hidden events return 404
    res_draft = client.get("/api/v1/market/luck-events/3")
    assert res_draft.status_code == 404
    assert res_draft.headers.get("X-Error-Code") == "EVENT_NOT_FOUND"

    res_paused = client.get("/api/v1/market/luck-events/4")
    assert res_paused.status_code == 404
    assert res_paused.headers.get("X-Error-Code") == "EVENT_NOT_FOUND"


# ---------------------------------------------------------------------------
# 3. Read-Side Half-Open Time Boundary [starts_at, ends_at)
# ---------------------------------------------------------------------------

def test_time_boundary_read_side_half_open(client_env):
    client, settings, db = client_env

    now = datetime.now(UTC)
    t_end = now + timedelta(hours=2)

    # Create event with exact ends_at = t_end
    event = LuckEvent(
        id=20,
        name="Timed Event",
        status="ACTIVE",
        ticket_cost=5,
        prize_amount=Decimal("100.00"),
        currency="EGP",
        win_probability_basis_points=5000,
        budget_cap=Decimal("1000.00"),
        starts_at=now - timedelta(hours=1),
        ends_at=t_end,
    )
    db.add(event)
    db.commit()

    from app.customer_api import _compute_is_playable

    # At now < ends_at -> True
    assert _compute_is_playable(event) is True

    # At now == ends_at -> False (half-open upper bound!)
    event.ends_at = now
    assert _compute_is_playable(event) is False

    # At now > ends_at -> False
    event.ends_at = now - timedelta(seconds=1)
    assert _compute_is_playable(event) is False


# ---------------------------------------------------------------------------
# 4. Play Endpoint: Format, Gating, and Eligibility Validation
# ---------------------------------------------------------------------------

def test_play_invalid_attempt_id_format(client_env):
    client, settings, db = client_env
    user_a = db.get(User, 1)
    headers = _auth_headers(user_a, settings)

    # Malformed IDs
    for bad_id in ["not-a-uuid", "12345", "550E8400-E29B-41D4-A716-446655440000", str(uuid.uuid4()) + "-extra"]:
        res = client.post("/api/v1/market/luck-events/1/play", json={"attempt_id": bad_id}, headers=headers)
        assert res.status_code == 400
        assert res.headers.get("X-Error-Code") == "INVALID_ATTEMPT_ID"


def test_play_non_egp_event_rejected(client_env):
    client, settings, db = client_env
    user_a = db.get(User, 1)
    headers = _auth_headers(user_a, settings)
    attempt_id = str(uuid.uuid4())

    # Event 2 has currency == USD
    res = client.post("/api/v1/market/luck-events/2/play", json={"attempt_id": attempt_id}, headers=headers)
    assert res.status_code == 400
    assert res.headers.get("X-Error-Code") == "UNSUPPORTED_CURRENCY"

    # Verify no tickets burned
    bal = db.scalar(select(CustomerTicketBalance).where(CustomerTicketBalance.customer_id == user_a.id))
    assert bal.available_tickets == 50


def test_play_event_eligibility_errors(client_env):
    client, settings, db = client_env
    user_a = db.get(User, 1)
    headers = _auth_headers(user_a, settings)

    # 1. Non-existent event -> 404
    res_404 = client.post("/api/v1/market/luck-events/999/play", json={"attempt_id": str(uuid.uuid4())}, headers=headers)
    assert res_404.status_code == 404
    assert res_404.headers.get("X-Error-Code") == "EVENT_NOT_FOUND"

    # 2. DRAFT/PAUSED -> 400 EVENT_NOT_ACTIVE
    res_draft = client.post("/api/v1/market/luck-events/3/play", json={"attempt_id": str(uuid.uuid4())}, headers=headers)
    assert res_draft.status_code == 400
    assert res_draft.headers.get("X-Error-Code") == "EVENT_NOT_ACTIVE"

    # 3. EXHAUSTED -> 400 EVENT_EXHAUSTED
    res_exh = client.post("/api/v1/market/luck-events/5/play", json={"attempt_id": str(uuid.uuid4())}, headers=headers)
    assert res_exh.status_code == 400
    assert res_exh.headers.get("X-Error-Code") == "EVENT_EXHAUSTED"

    # 4. COMPLETED -> 400 EVENT_COMPLETED
    res_comp = client.post("/api/v1/market/luck-events/6/play", json={"attempt_id": str(uuid.uuid4())}, headers=headers)
    assert res_comp.status_code == 400
    assert res_comp.headers.get("X-Error-Code") == "EVENT_COMPLETED"


def test_play_insufficient_tickets(client_env):
    client, settings, db = client_env
    user_b = db.get(User, 2)  # Bob has 0 tickets
    headers = _auth_headers(user_b, settings)
    attempt_id = str(uuid.uuid4())

    res = client.post("/api/v1/market/luck-events/1/play", json={"attempt_id": attempt_id}, headers=headers)
    assert res.status_code == 400
    assert res.headers.get("X-Error-Code") == "INSUFFICIENT_TICKETS"


# ---------------------------------------------------------------------------
# 5. Play WIN, LOSS, and Idempotent Replay
# ---------------------------------------------------------------------------

def test_play_win_flow_and_idempotent_replay(client_env):
    client, settings, db = client_env
    user_a = db.get(User, 1)  # Alice has 50 tickets, Event 1 has 100% win probability
    headers = _auth_headers(user_a, settings)
    attempt_id = str(uuid.uuid4())

    # --- Initial Winning Play ---
    res = client.post("/api/v1/market/luck-events/1/play", json={"attempt_id": attempt_id}, headers=headers)
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is True
    assert data["is_win"] is True
    assert data["attempt_id"] == attempt_id
    assert data["event_id"] == 1
    assert data["tickets_burned"] == 5
    assert Decimal(data["prize_amount"]) == Decimal("100.00")
    assert data["currency"] == "EGP"
    assert "تهانينا" in data["message"]

    # Verify Database State
    bal = db.scalar(select(CustomerTicketBalance).where(CustomerTicketBalance.customer_id == user_a.id))
    assert bal.available_tickets == 45
    assert bal.total_spent_tickets == 5

    wallet = db.scalar(select(UserWallet).where(UserWallet.customer_id == user_a.id, UserWallet.currency == "EGP"))
    assert wallet.balance == Decimal("100.00")
    assert wallet.total_earned == Decimal("100.00")

    # Notification outbox row enqueued
    delivery = db.scalar(select(NotificationDelivery).where(NotificationDelivery.idempotency_key == f"luck_win:{attempt_id}"))
    assert delivery is not None
    assert delivery.status == "PENDING"
    assert delivery.recipient == str(user_a.telegram_user_id)

    # --- Idempotent Replay with Same attempt_id ---
    res_replay = client.post("/api/v1/market/luck-events/1/play", json={"attempt_id": attempt_id}, headers=headers)
    assert res_replay.status_code == 200
    replay_data = res_replay.json()
    assert replay_data == data  # Identical result

    # Verify no double deduction or double credit
    db.refresh(bal)
    db.refresh(wallet)
    assert bal.available_tickets == 45
    assert wallet.balance == Decimal("100.00")

    # Only 1 attempt row in DB
    attempts = db.scalars(select(LuckEventAttempt).where(LuckEventAttempt.attempt_id == attempt_id)).all()
    assert len(attempts) == 1

    # Only 1 ticket burn row
    burns = db.scalars(select(CustomerTicket).where(CustomerTicket.source_id == attempt_id)).all()
    assert len(burns) == 1

    # Only 1 wallet transaction row
    wallet_txs = db.scalars(select(WalletTransaction).where(WalletTransaction.reference_id == attempt_id)).all()
    assert len(wallet_txs) == 1


def test_play_loss_flow(client_env):
    client, settings, db = client_env
    user_a = db.get(User, 1)

    # Create low win probability event (valid range: 1..10000)
    loss_event = LuckEvent(
        id=30,
        name="Loss Event",
        status="ACTIVE",
        ticket_cost=10,
        prize_amount=Decimal("100.00"),
        currency="EGP",
        win_probability_basis_points=1,  # 0.01% win
        budget_cap=Decimal("1000.00"),
        distributed_budget=Decimal("0.00"),
    )
    db.add(loss_event)
    db.commit()

    import secrets
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(secrets, "randbelow", lambda n: 5000)  # roll = 5001 > 1 -> loss

    headers = _auth_headers(user_a, settings)
    attempt_id = str(uuid.uuid4())

    res = client.post("/api/v1/market/luck-events/30/play", json={"attempt_id": attempt_id}, headers=headers)
    monkeypatch.undo()
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is True
    assert data["is_win"] is False
    assert data["attempt_id"] == attempt_id
    assert data["tickets_burned"] == 10
    assert data["prize_amount"] is None
    assert "حظاً أوفر" in data["message"]

    # Verify tickets deducted, but no wallet credit and no notification row
    bal = db.scalar(select(CustomerTicketBalance).where(CustomerTicketBalance.customer_id == user_a.id))
    assert bal.total_spent_tickets == 10

    # No notification row for loss
    delivery = db.scalar(select(NotificationDelivery).where(NotificationDelivery.idempotency_key == f"luck_win:{attempt_id}"))
    assert delivery is None


# ---------------------------------------------------------------------------
# 6. Customer & Event Isolation (ATTEMPT_CONFLICT)
# ---------------------------------------------------------------------------

def test_play_cross_customer_attempt_conflict(client_env):
    client, settings, db = client_env
    user_a = db.get(User, 1)
    user_b = db.get(User, 2)
    attempt_id = str(uuid.uuid4())

    # User A plays
    headers_a = _auth_headers(user_a, settings)
    res_a = client.post("/api/v1/market/luck-events/1/play", json={"attempt_id": attempt_id}, headers=headers_a)
    assert res_a.status_code == 200

    # User B attempts to replay User A's attempt_id -> 409 ATTEMPT_CONFLICT
    headers_b = _auth_headers(user_b, settings)
    res_b = client.post("/api/v1/market/luck-events/1/play", json={"attempt_id": attempt_id}, headers=headers_b)
    assert res_b.status_code == 409
    assert res_b.headers.get("X-Error-Code") == "ATTEMPT_CONFLICT"


def test_play_cross_event_attempt_conflict(client_env):
    client, settings, db = client_env
    user_a = db.get(User, 1)
    attempt_id = str(uuid.uuid4())

    # Create a second active EGP event
    event2 = LuckEvent(
        id=40,
        name="Second Draw",
        status="ACTIVE",
        ticket_cost=5,
        prize_amount=Decimal("50.00"),
        currency="EGP",
        win_probability_basis_points=5000,
        budget_cap=Decimal("500.00"),
    )
    db.add(event2)
    db.commit()

    headers = _auth_headers(user_a, settings)

    # User A plays on Event 1
    res1 = client.post("/api/v1/market/luck-events/1/play", json={"attempt_id": attempt_id}, headers=headers)
    assert res1.status_code == 200

    # User A attempts to reuse attempt_id on Event 40 -> 409 ATTEMPT_CONFLICT
    res2 = client.post("/api/v1/market/luck-events/40/play", json={"attempt_id": attempt_id}, headers=headers)
    assert res2.status_code == 409
    assert res2.headers.get("X-Error-Code") == "ATTEMPT_CONFLICT"


# ---------------------------------------------------------------------------
# 7. Rate Limiting & Replay Bypass
# ---------------------------------------------------------------------------

def test_play_rate_limiting_and_replay_bypass(client_env):
    client, settings, db = client_env
    user_a = db.get(User, 1)
    headers = _auth_headers(user_a, settings)

    committed_attempt_id = None

    # Perform 5 fresh plays (all succeed within 60s window)
    for i in range(5):
        att_id = str(uuid.uuid4())
        if i == 0:
            committed_attempt_id = att_id
        res = client.post("/api/v1/market/luck-events/1/play", json={"attempt_id": att_id}, headers=headers)
        assert res.status_code == 200

    # 6th fresh play in 60s -> 429 RATE_LIMITED
    fresh_6th = str(uuid.uuid4())
    res_limit = client.post("/api/v1/market/luck-events/1/play", json={"attempt_id": fresh_6th}, headers=headers)
    assert res_limit.status_code == 429
    assert res_limit.headers.get("X-Error-Code") == "RATE_LIMITED"

    # Replay of already committed attempt -> succeeds with 200 even while rate limit is exhausted!
    res_replay = client.post("/api/v1/market/luck-events/1/play", json={"attempt_id": committed_attempt_id}, headers=headers)
    assert res_replay.status_code == 200


# ---------------------------------------------------------------------------
# 8. Customer Balances Endpoints
# ---------------------------------------------------------------------------

def test_customer_balances_endpoints(client_env):
    client, settings, db = client_env
    user_a = db.get(User, 1)
    headers = _auth_headers(user_a, settings)

    # Play once to burn 5 tickets and win 100 EGP
    client.post("/api/v1/market/luck-events/1/play", json={"attempt_id": str(uuid.uuid4())}, headers=headers)

    # 1. /me/tickets
    res_tix = client.get("/api/v1/market/me/tickets", headers=headers)
    assert res_tix.status_code == 200
    tix_data = res_tix.json()
    assert tix_data["available_tickets"] == 45
    assert tix_data["total_earned"] == 50
    assert tix_data["total_spent"] == 5

    # 2. /me/wallet
    res_wal = client.get("/api/v1/market/me/wallet", headers=headers)
    assert res_wal.status_code == 200
    wal_data = res_wal.json()
    assert wal_data["currency"] == "EGP"
    assert Decimal(str(wal_data["balance"])) == Decimal("100.00")
    assert Decimal(str(wal_data["total_earned"])) == Decimal("100.00")
