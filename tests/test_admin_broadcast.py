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
