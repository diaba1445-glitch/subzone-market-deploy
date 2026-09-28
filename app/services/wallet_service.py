"""app/services/wallet_service.py

Core Wallet Ledger Domain Service Engine (Wallet Economy v2.7 — Phase 1).
Provides:
  - Pessimistic row-locking (Rank 9 UserWallet FOR UPDATE).
  - Transactional BigInteger sequence allocation without gap creation on rollback.
  - Concurrency-safe zero-opening-balance wallet creation via nested savepoints.
  - Atomic credit, debit, escrow lock, unlock, and settlement primitives.
  - Strict transaction-type / sign matrix validation.
  - Defense-in-depth idempotency with pre-query and DB-level partial unique index protection.
  - Caller-managed transactions (zero independent commit boundaries).
"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
import logging
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import ImmutableLedgerError, UserWallet, WalletTransaction, utc_now

logger = logging.getLogger(__name__)

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def quantize_money(amount: Decimal | str | int | float) -> Decimal:
    """Quantize monetary values to 2 decimal places using ROUND_HALF_UP."""
    if isinstance(amount, float):
        # Convert via string representation to avoid binary floating point anomalies
        amount = str(amount)
    return Decimal(str(amount)).quantize(CENT, rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class WalletError(Exception):
    """Base exception for all wallet domain errors."""
    pass


class WalletNotFoundError(WalletError):
    """Raised when a requested wallet does not exist."""
    pass


class InsufficientFundsError(WalletError):
    """Raised when a debit or escrow lock exceeds available or locked balance."""
    pass


class InvalidAmountError(WalletError):
    """Raised when an invalid (non-positive, unparseable) amount is provided."""
    pass


class InvalidTransactionTypeError(WalletError):
    """Raised when an operation is invoked with an incompatible transaction type."""
    pass


class CurrencyMismatchError(WalletError):
    """Raised when an operation targets a wallet with a mismatched currency."""
    pass


class IdempotencyConflictError(WalletError):
    """Raised when an idempotency key is reused with conflicting semantic parameters."""
    pass


class WalletFrozenError(WalletError):
    """Raised when an operation is attempted on a frozen or non-active wallet."""
    pass


# ---------------------------------------------------------------------------
# Approved Operation <-> Transaction Type Sign Matrix
# ---------------------------------------------------------------------------

ALLOWED_CREDIT_TYPES = frozenset({"LUCK_EVENT_WIN", "ORDER_REFUND", "ADMIN_CREDIT", "WALLET_DEPOSIT", "REFERRAL_REWARD"})
ALLOWED_DEBIT_TYPES = frozenset({"STORE_PURCHASE", "ADMIN_DEBIT"})
ALLOWED_LOCK_TYPES = frozenset({"WITHDRAWAL_LOCK"})
ALLOWED_UNLOCK_TYPES = frozenset({"WITHDRAWAL_UNLOCK"})
ALLOWED_SETTLE_TYPES = frozenset({"WITHDRAWAL_PAID"})


# ---------------------------------------------------------------------------
# WalletService Implementation
# ---------------------------------------------------------------------------


class WalletService:
    def __init__(self, db: Session) -> None:
        self.db = db

    # -----------------------------------------------------------------------
    # Lifecycle & Resolution
    # -----------------------------------------------------------------------

    def get_or_create_wallet(self, customer_id: int, currency: str = "EGP") -> UserWallet:
        """Concurrency-safe wallet retrieval or creation.

        Guarantees:
          - A customer has at most one wallet per currency.
          - Initial state is strictly zero: balance=0, locked=0, lifetime metrics=0, next_sequence=1.
          - Safe against concurrent duplicate creation calls via nested SAVEPOINT.
          - On race condition, the outer transaction remains intact and usable.
        """
        currency = currency.strip().upper()
        # Fast-path: query existing wallet
        wallet = self.db.execute(
            select(UserWallet).where(
                UserWallet.customer_id == customer_id,
                UserWallet.currency == currency,
            )
        ).scalar_one_or_none()

        if wallet is not None:
            return wallet

        # Slow-path: create inside savepoint to isolate potential UNIQUE collisions
        try:
            with self.db.begin_nested():
                new_wallet = UserWallet(
                    customer_id=customer_id,
                    currency=currency,
                    balance=ZERO,
                    locked_balance=ZERO,
                    total_earned=ZERO,
                    total_spent=ZERO,
                    total_withdrawn=ZERO,
                    next_sequence=1,
                    status="ACTIVE",
                )
                self.db.add(new_wallet)
                self.db.flush()
                return new_wallet
        except IntegrityError:
            # Concurrent creator won the race; savepoint automatically rolled back.
            # Outer transaction is preserved and can safely query the winner row.
            wallet = self.db.execute(
                select(UserWallet).where(
                    UserWallet.customer_id == customer_id,
                    UserWallet.currency == currency,
                )
            ).scalar_one_or_none()
            if wallet is None:
                raise
            return wallet

    def get_wallet(self, wallet_id: int) -> UserWallet:
        """Fetch a wallet by ID without acquiring a row lock."""
        wallet = self.db.get(UserWallet, wallet_id)
        if wallet is None:
            raise WalletNotFoundError(f"Wallet with id={wallet_id} does not exist.")
        return wallet

    def get_wallet_for_update(self, wallet_id: int) -> UserWallet:
        """Acquire a pessimistic row lock (Rank 9 FOR UPDATE) on the wallet."""
        wallet = self.db.execute(
            select(UserWallet)
            .where(UserWallet.id == wallet_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if wallet is None:
            raise WalletNotFoundError(f"Wallet with id={wallet_id} does not exist.")
        return wallet

    def get_customer_wallet_for_update(self, customer_id: int, currency: str = "EGP") -> UserWallet:
        """Acquire a pessimistic row lock on customer's currency-specific wallet."""
        currency = currency.strip().upper()
        wallet = self.db.execute(
            select(UserWallet)
            .where(
                UserWallet.customer_id == customer_id,
                UserWallet.currency == currency,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if wallet is None:
            raise WalletNotFoundError(
                f"Customer {customer_id} has no wallet for currency {currency}."
            )
        return wallet

    # -----------------------------------------------------------------------
    # Core Mutation Primitives
    # -----------------------------------------------------------------------

    def credit(
        self,
        wallet_id: int,
        amount: Decimal | str | int | float,
        type: str,
        reference_type: str,
        reference_id: str,
        idempotency_key: str | None = None,
        description: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> WalletTransaction:
        """Credit funds to spendable available balance."""
        if type not in ALLOWED_CREDIT_TYPES:
            raise InvalidTransactionTypeError(
                f"Transaction type '{type}' is not allowed for credit(). "
                f"Must be one of: {sorted(ALLOWED_CREDIT_TYPES)}"
            )
        q_amount = self._validate_amount(amount)

        return self._execute_mutation(
            wallet_id=wallet_id,
            amount=q_amount,
            type=type,
            reference_type=reference_type,
            reference_id=reference_id,
            available_delta=q_amount,
            locked_delta=ZERO,
            idempotency_key=idempotency_key,
            description=description,
            metadata=metadata,
        )

    def debit(
        self,
        wallet_id: int,
        amount: Decimal | str | int | float,
        type: str,
        reference_type: str,
        reference_id: str,
        idempotency_key: str | None = None,
        description: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> WalletTransaction:
        """Debit funds from spendable available balance."""
        if type not in ALLOWED_DEBIT_TYPES:
            raise InvalidTransactionTypeError(
                f"Transaction type '{type}' is not allowed for debit(). "
                f"Must be one of: {sorted(ALLOWED_DEBIT_TYPES)}"
            )
        q_amount = self._validate_amount(amount)

        return self._execute_mutation(
            wallet_id=wallet_id,
            amount=q_amount,
            type=type,
            reference_type=reference_type,
            reference_id=reference_id,
            available_delta=-q_amount,
            locked_delta=ZERO,
            idempotency_key=idempotency_key,
            description=description,
            metadata=metadata,
        )

    def lock_funds(
        self,
        wallet_id: int,
        amount: Decimal | str | int | float,
        type: str,
        reference_type: str,
        reference_id: str,
        idempotency_key: str | None = None,
        description: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> WalletTransaction:
        """Move funds from available balance to escrow (locked) balance."""
        if type not in ALLOWED_LOCK_TYPES:
            raise InvalidTransactionTypeError(
                f"Transaction type '{type}' is not allowed for lock_funds(). "
                f"Must be one of: {sorted(ALLOWED_LOCK_TYPES)}"
            )
        q_amount = self._validate_amount(amount)

        return self._execute_mutation(
            wallet_id=wallet_id,
            amount=q_amount,
            type=type,
            reference_type=reference_type,
            reference_id=reference_id,
            available_delta=-q_amount,
            locked_delta=q_amount,
            idempotency_key=idempotency_key,
            description=description,
            metadata=metadata,
        )

    def unlock_funds(
        self,
        wallet_id: int,
        amount: Decimal | str | int | float,
        type: str,
        reference_type: str,
        reference_id: str,
        idempotency_key: str | None = None,
        description: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> WalletTransaction:
        """Release funds from escrow (locked) back to available balance."""
        if type not in ALLOWED_UNLOCK_TYPES:
            raise InvalidTransactionTypeError(
                f"Transaction type '{type}' is not allowed for unlock_funds(). "
                f"Must be one of: {sorted(ALLOWED_UNLOCK_TYPES)}"
            )
        q_amount = self._validate_amount(amount)

        return self._execute_mutation(
            wallet_id=wallet_id,
            amount=q_amount,
            type=type,
            reference_type=reference_type,
            reference_id=reference_id,
            available_delta=q_amount,
            locked_delta=-q_amount,
            idempotency_key=idempotency_key,
            description=description,
            metadata=metadata,
        )

    def settle_locked(
        self,
        wallet_id: int,
        amount: Decimal | str | int | float,
        type: str,
        reference_type: str,
        reference_id: str,
        idempotency_key: str | None = None,
        description: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> WalletTransaction:
        """Finalize escrow funds (e.g. withdrawal payout completed).

        Invariants:
          - available_delta = 0
          - locked_delta = -amount
          - total_withdrawn += amount
          - total_earned and total_spent remain unchanged.
        """
        if type not in ALLOWED_SETTLE_TYPES:
            raise InvalidTransactionTypeError(
                f"Transaction type '{type}' is not allowed for settle_locked(). "
                f"Must be one of: {sorted(ALLOWED_SETTLE_TYPES)}"
            )
        q_amount = self._validate_amount(amount)

        return self._execute_mutation(
            wallet_id=wallet_id,
            amount=q_amount,
            type=type,
            reference_type=reference_type,
            reference_id=reference_id,
            available_delta=ZERO,
            locked_delta=-q_amount,
            idempotency_key=idempotency_key,
            description=description,
            metadata=metadata,
        )

    # -----------------------------------------------------------------------
    # Internal Mutation Engine
    # -----------------------------------------------------------------------

    def _execute_mutation(
        self,
        wallet_id: int,
        amount: Decimal,
        type: str,
        reference_type: str,
        reference_id: str,
        available_delta: Decimal,
        locked_delta: Decimal,
        idempotency_key: str | None,
        description: str | None,
        metadata: dict[str, Any] | None,
    ) -> WalletTransaction:
        """Atomic ledger mutation engine.

        Steps:
          1. Acquire `UserWallet FOR UPDATE` (Rank 9).
          2. Check active wallet status.
          3. Pre-query idempotency / business reference check.
          4. Validate sufficient funds for debits or locks.
          5. Allocate `next_sequence` transactionally.
          6. Compute new balance projections.
          7. Insert ledger transaction inside nested SAVEPOINT.
          8. Catch uniqueness collisions on savepoint, rollback savepoint, verify semantic match.
          9. Update materialized wallet counters.
          10. Return persisted transaction (caller remains responsible for commit).
        """
        # Step 1: Pessimistic row lock
        wallet = self.get_wallet_for_update(wallet_id)

        # Step 2: Check status
        if wallet.status != "ACTIVE":
            raise WalletFrozenError(
                f"Wallet {wallet_id} is '{wallet.status}'. Mutations are prohibited."
            )

        # Step 3: Pre-query idempotency check
        existing_tx = self._find_existing_tx(
            wallet_id=wallet_id,
            idempotency_key=idempotency_key,
            reference_type=reference_type,
            reference_id=reference_id,
            type=type,
        )
        if existing_tx is not None:
            self._validate_semantic_equality(
                existing=existing_tx,
                expected_amount=amount,
                expected_type=type,
                expected_ref_type=reference_type,
                expected_ref_id=reference_id,
            )
            return existing_tx

        # Step 4: Solvency checks
        new_balance = wallet.balance + available_delta
        if new_balance < ZERO:
            raise InsufficientFundsError(
                f"Insufficient available balance in wallet {wallet_id}. "
                f"Current available: {wallet.balance}, required: {abs(available_delta)}"
            )

        new_locked = wallet.locked_balance + locked_delta
        if new_locked < ZERO:
            raise InsufficientFundsError(
                f"Insufficient locked balance in wallet {wallet_id}. "
                f"Current locked: {wallet.locked_balance}, required deduction: {abs(locked_delta)}"
            )

        # Step 5: Read sequence counter
        assigned_sequence = wallet.next_sequence

        # Step 6 & 7: Insert ledger entry inside nested savepoint for collision safety
        try:
            with self.db.begin_nested():
                tx = WalletTransaction(
                    wallet_id=wallet.id,
                    customer_id=wallet.customer_id,
                    currency=wallet.currency,
                    wallet_sequence=assigned_sequence,
                    available_delta=available_delta,
                    locked_delta=locked_delta,
                    balance_after=new_balance,
                    locked_balance_after=new_locked,
                    type=type,
                    reference_type=reference_type,
                    reference_id=reference_id,
                    idempotency_key=idempotency_key,
                    description=description,
                    metadata_=metadata,
                )
                self.db.add(tx)
                self.db.flush()

                # Step 8: Update materialized wallet counters upon successful ledger flush
                wallet.balance = new_balance
                wallet.locked_balance = new_locked
                wallet.next_sequence = assigned_sequence + 1

                # Update monotonic lifetime aggregates per sign matrix
                if type in {"LUCK_EVENT_WIN", "ADMIN_CREDIT", "REFERRAL_REWARD"}:
                    wallet.total_earned += amount
                elif type in {"STORE_PURCHASE", "ADMIN_DEBIT"}:
                    wallet.total_spent += amount
                elif type == "WITHDRAWAL_PAID":
                    wallet.total_withdrawn += amount
                # ORDER_REFUND, WALLET_DEPOSIT, WITHDRAWAL_LOCK, WITHDRAWAL_UNLOCK leave lifetime counters unchanged.
                # NOTE: WALLET_DEPOSIT intentionally excluded from total_earned — deposits are
                # funding (balance replenishment), not earnings. total_earned tracks reward credits only.

                self.db.flush()
                return tx

        except IntegrityError:
            # Race condition occurred: a concurrent worker inserted with the same
            # idempotency_key or (reference_type, reference_id, type).
            # The nested savepoint rolled back automatically.
            existing_tx = self._find_existing_tx(
                wallet_id=wallet_id,
                idempotency_key=idempotency_key,
                reference_type=reference_type,
                reference_id=reference_id,
                type=type,
            )
            if existing_tx is not None:
                self._validate_semantic_equality(
                    existing=existing_tx,
                    expected_amount=amount,
                    expected_type=type,
                    expected_ref_type=reference_type,
                    expected_ref_id=reference_id,
                )
                # Refresh wallet to ensure in-memory state matches persisted DB
                self.db.refresh(wallet)
                return existing_tx

            # If not an idempotency collision, re-raise original integrity error
            raise

    # -----------------------------------------------------------------------
    # Helper & Validation Methods
    # -----------------------------------------------------------------------

    def _validate_amount(self, amount: Decimal | str | int | float) -> Decimal:
        try:
            q_amount = quantize_money(amount)
        except Exception as exc:
            raise InvalidAmountError(f"Invalid monetary amount '{amount}': {exc}") from exc

        if q_amount <= ZERO:
            raise InvalidAmountError(f"Amount must be strictly positive (> 0.00). Received: {q_amount}")
        return q_amount

    def _find_existing_tx(
        self,
        wallet_id: int,
        idempotency_key: str | None,
        reference_type: str,
        reference_id: str,
        type: str,
    ) -> WalletTransaction | None:
        """Find an existing transaction matching either the idempotency key or business reference."""
        if idempotency_key is not None:
            tx = self.db.execute(
                select(WalletTransaction).where(
                    WalletTransaction.wallet_id == wallet_id,
                    WalletTransaction.idempotency_key == idempotency_key,
                )
            ).scalar_one_or_none()
            if tx is not None:
                return tx

        # Secondary check: business reference tuple
        return self.db.execute(
            select(WalletTransaction).where(
                WalletTransaction.reference_type == reference_type,
                WalletTransaction.reference_id == reference_id,
                WalletTransaction.type == type,
            )
        ).scalar_one_or_none()

    @staticmethod
    def _validate_semantic_equality(
        existing: WalletTransaction,
        expected_amount: Decimal,
        expected_type: str,
        expected_ref_type: str,
        expected_ref_id: str,
    ) -> None:
        """Verify that an existing transaction has identical semantic parameters."""
        actual_amount = abs(
            existing.available_delta if existing.available_delta != ZERO else existing.locked_delta
        )
        if (
            actual_amount != expected_amount
            or existing.type != expected_type
            or existing.reference_type != expected_ref_type
            or existing.reference_id != expected_ref_id
        ):
            raise IdempotencyConflictError(
                f"Idempotency conflict: key already exists with differing semantic parameters. "
                f"Existing: amount={actual_amount}, type='{existing.type}', ref='{existing.reference_type}:{existing.reference_id}'. "
                f"Requested: amount={expected_amount}, type='{expected_type}', ref='{expected_ref_type}:{expected_ref_id}'."
            )
