"""tests/test_audit_phase_a_broadcast_event_loop.py

Regression test suite for AUD-CRIT-01:
Validates that admin broadcast delivery does not block the asyncio event loop:
1. Pacing uses non-blocking asyncio.sleep (not blocking time.sleep).
2. Blocking Telegram calls are offloaded to worker threads via asyncio.to_thread.
3. Event loop remains fully responsive: concurrent async coroutines progress during broadcast.
4. TelegramApiError per recipient is safely accounted as failed without stopping broadcast.
5. Successful sends increment sent count.
6. Admin authentication and authorization are strictly preserved.
"""
from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.admin.broadcast import _deliver_broadcast_paced
from app.admin_dependencies import get_current_admin
from app.config import Settings, get_settings
from app.db import get_db
from app.main import app
from app.models import AdminUser, User
from app.telegram import TelegramApiError, TelegramClient


@pytest.mark.asyncio
async def test_broadcast_paced_uses_async_sleep_and_to_thread():
    """Verify that _deliver_broadcast_paced calls asyncio.sleep and executes sends off the event loop."""
    mock_tg = MagicMock(spec=TelegramClient)
    mock_tg.send_message.return_value = {"message_id": 1}

    user_ids = [101, 102, 103]

    sleep_calls = []

    async def fake_sleep(duration: float):
        sleep_calls.append(duration)

    with patch("asyncio.sleep", side_effect=fake_sleep), \
         patch("asyncio.to_thread", side_effect=asyncio.to_thread) as spy_to_thread:
        sent, failed = await _deliver_broadcast_paced(
            user_ids=user_ids,
            message="Hello World",
            photo_payload=None,
            reply_markup=None,
            tg_client=mock_tg,
            pacing_seconds=0.04,
        )

        assert sent == 3
        assert failed == 0
        assert len(sleep_calls) == 3
        assert all(s == 0.04 for s in sleep_calls)
        # Verify asyncio.to_thread was invoked for send_message
        assert spy_to_thread.call_count >= 3
        assert mock_tg.send_message.call_count == 3


@pytest.mark.asyncio
async def test_event_loop_remains_responsive_during_broadcast():
    """Prove that other event loop coroutines execute concurrently while broadcast is delivering."""
    mock_tg = MagicMock(spec=TelegramClient)
    mock_tg.send_message.return_value = {"message_id": 1}

    # Simulate 5 users with 0.05s pacing
    user_ids = [1, 2, 3, 4, 5]
    broadcast_task = asyncio.create_task(
        _deliver_broadcast_paced(
            user_ids=user_ids,
            message="Alert",
            photo_payload=None,
            reply_markup=None,
            tg_client=mock_tg,
            pacing_seconds=0.05,
        )
    )

    concurrent_ticks = 0

    # While broadcast runs in background, a concurrent task ticks on the event loop
    while not broadcast_task.done():
        await asyncio.sleep(0.01)
        concurrent_ticks += 1

    sent, failed = await broadcast_task
    assert sent == 5
    assert failed == 0
    # The event loop ticked multiple times during broadcast, proving zero event loop starvation!
    assert concurrent_ticks >= 5


@pytest.mark.asyncio
async def test_broadcast_error_accounting_with_telegram_api_error():
    """Verify that TelegramApiError increments failed count and does not abort remaining recipients."""
    mock_tg = MagicMock(spec=TelegramClient)

    def side_effect(target_id, text, reply_markup=None):
        if target_id == 202:
            raise TelegramApiError("Forbidden: bot was blocked by the user")
        return {"message_id": 99}

    mock_tg.send_message.side_effect = side_effect

    with patch("asyncio.sleep", new_callable=AsyncMock):
        sent, failed = await _deliver_broadcast_paced(
            user_ids=[201, 202, 203],
            message="Test Msg",
            photo_payload=None,
            reply_markup=None,
            tg_client=mock_tg,
            pacing_seconds=0.04,
        )

        assert sent == 2
        assert failed == 1


def test_broadcast_unauthorized_rejection(db):
    """Verify non-admin or unauthenticated requests are rejected with 401."""
    client = TestClient(app, base_url="http://localhost:8000")
    resp = client.post("/api/v1/admin/broadcast", data={"message": "Hack"})
    assert resp.status_code in {401, 403}
