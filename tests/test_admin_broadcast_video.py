"""tests/test_admin_broadcast_video.py

Video attachment support for the manual broadcast composer (preview + mass send).
"""
from __future__ import annotations

import io
from unittest.mock import patch

from app.config import get_settings
from app.main import app
from app.models import User
from app.telegram import TelegramApiError

# Reuse fixtures (test_admin, auth_client) from the sibling broadcast test module.
from tests.test_admin_broadcast import auth_client, test_admin  # noqa: F401

MP4_BYTES = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64


def _mp4(name: str = "promo.mp4", ctype: str = "video/mp4", content: bytes = MP4_BYTES):
    return {"video": (name, io.BytesIO(content), ctype)}


def test_preview_with_video_upload_sends_video(auth_client, db):
    with patch("app.telegram.TelegramClient.send_video") as mock_video, patch(
        "app.telegram.TelegramClient.send_photo"
    ) as mock_photo:
        mock_video.return_value = {"message_id": 1}
        resp = auth_client.post(
            "/api/v1/admin/broadcast/preview",
            data={"message": "Watch this"},
            files=_mp4(),
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["has_video"] is True
    assert body["has_image"] is False
    mock_video.assert_called_once()
    mock_photo.assert_not_called()


def test_preview_with_video_url(auth_client, db):
    with patch("app.telegram.TelegramClient.send_video") as mock_video:
        mock_video.return_value = {"message_id": 1}
        resp = auth_client.post(
            "/api/v1/admin/broadcast/preview",
            data={"message": "Clip", "video_url": "https://cdn.example.com/clip.mp4"},
        )
    assert resp.status_code == 200
    assert resp.json()["has_video"] is True
    assert mock_video.call_args.kwargs["video"] == "https://cdn.example.com/clip.mp4"


def test_preview_video_failure_is_reported_not_text_fallback(auth_client, db):
    with patch(
        "app.telegram.TelegramClient.send_video",
        side_effect=TelegramApiError("Telegram API rejected sendVideo: http=400 code=400 desc='wrong type'"),
    ), patch("app.telegram.TelegramClient.send_message") as mock_text:
        resp = auth_client.post(
            "/api/v1/admin/broadcast/preview",
            data={"message": "Clip", "video_url": "https://cdn.example.com/clip.mp4"},
        )
    assert resp.status_code == 502
    mock_text.assert_not_called()


def test_video_rejects_non_mp4(auth_client, db):
    resp = auth_client.post(
        "/api/v1/admin/broadcast/preview",
        data={"message": "x"},
        files=_mp4("evil.mp4", "video/mp4", b"not-a-video-at-all"),
    )
    assert resp.status_code == 400
    resp = auth_client.post(
        "/api/v1/admin/broadcast/preview",
        data={"message": "x"},
        files=_mp4("clip.avi", "video/x-msvideo"),
    )
    assert resp.status_code == 400


def test_video_rejects_http_url_and_both_sources(auth_client, db):
    resp = auth_client.post(
        "/api/v1/admin/broadcast/preview",
        data={"message": "x", "video_url": "http://insecure.example.com/a.mp4"},
    )
    assert resp.status_code == 400
    resp = auth_client.post(
        "/api/v1/admin/broadcast/preview",
        data={"message": "x", "video_url": "https://cdn.example.com/a.mp4"},
        files=_mp4(),
    )
    assert resp.status_code == 400


def test_video_and_image_are_mutually_exclusive(auth_client, db):
    resp = auth_client.post(
        "/api/v1/admin/broadcast/preview",
        data={"message": "x", "image_url": "https://cdn.example.com/a.jpg"},
        files=_mp4(),
    )
    assert resp.status_code == 400


def test_video_caption_too_long_rejected(auth_client, db):
    resp = auth_client.post(
        "/api/v1/admin/broadcast/preview",
        data={"message": "a" * 1025, "video_url": "https://cdn.example.com/a.mp4"},
    )
    assert resp.status_code == 400
    # HTML tags do not count towards the caption limit
    with patch("app.telegram.TelegramClient.send_video", return_value={"message_id": 1}):
        resp = auth_client.post(
            "/api/v1/admin/broadcast/preview",
            data={"message": "<b>" + "a" * 1000 + "</b>", "video_url": "https://cdn.example.com/a.mp4"},
        )
    assert resp.status_code == 200


def test_video_size_limit_enforced(auth_client, db):
    settings = get_settings()
    original = settings.broadcast_video_max_bytes
    settings.broadcast_video_max_bytes = 32
    try:
        resp = auth_client.post(
            "/api/v1/admin/broadcast/preview",
            data={"message": "x"},
            files=_mp4(),  # 76 bytes > 32
        )
    finally:
        settings.broadcast_video_max_bytes = original
    assert resp.status_code == 413


def test_mass_broadcast_video_preflight_then_reuses_file_id(auth_client, db):
    db.add_all([User(telegram_user_id=111, first_name="A"), User(telegram_user_id=222, first_name="B")])
    db.commit()

    sent_videos: list[tuple[int, object]] = []

    def fake_send_video(self, telegram_user_id, video, caption=None, reply_markup=None):
        sent_videos.append((telegram_user_id, video))
        return {"message_id": 9, "video": {"file_id": "FILE_ID_123"}}

    with patch("app.telegram.TelegramClient.send_video", fake_send_video), patch(
        "app.admin.broadcast.asyncio.sleep", return_value=None
    ):
        resp = auth_client.post(
            "/api/v1/admin/broadcast",
            data={"message": "Big news"},
            files=_mp4(),
        )
    assert resp.status_code == 200
    data = resp.json()
    assert data["has_video"] is True
    assert data["failed"] == 0
    # First call = admin preflight with the real bytes; later calls = customers with the reusable file_id
    assert sent_videos[0][0] == 777777777
    assert isinstance(sent_videos[0][1], bytes)
    customer_calls = sent_videos[1:]
    assert {uid for uid, _ in customer_calls} >= {111, 222}
    assert all(v == "FILE_ID_123" for _, v in customer_calls)


def test_mass_broadcast_video_preflight_failure_messages_nobody(auth_client, db):
    db.add_all([User(telegram_user_id=111, first_name="A"), User(telegram_user_id=222, first_name="B")])
    db.commit()

    with patch(
        "app.telegram.TelegramClient.send_video",
        side_effect=TelegramApiError("Telegram API rejected sendVideo: http=400 code=400 desc='file is too big'"),
    ) as mock_video, patch("app.telegram.TelegramClient.send_message") as mock_text:
        resp = auth_client.post(
            "/api/v1/admin/broadcast",
            data={"message": "Big news", "video_url": "https://cdn.example.com/a.mp4"},
        )
    assert resp.status_code == 502
    assert "no customers were messaged" in resp.json()["detail"]
    assert mock_video.call_count == 1  # only the admin preflight
    mock_text.assert_not_called()

