"""Safe Manual Smoke Test for ProdSeller Telegram Deposit Automation.

Usage:
    # Default: stops at WAITING_FOR_AMOUNT immediately after extracting masked UID (NO AMOUNT SENT)
    python scripts/smoke_test_prodseller_telegram.py

    # Optional: submit harmless test amount (e.g. 0.1) and stop at transaction ID prompt
    python scripts/smoke_test_prodseller_telegram.py --amount 0.1

    # Optional override bot username if not yet in .env:
    python scripts/smoke_test_prodseller_telegram.py --bot-username ProdSellerBot

CRITICAL SAFETY INVARIANTS:
    - NEVER sends any Binance transaction.
    - NEVER submits any Binance Order ID or TxHash.
    - NO MONEY MOVEMENT.
    - Stops safely and cancels or resets the deposit conversation.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys

# Ensure app is importable
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.integrations.prodseller_telegram import (
    ProdSellerConversationState,
    ProdSellerTelegramClient,
    mask_uid,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Safe Manual Smoke Test for ProdSeller Telegram Deposit Flow (NO MONEY MOVEMENT)"
    )
    parser.add_argument(
        "--amount",
        type=str,
        default=None,
        help="Optional test deposit amount in USDT (e.g. 0.1). If omitted, stops BEFORE sending any amount.",
    )
    parser.add_argument(
        "--bot-username",
        type=str,
        default=None,
        help="Target ProdSeller bot username (overrides PRODSELLER_TELEGRAM_BOT_USERNAME from .env).",
    )
    parser.add_argument(
        "--no-cancel",
        action="store_true",
        help="Do not click Cancel at the end of the test (leaves conversation in current state).",
    )
    return parser.parse_args()


async def run_smoke_test(args: argparse.Namespace) -> None:
    print("=" * 70)
    print(" PRODSELLER TELEGRAM DEPOSIT AUTOMATION — SAFE MANUAL SMOKE TEST")
    print(" PHASE 1: NO MONEY MOVEMENT — NO BINANCE PAYOUTS — NO ORDER ID")
    print("=" * 70)

    client = ProdSellerTelegramClient(bot_username=args.bot_username)

    try:
        print("\n1. Validating configuration...")
        client.validate_configuration()
        print("   Configuration validated successfully.")
    except Exception as exc:
        print(f"\nCONFIGURATION ERROR: {exc}")
        print("\nPlease ensure TELEGRAM_API_ID, TELEGRAM_API_HASH, PRODSELLER_TELEGRAM_SESSION,")
        print("and PRODSELLER_TELEGRAM_BOT_USERNAME are set in your .env or passed via CLI.")
        sys.exit(1)

    print(f"\n2. Connecting to Telegram MTProto and resolving @{client.bot_username}...")
    await client.connect()
    print("   Connected and bot entity resolved.")

    print("\n3. Starting deposit conversation with ProdSeller...")
    print("   Navigating: /start -> Deposit -> Binance Pay...")
    ctx = await client.start_deposit()

    print("\n" + "-" * 70)
    print(" DYNAMIC BINANCE PAY UID EXTRACTED SUCCESSFULLY:")
    print(f" Masked UID: {mask_uid(ctx.binance_uid)}")
    print(f" State     : {ctx.state.value}")
    print("-" * 70)

    if args.amount is None:
        print("\n[DEFAULT MODE] Stopping safely before submitting any amount.")
        print("The dynamic Binance UID was extracted without moving any money or sending an amount.")
    else:
        test_amount = args.amount.strip()
        print(f"\n[AMOUNT MODE] Explicit test amount requested: {test_amount} USDT")
        confirm = input(f"Submit test amount of {test_amount} USDT to ProdSeller? (y/N): ").strip().lower()
        if confirm != "y":
            print("Amount submission aborted by operator.")
        else:
            print(f"\n4. Submitting amount {test_amount} to ProdSeller...")
            ctx = await client.submit_amount(test_amount)

            print("\n" + "-" * 70)
            print(" TRANSACTION-ID PROMPT DETECTED SUCCESSFULLY:")
            print(f" Masked UID: {mask_uid(ctx.binance_uid)}")
            print(f" Amount    : {ctx.amount_usdt} USDT")
            print(f" State     : {ctx.state.value}")
            print("-" * 70)
            print("\nSAFE STOPPING POINT REACHED:")
            print("- ProdSeller is waiting for the transaction ID.")
            print("- NO transaction ID was sent.")
            print("- NO Binance payout was executed.")

    if not args.no_cancel:
        print("\n5. Cleaning up conversation (clicking Cancel on ProdSeller)...")
        await client.cancel_deposit()
        print("   Deposit conversation cancelled cleanly.")

    await client.disconnect()
    print("\n" + "=" * 70)
    print(" SMOKE TEST COMPLETED SAFELY — ALL INVARIANTS PRESERVED.")
    print("=" * 70)


def main() -> None:
    args = parse_args()
    try:
        asyncio.run(run_smoke_test(args))
    except KeyboardInterrupt:
        print("\nSmoke test interrupted by operator.")
        sys.exit(130)
    except Exception as exc:
        print(f"\nSMOKE TEST FAILED: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
