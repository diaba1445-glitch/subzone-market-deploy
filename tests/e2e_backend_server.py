"""tests/e2e_backend_server.py

Dedicated test backend server for Phase 8 Playwright E2E testing.
Runs FastAPI on port 8009 backed by an isolated SQLite test database.
"""
from __future__ import annotations

import os
import sys
from decimal import Decimal
from datetime import datetime, timezone, timedelta

# Ensure project root is in sys.path
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# Set test environment variables before importing app
os.environ["DATABASE_URL"] = "sqlite:///e2e_test.db"
os.environ["AUTO_CREATE_TABLES"] = "true"
os.environ["TELEGRAM_BOT_TOKEN"] = ""
os.environ["TELEGRAM_MINIAPP_JWT_SECRET"] = "test_e2e_secret"
os.environ["RATE_LIMIT_ENABLED"] = "false"
os.environ["LOG_LEVEL"] = "WARNING"

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select, delete

from app.config import get_settings
from app.db import Base, engine, SessionLocal, create_all_tables
from app.models import (
    User,
    UserWallet,
    CustomerTicketBalance,
    LuckEvent,
    WithdrawalRequest,
    WalletTransaction,
)
from app.main import app, public_rate_limiter, admin_api_rate_limiter, login_rate_limiter
from app.services.customer_auth import create_customer_session_token
import app.telegram as telegram_mod
import app.customer_api as customer_api_mod
import app.support_bot as support_bot_mod

# For local E2E automated test runs, expand rate limits to avoid throttling test suite
public_rate_limiter.limit = 1000000
admin_api_rate_limiter.limit = 1000000
login_rate_limiter.limit = 1000000
customer_api_mod.luck_play_rate_limiter.limit = 1000000

def mock_call_api(method: str, payload: dict | None = None, timeout: float = 10.0) -> dict:
    return {"ok": True, "result": {"message_id": 99999}}

telegram_mod._call_api = mock_call_api
support_bot_mod.SupportTelegramClient._call = lambda self, method, payload=None: {"ok": True, "result": {"message_id": 99999}}

TEST_CUSTOMER_TG_ID = 100001
TEST_CUSTOMER_ID = 1


def seed_test_database():
    """Idempotently reset and seed the deterministic E2E test database."""
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    db = SessionLocal()
    try:
        # 1. Create Test Customer
        customer = User(
            id=TEST_CUSTOMER_ID,
            telegram_user_id=TEST_CUSTOMER_TG_ID,
            username="subzone_customer",
            first_name="SubZone",
            last_name="Customer",
            language_code="ar",
        )
        db.add(customer)
        db.flush()

        # 2. Create Customer Wallet (750.00 EGP)
        wallet = UserWallet(
            customer_id=customer.id,
            currency="EGP",
            balance=Decimal("750.00"),
            locked_balance=Decimal("0.00"),
            status="ACTIVE",
        )
        db.add(wallet)

        # 3. Create Ticket Balance (10 tickets)
        ticket_bal = CustomerTicketBalance(
            customer_id=customer.id,
            available_tickets=10,
            total_earned_tickets=10,
            total_spent_tickets=0,
        )
        db.add(ticket_bal)

        # 4. Create Active Luck Event (cost: 2 tickets, prize: 50.00 EGP)
        now = datetime.now(timezone.utc)
        luck_event = LuckEvent(
            id=1,
            name="سحب عجلة الحظ اليومي | Daily Lucky Wheel",
            description="شارك بتذكرتين واربح 50 ج.م كاش فوراً!",
            ticket_cost=2,
            prize_amount=Decimal("50.00"),
            budget_cap=Decimal("5000.00"),
            distributed_budget=Decimal("0.00"),
            status="ACTIVE",
            currency="EGP",
            starts_at=now - timedelta(days=1),
            ends_at=now + timedelta(days=7),
            win_probability_basis_points=10000,  # 100% win for deterministic testing
            max_winners=100,
            winners_count=0,
        )
        db.add(luck_event)

        db.commit()
    finally:
        db.close()


@app.post("/api/v1/test/reset")
def reset_endpoint():
    """Reset test database state and in-memory rate limiters between test runs."""
    seed_test_database()
    public_rate_limiter.reset()
    admin_api_rate_limiter.reset()
    login_rate_limiter.reset()
    customer_api_mod.luck_play_rate_limiter.reset()
    settings = get_settings()
    token = create_customer_session_token(
        TEST_CUSTOMER_TG_ID, TEST_CUSTOMER_ID, settings.telegram_miniapp_jwt_secret
    )
    return {"status": "reset_complete", "customer_token": token, "telegram_user_id": TEST_CUSTOMER_TG_ID}


@app.get("/api/v1/test/state")
def get_state_endpoint():
    """Query current database state for assertion."""
    db = SessionLocal()
    try:
        wallet = db.scalar(select(UserWallet).where(UserWallet.customer_id == TEST_CUSTOMER_ID))
        tickets = db.scalar(select(CustomerTicketBalance).where(CustomerTicketBalance.customer_id == TEST_CUSTOMER_ID))
        withdrawals = list(db.scalars(select(WithdrawalRequest).where(WithdrawalRequest.customer_id == TEST_CUSTOMER_ID)))
        
        return {
            "wallet_balance": str(wallet.balance) if wallet else "0.00",
            "wallet_locked": str(wallet.locked_balance) if wallet else "0.00",
            "tickets_available": tickets.available_tickets if tickets else 0,
            "withdrawals_count": len(withdrawals),
            "withdrawals": [
                {
                    "id": w.id,
                    "internal_id": w.internal_withdrawal_id,
                    "amount": str(w.amount),
                    "status": w.status,
                    "destination_type": w.destination_type,
                    "idempotency_key": w.client_idempotency_key,
                }
                for w in withdrawals
            ],
        }
    finally:
        db.close()


if __name__ == "__main__":
    seed_test_database()
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8009
    print(f"Starting E2E test backend on http://127.0.0.1:{port}...")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
