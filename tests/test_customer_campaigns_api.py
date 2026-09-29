"""tests/test_customer_campaigns_api.py

Automated integration tests for Customer Campaigns API:
  - GET /api/v1/market/campaigns/active
  - GET /api/v1/market/campaigns/history
  - GET /api/v1/market/campaigns/{campaign_id}

Covers all 18 Phase 13 requirements:
  1. Authenticated customer can retrieve Campaign history.
  2. Unauthenticated request is rejected (401).
  3. User isolation (tickets, result, claim references).
  4. Campaign A ticket history remains visible after Campaign A ends.
  5. Campaign B starts at zero when the user has no B actions.
  6. Campaign A tickets never appear in Campaign B.
  7. WON result is returned correctly.
  8. NOT_WINNER result is returned correctly.
  9. Undrawn Campaign returns NOT_DRAWN_NO_RESULT.
  10. Prize is returned correctly when available.
  11. No prize does not break the response.
  12. Active Campaign is not duplicated in history.
  13. Empty history works.
  14. Pagination works.
  15. Historical Campaign ordering is correct.
  16. Multiple Campaigns for the same user remain isolated.
  17. Opening Campaign Details does not create a CampaignParticipant.
  18. Historical ticket counts come strictly from the correct campaign_id.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_db
from app.main import app, public_rate_limiter, admin_api_rate_limiter, login_rate_limiter
from app.models import (
    Campaign,
    CampaignDraw,
    CampaignDrawSnapshot,
    CampaignParticipant,
    CampaignPrize,
    CampaignRule,
    CampaignWinner,
    User,
)
from app.services.customer_auth import create_customer_session_token, get_token_secret
from app.state_machine import CampaignStatus


@pytest.fixture(autouse=True)
def reset_rate_limiters():
    public_rate_limiter.reset()
    admin_api_rate_limiter.reset()
    login_rate_limiter.reset()
    yield
    public_rate_limiter.reset()
    admin_api_rate_limiter.reset()
    login_rate_limiter.reset()


@pytest.fixture()
def client(db: Session, settings: Settings) -> TestClient:
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: settings
    test_client = TestClient(app, base_url="http://localhost:8000")
    yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def customers(db: Session):
    user_a = User(
        id=801,
        telegram_user_id=111801,
        username="customer_a",
        first_name="Alice",
    )
    user_b = User(
        id=802,
        telegram_user_id=111802,
        username="customer_b",
        first_name="Bob",
    )
    db.add_all([user_a, user_b])
    db.commit()
    return {"a": user_a, "b": user_b}


def _auth_header(user: User, settings: Settings) -> dict[str, str]:
    token = create_customer_session_token(
        telegram_user_id=user.telegram_user_id,
        user_id=user.id,
        secret_key=get_token_secret(settings),
    )
    return {"Authorization": f"Bearer {token}"}


def test_01_authenticated_customer_can_retrieve_campaign_history(client: TestClient, db: Session, customers: dict, settings: Settings):
    """1. Authenticated customer can retrieve Campaign history."""
    now = datetime.now(timezone.utc)
    camp = Campaign(
        title="Historical Campaign 1",
        description="Completed raffle",
        status=CampaignStatus.DRAWN.value,
        starts_at=now - timedelta(days=10),
        ends_at=now - timedelta(days=2),
    )
    db.add(camp)
    db.flush()

    # Add participant record for user_a
    part = CampaignParticipant(campaign_id=camp.id, user_id=customers["a"].id, total_tickets=5)
    db.add(part)
    db.commit()

    resp = client.get("/api/v1/market/campaigns/history", headers=_auth_header(customers["a"], settings))
    assert resp.status_code == 200
    data = resp.json()
    assert "items" in data
    assert data["total"] >= 1
    assert data["items"][0]["title"] == "Historical Campaign 1"
    assert data["items"][0]["user_tickets"] == 5


def test_02_unauthenticated_request_is_rejected(client: TestClient):
    """2. Unauthenticated request is rejected (401)."""
    resp = client.get("/api/v1/market/campaigns/history")
    assert resp.status_code == 401


def test_03_user_isolation(client: TestClient, db: Session, customers: dict, settings: Settings):
    """3. User isolation: User A cannot see User B's tickets, result, or claim reference."""
    now = datetime.now(timezone.utc)
    camp = Campaign(
        title="Drawn Campaign Isolation",
        status=CampaignStatus.DRAWN.value,
        starts_at=now - timedelta(days=5),
        ends_at=now - timedelta(days=1),
    )
    db.add(camp)
    db.flush()

    prize = CampaignPrize(
        campaign_id=camp.id,
        rank=1,
        prize_title="Gold Trophy",
        winner_count=1,
    )
    db.add(prize)
    db.flush()

    snapshot = CampaignDrawSnapshot(
        campaign_id=camp.id,
        total_eligible_participants=2,
        total_active_tickets=15,
        snapshot_hash="dummy_hash",
        snapshot_data=[],
    )
    db.add(snapshot)
    db.flush()

    draw = CampaignDraw(
        campaign_id=camp.id,
        snapshot_id=snapshot.id,
        status="COMPLETED",
        algorithm_version="v2.7",
        commit_hash="dummy_commit",
        revealed_secret="secret_abc",
    )
    db.add(draw)
    db.flush()

    # User A earned 10 tickets and WON
    db.add(CampaignParticipant(campaign_id=camp.id, user_id=customers["a"].id, total_tickets=10))
    winner = CampaignWinner(
        draw_id=draw.id,
        campaign_id=camp.id,
        user_id=customers["a"].id,
        prize_id=prize.id,
        winning_ticket_number=7,
        claim_reference="REF-ALICE-123",
        fulfillment_status="PENDING_CLAIM",
    )
    db.add(winner)

    # User B earned 5 tickets and LOST
    db.add(CampaignParticipant(campaign_id=camp.id, user_id=customers["b"].id, total_tickets=5))
    db.commit()

    # User A perspective
    resp_a = client.get("/api/v1/market/campaigns/history", headers=_auth_header(customers["a"], settings))
    assert resp_a.status_code == 200
    item_a = next(i for i in resp_a.json()["items"] if i["campaign_id"] == camp.id)
    assert item_a["user_tickets"] == 10
    assert item_a["result"] == "WON"
    assert item_a["won_prize"]["claim_reference"] == "REF-ALICE-123"
    assert item_a["won_prize"]["winning_ticket_number"] == 7

    # User B perspective
    resp_b = client.get("/api/v1/market/campaigns/history", headers=_auth_header(customers["b"], settings))
    assert resp_b.status_code == 200
    item_b = next(i for i in resp_b.json()["items"] if i["campaign_id"] == camp.id)
    assert item_b["user_tickets"] == 5
    assert item_b["result"] == "NOT_WINNER"
    assert item_b["won_prize"] is None
    # User B must NOT have Alice's claim reference anywhere
    assert "REF-ALICE-123" not in str(resp_b.json())


def test_04_campaign_a_ticket_history_remains_visible(client: TestClient, db: Session, customers: dict, settings: Settings):
    """4. Campaign A ticket history remains visible after Campaign A ends."""
    now = datetime.now(timezone.utc)
    camp_a = Campaign(
        title="Campaign Alpha Ended",
        status=CampaignStatus.ENDED.value,
        starts_at=now - timedelta(days=10),
        ends_at=now - timedelta(days=2),
    )
    db.add(camp_a)
    db.flush()
    db.add(CampaignParticipant(campaign_id=camp_a.id, user_id=customers["a"].id, total_tickets=14))
    db.commit()

    resp = client.get("/api/v1/market/campaigns/history", headers=_auth_header(customers["a"], settings))
    assert resp.status_code == 200
    item = next(i for i in resp.json()["items"] if i["campaign_id"] == camp_a.id)
    assert item["user_tickets"] == 14


def test_05_campaign_b_starts_at_zero_when_user_has_no_actions(client: TestClient, db: Session, customers: dict, settings: Settings):
    """5. Campaign B starts at zero when the user has no B actions."""
    now = datetime.now(timezone.utc)
    camp_b = Campaign(
        title="Campaign Beta Active",
        status=CampaignStatus.ACTIVE.value,
        starts_at=now - timedelta(hours=1),
        ends_at=now + timedelta(days=5),
    )
    db.add(camp_b)
    db.commit()

    resp = client.get("/api/v1/market/campaigns/active", headers=_auth_header(customers["a"], settings))
    assert resp.status_code == 200
    data = resp.json()
    assert data["campaign"] is not None
    assert data["campaign"]["id"] == camp_b.id
    assert data["campaign"]["user_tickets"] == 0


def test_06_campaign_a_tickets_never_appear_in_campaign_b(client: TestClient, db: Session, customers: dict, settings: Settings):
    """6. Campaign A tickets never appear in Campaign B."""
    now = datetime.now(timezone.utc)
    # Campaign A completed with 20 tickets
    camp_a = Campaign(
        title="Campaign A Completed",
        status=CampaignStatus.DRAWN.value,
        starts_at=now - timedelta(days=10),
        ends_at=now - timedelta(days=3),
    )
    db.add(camp_a)
    db.flush()
    db.add(CampaignParticipant(campaign_id=camp_a.id, user_id=customers["a"].id, total_tickets=20))

    # Campaign B active with 0 actions from user
    camp_b = Campaign(
        title="Campaign B Live",
        status=CampaignStatus.ACTIVE.value,
        starts_at=now - timedelta(hours=2),
        ends_at=now + timedelta(days=4),
    )
    db.add(camp_b)
    db.commit()

    # Active view shows 0 for Campaign B
    resp_act = client.get("/api/v1/market/campaigns/active", headers=_auth_header(customers["a"], settings))
    assert resp_act.json()["campaign"]["user_tickets"] == 0

    # History view shows 20 for Campaign A
    resp_hist = client.get("/api/v1/market/campaigns/history", headers=_auth_header(customers["a"], settings))
    item_a = next(i for i in resp_hist.json()["items"] if i["campaign_id"] == camp_a.id)
    assert item_a["user_tickets"] == 20


def test_07_won_result_returned_correctly(client: TestClient, db: Session, customers: dict, settings: Settings):
    """7. WON result is returned correctly for winner, returning real persisted claim_reference."""
    now = datetime.now(timezone.utc)
    camp = Campaign(
        title="Won Result Campaign",
        status=CampaignStatus.DRAWN.value,
        starts_at=now - timedelta(days=4),
        ends_at=now - timedelta(days=1),
    )
    db.add(camp)
    db.flush()
    prize = CampaignPrize(campaign_id=camp.id, rank=1, prize_title="Golden Trophy", winner_count=1)
    db.add(prize)
    db.flush()
    draw = CampaignDraw(campaign_id=camp.id, snapshot_id=1, status="COMPLETED", commit_hash="h", algorithm_version="v2.7")
    db.add(draw)
    db.flush()
    real_claim_ref = "NW-7K4P9X"
    db.add(CampaignWinner(draw_id=draw.id, campaign_id=camp.id, user_id=customers["a"].id, prize_id=prize.id, winning_ticket_number=1, claim_reference=real_claim_ref))
    db.commit()

    resp = client.get("/api/v1/market/campaigns/history", headers=_auth_header(customers["a"], settings))
    item = next(i for i in resp.json()["items"] if i["campaign_id"] == camp.id)
    assert item["result"] == "WON"
    assert item["won_prize"] is not None
    assert item["won_prize"]["claim_reference"] == real_claim_ref
    # Explicitly confirm no synthetic WON-{campaign_id}-{winner_id} is generated
    assert not item["won_prize"]["claim_reference"].startswith(f"WON-{camp.id}-")


def test_08_not_winner_result_returned_correctly(client: TestClient, db: Session, customers: dict, settings: Settings):
    """8. NOT_WINNER result is returned correctly for non-winner in drawn campaign."""
    now = datetime.now(timezone.utc)
    camp = Campaign(
        title="Not Winner Campaign",
        status=CampaignStatus.DRAWN.value,
        starts_at=now - timedelta(days=4),
        ends_at=now - timedelta(days=1),
    )
    db.add(camp)
    db.flush()
    draw = CampaignDraw(campaign_id=camp.id, snapshot_id=1, status="COMPLETED", commit_hash="h", algorithm_version="v2.7")
    db.add(draw)
    db.add(CampaignParticipant(campaign_id=camp.id, user_id=customers["a"].id, total_tickets=3))
    db.commit()

    resp = client.get("/api/v1/market/campaigns/history", headers=_auth_header(customers["a"], settings))
    item = next(i for i in resp.json()["items"] if i["campaign_id"] == camp.id)
    assert item["result"] == "NOT_WINNER"


def test_09_undrawn_campaign_returns_not_drawn_no_result(client: TestClient, db: Session, customers: dict, settings: Settings):
    """9. Undrawn ENDED Campaign returns NOT_DRAWN_NO_RESULT; DRAWING and CANCELLED are excluded."""
    now = datetime.now(timezone.utc)
    camp_ended = Campaign(
        title="Ended Undrawn Campaign",
        status=CampaignStatus.ENDED.value,
        starts_at=now - timedelta(days=4),
        ends_at=now - timedelta(days=1),
    )
    camp_drawing = Campaign(
        title="Drawing Stage Campaign",
        status=CampaignStatus.DRAWING.value,
        starts_at=now - timedelta(days=4),
        ends_at=now - timedelta(days=1),
    )
    camp_cancelled = Campaign(
        title="Cancelled Campaign",
        status=CampaignStatus.CANCELLED.value,
        starts_at=now - timedelta(days=4),
        ends_at=now - timedelta(days=1),
    )
    db.add_all([camp_ended, camp_drawing, camp_cancelled])
    db.commit()

    resp = client.get("/api/v1/market/campaigns/history", headers=_auth_header(customers["a"], settings))
    items = {i["title"]: i["result"] for i in resp.json()["items"]}
    assert "Ended Undrawn Campaign" in items
    assert items["Ended Undrawn Campaign"] == "NOT_DRAWN_NO_RESULT"
    # DRAWING and CANCELLED must NOT appear in customer history
    assert "Drawing Stage Campaign" not in items
    assert "Cancelled Campaign" not in items


def test_10_prize_is_returned_correctly_when_available(client: TestClient, db: Session, customers: dict, settings: Settings):
    """10. Prize is returned correctly when available."""
    now = datetime.now(timezone.utc)
    camp = Campaign(
        title="Prize Campaign",
        status=CampaignStatus.ENDED.value,
        starts_at=now - timedelta(days=4),
        ends_at=now - timedelta(days=1),
    )
    db.add(camp)
    db.flush()
    prize = CampaignPrize(
        campaign_id=camp.id,
        rank=1,
        prize_title="PlayStation 5",
        prize_description="Brand new console",
        prize_image_url="https://example.com/ps5.png",
        winner_count=1,
    )
    db.add(prize)
    db.commit()

    resp = client.get("/api/v1/market/campaigns/history", headers=_auth_header(customers["a"], settings))
    item = next(i for i in resp.json()["items"] if i["campaign_id"] == camp.id)
    assert len(item["prizes"]) == 1
    p = item["prizes"][0]
    assert p["prize_title"] == "PlayStation 5"
    assert p["prize_image_url"] == "https://example.com/ps5.png"


def test_11_no_prize_does_not_break_response(client: TestClient, db: Session, customers: dict, settings: Settings):
    """11. No prize does not break the response."""
    now = datetime.now(timezone.utc)
    camp = Campaign(
        title="Zero Prize Campaign",
        status=CampaignStatus.ENDED.value,
        starts_at=now - timedelta(days=4),
        ends_at=now - timedelta(days=1),
    )
    db.add(camp)
    db.commit()

    resp = client.get("/api/v1/market/campaigns/history", headers=_auth_header(customers["a"], settings))
    item = next(i for i in resp.json()["items"] if i["campaign_id"] == camp.id)
    assert item["prizes"] == []


def test_12_active_campaign_is_not_duplicated_in_history(client: TestClient, db: Session, customers: dict, settings: Settings):
    """12. Active Campaign is not duplicated in history."""
    now = datetime.now(timezone.utc)
    active_camp = Campaign(
        title="Active Only Campaign",
        status=CampaignStatus.ACTIVE.value,
        starts_at=now - timedelta(hours=1),
        ends_at=now + timedelta(days=3),
    )
    db.add(active_camp)
    db.commit()

    resp = client.get("/api/v1/market/campaigns/history", headers=_auth_header(customers["a"], settings))
    history_ids = [i["campaign_id"] for i in resp.json()["items"]]
    assert active_camp.id not in history_ids


def test_13_empty_history_works(client: TestClient, db: Session, customers: dict, settings: Settings):
    """13. Empty history works."""
    # Delete any existing campaigns
    for c in list(db.scalars(select(Campaign))):
        db.delete(c)
    db.commit()

    resp = client.get("/api/v1/market/campaigns/history", headers=_auth_header(customers["a"], settings))
    assert resp.status_code == 200
    assert resp.json() == {
        "items": [],
        "total": 0,
        "page": 1,
        "page_size": 10,
        "has_more": False,
    }


def test_14_pagination_works(client: TestClient, db: Session, customers: dict, settings: Settings):
    """14. Pagination works (page, page_size, total, has_more)."""
    # Clean previous campaigns
    for c in list(db.scalars(select(Campaign))):
        db.delete(c)
    db.commit()

    now = datetime.now(timezone.utc)
    for i in range(5):
        db.add(
            Campaign(
                title=f"Paginated Campaign {i}",
                status=CampaignStatus.ENDED.value,
                starts_at=now - timedelta(days=10 + i),
                ends_at=now - timedelta(days=1 + i),
            )
        )
    db.commit()

    resp_p1 = client.get("/api/v1/market/campaigns/history?page=1&page_size=2", headers=_auth_header(customers["a"], settings))
    data_p1 = resp_p1.json()
    assert len(data_p1["items"]) == 2
    assert data_p1["total"] == 5
    assert data_p1["has_more"] is True

    resp_p3 = client.get("/api/v1/market/campaigns/history?page=3&page_size=2", headers=_auth_header(customers["a"], settings))
    data_p3 = resp_p3.json()
    assert len(data_p3["items"]) == 1
    assert data_p3["has_more"] is False


def test_15_historical_campaign_ordering_is_correct(client: TestClient, db: Session, customers: dict, settings: Settings):
    """15. Historical Campaign ordering is correct (ends_at DESC, id DESC)."""
    for c in list(db.scalars(select(Campaign))):
        db.delete(c)
    db.commit()

    now = datetime.now(timezone.utc)
    c1 = Campaign(title="Older", status=CampaignStatus.ENDED.value, starts_at=now - timedelta(days=10), ends_at=now - timedelta(days=5))
    c2 = Campaign(title="Newer", status=CampaignStatus.ENDED.value, starts_at=now - timedelta(days=5), ends_at=now - timedelta(days=1))
    db.add_all([c1, c2])
    db.commit()

    resp = client.get("/api/v1/market/campaigns/history", headers=_auth_header(customers["a"], settings))
    items = resp.json()["items"]
    assert items[0]["title"] == "Newer"
    assert items[1]["title"] == "Older"


def test_16_multiple_campaigns_for_same_user_remain_isolated(client: TestClient, db: Session, customers: dict, settings: Settings):
    """16. Multiple Campaigns for the same user remain isolated."""
    for c in list(db.scalars(select(Campaign))):
        db.delete(c)
    db.commit()

    now = datetime.now(timezone.utc)
    c1 = Campaign(title="Camp 1", status=CampaignStatus.ENDED.value, starts_at=now - timedelta(days=10), ends_at=now - timedelta(days=6))
    c2 = Campaign(title="Camp 2", status=CampaignStatus.ENDED.value, starts_at=now - timedelta(days=5), ends_at=now - timedelta(days=2))
    c3 = Campaign(title="Camp 3", status=CampaignStatus.ENDED.value, starts_at=now - timedelta(days=2), ends_at=now - timedelta(hours=1))
    db.add_all([c1, c2, c3])
    db.flush()

    db.add(CampaignParticipant(campaign_id=c1.id, user_id=customers["a"].id, total_tickets=8))
    db.add(CampaignParticipant(campaign_id=c2.id, user_id=customers["a"].id, total_tickets=3))
    # User has 0 tickets in c3
    db.commit()

    resp = client.get("/api/v1/market/campaigns/history", headers=_auth_header(customers["a"], settings))
    ticket_map = {i["title"]: i["user_tickets"] for i in resp.json()["items"]}
    assert ticket_map["Camp 1"] == 8
    assert ticket_map["Camp 2"] == 3
    assert ticket_map["Camp 3"] == 0


def test_17_opening_campaign_details_does_not_create_participant(client: TestClient, db: Session, customers: dict, settings: Settings):
    """17. Opening Campaign Details does not create a CampaignParticipant."""
    now = datetime.now(timezone.utc)
    camp = Campaign(
        title="Detail View Campaign",
        status=CampaignStatus.ACTIVE.value,
        starts_at=now - timedelta(hours=1),
        ends_at=now + timedelta(days=2),
    )
    db.add(camp)
    db.commit()

    # Pre-check: 0 participants for this campaign
    initial_count = db.scalar(select(func.count(CampaignParticipant.id)).where(CampaignParticipant.campaign_id == camp.id))
    assert initial_count == 0

    # User opens detail endpoint
    resp = client.get(f"/api/v1/market/campaigns/{camp.id}", headers=_auth_header(customers["a"], settings))
    assert resp.status_code == 200
    assert resp.json()["user_tickets"] == 0

    # Post-check: Still 0 participants!
    after_count = db.scalar(select(func.count(CampaignParticipant.id)).where(CampaignParticipant.campaign_id == camp.id))
    assert after_count == 0


def test_18_historical_ticket_counts_come_strictly_from_correct_campaign_id(client: TestClient, db: Session, customers: dict, settings: Settings):
    """18. Historical ticket counts come strictly from the correct campaign_id."""
    for c in list(db.scalars(select(Campaign))):
        db.delete(c)
    db.commit()

    now = datetime.now(timezone.utc)
    c100 = Campaign(title="Campaign 100", status=CampaignStatus.ENDED.value, starts_at=now - timedelta(days=20), ends_at=now - timedelta(days=10))
    c200 = Campaign(title="Campaign 200", status=CampaignStatus.ENDED.value, starts_at=now - timedelta(days=9), ends_at=now - timedelta(days=1))
    db.add_all([c100, c200])
    db.flush()

    db.add(CampaignParticipant(campaign_id=c100.id, user_id=customers["a"].id, total_tickets=42))
    db.add(CampaignParticipant(campaign_id=c200.id, user_id=customers["a"].id, total_tickets=7))
    db.commit()

    detail_100 = client.get(f"/api/v1/market/campaigns/{c100.id}", headers=_auth_header(customers["a"], settings)).json()
    detail_200 = client.get(f"/api/v1/market/campaigns/{c200.id}", headers=_auth_header(customers["a"], settings)).json()

    assert detail_100["user_tickets"] == 42
    assert detail_200["user_tickets"] == 7


def test_19_canonical_history_status_filter_and_exclusions(client: TestClient, db: Session, customers: dict, settings: Settings):
    """19. Canonical history filter strictly includes DRAWN & ENDED, and strictly excludes DRAWING & CANCELLED (from all origins)."""
    # Clear out prior campaigns to have an isolated baseline
    for c in list(db.scalars(select(Campaign))):
        db.delete(c)
    db.commit()

    now = datetime.now(timezone.utc)

    # 1. DRAWN campaign -> MUST APPEAR
    camp_drawn = Campaign(
        title="Valid Drawn Campaign",
        status=CampaignStatus.DRAWN.value,
        starts_at=now - timedelta(days=10),
        ends_at=now - timedelta(days=5),
    )
    # 2. ENDED campaign -> MUST APPEAR
    camp_ended = Campaign(
        title="Valid Ended Campaign",
        status=CampaignStatus.ENDED.value,
        starts_at=now - timedelta(days=4),
        ends_at=now - timedelta(days=1),
    )
    # 3. DRAWING campaign -> MUST NOT APPEAR
    camp_drawing = Campaign(
        title="Transient Drawing Campaign",
        status=CampaignStatus.DRAWING.value,
        starts_at=now - timedelta(days=3),
        ends_at=now - timedelta(days=1),
    )
    # 4. CANCELLED from DRAFT -> MUST NOT APPEAR
    camp_canc_draft = Campaign(
        title="Cancelled Draft Campaign",
        status=CampaignStatus.CANCELLED.value,
        starts_at=now + timedelta(days=1),
        ends_at=now + timedelta(days=10),
    )
    # 5. CANCELLED from SCHEDULED -> MUST NOT APPEAR
    camp_canc_sched = Campaign(
        title="Cancelled Scheduled Campaign",
        status=CampaignStatus.CANCELLED.value,
        starts_at=now + timedelta(days=2),
        ends_at=now + timedelta(days=12),
    )
    # 6. CANCELLED from ACTIVE -> MUST NOT APPEAR
    camp_canc_active = Campaign(
        title="Cancelled Active Campaign",
        status=CampaignStatus.CANCELLED.value,
        starts_at=now - timedelta(days=2),
        ends_at=now + timedelta(days=5),
    )
    # 7. CANCELLED from ENDED -> MUST NOT APPEAR
    camp_canc_ended = Campaign(
        title="Cancelled Ended Campaign",
        status=CampaignStatus.CANCELLED.value,
        starts_at=now - timedelta(days=8),
        ends_at=now - timedelta(days=2),
    )

    db.add_all([
        camp_drawn,
        camp_ended,
        camp_drawing,
        camp_canc_draft,
        camp_canc_sched,
        camp_canc_active,
        camp_canc_ended,
    ])
    db.commit()

    resp = client.get("/api/v1/market/campaigns/history", headers=_auth_header(customers["a"], settings))
    assert resp.status_code == 200
    data = resp.json()
    history_titles = {i["title"] for i in data["items"]}

    # INCLUSIONS: DRAWN and ENDED must appear
    assert "Valid Drawn Campaign" in history_titles
    assert "Valid Ended Campaign" in history_titles

    # EXCLUSIONS: DRAWING and any CANCELLED must NOT appear
    assert "Transient Drawing Campaign" not in history_titles
    assert "Cancelled Draft Campaign" not in history_titles
    assert "Cancelled Scheduled Campaign" not in history_titles
    assert "Cancelled Active Campaign" not in history_titles
    assert "Cancelled Ended Campaign" not in history_titles

    # Exactly 2 campaigns total
    assert data["total"] == 2
    assert len(data["items"]) == 2


def test_20_drawn_vs_ended_result_semantics_and_real_claim_reference(client: TestClient, db: Session, customers: dict, settings: Settings):
    """20. Detailed verification of WON, NOT_WINNER, NOT_DRAWN_NO_RESULT, and authentic claim_reference."""
    # Clear out prior campaigns
    for c in list(db.scalars(select(Campaign))):
        db.delete(c)
    db.commit()

    now = datetime.now(timezone.utc)

    # A. DRAWN Campaign where Customer A won
    c_won = Campaign(
        title="Drawn Won Campaign",
        status=CampaignStatus.DRAWN.value,
        starts_at=now - timedelta(days=12),
        ends_at=now - timedelta(days=6),
    )
    # B. DRAWN Campaign where Customer A did not win
    c_lost = Campaign(
        title="Drawn Lost Campaign",
        status=CampaignStatus.DRAWN.value,
        starts_at=now - timedelta(days=8),
        ends_at=now - timedelta(days=3),
    )
    # C. ENDED Campaign without a draw
    c_undrawn = Campaign(
        title="Ended Undrawn Campaign",
        status=CampaignStatus.ENDED.value,
        starts_at=now - timedelta(days=5),
        ends_at=now - timedelta(days=1),
    )
    db.add_all([c_won, c_lost, c_undrawn])
    db.flush()

    # Prizes
    prize_won = CampaignPrize(campaign_id=c_won.id, rank=1, prize_title="MacBook Pro", winner_count=1)
    prize_lost = CampaignPrize(campaign_id=c_lost.id, rank=1, prize_title="iPad Air", winner_count=1)
    db.add_all([prize_won, prize_lost])
    db.flush()

    # Completed Draws
    draw_won = CampaignDraw(campaign_id=c_won.id, snapshot_id=1, status="COMPLETED", commit_hash="hash1", algorithm_version="v2.7")
    draw_lost = CampaignDraw(campaign_id=c_lost.id, snapshot_id=2, status="COMPLETED", commit_hash="hash2", algorithm_version="v2.7")
    db.add_all([draw_won, draw_lost])
    db.flush()

    # Winner for c_won is Customer A with an authentic claim reference (e.g. NW-4A8B9C)
    authentic_ref = "NW-4A8B9C"
    win_record = CampaignWinner(
        draw_id=draw_won.id,
        campaign_id=c_won.id,
        user_id=customers["a"].id,
        prize_id=prize_won.id,
        winning_ticket_number=42,
        claim_reference=authentic_ref,
    )
    # Winner for c_lost is Customer B (so Customer A lost)
    win_lost_record = CampaignWinner(
        draw_id=draw_lost.id,
        campaign_id=c_lost.id,
        user_id=customers["b"].id,
        prize_id=prize_lost.id,
        winning_ticket_number=99,
        claim_reference="NW-9Z1Y2X",
    )
    db.add_all([win_record, win_lost_record])

    # Add participant records
    db.add(CampaignParticipant(campaign_id=c_won.id, user_id=customers["a"].id, total_tickets=5))
    db.add(CampaignParticipant(campaign_id=c_lost.id, user_id=customers["a"].id, total_tickets=2))
    db.add(CampaignParticipant(campaign_id=c_undrawn.id, user_id=customers["a"].id, total_tickets=10))
    db.commit()

    resp = client.get("/api/v1/market/campaigns/history", headers=_auth_header(customers["a"], settings))
    assert resp.status_code == 200
    items = {i["title"]: i for i in resp.json()["items"]}

    # 1. c_won: result must be WON, won_prize populated with real claim_reference
    assert items["Drawn Won Campaign"]["result"] == "WON"
    assert items["Drawn Won Campaign"]["user_tickets"] == 5
    assert items["Drawn Won Campaign"]["won_prize"] is not None
    assert items["Drawn Won Campaign"]["won_prize"]["claim_reference"] == authentic_ref
    assert items["Drawn Won Campaign"]["won_prize"]["prize_title"] == "MacBook Pro"
    # Verify no synthetic WON-{campaign_id}-{winner_id} format was generated
    assert not items["Drawn Won Campaign"]["won_prize"]["claim_reference"].startswith(f"WON-{c_won.id}-")

    # 2. c_lost: result must be NOT_WINNER, won_prize is None
    assert items["Drawn Lost Campaign"]["result"] == "NOT_WINNER"
    assert items["Drawn Lost Campaign"]["user_tickets"] == 2
    assert items["Drawn Lost Campaign"]["won_prize"] is None

    # 3. c_undrawn: result must be NOT_DRAWN_NO_RESULT, won_prize is None
    assert items["Ended Undrawn Campaign"]["result"] == "NOT_DRAWN_NO_RESULT"
    assert items["Ended Undrawn Campaign"]["user_tickets"] == 10
    assert items["Ended Undrawn Campaign"]["won_prize"] is None


def test_24_campaign_detail_contract_id_and_campaign_id_parity(client: TestClient, db: Session, customers: dict, settings: Settings):
    """Gap 4 Regression: GET /api/v1/market/campaigns/{id} must return both 'id' and 'campaign_id' with id == campaign_id."""
    now = datetime.now(timezone.utc)
    camp = Campaign(
        title="Detail Contract Test Campaign",
        status=CampaignStatus.ACTIVE.value,
        starts_at=now - timedelta(days=2),
        ends_at=now + timedelta(days=5),
        description="Testing contract consistency",
    )
    db.add(camp)
    db.commit()
    db.refresh(camp)

    resp = client.get(f"/api/v1/market/campaigns/{camp.id}", headers=_auth_header(customers["a"], settings))
    assert resp.status_code == 200
    data = resp.json()

    # Both id and campaign_id must be present, equal, and match the camp.id
    assert "id" in data, "Contract gap: 'id' missing from campaign detail response"
    assert "campaign_id" in data, "'campaign_id' missing from campaign detail response"
    assert data["id"] == camp.id
    assert data["campaign_id"] == camp.id
    assert data["id"] == data["campaign_id"]


def test_25_active_campaign_customer_context_authenticated_vs_unauthenticated(client: TestClient, db: Session, customers: dict, settings: Settings):
    """Gap 2 Regression: GET /api/v1/market/campaigns/active must reflect user context when authenticated."""
    for c in list(db.scalars(select(Campaign))):
        db.delete(c)
    db.commit()

    now = datetime.now(timezone.utc)
    camp = Campaign(
        title="Active User Context Campaign",
        status=CampaignStatus.ACTIVE.value,
        starts_at=now - timedelta(days=1),
        ends_at=now + timedelta(days=5),
    )
    db.add(camp)
    db.commit()
    db.refresh(camp)

    # Award tickets to customer A
    db.add(CampaignParticipant(campaign_id=camp.id, user_id=customers["a"].id, total_tickets=15))
    db.commit()

    # 1. Unauthenticated request (no Bearer token) -> customer is None
    unauth_resp = client.get("/api/v1/market/campaigns/active")
    assert unauth_resp.status_code == 200
    unauth_data = unauth_resp.json()
    assert unauth_data["campaign"] is not None
    assert unauth_data["campaign"]["user_tickets"] == 0
    assert unauth_data["won_prizes"] == []

    # 2. Authenticated request (with Bearer token) -> customer context present
    auth_resp = client.get("/api/v1/market/campaigns/active", headers=_auth_header(customers["a"], settings))
    assert auth_resp.status_code == 200
    auth_data = auth_resp.json()
    assert auth_data["campaign"] is not None
    assert auth_data["campaign"]["user_tickets"] == 15
    assert auth_data["campaign"]["id"] == camp.id


def test_26_campaign_ends_at_timezone_and_expiration_behavior(client: TestClient, db: Session, customers: dict, settings: Settings):
    """Verify timezone behavior for aware/naive ends_at, active campaigns, and expired campaigns."""
    now_utc = datetime.now(timezone.utc)

    # 1. Active campaign with timezone-aware ends_at
    camp_aware = Campaign(
        title="Aware Ends At Active",
        status=CampaignStatus.ACTIVE.value,
        starts_at=now_utc - timedelta(days=1),
        ends_at=now_utc + timedelta(hours=2),
    )
    db.add(camp_aware)

    # 2. Active campaign with timezone-naive ends_at (simulating naive DB driver representation)
    now_naive = now_utc.replace(tzinfo=None)
    camp_naive = Campaign(
        title="Naive Ends At Active",
        status=CampaignStatus.ACTIVE.value,
        starts_at=now_naive - timedelta(days=1),
        ends_at=now_naive + timedelta(hours=2),
    )
    db.add(camp_naive)

    # 3. Expired campaign (ends_at in past)
    camp_expired = Campaign(
        title="Expired Campaign",
        status=CampaignStatus.ENDED.value,
        starts_at=now_utc - timedelta(days=10),
        ends_at=now_utc - timedelta(days=1),
    )
    db.add(camp_expired)

    db.commit()
    db.refresh(camp_aware)
    db.refresh(camp_naive)
    db.refresh(camp_expired)

    headers = _auth_header(customers["a"], settings)

    # Test aware active campaign
    resp_aware = client.get(f"/api/v1/market/campaigns/{camp_aware.id}", headers=headers)
    assert resp_aware.status_code == 200
    assert resp_aware.json()["remaining_seconds"] > 0

    # Test naive active campaign (must not crash with TypeError)
    resp_naive = client.get(f"/api/v1/market/campaigns/{camp_naive.id}", headers=headers)
    assert resp_naive.status_code == 200
    assert resp_naive.json()["remaining_seconds"] > 0

    # Test expired campaign (must return 0 remaining_seconds)
    resp_expired = client.get(f"/api/v1/market/campaigns/{camp_expired.id}", headers=headers)
    assert resp_expired.status_code == 200
    assert resp_expired.json()["remaining_seconds"] == 0
