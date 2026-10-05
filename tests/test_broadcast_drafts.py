"""tests/test_broadcast_drafts.py

Unit and integration tests for preset templates, automated broadcast draft creation,
event coalescing, data freshness, and admin approval workflows.
"""
from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.admin_dependencies import get_current_admin
from app.db import get_db
from app.main import app
from app.models import AdminUser, BroadcastDraft, BroadcastPreset, Category, Product, Provider, User
from app.services.broadcast_draft_service import BroadcastDraftService


@pytest.fixture()
def test_admin(db) -> AdminUser:
    admin = AdminUser(
        username="draft_admin",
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
def sample_catalog(db) -> dict:
    prov = Provider(name="Test Provider", slug="test-prov", is_active=True)
    cat = Category(name="Streaming", slug="streaming")
    db.add_all([prov, cat])
    db.commit()
    db.refresh(prov)
    db.refresh(cat)

    prod = Product(
        provider_id=prov.id,
        category_id=cat.id,
        supplier_product_id="test-netflix-1m",
        name="Netflix Premium 1 Month",
        customer_price=Decimal("200.00"),
        suggested_price=Decimal("200.00"),
        supplier_cost=Decimal("10.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
        display_order=10,
    )
    db.add(prod)
    db.commit()
    db.refresh(prod)
    return {"provider": prov, "category": cat, "product": prod}


def test_presets_list_and_update(auth_client, db):
    # 1. List presets (auto-seeds defaults)
    resp = auth_client.get("/api/v1/admin/broadcast/presets")
    assert resp.status_code == 200
    presets = resp.json()
    assert len(presets) >= 4
    event_types = {p["event_type"] for p in presets}
    assert "NEW_PRODUCT" in event_types
    assert "PRICE_DROP" in event_types
    assert "BACK_IN_STOCK" in event_types
    assert "PROMOTION" in event_types

    # 2. Update a preset
    resp = auth_client.put(
        "/api/v1/admin/broadcast/presets/PRICE_DROP",
        json={"name": "Custom Price Drop Alert", "is_enabled": False},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["name"] == "Custom Price Drop Alert"
    assert data["is_enabled"] is False

    # 3. Reset preset
    resp = auth_client.post("/api/v1/admin/broadcast/presets/PRICE_DROP/reset")
    assert resp.status_code == 200
    data = resp.json()
    assert data["name"] == "Price Drop Alert"


def test_product_creation_triggers_new_product_draft(auth_client, db, sample_catalog):
    cat = sample_catalog["category"]
    prov = sample_catalog["provider"]

    resp = auth_client.post(
        "/api/v1/admin/products",
        json={
            "provider_id": prov.id,
            "category_id": cat.id,
            "name": "Spotify Premium 3 Months",
            "customer_price": 250.00,
            "supplier_cost": 10.00,
            "currency": "EGP",
            "store_visible": True,
            "is_active": True,
        },
    )
    assert resp.status_code == 201
    new_prod_id = resp.json()["id"]

    # Check pending draft was created
    draft = db.query(BroadcastDraft).filter(
        BroadcastDraft.product_id == new_prod_id,
        BroadcastDraft.status == "PENDING_APPROVAL",
    ).first()
    assert draft is not None
    assert draft.event_type == "NEW_PRODUCT"
    # Verify draft automatically receives platform cover image
    assert draft.image_url == "https://images.unsplash.com/photo-1614680376593-902f749f7ffc?w=600&auto=format&fit=crop&q=80"


def test_unbranded_product_creation_triggers_text_only_draft(auth_client, db, sample_catalog):
    """Verify an unknown product without custom upload or brand match has no image attached."""
    cat = sample_catalog["category"]
    prov = sample_catalog["provider"]

    resp = auth_client.post(
        "/api/v1/admin/products",
        json={
            "provider_id": prov.id,
            "category_id": cat.id,
            "name": "Generic Custom Tool 2026",
            "customer_price": 100.00,
            "supplier_cost": 5.00,
            "currency": "EGP",
            "store_visible": True,
            "is_active": True,
        },
    )
    assert resp.status_code == 201
    new_prod_id = resp.json()["id"]

    draft = db.query(BroadcastDraft).filter(
        BroadcastDraft.product_id == new_prod_id,
        BroadcastDraft.status == "PENDING_APPROVAL",
    ).first()
    assert draft is not None
    assert draft.image_url is None


def test_price_drop_triggers_draft_and_coalesces(auth_client, db, sample_catalog):
    prod = sample_catalog["product"]

    # Lower price from 200.00 to 160.00 (20% off)
    resp = auth_client.patch(
        f"/api/v1/admin/pricing/products/{prod.id}",
        json={"override_price_egp": 160.00},
    )
    assert resp.status_code == 200

    draft = db.query(BroadcastDraft).filter(
        BroadcastDraft.product_id == prod.id,
        BroadcastDraft.status == "PENDING_APPROVAL",
    ).first()
    assert draft is not None
    assert draft.event_type == "PRICE_DROP"
    assert "200.00" in draft.message_text
    assert "160.00" in draft.message_text
    assert "20%" in draft.message_text  # (200-160)/200 = 20%

    # Event Coalescing: Drop price again to 130.00
    resp = auth_client.patch(
        f"/api/v1/admin/pricing/products/{prod.id}",
        json={"override_price_egp": 130.00},
    )
    assert resp.status_code == 200

    # There should still only be 1 pending draft for this product, updated in-place!
    pending_drafts = db.query(BroadcastDraft).filter(
        BroadcastDraft.product_id == prod.id,
        BroadcastDraft.status == "PENDING_APPROVAL",
    ).all()
    assert len(pending_drafts) == 1
    updated_draft = pending_drafts[0]
    assert updated_draft.id == draft.id
    assert "130.00" in updated_draft.message_text
    assert updated_draft.snapshot_data["new_price"] == "130.00"



def test_product_archival_supersedes_pending_drafts(auth_client, db, sample_catalog):
    prod = sample_catalog["product"]

    # Create a draft via service
    bds = BroadcastDraftService(db)
    draft = bds.on_product_created(prod)
    assert draft is not None
    assert draft.status == "PENDING_APPROVAL"

    # Archive the product
    resp = auth_client.delete(f"/api/v1/admin/products/{prod.id}")
    assert resp.status_code == 204

    db.refresh(draft)
    assert draft.status == "SUPERSEDED"


def test_draft_edit_preview_and_approval(auth_client, db, sample_catalog):
    prod = sample_catalog["product"]
    bds = BroadcastDraftService(db)
    draft = bds.on_product_created(prod)

    # 1. Edit draft
    resp = auth_client.patch(
        f"/api/v1/admin/broadcast/drafts/{draft.id}",
        json={
            "message_text": "<b>Flash Sale:</b> Netflix 1 Month is 50% OFF!",
            "button_text": "⚡ Grab Now",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["message_text"] == "<b>Flash Sale:</b> Netflix 1 Month is 50% OFF!"
    assert data["button_text"] == "⚡ Grab Now"

    # 2. Preview draft
    with patch("app.telegram.TelegramClient.send_message") as mock_send:
        mock_send.return_value = {"message_id": 100}
        resp = auth_client.post(f"/api/v1/admin/broadcast/drafts/{draft.id}/preview")
        assert resp.status_code == 200
        assert resp.json()["success"] is True
        mock_send.assert_called_once()

    # 3. Add users and approve
    user1 = User(telegram_user_id=101010, first_name="Cust 1")
    user2 = User(telegram_user_id=202020, first_name="Cust 2")
    db.add_all([user1, user2])
    db.commit()

    with patch("app.telegram.TelegramClient.send_message") as mock_send:
        mock_send.return_value = {"message_id": 101}
        resp = auth_client.post(f"/api/v1/admin/broadcast/drafts/{draft.id}/approve")
        assert resp.status_code == 200
        res = resp.json()
        assert res["success"] is True
        assert res["sent"] == 2
        assert mock_send.call_count == 2

    db.refresh(draft)
    assert draft.status == "SENT"
    assert draft.sent_stats["sent"] == 2


def test_draft_dismiss(auth_client, db, sample_catalog):
    prod = sample_catalog["product"]
    bds = BroadcastDraftService(db)
    draft = bds.on_product_created(prod)

    resp = auth_client.post(f"/api/v1/admin/broadcast/drafts/{draft.id}/dismiss")
    assert resp.status_code == 200
    assert resp.json()["status"] == "DISMISSED"

    db.refresh(draft)
    assert draft.status == "DISMISSED"


def test_draft_count_endpoint(auth_client, db, sample_catalog):
    resp = auth_client.get("/api/v1/admin/broadcast/drafts/count")
    assert resp.status_code == 200
    initial_count = resp.json()["pending_count"]

    prod = sample_catalog["product"]
    bds = BroadcastDraftService(db)
    bds.on_stock_replenished(prod)

    resp2 = auth_client.get("/api/v1/admin/broadcast/drafts/count")
    assert resp2.json()["pending_count"] == initial_count + 1


def test_product_fixed_broadcast_image_url(auth_client, db, sample_catalog):
    cat = sample_catalog["category"]
    prov = sample_catalog["provider"]

    # 1. Create product with fixed broadcast_image_url
    fixed_image = "https://cdn.example.com/netflix-promo.jpg"
    resp = auth_client.post(
        "/api/v1/admin/products",
        json={
            "provider_id": prov.id,
            "category_id": cat.id,
            "name": "Netflix Premium 4K",
            "customer_price": 300.00,
            "supplier_cost": 20.00,
            "currency": "EGP",
            "store_visible": True,
            "is_active": True,
            "broadcast_image_url": fixed_image,
        },
    )
    assert resp.status_code == 201
    prod_data = resp.json()
    assert prod_data["broadcast_image_url"] == fixed_image
    prod_id = prod_data["id"]

    # 2. Check draft automatically inherited the fixed image
    draft = db.query(BroadcastDraft).filter(
        BroadcastDraft.product_id == prod_id,
        BroadcastDraft.status == "PENDING_APPROVAL",
    ).first()
    assert draft is not None
    assert draft.image_url == fixed_image

    # 3. Update the fixed broadcast image on the product
    updated_image = "https://cdn.example.com/netflix-promo-v2.jpg"
    patch_resp = auth_client.patch(
        f"/api/v1/admin/products/{prod_id}",
        json={"broadcast_image_url": updated_image},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["broadcast_image_url"] == updated_image

    # 4. Check draft was refreshed and now has the updated image
    db.refresh(draft)
    assert draft.image_url == updated_image


def test_draft_edit_image_url_and_stringified_json_resilience(auth_client, db, sample_catalog):
    import json
    prod = sample_catalog["product"]
    bds = BroadcastDraftService(db)
    draft = bds.on_product_created(prod)

    # 1. Update image_url with normal dict
    new_img = "https://genuine-serenity-production.up.railway.app/uploads/new_gemini_pro.webp"
    resp = auth_client.patch(
        f"/api/v1/admin/broadcast/drafts/{draft.id}",
        json={"image_url": new_img, "message_text": "Updated Gemini copy"},
    )
    assert resp.status_code == 200
    assert resp.json()["image_url"] == new_img
    assert resp.json()["message_text"] == "Updated Gemini copy"

    # 2. Update with double-stringified JSON (simulating client-side double stringify)
    double_stringified = json.dumps({"image_url": "https://example.com/gemini_v3.webp"})
    resp2 = auth_client.patch(
        f"/api/v1/admin/broadcast/drafts/{draft.id}",
        content=json.dumps(double_stringified),
        headers={"Content-Type": "application/json"},
    )
    assert resp2.status_code == 200
    assert resp2.json()["image_url"] == "https://example.com/gemini_v3.webp"


def test_draft_includes_available_stock_amount(auth_client, db, sample_catalog):
    """Verify that broadcast drafts include the current available amount in message and live parity."""
    prod = sample_catalog["product"]
    # Set explicit stock override on product
    prod.product_metadata = {"stock_override": 17}
    db.commit()
    db.refresh(prod)

    bds = BroadcastDraftService(db)
    draft = bds.on_product_created(prod)

    assert draft is not None
    assert "Available:" in draft.message_text
    assert "17 in stock" in draft.message_text
    assert draft.snapshot_data["available_stock"] == 17

    # Query draft through admin API and check live parity contains live_stock
    resp = auth_client.get(f"/api/v1/admin/broadcast/drafts/{draft.id}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["live_parity"] is not None
    assert data["live_parity"]["live_stock"] == 17

    # Now change stock override to 25 and refresh draft
    prod.product_metadata = {"stock_override": 25}
    db.commit()
    db.refresh(prod)

    refresh_resp = auth_client.post(f"/api/v1/admin/broadcast/drafts/{draft.id}/refresh")
    assert refresh_resp.status_code == 200
    refreshed_data = refresh_resp.json()
    assert "25 in stock" in refreshed_data["message_text"]
    assert refreshed_data["live_parity"]["live_stock"] == 25


def test_refresh_all_pending_broadcast_drafts(auth_client, db, sample_catalog):
    """Verify the bulk refresh endpoint synchronizes all pending drafts."""
    prod = sample_catalog["product"]
    prod.product_metadata = {"stock_override": 42}
    db.commit()

    bds = BroadcastDraftService(db)
    draft = bds.on_product_created(prod)
    assert draft is not None

    resp = auth_client.post("/api/v1/admin/broadcast/drafts/refresh-all")
    assert resp.status_code == 200
    assert resp.json()["refreshed_count"] >= 1

    db.refresh(draft)
    assert "42 in stock" in draft.message_text
    assert draft.snapshot_data["available_stock"] == 42



