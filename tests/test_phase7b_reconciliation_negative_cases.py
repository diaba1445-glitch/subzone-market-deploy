"""tests/test_phase7b_reconciliation_negative_cases.py

PostgreSQL 16 verification suite for Phase 7B Gate 3:
Proves that the bidirectional ReconciliationService contract strictly detects
all 10 negative cases:
  1. Missing expected transaction
  2. Duplicate transaction
  3. Extra unexpected transaction
  4. Wrong amount
  5. Wrong wallet
  6. Wrong customer
  7. Wrong currency
  8. Wrong reference ID
  9. Wrong transaction type
  10. Terminal claim-field leak
"""
from datetime import UTC, datetime
from decimal import Decimal
import tempfile
import uuid

import pytest
import pgserver
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import AdminUser, User, UserWallet, WalletTransaction, WithdrawalRequest
from app.services.reconciliation import ReconciliationService
from app.services.wallet_service import WalletService, ZERO
from app.services.withdrawal_service import WithdrawalService


@pytest.fixture(scope="module")
def pg_session_factory():
    """Spin up a real standalone PostgreSQL 16 server and initialize schema & immutability triggers."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        srv = pgserver.get_server(td)
        admin_uri = srv.get_uri("postgres")
        admin_engine = create_engine(admin_uri, isolation_level="AUTOCOMMIT")

        with admin_engine.connect() as conn:
            conn.execute(text("CREATE DATABASE subzone_phase7b_recon_test;"))

        test_uri = srv.get_uri("subzone_phase7b_recon_test")
        test_engine = create_engine(
            test_uri,
            pool_size=10,
            pool_pre_ping=True,
        )

        Base.metadata.create_all(test_engine)

        SessionFactory = sessionmaker(
            bind=test_engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )

        yield SessionFactory

        test_engine.dispose()
        admin_engine.dispose()
        srv.cleanup()


def _create_customer(session, username: str) -> User:
    u = User(
        telegram_user_id=int(uuid.uuid4().int % 1000000000),
        username=username,
        first_name=username,
    )
    session.add(u)
    session.commit()
    session.refresh(u)
    return u


def _create_admin(session, username: str) -> AdminUser:
    adm = AdminUser(
        username=username,
        password_hash="fakehash",
        role="superadmin",
    )
    session.add(adm)
    session.commit()
    session.refresh(adm)
    return adm


def test_recon_detects_missing_expected_transaction(pg_session_factory):
    """Negative Case 1: Withdrawal is marked PAID, but the WITHDRAWAL_PAID transaction is missing from the ledger."""
    with pg_session_factory() as s:
        cust = _create_customer(s, "c_neg_1")
        adm = _create_admin(s, "a_neg_1")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        ws.credit(wallet.id, Decimal("500.00"), "ADMIN_CREDIT", "admin", str(adm.id), "k1")
        s.commit()

        wsvc = WithdrawalService(s)
        w = wsvc.request_withdrawal(cust.id, Decimal("100.00"), "vodafone_cash", "01012345678", "k_neg_1")
        wsvc.approve_withdrawal(w.id, adm.id)
        wsvc.dispatch_withdrawal(w.id, adm.id)
        wsvc.settle_withdrawal(w.id, adm.id, 1, "EXT_REF_NEG_1")
        s.commit()

        # Delete the WITHDRAWAL_PAID transaction to simulate missing ledger record
        s.execute(
            text("DELETE FROM wallet_transactions WHERE wallet_id = :wid AND type = 'WITHDRAWAL_PAID';"),
            {"wid": wallet.id},
        )
        s.commit()

        recon = ReconciliationService(s)
        report = recon.reconcile_cross_domain(wallet_id=wallet.id)
        assert report.is_valid is False
        failed_checks = [c.check_name for c in report.checks if not c.passed]
        assert any("Ledger Cardinality" in name for name in failed_checks)


def test_recon_detects_duplicate_transaction(pg_session_factory):
    """Negative Case 2: Duplicate WITHDRAWAL_LOCK transaction recorded for the same withdrawal."""
    with pg_session_factory() as s:
        cust = _create_customer(s, "c_neg_2")
        adm = _create_admin(s, "a_neg_2")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        ws.credit(wallet.id, Decimal("500.00"), "ADMIN_CREDIT", "admin", str(adm.id), "k2")
        s.commit()

        wsvc = WithdrawalService(s)
        w = wsvc.request_withdrawal(cust.id, Decimal("100.00"), "vodafone_cash", "01012345678", "k_neg_2")
        s.commit()

        # Drop unique constraint on reference_type temporarily to allow inserting duplicate
        s.execute(text("ALTER TABLE wallet_transactions DROP CONSTRAINT uq_wallet_tx_reference_type;"))
        s.commit()

        try:
            # Insert duplicate WITHDRAWAL_LOCK
            tx_dup = WalletTransaction(
                wallet_id=wallet.id,
                customer_id=cust.id,
                currency="EGP",
                wallet_sequence=wallet.next_sequence,
                available_delta=-Decimal("100.00"),
                locked_delta=Decimal("100.00"),
                balance_after=wallet.balance - Decimal("100.00"),
                locked_balance_after=wallet.locked_balance + Decimal("100.00"),
                type="WITHDRAWAL_LOCK",
                reference_type="withdrawal",
                reference_id=str(w.id),
            )
            wallet.next_sequence += 1
            s.add(tx_dup)
            s.commit()

            recon = ReconciliationService(s)
            report = recon.reconcile_cross_domain(wallet_id=wallet.id)
            assert report.is_valid is False
            failed_checks = [c.check_name for c in report.checks if not c.passed]
            assert any("Ledger Cardinality" in name for name in failed_checks)
        finally:
            s.execute(
                text("DELETE FROM wallet_transactions WHERE id = (SELECT max(id) FROM wallet_transactions);")
            )
            s.execute(
                text(
                    "ALTER TABLE wallet_transactions ADD CONSTRAINT uq_wallet_tx_reference_type "
                    "UNIQUE (reference_type, reference_id, type);"
                )
            )
            s.commit()


def test_recon_detects_extra_unexpected_transaction(pg_session_factory):
    """Negative Case 3: Extra WITHDRAWAL_PAID transaction on an un-settled (REQUESTED) withdrawal."""
    with pg_session_factory() as s:
        cust = _create_customer(s, "c_neg_3")
        adm = _create_admin(s, "a_neg_3")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        ws.credit(wallet.id, Decimal("500.00"), "ADMIN_CREDIT", "admin", str(adm.id), "k3")
        s.commit()

        wsvc = WithdrawalService(s)
        w = wsvc.request_withdrawal(cust.id, Decimal("100.00"), "vodafone_cash", "01012345678", "k_neg_3")
        s.commit()

        extra_tx = WalletTransaction(
            wallet_id=wallet.id,
            customer_id=cust.id,
            currency="EGP",
            wallet_sequence=wallet.next_sequence,
            available_delta=ZERO,
            locked_delta=-Decimal("100.00"),
            balance_after=wallet.balance,
            locked_balance_after=wallet.locked_balance - Decimal("100.00"),
            type="WITHDRAWAL_PAID",
            reference_type="withdrawal",
            reference_id=str(w.id),
        )
        wallet.next_sequence += 1
        s.add(extra_tx)
        s.commit()

        recon = ReconciliationService(s)
        report = recon.reconcile_cross_domain(wallet_id=wallet.id)
        assert report.is_valid is False
        failed_checks = [c.check_name for c in report.checks if not c.passed]
        assert any("Ledger Cardinality" in name for name in failed_checks)


def test_recon_detects_wrong_amount(pg_session_factory):
    """Negative Case 4: Transaction amount does not match the withdrawal amount."""
    with pg_session_factory() as s:
        cust = _create_customer(s, "c_neg_4")
        adm = _create_admin(s, "a_neg_4")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        ws.credit(wallet.id, Decimal("500.00"), "ADMIN_CREDIT", "admin", str(adm.id), "k4")
        s.commit()

        wsvc = WithdrawalService(s)
        w = wsvc.request_withdrawal(cust.id, Decimal("100.00"), "vodafone_cash", "01012345678", "k_neg_4")
        s.commit()

        # Corrupt the locked_delta amount on the lock transaction
        s.execute(
            text(
                "UPDATE wallet_transactions SET locked_delta = 90.00 "
                "WHERE wallet_id = :wid AND type = 'WITHDRAWAL_LOCK';"
            ),
            {"wid": wallet.id},
        )
        s.commit()

        recon = ReconciliationService(s)
        report = recon.reconcile_cross_domain(wallet_id=wallet.id)
        assert report.is_valid is False
        failed_checks = [c.check_name for c in report.checks if not c.passed]
        assert any("Withdrawal Lock Sign and Amount Semantics" in name for name in failed_checks)


def test_recon_detects_wrong_wallet(pg_session_factory):
    """Negative Case 5: Transaction wallet_id does not match withdrawal wallet_id."""
    with pg_session_factory() as s:
        cust1 = _create_customer(s, "c_neg_5a")
        cust2 = _create_customer(s, "c_neg_5b")
        adm = _create_admin(s, "a_neg_5")
        ws = WalletService(s)
        w1 = ws.get_or_create_wallet(cust1.id, "EGP")
        w2 = ws.get_or_create_wallet(cust2.id, "EGP")
        ws.credit(w1.id, Decimal("500.00"), "ADMIN_CREDIT", "admin", str(adm.id), "k5a")
        ws.credit(w2.id, Decimal("500.00"), "ADMIN_CREDIT", "admin", str(adm.id), "k5b")
        s.commit()

        wsvc = WithdrawalService(s)
        w = wsvc.request_withdrawal(cust1.id, Decimal("100.00"), "vodafone_cash", "01012345678", "k_neg_5")
        s.commit()

        # Alter withdrawal.wallet_id to point to w2.id while transaction remains on w1.id
        s.execute(
            text("UPDATE withdrawal_requests SET wallet_id = :w2id WHERE id = :wid;"),
            {"wid": w.id, "w2id": w2.id},
        )
        s.commit()
        s.expire_all()

        recon = ReconciliationService(s)
        report = recon.reconcile_cross_domain(wallet_id=w1.id)
        assert report.is_valid is False
        failed_checks = [c.check_name for c in report.checks if not c.passed]
        assert any("Withdrawal Wallet Parity" in name for name in failed_checks)


def test_recon_detects_wrong_customer(pg_session_factory):
    """Negative Case 6: Transaction customer_id does not match withdrawal customer_id."""
    with pg_session_factory() as s:
        cust1 = _create_customer(s, "c_neg_6a")
        cust2 = _create_customer(s, "c_neg_6b")
        adm = _create_admin(s, "a_neg_6")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust1.id, "EGP")
        ws.credit(wallet.id, Decimal("500.00"), "ADMIN_CREDIT", "admin", str(adm.id), "k6")
        s.commit()

        wsvc = WithdrawalService(s)
        w = wsvc.request_withdrawal(cust1.id, Decimal("100.00"), "vodafone_cash", "01012345678", "k_neg_6")
        s.commit()

        # Alter withdrawal.customer_id to cust2.id
        s.execute(
            text("UPDATE withdrawal_requests SET customer_id = :c2id WHERE id = :wid;"),
            {"wid": w.id, "c2id": cust2.id},
        )
        s.commit()
        s.expire_all()

        recon = ReconciliationService(s)
        report = recon.reconcile_cross_domain(wallet_id=wallet.id)
        assert report.is_valid is False
        failed_checks = [c.check_name for c in report.checks if not c.passed]
        assert any("Withdrawal Customer Parity" in name for name in failed_checks)


def test_recon_detects_wrong_currency(pg_session_factory):
    """Negative Case 7: Transaction currency or withdrawal currency is not EGP."""
    with pg_session_factory() as s:
        cust = _create_customer(s, "c_neg_7")
        adm = _create_admin(s, "a_neg_7")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        ws.credit(wallet.id, Decimal("500.00"), "ADMIN_CREDIT", "admin", str(adm.id), "k7")
        s.commit()

        wsvc = WithdrawalService(s)
        w = wsvc.request_withdrawal(cust.id, Decimal("100.00"), "vodafone_cash", "01012345678", "k_neg_7")
        s.commit()

        # Temporarily drop constraint and alter currency
        s.execute(text("ALTER TABLE withdrawal_requests DROP CONSTRAINT chk_withdrawal_currency_egp;"))
        s.execute(
            text("UPDATE withdrawal_requests SET currency = 'USD' WHERE id = :wid;"),
            {"wid": w.id},
        )
        s.commit()
        s.expire_all()

        try:
            recon = ReconciliationService(s)
            report = recon.reconcile_cross_domain(wallet_id=wallet.id)
            assert report.is_valid is False
            failed_checks = [c.check_name for c in report.checks if not c.passed]
            assert any("Withdrawal Currency Parity" in name for name in failed_checks)
        finally:
            s.execute(text("UPDATE withdrawal_requests SET currency = 'EGP' WHERE id = :wid;"), {"wid": w.id})
            s.execute(
                text(
                    "ALTER TABLE withdrawal_requests ADD CONSTRAINT chk_withdrawal_currency_egp "
                    "CHECK (currency = 'EGP');"
                )
            )
            s.commit()


def test_recon_detects_wrong_reference_id(pg_session_factory):
    """Negative Case 8: Transaction references a non-existent withdrawal."""
    with pg_session_factory() as s:
        cust = _create_customer(s, "c_neg_8")
        adm = _create_admin(s, "a_neg_8")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        ws.credit(wallet.id, Decimal("500.00"), "ADMIN_CREDIT", "admin", str(adm.id), "k8")
        s.commit()

        fake_tx = WalletTransaction(
            wallet_id=wallet.id,
            customer_id=cust.id,
            currency="EGP",
            wallet_sequence=wallet.next_sequence,
            available_delta=-Decimal("50.00"),
            locked_delta=Decimal("50.00"),
            balance_after=wallet.balance - Decimal("50.00"),
            locked_balance_after=wallet.locked_balance + Decimal("50.00"),
            type="WITHDRAWAL_LOCK",
            reference_type="withdrawal",
            reference_id="999999999",  # Non-existent withdrawal
        )
        wallet.next_sequence += 1
        s.add(fake_tx)
        s.commit()

        recon = ReconciliationService(s)
        report = recon.reconcile_cross_domain(wallet_id=wallet.id)
        assert report.is_valid is False
        failed_checks = [c.check_name for c in report.checks if not c.passed]
        assert any("Withdrawal Entity Existence" in name for name in failed_checks)


def test_recon_detects_wrong_transaction_type(pg_session_factory):
    """Negative Case 9: Transaction with invalid or unsupported transaction type."""
    with pg_session_factory() as s:
        cust = _create_customer(s, "c_neg_9")
        adm = _create_admin(s, "a_neg_9")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        ws.credit(wallet.id, Decimal("500.00"), "ADMIN_CREDIT", "admin", str(adm.id), "k9")
        s.commit()

        bad_tx = WalletTransaction(
            wallet_id=wallet.id,
            customer_id=cust.id,
            currency="EGP",
            wallet_sequence=wallet.next_sequence,
            available_delta=Decimal("10.00"),
            locked_delta=ZERO,
            balance_after=wallet.balance + Decimal("10.00"),
            locked_balance_after=wallet.locked_balance,
            type="BOGUS_UNSUPPORTED_TYPE",
            reference_type="withdrawal",
            reference_id="1",
        )
        wallet.next_sequence += 1
        s.add(bad_tx)
        s.commit()

        recon = ReconciliationService(s)
        report = recon.reconcile_cross_domain(wallet_id=wallet.id)
        assert report.is_valid is False
        failed_checks = [c.check_name for c in report.checks if not c.passed]
        assert any("Supported Type Check" in name for name in failed_checks)


def test_recon_detects_terminal_claim_leak(pg_session_factory):
    """Negative Case 10: Withdrawal in terminal CANCELLED status retains non-null claim fields."""
    with pg_session_factory() as s:
        cust = _create_customer(s, "c_neg_10")
        adm = _create_admin(s, "a_neg_10")
        ws = WalletService(s)
        wallet = ws.get_or_create_wallet(cust.id, "EGP")
        ws.credit(wallet.id, Decimal("500.00"), "ADMIN_CREDIT", "admin", str(adm.id), "k10")
        s.commit()

        # Drop claim consistency constraint temporarily
        s.execute(text("ALTER TABLE withdrawal_requests DROP CONSTRAINT chk_withdrawal_claim_state_consistency;"))
        s.commit()

        try:
            w = WithdrawalRequest(
                internal_withdrawal_id="WTH-CORRUPT-LEAK",
                customer_id=cust.id,
                wallet_id=wallet.id,
                amount=Decimal("100.00"),
                currency="EGP",
                status="CANCELLED",
                destination_type="vodafone_cash",
                destination_account="01012345678",
                client_idempotency_key="k_10_corrupt",
                terminal_at=datetime.now(UTC),
                # Corrupt leaked claim field
                processing_claimed_by_admin_id=adm.id,
            )
            s.add(w)
            s.commit()

            recon = ReconciliationService(s)
            report = recon.reconcile_cross_domain(wallet_id=wallet.id)
            assert report.is_valid is False
            failed_checks = [c.check_name for c in report.checks if not c.passed]
            assert any("Terminal Claim Leak Check" in name for name in failed_checks)
        finally:
            s.execute(text("DELETE FROM withdrawal_requests WHERE internal_withdrawal_id = 'WTH-CORRUPT-LEAK';"))
            s.execute(
                text(
                    "ALTER TABLE withdrawal_requests ADD CONSTRAINT chk_withdrawal_claim_state_consistency "
                    "CHECK ("
                    "(status = 'PROCESSING' "
                    "AND processing_claimed_by_admin_id IS NOT NULL "
                    "AND processing_claimed_at IS NOT NULL "
                    "AND claim_expires_at IS NOT NULL) "
                    "OR (status != 'PROCESSING' "
                    "AND processing_claimed_by_admin_id IS NULL "
                    "AND processing_claimed_at IS NULL "
                    "AND claim_expires_at IS NULL));"
                )
            )
            s.commit()
