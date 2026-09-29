"""tests/test_admin_campaigns_api.py

Integration test suite for Admin Campaigns REST API (Phase 0).
Validates administrative campaign lifecycle, update invariants,
rejection of production seeds, and Monte Carlo simulation contract.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.db import get_db
from app.main import admin_api_rate_limiter, app, login_rate_limiter, public_rate_limiter
from app.models import (
    AdminAuditLog,
    AdminUser,
    Campaign,
    CampaignDraw,
    CampaignDrawSnapshot,
    CampaignEntry,
    CampaignParticipant,
    CampaignPrize,
    CampaignRule,
    CampaignWinner,
    Product,
    Provider,
    User,
    utc_now,
)
from app.services.admin_auth import hash_password
from app.state_machine import CampaignEntryStatus, CampaignStatus, WinnerClaimStatus


# ---------------------------------------------------------------------------
# Fixtures & Helpers
# ---------------------------------------------------------------------------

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
def client(db) -> TestClient:
    def _override():
        yield db

    app.dependency_overrides[get_db] = _override
    test_client = TestClient(app, base_url="http://localhost:8000")
    yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def test_admin(db) -> AdminUser:
    admin = AdminUser(
        username="admin_campaign_tester",
        email="campaign_tester@example.com",
        password_hash=hash_password("Pass1234!"),
        role="superadmin",
        is_active=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


@pytest.fixture()
def auth_client(client, test_admin) -> TestClient:
    """Authenticated TestClient with CSRF cookies and tokens."""
    csrf_resp = client.get("/api/v1/admin/auth/csrf")
    assert csrf_resp.status_code == 200
    csrf_token = csrf_resp.json()["csrf_token"]

    login_resp = client.post(
        "/api/v1/admin/auth/login",
        json={"username": "admin_campaign_tester", "password": "Pass1234!"},
    )
    assert login_resp.status_code == 200
    csrf_cookie = client.cookies.get("subzone_csrf_token")
    client._csrf = csrf_cookie or csrf_token
    return client


def _headers(client: TestClient) -> dict[str, str]:
    return {"X-CSRF-Token": getattr(client, "_csrf", "missing-csrf")}


@pytest.fixture()
def sample_user(db) -> User:
    u = User(
        telegram_user_id=888123456,
        username="lucky_player",
        first_name="Lucky",
        registered_at=utc_now(),
        last_activity_at=utc_now(),
    )
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


# ---------------------------------------------------------------------------
# Test Cases
# ---------------------------------------------------------------------------

def test_01_admin_campaign_unauthorized(client):
    """Unauthenticated requests must be rejected with 401."""
    resp = client.get("/api/v1/admin/campaigns")
    assert resp.status_code == 401

    resp = client.post("/api/v1/admin/campaigns", json={})
    assert resp.status_code == 401


def test_02_admin_create_campaign_success(auth_client, db):
    """POST /api/v1/admin/campaigns successfully creates campaign in DRAFT without kwargs error."""
    now = utc_now()
    payload = {
        "title": "Summer Festival 2026",
        "description": "Grand Summer Giveaway",
        "banner_image_url": "https://example.com/banner.png",
        "starts_at": (now + timedelta(days=1)).isoformat(),
        "ends_at": (now + timedelta(days=10)).isoformat(),
        "allow_multiple_wins_per_user": False,
        "auto_draw_on_end": True,
        "rules": [
            {"rule_type": "ANY_PURCHASE", "tickets_awarded": 1, "min_order_amount": None},
            {"rule_type": "MIN_SPEND", "tickets_awarded": 5, "min_order_amount": 500.00},
        ],
        "prizes": [
            {
                "rank": 1,
                "prize_type": "CUSTOM",
                "prize_title": "Gaming Laptop",
                "prize_description": "RTX 5080 Laptop",
                "winner_count": 1,
            }
        ],
    }

    resp = auth_client.post("/api/v1/admin/campaigns", json=payload, headers=_headers(auth_client))
    assert resp.status_code == 201
    data = resp.json()
    assert data["ok"] is True
    assert data["status"] == "DRAFT"
    campaign_id = data["campaign_id"]

    # Verify campaign in database
    camp = db.get(Campaign, campaign_id)
    assert camp is not None
    assert camp.title == "Summer Festival 2026"
    assert len(camp.rules) == 2
    assert len(camp.prizes) == 1

    # Verify audit log
    audit = db.scalar(
        select(AdminAuditLog).where(
            AdminAuditLog.action == "CREATE_CAMPAIGN",
            AdminAuditLog.resource_id == str(campaign_id),
        )
    )
    assert audit is not None


def test_03_admin_update_campaign_in_draft(auth_client, db):
    """PUT /api/v1/admin/campaigns/{id} updates draft campaign successfully."""
    now = utc_now()
    payload = {
        "title": "Initial Title",
        "starts_at": (now + timedelta(days=2)).isoformat(),
        "ends_at": (now + timedelta(days=12)).isoformat(),
        "rules": [{"rule_type": "ANY_PURCHASE", "tickets_awarded": 1}],
        "prizes": [{"rank": 1, "prize_type": "CUSTOM", "prize_title": "Phone", "winner_count": 1}],
    }
    create_resp = auth_client.post("/api/v1/admin/campaigns", json=payload, headers=_headers(auth_client))
    assert create_resp.status_code == 201
    cid = create_resp.json()["campaign_id"]

    # Update title and prizes
    update_payload = {
        "title": "Updated Gala Title",
        "description": "Updated Description",
        "prizes": [
            {"rank": 1, "prize_type": "CUSTOM", "prize_title": "Flagship Smartphone", "winner_count": 2}
        ],
    }
    update_resp = auth_client.put(f"/api/v1/admin/campaigns/{cid}", json=update_payload, headers=_headers(auth_client))
    assert update_resp.status_code == 200
    assert update_resp.json()["ok"] is True

    db.expire_all()
    camp = db.get(Campaign, cid)
    assert camp.title == "Updated Gala Title"
    assert camp.description == "Updated Description"
    assert len(camp.prizes) == 1
    assert camp.prizes[0].winner_count == 2


def test_04_admin_update_campaign_in_scheduled(auth_client, db):
    """PUT /api/v1/admin/campaigns/{id} allows updating SCHEDULED campaigns."""
    now = utc_now()
    payload = {
        "title": "Scheduled Campaign",
        "starts_at": (now + timedelta(days=5)).isoformat(),
        "ends_at": (now + timedelta(days=15)).isoformat(),
        "rules": [{"rule_type": "ANY_PURCHASE", "tickets_awarded": 1}],
        "prizes": [{"rank": 1, "prize_type": "CUSTOM", "prize_title": "Tablet", "winner_count": 1}],
    }
    create_resp = auth_client.post("/api/v1/admin/campaigns", json=payload, headers=_headers(auth_client))
    cid = create_resp.json()["campaign_id"]

    # Activate -> transitions to SCHEDULED because starts_at is in future
    act_resp = auth_client.post(f"/api/v1/admin/campaigns/{cid}/activate", headers=_headers(auth_client))
    assert act_resp.status_code == 200
    assert act_resp.json()["status"] == "SCHEDULED"

    # Update title in SCHEDULED state
    update_resp = auth_client.put(
        f"/api/v1/admin/campaigns/{cid}",
        json={"title": "Scheduled Campaign New Title"},
        headers=_headers(auth_client),
    )
    assert update_resp.status_code == 200
    camp = db.get(Campaign, cid)
    assert camp.title == "Scheduled Campaign New Title"


def test_05_admin_update_campaign_rejected_when_active(auth_client, db):
    """PUT /api/v1/admin/campaigns/{id} rejects updating ACTIVE campaigns."""
    now = utc_now()
    payload = {
        "title": "Active Campaign",
        "starts_at": (now - timedelta(hours=1)).isoformat(),
        "ends_at": (now + timedelta(days=5)).isoformat(),
        "rules": [{"rule_type": "ANY_PURCHASE", "tickets_awarded": 1}],
        "prizes": [{"rank": 1, "prize_type": "CUSTOM", "prize_title": "Console", "winner_count": 1}],
    }
    create_resp = auth_client.post("/api/v1/admin/campaigns", json=payload, headers=_headers(auth_client))
    cid = create_resp.json()["campaign_id"]

    # Activate -> transitions to ACTIVE because starts_at <= now
    act_resp = auth_client.post(f"/api/v1/admin/campaigns/{cid}/activate", headers=_headers(auth_client))
    assert act_resp.status_code == 200
    assert act_resp.json()["status"] == "ACTIVE"

    # Attempt update on ACTIVE campaign -> MUST FAIL
    update_resp = auth_client.put(
        f"/api/v1/admin/campaigns/{cid}",
        json={"title": "Illegal Title Change"},
        headers=_headers(auth_client),
    )
    assert update_resp.status_code == 400
    assert "Cannot update campaign in ACTIVE state" in update_resp.json()["detail"]


def test_06_admin_update_campaign_rejected_when_ended(auth_client, db):
    """PUT /api/v1/admin/campaigns/{id} rejects updating ENDED campaigns."""
    now = utc_now()
    camp = Campaign(
        title="Ended Campaign",
        status=CampaignStatus.ENDED.value,
        starts_at=now - timedelta(days=10),
        ends_at=now - timedelta(days=1),
        created_at=now - timedelta(days=11),
        updated_at=now - timedelta(days=1),
    )
    db.add(camp)
    db.commit()

    update_resp = auth_client.put(
        f"/api/v1/admin/campaigns/{camp.id}",
        json={"title": "Illegal Ended Change"},
        headers=_headers(auth_client),
    )
    assert update_resp.status_code == 400
    assert "Cannot update campaign in ENDED state" in update_resp.json()["detail"]


def test_07_admin_update_campaign_rejected_when_drawn(auth_client, db):
    """PUT /api/v1/admin/campaigns/{id} rejects updating DRAWN campaigns."""
    now = utc_now()
    camp = Campaign(
        title="Drawn Campaign",
        status=CampaignStatus.DRAWN.value,
        starts_at=now - timedelta(days=10),
        ends_at=now - timedelta(days=1),
        created_at=now - timedelta(days=11),
        updated_at=now - timedelta(days=1),
    )
    db.add(camp)
    db.commit()

    update_resp = auth_client.put(
        f"/api/v1/admin/campaigns/{camp.id}",
        json={"title": "Illegal Drawn Change"},
        headers=_headers(auth_client),
    )
    assert update_resp.status_code == 400
    assert "Cannot update campaign in DRAWN state" in update_resp.json()["detail"]


def test_08_admin_draw_endpoint_forbids_client_seed(auth_client, db, sample_user):
    """POST /api/v1/admin/campaigns/{id}/draw rejects any custom random seed."""
    now = utc_now()
    camp = Campaign(
        title="Draw Test Campaign",
        status=CampaignStatus.ENDED.value,
        starts_at=now - timedelta(days=5),
        ends_at=now - timedelta(minutes=10),
        created_at=now - timedelta(days=6),
        updated_at=now - timedelta(minutes=10),
    )
    db.add(camp)
    db.flush()

    prize = CampaignPrize(
        campaign_id=camp.id,
        rank=1,
        prize_type="CUSTOM",
        prize_title="Gold Bar",
        winner_count=1,
    )
    db.add(prize)

    part = CampaignParticipant(
        campaign_id=camp.id,
        user_id=sample_user.id,
        total_tickets=10,
        last_ticket_at=now,
    )
    db.add(part)
    db.commit()

    # Attempt to supply a custom draw_seed -> MUST BE REJECTED (HTTP 422 Extra forbidden)
    bad_resp = auth_client.post(
        f"/api/v1/admin/campaigns/{camp.id}/draw",
        json={"draw_seed": "adversary_custom_seed_123"},
        headers=_headers(auth_client),
    )
    assert bad_resp.status_code == 422

    # Draw with empty body -> SUCCEEDS using internal CSPRNG seed
    good_resp = auth_client.post(
        f"/api/v1/admin/campaigns/{camp.id}/draw",
        json={},
        headers=_headers(auth_client),
    )
    assert good_resp.status_code == 200
    draw_data = good_resp.json()
    assert draw_data["status"] == "COMPLETED"
    assert "revealed_secret" in draw_data
    assert len(draw_data["revealed_secret"]) == 64
    assert len(draw_data["winners"]) == 1
    assert draw_data["winners"][0]["user_id"] == sample_user.id


def test_09_admin_simulate_endpoint_iterations_contract(auth_client, db, sample_user):
    """POST /api/v1/admin/campaigns/{id}/simulate runs Monte Carlo simulation with iterations."""
    now = utc_now()
    camp = Campaign(
        title="Simulate Test Campaign",
        status=CampaignStatus.ACTIVE.value,
        starts_at=now - timedelta(days=1),
        ends_at=now + timedelta(days=5),
        created_at=now - timedelta(days=2),
        updated_at=now,
    )
    db.add(camp)
    db.flush()

    prize = CampaignPrize(
        campaign_id=camp.id,
        rank=1,
        prize_type="CUSTOM",
        prize_title="Silver Coin",
        winner_count=1,
    )
    db.add(prize)

    part = CampaignParticipant(
        campaign_id=camp.id,
        user_id=sample_user.id,
        total_tickets=5,
        last_ticket_at=now,
    )
    db.add(part)
    db.commit()

    # Simulate with 200 iterations
    sim_resp = auth_client.post(
        f"/api/v1/admin/campaigns/{camp.id}/simulate",
        json={"iterations": 200},
        headers=_headers(auth_client),
    )
    assert sim_resp.status_code == 200
    sim_data = sim_resp.json()
    assert sim_data["simulation"] is True
    assert sim_data["iterations"] == 200
    assert sim_data["total_tickets"] == 5
    assert sim_data["total_participants"] == 1
    assert len(sim_data["win_distribution"]) == 1
    assert sim_data["win_distribution"][0]["simulated_wins"] == 200
    assert sim_data["win_distribution"][0]["win_probability_percent"] == 100.0

    # Ensure zero DB mutations occurred
    db.refresh(camp)
    assert camp.status == CampaignStatus.ACTIVE.value
    assert camp.draw is None


def test_10_admin_winner_claim_status_update(auth_client, db, sample_user):
    """PUT /api/v1/admin/campaigns/winners/{id}/claim-status updates claim lifecycle status."""
    now = utc_now()
    camp = Campaign(
        title="Claim Test",
        status=CampaignStatus.DRAWN.value,
        starts_at=now - timedelta(days=5),
        ends_at=now - timedelta(days=1),
        created_at=now - timedelta(days=6),
        updated_at=now - timedelta(days=1),
    )
    db.add(camp)
    db.flush()

    prize = CampaignPrize(
        campaign_id=camp.id,
        rank=1,
        prize_type="CUSTOM",
        prize_title="Headphones",
        winner_count=1,
    )
    db.add(prize)
    db.flush()

    winner = CampaignWinner(
        draw_id=1,
        campaign_id=camp.id,
        user_id=sample_user.id,
        prize_id=prize.id,
        winning_ticket_number=1,
        claim_reference="NW-TESTCLAIM1",
        fulfillment_status=WinnerClaimStatus.PENDING_CLAIM.value,
        created_at=now,
        updated_at=now,
    )
    db.add(winner)
    db.commit()

    # Update to CONTACTED
    resp1 = auth_client.put(
        f"/api/v1/admin/campaigns/winners/{winner.id}/claim-status",
        json={"status": "CONTACTED", "admin_notes": "Reached out via Telegram"},
        headers=_headers(auth_client),
    )
    assert resp1.status_code == 200
    assert resp1.json()["fulfillment_status"] == "CONTACTED"
    assert resp1.json()["admin_notes"] == "Reached out via Telegram"

    # Update to CLAIMED
    resp2 = auth_client.put(
        f"/api/v1/admin/campaigns/winners/{winner.id}/claim-status",
        json={"status": "CLAIMED", "admin_notes": "Customer picked up headphones"},
        headers=_headers(auth_client),
    )
    assert resp2.status_code == 200
    assert resp2.json()["fulfillment_status"] == "CLAIMED"
    assert resp2.json()["claimed_at"] is not None

    # Invalid status -> 400
    bad_resp = auth_client.put(
        f"/api/v1/admin/campaigns/winners/{winner.id}/claim-status",
        json={"status": "INVALID_STATUS"},
        headers=_headers(auth_client),
    )
    assert bad_resp.status_code == 400


# ---------------------------------------------------------------------------
# Phase 1 — pending_secret Security & Stage 1/2 Contract Tests
# ---------------------------------------------------------------------------

def _make_ended_campaign_with_participant(db, user, *, title="Security Test Camp"):
    """Helper: create an ENDED campaign with one participant ready for draw."""
    import hashlib as _hl
    now = utc_now()
    camp = Campaign(
        title=title,
        status=CampaignStatus.ENDED.value,
        starts_at=now - timedelta(days=2),
        ends_at=now - timedelta(minutes=5),
        created_at=now - timedelta(days=3),
        updated_at=now - timedelta(minutes=5),
    )
    db.add(camp)
    db.flush()
    prize = CampaignPrize(
        campaign_id=camp.id,
        rank=1,
        prize_type="CUSTOM",
        prize_title="Security Prize",
        winner_count=1,
    )
    db.add(prize)
    part = CampaignParticipant(
        campaign_id=camp.id,
        user_id=user.id,
        total_tickets=5,
        last_ticket_at=now,
    )
    db.add(part)
    db.commit()
    return camp


def test_s1_schema_pending_secret_column_exists(db):
    """T-S1: pending_secret column exists in campaign_draws, is nullable."""
    import sqlalchemy as _sa
    inspector = _sa.inspect(db.bind)
    cols = {c["name"]: c for c in inspector.get_columns("campaign_draws")}
    assert "pending_secret" in cols, "pending_secret column must exist in campaign_draws"
    assert cols["pending_secret"]["nullable"] is True, "pending_secret must be nullable"


def test_s2_stage1_stores_pending_secret(db, sample_user):
    """T-S2: execute_draw() (Stage 1) persists pending_secret as 64-char hex; revealed_secret stays NULL."""
    from app.services.campaign_service import CampaignService
    svc = CampaignService(db)
    camp = _make_ended_campaign_with_participant(db, sample_user, title="T-S2")

    s1 = svc.execute_draw(camp.id)

    draw_record = db.get(CampaignDraw, s1["draw_id"])
    assert draw_record is not None
    assert draw_record.pending_secret is not None, "pending_secret must be set after Stage 1"
    assert len(draw_record.pending_secret) == 64, "pending_secret must be 64 hex chars (256 bits)"
    assert draw_record.revealed_secret is None, "revealed_secret must be NULL after Stage 1"
    assert draw_record.status == "DRAWING"


def test_s3_stage1_return_does_not_contain_pending_secret(db, sample_user):
    """T-S3: Stage 1 return dict must not contain pending_secret or revealed_secret."""
    from app.services.campaign_service import CampaignService
    svc = CampaignService(db)
    camp = _make_ended_campaign_with_participant(db, sample_user, title="T-S3")

    s1 = svc.execute_draw(camp.id)

    assert "pending_secret" not in s1, "Stage 1 return MUST NOT contain pending_secret"
    assert "revealed_secret" not in s1, "Stage 1 return MUST NOT contain revealed_secret (not yet revealed)"
    assert s1["status"] == "DRAWING"
    assert "commit_hash" in s1
    assert "snapshot_hash" in s1


def test_s4_commit_hash_verifies_against_pending_secret(db, sample_user):
    """T-S4: commit_hash verifies correctly when derived from pending_secret (Stage 1 integrity)."""
    import hashlib as _hl
    from app.services.campaign_service import CampaignService, ALGORITHM_VERSION
    svc = CampaignService(db)
    camp = _make_ended_campaign_with_participant(db, sample_user, title="T-S4")

    s1 = svc.execute_draw(camp.id)
    draw_record = db.get(CampaignDraw, s1["draw_id"])
    snapshot = db.get(CampaignDrawSnapshot, draw_record.snapshot_id)

    # Recompute: SHA256(campaign_id:snapshot_hash:pending_secret:algorithm_version)
    expected = _hl.sha256(
        f"{camp.id}:{snapshot.snapshot_hash}:{draw_record.pending_secret}:{ALGORITHM_VERSION}".encode()
    ).hexdigest()
    assert expected == draw_record.commit_hash, (
        "commit_hash must equal SHA256(campaign_id:snapshot_hash:pending_secret:algorithm_version)"
    )


def test_s5_stage1_rollback_leaves_no_draw_or_snapshot(db, sample_user):
    """T-S5: If Stage 1 fails, Campaign is not in DRAWING; no CampaignDraw or CampaignDrawSnapshot exist."""
    from unittest.mock import patch
    from app.services.campaign_service import CampaignService
    from app.services.campaign_service import CampaignServiceError
    svc = CampaignService(db)
    camp = _make_ended_campaign_with_participant(db, sample_user, title="T-S5")
    campaign_id = camp.id

    # Simulate failure after ticket intervals are built but before commit
    original_build = CampaignService._build_cumulative_intervals
    call_count = [0]

    def failing_build(self_inner, cid):
        call_count[0] += 1
        if call_count[0] == 1:
            raise RuntimeError("Simulated Stage 1 crash")
        return original_build(self_inner, cid)

    with patch.object(CampaignService, "_build_cumulative_intervals", failing_build):
        with pytest.raises(RuntimeError, match="Simulated Stage 1 crash"):
            svc.execute_draw(campaign_id)

    # Reload fresh session state
    db.expire_all()
    camp_fresh = db.get(Campaign, campaign_id)
    assert camp_fresh.status != CampaignStatus.DRAWING.value, (
        "Campaign MUST NOT be in DRAWING after Stage 1 rollback"
    )

    draw_count = db.scalar(
        select(func.count(CampaignDraw.id)).where(CampaignDraw.campaign_id == campaign_id)
    )
    assert draw_count == 0, "No CampaignDraw must exist after Stage 1 rollback"

    snap_count = db.scalar(
        select(func.count(CampaignDrawSnapshot.id)).where(CampaignDrawSnapshot.campaign_id == campaign_id)
    )
    assert snap_count == 0, "No CampaignDrawSnapshot must exist after Stage 1 rollback"


def test_s6_admin_api_draw_does_not_expose_pending_secret(auth_client, db, sample_user):
    """T-S6: Admin draw API response must not contain pending_secret.

    Note: The GET /api/v1/admin/campaigns/{id} detail endpoint has a pre-existing
    serialization bug (camp.draw.total_tickets attribute error) that is explicitly
    out of Phase 1 scope. This test validates the draw POST response only.
    """
    camp = _make_ended_campaign_with_participant(db, sample_user, title="T-S6")

    # Trigger draw via admin API (calls Stage 1 + Stage 2 internally)
    draw_resp = auth_client.post(
        f"/api/v1/admin/campaigns/{camp.id}/draw",
        json={},
        headers=_headers(auth_client),
    )
    assert draw_resp.status_code == 200
    draw_data = draw_resp.json()

    # The draw POST response must NOT expose pending_secret
    assert "pending_secret" not in draw_data, "draw response MUST NOT contain pending_secret"

    # Verify the draw response has all expected Stage 2 keys
    assert draw_data["status"] == "COMPLETED"
    assert "revealed_secret" in draw_data
    assert "commit_hash" in draw_data
    assert "winners" in draw_data

    # Walk the draw response recursively for any pending_secret leakage
    def _has_key(obj, key):
        if isinstance(obj, dict):
            if key in obj:
                return True
            return any(_has_key(v, key) for v in obj.values())
        if isinstance(obj, list):
            return any(_has_key(v, key) for v in obj)
        return False

    assert not _has_key(draw_data, "pending_secret"), (
        "Draw response MUST NOT contain pending_secret anywhere in the JSON tree"
    )



def test_s7_draw_metadata_does_not_contain_pending_secret(db, sample_user):
    """T-S7: draw_metadata JSON column must not contain the pending_secret."""
    from app.services.campaign_service import CampaignService
    svc = CampaignService(db)
    camp = _make_ended_campaign_with_participant(db, sample_user, title="T-S7")

    s1 = svc.execute_draw(camp.id)
    draw_record = db.get(CampaignDraw, s1["draw_id"])

    assert isinstance(draw_record.draw_metadata, dict)
    assert "pending_secret" not in draw_record.draw_metadata, (
        "draw_metadata MUST NOT contain pending_secret"
    )
    # Verify the actual secret value is not present as any dict value
    secret = draw_record.pending_secret
    assert secret not in draw_record.draw_metadata.values(), (
        "The secret value MUST NOT appear as a draw_metadata value"
    )


def test_s8_stage2_atomically_swaps_pending_to_revealed(db, sample_user):
    """T-S8: Stage 2 atomically sets revealed_secret = pending_secret and clears pending_secret = NULL."""
    import hashlib as _hl
    from app.services.campaign_service import CampaignService, ALGORITHM_VERSION
    svc = CampaignService(db)
    camp = _make_ended_campaign_with_participant(db, sample_user, title="T-S8")

    s1 = svc.execute_draw(camp.id)
    draw_record_pre = db.get(CampaignDraw, s1["draw_id"])
    pending_secret_before = draw_record_pre.pending_secret
    commit_hash = draw_record_pre.commit_hash
    assert pending_secret_before is not None

    s2 = svc.execute_draw_stage2(s1["draw_id"])

    db.expire_all()
    draw_record_post = db.get(CampaignDraw, s1["draw_id"])

    # pending_secret cleared
    assert draw_record_post.pending_secret is None, "pending_secret MUST be NULL after Stage 2"
    # revealed_secret now holds the original secret
    assert draw_record_post.revealed_secret == pending_secret_before, (
        "revealed_secret MUST equal the original pending_secret"
    )
    # commit_hash still verifiable
    snapshot = db.get(CampaignDrawSnapshot, draw_record_post.snapshot_id)
    expected = _hl.sha256(
        f"{camp.id}:{snapshot.snapshot_hash}:{draw_record_post.revealed_secret}:{ALGORITHM_VERSION}".encode()
    ).hexdigest()
    assert expected == commit_hash, "commit_hash must still verify against revealed_secret post-Stage 2"
    # Stage 2 return also does not include pending_secret
    assert "pending_secret" not in s2, "Stage 2 return MUST NOT contain pending_secret"


def test_s9_stage2_pending_secret_retained_on_failure(db, sample_user):
    """T-S9: If Stage 2 fails, pending_secret is retained (rollback) so the draw can be retried."""
    from unittest.mock import patch
    from app.services.campaign_service import CampaignService
    svc = CampaignService(db)
    camp = _make_ended_campaign_with_participant(db, sample_user, title="T-S9")

    s1 = svc.execute_draw(camp.id)
    draw_record = db.get(CampaignDraw, s1["draw_id"])
    secret_after_s1 = draw_record.pending_secret
    assert secret_after_s1 is not None

    # Simulate failure in Stage 2 winner persistence
    original_select = CampaignService._select_winners_in_memory
    def exploding_select(self_inner, **kwargs):
        raise RuntimeError("Simulated Stage 2 failure")

    with patch.object(CampaignService, "_select_winners_in_memory", exploding_select):
        with pytest.raises(RuntimeError, match="Simulated Stage 2 failure"):
            svc.execute_draw_stage2(s1["draw_id"])

    # After rollback: pending_secret must still be intact for retry
    db.expire_all()
    draw_record_after = db.get(CampaignDraw, s1["draw_id"])
    assert draw_record_after.pending_secret == secret_after_s1, (
        "pending_secret MUST be retained after Stage 2 failure (rollback preserves it)"
    )
    assert draw_record_after.revealed_secret is None, (
        "revealed_secret MUST remain NULL after failed Stage 2"
    )
    assert draw_record_after.status == "DRAWING", (
        "CampaignDraw status MUST remain DRAWING after failed Stage 2"
    )
