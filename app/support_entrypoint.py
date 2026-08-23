"""Support Bot standalone entrypoint.

Usage:
    python -m app.support_entrypoint

This runs ONLY the Support Bot — no FastAPI, no Store Bot, no periodic jobs.
The Store Bot must be run separately (via uvicorn app.main:app).

IMPORTANT: Do NOT start this process AND the FastAPI app with SUPPORT_ENABLED=true
           at the same time on the same token.  Running two long-polling workers
           against one Telegram bot token causes update conflicts.
"""

from __future__ import annotations

import asyncio
import logging
import signal
import sys

from .config import get_settings
from .logging_config import configure_logging
from .support_bot import SupportApiError, SupportPollingWorker


async def _run() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)

    log = logging.getLogger(__name__)

    if not settings.support_enabled:
        log.info("support_bot_disabled: SUPPORT_ENABLED=false — exiting")
        return

    if not settings.support_bot_token:
        log.error("support_bot_token_missing: SUPPORT_BOT_TOKEN is not set — cannot start Support Bot")
        sys.exit(1)

    if not settings.support_chat_id:
        log.error("support_chat_id_missing: SUPPORT_CHAT_ID is not set — cannot start Support Bot")
        sys.exit(1)

    log.info("support_bot_starting")

    try:
        worker = SupportPollingWorker(settings)
    except SupportApiError as exc:
        log.error("support_bot_init_failed: %s", exc)
        sys.exit(1)

    loop = asyncio.get_running_loop()

    def _shutdown(sig_name: str) -> None:
        log.info("support_bot_shutdown_signal: signal=%s", sig_name)
        asyncio.create_task(worker.stop())

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _shutdown, sig.name)
        except (OSError, NotImplementedError):
            # Windows does not support add_signal_handler for all signals
            pass

    try:
        await worker.run()
    except asyncio.CancelledError:
        pass
    finally:
        log.info("support_bot_stopped")


def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()
