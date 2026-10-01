"""Safe Dry-Run CLI for ProdSeller Funding Orchestration (Phase 2).

Usage:
    python scripts/dry_run_prodseller_funding.py --amount 1.5

CRITICAL SAFETY INVARIANTS:
    - NEVER sends any Binance transaction.
    - NEVER moves any real money.
    - Pure simulation / preflight validation.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from decimal import Decimal

# Ensure app is importable
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.config import get_settings
from app.db import SessionLocal
from app.services.funding.prodseller_funding import execute_controlled_live_test


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Safe Dry-Run CLI for ProdSeller Controlled Live Funding Test (NO MONEY MOVED)"
    )
    parser.add_argument(
        "--amount",
        type=str,
        default="1.50",
        help="Simulated deposit amount in USDT (default: 1.50).",
    )
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    amount = Decimal(args.amount)
    settings = get_settings()

    print("\n" + "=" * 65)
    print("  PRODSELLER CONTROLLED LIVE FUNDING TEST — DRY RUN (PHASE 3)")
    print("=" * 65)
    print(f"Intended amount: {amount} USDT")
    print(f"Max Controlled Test Limit: {getattr(settings, 'prodseller_live_test_max_usdt', '2.00')} USDT")
    print(f"Binance Payout Enabled: {settings.binance_payout_enabled} (MUST BE False)")
    print("Customer Checkout Integration: STRICTLY NONE (Zero customer wiring)")
    print("Automatic JIT Triggering: DISABLED")

    db = SessionLocal()
    try:
        res, funding_ref = await execute_controlled_live_test(
            db=db,
            settings=settings,
            admin_id=1,
            amount_usdt=amount,
            confirmation="FUND_PRODSELLER",
            dry_run=True,
        )
    finally:
        db.close()

    print("\nDRY RUN RESULT:")
    print(f"  Funding Reference:     {funding_ref}")
    print(f"  Outcome:               {res.outcome.value}")
    print(f"  Mode:                  {res.details.get('mode')}")
    print(f"  Provider:              {res.details.get('provider')}")
    print(f"  Amount USDT:           {res.details.get('amount_usdt')}")
    print(f"  Masked Dynamic UID:    {res.details.get('masked_uid')}")
    print(f"  Receiver Type:         {res.details.get('payout_receiver_type')}")
    print(f"  Currency:              {res.details.get('payout_currency')}")
    print(f"  Simulated Order ID:    {res.details.get('simulated_binance_order_id')}")
    print(f"  Intended Telegram Tx:  {res.details.get('intended_telegram_submission')}")
    print(f"\nIntended Execution Flow:\n  {res.details.get('intended_flow')}")
    print("\n" + "=" * 65)
    print("  CONFIRMATION: DRY RUN COMPLETE — ZERO MONEY WAS MOVED")
    print("=" * 65 + "\n")


if __name__ == "__main__":
    asyncio.run(main())
