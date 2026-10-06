"""tests/test_admin_broadcast.py

Tests for Admin Broadcast API endpoints with text, image attachment, and preview.
"""
from __future__ import annotations

import io
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.admin_dependencies import get_current_admin
from app.db import get_db
from app.main import app
from app.models import AdminUser, User


@pytest.fixture()
def test_admin(db) -> AdminUser:
    admin = AdminUser(
        username="broadcast_admin",
        password_hash="mock_hash",
        telegram_user_id=777777777,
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


def test_broadcast_stats(auth_client, db):
    user1 = User(telegram_user_id=111, first_name="User 1")
    user2 = User(telegram_user_id=222, first_name="User 2")
    db.add_all([user1, user2])
    db.commit()

    resp = auth_client.get("/api/v1/admin/broadcast/stats")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total_registered_users"] >= 2
    assert "recent_broadcasts" in data


def test_broadcast_preview_text(auth_client, db):
    with patch("app.telegram.TelegramClient.send_message") as mock_send:
        mock_send.return_value = {"message_id": 1}

        resp = auth_client.post(
            "/api/v1/admin/broadcast/preview",
            data={"message": "<b>Special Sale!</b> 50% off all items today only!"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        assert data["preview_sent_to"] == 777777777
        assert data["has_image"] is False
        mock_send.assert_called_once()


def test_broadcast_preview_with_image_upload(auth_client, db):
    fake_image = io.BytesIO(b"fake-image-bytes")

    with patch("app.telegram.TelegramClient.send_photo") as mock_send_photo:
        mock_send_photo.return_value = {"message_id": 2}

        resp = auth_client.post(
            "/api/v1/admin/broadcast/preview",
            data={"message": "Check out our new products!"},
            files={"image": ("banner.jpg", fake_image, "image/jpeg")},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        assert data["has_image"] is True
        mock_send_photo.assert_called_once()


def test_send_broadcast_to_all(auth_client, db):
    user1 = User(telegram_user_id=111, first_name="User 1")
    user2 = User(telegram_user_id=222, first_name="User 2")
    db.add_all([user1, user2])
    db.commit()

    with patch("app.telegram.TelegramClient.send_photo") as mock_photo:
        mock_photo.return_value = {"message_id": 3}

        fake_image = io.BytesIO(b"test-image-content")

        resp = auth_client.post(
            "/api/v1/admin/broadcast",
            data={
                "message": "Big Announcement!",
                "button_text": "Open Store",
                "button_url": "https://t.me/SubZoneStoreBot?start=store",
            },
            files={"image": ("announce.png", fake_image, "image/png")},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        assert data["total_users"] >= 2
        assert data["sent"] >= 2
        assert data["failed"] == 0
        assert data["has_image"] is True
        assert mock_photo.call_count >= 2


def test_broadcast_preview_photo_failure_fallback_to_text(auth_client, db):
    with patch("app.telegram.TelegramClient.send_photo") as mock_photo, \
         patch("app.telegram.TelegramClient.send_message") as mock_send:
        from app.telegram import TelegramApiError
        mock_photo.side_effect = TelegramApiError("Telegram rejected image URL (failed to get HTTP URL content)")
        mock_send.return_value = {"message_id": 99}

        resp = auth_client.post(
            "/api/v1/admin/broadcast/preview",
            data={
                "message": "Special announcement",
                "image_url": "https://example.com/missing-image.webp",
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        assert data["has_image"] is False
        assert data["warning"] is not None
        assert "404" in data["warning"] or "unreachable" in data["warning"]
        mock_send.assert_called_once()
        sent_text = mock_send.call_args[1]["text"]
        assert sent_text == "Special announcement"


def test_draft_preview_photo_failure_fallback_to_text(auth_client, db):
    from app.models import BroadcastDraft
    draft = BroadcastDraft(
        event_type="PRICE_DROP",
        message_text="Flash Sale: 50% Off!",
        image_url="https://genuine-serenity-production.up.railway.app/uploads/missing.webp",
        status="PENDING_APPROVAL",
    )
    db.add(draft)
    db.commit()
    db.refresh(draft)

    with patch("app.telegram.TelegramClient.send_photo") as mock_photo, \
         patch("app.telegram.TelegramClient.send_message") as mock_send:
        from app.telegram import TelegramApiError
        mock_photo.side_effect = TelegramApiError("Telegram rejected image URL: 400 Bad Request: failed to get HTTP URL content")
        mock_send.return_value = {"message_id": 100}

        resp = auth_client.post(f"/api/v1/admin/broadcast/drafts/{draft.id}/preview")
        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        assert data["has_image"] is False
        assert data["warning"] is not None
        mock_send.assert_called_once()
        sent_text = mock_send.call_args[1]["text"]
        assert sent_text == "Flash Sale: 50% Off!"


def test_mass_broadcast_photo_failure_falls_back_to_text(auth_client, db):
    user1 = User(telegram_user_id=8881, first_name="User 1")
    user2 = User(telegram_user_id=8882, first_name="User 2")
    db.add_all([user1, user2])
    db.commit()

    with patch("app.telegram.TelegramClient.send_photo") as mock_photo, \
         patch("app.telegram.TelegramClient.send_message") as mock_send:
        from app.telegram import TelegramApiError
        mock_photo.side_effect = TelegramApiError("failed to get HTTP URL content")
        mock_send.return_value = {"message_id": 200}

        resp = auth_client.post(
            "/api/v1/admin/broadcast",
            data={
                "message": "Mass alert",
                "image_url": "https://example.com/broken.webp",
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        assert data["sent"] >= 2
        assert data["failed"] == 0
        # Should have fallen back to send_message for users
        assert mock_send.call_count >= 2


def test_draft_preview_with_railway_upload_url_delivers_photo_cleanly(auth_client, db):
    from app.models import BroadcastDraft
    draft = BroadcastDraft(
        event_type="PRICE_DROP",
        message_text="Flash Sale: 50% Off!",
        image_url="https://genuine-serenity-production.up.railway.app/uploads/855b9849bdc84e2595e1a9528d4845e5.webp",
        status="PENDING_APPROVAL",
    )
    db.add(draft)
    db.commit()
    db.refresh(draft)

    with patch("app.telegram.TelegramClient.send_photo") as mock_photo:
        mock_photo.return_value = {"message_id": 777}

        resp = auth_client.post(f"/api/v1/admin/broadcast/drafts/{draft.id}/preview")
        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        assert data["has_image"] is True
        assert data["warning"] is None
        mock_photo.assert_called_once()


def test_broadcast_web_app_button_markup(auth_client, db):
    """Test that HTTPS button URLs render as web_app buttons opening Mini App directly."""
    with patch("app.telegram.TelegramClient.send_message") as mock_send:
        mock_send.return_value = {"message_id": 888}

        resp = auth_client.post(
            "/api/v1/admin/broadcast/preview",
            data={
                "message": "Check our product",
                "button_text": "🔥 Order Now",
                "button_url": "https://genuine-serenity-production.up.railway.app/market?product_id=14",
            },
        )
        assert resp.status_code == 200
        mock_send.assert_called_once()
        markup = mock_send.call_args[1]["reply_markup"]
        assert "inline_keyboard" in markup
        btn = markup["inline_keyboard"][0][0]
        assert btn["text"] == "🔥 Order Now"
        assert "web_app" in btn
        assert btn["web_app"]["url"] == "https://genuine-serenity-production.up.railway.app/market?product_id=14"


def test_broadcast_legacy_tme_button_upgrades_to_miniapp(auth_client, db):
    """Test that t.me/?start=prod_X links automatically upgrade to direct Mini App web_app buttons."""
    with patch("app.telegram.TelegramClient.send_message") as mock_send:
        mock_send.return_value = {"message_id": 889}

        resp = auth_client.post(
            "/api/v1/admin/broadcast/preview",
            data={
                "message": "Legacy deal link",
                "button_text": "🛒 Buy Item",
                "button_url": "https://t.me/SubZoneStoreBot?start=prod_42",
            },
        )
        assert resp.status_code == 200
        mock_send.assert_called_once()
        markup = mock_send.call_args[1]["reply_markup"]
        btn = markup["inline_keyboard"][0][0]
        assert btn["text"] == "🛒 Buy Item"
        # If Mini App URL is configured in settings, it upgrades to web_app
        from app.config import get_settings
        miniapp_url = get_settings().get_effective_miniapp_url()
        if miniapp_url:
            assert "web_app" in btn
            assert f"product_id=42" in btn["web_app"]["url"]


def test_broadcast_referral_button_upgrades_to_miniapp_web_app(auth_client, db):
    """Test that t.me/?start=referral links automatically upgrade to direct Mini App web_app buttons."""
    with patch("app.telegram.TelegramClient.send_message") as mock_send:
        mock_send.return_value = {"message_id": 890}

        resp = auth_client.post(
            "/api/v1/admin/broadcast/preview",
            data={
                "message": "Referral sprint announcement",
                "button_text": "👥 دعوة الأصدقاء",
                "button_url": "https://t.me/SubZoneStoreBot?start=referral",
            },
        )
        assert resp.status_code == 200
        mock_send.assert_called_once()
        markup = mock_send.call_args[1]["reply_markup"]
        btn = markup["inline_keyboard"][0][0]
        assert btn["text"] == "👥 دعوة الأصدقاء"
        assert "web_app" in btn
        assert "tab=referral" in btn["web_app"]["url"]


def test_broadcast_get_button_destinations(auth_client, db):
    resp = auth_client.get("/api/v1/admin/broadcast/destinations")
    assert resp.status_code == 200
    data = resp.json()
    assert "bot_username" in data
    assert "destinations" in data
    assert len(data["destinations"]) >= 10
    dest_map = {d["id"]: d["url"] for d in data["destinations"]}
    assert "store" in dest_map
    assert "orders" in dest_map
    assert "wallet" in dest_map
    assert "giveaways" in dest_map
    assert "support" in dest_map
    assert "referral" in dest_map

    # Ensure destinations point to Mini App URLs
    if data["miniapp_url"]:
        assert "/account?tab=referral" in dest_map["referral"]
        assert "/wallet" in dest_map["wallet"]
        assert "/orders" in dest_map["orders"]




