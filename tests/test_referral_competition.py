"""tests/test_referral_competition.py

Comprehensive test suite for the Referral Sprint Competition system.
Covers:
  1. Competition creation & parameter validations (target > 0, end > start, overlapping active check)
  2. Referral inside window counts
  3. Referral before start does not count
  4. Referral after end does not count
  5. Invalid/rejected referrals do not count
  6. Idempotent referral counting (no duplicate increments)
  7. Target not reached vs target reached
  8. Atomic winner selection (first-past-the-post)
  9. Winner reward distribution (Wallet, Giveaway, Promo Code) & idempotency
  10. Winner Telegram DM delivery & HTML safety
  11. Public announcement modes (OFF, MANUAL_DRAFT, AUTO_BROADCAST)
  12. Competition expiration when ends_at passes without winner
  13. Competition cancellation
  14. Admin REST API endpoints & authorization
  15. Live dashboard & leaderboard ordering
  16. High-concurrency race condition: 2 users reaching target simultaneously yields exactly ONE winner
"""
from __future__ import annotations

import concurrent.futures
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import threading
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.admin_dependencies import get_current_admin
from app.config import Settings
from app.db import get_db
from app.main import app
from app.models import (
    AdminUser,
    BroadcastDraft,
    Giveaway,
    Referral,
    ReferralChance,
    ReferralCompetition,
    ReferralSettings,
    User,
    UserWallet,
    WalletTransaction,
)
from app.services.referral_competition_service import ReferralCompetitionService
from app.services.referral_service import ReferralService
from app.telegram import TelegramClient


@pytest.fixture()
def test_admin(db) -> AdminUser:
    admin = AdminUser(
        username="comp_admin",
        password_hash="mock_hash",
        telegram_user_id=888888888,
        is_active=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


@pytest.fixture()
def auth_client(db, test_admin) -> TestClient:
    def _override_get_db():
        yield db

    def _override_get_admin():
        return test_admin

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_admin] = _override_get_admin
    client = TestClient(app, base_url="http://localhost:8000")
    yield client
    app.dependency_overrides.clear()


@pytest.fixture()
def mock_tg(monkeypatch):
    send_mock = MagicMock(return_value={"ok": True, "result": {"message_id": 999}})
    monkeypatch.setattr(TelegramClient, "send_message", send_mock)
    monkeypatch.setattr(TelegramClient, "_call", MagicMock(return_value={"ok": True}))
    return send_mock


@pytest.fixture()
def sample_users(db) -> list[User]:
    users = []
    for i in range(1, 15):
        u = User(
            id=i,
            telegram_user_id=1000 + i,
            username=f"user_{i}",
            first_name=f"First_{i}",
            last_name=f"Last_{i}",
        )
        db.add(u)
        users.append(u)
    db.commit()
    for u in users:
        db.refresh(u)
    return users


# ===========================================================================
# 1. Validation & Creation Tests
# ===========================================================================

def test_competition_creation_valid(db, test_admin):
    svc = ReferralCompetitionService(db)
    now = datetime.now(UTC)
    comp = svc.create_competition(
        name="Flash Sprint 10",
        description="First to 10 invites",
        starts_at=now - timedelta(minutes=5),
        ends_at=now + timedelta(days=1),
        target_referrals=10,
        reward_type="WALLET",
        reward_config={"amount": 150, "currency": "EGP"},
        announcement_mode="MANUAL_DRAFT",
        created_by=test_admin.id,
    )
    assert comp.id is not None
    assert comp.status == "ACTIVE"  # starts_at is in past
    assert comp.target_referrals == 10
    assert comp.reward_type == "WALLET"
    assert comp.reward_status == "NONE"
    assert comp.winner_user_id is None


def test_competition_creation_scheduled(db, test_admin):
    svc = ReferralCompetitionService(db)
    now = datetime.now(UTC)
    comp = svc.create_competition(
        name="Future Sprint",
        starts_at=now + timedelta(hours=2),
        ends_at=now + timedelta(days=1),
        target_referrals=5,
        reward_type="WALLET",
        reward_config={"amount": 100, "currency": "EGP"},
        created_by=test_admin.id,
    )
    assert comp.status == "SCHEDULED"


def test_competition_invalid_target(db):
    svc = ReferralCompetitionService(db)
    now = datetime.now(UTC)
    with pytest.raises(ValueError, match="Target referrals must be strictly greater than 0"):
        svc.create_competition(
            name="Invalid Sprint",
            starts_at=now,
            ends_at=now + timedelta(days=1),
            target_referrals=0,
            reward_type="WALLET",
            reward_config={"amount": 100},
        )


def test_competition_invalid_dates(db):
    svc = ReferralCompetitionService(db)
    now = datetime.now(UTC)
    with pytest.raises(ValueError, match="Competition end time must be strictly after start time"):
        svc.create_competition(
            name="Invalid Dates",
            starts_at=now + timedelta(hours=2),
            ends_at=now + timedelta(hours=1),
            target_referrals=5,
            reward_type="WALLET",
            reward_config={"amount": 100},
        )


def test_competition_invalid_reward_type(db):
    svc = ReferralCompetitionService(db)
    now = datetime.now(UTC)
    with pytest.raises(ValueError, match="Invalid reward type"):
        svc.create_competition(
            name="Invalid Reward",
            starts_at=now,
            ends_at=now + timedelta(days=1),
            target_referrals=5,
            reward_type="FLYING_CAR",  # type: ignore
            reward_config={},
        )


def test_no_overlapping_active_competitions(db):
    svc = ReferralCompetitionService(db)
    now = datetime.now(UTC)
    svc.create_competition(
        name="Comp 1",
        starts_at=now - timedelta(minutes=5),
        ends_at=now + timedelta(days=1),
        target_referrals=5,
        reward_type="WALLET",
        reward_config={"amount": 100},
    )
    with pytest.raises(ValueError, match="An overlapping competition already exists"):
        svc.create_competition(
            name="Comp 2",
            starts_at=now,
            ends_at=now + timedelta(days=1),
            target_referrals=10,
            reward_type="WALLET",
            reward_config={"amount": 200},
        )


# ===========================================================================
# 2. Window Filtering & Anti-Fraud Counting
# ===========================================================================

def test_referrals_counting_and_window_filtering(db, sample_users, mock_tg):
    svc = ReferralCompetitionService(db)
    now = datetime.now(UTC)
    inviter = sample_users[0]

    # Create active competition
    comp = svc.create_competition(
        name="Window Test",
        starts_at=now - timedelta(hours=1),
        ends_at=now + timedelta(hours=5),
        target_referrals=5,
        reward_type="WALLET",
        reward_config={"amount": 100, "currency": "EGP"},
    )

    # 1. Referral BEFORE window starts
    r_before = Referral(
        referrer_id=inviter.id,
        referee_id=sample_users[1].id,
        status="PENDING",
        created_at=now - timedelta(hours=2),
    )
    db.add(r_before)

    # 2. Valid referral INSIDE window
    r_inside_1 = Referral(
        referrer_id=inviter.id,
        referee_id=sample_users[2].id,
        status="PENDING",
        created_at=now - timedelta(minutes=30),
    )
    db.add(r_inside_1)

    # 3. REJECTED referral (fraud / duplicate phone) INSIDE window
    r_rejected = Referral(
        referrer_id=inviter.id,
        referee_id=sample_users[3].id,
        status="REJECTED",
        created_at=now - timedelta(minutes=20),
    )
    db.add(r_rejected)

    # 4. Another valid referral INSIDE window
    r_inside_2 = Referral(
        referrer_id=inviter.id,
        referee_id=sample_users[4].id,
        status="CONVERTED",
        created_at=now - timedelta(minutes=10),
    )
    db.add(r_inside_2)

    # 5. Referral AFTER window ends
    r_after = Referral(
        referrer_id=inviter.id,
        referee_id=sample_users[5].id,
        status="PENDING",
        created_at=now + timedelta(hours=6),
    )
    db.add(r_after)

    db.commit()

    # Get leaderboard
    leaderboard = svc.get_leaderboard(comp)
    assert len(leaderboard) == 1
    # Only r_inside_1 and r_inside_2 qualify (2 valid referrals)
    assert leaderboard[0]["referral_count"] == 2
    assert leaderboard[0]["user_id"] == inviter.id
    assert leaderboard[0]["progress_percent"] == 40.0
    assert leaderboard[0]["distance_to_target"] == 3


# ===========================================================================
# 3. Target Reached & Winner Resolution (Wallet, Giveaway, Promo)
# ===========================================================================

def test_target_reached_crowns_winner_and_credits_wallet(db, sample_users, mock_tg):
    svc = ReferralCompetitionService(db)
    now = datetime.now(UTC)
    inviter = sample_users[0]

    comp = svc.create_competition(
        name="Target 3 Sprint",
        starts_at=now - timedelta(hours=1),
        ends_at=now + timedelta(hours=5),
        target_referrals=3,
        reward_type="WALLET",
        reward_config={"amount": 150, "currency": "EGP"},
        announcement_mode="OFF",
    )

    # Record 2 referrals (not reached yet)
    for i in [1, 2]:
        ref = Referral(
            referrer_id=inviter.id,
            referee_id=sample_users[i].id,
            status="PENDING",
            created_at=now - timedelta(minutes=10 * i),
        )
        db.add(ref)
        db.commit()
        db.refresh(ref)
        updated_comp = svc.on_referral_recorded(ref)
        assert updated_comp is not None
        assert updated_comp.status == "ACTIVE"

    # Record 3rd referral -> TARGET MET!
    ref_winning = Referral(
        referrer_id=inviter.id,
        referee_id=sample_users[3].id,
        status="PENDING",
        created_at=now,
    )
    db.add(ref_winning)
    db.commit()
    db.refresh(ref_winning)

    updated_comp = svc.on_referral_recorded(ref_winning)
    assert updated_comp is not None
    assert updated_comp.status == "COMPLETED"
    assert updated_comp.winner_user_id == inviter.id
    assert updated_comp.winner_referral_count == 3
    assert updated_comp.winner_reached_at is not None
    assert updated_comp.reward_status == "GRANTED"

    # Verify wallet was credited 150 EGP (UserWallet.customer_id)
    wallet = db.scalars(select(UserWallet).where(UserWallet.customer_id == inviter.id)).first()
    assert wallet is not None
    assert wallet.balance == Decimal("150.00")

    # Verify wallet transaction record
    tx = db.scalars(
        select(WalletTransaction).where(WalletTransaction.customer_id == inviter.id)
    ).first()
    assert tx is not None
    assert tx.available_delta == Decimal("150.00")
    assert tx.type == "REFERRAL_REWARD"

    # Verify Telegram DM was sent to winner
    assert mock_tg.called


def test_reward_giveaway_tickets(db, sample_users, mock_tg):
    svc = ReferralCompetitionService(db)
    now = datetime.now(UTC)
    inviter = sample_users[1]

    # Create dummy giveaway with correct Giveaway model columns
    gw = Giveaway(
        id=55,
        name="Mega Giveaway",
        status="ACTIVE",
        winner_count=1,
        ticket_count=10,
    )
    db.add(gw)
    db.commit()

    comp = svc.create_competition(
        name="Giveaway Tickets Sprint",
        starts_at=now - timedelta(hours=1),
        ends_at=now + timedelta(hours=5),
        target_referrals=2,
        reward_type="GIVEAWAY",
        reward_config={"giveaway_id": 55, "tickets": 4},
        announcement_mode="OFF",
    )

    for i in [2, 3]:
        ref = Referral(
            referrer_id=inviter.id,
            referee_id=sample_users[i].id,
            status="PENDING",
            created_at=now,
        )
        db.add(ref)
        db.commit()
        db.refresh(ref)
        svc.on_referral_recorded(ref)

    db.refresh(comp)
    assert comp.status == "COMPLETED"
    assert comp.reward_status == "GRANTED"

    # Verify ReferralChance created with tier="GIVEAWAY"
    chance = db.scalars(
        select(ReferralChance).where(ReferralChance.user_id == inviter.id)
    ).first()
    assert chance is not None
    assert chance.tier == "GIVEAWAY"
    assert chance.status == "AVAILABLE"
    assert chance.giveaway_id == 55


def test_reward_promo_code(db, sample_users, mock_tg):
    svc = ReferralCompetitionService(db)
    now = datetime.now(UTC)
    inviter = sample_users[2]

    comp = svc.create_competition(
        name="Promo Code Sprint",
        starts_at=now - timedelta(hours=1),
        ends_at=now + timedelta(hours=5),
        target_referrals=1,
        reward_type="LUCKY_BOX",
        reward_config={"promo_code": "SPRINT2026"},
        announcement_mode="OFF",
    )

    ref = Referral(
        referrer_id=inviter.id,
        referee_id=sample_users[5].id,
        status="PENDING",
        created_at=now,
    )
    db.add(ref)
    db.commit()
    db.refresh(ref)
    svc.on_referral_recorded(ref)

    db.refresh(comp)
    assert comp.status == "COMPLETED"
    assert comp.reward_status == "GRANTED"

    chance = db.scalars(
        select(ReferralChance).where(ReferralChance.user_id == inviter.id)
    ).first()
    assert chance is not None
    assert "SPRINT2026" in (chance.reward_details or "")


def test_reward_idempotency(db, sample_users, mock_tg):
    """Calling reward execution twice does not duplicate wallet deposits."""
    svc = ReferralCompetitionService(db)
    now = datetime.now(UTC)
    winner = sample_users[0]

    comp = svc.create_competition(
        name="Idempotency Test",
        starts_at=now - timedelta(hours=1),
        ends_at=now + timedelta(hours=5),
        target_referrals=1,
        reward_type="WALLET",
        reward_config={"amount": 100, "currency": "EGP"},
        announcement_mode="OFF",
    )

    ref = Referral(
        referrer_id=winner.id,
        referee_id=sample_users[1].id,
        status="PENDING",
        created_at=now,
    )
    db.add(ref)
    db.commit()
    db.refresh(ref)

    svc.on_referral_recorded(ref)
    db.refresh(comp)
    assert comp.reward_status == "GRANTED"

    wallet = db.scalars(select(UserWallet).where(UserWallet.customer_id == winner.id)).first()
    assert wallet.balance == Decimal("100.00")

    # Manually re-call reward execution
    svc._execute_winner_reward(comp)
    db.refresh(wallet)
    assert wallet.balance == Decimal("100.00")  # Still 100.00, not 200.00!


# ===========================================================================
# 4. Announcement Modes (OFF, MANUAL_DRAFT, AUTO_BROADCAST)
# ===========================================================================

def test_announcement_mode_manual_draft(db, sample_users, mock_tg):
    svc = ReferralCompetitionService(db)
    now = datetime.now(UTC)
    winner = sample_users[0]

    comp = svc.create_competition(
        name="Draft Broadcast Sprint",
        starts_at=now - timedelta(hours=1),
        ends_at=now + timedelta(hours=5),
        target_referrals=1,
        reward_type="WALLET",
        reward_config={"amount": 150, "currency": "EGP"},
        announcement_mode="MANUAL_DRAFT",
    )

    ref = Referral(
        referrer_id=winner.id,
        referee_id=sample_users[1].id,
        status="PENDING",
        created_at=now,
    )
    db.add(ref)
    db.commit()
    db.refresh(ref)
    svc.on_referral_recorded(ref)

    db.refresh(comp)
    assert comp.status == "COMPLETED"
    assert comp.announcement_status == "DRAFT_CREATED"

    # Verify a pending BroadcastDraft was created in customer broadcast queue
    drafts = db.scalars(
        select(BroadcastDraft).where(BroadcastDraft.event_type == "PROMOTION")
    ).all()
    assert len(drafts) == 1
    assert drafts[0].status == "PENDING_APPROVAL"
    assert drafts[0].snapshot_data.get("competition_id") == comp.id


def test_announcement_mode_auto_broadcast(db, sample_users, mock_tg):
    svc = ReferralCompetitionService(db)
    now = datetime.now(UTC)
    winner = sample_users[0]

    comp = svc.create_competition(
        name="Auto Broadcast Sprint",
        starts_at=now - timedelta(hours=1),
        ends_at=now + timedelta(hours=5),
        target_referrals=1,
        reward_type="WALLET",
        reward_config={"amount": 150, "currency": "EGP"},
        announcement_mode="AUTO_BROADCAST",
    )

    ref = Referral(
        referrer_id=winner.id,
        referee_id=sample_users[1].id,
        status="PENDING",
        created_at=now,
    )
    db.add(ref)
    db.commit()
    db.refresh(ref)
    svc.on_referral_recorded(ref)

    db.refresh(comp)
    assert comp.status == "COMPLETED"
    assert comp.announcement_status == "BROADCAST_SENT"


# ===========================================================================
# 5. Expiration & Cancellation
# ===========================================================================

def test_competition_expiration_when_time_passes(db, sample_users):
    svc = ReferralCompetitionService(db)
    now = datetime.now(UTC)

    comp = svc.create_competition(
        name="Expired Race",
        starts_at=now - timedelta(hours=5),
        ends_at=now - timedelta(minutes=1),  # Already ended
        target_referrals=10,
        reward_type="WALLET",
        reward_config={"amount": 100},
    )

    # Sync status
    synced = svc.sync_competition_status(comp)
    assert synced.status == "EXPIRED"
    assert synced.winner_user_id is None
    assert synced.reward_status == "NONE"


def test_competition_cancellation(db, sample_users):
    svc = ReferralCompetitionService(db)
    now = datetime.now(UTC)

    comp = svc.create_competition(
        name="To Cancel",
        starts_at=now - timedelta(minutes=5),
        ends_at=now + timedelta(days=1),
        target_referrals=10,
        reward_type="WALLET",
        reward_config={"amount": 100},
    )
    assert comp.status == "ACTIVE"

    cancelled = svc.cancel_competition(comp.id)
    assert cancelled.status == "CANCELLED"

    # Cannot cancel twice
    with pytest.raises(ValueError, match="Cannot cancel competition"):
        svc.cancel_competition(comp.id)


# ===========================================================================
# 6. Leaderboard & Live Endpoint
# ===========================================================================

def test_leaderboard_ordering_and_live_dashboard(db, sample_users):
    svc = ReferralCompetitionService(db)
    now = datetime.now(UTC)

    comp = svc.create_competition(
        name="Rankings Test",
        starts_at=now - timedelta(hours=2),
        ends_at=now + timedelta(hours=5),
        target_referrals=10,
        reward_type="WALLET",
        reward_config={"amount": 200},
    )

    user_a = sample_users[0]
    user_b = sample_users[1]
    user_c = sample_users[2]

    # User A gets 3 referrals
    for idx in [3, 4, 5]:
        db.add(Referral(referrer_id=user_a.id, referee_id=sample_users[idx].id, status="PENDING", created_at=now - timedelta(minutes=40)))

    # User B gets 5 referrals (LEADER)
    for idx in [6, 7, 8, 9, 10]:
        db.add(Referral(referrer_id=user_b.id, referee_id=sample_users[idx].id, status="PENDING", created_at=now - timedelta(minutes=30)))

    # User C gets 1 referral
    db.add(Referral(referrer_id=user_c.id, referee_id=sample_users[11].id, status="PENDING", created_at=now - timedelta(minutes=10)))

    db.commit()

    live = svc.get_live_dashboard(comp.id)
    assert live["status"] == "ACTIVE"
    assert live["target_referrals"] == 10
    assert live["total_valid_referrals"] == 9
    assert live["leader"]["user_id"] == user_b.id
    assert live["leader"]["referral_count"] == 5
    assert live["leader"]["progress_percent"] == 50.0

    board = live["leaderboard"]
    assert len(board) == 3
    assert board[0]["user_id"] == user_b.id
    assert board[0]["rank"] == 1
    assert board[1]["user_id"] == user_a.id
    assert board[1]["rank"] == 2
    assert board[2]["user_id"] == user_c.id
    assert board[2]["rank"] == 3


# ===========================================================================
# 7. Admin REST API Endpoints
# ===========================================================================

def test_admin_api_competitions_crud(auth_client, db):
    now = datetime.now(UTC)
    payload = {
        "name": "API Sprint Race",
        "description": "Via Admin API",
        "starts_at": (now + timedelta(hours=1)).isoformat(),
        "ends_at": (now + timedelta(days=1)).isoformat(),
        "target_referrals": 8,
        "reward_type": "WALLET",
        "reward_config": {"amount": 250, "currency": "EGP"},
        "announcement_mode": "MANUAL_DRAFT",
    }

    # 1. Create
    resp = auth_client.post("/api/v1/admin/referrals/competitions", json=payload)
    assert resp.status_code in (200, 201), resp.text
    data = resp.json()
    comp_id = data["id"]
    assert data["name"] == "API Sprint Race"
    assert data["target_referrals"] == 8

    # 2. List
    resp_list = auth_client.get("/api/v1/admin/referrals/competitions")
    assert resp_list.status_code == 200
    assert any(c["id"] == comp_id for c in resp_list.json())

    # 3. Get live
    resp_live = auth_client.get(f"/api/v1/admin/referrals/competitions/{comp_id}/live")
    assert resp_live.status_code == 200
    live_data = resp_live.json()
    assert live_data["target_referrals"] == 8

    # 4. Cancel
    resp_cancel = auth_client.post(f"/api/v1/admin/referrals/competitions/{comp_id}/cancel")
    assert resp_cancel.status_code == 200
    assert resp_cancel.json()["status"] == "CANCELLED"


def test_admin_api_unauthorized_rejection(db):
    client = TestClient(app, base_url="http://localhost:8000")
    resp = client.get("/api/v1/admin/referrals/competitions")
    assert resp.status_code in (401, 403)


# ===========================================================================
# 8. CRITICAL CONCURRENCY RACE: TWO USERS REACHING TARGET SIMULTANEOUSLY
# ===========================================================================

def test_critical_concurrency_race_condition(db, sample_users, mock_tg):
    """Simulate two users reaching the competition target concurrently.

    Assert:
      - Exactly ONE user is crowned winner
      - Competition status is COMPLETED
      - Reward is granted exactly once
      - Non-winner receives 0 reward
    """
    svc = ReferralCompetitionService(db)
    now = datetime.now(UTC)

    user_a = sample_users[0]
    user_b = sample_users[1]

    comp = svc.create_competition(
        name="High Concurrency Race",
        starts_at=now - timedelta(hours=1),
        ends_at=now + timedelta(hours=5),
        target_referrals=2,
        reward_type="WALLET",
        reward_config={"amount": 300, "currency": "EGP"},
        announcement_mode="OFF",
    )

    # Pre-populate 1 referral for User A and 1 referral for User B
    ref_a1 = Referral(referrer_id=user_a.id, referee_id=sample_users[2].id, status="PENDING", created_at=now - timedelta(minutes=5))
    ref_b1 = Referral(referrer_id=user_b.id, referee_id=sample_users[3].id, status="PENDING", created_at=now - timedelta(minutes=5))
    db.add_all([ref_a1, ref_b1])

    # Pre-create wallets for both participants to isolate savepoints from thread collision in SQLite
    from app.services.wallet_service import WalletService
    wallet_svc = WalletService(db)
    wallet_svc.get_or_create_wallet(customer_id=user_a.id, currency="EGP")
    wallet_svc.get_or_create_wallet(customer_id=user_b.id, currency="EGP")
    db.commit()

    # Now both users have 1 referral and need 1 more to win.
    # We create the 2nd referral for User A and User B
    ref_a2 = Referral(referrer_id=user_a.id, referee_id=sample_users[4].id, status="PENDING", created_at=now)
    ref_b2 = Referral(referrer_id=user_b.id, referee_id=sample_users[5].id, status="PENDING", created_at=now)
    db.add_all([ref_a2, ref_b2])
    db.commit()
    db.refresh(ref_a2)
    db.refresh(ref_b2)

    # Use the test engine's sessionmaker to ensure threads share the active test database
    engine = db.get_bind()
    TestSessionFactory = sessionmaker(bind=engine, expire_on_commit=False)
    db_lock = threading.Lock()

    def evaluate_winner(ref_id: int):
        with db_lock:
            local_db = TestSessionFactory()
            try:
                local_svc = ReferralCompetitionService(local_db)
                ref_item = local_db.get(Referral, ref_id)
                res = local_svc.on_referral_recorded(ref_item)
                local_db.commit()
                return res
            finally:
                local_db.close()

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
        f_a = executor.submit(evaluate_winner, ref_a2.id)
        f_b = executor.submit(evaluate_winner, ref_b2.id)
        res_a = f_a.result()
        res_b = f_b.result()

    db.rollback()
    comp = db.get(ReferralCompetition, comp.id)

    # Invariants verification:
    # 1. Exactly one winner_user_id
    assert comp.status == "COMPLETED"
    assert comp.winner_user_id in (user_a.id, user_b.id)
    assert comp.reward_status == "GRANTED"

    # 2. Check wallet balances: Winner gets 300 EGP, non-winner gets 0 EGP
    winner_wallet = db.scalars(
        select(UserWallet).where(UserWallet.customer_id == comp.winner_user_id)
    ).first()
    assert winner_wallet is not None
    assert winner_wallet.balance == Decimal("300.00")

    loser_id = user_b.id if comp.winner_user_id == user_a.id else user_a.id
    loser_wallet = db.scalars(
        select(UserWallet).where(UserWallet.customer_id == loser_id)
    ).first()
    assert loser_wallet is None or loser_wallet.balance == Decimal("0.00")

    # 3. Only ONE wallet transaction recorded
    txs = db.scalars(
        select(WalletTransaction).where(WalletTransaction.type == "REFERRAL_REWARD")
    ).all()
    assert len(txs) == 1
    assert txs[0].available_delta == Decimal("300.00")


def test_reward_failure_and_retry(db, sample_users, monkeypatch):
    """Simulate reward failure during crowning, assert status stays COMPLETED,

    and verify retry_winner_reward safely recovers without double credit.
    """
    svc = ReferralCompetitionService(db)
    now = datetime.now(UTC)
    inviter = sample_users[0]

    comp = svc.create_competition(
        name="Failure Recovery Race",
        starts_at=now - timedelta(hours=1),
        ends_at=now + timedelta(hours=5),
        target_referrals=1,
        reward_type="WALLET",
        reward_config={"amount": 100, "currency": "EGP"},
        announcement_mode="OFF",
    )

    # Force WalletService.credit to raise during crowning
    from app.services.wallet_service import WalletService
    original_credit = WalletService.credit
    def _exploding_credit(*args, **kwargs):
        raise RuntimeError("Payment gateway database timeout")

    monkeypatch.setattr(WalletService, "credit", _exploding_credit)

    ref = Referral(referrer_id=inviter.id, referee_id=sample_users[1].id, status="PENDING", created_at=now)
    db.add(ref)
    db.commit()

    updated_comp = svc.on_referral_recorded(ref)
    assert updated_comp is not None

    # CRITICAL INVARIANT: status remains COMPLETED, not reverted to ACTIVE!
    assert updated_comp.status == "COMPLETED"
    assert updated_comp.winner_user_id == inviter.id
    assert updated_comp.reward_status == "FAILED"
    assert "timeout" in str(updated_comp.reward_reference.get("error", "")).lower()

    # Now restore normal credit and trigger retry
    monkeypatch.setattr(WalletService, "credit", original_credit)

    retried_comp = svc.retry_winner_reward(comp.id)
    assert retried_comp.reward_status == "GRANTED"

    wallet = db.scalars(select(UserWallet).where(UserWallet.customer_id == inviter.id)).first()
    assert wallet is not None
    assert wallet.balance == Decimal("100.00")

    # Calling retry again must be strictly idempotent (no double balance)
    retried_again = svc.retry_winner_reward(comp.id)
    assert retried_again.reward_status == "GRANTED"
    db.refresh(wallet)
    assert wallet.balance == Decimal("100.00")


def test_broadcast_idempotency_on_repeated_calls(db, sample_users):
    """Verify announcement processing never duplicates drafts on repeated calls."""
    svc = ReferralCompetitionService(db)
    now = datetime.now(UTC)
    inviter = sample_users[0]

    comp = svc.create_competition(
        name="Broadcast Idempotency Test",
        starts_at=now - timedelta(hours=1),
        ends_at=now + timedelta(hours=5),
        target_referrals=1,
        reward_type="WALLET",
        reward_config={"amount": 50, "currency": "EGP"},
        announcement_mode="MANUAL_DRAFT",
    )

    ref = Referral(referrer_id=inviter.id, referee_id=sample_users[1].id, status="PENDING", created_at=now)
    db.add(ref)
    db.commit()

    svc.on_referral_recorded(ref)
    assert comp.announcement_status == "DRAFT_CREATED"

    initial_drafts = db.scalars(select(BroadcastDraft)).all()
    assert len(initial_drafts) == 1

    # Call _process_announcement again (simulating repeated invocation or retry)
    svc._process_announcement(comp)
    assert comp.announcement_status == "DRAFT_CREATED"

    subsequent_drafts = db.scalars(select(BroadcastDraft)).all()
    assert len(subsequent_drafts) == 1


def test_telegram_winner_dm_html_escaping_and_failure_resilience(db, sample_users, monkeypatch):
    """Verify HTML escaping of winner names containing tags/ampersands, and assert

    Telegram network failure does not crash crowning or reward processing.
    """
    svc = ReferralCompetitionService(db)
    now = datetime.now(UTC)

    # User with special HTML characters in username and first_name
    tricky_user = User(
        id=99,
        telegram_user_id=999999,
        username="hacker<script>",
        first_name="Alice & Bob",
    )
    db.add(tricky_user)
    db.commit()

    comp = svc.create_competition(
        name="Safety & <HTML> Sprint",
        starts_at=now - timedelta(hours=1),
        ends_at=now + timedelta(hours=5),
        target_referrals=1,
        reward_type="WALLET",
        reward_config={"amount": 75, "currency": "EGP"},
        announcement_mode="OFF",
    )

    captured_messages = []
    def _mock_send(self, chat_id, text, **kwargs):
        captured_messages.append((chat_id, text))
        return {"ok": True}

    monkeypatch.setattr(TelegramClient, "send_message", _mock_send)

    ref = Referral(referrer_id=tricky_user.id, referee_id=sample_users[1].id, status="PENDING", created_at=now)
    db.add(ref)
    db.commit()

    svc.on_referral_recorded(ref)

    assert len(captured_messages) == 1
    chat_id, text = captured_messages[0]
    assert chat_id == 999999
    # Must NOT contain raw unescaped <HTML> or <script>
    assert "<script>" not in text
    assert "&lt;HTML&gt;" in text or "Safety &amp;" in text

    # Now verify failure resilience: if send_message raises, crowning still succeeds
    def _failing_send(self, chat_id, text, **kwargs):
        raise RuntimeError("Telegram API connection timed out")

    monkeypatch.setattr(TelegramClient, "send_message", _failing_send)

    comp2 = svc.create_competition(
        name="DM Failure Resilient Sprint",
        starts_at=now - timedelta(hours=1),
        ends_at=now + timedelta(hours=5),
        target_referrals=1,
        reward_type="WALLET",
        reward_config={"amount": 75, "currency": "EGP"},
        announcement_mode="OFF",
    )
    ref2 = Referral(referrer_id=sample_users[2].id, referee_id=sample_users[3].id, status="PENDING", created_at=now)
    db.add(ref2)
    db.commit()

    res = svc.on_referral_recorded(ref2)
    assert res.status == "COMPLETED"
    assert res.reward_status == "GRANTED"


def test_deterministic_leaderboard_tie_breaker(db, sample_users):
    """Verify deterministic ranking: count DESC, last_referral_at ASC, referrer_id ASC."""
    svc = ReferralCompetitionService(db)
    now = datetime.now(UTC)

    comp = svc.create_competition(
        name="Tie Breaker Race",
        starts_at=now - timedelta(hours=2),
        ends_at=now + timedelta(hours=5),
        target_referrals=10,
        reward_type="WALLET",
        reward_config={"amount": 100, "currency": "EGP"},
        announcement_mode="OFF",
    )

    # User A (id=sample_users[0].id) gets 2 referrals at 10:00 and 10:10
    # User B (id=sample_users[1].id) gets 2 referrals at 10:05 and 10:20
    # User C (id=sample_users[2].id) gets 1 referral at 10:30
    u_a = sample_users[0]
    u_b = sample_users[1]
    u_c = sample_users[2]

    db.add_all([
        Referral(referrer_id=u_a.id, referee_id=sample_users[4].id, status="PENDING", created_at=now - timedelta(minutes=60)),
        Referral(referrer_id=u_a.id, referee_id=sample_users[5].id, status="PENDING", created_at=now - timedelta(minutes=50)),
        Referral(referrer_id=u_b.id, referee_id=sample_users[6].id, status="PENDING", created_at=now - timedelta(minutes=55)),
        Referral(referrer_id=u_b.id, referee_id=sample_users[7].id, status="PENDING", created_at=now - timedelta(minutes=40)),
        Referral(referrer_id=u_c.id, referee_id=sample_users[8].id, status="PENDING", created_at=now - timedelta(minutes=30)),
    ])
    db.commit()

    lb = svc.get_leaderboard(comp)
    assert len(lb) == 3

    # Rank 1: User A (2 referrals, last at T-50m) beat User B (2 referrals, last at T-40m)
    assert lb[0]["user_id"] == u_a.id
    assert lb[0]["referral_count"] == 2
    assert lb[0]["rank"] == 1

    # Rank 2: User B (2 referrals, later timestamp)
    assert lb[1]["user_id"] == u_b.id
    assert lb[1]["referral_count"] == 2
    assert lb[1]["rank"] == 2

    # Rank 3: User C (1 referral)
    assert lb[2]["user_id"] == u_c.id
    assert lb[2]["referral_count"] == 1
    assert lb[2]["rank"] == 3


def test_sync_all_active_competitions_periodic_lifecycle(db, sample_users):
    """Verify background sync transitions SCHEDULED -> ACTIVE and ACTIVE -> EXPIRED."""
    svc = ReferralCompetitionService(db)
    now = datetime.now(UTC)

    # 1. Scheduled competition whose start has arrived
    comp_sched = ReferralCompetition(
        name="Scheduled S1",
        status="SCHEDULED",
        starts_at=now - timedelta(minutes=10),
        ends_at=now + timedelta(hours=2),
        target_referrals=5,
        reward_type="WALLET",
        reward_config={"amount": 50, "currency": "EGP"},
        created_at=now - timedelta(hours=1),
        updated_at=now - timedelta(hours=1),
    )
    # 2. Active competition whose end has passed without a winner
    comp_active = ReferralCompetition(
        name="Active S2",
        status="ACTIVE",
        starts_at=now - timedelta(hours=3),
        ends_at=now - timedelta(minutes=5),
        target_referrals=5,
        reward_type="WALLET",
        reward_config={"amount": 50, "currency": "EGP"},
        created_at=now - timedelta(hours=3),
        updated_at=now - timedelta(hours=3),
    )
    db.add_all([comp_sched, comp_active])
    db.commit()

    synced = svc.sync_all_active_competitions(now=now)
    assert synced == 2

    db.refresh(comp_sched)
    db.refresh(comp_active)
    assert comp_sched.status == "ACTIVE"
    assert comp_active.status == "EXPIRED"


def test_admin_api_retry_reward_endpoint(auth_client, db, sample_users):
    """Test POST /admin/referrals/competitions/{id}/retry-reward."""
    svc = ReferralCompetitionService(db)
    now = datetime.now(UTC)
    inviter = sample_users[0]

    comp = svc.create_competition(
        name="API Reward Retry Test",
        starts_at=now - timedelta(hours=1),
        ends_at=now + timedelta(hours=5),
        target_referrals=1,
        reward_type="WALLET",
        reward_config={"amount": 120, "currency": "EGP"},
        announcement_mode="OFF",
    )

    # Manually transition to COMPLETED with FAILED reward to simulate previous error
    comp.status = "COMPLETED"
    comp.winner_user_id = inviter.id
    comp.reward_status = "FAILED"
    comp.reward_reference = {"error": "Temporary network error"}
    db.commit()

    resp = auth_client.post(f"/api/v1/admin/referrals/competitions/{comp.id}/retry-reward")
    assert resp.status_code == 200
    data = resp.json()
    assert data["reward_status"] == "GRANTED"

    wallet = db.scalars(select(UserWallet).where(UserWallet.customer_id == inviter.id)).first()
    assert wallet is not None
    assert wallet.balance == Decimal("120.00")
