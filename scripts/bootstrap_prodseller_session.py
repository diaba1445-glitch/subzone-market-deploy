"""Safe One-Time Interactive Bootstrap for ProdSeller Telegram StringSession.

Usage:
    python scripts/bootstrap_prodseller_session.py

Requirements:
    - TELEGRAM_API_ID and TELEGRAM_API_HASH (from https://my.telegram.org/apps)
      either configured in .env or entered interactively.
    - An active Telegram phone number capable of receiving the verification code.
    - Interactive terminal (for entering verification code and optional 2FA password).

SECURITY:
    - The resulting StringSession provides full user access to the Telegram account.
    - NEVER commit the generated session string to Git.
    - NEVER log the session string.
    - Stored ONLY in container environment variables or local uncommitted .env.
"""
from __future__ import annotations

import asyncio
import getpass
import os
import sys

# Silence noisy logs during bootstrap
import logging
logging.basicConfig(level=logging.WARNING)

# Ensure app can be imported
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.config import get_settings


async def main() -> None:
    print("=" * 70)
    print(" ProdSeller Telegram User Client — StringSession Bootstrap")
    print("=" * 70)
    print("\nThis script performs a ONE-TIME interactive login to generate")
    print("a Telethon StringSession for the ProdSeller automation user account.\n")

    settings = get_settings()

    # 1. API ID & HASH
    api_id = settings.telegram_api_id
    api_hash = settings.telegram_api_hash

    if not api_id:
        val = input("Enter TELEGRAM_API_ID: ").strip()
        if not val.isdigit():
            print("ERROR: TELEGRAM_API_ID must be a numeric integer.")
            sys.exit(1)
        api_id = int(val)

    if not api_hash:
        api_hash = input("Enter TELEGRAM_API_HASH: ").strip()
        if not api_hash:
            print("ERROR: TELEGRAM_API_HASH cannot be empty.")
            sys.exit(1)

    from telethon import TelegramClient
    from telethon.errors import SessionPasswordNeededError
    from telethon.sessions import StringSession

    print("\nConnecting to Telegram MTProto...")
    client = TelegramClient(StringSession(), int(api_id), api_hash)
    await client.connect()

    if await client.is_user_authorized():
        print("Client is already authorized.")
        session_str = client.session.save()
    else:
        phone = input("\nEnter your phone number with country code (e.g. +1234567890): ").strip()
        if not phone:
            print("ERROR: Phone number cannot be empty.")
            sys.exit(1)

        print(f"Sending login code request to {phone}...")
        sent = await client.send_code_request(phone)

        code = input("Enter the Telegram verification code received: ").strip()
        try:
            await client.sign_in(phone, code, phone_code_hash=sent.phone_code_hash)
        except SessionPasswordNeededError:
            print("Two-step verification (2FA) is enabled on this account.")
            pwd = getpass.getpass("Enter your Telegram 2FA cloud password: ")
            await client.sign_in(password=pwd)

        session_str = client.session.save()

    me = await client.get_me()
    username = getattr(me, "username", None)
    user_id = getattr(me, "id", None)
    await client.disconnect()

    print("\n" + "=" * 70)
    print(" AUTHENTICATION SUCCESSFUL!")
    print("=" * 70)
    print(f"Logged in as: {getattr(me, 'first_name', '')} (@{username or 'no_username'}, ID: {user_id})")
    print("\nGenerated Telethon StringSession:\n")
    print("-" * 70)
    print(session_str)
    print("-" * 70)
    print("\nINSTRUCTIONS:")
    print("1. Copy the StringSession above.")
    print("2. Set it in your .env or production environment as:")
    print(f"   PRODSELLER_TELEGRAM_SESSION={session_str[:10]}...[keep secret]...")
    print("3. Also ensure the following are configured in .env:")
    print(f"   TELEGRAM_API_ID={api_id}")
    print(f"   TELEGRAM_API_HASH={api_hash}")
    print("   PRODSELLER_TELEGRAM_BOT_USERNAME=<bot_username>")
    print("\nCRITICAL SECURITY REMINDER:")
    print("- NEVER commit .env or this StringSession to Git!")
    print("- The StringSession behaves like a password to this Telegram account.\n")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nBootstrap cancelled by user.")
        sys.exit(130)
    except Exception as exc:
        print(f"\nERROR: Bootstrap failed: {exc}")
        sys.exit(1)
