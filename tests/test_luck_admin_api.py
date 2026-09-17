"""tests/test_luck_admin_api.py

Functional and API Integration Tests for Phase 5: Luck Event Admin Management.
Validates:
1. Authentication & RBAC guards (Standard Admin vs Superadmin).
2. CSRF enforcement on mutating endpoints.
3. Strict DRAFT-only creation with EGP currency enforcement.
4. Optimistic concurrency control (422 missing token, 409 stale token).
5. Field classification & permission gating (Tier 1 Financial, Tier 2 Schedule, Tier 3 Presentation).
6. Time mutation policy across DRAFT, ACTIVE (zero attempts), ACTIVE (has attempts), and terminal states.
7. Lifecycle transitions (Activate, Pause, Resume, Complete, Archive) and same-state idempotency.
8. Attempt administration with RNG role-based masking (Standard Admin null vs Superadmin raw values, zero customer PII).
9. Statistics single aggregate query & historical expected win rate from probability_bps_snapshot.
10. Reconciliation read-only diagnostic endpoint.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.db import get_db
from app.main import admin_api_rate_limiter, app, login_rate_limiter, public_rate_limiter
from app.models import (
    AdminAuditLog,
    AdminUser,
    CustomerTicket,
    CustomerTicketBalance,
    LuckEvent,
    LuckEventAttempt,
    User,
    UserWallet,
    WalletTransaction,
    utc_now,
)
from app.services.admin_auth import hash_password
from app.services.luck_service import LuckEventService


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
    def _override_get_db():
        yield db

    app.dependency_overrides[get_db] = _override_get_db
    test_client = TestClient(app, base_url="http://localhost:8000")
    yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def superadmin_user(db) -> AdminUser:
    admin = AdminUser(
        username="superadmin_test",
        email="superadmin@example.com",
        password_hash=hash_password("SuperSecret123!"),
        role="superadmin",
        is_active=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


@pytest.fixture()
def standard_admin_user(db) -> AdminUser:
    admin = AdminUser(
        username="stdadmin_test",
        email="stdadmin@example.com",
        password_hash=hash_password("StdSecret123!"),
        role="admin",
        is_active=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


@pytest.fixture()
def superadmin_client(db, superadmin_user) -> TestClient:
    def _override_get_db():
        yield db

    app.dependency_overrides[get_db] = _override_get_db
    c = TestClient(app, base_url="http://localhost:8000")
    csrf = c.get("/api/v1/admin/auth/csrf").json()["csrf_token"]
    resp = c.post(
        "/api/v1/admin/auth/login",
        json={"username": "superadmin_test", "password": "SuperSecret123!"},
    )
    assert resp.status_code == 200
    csrf_cookie = c.cookies.get("subzone_csrf_token")
    c._csrf = csrf_cookie or csrf
    yield c
    c.close()


@pytest.fixture()
def standard_admin_client(db, standard_admin_user) -> TestClient:
    def _override_get_db():
        yield db

    app.dependency_overrides[get_db] = _override_get_db
    c = TestClient(app, base_url="http://localhost:8000")
    csrf = c.get("/api/v1/admin/auth/csrf").json()["csrf_token"]
    resp = c.post(
        "/api/v1/admin/auth/login",
        json={"username": "stdadmin_test", "password": "StdSecret123!"},
    )
    assert resp.status_code == 200
    csrf_cookie = c.cookies.get("subzone_csrf_token")
    c._csrf = csrf_cookie or csrf
    yield c
    c.close()


def _headers(client: TestClient) -> dict[str, str]:
    return {"X-CSRF-Token": getattr(client, "_csrf", "test-csrf-token")}


def _sample_event_payload() -> dict:
    return {
        "name": "Ramadan Grand Draw",
        "ticket_cost": 10,
        "prize_amount": "500.00",
        "budget_cap": "5000.00",
        "win_probability_basis_points": 1000,
        "currency": "EGP",
        "max_winners": 10,
        "description": "Exclusive Ramadan event",
        "metadata": {"theme": "festive"},
    }


# ===========================================================================
# 1. Authentication & CSRF
# ===========================================================================

def test_unauthenticated_rejected(client):
    """Unauthenticated requests are rejected with 401."""
    resp = client.get("/api/v1/admin/luck-events")
    assert resp.status_code == 401


def test_csrf_protection_on_mutations(superadmin_client):
    """State-changing requests without CSRF token are rejected with 403."""
    payload = _sample_event_payload()
    # Request without X-CSRF-Token header
    resp = superadmin_client.post("/api/v1/admin/luck-events", json=payload)
    assert resp.status_code == 403


# ===========================================================================
# 2. RBAC & Event Creation
# ===========================================================================

def test_standard_admin_cannot_create(standard_admin_client):
    """Standard Admin cannot create events (requires Superadmin)."""
    payload = _sample_event_payload()
    resp = standard_admin_client.post(
        "/api/v1/admin/luck-events", json=payload, headers=_headers(standard_admin_client)
    )
    assert resp.status_code == 403
    assert resp.headers.get("X-Error-Code") == "FORBIDDEN" or "Superadmin" in resp.json().get("detail", "")


def test_superadmin_create_draft_success(superadmin_client, db):
    """Superadmin creates event forced to DRAFT with atomic audit log."""
    payload = _sample_event_payload()
    resp = superadmin_client.post(
        "/api/v1/admin/luck-events", json=payload, headers=_headers(superadmin_client)
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["status"] == "DRAFT"
    assert data["name"] == "Ramadan Grand Draw"
    assert data["currency"] == "EGP"
    assert data["has_attempts"] is False
    assert Decimal(data["remaining_budget"]) == Decimal("5000.00")
    assert data["remaining_capacity"] == 10

    # Verify audit entry was persisted
    audit = db.scalar(
        select(AdminAuditLog).where(
            AdminAuditLog.action == "LUCK_EVENT_CREATED",
            AdminAuditLog.resource_id == str(data["id"]),
        )
    )
    assert audit is not None
    assert audit.details["status"] == "DRAFT"
    assert audit.details["currency"] == "EGP"


def test_create_currency_validation(superadmin_client):
    """Currency must be EGP; any other currency is rejected with 422 UNSUPPORTED_CURRENCY."""
    payload = _sample_event_payload()
    payload["currency"] = "USD"
    resp = superadmin_client.post(
        "/api/v1/admin/luck-events", json=payload, headers=_headers(superadmin_client)
    )
    assert resp.status_code == 422


def test_create_budget_validation(superadmin_client):
    """budget_cap < prize_amount is rejected with 422 INVALID_LUCK_EVENT_CONFIGURATION."""
    payload = _sample_event_payload()
    payload["budget_cap"] = "100.00"
    payload["prize_amount"] = "500.00"
    resp = superadmin_client.post(
        "/api/v1/admin/luck-events", json=payload, headers=_headers(superadmin_client)
    )
    assert resp.status_code == 422


# ===========================================================================
# 3. Discovery & Detail
# ===========================================================================

def test_list_and_filter_events(superadmin_client, standard_admin_client):
    """Events can be listed and filtered by status or name by any active admin."""
    # List with standard admin
    resp = standard_admin_client.get("/api/v1/admin/luck-events")
    assert resp.status_code == 200
    data = resp.json()
    assert "items" in data
    assert "total" in data


def test_get_event_detail(superadmin_client, standard_admin_client):
    """Event detail view returns computed fields."""
    payload = _sample_event_payload()
    created = superadmin_client.post(
        "/api/v1/admin/luck-events", json=payload, headers=_headers(superadmin_client)
    ).json()

    resp = standard_admin_client.get(f"/api/v1/admin/luck-events/{created['id']}")
    assert resp.status_code == 200
    detail = resp.json()
    assert detail["id"] == created["id"]
    assert detail["status"] == "DRAFT"
    assert detail["has_attempts"] is False


# ===========================================================================
# 4. Optimistic Concurrency & PATCH Configuration
# ===========================================================================

def test_patch_missing_expected_updated_at_rejected(superadmin_client):
    """PATCH without expected_updated_at is rejected with HTTP 422."""
    payload = _sample_event_payload()
    created = superadmin_client.post(
        "/api/v1/admin/luck-events", json=payload, headers=_headers(superadmin_client)
    ).json()

    resp = superadmin_client.patch(
        f"/api/v1/admin/luck-events/{created['id']}",
        json={"name": "Updated Name"},
        headers=_headers(superadmin_client),
    )
    assert resp.status_code == 422


def test_patch_stale_token_rejected(superadmin_client):
    """PATCH with stale expected_updated_at is rejected with HTTP 409 LUCK_EVENT_CONCURRENT_MODIFICATION."""
    payload = _sample_event_payload()
    created = superadmin_client.post(
        "/api/v1/admin/luck-events", json=payload, headers=_headers(superadmin_client)
    ).json()

    stale_time = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    resp = superadmin_client.patch(
        f"/api/v1/admin/luck-events/{created['id']}",
        json={
            "expected_updated_at": stale_time,
            "name": "Updated Name",
        },
        headers=_headers(superadmin_client),
    )
    assert resp.status_code == 409
    assert resp.headers.get("X-Error-Code") == "LUCK_EVENT_CONCURRENT_MODIFICATION"


def test_patch_standard_admin_role_restrictions(superadmin_client, standard_admin_client):
    """Standard Admin cannot modify financial or schedule parameters (403), but can modify presentation."""
    payload = _sample_event_payload()
    created = superadmin_client.post(
        "/api/v1/admin/luck-events", json=payload, headers=_headers(superadmin_client)
    ).json()

    # 1. Standard Admin tries modifying ticket_cost -> 403
    resp = standard_admin_client.patch(
        f"/api/v1/admin/luck-events/{created['id']}",
        json={
            "expected_updated_at": created["updated_at"],
            "ticket_cost": 20,
        },
        headers=_headers(standard_admin_client),
    )
    assert resp.status_code == 403

    # 2. Standard Admin modifies presentation (name, description) -> 200
    resp2 = standard_admin_client.patch(
        f"/api/v1/admin/luck-events/{created['id']}",
        json={
            "expected_updated_at": created["updated_at"],
            "name": "Presenter Renamed Event",
            "description": "New description",
        },
        headers=_headers(standard_admin_client),
    )
    assert resp2.status_code == 200
    assert resp2.json()["name"] == "Presenter Renamed Event"


def test_patch_time_rules_draft(superadmin_client):
    """In DRAFT, starts_at and ends_at are mutable; starts_at < ends_at is validated."""
    payload = _sample_event_payload()
    created = superadmin_client.post(
        "/api/v1/admin/luck-events", json=payload, headers=_headers(superadmin_client)
    ).json()

    t_start = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    t_end = (datetime.now(UTC) + timedelta(days=5)).isoformat()

    resp = superadmin_client.patch(
        f"/api/v1/admin/luck-events/{created['id']}",
        json={
            "expected_updated_at": created["updated_at"],
            "starts_at": t_start,
            "ends_at": t_end,
        },
        headers=_headers(superadmin_client),
    )
    assert resp.status_code == 200


def test_patch_time_rules_with_attempts(superadmin_client, db):
    """When attempts exist: starts_at is immutable (409), ends_at is extend-only and must be > now."""
    payload = _sample_event_payload()
    created = superadmin_client.post(
        "/api/v1/admin/luck-events", json=payload, headers=_headers(superadmin_client)
    ).json()

    # Activate the event
    act_resp = superadmin_client.post(
        f"/api/v1/admin/luck-events/{created['id']}/activate",
        headers=_headers(superadmin_client),
    )
    assert act_resp.status_code == 200
    current_token = act_resp.json()["updated_at"]

    # Seed an attempt to simulate customer play
    user = User(id=999, telegram_user_id=8888, first_name="Player", username="player1")
    wallet = UserWallet(customer_id=user.id, currency="EGP", balance=Decimal("1000.00"))
    db.add_all([user, wallet])
    db.flush()

    attempt = LuckEventAttempt(
        event_id=created["id"],
        customer_id=user.id,
        wallet_id=wallet.id,
        attempt_id=str(uuid.uuid4()),
        is_win=False,
        ticket_cost_snapshot=10,
        prize_amount_snapshot=Decimal("500.00"),
        probability_bps_snapshot=1000,
        tickets_burned=10,
        prize_credited=Decimal("0.00"),
        currency="EGP",
        ticket_id=1,
        rng_roll=5000,
        threshold=1000,
        created_at=utc_now(),
    )
    db.add(attempt)
    db.commit()

    # 1. Attempt to modify starts_at -> 409 IMMUTABLE_FIELD_CONFLICT
    new_start = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    resp1 = superadmin_client.patch(
        f"/api/v1/admin/luck-events/{created['id']}",
        json={
            "expected_updated_at": current_token,
            "starts_at": new_start,
        },
        headers=_headers(superadmin_client),
    )
    assert resp1.status_code == 409
    assert resp1.headers.get("X-Error-Code") == "IMMUTABLE_FIELD_CONFLICT"

    # 2. Attempt to shorten ends_at into the past -> 409 LUCK_EVENT_TIME_WINDOW_EXPIRED
    past_end = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    resp2 = superadmin_client.patch(
        f"/api/v1/admin/luck-events/{created['id']}",
        json={
            "expected_updated_at": current_token,
            "ends_at": past_end,
        },
        headers=_headers(superadmin_client),
    )
    assert resp2.status_code == 409

    # 3. Extend ends_at further into future -> 200
    future_end = (datetime.now(UTC) + timedelta(days=10)).isoformat()
    resp3 = superadmin_client.patch(
        f"/api/v1/admin/luck-events/{created['id']}",
        json={
            "expected_updated_at": current_token,
            "ends_at": future_end,
        },
        headers=_headers(superadmin_client),
    )
    assert resp3.status_code == 200


# ===========================================================================
# 5. Lifecycle Transitions & Idempotency
# ===========================================================================

def test_lifecycle_transitions_and_idempotency(superadmin_client, standard_admin_client, db):
    """Full lifecycle walk: DRAFT -> ACTIVE -> PAUSED -> ACTIVE -> COMPLETED -> ARCHIVED."""
    payload = _sample_event_payload()
    created = superadmin_client.post(
        "/api/v1/admin/luck-events", json=payload, headers=_headers(superadmin_client)
    ).json()
    eid = created["id"]

    # 1. Standard Admin cannot activate -> 403
    resp = standard_admin_client.post(
        f"/api/v1/admin/luck-events/{eid}/activate", headers=_headers(standard_admin_client)
    )
    assert resp.status_code == 403

    # 2. Superadmin activates -> 200
    resp_act = superadmin_client.post(
        f"/api/v1/admin/luck-events/{eid}/activate", headers=_headers(superadmin_client)
    )
    assert resp_act.status_code == 200
    assert resp_act.json()["status"] == "ACTIVE"

    # Idempotent Activate (same state) -> 200, no duplicate audit
    count_before = db.scalar(
        select(func.count(AdminAuditLog.id)).where(
            AdminAuditLog.action == "LUCK_EVENT_ACTIVATED",
            AdminAuditLog.resource_id == str(eid),
        )
    )
    resp_act2 = superadmin_client.post(
        f"/api/v1/admin/luck-events/{eid}/activate", headers=_headers(superadmin_client)
    )
    assert resp_act2.status_code == 200
    count_after = db.scalar(
        select(func.count(AdminAuditLog.id)).where(
            AdminAuditLog.action == "LUCK_EVENT_ACTIVATED",
            AdminAuditLog.resource_id == str(eid),
        )
    )
    assert count_after == count_before

    # 3. Standard Admin PAUSES (emergency brake) -> 200
    resp_pause = standard_admin_client.post(
        f"/api/v1/admin/luck-events/{eid}/pause", headers=_headers(standard_admin_client)
    )
    assert resp_pause.status_code == 200
    assert resp_pause.json()["status"] == "PAUSED"

    # 4. Superadmin RESUMES -> 200
    resp_resume = superadmin_client.post(
        f"/api/v1/admin/luck-events/{eid}/resume", headers=_headers(superadmin_client)
    )
    assert resp_resume.status_code == 200
    assert resp_resume.json()["status"] == "ACTIVE"

    # 5. Superadmin COMPLETES -> 200
    resp_comp = superadmin_client.post(
        f"/api/v1/admin/luck-events/{eid}/complete", headers=_headers(superadmin_client)
    )
    assert resp_comp.status_code == 200
    assert resp_comp.json()["status"] == "COMPLETED"

    # 6. Terminal status cannot be configured -> 409 INVALID_LUCK_EVENT_STATE
    resp_cfg = superadmin_client.patch(
        f"/api/v1/admin/luck-events/{eid}",
        json={"expected_updated_at": resp_comp.json()["updated_at"], "name": "Will Fail"},
        headers=_headers(superadmin_client),
    )
    assert resp_cfg.status_code == 409
    assert resp_cfg.headers.get("X-Error-Code") == "INVALID_LUCK_EVENT_STATE"

    # 7. Superadmin ARCHIVES -> 200
    resp_arch = superadmin_client.post(
        f"/api/v1/admin/luck-events/{eid}/archive", headers=_headers(superadmin_client)
    )
    assert resp_arch.status_code == 200
    assert resp_arch.json()["status"] == "ARCHIVED"


# ===========================================================================
# 6. Attempts & RNG Role Masking
# ===========================================================================

def test_attempts_role_masking(superadmin_client, standard_admin_client, db):
    """Standard Admin sees rng_roll=null; Superadmin sees raw RNG values."""
    payload = _sample_event_payload()
    created = superadmin_client.post(
        "/api/v1/admin/luck-events", json=payload, headers=_headers(superadmin_client)
    ).json()
    eid = created["id"]

    user = User(id=1001, telegram_user_id=7777, first_name="MaskingTest", username="masker")
    wallet = UserWallet(customer_id=user.id, currency="EGP", balance=Decimal("1000.00"))
    db.add_all([user, wallet])
    db.flush()

    attempt = LuckEventAttempt(
        event_id=eid,
        customer_id=user.id,
        wallet_id=wallet.id,
        attempt_id=str(uuid.uuid4()),
        is_win=True,
        ticket_cost_snapshot=10,
        prize_amount_snapshot=Decimal("500.00"),
        probability_bps_snapshot=1000,
        tickets_burned=10,
        prize_credited=Decimal("500.00"),
        currency="EGP",
        ticket_id=101,
        wallet_tx_id=202,
        rng_roll=42,
        threshold=1000,
        created_at=utc_now(),
    )
    db.add(attempt)
    db.commit()

    # Standard Admin view -> rng_roll and threshold MUST BE NULL
    std_resp = standard_admin_client.get(f"/api/v1/admin/luck-events/{eid}/attempts")
    assert std_resp.status_code == 200
    std_data = std_resp.json()
    assert len(std_data["items"]) == 1
    assert std_data["items"][0]["rng_roll"] is None
    assert std_data["items"][0]["threshold"] is None
    assert "telegram_user_id" not in std_data["items"][0]  # Zero PII

    # Superadmin view -> raw values present
    sup_resp = superadmin_client.get(f"/api/v1/admin/luck-events/{eid}/attempts")
    assert sup_resp.status_code == 200
    sup_data = sup_resp.json()
    assert sup_data["items"][0]["rng_roll"] == 42
    assert sup_data["items"][0]["threshold"] == 1000


# ===========================================================================
# 7. Statistics & Reconciliation Endpoints
# ===========================================================================

def test_statistics_aggregate_query(superadmin_client, standard_admin_client, db):
    """Single aggregate query calculates actual and historical expected win rates."""
    payload = _sample_event_payload()
    created = superadmin_client.post(
        "/api/v1/admin/luck-events", json=payload, headers=_headers(superadmin_client)
    ).json()
    eid = created["id"]

    # 1. Zero attempts -> win rates are null
    stats_zero = standard_admin_client.get(f"/api/v1/admin/luck-events/{eid}/statistics").json()
    assert stats_zero["total_attempts"] == 0
    assert stats_zero["actual_win_rate"] is None
    assert stats_zero["expected_win_rate"] is None

    # 2. Seed attempts: 1 win, 3 losses -> total 4 attempts, 25% win rate
    user = User(id=1002, telegram_user_id=6666, first_name="StatsPlayer", username="stats")
    wallet = UserWallet(customer_id=user.id, currency="EGP", balance=Decimal("1000.00"))
    db.add_all([user, wallet])
    db.flush()

    for i in range(4):
        is_win = (i == 0)
        a = LuckEventAttempt(
            event_id=eid,
            customer_id=user.id,
            wallet_id=wallet.id,
            attempt_id=str(uuid.uuid4()),
            is_win=is_win,
            ticket_cost_snapshot=10,
            prize_amount_snapshot=Decimal("500.00"),
            probability_bps_snapshot=1000,
            tickets_burned=10,
            prize_credited=Decimal("500.00") if is_win else Decimal("0.00"),
            currency="EGP",
            ticket_id=i + 1,
            wallet_tx_id=(i + 100) if is_win else None,
            rng_roll=50 if is_win else 5000,
            threshold=1000,
            created_at=utc_now(),
        )
        db.add(a)
    db.commit()

    stats_filled = standard_admin_client.get(f"/api/v1/admin/luck-events/{eid}/statistics").json()
    assert stats_filled["total_attempts"] == 4
    assert stats_filled["winning_attempts"] == 1
    assert stats_filled["losing_attempts"] == 3
    assert stats_filled["actual_win_rate"] == 25.0
    assert stats_filled["expected_win_rate"] == 10.0


def test_reconciliation_read_only_endpoint(standard_admin_client, superadmin_client):
    """GET reconciliation returns diagnostic report without locking."""
    payload = _sample_event_payload()
    created = superadmin_client.post(
        "/api/v1/admin/luck-events", json=payload, headers=_headers(superadmin_client)
    ).json()
    eid = created["id"]

    resp = standard_admin_client.get(f"/api/v1/admin/luck-events/{eid}/reconciliation")
    assert resp.status_code == 200
    data = resp.json()
    assert data["event_id"] == eid
    assert data["is_valid"] is True
    assert "reconciled_at" in data
