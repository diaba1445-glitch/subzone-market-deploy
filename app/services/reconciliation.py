"""app/services/reconciliation.py

Financial Ledger Reconciliation Engine (Wallet Economy v2.7 — Phase 1).
Verifies all 8 Phase 1 financial invariants for UserWallet and WalletTransaction:
  1. Available Balance Parity (SUM Validation)
  2. Escrow Balance Parity (SUM Validation)
  3. Non-Negative Balances
  4. Lifetime Earned Parity
  5. Lifetime Spent Parity
  6. Lifetime Withdrawn Parity
  7. Sequence Contiguity (1..N unbroken, count=N, min=1, max=N, zero gaps/duplicates)
  8. Financial Ledger Chain Continuity (historical step-by-step mathematical verification)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
import logging
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    LuckEvent,
    LuckEventAttempt,
    Order,
    Payment,
    UserWallet,
    WalletTransaction,
    WithdrawalRequest,
)
from .wallet_service import ZERO, quantize_money

logger = logging.getLogger(__name__)

SUPPORTED_TRANSACTION_TYPES = frozenset({
    "STORE_PURCHASE",
    "ORDER_REFUND",
    "LUCK_EVENT_WIN",
    "ADMIN_CREDIT",
    "ADMIN_DEBIT",
    "WITHDRAWAL_LOCK",
    "WITHDRAWAL_UNLOCK",
    "WITHDRAWAL_PAID",
})


@dataclass
class CrossDomainCheckResult:
    check_name: str
    passed: bool
    details: str
    expected: Any = None
    actual: Any = None


@dataclass
class CrossDomainReconciliationReport:
    is_valid: bool = True
    wallets_checked: int = 0
    transactions_checked: int = 0
    checks: list[CrossDomainCheckResult] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    reconciled_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def add_check(
        self,
        name: str,
        passed: bool,
        details: str,
        expected: Any = None,
        actual: Any = None,
    ) -> None:
        check = CrossDomainCheckResult(
            check_name=name,
            passed=passed,
            details=details,
            expected=expected,
            actual=actual,
        )
        self.checks.append(check)
        if not passed:
            self.is_valid = False
            self.errors.append(f"[{name}] FAILED: {details}")



@dataclass
class InvariantResult:
    invariant_number: int
    name: str
    passed: bool
    details: str
    expected: Any = None
    actual: Any = None


@dataclass
class ReconciliationReport:
    wallet_id: int
    customer_id: int
    currency: str
    is_valid: bool
    checks: list[InvariantResult] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    reconciled_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def add_check(
        self,
        num: int,
        name: str,
        passed: bool,
        details: str,
        expected: Any = None,
        actual: Any = None,
    ) -> None:
        check = InvariantResult(
            invariant_number=num,
            name=name,
            passed=passed,
            details=details,
            expected=expected,
            actual=actual,
        )
        self.checks.append(check)
        if not passed:
            self.is_valid = False
            self.errors.append(f"Invariant {num} ({name}) FAILED: {details}")


class ReconciliationService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def reconcile_wallet(self, wallet_id: int) -> ReconciliationReport:
        """Run all 8 Phase 1 financial invariants against the specified wallet."""
        wallet = self.db.get(UserWallet, wallet_id)
        if wallet is None:
            report = ReconciliationReport(
                wallet_id=wallet_id,
                customer_id=0,
                currency="UNKNOWN",
                is_valid=False,
            )
            report.errors.append(f"Wallet {wallet_id} not found.")
            return report

        report = ReconciliationReport(
            wallet_id=wallet.id,
            customer_id=wallet.customer_id,
            currency=wallet.currency,
            is_valid=True,
        )

        # Fetch all transactions ordered by sequence
        txs = self.db.execute(
            select(WalletTransaction)
            .where(WalletTransaction.wallet_id == wallet.id)
            .order_by(WalletTransaction.wallet_sequence.asc())
        ).scalars().all()

        # Invariant 1: Available Balance Parity (SUM Validation)
        sum_available = sum((tx.available_delta for tx in txs), ZERO)
        inv1_pass = (wallet.balance == sum_available)
        report.add_check(
            num=1,
            name="Available Balance Parity",
            passed=inv1_pass,
            details=f"wallet.balance={wallet.balance}, sum(available_delta)={sum_available}",
            expected=sum_available,
            actual=wallet.balance,
        )

        # Invariant 2: Escrow Balance Parity (SUM Validation)
        sum_locked = sum((tx.locked_delta for tx in txs), ZERO)
        inv2_pass = (wallet.locked_balance == sum_locked)
        report.add_check(
            num=2,
            name="Escrow Balance Parity",
            passed=inv2_pass,
            details=f"wallet.locked_balance={wallet.locked_balance}, sum(locked_delta)={sum_locked}",
            expected=sum_locked,
            actual=wallet.locked_balance,
        )

        # Invariant 3: Non-Negative Balances
        inv3_pass = (wallet.balance >= ZERO and wallet.locked_balance >= ZERO)
        report.add_check(
            num=3,
            name="Non-Negative Balances",
            passed=inv3_pass,
            details=f"balance={wallet.balance}, locked_balance={wallet.locked_balance}",
            expected=">= 0.00",
            actual=f"bal={wallet.balance}, locked={wallet.locked_balance}",
        )

        # Invariant 4: Lifetime Earned Parity
        earned_sum = sum(
            (tx.available_delta for tx in txs if tx.type in {"LUCK_EVENT_WIN", "ADMIN_CREDIT"}),
            ZERO,
        )
        inv4_pass = (wallet.total_earned == earned_sum)
        report.add_check(
            num=4,
            name="Lifetime Earned Parity",
            passed=inv4_pass,
            details=f"wallet.total_earned={wallet.total_earned}, sum(inflow)={earned_sum}",
            expected=earned_sum,
            actual=wallet.total_earned,
        )

        # Invariant 5: Lifetime Spent Parity
        spent_sum = abs(
            sum(
                (tx.available_delta for tx in txs if tx.type in {"STORE_PURCHASE", "ADMIN_DEBIT"}),
                ZERO,
            )
        )
        inv5_pass = (wallet.total_spent == spent_sum)
        report.add_check(
            num=5,
            name="Lifetime Spent Parity",
            passed=inv5_pass,
            details=f"wallet.total_spent={wallet.total_spent}, |sum(outflow)|={spent_sum}",
            expected=spent_sum,
            actual=wallet.total_spent,
        )

        # Invariant 6: Lifetime Withdrawn Parity
        withdrawn_sum = abs(
            sum((tx.locked_delta for tx in txs if tx.type == "WITHDRAWAL_PAID"), ZERO)
        )
        inv6_pass = (wallet.total_withdrawn == withdrawn_sum)
        report.add_check(
            num=6,
            name="Lifetime Withdrawn Parity",
            passed=inv6_pass,
            details=f"wallet.total_withdrawn={wallet.total_withdrawn}, |sum(paid_escrow)|={withdrawn_sum}",
            expected=withdrawn_sum,
            actual=wallet.total_withdrawn,
        )

        # Invariant 7: Sequence Contiguity
        expected_n = wallet.next_sequence - 1
        seq_count = len(txs)
        seq_pass = True
        seq_details = f"Expected N={expected_n}, row count={seq_count}"

        if expected_n == 0:
            if seq_count != 0:
                seq_pass = False
                seq_details = f"Expected 0 transactions, found {seq_count}"
        else:
            sequences = [tx.wallet_sequence for tx in txs]
            expected_set = list(range(1, expected_n + 1))
            if sequences != expected_set:
                seq_pass = False
                seq_details = (
                    f"Sequence mismatch. Expected [1..{expected_n}], actual count={len(sequences)}, "
                    f"min={min(sequences) if sequences else None}, max={max(sequences) if sequences else None}, "
                    f"unique={len(set(sequences))}"
                )

        report.add_check(
            num=7,
            name="Sequence Contiguity",
            passed=seq_pass,
            details=seq_details,
            expected=f"[1..{expected_n}]",
            actual=f"count={seq_count}",
        )

        # Invariant 8: Financial Ledger Chain Continuity (Intermediate integrity)
        chain_pass = True
        chain_error_details = []

        running_balance = ZERO
        running_locked = ZERO

        for idx, tx in enumerate(txs):
            running_balance += tx.available_delta
            running_locked += tx.locked_delta

            if tx.balance_after != running_balance:
                chain_pass = False
                chain_error_details.append(
                    f"Tx seq={tx.wallet_sequence}: balance_after={tx.balance_after} != expected running={running_balance}"
                )

            if tx.locked_balance_after != running_locked:
                chain_pass = False
                chain_error_details.append(
                    f"Tx seq={tx.wallet_sequence}: locked_balance_after={tx.locked_balance_after} != expected running={running_locked}"
                )

        chain_details = (
            "All step-by-step running balances strictly match."
            if chain_pass
            else "; ".join(chain_error_details[:5])
        )
        report.add_check(
            num=8,
            name="Financial Ledger Chain Continuity",
            passed=chain_pass,
            details=chain_details,
            expected="Continuous incremental chain",
            actual="Verified" if chain_pass else "Chain broken",
        )

        return report

    def reconcile_all_wallets(self) -> list[ReconciliationReport]:
        """Run reconciliation over all wallets in the database."""
        wallet_ids = self.db.execute(select(UserWallet.id)).scalars().all()
        return [self.reconcile_wallet(wid) for wid in wallet_ids]

    def reconcile_cross_domain(self, wallet_id: int | None = None) -> CrossDomainReconciliationReport:
        """Phase 7 Cross-Domain Fail-Closed Reconciliation Engine.

        Verifies:
          1. Currency Dimensional Consistency: Wallet, Order, Payment, LuckEvent, and transactions must all be 'EGP'.
          2. STORE_PURCHASE Parity:
             - abs(available_delta) == order.customer_amount
             - tx.customer_id == order.user_id
             - order.payment.wallet_method == 'subzone_wallet'
             - order.currency == 'EGP'
          3. ORDER_REFUND Parity (Full Refund Only):
             - abs(available_delta) == order.customer_amount (exact equality)
             - tx.customer_id == order.user_id
             - order.currency == 'EGP'
             - order.status in {'REFUNDED', 'CANCELLED'}
             - order.payment.wallet_method == 'subzone_wallet'
             - At most 1 ORDER_REFUND per order (duplicate refund detection)
          4. LUCK_EVENT_WIN Parity:
             - tx.available_delta == attempt.prize_credited
             - attempt.is_winner is True
             - tx.customer_id == attempt.customer_id
             - attempt.event.currency == 'EGP'
          5. Wallet Aggregates Parity:
             - wallet.balance == SUM(available_delta)
             - wallet.locked_balance == SUM(locked_delta)
             - wallet.total_spent == STORE_PURCHASE outflow + ADMIN_DEBIT outflow
             - wallet.total_earned == LUCK_EVENT_WIN inflow + ADMIN_CREDIT inflow
             - wallet.total_withdrawn == SUM(abs(locked_delta)) for WITHDRAWAL_PAID
          6. Fail-Closed on:
             - Orphan transactions / missing business entities
             - Unsupported transaction types
             - Cross-customer attribution anomalies
             - Currency mismatches
             - Any aggregate drift
        """
        report = CrossDomainReconciliationReport(is_valid=True)

        if wallet_id is not None:
            wallet = self.db.get(UserWallet, wallet_id)
            if wallet is None:
                report.add_check(
                    name="Wallet Existence",
                    passed=False,
                    details=f"Wallet with id={wallet_id} does not exist.",
                )
                return report
            wallets = [wallet]
        else:
            wallets = list(self.db.scalars(select(UserWallet)).all())

        report.wallets_checked = len(wallets)
        refunded_order_ids: set[str] = set()
        purchased_order_ids: set[str] = set()

        for wallet in wallets:
            # 1. Currency Dimensional Consistency
            wallet_curr_ok = (wallet.currency == "EGP")
            report.add_check(
                name=f"Wallet {wallet.id} Currency Consistency",
                passed=wallet_curr_ok,
                details=f"wallet.currency='{wallet.currency}'",
                expected="EGP",
                actual=wallet.currency,
            )

            txs = list(
                self.db.scalars(
                    select(WalletTransaction)
                    .where(WalletTransaction.wallet_id == wallet.id)
                    .order_by(WalletTransaction.wallet_sequence.asc())
                ).all()
            )
            report.transactions_checked += len(txs)

            # 2. Wallet Aggregates Parity
            sum_available = sum((tx.available_delta for tx in txs), ZERO)
            sum_locked = sum((tx.locked_delta for tx in txs), ZERO)
            sum_spent = abs(
                sum(
                    (tx.available_delta for tx in txs if tx.type in {"STORE_PURCHASE", "ADMIN_DEBIT"}),
                    ZERO,
                )
            )
            sum_earned = sum(
                (tx.available_delta for tx in txs if tx.type in {"LUCK_EVENT_WIN", "ADMIN_CREDIT"}),
                ZERO,
            )
            sum_withdrawn = abs(
                sum((tx.locked_delta for tx in txs if tx.type == "WITHDRAWAL_PAID"), ZERO)
            )

            bal_pass = (wallet.balance == sum_available)
            report.add_check(
                name=f"Wallet {wallet.id} Available Balance Parity",
                passed=bal_pass,
                details=f"balance={wallet.balance}, sum(available_delta)={sum_available}",
                expected=sum_available,
                actual=wallet.balance,
            )

            locked_pass = (wallet.locked_balance == sum_locked)
            report.add_check(
                name=f"Wallet {wallet.id} Locked Balance Parity",
                passed=locked_pass,
                details=f"locked_balance={wallet.locked_balance}, sum(locked_delta)={sum_locked}",
                expected=sum_locked,
                actual=wallet.locked_balance,
            )

            # Phase 7B: Escrow Active Withdrawals Parity
            active_withdrawn_sum = self.db.scalar(
                select(func.coalesce(func.sum(WithdrawalRequest.amount), ZERO)).where(
                    WithdrawalRequest.wallet_id == wallet.id,
                    WithdrawalRequest.status.in_(["REQUESTED", "APPROVED", "PROCESSING"]),
                )
            ) or ZERO

            active_escrow_pass = (wallet.locked_balance == active_withdrawn_sum)
            report.add_check(
                name=f"Wallet {wallet.id} Active Withdrawal Escrow Parity",
                passed=active_escrow_pass,
                details=f"locked_balance={wallet.locked_balance}, active_withdrawals_sum={active_withdrawn_sum}",
                expected=active_withdrawn_sum,
                actual=wallet.locked_balance,
            )

            spent_pass = (wallet.total_spent == sum_spent)
            report.add_check(
                name=f"Wallet {wallet.id} Total Spent Parity",
                passed=spent_pass,
                details=f"total_spent={wallet.total_spent}, sum(spent)={sum_spent}",
                expected=sum_spent,
                actual=wallet.total_spent,
            )

            earned_pass = (wallet.total_earned == sum_earned)
            report.add_check(
                name=f"Wallet {wallet.id} Total Earned Parity",
                passed=earned_pass,
                details=f"total_earned={wallet.total_earned}, sum(earned)={sum_earned}",
                expected=sum_earned,
                actual=wallet.total_earned,
            )

            withdrawn_pass = (wallet.total_withdrawn == sum_withdrawn)
            report.add_check(
                name=f"Wallet {wallet.id} Total Withdrawn Parity",
                passed=withdrawn_pass,
                details=f"total_withdrawn={wallet.total_withdrawn}, sum(withdrawn)={sum_withdrawn}",
                expected=sum_withdrawn,
                actual=wallet.total_withdrawn,
            )

            # 3. Transaction-Level Verifications
            for tx in txs:
                # 3a. Supported Transaction Type Check
                type_ok = tx.type in SUPPORTED_TRANSACTION_TYPES
                report.add_check(
                    name=f"Tx {tx.id} Supported Type Check",
                    passed=type_ok,
                    details=f"type='{tx.type}'",
                    expected="Supported transaction type",
                    actual=tx.type,
                )
                if not type_ok:
                    continue

                # 3b. Currency Consistency
                curr_ok = (tx.currency == "EGP")
                report.add_check(
                    name=f"Tx {tx.id} Currency Parity",
                    passed=curr_ok,
                    details=f"tx.currency='{tx.currency}'",
                    expected="EGP",
                    actual=tx.currency,
                )

                # 3c. Customer Ownership
                cust_ok = (tx.customer_id == wallet.customer_id)
                report.add_check(
                    name=f"Tx {tx.id} Customer Ownership",
                    passed=cust_ok,
                    details=f"tx.customer_id={tx.customer_id}, wallet.customer_id={wallet.customer_id}",
                    expected=wallet.customer_id,
                    actual=tx.customer_id,
                )

                # 3d. Type-Specific Cross-Domain Entities
                if tx.type == "STORE_PURCHASE":
                    # Duplicate purchase check
                    dup_purchase = (tx.reference_id in purchased_order_ids)
                    purchased_order_ids.add(tx.reference_id)
                    report.add_check(
                        name=f"Tx {tx.id} Store Purchase Duplicate Check",
                        passed=not dup_purchase,
                        details=f"reference_id='{tx.reference_id}'",
                        expected="Unique STORE_PURCHASE per order",
                        actual="Duplicate" if dup_purchase else "Unique",
                    )

                    order = None
                    try:
                        order = self.db.get(Order, int(tx.reference_id))
                    except (ValueError, TypeError):
                        pass

                    order_exists = (order is not None and tx.reference_type == "order")
                    report.add_check(
                        name=f"Tx {tx.id} Store Purchase Entity Check",
                        passed=order_exists,
                        details=f"reference_type='{tx.reference_type}', order_id={tx.reference_id}",
                        expected="Existing Order with reference_type='order'",
                        actual="Found" if order_exists else "Missing/Invalid",
                    )
                    if not order_exists or order is None:
                        continue

                    # Amount parity
                    amt_ok = (abs(tx.available_delta) == order.customer_amount)
                    report.add_check(
                        name=f"Tx {tx.id} Store Purchase Amount Parity",
                        passed=amt_ok,
                        details=f"abs(available_delta)={abs(tx.available_delta)}, order.customer_amount={order.customer_amount}",
                        expected=order.customer_amount,
                        actual=abs(tx.available_delta),
                    )

                    # Customer parity
                    usr_ok = (tx.customer_id == order.user_id)
                    report.add_check(
                        name=f"Tx {tx.id} Store Purchase Customer Parity",
                        passed=usr_ok,
                        details=f"tx.customer_id={tx.customer_id}, order.user_id={order.user_id}",
                        expected=order.user_id,
                        actual=tx.customer_id,
                    )

                    # Order currency
                    ord_curr_ok = (order.currency == "EGP")
                    report.add_check(
                        name=f"Tx {tx.id} Store Purchase Order Currency",
                        passed=ord_curr_ok,
                        details=f"order.currency='{order.currency}'",
                        expected="EGP",
                        actual=order.currency,
                    )

                    # Payment method parity
                    pmt = order.payment
                    pmt_ok = (pmt is not None and pmt.wallet_method == "subzone_wallet")
                    report.add_check(
                        name=f"Tx {tx.id} Store Purchase Payment Method",
                        passed=pmt_ok,
                        details=f"payment.wallet_method='{pmt.wallet_method if pmt else None}'",
                        expected="subzone_wallet",
                        actual=pmt.wallet_method if pmt else None,
                    )

                elif tx.type == "ORDER_REFUND":
                    # Duplicate refund check
                    dup_refund = (tx.reference_id in refunded_order_ids)
                    refunded_order_ids.add(tx.reference_id)
                    report.add_check(
                        name=f"Tx {tx.id} Order Refund Duplicate Check",
                        passed=not dup_refund,
                        details=f"reference_id='{tx.reference_id}'",
                        expected="Unique ORDER_REFUND per order",
                        actual="Duplicate" if dup_refund else "Unique",
                    )

                    order = None
                    try:
                        order = self.db.get(Order, int(tx.reference_id))
                    except (ValueError, TypeError):
                        pass

                    order_exists = (order is not None and tx.reference_type == "order")
                    report.add_check(
                        name=f"Tx {tx.id} Order Refund Entity Check",
                        passed=order_exists,
                        details=f"reference_type='{tx.reference_type}', order_id={tx.reference_id}",
                        expected="Existing Order with reference_type='order'",
                        actual="Found" if order_exists else "Missing/Invalid",
                    )
                    if not order_exists or order is None:
                        continue

                    # Exact refund parity (must equal order.customer_amount exactly, full refund only)
                    amt_ok = (abs(tx.available_delta) == order.customer_amount)
                    report.add_check(
                        name=f"Tx {tx.id} Order Refund Exact Amount Parity",
                        passed=amt_ok,
                        details=f"abs(available_delta)={abs(tx.available_delta)}, order.customer_amount={order.customer_amount}",
                        expected=order.customer_amount,
                        actual=abs(tx.available_delta),
                    )

                    # Customer parity
                    usr_ok = (tx.customer_id == order.user_id)
                    report.add_check(
                        name=f"Tx {tx.id} Order Refund Customer Parity",
                        passed=usr_ok,
                        details=f"tx.customer_id={tx.customer_id}, order.user_id={order.user_id}",
                        expected=order.user_id,
                        actual=tx.customer_id,
                    )

                    # Order currency
                    ord_curr_ok = (order.currency == "EGP")
                    report.add_check(
                        name=f"Tx {tx.id} Order Refund Currency Parity",
                        passed=ord_curr_ok,
                        details=f"order.currency='{order.currency}'",
                        expected="EGP",
                        actual=order.currency,
                    )

                    # State parity: must be in approved terminal refund state
                    state_ok = order.status in {"REFUNDED", "CANCELLED"}
                    report.add_check(
                        name=f"Tx {tx.id} Order Refund Terminal State Check",
                        passed=state_ok,
                        details=f"order.status='{order.status}'",
                        expected="REFUNDED or CANCELLED",
                        actual=order.status,
                    )

                    # Payment method parity
                    pmt = order.payment
                    pmt_ok = (pmt is not None and pmt.wallet_method == "subzone_wallet")
                    report.add_check(
                        name=f"Tx {tx.id} Order Refund Payment Method Check",
                        passed=pmt_ok,
                        details=f"payment.wallet_method='{pmt.wallet_method if pmt else None}'",
                        expected="subzone_wallet",
                        actual=pmt.wallet_method if pmt else None,
                    )

                elif tx.type == "LUCK_EVENT_WIN":
                    # reference_type="LUCK_EVENT", reference_id=attempt_id (UUIDv4 string)
                    attempt = self.db.execute(
                        select(LuckEventAttempt)
                        .where(LuckEventAttempt.attempt_id == tx.reference_id)
                        .limit(1)
                    ).scalar_one_or_none()

                    attempt_exists = (
                        attempt is not None and tx.reference_type == "LUCK_EVENT"
                    )
                    report.add_check(
                        name=f"Tx {tx.id} Luck Win Entity Check",
                        passed=attempt_exists,
                        details=f"reference_type='{tx.reference_type}', attempt_id={tx.reference_id}",
                        expected="Existing LuckEventAttempt with reference_type='LUCK_EVENT'",
                        actual="Found" if attempt_exists else "Missing/Invalid",
                    )
                    if not attempt_exists or attempt is None:
                        continue

                    prize_ok = (tx.available_delta == attempt.prize_credited)
                    report.add_check(
                        name=f"Tx {tx.id} Luck Win Prize Parity",
                        passed=prize_ok,
                        details=f"available_delta={tx.available_delta}, prize_credited={attempt.prize_credited}",
                        expected=attempt.prize_credited,
                        actual=tx.available_delta,
                    )

                    win_ok = (attempt.is_win is True)
                    report.add_check(
                        name=f"Tx {tx.id} Luck Win Winner Flag Check",
                        passed=win_ok,
                        details=f"attempt.is_win={attempt.is_win}",
                        expected=True,
                        actual=attempt.is_win,
                    )

                    cust_match = (tx.customer_id == attempt.customer_id)
                    report.add_check(
                        name=f"Tx {tx.id} Luck Win Customer Match",
                        passed=cust_match,
                        details=f"tx.customer_id={tx.customer_id}, attempt.customer_id={attempt.customer_id}",
                        expected=attempt.customer_id,
                        actual=tx.customer_id,
                    )

                    evt = attempt.event
                    evt_curr_ok = (evt is not None and evt.currency == "EGP")
                    report.add_check(
                        name=f"Tx {tx.id} Luck Win Event Currency Check",
                        passed=evt_curr_ok,
                        details=f"event.currency='{evt.currency if evt else None}'",
                        expected="EGP",
                        actual=evt.currency if evt else None,
                    )

                elif tx.type in {"WITHDRAWAL_LOCK", "WITHDRAWAL_UNLOCK", "WITHDRAWAL_PAID"}:
                    withdrawal = None
                    try:
                        withdrawal = self.db.get(WithdrawalRequest, int(tx.reference_id))
                    except (ValueError, TypeError):
                        pass

                    w_exists = (withdrawal is not None and tx.reference_type == "withdrawal")
                    report.add_check(
                        name=f"Tx {tx.id} Withdrawal Entity Existence",
                        passed=w_exists,
                        details=f"reference_type='{tx.reference_type}', reference_id='{tx.reference_id}'",
                        expected="Existing WithdrawalRequest with reference_type='withdrawal'",
                        actual="Found" if w_exists else "Missing/Invalid",
                    )
                    if not w_exists or withdrawal is None:
                        continue

                    # Parity checks
                    cust_match = (tx.customer_id == withdrawal.customer_id)
                    report.add_check(
                        name=f"Tx {tx.id} Withdrawal Customer Parity",
                        passed=cust_match,
                        details=f"tx.customer_id={tx.customer_id}, withdrawal.customer_id={withdrawal.customer_id}",
                        expected=withdrawal.customer_id,
                        actual=tx.customer_id,
                    )

                    wallet_match = (tx.wallet_id == withdrawal.wallet_id)
                    report.add_check(
                        name=f"Tx {tx.id} Withdrawal Wallet Parity",
                        passed=wallet_match,
                        details=f"tx.wallet_id={tx.wallet_id}, withdrawal.wallet_id={withdrawal.wallet_id}",
                        expected=withdrawal.wallet_id,
                        actual=tx.wallet_id,
                    )

                    curr_match = (tx.currency == "EGP" and withdrawal.currency == "EGP")
                    report.add_check(
                        name=f"Tx {tx.id} Withdrawal Currency Parity",
                        passed=curr_match,
                        details=f"tx.currency='{tx.currency}', withdrawal.currency='{withdrawal.currency}'",
                        expected="EGP",
                        actual=tx.currency,
                    )

                    if tx.type == "WITHDRAWAL_LOCK":
                        lock_ok = (abs(tx.available_delta) == withdrawal.amount and tx.locked_delta == withdrawal.amount)
                        report.add_check(
                            name=f"Tx {tx.id} Withdrawal Lock Sign and Amount Semantics",
                            passed=lock_ok,
                            details=f"available_delta={tx.available_delta}, locked_delta={tx.locked_delta}, withdrawal.amount={withdrawal.amount}",
                            expected=f"-{withdrawal.amount} available, +{withdrawal.amount} locked",
                            actual=f"{tx.available_delta} available, {tx.locked_delta} locked",
                        )
                    elif tx.type == "WITHDRAWAL_UNLOCK":
                        unlock_ok = (tx.available_delta == withdrawal.amount and abs(tx.locked_delta) == withdrawal.amount)
                        report.add_check(
                            name=f"Tx {tx.id} Withdrawal Unlock Sign and Amount Semantics",
                            passed=unlock_ok,
                            details=f"available_delta={tx.available_delta}, locked_delta={tx.locked_delta}, withdrawal.amount={withdrawal.amount}",
                            expected=f"+{withdrawal.amount} available, -{withdrawal.amount} locked",
                            actual=f"{tx.available_delta} available, {tx.locked_delta} locked",
                        )
                    elif tx.type == "WITHDRAWAL_PAID":
                        paid_ok = (tx.available_delta == ZERO and abs(tx.locked_delta) == withdrawal.amount)
                        report.add_check(
                            name=f"Tx {tx.id} Withdrawal Paid Sign and Amount Semantics",
                            passed=paid_ok,
                            details=f"available_delta={tx.available_delta}, locked_delta={tx.locked_delta}, withdrawal.amount={withdrawal.amount}",
                            expected=f"0 available, -{withdrawal.amount} locked",
                            actual=f"{tx.available_delta} available, {tx.locked_delta} locked",
                        )

        # 4. Bidirectional Reverse Order -> Wallet Parity (FIND-02)
        # Query qualifying wallet-funded orders: payment.wallet_method == 'subzone_wallet' and payment.status in {'COMPLETED', 'REFUNDED'}
        q_orders = (
            select(Order)
            .join(Payment)
            .where(
                Payment.wallet_method == "subzone_wallet",
                Payment.status.in_(["COMPLETED", "REFUNDED"]),
            )
        )
        if wallet_id is not None:
            q_orders = q_orders.where(Order.user_id == wallet.customer_id)

        qualifying_orders = list(self.db.scalars(q_orders).all())

        for order in qualifying_orders:
            matching_txs = list(
                self.db.scalars(
                    select(WalletTransaction).where(
                        WalletTransaction.reference_type == "order",
                        WalletTransaction.reference_id == str(order.id),
                        WalletTransaction.type == "STORE_PURCHASE",
                    )
                ).all()
            )

            tx_exists = (len(matching_txs) == 1)
            report.add_check(
                name=f"Order {order.id} Wallet Purchase Transaction Existence",
                passed=tx_exists,
                details=f"order_id={order.id}, matching_tx_count={len(matching_txs)}",
                expected="Exactly 1 STORE_PURCHASE transaction",
                actual=f"{len(matching_txs)} found",
            )
            if not tx_exists:
                continue

            purchase_tx = matching_txs[0]

            # Parity checks
            amt_ok = (abs(purchase_tx.available_delta) == order.customer_amount)
            report.add_check(
                name=f"Order {order.id} Wallet Purchase Amount Parity",
                passed=amt_ok,
                details=f"order.customer_amount={order.customer_amount}, abs(available_delta)={abs(purchase_tx.available_delta)}",
                expected=order.customer_amount,
                actual=abs(purchase_tx.available_delta),
            )

            cust_ok = (purchase_tx.customer_id == order.user_id)
            report.add_check(
                name=f"Order {order.id} Wallet Purchase Customer Parity",
                passed=cust_ok,
                details=f"order.user_id={order.user_id}, tx.customer_id={purchase_tx.customer_id}",
                expected=order.user_id,
                actual=purchase_tx.customer_id,
            )

            curr_ok = (purchase_tx.currency == "EGP")
            report.add_check(
                name=f"Order {order.id} Wallet Purchase Currency Parity",
                passed=curr_ok,
                details=f"tx.currency='{purchase_tx.currency}'",
                expected="EGP",
                actual=purchase_tx.currency,
            )

        # 5. Forward Withdrawal -> Wallet Parity & State Invariants (Phase 7B)
        q_withdrawals = select(WithdrawalRequest)
        if wallet_id is not None:
            q_withdrawals = q_withdrawals.where(WithdrawalRequest.wallet_id == wallet_id)

        withdrawals_list = list(self.db.scalars(q_withdrawals).all())
        for w in withdrawals_list:
            w_txs = list(
                self.db.scalars(
                    select(WalletTransaction).where(
                        WalletTransaction.reference_type == "withdrawal",
                        WalletTransaction.reference_id == str(w.id),
                    ).order_by(WalletTransaction.id.asc())
                ).all()
            )

            tx_types = [tx.type for tx in w_txs]
            expected_types: list[str]
            if w.status in {"REQUESTED", "APPROVED", "PROCESSING"}:
                expected_types = ["WITHDRAWAL_LOCK"]
            elif w.status == "PAID":
                expected_types = ["WITHDRAWAL_LOCK", "WITHDRAWAL_PAID"]
            elif w.status in {"REJECTED", "CANCELLED", "FAILED"}:
                expected_types = ["WITHDRAWAL_LOCK", "WITHDRAWAL_UNLOCK"]
            else:
                expected_types = []

            cardinality_ok = (sorted(tx_types) == sorted(expected_types))
            report.add_check(
                name=f"Withdrawal {w.id} Ledger Cardinality ({w.status})",
                passed=cardinality_ok,
                details=f"status='{w.status}', actual_types={tx_types}, expected_types={expected_types}",
                expected=expected_types,
                actual=tx_types,
            )

            # Claim & Terminal invariants check
            if w.status in {"PAID", "FAILED", "REJECTED", "CANCELLED"}:
                claim_leak = (
                    w.processing_claimed_by_admin_id is not None
                    or w.processing_claimed_at is not None
                    or w.claim_expires_at is not None
                )
                report.add_check(
                    name=f"Withdrawal {w.id} Terminal Claim Leak Check",
                    passed=not claim_leak,
                    details=f"claimed_by={w.processing_claimed_by_admin_id}, claimed_at={w.processing_claimed_at}, expires_at={w.claim_expires_at}",
                    expected="All claim fields NULL in terminal status",
                    actual="Leaked" if claim_leak else "Clean",
                )
                terminal_at_ok = (w.terminal_at is not None)
                report.add_check(
                    name=f"Withdrawal {w.id} Terminal Timestamp Check",
                    passed=terminal_at_ok,
                    details=f"terminal_at={w.terminal_at}",
                    expected="Non-null terminal_at",
                    actual=w.terminal_at,
                )

            if w.status == "PAID":
                ref_ok = bool(w.external_payout_reference and w.external_payout_reference.strip())
                report.add_check(
                    name=f"Withdrawal {w.id} Paid External Reference Check",
                    passed=ref_ok,
                    details=f"external_payout_reference='{w.external_payout_reference}'",
                    expected="Non-empty external_payout_reference",
                    actual=w.external_payout_reference,
                )

        return report

