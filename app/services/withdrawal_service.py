"""app/services/withdrawal_service.py

Domain service for Customer EGP Wallet Withdrawals and Administrative Manual Payout Governance.
Wallet Economy v2.7 — Phase 7B:
  - Caller-owned transaction contract: zero database commit and zero database rollback calls
  - WalletService is the sole financial authority: calls lock_funds(), unlock_funds(), settle_locked()
  - Lock hierarchy: Rank 4 (WithdrawalRequest FOR UPDATE) -> Rank 9 (UserWallet FOR UPDATE) for mutations;
                    Rank 9 (UserWallet FOR UPDATE) -> new row insert on creation
  - Single active withdrawal rule: active_count == 0 (REQUESTED, APPROVED, PROCESSING)
  - Rolling 24h limit: <= 10,000.00 EGP lookback (REQUESTED, APPROVED, PROCESSING, PAID)
  - 15-minute customer cooldown from terminal_at
  - 30-minute operational claim lease with strict expiration (now > claim_expires_at)
  - Claim fencing: caller_generation == claim_generation on settle and fail
  - Audited destination reveals with zero plaintext logging
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
import logging
import re
from typing import Any
import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import AdminAuditLog, AdminUser, User, UserWallet, WithdrawalRequest, utc_now
from .admin_audit import log_admin_audit
from .wallet_service import WalletService
from .withdrawal_notifications import (
    NOTIFICATION_TYPE_WITHDRAWAL_APPROVED,
    NOTIFICATION_TYPE_WITHDRAWAL_CANCELLED,
    NOTIFICATION_TYPE_WITHDRAWAL_FAILED,
    NOTIFICATION_TYPE_WITHDRAWAL_PAID,
    NOTIFICATION_TYPE_WITHDRAWAL_REJECTED,
    NOTIFICATION_TYPE_WITHDRAWAL_REQUESTED,
    enqueue_high_value_withdrawal_alert,
    enqueue_withdrawal_notification,
)

logger = logging.getLogger(__name__)

# Constants
MIN_WITHDRAWAL_AMOUNT = Decimal("50.00")
MAX_WITHDRAWAL_AMOUNT = Decimal("5000.00")
DAILY_LIMIT_MAX = Decimal("10000.00")
COOLDOWN_MINUTES = 15
CLAIM_LEASE_MINUTES = 30
CURRENCY_EGP = "EGP"

ACTIVE_STATUSES = frozenset({"REQUESTED", "APPROVED", "PROCESSING"})
COUNTED_DAILY_STATUSES = frozenset({"REQUESTED", "APPROVED", "PROCESSING", "PAID"})
TERMINAL_STATUSES = frozenset({"PAID", "FAILED", "REJECTED", "CANCELLED"})


# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class WithdrawalError(Exception):
    """Base exception for all withdrawal domain errors."""
    pass


class WithdrawalNotFoundError(WithdrawalError):
    pass


class ActiveWithdrawalExistsError(WithdrawalError):
    pass


class DailyLimitExceededError(WithdrawalError):
    pass


class CooldownActiveError(WithdrawalError):
    pass


class InvalidAmountError(WithdrawalError):
    pass


class InvalidCurrencyError(WithdrawalError):
    pass


class InvalidDestinationError(WithdrawalError):
    pass


class InvalidStateTransitionError(WithdrawalError):
    pass


class StaleOptimisticTokenError(WithdrawalError):
    pass


class ClaimFencedError(WithdrawalError):
    pass


class ClaimNotStaleError(WithdrawalError):
    pass


class UnauthorizedClaimantError(WithdrawalError):
    pass


class ExternalPayoutReferenceConflictError(WithdrawalError):
    pass


class IdempotencyConflictError(WithdrawalError):
    pass


# ---------------------------------------------------------------------------
# Destination Validation & Canonicalization Helpers
# ---------------------------------------------------------------------------


def validate_egyptian_iban(iban: str) -> bool:
    clean = re.sub(r"\s+", "", iban).upper()
    if len(clean) != 29:
        return False
    if not clean.startswith("EG"):
        return False
    if not clean.isalnum():
        return False
    reordered = clean[4:] + clean[:4]
    numeric_str = "".join(str(ord(c) - 55) if c.isalpha() else c for c in reordered)
    try:
        return int(numeric_str) % 97 == 1
    except ValueError:
        return False


def canonicalize_destination(
    destination_type: str,
    destination_account: str,
    beneficiary_name: str | None = None,
) -> str:
    dtype = destination_type.strip().lower()
    acc = destination_account.strip()
    if dtype in ("vodafone_cash", "mobile_wallet", "wallet"):
        if not re.match(r"^01[0125][0-9]{8}$", acc):
            raise InvalidDestinationError(
                "Invalid mobile wallet number. Must be 11 digits starting with 010, 011, 012, or 015."
            )
        return acc
    elif dtype == "instapay":
        acc_lower = acc.lower()
        is_ipa = re.match(r"^[a-z0-9._-]+@instapay$", acc_lower)
        is_mobile = re.match(r"^01[0125][0-9]{8}$", acc)
        if not (is_ipa or is_mobile):
            raise InvalidDestinationError(
                "Invalid InstaPay address. Must be a valid handle (username@instapay) or an 11-digit Egyptian mobile number."
            )
        return acc_lower if is_ipa else acc
    elif dtype == "bank_account":
        clean_iban = re.sub(r"\s+", "", acc).upper()
        if not validate_egyptian_iban(clean_iban):
            raise InvalidDestinationError(
                "Invalid Egyptian IBAN. Must be 29 characters starting with EG and satisfy ISO 7064 Mod-97 checksum."
            )
        bname = (beneficiary_name or "").strip()
        if len(bname) < 3:
            raise InvalidDestinationError(
                "Beneficiary name is required for bank account withdrawals and must be at least 3 characters."
            )
        return f"{clean_iban} / {bname}"
    else:
        raise InvalidDestinationError(f"Unsupported destination type '{destination_type}'.")


def _is_external_payout_ref_violation(exc: IntegrityError) -> bool:
    CONSTRAINT_NAME = "uq_withdrawal_external_payout_ref"
    orig = getattr(exc, "orig", None)
    if orig is None:
        return CONSTRAINT_NAME in str(exc)
    pgcode = getattr(orig, "pgcode", None) or getattr(orig, "sqlstate", None)
    if pgcode is not None:
        if str(pgcode) != "23505":
            return False
        diag = getattr(orig, "diag", None)
        if diag is not None:
            constraint_name = getattr(diag, "constraint_name", None)
            if constraint_name == CONSTRAINT_NAME:
                return True
    return CONSTRAINT_NAME in str(orig)


def _check_optimistic_token(withdrawal: WithdrawalRequest, expected_updated_at: datetime | None) -> None:
    if expected_updated_at is not None:
        cur_updated = withdrawal.updated_at
        if cur_updated.tzinfo is None:
            cur_updated = cur_updated.replace(tzinfo=UTC)
        exp_updated = expected_updated_at
        if exp_updated.tzinfo is None:
            exp_updated = exp_updated.replace(tzinfo=UTC)
        if abs((cur_updated - exp_updated).total_seconds()) > 0.000001:
            raise StaleOptimisticTokenError(
                "The withdrawal record was modified by another transaction. Please reload and retry."
            )


# ---------------------------------------------------------------------------
# WithdrawalService
# ---------------------------------------------------------------------------


class WithdrawalService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.wallet_service = WalletService(db)

    # -----------------------------------------------------------------------
    # Customer Operations
    # -----------------------------------------------------------------------

    def request_withdrawal(
        self,
        customer_id: int,
        amount: Decimal | str | int | float,
        destination_type: str,
        destination_account: str,
        client_idempotency_key: str,
        beneficiary_name: str | None = None,
        currency: str = "EGP",
    ) -> WithdrawalRequest:
        """Create a new withdrawal request in REQUESTED state.

        Lock hierarchy: Rank 9 UserWallet FOR UPDATE -> new row insert.
        """
        now = utc_now()
        # 1. Validate amount and currency
        q_amount = Decimal(str(amount)).quantize(Decimal("0.01"))
        if q_amount < MIN_WITHDRAWAL_AMOUNT:
            raise InvalidAmountError(f"Withdrawal amount must be at least {MIN_WITHDRAWAL_AMOUNT} EGP.")
        if q_amount > MAX_WITHDRAWAL_AMOUNT:
            raise InvalidAmountError(f"Withdrawal amount cannot exceed {MAX_WITHDRAWAL_AMOUNT} EGP per request.")
        if currency.strip().upper() != CURRENCY_EGP:
            raise InvalidCurrencyError(f"Withdrawals are strictly supported in {CURRENCY_EGP} only.")

        norm_dtype = destination_type.strip().lower()
        if norm_dtype in ("wallet", "mobile_wallet"):
            norm_dtype = "vodafone_cash"

        # 2. Canonicalize destination
        canonical_destination = canonicalize_destination(
            destination_type=norm_dtype,
            destination_account=destination_account,
            beneficiary_name=beneficiary_name,
        )

        # 3. Unlocked idempotency pre-check
        existing = self.db.execute(
            select(WithdrawalRequest).where(
                WithdrawalRequest.customer_id == customer_id,
                WithdrawalRequest.client_idempotency_key == client_idempotency_key,
            )
        ).scalar_one_or_none()

        if existing is not None:
            # Semantic equivalence verification
            if (
                existing.amount == q_amount
                and existing.currency == CURRENCY_EGP
                and existing.destination_type in (norm_dtype, destination_type.strip().lower())
                and existing.destination_account == canonical_destination
            ):
                return existing
            raise IdempotencyConflictError(
                "Idempotency key has already been used with different withdrawal request parameters."
            )

        # 4. Acquire Rank 9 UserWallet lock FOR UPDATE
        wallet = self.db.execute(
            select(UserWallet)
            .where(
                UserWallet.customer_id == customer_id,
                UserWallet.currency == CURRENCY_EGP,
            )
            .with_for_update()
        ).scalar_one_or_none()

        if wallet is None:
            wallet = self.wallet_service.get_or_create_wallet(customer_id, currency=CURRENCY_EGP)
            # Re-read with lock
            wallet = self.db.execute(
                select(UserWallet)
                .where(UserWallet.id == wallet.id)
                .with_for_update()
            ).scalar_one()

        # 5. Check single active withdrawal rule (REQUESTED, APPROVED, PROCESSING)
        active_count = self.db.scalar(
            select(func.count(WithdrawalRequest.id)).where(
                WithdrawalRequest.customer_id == customer_id,
                WithdrawalRequest.status.in_(ACTIVE_STATUSES),
            )
        ) or 0
        if active_count > 0:
            raise ActiveWithdrawalExistsError(
                "An active withdrawal request already exists for this customer. Only one active withdrawal is permitted."
            )

        # 6. Check rolling 24-hour limit (<= 10,000.00 EGP in COUNTED_DAILY_STATUSES)
        twenty_four_hours_ago = now - timedelta(hours=24)
        rolling_used = self.db.scalar(
            select(func.coalesce(func.sum(WithdrawalRequest.amount), Decimal("0.00"))).where(
                WithdrawalRequest.customer_id == customer_id,
                WithdrawalRequest.created_at >= twenty_four_hours_ago,
                WithdrawalRequest.status.in_(COUNTED_DAILY_STATUSES),
            )
        ) or Decimal("0.00")

        if rolling_used + q_amount > DAILY_LIMIT_MAX:
            raise DailyLimitExceededError(
                f"Daily withdrawal limit of {DAILY_LIMIT_MAX} EGP exceeded. "
                f"Rolling 24h used: {rolling_used} EGP, requested: {q_amount} EGP."
            )

        # 7. Check 15-minute cooldown from terminal_at
        last_terminal = self.db.scalar(
            select(func.max(WithdrawalRequest.terminal_at)).where(
                WithdrawalRequest.customer_id == customer_id,
                WithdrawalRequest.terminal_at.isnot(None),
            )
        )
        if last_terminal is not None:
            if last_terminal.tzinfo is None:
                last_terminal = last_terminal.replace(tzinfo=UTC)
            if now - last_terminal < timedelta(minutes=COOLDOWN_MINUTES):
                remaining_seconds = int((timedelta(minutes=COOLDOWN_MINUTES) - (now - last_terminal)).total_seconds())
                raise CooldownActiveError(
                    f"Withdrawal cooldown active. Please wait {remaining_seconds} seconds before requesting again."
                )

        # 8. Check wallet solvency
        if wallet.balance < q_amount:
            from .wallet_service import InsufficientFundsError
            raise InsufficientFundsError(
                f"Insufficient available wallet balance. Available: {wallet.balance} EGP, requested: {q_amount} EGP."
            )

        # 9. Create WithdrawalRequest entity
        internal_id = f"WTH-{uuid.uuid4().hex[:12].upper()}"
        withdrawal = WithdrawalRequest(
            internal_withdrawal_id=internal_id,
            customer_id=customer_id,
            wallet_id=wallet.id,
            amount=q_amount,
            currency=CURRENCY_EGP,
            status="REQUESTED",
            destination_type=norm_dtype,
            destination_account=canonical_destination,
            client_idempotency_key=client_idempotency_key,
            created_at=now,
            updated_at=now,
        )
        self.db.add(withdrawal)
        self.db.flush()  # allocates withdrawal.id

        # 10. Lock funds via WalletService
        self.wallet_service.lock_funds(
            wallet_id=wallet.id,
            amount=q_amount,
            type="WITHDRAWAL_LOCK",
            reference_type="withdrawal",
            reference_id=str(withdrawal.id),
            idempotency_key=f"withdrawal:{withdrawal.id}:LOCK",
            description=f"Withdrawal request #{withdrawal.id} ({q_amount} EGP)",
        )

        # 11. Enqueue notifications inside nested savepoints
        enqueue_withdrawal_notification(
            db=self.db,
            withdrawal=withdrawal,
            event_type=NOTIFICATION_TYPE_WITHDRAWAL_REQUESTED,
        )
        if q_amount >= Decimal("3000.00"):
            enqueue_high_value_withdrawal_alert(
                db=self.db,
                withdrawal=withdrawal,
            )

        self.db.flush()
        return withdrawal

    def cancel_withdrawal(
        self,
        customer_id: int,
        withdrawal_id: int,
    ) -> WithdrawalRequest:
        """Customer cancels their own REQUESTED withdrawal.

        Lock hierarchy: Rank 4 WithdrawalRequest FOR UPDATE -> Rank 9 UserWallet FOR UPDATE.
        """
        now = utc_now()
        # Rank 4 Lock
        withdrawal = self.db.execute(
            select(WithdrawalRequest)
            .where(
                WithdrawalRequest.id == withdrawal_id,
                WithdrawalRequest.customer_id == customer_id,
            )
            .with_for_update()
        ).scalar_one_or_none()

        if withdrawal is None:
            raise WithdrawalNotFoundError(f"Withdrawal request #{withdrawal_id} not found.")

        if withdrawal.status != "REQUESTED":
            raise InvalidStateTransitionError(
                f"Cannot cancel withdrawal #{withdrawal_id} in status '{withdrawal.status}'. "
                "Only requests in 'REQUESTED' status can be cancelled."
            )

        # Rank 9 Lock
        self.db.execute(
            select(UserWallet)
            .where(UserWallet.id == withdrawal.wallet_id)
            .with_for_update()
        ).scalar_one()

        # Unlock funds via WalletService
        self.wallet_service.unlock_funds(
            wallet_id=withdrawal.wallet_id,
            amount=withdrawal.amount,
            type="WITHDRAWAL_UNLOCK",
            reference_type="withdrawal",
            reference_id=str(withdrawal.id),
            idempotency_key=f"withdrawal:{withdrawal.id}:UNLOCK_CANCELLED",
            description=f"Withdrawal #{withdrawal.id} cancelled by customer",
        )

        withdrawal.status = "CANCELLED"
        withdrawal.terminal_at = now
        withdrawal.updated_at = now
        withdrawal.processed_by_admin_id = None

        enqueue_withdrawal_notification(
            db=self.db,
            withdrawal=withdrawal,
            event_type=NOTIFICATION_TYPE_WITHDRAWAL_CANCELLED,
        )
        self.db.flush()
        return withdrawal

    # -----------------------------------------------------------------------
    # Administrative Operations
    # -----------------------------------------------------------------------

    def approve_withdrawal(
        self,
        withdrawal_id: int,
        admin_id: int,
        expected_updated_at: datetime | None = None,
    ) -> WithdrawalRequest:
        """Admin approves a REQUESTED withdrawal (REQUESTED -> APPROVED).

        Lock hierarchy: Rank 4 WithdrawalRequest FOR UPDATE.
        """
        now = utc_now()
        withdrawal = self.db.execute(
            select(WithdrawalRequest)
            .where(WithdrawalRequest.id == withdrawal_id)
            .with_for_update()
        ).scalar_one_or_none()

        if withdrawal is None:
            raise WithdrawalNotFoundError(f"Withdrawal #{withdrawal_id} not found.")

        _check_optimistic_token(withdrawal, expected_updated_at)

        if withdrawal.status != "REQUESTED":
            raise InvalidStateTransitionError(
                f"Cannot approve withdrawal #{withdrawal_id} in status '{withdrawal.status}'. "
                "Only 'REQUESTED' withdrawals can be approved."
            )

        withdrawal.status = "APPROVED"
        withdrawal.approved_at = now
        withdrawal.updated_at = now

        log_admin_audit(
            db=self.db,
            action="WITHDRAWAL_APPROVED",
            admin_user_id=admin_id,
            resource_type="withdrawal",
            resource_id=str(withdrawal.id),
            details={"previous_status": "REQUESTED", "new_status": "APPROVED", "amount": str(withdrawal.amount)},
            commit=False,
        )

        enqueue_withdrawal_notification(
            db=self.db,
            withdrawal=withdrawal,
            event_type=NOTIFICATION_TYPE_WITHDRAWAL_APPROVED,
        )
        self.db.flush()
        return withdrawal

    def reject_withdrawal(
        self,
        withdrawal_id: int,
        admin_id: int,
        reason: str,
        expected_updated_at: datetime | None = None,
    ) -> WithdrawalRequest:
        """Admin rejects a REQUESTED withdrawal (REQUESTED -> REJECTED).

        Lock hierarchy: Rank 4 WithdrawalRequest FOR UPDATE -> Rank 9 UserWallet FOR UPDATE.
        """
        now = utc_now()
        clean_reason = reason.strip()
        if not clean_reason:
            raise ValueError("A non-empty rejection reason is required.")

        withdrawal = self.db.execute(
            select(WithdrawalRequest)
            .where(WithdrawalRequest.id == withdrawal_id)
            .with_for_update()
        ).scalar_one_or_none()

        if withdrawal is None:
            raise WithdrawalNotFoundError(f"Withdrawal #{withdrawal_id} not found.")

        _check_optimistic_token(withdrawal, expected_updated_at)

        if withdrawal.status != "REQUESTED":
            raise InvalidStateTransitionError(
                f"Cannot reject withdrawal #{withdrawal_id} in status '{withdrawal.status}'. "
                "Only 'REQUESTED' withdrawals can be rejected."
            )

        # Rank 9 Lock
        self.db.execute(
            select(UserWallet)
            .where(UserWallet.id == withdrawal.wallet_id)
            .with_for_update()
        ).scalar_one()

        # Unlock funds via WalletService
        self.wallet_service.unlock_funds(
            wallet_id=withdrawal.wallet_id,
            amount=withdrawal.amount,
            type="WITHDRAWAL_UNLOCK",
            reference_type="withdrawal",
            reference_id=str(withdrawal.id),
            idempotency_key=f"withdrawal:{withdrawal.id}:UNLOCK_REJECTED",
            description=f"Withdrawal #{withdrawal.id} rejected by admin",
        )

        withdrawal.status = "REJECTED"
        withdrawal.admin_notes = clean_reason
        withdrawal.processed_by_admin_id = admin_id
        withdrawal.terminal_at = now
        withdrawal.updated_at = now

        log_admin_audit(
            db=self.db,
            action="WITHDRAWAL_REJECTED",
            admin_user_id=admin_id,
            resource_type="withdrawal",
            resource_id=str(withdrawal.id),
            details={"previous_status": "REQUESTED", "new_status": "REJECTED", "reason": clean_reason},
            commit=False,
        )

        enqueue_withdrawal_notification(
            db=self.db,
            withdrawal=withdrawal,
            event_type=NOTIFICATION_TYPE_WITHDRAWAL_REJECTED,
        )
        self.db.flush()
        return withdrawal

    def dispatch_withdrawal(
        self,
        withdrawal_id: int,
        admin_id: int,
        expected_updated_at: datetime | None = None,
    ) -> WithdrawalRequest:
        """Admin claims and dispatches an APPROVED withdrawal into PROCESSING (APPROVED -> PROCESSING).

        Lock hierarchy: Rank 4 WithdrawalRequest FOR UPDATE.
        """
        now = utc_now()
        withdrawal = self.db.execute(
            select(WithdrawalRequest)
            .where(WithdrawalRequest.id == withdrawal_id)
            .with_for_update()
        ).scalar_one_or_none()

        if withdrawal is None:
            raise WithdrawalNotFoundError(f"Withdrawal #{withdrawal_id} not found.")

        _check_optimistic_token(withdrawal, expected_updated_at)

        if withdrawal.status != "APPROVED":
            raise InvalidStateTransitionError(
                f"Cannot dispatch withdrawal #{withdrawal_id} in status '{withdrawal.status}'. "
                "Only 'APPROVED' withdrawals can be dispatched."
            )

        withdrawal.status = "PROCESSING"
        withdrawal.processing_claimed_by_admin_id = admin_id
        withdrawal.processing_claimed_at = now
        withdrawal.claim_expires_at = now + timedelta(minutes=CLAIM_LEASE_MINUTES)
        withdrawal.claim_generation = 1
        withdrawal.dispatched_at = now
        withdrawal.updated_at = now

        log_admin_audit(
            db=self.db,
            action="WITHDRAWAL_DISPATCH_CLAIMED",
            admin_user_id=admin_id,
            resource_type="withdrawal",
            resource_id=str(withdrawal.id),
            details={
                "previous_status": "APPROVED",
                "new_status": "PROCESSING",
                "claim_generation": 1,
                "claim_expires_at": withdrawal.claim_expires_at.isoformat(),
            },
            commit=False,
        )
        self.db.flush()
        return withdrawal

    def takeover_stale_claim(
        self,
        withdrawal_id: int,
        admin_id: int,
        expected_updated_at: datetime | None = None,
    ) -> WithdrawalRequest:
        """Take over an expired claim in PROCESSING status.

        Requires: status == 'PROCESSING' and now > claim_expires_at (STRICT).
        Lock hierarchy: Rank 4 WithdrawalRequest FOR UPDATE.
        """
        now = utc_now()
        withdrawal = self.db.execute(
            select(WithdrawalRequest)
            .where(WithdrawalRequest.id == withdrawal_id)
            .with_for_update()
        ).scalar_one_or_none()

        if withdrawal is None:
            raise WithdrawalNotFoundError(f"Withdrawal #{withdrawal_id} not found.")

        _check_optimistic_token(withdrawal, expected_updated_at)

        if withdrawal.status != "PROCESSING":
            raise InvalidStateTransitionError(
                f"Cannot take over claim for withdrawal #{withdrawal_id} in status '{withdrawal.status}'."
            )

        if not withdrawal.is_claim_stale(now):
            raise ClaimNotStaleError(
                f"Claim lease for withdrawal #{withdrawal_id} is active until {withdrawal.claim_expires_at} and cannot be taken over."
            )

        old_admin = withdrawal.processing_claimed_by_admin_id
        old_generation = withdrawal.claim_generation
        new_generation = old_generation + 1

        withdrawal.processing_claimed_by_admin_id = admin_id
        withdrawal.processing_claimed_at = now
        withdrawal.claim_expires_at = now + timedelta(minutes=CLAIM_LEASE_MINUTES)
        withdrawal.claim_generation = new_generation
        withdrawal.updated_at = now

        log_admin_audit(
            db=self.db,
            action="WITHDRAWAL_CLAIM_TAKEOVER",
            admin_user_id=admin_id,
            resource_type="withdrawal",
            resource_id=str(withdrawal.id),
            details={
                "previous_admin_id": old_admin,
                "previous_generation": old_generation,
                "new_generation": new_generation,
                "claim_expires_at": withdrawal.claim_expires_at.isoformat(),
            },
            commit=False,
        )
        self.db.flush()
        return withdrawal

    def extend_claim_lease(
        self,
        withdrawal_id: int,
        admin_id: int,
        caller_generation: int,
        minutes: int = CLAIM_LEASE_MINUTES,
    ) -> WithdrawalRequest:
        """Extend active claim lease for current claimant."""
        now = utc_now()
        withdrawal = self.db.execute(
            select(WithdrawalRequest)
            .where(WithdrawalRequest.id == withdrawal_id)
            .with_for_update()
        ).scalar_one_or_none()

        if withdrawal is None:
            raise WithdrawalNotFoundError(f"Withdrawal #{withdrawal_id} not found.")

        if withdrawal.status != "PROCESSING":
            raise InvalidStateTransitionError(f"Cannot extend lease for withdrawal in status '{withdrawal.status}'.")

        if withdrawal.processing_claimed_by_admin_id != admin_id:
            raise UnauthorizedClaimantError("Only the active claim owner may extend the claim lease.")

        if withdrawal.claim_generation != caller_generation:
            raise ClaimFencedError(
                f"Claim lease generation mismatch (expected {withdrawal.claim_generation}, provided {caller_generation})."
            )

        if withdrawal.is_claim_stale(now):
            raise ClaimFencedError("Claim lease has already expired and cannot be extended.")

        withdrawal.claim_expires_at = now + timedelta(minutes=minutes)
        withdrawal.updated_at = now

        log_admin_audit(
            db=self.db,
            action="WITHDRAWAL_LEASE_EXTENDED",
            admin_user_id=admin_id,
            resource_type="withdrawal",
            resource_id=str(withdrawal.id),
            details={"extended_minutes": minutes, "claim_expires_at": withdrawal.claim_expires_at.isoformat()},
            commit=False,
        )
        self.db.flush()
        return withdrawal

    def reveal_destination(
        self,
        withdrawal_id: int,
        admin_id: int,
        caller_generation: int,
        ip_address: str | None = None,
    ) -> str:
        """Claimant reveals plaintext destination during active PROCESSING.

        Audited atomically via log_admin_audit(commit=False).
        """
        now = utc_now()
        withdrawal = self.db.execute(
            select(WithdrawalRequest)
            .where(WithdrawalRequest.id == withdrawal_id)
            .with_for_update()
        ).scalar_one_or_none()

        if withdrawal is None:
            raise WithdrawalNotFoundError(f"Withdrawal #{withdrawal_id} not found.")

        if withdrawal.status != "PROCESSING":
            raise InvalidStateTransitionError("Destination can only be revealed during active PROCESSING status.")

        if withdrawal.processing_claimed_by_admin_id != admin_id:
            raise UnauthorizedClaimantError("Only the active claim owner may reveal the destination.")

        if withdrawal.claim_generation != caller_generation:
            raise ClaimFencedError(
                f"Claim lease generation mismatch (expected {withdrawal.claim_generation}, provided {caller_generation})."
            )

        if withdrawal.is_claim_stale(now):
            raise ClaimFencedError("Claim lease has expired. Plaintext destination access denied.")

        log_admin_audit(
            db=self.db,
            action="WITHDRAWAL_DESTINATION_REVEALED",
            admin_user_id=admin_id,
            resource_type="withdrawal",
            resource_id=str(withdrawal.id),
            details={"destination_type": withdrawal.destination_type, "masked": withdrawal.masked_destination_account},
            ip_address=ip_address,
            commit=False,
        )
        self.db.flush()
        return withdrawal.destination_account

    def emergency_reveal_destination(
        self,
        withdrawal_id: int,
        admin_id: int,
        reason: str,
        ip_address: str | None = None,
    ) -> str:
        """Superadmin emergency reveal with mandatory audited justification."""
        clean_reason = reason.strip()
        if not clean_reason:
            raise ValueError("A mandatory emergency justification reason is required.")

        withdrawal = self.db.execute(
            select(WithdrawalRequest)
            .where(WithdrawalRequest.id == withdrawal_id)
            .with_for_update()
        ).scalar_one_or_none()

        if withdrawal is None:
            raise WithdrawalNotFoundError(f"Withdrawal #{withdrawal_id} not found.")

        log_admin_audit(
            db=self.db,
            action="WITHDRAWAL_DESTINATION_EMERGENCY_REVEALED",
            admin_user_id=admin_id,
            resource_type="withdrawal",
            resource_id=str(withdrawal.id),
            details={
                "reason": clean_reason,
                "destination_type": withdrawal.destination_type,
                "masked": withdrawal.masked_destination_account,
                "status": withdrawal.status,
            },
            ip_address=ip_address,
            commit=False,
        )
        self.db.flush()
        return withdrawal.destination_account

    def settle_withdrawal(
        self,
        withdrawal_id: int,
        admin_id: int,
        caller_generation: int,
        external_payout_reference: str,
        expected_updated_at: datetime | None = None,
    ) -> WithdrawalRequest:
        """Finalize manual external payout (PROCESSING -> PAID).

        Lock hierarchy: Rank 4 WithdrawalRequest FOR UPDATE -> Rank 9 UserWallet FOR UPDATE.
        Settlement is executed inside a nested SAVEPOINT to cleanly undo wallet settlement
        and PAID mutation if uq_withdrawal_external_payout_ref collision occurs.
        """
        now = utc_now()
        clean_ref = external_payout_reference.strip()
        if not clean_ref:
            raise ValueError("External payout reference is required for settlement.")

        withdrawal = self.db.execute(
            select(WithdrawalRequest)
            .where(WithdrawalRequest.id == withdrawal_id)
            .with_for_update()
        ).scalar_one_or_none()

        if withdrawal is None:
            raise WithdrawalNotFoundError(f"Withdrawal #{withdrawal_id} not found.")

        # Idempotent settlement replay
        if withdrawal.status == "PAID":
            if withdrawal.external_payout_reference == clean_ref:
                return withdrawal
            raise ExternalPayoutReferenceConflictError(
                f"Withdrawal #{withdrawal_id} is already settled with a different reference '{withdrawal.external_payout_reference}'."
            )

        _check_optimistic_token(withdrawal, expected_updated_at)

        if withdrawal.status != "PROCESSING":
            raise InvalidStateTransitionError(
                f"Cannot settle withdrawal #{withdrawal_id} in status '{withdrawal.status}'. "
                "Only 'PROCESSING' withdrawals can be settled."
            )

        if withdrawal.processing_claimed_by_admin_id != admin_id:
            raise UnauthorizedClaimantError("Only the active claim owner may settle the withdrawal.")

        if withdrawal.claim_generation != caller_generation:
            raise ClaimFencedError(
                f"Claim lease generation mismatch (expected {withdrawal.claim_generation}, provided {caller_generation})."
            )

        # Execute financial settlement inside nested savepoint
        try:
            with self.db.begin_nested():
                # Rank 9 Lock
                self.db.execute(
                    select(UserWallet)
                    .where(UserWallet.id == withdrawal.wallet_id)
                    .with_for_update()
                ).scalar_one()

                # Settle locked funds via WalletService
                self.wallet_service.settle_locked(
                    wallet_id=withdrawal.wallet_id,
                    amount=withdrawal.amount,
                    type="WITHDRAWAL_PAID",
                    reference_type="withdrawal",
                    reference_id=str(withdrawal.id),
                    idempotency_key=f"withdrawal:{withdrawal.id}:PAID",
                    description=f"Withdrawal #{withdrawal.id} paid via {withdrawal.destination_type} (Ref: {clean_ref})",
                )

                withdrawal.status = "PAID"
                withdrawal.external_payout_reference = clean_ref
                withdrawal.paid_at = now
                withdrawal.terminal_at = now
                withdrawal.processed_by_admin_id = admin_id
                withdrawal.processing_claimed_by_admin_id = None
                withdrawal.processing_claimed_at = None
                withdrawal.claim_expires_at = None
                withdrawal.updated_at = now

                log_admin_audit(
                    db=self.db,
                    action="WITHDRAWAL_SETTLED_PAID",
                    admin_user_id=admin_id,
                    resource_type="withdrawal",
                    resource_id=str(withdrawal.id),
                    details={"external_reference": clean_ref, "amount": str(withdrawal.amount)},
                    commit=False,
                )

                enqueue_withdrawal_notification(
                    db=self.db,
                    withdrawal=withdrawal,
                    event_type=NOTIFICATION_TYPE_WITHDRAWAL_PAID,
                )
                self.db.flush()
        except IntegrityError as exc:
            # Savepoint rollback was performed automatically by begin_nested() context manager
            if _is_external_payout_ref_violation(exc):
                raise ExternalPayoutReferenceConflictError(
                    f"External payout reference '{clean_ref}' has already been recorded on another withdrawal."
                )
            raise

        return withdrawal

    def fail_withdrawal(
        self,
        withdrawal_id: int,
        admin_id: int,
        caller_generation: int,
        failure_reason: str,
        expected_updated_at: datetime | None = None,
    ) -> WithdrawalRequest:
        """Admin marks withdrawal as permanently failed externally (PROCESSING -> FAILED).

        Lock hierarchy: Rank 4 WithdrawalRequest FOR UPDATE -> Rank 9 UserWallet FOR UPDATE.
        """
        now = utc_now()
        clean_reason = failure_reason.strip()
        if not clean_reason:
            raise ValueError("Failure reason is mandatory when failing a withdrawal.")

        withdrawal = self.db.execute(
            select(WithdrawalRequest)
            .where(WithdrawalRequest.id == withdrawal_id)
            .with_for_update()
        ).scalar_one_or_none()

        if withdrawal is None:
            raise WithdrawalNotFoundError(f"Withdrawal #{withdrawal_id} not found.")

        _check_optimistic_token(withdrawal, expected_updated_at)

        if withdrawal.status != "PROCESSING":
            raise InvalidStateTransitionError(
                f"Cannot fail withdrawal #{withdrawal_id} in status '{withdrawal.status}'. "
                "Only 'PROCESSING' withdrawals can be marked as failed."
            )

        if withdrawal.processing_claimed_by_admin_id != admin_id:
            raise UnauthorizedClaimantError("Only the active claim owner may mark the withdrawal as failed.")

        if withdrawal.claim_generation != caller_generation:
            raise ClaimFencedError(
                f"Claim lease generation mismatch (expected {withdrawal.claim_generation}, provided {caller_generation})."
            )

        # Rank 9 Lock
        self.db.execute(
            select(UserWallet)
            .where(UserWallet.id == withdrawal.wallet_id)
            .with_for_update()
        ).scalar_one()

        # Unlock funds via WalletService
        self.wallet_service.unlock_funds(
            wallet_id=withdrawal.wallet_id,
            amount=withdrawal.amount,
            type="WITHDRAWAL_UNLOCK",
            reference_type="withdrawal",
            reference_id=str(withdrawal.id),
            idempotency_key=f"withdrawal:{withdrawal.id}:UNLOCK_FAILED",
            description=f"Withdrawal #{withdrawal.id} external payout failed: {clean_reason}",
        )

        withdrawal.status = "FAILED"
        withdrawal.failure_reason = clean_reason
        withdrawal.terminal_at = now
        withdrawal.processed_by_admin_id = admin_id
        withdrawal.processing_claimed_by_admin_id = None
        withdrawal.processing_claimed_at = None
        withdrawal.claim_expires_at = None
        withdrawal.updated_at = now

        log_admin_audit(
            db=self.db,
            action="WITHDRAWAL_FAILED",
            admin_user_id=admin_id,
            resource_type="withdrawal",
            resource_id=str(withdrawal.id),
            details={"failure_reason": clean_reason, "amount": str(withdrawal.amount)},
            commit=False,
        )

        enqueue_withdrawal_notification(
            db=self.db,
            withdrawal=withdrawal,
            event_type=NOTIFICATION_TYPE_WITHDRAWAL_FAILED,
        )
        self.db.flush()
        return withdrawal
